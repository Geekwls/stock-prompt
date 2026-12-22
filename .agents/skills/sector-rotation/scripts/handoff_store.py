#!/usr/bin/env python3
"""验证、原子写入和读取跨 Skill Handoff Snapshot。"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

# 兼容期双写：定位项目根以复用 tools.artifacts（独立安装时由 .stock-prompt-runtime.json 锚定）
for _parent in Path(__file__).resolve().parents:
    if (_parent / "registry.json").is_file() or (_parent / ".stock-prompt-runtime.json").is_file():
        if str(_parent) not in sys.path:
            sys.path.insert(0, str(_parent))
        break

# 交易门禁依赖同目录 trading_calendar（scripts 模块），保证任意加载方式均可解析
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))


SCHEMA_VERSION = "1.0"
REPORT_TYPES = {"prediction", "daily", "rotation", "stock"}
CONFIDENCE_LEVELS = {"高", "中", "低", "数据不足"}
# 触发器状态：pending/confirmed/failed/expired/unverifiable 为契约枚举；
# abandoned/stop_loss 是 reconcile_watchlist_triggers 的核销输出（达标执行/失效放弃/破位止损），
# 并入同一枚举以便 market-prediction 核销结果可直接写回 Handoff。
TRIGGER_STATUSES = {"pending", "confirmed", "failed", "expired", "unverifiable", "abandoned", "stop_loss"}
TRIGGER_PHASE_OWNERS = {
    "竞价强弱": "auction",
    "分时均线": "close_review",
    "中军承接": "close_review",
}
TRIGGER_RECONCILE_PHASES = {"auction", "close_review"}
HANDOFF_STATUSES = {"complete", "partial", "degraded", "failed", "emitted_only"}
REGIME_NAMESPACES = {"market-s0-s6", "rotation-state-1-4", "stock-structure", "not-applicable"}
REPORT_TYPE_ALIASES = {"close_review": "daily"}
REGIME_NAMESPACE_ALIASES = {"daily-s0-s6": "market-s0-s6", "preopen-s0-s6": "market-s0-s6"}
REQUIRED_FIELDS = (
    "report_type", "as_of", "source_count", "coverage", "scored_weight",
    "confidence", "market_regime", "primary_sectors", "watchlist",
    "risk_flags", "next_triggers",
)
# Artifact 门禁字段的规范取值（与 tools.data_gate 一致）；写入路径校验，读取路径保持宽松。
GATE_DATA_STATUS = {"ok", "partial", "unavailable"}
GATE_COVERAGE_BANDS = {"high", "medium", "low", "insufficient"}
# 写入路径强制 review_delta 的交接类型：复盘与推演都需要声明「较上次变化」。
REVIEW_DELTA_REQUIRED_TYPES = {"daily", "prediction"}
REVIEW_DELTA_FIELDS = (
    "previous_snapshot_id", "changed_facts", "conclusion_delta",
    "confirmed_hypotheses", "invalidated_hypotheses", "unchanged_but_important",
)


def normalize_handoff_aliases(payload):
    """将历史枚举映射为当前标准值；不修改调用方对象。"""
    if not isinstance(payload, dict):
        return payload
    normalized = dict(payload)
    normalized["report_type"] = REPORT_TYPE_ALIASES.get(normalized.get("report_type"), normalized.get("report_type"))
    if "regime_namespace" in normalized:
        normalized["regime_namespace"] = REGIME_NAMESPACE_ALIASES.get(normalized["regime_namespace"], normalized["regime_namespace"])
    return normalized
PERCENT_RE = re.compile(r"^(?:N/A|[0-9]+(?:\.[0-9]+)?%)$")
DATE_RE = re.compile(r"^([0-9]{4})-?([0-9]{2})-?([0-9]{2})")
SUBJECT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def state_root(explicit=None):
    if explicit:
        return Path(explicit).expanduser()
    override = os.environ.get("STOCK_PROMPT_STATE_DIR")
    if override:
        return Path(override).expanduser()
    home = os.environ.get("STOCK_PROMPT_HOME") or os.environ.get("STOCK_PROMPT_STATE_HOME")
    if home:
        return Path(home).expanduser() / "state"
    return Path.home() / ".stock-prompt" / "state"


def dual_write_artifact(payload, state_dir=None):
    """兼容期双写：rotation/stock 交接镜像为标准 Artifact，结果落地为可审计状态。

    失败仍不阻断 Handoff 与分析（公共契约要求），但会追加
    artifact_status / handoff_status 到 artifact_mirror_status.jsonl，
    并返回状态供 --strict-artifacts 决定退出码。
    """
    from tools.artifacts.mirror_status import STATUS_FILENAME, append_mirror_status

    base_dir = state_dir or state_root()
    status, detail, destination = "saved", None, None
    try:
        from tools.artifacts.adapters import mirror_and_store

        destination = mirror_and_store("handoff", payload)
        if destination is None:
            status, detail = "skipped", "无对应 Artifact 类型"
        else:
            print(f"[ARTIFACT] 双写 {payload.get('report_type')} -> {destination}")
    except Exception as exc:  # noqa: BLE001 旁路能力，任何失败都不得阻断主流程
        status, detail = "failed", str(exc)
        print(f"[WARN] Artifact 双写失败（不影响 Handoff）: {exc}")

    entry = {
        "type": "artifact_mirror",
        "date": str(payload.get("as_of") or "")[:10],
        "kind": "handoff",
        "artifact_status": status,
        "handoff_status": "saved" if status == "saved" else "emitted_only",
        "detail": detail,
        "destination": str(destination) if destination else None,
    }
    if status == "failed":
        print(f"[WARN] artifact_status=failed / handoff_status=emitted_only（已写入 {STATUS_FILENAME}）")
    if not append_mirror_status(base_dir, entry):
        print(f"[WARN] 双写状态无法落盘到 {base_dir}")
    return entry


def discover_model_version():
    candidates = []
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.extend((parent / "version.json", parent / "registry.json", parent / ".stock-prompt-runtime.json"))
    for candidate in candidates:
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
            version = data.get("latest") or data.get("project", {}).get("version")
            if version:
                return str(version)
        except (OSError, ValueError, TypeError):
            continue
    return os.environ.get("STOCK_PROMPT_MODEL_VERSION", "unknown")


def parse_trading_date(value):
    match = DATE_RE.match(str(value or ""))
    if not match:
        raise ValueError("as_of/trading_date 必须以 YYYY-MM-DD 或 YYYYMMDD 开头")
    return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def validate_handoff(payload, *, require_review_delta=False):
    """校验交接摘要。

    `require_review_delta=True` 只在**写入路径**（prepare_handoff）对 daily 与 prediction 生效：
    公共契约要求每份复盘/推演核验旧结论并输出 `review_delta`——盘前推演恰恰最需要
    「较上次变化」（前一日收盘结论的确认/证伪）。rotation/stock 暂不强制。
    读取路径保持宽松，避免历史 Handoff（无 review_delta）被判为无效而读不到。
    """
    payload = normalize_handoff_aliases(payload)
    errors = []
    if not isinstance(payload, dict):
        return ["根节点必须是对象"]
    for field in REQUIRED_FIELDS:
        if field not in payload:
            errors.append(f"缺少字段: {field}")
    if errors:
        return errors
    if payload["report_type"] not in REPORT_TYPES:
        errors.append("report_type 必须是 prediction/daily/rotation/stock")
    try:
        parse_trading_date(payload.get("trading_date") or payload["as_of"])
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
    if not isinstance(payload["source_count"], int) or isinstance(payload["source_count"], bool) or payload["source_count"] < 0:
        errors.append("source_count 必须是非负整数")
    for field in ("coverage", "scored_weight"):
        if not isinstance(payload[field], str) or not PERCENT_RE.fullmatch(payload[field]):
            errors.append(f"{field} 必须是百分比字符串或 N/A")
    if payload["confidence"] not in CONFIDENCE_LEVELS:
        errors.append("confidence 必须是 高/中/低/数据不足")
    if not isinstance(payload["market_regime"], str):
        errors.append("market_regime 必须是字符串")
    if "regime_namespace" in payload and payload["regime_namespace"] not in REGIME_NAMESPACES:
        errors.append("regime_namespace 不在允许枚举内")
    if "status" in payload and payload["status"] not in HANDOFF_STATUSES:
        errors.append("status 不在允许枚举内")
    for field in ("primary_sectors", "watchlist", "risk_flags", "next_triggers"):
        if not isinstance(payload[field], list):
            errors.append(f"{field} 必须是数组")
    subject = payload.get("subject")
    if payload.get("report_type") == "stock" and not isinstance(subject, dict):
        errors.append("stock 交接必须提供 subject 对象")
    if subject is not None:
        if not isinstance(subject, dict):
            errors.append("subject 必须是对象")
        else:
            subject_id = str(subject.get("id", ""))
            if not SUBJECT_ID_RE.fullmatch(subject_id):
                errors.append("subject.id 必须是 1-64 位字母、数字、点、下划线或连字符")
            if subject.get("type") not in {"market", "sector", "stock"}:
                errors.append("subject.type 必须是 market/sector/stock")
    for index, trigger in enumerate(payload.get("next_triggers", [])):
        if isinstance(trigger, str):
            continue
        if not isinstance(trigger, dict):
            errors.append(f"next_triggers[{index}] 必须是字符串或对象")
            continue
        for field in ("id", "condition", "status"):
            if not isinstance(trigger.get(field), str) or not trigger[field].strip():
                errors.append(f"next_triggers[{index}].{field} 必须是非空字符串")
        if trigger.get("status") not in TRIGGER_STATUSES:
            errors.append(f"next_triggers[{index}].status 不在允许枚举内")
        trigger_type = trigger.get("trigger_type")
        reconciled_phase = trigger.get("reconciled_phase")
        if "reconciled_phase" in trigger and reconciled_phase not in (TRIGGER_RECONCILE_PHASES | {None}):
            errors.append(f"next_triggers[{index}].reconciled_phase 必须为 auction / close_review / null")
        owner = TRIGGER_PHASE_OWNERS.get(trigger_type)
        if owner and reconciled_phase in TRIGGER_RECONCILE_PHASES and reconciled_phase != owner:
            errors.append(
                f"next_triggers[{index}] 的 trigger_type={trigger_type} 只能由 {owner} 阶段核销"
            )
    if require_review_delta:
        # 写入路径：门禁字段取值必须规范，否则镜像 Artifact 会被归一为 unavailable / unknown。
        if payload.get("data_status") is not None and payload["data_status"] not in GATE_DATA_STATUS:
            errors.append(f"data_status 必须是 {'/'.join(sorted(GATE_DATA_STATUS))} 之一")
        if payload.get("coverage_band") is not None and payload["coverage_band"] not in GATE_COVERAGE_BANDS:
            errors.append(f"coverage_band 必须是 {'/'.join(sorted(GATE_COVERAGE_BANDS))} 之一")
    if "review_delta" in payload and not isinstance(payload["review_delta"], dict):
        errors.append("review_delta 必须是对象")
    elif isinstance(payload.get("review_delta"), dict):
        missing_delta = [field for field in REVIEW_DELTA_FIELDS if field not in payload["review_delta"]]
        if missing_delta:
            errors.append("review_delta 缺少字段: " + ", ".join(missing_delta))
    if (require_review_delta and payload.get("report_type") in REVIEW_DELTA_REQUIRED_TYPES
            and "review_delta" not in payload):
        errors.append(
            f"{payload['report_type']} 交接必须提供 review_delta"
            "（首次基准时 previous_snapshot_id 为 null）"
        )
    if "inherited_from" in payload and not isinstance(payload["inherited_from"], list):
        errors.append("inherited_from 必须是数组")
    return errors


def load_json(path=None, from_stdin=False):
    if from_stdin:
        return json.load(sys.stdin)
    if not path:
        raise ValueError("必须提供 --input 或 --stdin")
    return json.loads(Path(path).read_text(encoding="utf-8"))


def prepare_handoff(payload, model_version=None, allow_backfill=False):
    """校验并补齐交接摘要（写入路径）。

    写入路径比读取路径多三道门禁：
    1. 所有 report_type 的 `trading_date` 必须是 A 股交易日（公共契约要求，不限于 prediction）；
    2. daily 的完整收盘交接必须落在 15:00 之后（`status=partial` 的盘中快照不受限）；
    3. daily 必须携带 `review_delta`（连续复盘与判断审计）。
    """
    prepared = normalize_handoff_aliases(payload)
    trading_date = parse_trading_date(prepared.get("trading_date") or prepared.get("as_of"))
    if prepared.get("report_type") == "prediction":
        # 时间基准门禁：预测 trading_date 必须落在 A 股交易日；周末/节假日提前推演
        # 自动顺延至下一交易日并注明派生来源，显式传入非交易日则拒绝写入。
        from trading_calendar import is_trading_day, next_trading_day, weekday_cn
        _, closed, _ = load_calendar(find_calendar())
        if not is_trading_day(trading_date, closed):
            if prepared.get("trading_date"):
                raise ValueError(
                    f"trading_date {trading_date.isoformat()} 不是 A 股交易日"
                    f"（{weekday_cn(trading_date)}），请以 scripts/trading_calendar.py 推算目标交易日"
                )
            derived = next_trading_day(trading_date, closed)
            prepared["trading_date_note"] = (
                f"as_of 为非交易日（{weekday_cn(trading_date)}），"
                f"预测 trading_date 自动顺延至 {derived.isoformat()}"
            )
            trading_date = derived
    else:
        from trading_calendar import is_trading_day, validate_record_date, weekday_cn
        _, closed, _ = load_calendar(find_calendar())
        if not is_trading_day(trading_date, closed):
            raise ValueError(
                f"{prepared.get('report_type')} 交接的 trading_date {trading_date.isoformat()} "
                f"不是 A 股交易日（{weekday_cn(trading_date)}）；请以 scripts/trading_calendar.py 推算"
            )
        if prepared.get("report_type") == "daily" and prepared.get("status") != "partial":
            ok, message = validate_record_date(
                trading_date.isoformat(), "close_review",
                current_time=datetime.now().astimezone().isoformat(),
                allow_backfill=bool(allow_backfill),
            )
            if not ok:
                raise ValueError(
                    f"daily 收盘交接未通过时段门禁: {message}；"
                    f"盘中快照请标 status=partial，历史补录请显式传 --allow-backfill"
                )
    prepared.setdefault("schema_version", SCHEMA_VERSION)
    prepared.setdefault("model_version", model_version or discover_model_version())
    prepared.setdefault("created_at", datetime.now().astimezone().isoformat(timespec="seconds"))
    prepared["trading_date"] = trading_date.isoformat()
    subject = prepared.get("subject") or {}
    subject_token = str(subject.get("id") or "market")
    prepared.setdefault(
        "snapshot_id",
        f"{trading_date.isoformat()}-{prepared.get('report_type', 'unknown')}-{subject_token}-{datetime.now().strftime('%H%M%S%f')}",
    )
    errors = validate_handoff(prepared, require_review_delta=True)
    if errors:
        raise ValueError("；".join(errors))
    return prepared


def atomic_write(payload, root):
    """原子落盘 Handoff JSON 并返回写入路径（尽力将目录权限收紧至 0o700）。"""
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    compact_date = payload["trading_date"].replace("-", "")
    suffix = ""
    if payload["report_type"] == "stock":
        suffix = f"-{payload['subject']['id']}"
    destination = root / f"handoff-{compact_date}-{payload['report_type']}{suffix}.json"
    if destination.exists():
        backup_root = root / ".backups"
        backup_root.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(destination, backup_root / f"{destination.stem}-{stamp}.json")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", dir=str(root))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        try:
            destination.chmod(0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return destination


def valid_records(root):
    """扫描 `root/handoff-*.json`，返回通过别名归一化与契约校验的 `(trading_date, path, payload)` 列表（忽略损坏/不合规文件）。"""
    records = []
    for path in sorted(root.glob("handoff-*.json")) if root.exists() else []:
        try:
            payload = normalize_handoff_aliases(json.loads(path.read_text(encoding="utf-8")))
            errors = validate_handoff(payload)
            if errors:
                continue
            records.append((parse_trading_date(payload.get("trading_date") or payload["as_of"]), path, payload))
        except (OSError, ValueError, TypeError):
            continue
    return records


def recent_weekdays(reference, count):
    result = []
    cursor = reference
    while len(result) < count:
        if cursor.weekday() < 5:
            result.append(cursor)
        cursor -= timedelta(days=1)
    return set(result)


DEFAULT_CALENDAR_NAME = "a_share_trading_calendar.json"
FILE_WINDOW_MAX_CALENDAR_DAYS = 10


def find_calendar(explicit=None):
    """定位交易日历：--calendar > STOCK_PROMPT_TRADING_CALENDAR > 逐级向上查找 data/ 目录。"""
    if explicit:
        return Path(explicit)
    override = os.environ.get("STOCK_PROMPT_TRADING_CALENDAR")
    if override:
        return Path(override).expanduser()
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "data" / DEFAULT_CALENDAR_NAME
        if candidate.is_file():
            return candidate
    return None


def load_calendar(path):
    """返回 (trading_days, closed_days, covered_years)。"""
    if not path:
        return None, set(), set()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None, set(), set()

    def to_dates(values):
        result = set()
        for value in values or []:
            try:
                result.add(parse_trading_date(value))
            except ValueError:
                continue
        return result

    trading = to_dates(data.get("trading_days"))
    closed = to_dates(data.get("closed_dates"))
    covered_years = {int(value) for value in data.get("covered_years", []) if str(value).isdigit()}
    return (trading or None), closed, covered_years


def recent_trading_days(reference, count, closed_days):
    result = []
    cursor = reference
    while len(result) < count:
        if cursor.weekday() < 5 and cursor not in closed_days:
            result.append(cursor)
        cursor -= timedelta(days=1)
    return set(result)


def calendar_window(reference, count, trading_days):
    """日历完整覆盖参考日时，返回截至参考日最近 count 个交易日；否则 None。"""
    if not trading_days or reference not in trading_days:
        return None
    known = sorted(day for day in trading_days if day <= reference)
    if not known or known[-1] != reference:
        return None
    return set(known[-count:])


def file_date_window(records, reference, count):
    """评审补充策略：直接取交接文件中最近 count 个不同 trading_date，并施加自然日安全上限。"""
    distinct = sorted({item[0] for item in records}, reverse=True)[:count]
    return {
        day for day in distinct
        if timedelta(0) <= reference - day <= timedelta(days=FILE_WINDOW_MAX_CALENDAR_DAYS)
    }


def select_latest(root, within_trading_days=3, report_type=None, reference=None, calendar_path=None, subject=None):
    reference = reference or date.today()
    records = valid_records(root)
    if report_type:
        records = [item for item in records if item[2]["report_type"] == report_type]
    if subject:
        records = [item for item in records if str(item[2].get("subject", {}).get("id", "")) == str(subject)]

    trading_days, closed_days, covered_years = load_calendar(find_calendar(calendar_path))
    window = calendar_window(reference, within_trading_days, trading_days)
    if window is not None:
        precision, accepted, warning = "calendar", set(window), None
    elif reference.year in covered_years:
        accepted = recent_trading_days(reference, within_trading_days, closed_days)
        precision, warning = "holiday_calendar", None
    else:
        weekdays = recent_trading_days(reference, within_trading_days, closed_days)
        accepted = weekdays | file_date_window(records, reference, within_trading_days)
        precision = "weekday_fallback"
        warning = "交易日历未覆盖目标日期，当前按工作日近似"
        if closed_days:
            warning += "（已剔除日历内置休市日）"
        warning += "；另按交接文件最近交易日期扩展，最多回看 %d 个自然日" % FILE_WINDOW_MAX_CALENDAR_DAYS

    selected = [item for item in records if item[0] in accepted]
    if not selected:
        return None
    trading_date, path, payload = max(selected, key=lambda item: (item[0], item[2].get("created_at", "")))
    return {
        "path": str(path),
        "calendar_precision": precision,
        "warning": warning,
        "handoff": payload,
    }


def main():
    parser = argparse.ArgumentParser(description="跨 Skill Handoff Snapshot 存储工具")
    parser.add_argument("--state-dir", help="覆盖默认 ~/.stock-prompt/state")
    sub = parser.add_subparsers(dest="command", required=True)

    write = sub.add_parser("write", help="校验并原子写入 Handoff")
    source = write.add_mutually_exclusive_group(required=True)
    source.add_argument("--input")
    source.add_argument("--stdin", action="store_true")
    write.add_argument("--model-version")
    write.add_argument("--allow-backfill", action="store_true",
                       help="显式放行 daily 交接的 15:00 时段门禁（历史补录用；交易日门禁仍生效）")
    write.add_argument("--strict-artifacts", action="store_true",
                       help="Artifact 双写失败时以非零退出码暴露（默认仅告警并落地状态）")

    latest = sub.add_parser("latest", help="读取最近有效 Handoff")
    latest.add_argument("--within-trading-days", type=int, default=3)
    latest.add_argument("--report-type", choices=sorted(REPORT_TYPES))
    latest.add_argument("--subject", help="研究对象 ID；个股使用股票代码")
    latest.add_argument("--as-of", help="参考日期 YYYY-MM-DD，默认今天")
    latest.add_argument("--calendar", help="A 股交易日历 JSON（含 trading_days / closed_dates）")

    validate = sub.add_parser("validate", help="校验单个文件或状态目录")
    validate.add_argument("--input")

    clean = sub.add_parser("clean", help="列出或清理旧 Handoff")
    clean.add_argument("--older-than-days", type=int, default=30)
    clean.add_argument("--apply", action="store_true", help="确认执行删除；缺省仅预览")

    args = parser.parse_args()
    root = state_root(args.state_dir)
    if args.command == "write":
        payload = prepare_handoff(load_json(args.input, args.stdin), args.model_version,
                                  allow_backfill=getattr(args, "allow_backfill", False))
        print(atomic_write(payload, root))
        if payload.get("report_type") in ("rotation", "stock"):
            outcome = dual_write_artifact(payload, state_dir=root)
            if (
                outcome.get("artifact_status") == "failed"
                and getattr(args, "strict_artifacts", False)
            ):
                sys.exit(f"[ERR] --strict-artifacts: Artifact 双写失败: {outcome.get('detail')}")
        return 0
    if args.command == "latest":
        if args.within_trading_days < 1:
            parser.error("--within-trading-days 必须大于 0")
        reference = parse_trading_date(args.as_of) if args.as_of else date.today()
        selected = select_latest(
            root, args.within_trading_days, args.report_type, reference, args.calendar, args.subject,
        )
        if not selected:
            print("N/A")
            return 1
        print(json.dumps(selected, ensure_ascii=False, indent=2))
        return 0
    if args.command == "validate":
        paths = [Path(args.input)] if args.input else sorted(root.glob("handoff-*.json"))
        failures = 0
        for path in paths:
            try:
                errors = validate_handoff(normalize_handoff_aliases(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError) as exc:
                errors = [str(exc)]
            print(f"[{'OK' if not errors else 'FAIL'}] {path}" + (f": {'；'.join(errors)}" if errors else ""))
            failures += bool(errors)
        return 1 if failures else 0
    cutoff = date.today() - timedelta(days=args.older_than_days)
    targets = [item for item in valid_records(root) if item[0] < cutoff]
    for _, path, _ in targets:
        print(f"[{'DELETE' if args.apply else 'WOULD DELETE'}] {path}")
        if args.apply:
            path.unlink()
    # 同步按保留周期清理 .backups 下的历史备份，避免无限累积
    backup_root = root / ".backups"
    if backup_root.is_dir():
        for backup in sorted(backup_root.glob("*.json")):
            try:
                modified = datetime.fromtimestamp(backup.stat().st_mtime).date()
            except OSError:
                continue
            if modified < cutoff:
                print(f"[{'DELETE' if args.apply else 'WOULD DELETE'}] {backup}")
                if args.apply:
                    backup.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
