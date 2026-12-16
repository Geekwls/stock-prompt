"""从既有台账与交接记录转换为标准 Artifact 的双写适配器。

设计约束（与 v7.2.0 基线一致）：
- 只做只读转换，不改写既有 Handoff / Thesis / 评估台账；
- 快照 ID 确定性派生（同源记录重复镜像天然幂等，存储层再以不可覆盖约束兜底）；
- 低覆盖率（coverage_band=insufficient/low/unknown 或 coverage<70%）或数据状态非 ok 时
  不得生成精确概率与机会分，一律降级为条件化 Artifact
  （probabilities/opportunity_score = null，status=degraded）；
- 门禁口径统一来自 tools.data_gate，不在本模块另立判断；
- 任何失败由调用方捕获后仅告警，绝不影响报告与台账写入。
"""

import hashlib
import json

from tools.data_gate import (
    allow_precise_values,
    coverage_percent,
    normalize_coverage_band,
    normalize_data_status,
    precision_suppression_reason,
)


def _digest(*parts):
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()[:10]


def _common(record, artifact_type, snapshot_suffix, formula_version):
    trading_date = str(record.get("date") or str(record.get("as_of", ""))[:10] or "")[:10]
    # as_of 语义是「数据时点」：显式传入时优先于写入时刻（recorded_at）。
    as_of = str(record.get("as_of") or record.get("recorded_at") or record.get("created_at") or trading_date)
    gate_inputs_missing = [
        key for key in ("data_status", "coverage", "coverage_band")
        if record.get(key) in (None, "")
    ]
    payload = {
        "artifact_type": artifact_type,
        "schema_version": "1.0",
        "snapshot_id": f"{artifact_type}-{trading_date}-{snapshot_suffix}",
        "trading_date": trading_date,
        "as_of": as_of,
        "data_status": normalize_data_status(record.get("data_status")),
        "coverage": coverage_percent(record),
        "coverage_band": normalize_coverage_band(record.get("coverage_band")),
        "evidence_ids": list(record.get("evidence_ids") or []),
        "model_version": record.get("model_version") or "unknown",
        "formula_version": formula_version,
        "status": "complete" if allow_precise_values(record) else "degraded",
        "source_kind": "dual_write",
    }
    if gate_inputs_missing:
        # 区分「真实数据降级」与「调用方没传门禁字段」，避免下游把两者混为一谈。
        payload["gate_inputs_missing"] = sorted(gate_inputs_missing)
        payload["gate_note"] = (
            "台账记录未携带完整门禁字段（data_status/coverage/coverage_band），"
            "status=degraded 属于字段缺失而非已核验的数据降级；"
            "请用 eval result/record-daily 的 --coverage/--coverage-band/--data-status 补齐后重写"
        )
    return payload


def _top_sectors(record):
    sectors = [str(s) for s in (record.get("top_sectors") or []) if str(s).strip()]
    if not sectors and record.get("top_sector"):
        sectors = [str(record["top_sector"])]
    return sectors


def _precise_probabilities(record):
    """仅在门禁放行且原始概率完整时输出精确值；缺失一律不补造。"""
    if not allow_precise_values(record):
        return None
    probs = record.get("probs")
    if not isinstance(probs, dict) or not all(
        isinstance(probs.get(key), (int, float)) and not isinstance(probs.get(key), bool)
        for key in ("up", "side", "down")
    ):
        return None
    return {key: float(probs[key]) for key in ("up", "side", "down")}


def _suppression_missing(record, *fields):
    """写明精确值被抑制的原因，区分数据状态与覆盖率两类门禁。"""
    if allow_precise_values(record):
        if not isinstance(record.get("probs"), dict):
            return [f"{field}_suppressed_missing_source_probabilities" for field in fields]
        return []
    reason = precision_suppression_reason(record)
    return [f"{field}_{reason}" for field in fields]


