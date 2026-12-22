#!/usr/bin/env python3
"""9:25 集合竞价抓取：阶梯重试 + 备用源兜底 + ⚪ 归因。

设计要点（确定性、不增加 LLM 推理负担）：
- 按 `AUCTION_RETRY_TIMES`（09:25:05 / 09:25:15 / 09:25:30）重试，09:25:45 前
  仍缺失才给出 ⚪ 归因；每次尝试前清空本地 MCP 缓存，避免 9:25:01 未刷新结果被
  3 分钟缓存锁死；
- `leader_gap` 主源为分时 9:25 点，备源为实时行情快照；
- `leader_amount_ratio` 按「今日竞价成交额 / 上一交易日竞价成交额」计算
  （口径与 CHANGELOG v5.0.0 一致）：今日金额主源分时 9:25 点、备源实时快照，
  上一交易日金额来自本脚本归档的竞价台账；任一缺失即保持缺失，不用全天量比冒充；
- `nuclear_count` 主源 `get_market_sentiment` 的核按钮近似，备源直接统计今日
  跌停池中 `fbt` 以 09:25 开头的家数；
- `index_gap` 使用指数实时涨跌幅快照。

输出为 JSON；字段齐全时可直接得到红绿灯结果。
"""

import argparse
import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

script_path = Path(__file__).resolve()
for parent in script_path.parents:
    if (parent / "registry.json").is_file() or (parent / ".stock-prompt-runtime.json").is_file():
        sys.path.insert(0, str(parent))
        break

from tools.calculations.market import (  # noqa: E402
    AUCTION_ABORT_DEADLINE,
    AUCTION_REQUIRED_FIELDS,
    AUCTION_RETRY_TIMES,
    calculate_auction_traffic_light,
    resolve_auction_capture,
)

CN_TZ = timezone(timedelta(hours=8))


def default_auction_ledger():
    home = os.environ.get("STOCK_PROMPT_HOME")
    base = Path(home) if home else Path.home() / ".stock-prompt"
    return str(base / "auction" / "auction_observations.jsonl")


def _load_server():
    candidates = []
    for parent in script_path.parents:
        candidates.extend([
            parent / "mcp" / "marketgraph-mcp" / "server.py",
            parent / "marketgraph-mcp" / "server.py",
        ])
    for candidate in candidates:
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location("marketgraph_server_auction", candidate)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise FileNotFoundError("未找到 mcp/marketgraph-mcp/server.py")


def _parse_number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "").replace("+", "")
    try:
        return float(text)
    except ValueError:
        return None


def _error_kind(message):
    text = str(message or "")
    if "timeout" in text.lower() or "timed out" in text.lower() or "超时" in text:
        return "API_TIMEOUT"
    return "API_ERROR"


def _target_datetime(now, hhmmss):
    hour, minute, second = (int(part) for part in hhmmss.split(":"))
    return now.replace(hour=hour, minute=minute, second=second, microsecond=0)


def _wait_until(clock, hhmmss, sleep):
    now = clock()
    target = _target_datetime(now, hhmmss)
    if target > now:
        sleep((target - now).total_seconds())
    return clock()