def mirror_prediction_record(record, parent_lookup=None):
    """盘前预测 → prediction（PREOPEN_V1）；9:25 修订 → auction（AUCTION_V2，必须引用既有 PREOPEN 快照）。"""
    phase = str(record.get("market_phase", "preopen"))
    source_snapshot = str(record.get("snapshot_id") or _digest(record))
    common = _common(record, "prediction" if phase == "preopen" else "auction",
                     _digest(source_snapshot), record.get("formula_version", "prediction-v2"))
    probabilities = _precise_probabilities(record)
    if phase == "preopen":
        precise = allow_precise_values(record) and probabilities is not None
        common.update({
            "stage": "PREOPEN_V1",
            "market_regime": str(record.get("regime", "")),
            "probabilities": probabilities,
            "opportunity_score": record.get("opportunity") if precise else None,
            "top_sectors": _top_sectors(record),
            "r1": record.get("r1"),
            "s1": record.get("s1"),
        })
        missing = _suppression_missing(record, "probabilities", "opportunity_score")
        if missing:
            common["missing"] = missing
        return common
    parent = (parent_lookup or _default_parent_lookup)(str(common["trading_date"]))
    if not parent:
        raise ValueError("auction 镜像需要先存在同日 PREOPEN Artifact 作为 parent_snapshot_id")
    delta = []
    if record.get("revision_reason"):
        delta.append(str(record["revision_reason"]))
    common.update({
        "stage": "AUCTION_V2",
        "parent_snapshot_id": parent,
        "posterior_probabilities": probabilities,
        "information_delta": delta,
        "top_sectors": _top_sectors(record),
    })
    if record.get("abort_reason"):
        common["abort_reason"] = str(record["abort_reason"])
    missing = _suppression_missing(record, "posterior_probabilities")
    if missing:
        common["missing"] = missing
    return common


def _default_parent_lookup(trading_date):
    from tools.artifacts.store import select_artifacts

    candidates = select_artifacts(artifact_type="prediction", trading_date=trading_date)
    return candidates[-1]["snapshot_id"] if candidates else None


def mirror_result_record(record):
    """收盘结果 → close_actual（CLOSE_ACTUAL）。"""
    common = _common(record, "close_actual", _digest(record.get("snapshot_id") or record),
                     record.get("formula_version", "prediction-v2"))
    common.update({
        "stage": "CLOSE_ACTUAL",
        "actual_state": record.get("actual_state"),
        "z_atr": float(record["z_atr"]),
        "top_sectors": _top_sectors(record),
        "close": record.get("close"),
        "high": record.get("high"),
        "low": record.get("low"),
    })
    if record.get("top1_sector_change") is not None:
        common["top1_sector_change"] = record["top1_sector_change"]
    if record.get("error_reasons"):
        common["error_reasons"] = list(record["error_reasons"])
    return common


def mirror_daily_record(record):
    """每日复盘评分 → daily_score（DAILY_SCORE_V1，含主线状态）。"""
    common = _common(record, "daily_score", _digest(record), record.get("formula_version", "daily-v2"))
    metrics = {
        key: record[key]
        for key in ("up_ratio", "premium", "promotion", "break_rate", "volume_dev",
                    "sentiment_total", "capital_continuity", "opportunity",
                    "mainline_sector", "mainline_state", "sei", "normalized_from_weight")
        if record.get(key) is not None
    }
    common.update({"metrics": metrics, "top_sector": record.get("top_sector")})
    if record.get("normalized_from_weight") is not None:
        common["normalized_from_weight"] = record["normalized_from_weight"]
    return common


LAYER_IDS = tuple(f"L{i}" for i in range(1, 9))


def _diagnostic_layers(payload):
    """将报告中的 L1–L8 证据规范化为可审计结构，不补造缺失结论。"""
    incoming = payload.get("layers") or payload.get("evidence_map") or {}
    layers = {}
    for layer_id in LAYER_IDS:
        value = incoming.get(layer_id) if isinstance(incoming, dict) else None
        if isinstance(value, dict):
            layer = dict(value)
        elif value is not None:
            layer = {"fact": str(value)}
        else:
            layer = {}
        layer.setdefault("status", "unavailable")
        layer.setdefault("fact", "N/A")
        layer.setdefault("inference", "N/A")
        layer.setdefault("counter_evidence", [])
        layer.setdefault("evidence_ids", [])
        layer.setdefault("as_of", str(payload.get("as_of") or "N/A"))
        layer.setdefault("coverage", payload.get("coverage") or "N/A")
        layer.setdefault("source", "handoff_summary")
        layers[layer_id] = layer
    return layers


def _stock_structure_position(payload):
    explicit = payload.get("structure_position")
    if explicit:
        return explicit
    if payload.get("regime_namespace") == "stock-structure" and payload.get("market_regime"):
        return payload["market_regime"]
    return "暂不评级"