def load_previous_auction_amounts(ledger, symbols, before_date):
    """读取每个标的上一个交易日归档的 9:25 竞价成交额（元）。"""
    symbols = {str(symbol) for symbol in symbols}
    latest = {}
    path = Path(ledger)
    if not path.is_file():
        return {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for line in lines:
        try:
            record = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(record, dict):
            continue
        date = str(record.get("date") or "")
        symbol = str(record.get("symbol") or "")
        amount = _parse_number(record.get("auction_amount_yuan"))
        if not date or date >= str(before_date) or symbol not in symbols or amount is None or amount <= 0:
            continue
        if symbol not in latest or date > latest[symbol][0]:
            latest[symbol] = (date, amount)
    return {symbol: value[1] for symbol, value in latest.items()}


def append_auction_amounts(ledger, date, amounts):
    """把当日观测到的竞价成交额归档，供下一交易日作为金额比分母。"""
    if not amounts:
        return 0
    path = Path(ledger)
    existing = set()
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(record, dict):
                    existing.add((str(record.get("date")), str(record.get("symbol"))))
        except OSError:
            pass
    records = []
    for symbol, entry in amounts.items():
        amount = _parse_number(entry.get("amount_yuan") if isinstance(entry, dict) else entry)
        if amount is None or amount <= 0 or (str(date), str(symbol)) in existing:
            continue
        records.append({
            "type": "auction_amount",
            "date": str(date),
            "symbol": str(symbol),
            "auction_amount_yuan": round(amount, 2),
            "source": (entry.get("source") if isinstance(entry, dict) else "probe"),
            "recorded_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        })
    if not records:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    return len(records)


def build_probe(server, symbols, previous_amounts):
    """构造一次抓取；返回包含主源/备源字段与归档金额的尝试对象。"""
    symbols = [str(symbol) for symbol in symbols]

    def probe(now):
        # 关键：同一进程内的缓存会锁死 9:25:01 的未刷新结果，每次尝试前清空。
        try:
            server.CACHE_STORE.clear()
        except (AttributeError, TypeError):
            # 测试 stub 或精简 server 可能未挂载 CACHE_STORE；无缓存时直接探测仍安全。
            pass
        fields, fallback, errors = {}, {}, []
        amounts = {}

        try:
            index_result = server.fetch_index_realtime_quotes(["SHCI"])
            index_gap = (
                (index_result.get("indices") or {}).get("SHCI", {}).get("change_pct")
                if isinstance(index_result, dict) else None
            )
            if index_gap is not None:
                fields["index_gap"] = index_gap
            elif isinstance(index_result, dict) and index_result.get("error"):
                errors.append(_error_kind(index_result.get("error")))
        except Exception as exc:
            errors.append(_error_kind(exc))

        try:
            sentiment = server.fetch_market_sentiment()
            nuclear = None
            if isinstance(sentiment, dict) and str(sentiment.get("data_status", "")).lower() in ("ok", "partial"):
                extreme = sentiment.get("extreme_loss_inputs")
                if isinstance(extreme, dict):
                    nuclear = extreme.get("nuclear_count_approx")
            if nuclear is not None:
                fields["nuclear_count"] = nuclear
            else:
                pool = server.fetch_topic_pool(
                    "getTopicDTPool", now.strftime("%Y%m%d"), "fund:asc"
                )
                fallback["nuclear_count"] = sum(
                    1 for item in pool if str((item or {}).get("fbt", "")).startswith("09:25")
                )
        except Exception as exc:
            errors.append(_error_kind(exc))

        leader = symbols[0] if symbols else None
        if leader:
            timeline_gap = timeline_amount = None
            try:
                timeline = server.fetch_stock_timeline(leader)
                if isinstance(timeline, dict):
                    if timeline.get("error"):
                        errors.append(_error_kind(timeline.get("error")))
                    auction = timeline.get("morning_call_auction")
                    if isinstance(auction, dict):
                        timeline_gap = _parse_number(auction.get("auction_change_pct"))
                        timeline_amount = _parse_number(auction.get("amount_yuan"))
            except Exception as exc:
                errors.append(_error_kind(exc))
            if timeline_gap is not None:
                fields["leader_gap"] = timeline_gap

            quote = None
            try:
                quote = server.fetch_stock_quote(leader)
                if isinstance(quote, dict) and quote.get("error"):
                    errors.append(_error_kind(quote.get("error")))
            except Exception as exc:
                errors.append(_error_kind(exc))
            if timeline_gap is None and isinstance(quote, dict):
                quote_gap = _parse_number(quote.get("change_pct"))
                if quote_gap is not None:
                    fallback["leader_gap"] = quote_gap

            quote_amount = None
            if isinstance(quote, dict):
                quote_amount = _parse_number(quote.get("turnover_cny_wan"))
                if quote_amount is not None:
                    quote_amount *= 10000.0
                elif quote.get("turnover_billion") is not None:
                    quote_amount = _parse_number(quote.get("turnover_billion")) * 1e8

            previous_amount = _parse_number(previous_amounts.get(leader))
            if previous_amount is not None and previous_amount > 0:
                if timeline_amount is not None and timeline_amount > 0:
                    fields["leader_amount_ratio"] = round(timeline_amount / previous_amount, 4)
                    amounts[leader] = {"amount_yuan": timeline_amount, "source": "timeline_09:25"}
                elif quote_amount is not None and quote_amount > 0:
                    fallback["leader_amount_ratio"] = round(quote_amount / previous_amount, 4)
                    amounts[leader] = {"amount_yuan": quote_amount, "source": "quote"}
            elif timeline_amount is not None and timeline_amount > 0:
                amounts[leader] = {"amount_yuan": timeline_amount, "source": "timeline_09:25"}
            elif quote_amount is not None and quote_amount > 0:
                amounts[leader] = {"amount_yuan": quote_amount, "source": "quote"}

        return {
            "at": now.strftime("%H:%M:%S"),
            "fields": fields,
            "fallback": fallback,
            "errors": errors,
            "error": "API_TIMEOUT" if "API_TIMEOUT" in errors else None,
            "details": {"amounts": amounts},
        }

    return probe


def capture_with_retries(probe, clock, sleep, schedule=AUCTION_RETRY_TIMES, deadline=AUCTION_ABORT_DEADLINE):
    """阶梯重试；截止时间前仍缺失才返回带 abort_reason 的收口结果。"""
    attempts = []
    now = clock()
    deadline_at = _target_datetime(now, deadline)
    if now >= deadline_at:
        attempts.append(probe(now))
        return attempts

    attempted_now = False
    for scheduled in schedule:
        now = clock()
        target = _target_datetime(now, scheduled)
        if target < now:
            if attempted_now:
                continue
        else:
            now = _wait_until(clock, scheduled, sleep)
        attempts.append(probe(clock()))
        attempted_now = True
        resolution = resolve_auction_capture(
            attempts, deadline=deadline, now=clock().strftime("%H:%M:%S")
        )
        if resolution["value"]["resolved"]:
            return attempts

    now = clock()
    if now < deadline_at:
        now = _wait_until(clock, deadline, sleep)
        attempts.append(probe(clock()))
    return attempts


def _is_market_extreme(fields):
    index_gap = _parse_number(fields.get("index_gap"))
    leader_gap = _parse_number(fields.get("leader_gap"))
    nuclear = _parse_number(fields.get("nuclear_count"))
    if nuclear is not None and nuclear >= 2:
        return True
    if nuclear is not None and nuclear >= 1 and leader_gap is not None and leader_gap <= -5.0:
        return True
    return bool(index_gap is not None and index_gap <= -1.0)


def main(argv=None):
    parser = argparse.ArgumentParser(description="9:25 集合竞价抓取（阶梯重试 + 备用源 + ⚪ 归因）")
    parser.add_argument("--symbols", required=True,
                        help="观察标的，逗号分隔；第一个作为第一主线龙头（leader）")
    parser.add_argument("--exhaustion-level", choices=("high", "medium", "low"), default=None,
                        help="隔夜利好透支等级（来自 assess_catalyst_exhaustion.exhaustion_risk）")
    parser.add_argument("--ledger", default=None, help="竞价金额归档台账路径")
    parser.add_argument("--output", default=None, help="输出 JSON 文件（缺省打印到 stdout）")
    parser.add_argument("--verbose", action="store_true", help="输出逐次抓取日志")
    args = parser.parse_args(argv)

    symbols = [item.strip() for item in args.symbols.split(",") if item.strip()]
    if not symbols:
        parser.error("--symbols 至少包含一个非空代码或名称")
    server = _load_server()
    ledger = args.ledger or default_auction_ledger()
    clock = getattr(server, "_now_cn", lambda: datetime.now(CN_TZ))
    now = clock()
    as_of_date = now.strftime("%Y-%m-%d")
    previous_amounts = load_previous_auction_amounts(ledger, symbols, as_of_date)
    probe = build_probe(server, symbols, previous_amounts)
    attempts = capture_with_retries(probe, clock, time.sleep)

    amounts = {}
    for attempt in attempts:
        amounts.update((attempt.get("details") or {}).get("amounts") or {})
    appended = append_auction_amounts(ledger, as_of_date, amounts)

    resolution = resolve_auction_capture(
        attempts,
        deadline=AUCTION_ABORT_DEADLINE,
        now=clock().strftime("%H:%M:%S"),
    )
    fields = resolution["value"]["fields"]
    market_extreme = _is_market_extreme(fields) if resolution["value"]["resolved"] else False
    resolution = resolve_auction_capture(
        attempts,
        deadline=AUCTION_ABORT_DEADLINE,
        now=clock().strftime("%H:%M:%S"),
        market_extreme=market_extreme,
    )

    output = {
        "source": "stock-prompt-auction-capture",
        "as_of": clock().strftime("%Y-%m-%d %H:%M:%S %z"),
        "data_status": "ok" if resolution["value"]["resolved"] else "unavailable",
        "fields": fields,
        "field_sources": resolution["value"]["field_sources"],
        "missing": resolution["value"]["missing"],
        "next_action": resolution["value"]["next_action"],
        "abort_reason": resolution["value"]["abort_reason"],
        "market_extreme": market_extreme,
        "archived_amounts": appended,
        "traffic_light": None,
    }
    if resolution["value"]["resolved"]:
        traffic = calculate_auction_traffic_light(
            index_gap=fields["index_gap"],
            leader_gap=fields["leader_gap"],
            leader_amount_ratio=fields["leader_amount_ratio"],
            nuclear_count=fields["nuclear_count"],
            exhaustion_level=args.exhaustion_level,
        )
        output["traffic_light"] = traffic
        output["data_status"] = "ok" if traffic.get("status") == "complete" else "partial"
    if args.verbose:
        output["attempts"] = attempts

    text = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    # 未解析也是有效结论（⚪ 数据不足）；退出码保持 0，由输出 JSON 的 abort_reason 表达归因。
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