def _summary_card(payload, subject, triggers):
    """生成 Agent 首屏消费的稳定摘要卡；不替模型补造结论。"""
    return {
        "summary": str(payload.get("summary") or "N/A"),
        "logic_health": str(payload.get("logic_health") or "暂不评级"),
        "structure_position": str(_stock_structure_position(payload)),
        "confidence": str(payload.get("confidence") or "数据不足"),
        "coverage": coverage_percent(payload),
        "data_status": normalize_data_status(payload.get("data_status")),
        "archetype": str(payload.get("archetype") or "N/A"),
        "model_selected": str(payload.get("model_selected") or "N/A"),
        "data_mode": str(payload.get("data_mode") or "reduced"),
        "subject": {"id": str(subject["id"]), "name": str(subject.get("name") or "")},
        "risk_flags": [str(flag) for flag in payload.get("risk_flags", [])],
        "next_actions": [
            "查看 L1–L8 证据",
            "查看确认与失效条件",
            "生成研报长图",
        ],
        "next_triggers": triggers,
    }


def mirror_handoff(payload):
    """板块轮动交接 → rotation；个股诊断交接 → stock_diagnostic（按 subject 隔离）。"""
    report_type = str(payload.get("report_type", ""))
    if report_type == "rotation":
        common = _common(payload, "rotation", _digest(payload.get("previous_snapshot_id") or payload),
                         "rotation-v1")
        common.update({
            "window": 5,
            "rotation_state": str(payload.get("market_regime", "N/A")),
            "sector_ranking": [str(s) for s in payload.get("primary_sectors", [])],
            "exhaustion_score": None,
            "watchlist": [str(s) for s in payload.get("watchlist", [])],
        })
        return common
    if report_type == "stock":
        subject = payload.get("subject") or {}
        if not subject.get("id"):
            raise ValueError("stock 交接镜像需要 subject.id")
        common = _common(payload, "stock_diagnostic", _digest(subject.get("id"), payload.get("as_of")),
                         "stock-v2")
        triggers = payload.get("next_triggers", [])
        pending = [t.get("condition", str(t)) if isinstance(t, dict) else str(t) for t in triggers]
        common.update({
            "subject": {"type": "stock", "id": str(subject["id"]), "name": str(subject.get("name", ""))},
            "layers": _diagnostic_layers(payload),
            "logic_health": str(payload.get("logic_health") or "暂不评级"),
            "structure_position": str(_stock_structure_position(payload)),
            "confidence": str(payload.get("confidence", "数据不足")),
            "archetype": {
                "primary": str(payload.get("archetype") or "N/A"),
                "confidence": str(payload.get("archetype_confidence") or "数据不足"),
                "alternatives": list(payload.get("archetype_alternatives") or []),
                "evidence": list(payload.get("archetype_evidence") or []),
            },
            "model_selected": str(payload.get("model_selected") or "N/A"),
            "data_mode": str(payload.get("data_mode") or "reduced"),
            "position_context": dict(payload.get("position_context") or {"position_state": "unknown"}),
            "wyckoff_applicability": str(payload.get("wyckoff_applicability") or "partial"),
            "scenario_plans": list(payload.get("scenario_plans") or []),
            "microstructure": dict(payload.get("microstructure") or {}),
            "tactical_gate": dict(payload.get("tactical_gate") or {}),
            "next_day_watchlist": list(payload.get("next_day_watchlist") or []),
            "confirmation_conditions": pending,
            "invalidation_conditions": [str(flag) for flag in payload.get("risk_flags", [])],
            "summary_card": _summary_card(payload, subject, pending),
        })
        return common
    return None


def mirror_and_store(kind, record):
    """双写入口：转换并落盘。已存在（幂等重放）返回既有路径，失败向上抛出由调用方降级。"""
    from tools.artifacts.store import save_artifact

    if kind in ("prediction", "auction"):
        payload = mirror_prediction_record(record)
    elif kind == "close_actual":
        payload = mirror_result_record(record)
    elif kind == "daily_score":
        payload = mirror_daily_record(record)
    elif kind == "handoff":
        payload = mirror_handoff(record)
        if payload is None:
            return None
    else:
        raise ValueError(f"未知镜像类型: {kind}")
    try:
        return save_artifact(payload)
    except FileExistsError:
        from tools.artifacts.store import state_root

        return state_root() / f"{payload['snapshot_id']}.json"
