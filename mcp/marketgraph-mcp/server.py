#!/usr/bin/env python3
"""
MarketGraph Financial MCP Server (Zero-Config, Protocol 1.0 Ready)
==================================================================
跨智能体通用 A 股金融数据 MCP 服务端 (Agent Plugins 1.0 标准)
- 零注册、免 Token、零第三方重依赖 (基于 Python 3.8+ 标准库)
- 主干直连腾讯证券 CDN (毫秒级实时盘口、估值、750日前复权K线、指数日K与ATR)
- 短线直连东方财富打板网关 (涨停池、连板天梯、炸板池与真实炸板率)
- 支持标准 JSON-RPC 2.0 stdio 协议 (兼容 Cursor / VS Code / Gemini / Claude)
"""

import sys
import json
import os
import time
import math
import re
import urllib.request
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
PROJECT_ROOT = next(
    (
        parent for parent in Path(__file__).resolve().parents
        if (parent / "registry.json").is_file() or (parent / ".stock-prompt-runtime.json").is_file()
    ),
    Path(__file__).resolve().parents[2],
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from marketgraph_mcp.cache import (
    CACHE_STORE, CACHE_TTL_SECONDS, HISTORICAL_CACHE_TTL_SECONDS,
    MAX_CACHE_ENTRIES, cleanup_expired_cache, make_cache_key,
    get_cached, set_cached, ttl_for_history,
)
from marketgraph_mcp.symbols import (
    INDEX_ALIASES, INDEX_NAME_TO_KEY, normalize_date_str, normalize_symbol,
    resolve_index_keys, resolve_symbol_by_name,
)
from marketgraph_mcp.schemas import AVAILABLE_TOOLS
from marketgraph_mcp.transport import (
    ALLOWED_HTTP_HOSTS, BREAKER_COOLDOWN_SECONDS, BREAKER_MAX_COOLDOWN_SECONDS,
    BREAKER_FAILURE_THRESHOLD,
    HOST_MIN_INTERVAL_SECONDS, MAX_HTTP_RESPONSE_BYTES, USER_AGENT,
    _HOST_FAILURE_STATE, _HOST_LAST_REQUEST, _breaker_check,
    _breaker_record_failure, _breaker_record_success, _throttle_host, http_get,
)
try:
    from tools.agent_tools import (
        evaluate_prediction_tool,
        load_artifact_tool,
        render_report_tool,
        save_artifact_tool,
    )
    from tools.data_gate import normalize_data_status
except ImportError:
    def _tools_not_available(*args, **kwargs):
        return {"data_status": "unavailable", "note": "Local tools module not available in this environment"}
    evaluate_prediction_tool = _tools_not_available
    load_artifact_tool = _tools_not_available
    render_report_tool = _tools_not_available
    save_artifact_tool = _tools_not_available

    def normalize_data_status(value):
        """仅当 tools 模块整体不可用时才回退；口径与 tools.data_gate 一致（只认 ok）。"""
        return "ok" if isinstance(value, str) and value.strip().lower() == "ok" else "unavailable"

try:
    from tools.calculations.stock import (
        assess_wyckoff_applicability,
        classify_stock_archetype,
        resolve_stock_data_mode,
        select_stock_model,
        summarize_seat_evidence,
        validate_position_context,
    )
except ImportError:
    def resolve_stock_data_mode(kline_bars, has_financials=True, is_event=False):
        return "full" if (kline_bars and len(kline_bars) >= 120) else "reduced"
    def classify_stock_archetype(**kwargs):
        return "trend"
    def select_stock_model(archetype, data_mode):
        return "wyckoff_trend"
    def assess_wyckoff_applicability(archetype, data_mode):
        return "applicable"
    def summarize_seat_evidence(seat_entries):
        return {}
    def validate_position_context(pos):
        return pos

try:
    from tools.calculations.market import (
        calculate_fake_positive_candle,
        calculate_promotion_rate,
        calculate_volume_deviation,
    )
    from tools.calculations.sector import calculate_sei_inputs
except ImportError:
    def calculate_fake_positive_candle(**kwargs):
        return {
            "value": "N/A", "formula_version": "fake-positive-candle-v1",
            "input_snapshot_id": "N/A", "missing": ["tools_module_unavailable"],
            "status": "unavailable",
        }

    def calculate_promotion_rate(*args, **kwargs):
        return {"value": "N/A", "formula_version": "promotion-rate-v1",
                "input_snapshot_id": "N/A", "missing": ["tools_module_unavailable"],
                "status": "unavailable"}

    def calculate_volume_deviation(*args, **kwargs):
        return {"value": "N/A", "formula_version": "volume-deviation-v1",
                "input_snapshot_id": "N/A", "missing": ["tools_module_unavailable"],
                "status": "unavailable"}

    def calculate_sei_inputs(*args, **kwargs):
        return {"value": "N/A", "formula_version": "sei-inputs-v1",
                "input_snapshot_id": "N/A", "missing": ["tools_module_unavailable"],
                "status": "unavailable"}

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

# -----------------------------------------------------------------------------
# 1. 基础配置与轻量内存缓存 (TTL Cache，防止频繁请求)
# -----------------------------------------------------------------------------
try:
    from zoneinfo import ZoneInfo

    _CN_TZ: Any = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001  zoneinfo 数据缺失时退回固定 +08:00
    _CN_TZ = timezone(timedelta(hours=8))


def _now_cn() -> datetime:
    """A 股交易时段统一时钟（Asia/Shanghai）。

    历史实现用 `datetime.now()`（服务器本地时区）却在信封里硬标 `+08:00`，且用它判断
    「是否当日」，服务器时区不是 Asia/Shanghai 时 `as_of` 与 `is_today` 都会错。
    """
    return datetime.now(_CN_TZ)


def _calendar_closed_dates(path_text: str) -> Tuple[frozenset, frozenset]:
    """读取交易日历中的休市日与完整覆盖年份；文件缺失/损坏时返回空集合（只做保守判定）。"""
    try:
        raw = json.loads(Path(path_text).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return frozenset(), frozenset()
    closed = {
        str(item).strip()[:10] for item in (raw.get("closed_dates") or [])
        if isinstance(item, str) and len(item.strip()) >= 10
    }
    years = set()
    for item in raw.get("covered_years") or []:
        try:
            years.add(int(item))
        except (TypeError, ValueError):
            continue
    return frozenset(closed), frozenset(years)


def _is_non_trading_day(compact_date: str) -> bool:
    """确定性判断周末/已登记休市日；日历未覆盖的年份只排除周末，不臆测节假日。

    这是数据层空池门禁的前提：周末或节假日网关返回的空池不是「0 家涨停/0 家炸板」的事实。
    """
    try:
        day = datetime.strptime(str(compact_date), "%Y%m%d").date()
    except (TypeError, ValueError):
        return False
    if day.weekday() >= 5:
        return True
    candidates: List[Path] = []
    override = os.environ.get("STOCK_PROMPT_TRADING_CALENDAR")
    if override:
        candidates.append(Path(override).expanduser())
    for parent in Path(__file__).resolve().parents:
        candidates.append(parent / "data" / "a_share_trading_calendar.json")
    for candidate in candidates:
        if candidate.is_file():
            closed, covered_years = _calendar_closed_dates(str(candidate))
            return day.year in covered_years and day.isoformat() in closed
    return False


def _previous_trading_day(day: date) -> date:
    """返回严格早于 day 的最近交易日；日历未覆盖年份仅按工作日近似。"""
    cursor = day - timedelta(days=1)
    for _ in range(30):
        if not _is_non_trading_day(cursor.strftime("%Y%m%d")):
            return cursor
        cursor -= timedelta(days=1)
    return day


def _live_fund_flow_date(now: Optional[datetime] = None) -> str:
    """实时资金流页面的数据归属日，而不是采集日。

    同花顺/东财/新浪的实时行业资金流页面没有交易日参数：开盘前与非交易日
    页面展示的是上一交易日收盘数据，盘中及收盘后展示当日数据。直接用
    `_now_cn().date()` 会把周日采集的周五快照标成周日，引发轮动证据包日期冲突。
    """
    now = now or _now_cn()
    day = now.date()
    minutes = now.hour * 60 + now.minute
    if minutes >= 9 * 60 + 30 and not _is_non_trading_day(day.strftime("%Y%m%d")):
        return day.isoformat()
    return _previous_trading_day(day).isoformat()


def safe_float(val: Any, default: Optional[float] = 0.0) -> Optional[float]:
    try:
        if val is None or str(val).strip() == "":
            return default
        return float(val)
    except (ValueError, TypeError):
        return default


def _wan_number(value: Any) -> Optional[float]:
    """把龙虎榜展示字段（如 '+2000.00 万' / '-12.50 万元'）解析为万元数值。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("万元", "").replace("万", "").replace("元", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def em_dc_rows(payload: Any) -> List[Dict[str, Any]]:
    """安全提取东财 datacenter 返回的 result.data 行。

    东财对「无记录」与「频控」都会返回 {"result": null}。历史实现
    `.get("result", {}).get("data", [])` 在 result 键存在而值为 None 时会抛
    AttributeError，使「未上榜 / 无记录」这一正常分支永远不可达。此处显式判空。
    """
    if not isinstance(payload, dict):
        return []
    result = payload.get("result")
    if not isinstance(result, dict):
        return []
    data = result.get("data")
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


# -----------------------------------------------------------------------------
# 2. 核心量化数据抓取与指标引擎 (腾讯证券 + 东方财富公开网关)
# -----------------------------------------------------------------------------
def breadth_red_ratio(breadth: Any) -> Optional[float]:
    """从市场广度信封中提取最新交易日的红盘率（%）。

    优先取精确全市场快照的 `red_rate`，缺失时由涨跌家数现算，均不可得返回 None。
    历史实现直接读取生产中从不存在的 `red_ratio` 键，恒取默认 50%，导致
    「指数涨但红盘率低」的二八分化冲突检测永不触发（死分支）。
    """
    if not isinstance(breadth, dict):
        return None
    snapshot = breadth.get("latest_exact_snapshot")
    if isinstance(snapshot, dict):
        value = safe_float(str(snapshot.get("red_rate", "")).rstrip("%"), None)
        if value is not None:
            return value
        up = safe_float(snapshot.get("up_count"), None)
        down = safe_float(snapshot.get("down_count"), None)
        if up is not None and down is not None and (up + down) > 0:
            return up / (up + down) * 100.0
    window = breadth.get("days_window")
    if isinstance(window, list) and window and isinstance(window[-1], dict):
        return safe_float(str(window[-1].get("red_rate", "")).rstrip("%"), None)
    return None


def normalize_date(value: Any) -> Optional[str]:
    """把 20261003 / 2026-10-03 / 2026-10-03 14:15:00 / 20261003141500 统一归一为 YYYY-MM-DD。"""
    if value is None:
        return None
    digits = "".join(ch for ch in str(value).strip() if ch.isdigit())
    if len(digits) < 8 or not 1990 <= int(digits[:4]) <= 2100:
        return None
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"


def index_latest_date(index_result: Any) -> Optional[str]:
    """从 fetch_index_kline 结果取最新交易日（各指数 payload 的 date 最大值）。

    历史实现读取并不存在的顶层 `latest_date`，使上下文信封的 data_date 静默回落为
    今天，任何历史查询都会被标注为当日数据。生产 payload 也没有顶层 `date`，真实
    日期在 `days[-1].date`，此处同时兼容两种形状。
    """
    if not isinstance(index_result, dict):
        return None
    indices = index_result.get("indices")
    if not isinstance(indices, dict):
        return None
    dates = []
    for item in indices.values():
        if not isinstance(item, dict):
            continue
        candidate = item.get("date")
        days = item.get("days")
        if candidate is None and isinstance(days, list) and days and isinstance(days[-1], dict):
            candidate = days[-1].get("date")
        normalized = normalize_date(candidate)
        if normalized:
            dates.append(normalized)
    return max(dates) if dates else None


def _core_result_ready(res: Any) -> bool:
    """核心子源严格判定：data_status 必须归一为 ok 且没有 error。

    partial/unavailable/缺失状态一律不得进入上下文的精确 payload，避免派生字段
    掩盖真实数据缺失。判定口径复用 tools.data_gate.normalize_data_status。
    """
    return (
        isinstance(res, dict)
        and normalize_data_status(res.get("data_status")) == "ok"
        and not res.get("error")
    )


def _build_index_payload(bars: List[Dict[str, Any]], name: str, ts_code: str,
                         requested_count: int) -> Optional[Dict[str, Any]]:
    """由指数日 K 计算逐日涨跌幅、ATR14、均线体系与 20 日高低。

    抽成独立函数，供 fetch_index_kline 与盘前证据包「剔除当日未完成 bar」复用，
    避免两处各写一套指标口径。
    """
    if not isinstance(bars, list) or len(bars) < 2:
        return None
    days = []
    for i in range(1, len(bars)):
        prev_close = bars[i - 1]["close"]
        cur = bars[i]
        if prev_close <= 0:
            continue
        days.append({
            "date": cur["date"],
            "open": cur["open"],
            "close": cur["close"],
            "high": cur["high"],
            "low": cur["low"],
            "change_pct": f"{((cur['close'] - prev_close) / prev_close * 100):+.2f}%",
        })
    if not days:
        return None

    closes_full = [b["close"] for b in bars]
    highs_full = [b["high"] for b in bars]
    lows_full = [b["low"] for b in bars]
    n_bars = len(bars)
    atr14 = None
    if n_bars >= 15:
        trs = []
        for i in range(n_bars - 14, n_bars):
            prev_close = closes_full[i - 1]
            trs.append(max(highs_full[i] - lows_full[i], abs(highs_full[i] - prev_close), abs(lows_full[i] - prev_close)))
        atr14 = round(sum(trs) / 14.0, 2)
    latest_close = closes_full[-1]

    def index_ma(window: int) -> Optional[float]:
        return round(sum(closes_full[-window:]) / window, 2) if n_bars >= window else None

    ma20_now = index_ma(20)
    ma20_change_pct_5d = None
    ma20_slope = None
    if n_bars >= 25 and ma20_now is not None:
        ma20_prev = sum(closes_full[-25:-5]) / 20.0
        if ma20_prev > 0:
            ma20_change_pct_5d = round((ma20_now - ma20_prev) / ma20_prev * 100.0, 3)
            ma20_slope = ("up" if ma20_change_pct_5d > 0.2
                          else "down" if ma20_change_pct_5d < -0.2 else "flat")

    extreme_window = min(20, n_bars)
    payload = {
        "name": name,
        "ts_code": ts_code,
        "days": days[-requested_count:],
        "latest_close": latest_close,
        "atr14": atr14,
        "atr14_pct": f"{(atr14 / latest_close * 100):.2f}%" if atr14 and latest_close > 0 else None,
        "ma5": index_ma(5),
        "ma20": ma20_now,
        "ma60": index_ma(60),
        "ma20_change_pct_5d": ma20_change_pct_5d,
        "ma20_slope": ma20_slope,
        "ma20_slope_basis": "MA20 相对 5 个交易日前的变化率，±0.2% 为阈值（>+0.2% up / <-0.2% down / 其余 flat）",
        "high_20d": max(highs_full[-extreme_window:]),
        "low_20d": min(lows_full[-extreme_window:]),
        # high_20d/low_20d 只有在窗口真实达到 20 根时才是「20 日高低」；
        # 历史实现窗口不足时仍用同名键，静默给出更短窗口的极值。
        "extreme_window_bars": extreme_window,
        "extreme_window_is_20d": extreme_window == 20,
        "bars_available": n_bars,
    }
    if extreme_window < 20:
        payload["extreme_window_note"] = (
            f"high_20d/low_20d 实际为最近 {extreme_window} 根 K 线极值（请求 count={requested_count}），不是 20 日高低"
        )
    return payload


def _restrict_index_result(index_result: Any, anchor: Optional[str]) -> Any:
    """剔除晚于锚点的指数 bar（盘前不得把当日未完成 bar 当作 T-1 收盘）。"""
    if not isinstance(index_result, dict) or not anchor:
        return index_result
    indices = index_result.get("indices")
    if not isinstance(indices, dict):
        return index_result
    trimmed = {}
    for key, item in indices.items():
        if not isinstance(item, dict):
            continue
        bars = [
            {"date": day.get("date"), "open": day.get("open"), "close": day.get("close"),
             "high": day.get("high"), "low": day.get("low")}
            for day in (item.get("days") or [])
            if normalize_date(day.get("date")) and normalize_date(day.get("date")) <= anchor
        ]
        payload = _build_index_payload(bars, item.get("name") or key, item.get("ts_code") or "", len(bars))
        if payload:
            trimmed[key] = payload
    if not trimmed:
        return index_result
    result = dict(index_result)
    result["indices"] = trimmed
    result["summary"] = "；".join(
        f"{v['name']} 最新 {v['days'][-1]['date']} {v['days'][-1]['change_pct']}"
        for v in trimmed.values()
    )
    if index_result.get("unavailable_indices"):
        result["data_status"] = "partial"
    return result


def _restrict_breadth_result(breadth: Any, anchor: Optional[str]) -> Any:
    """剔除晚于锚点的广度快照，避免盘前把当日盘中涨跌分布当作 T-1。"""
    if not isinstance(breadth, dict) or not anchor:
        return breadth
    result = dict(breadth)
    window = [
        row for row in (breadth.get("days_window") or [])
        if normalize_date(row.get("date")) and normalize_date(row.get("date")) <= anchor
    ]
    if window:
        result["days_window"] = window
    snapshot = breadth.get("latest_exact_snapshot")
    snapshot_date = normalize_date(snapshot.get("date")) if isinstance(snapshot, dict) else None
    if snapshot_date and snapshot_date > anchor:
        result.pop("latest_exact_snapshot", None)
        result["latest_exact_snapshot_note"] = (
            f"最新精确快照 {snapshot_date} 晚于证据锚点 {anchor}，已剔除"
        )
    return result


def fetch_stock_quote(symbol: str) -> Dict[str, Any]:
    """获取个股实时行情与估值指标"""
    ts_code = normalize_symbol(symbol)
    cache_key = f"quote_{ts_code}"
    cached = get_cached(cache_key)
    if cached:
        return cached

    url = f"https://qt.gtimg.cn/q={ts_code}"
    try:
        raw = http_get(url)
    except Exception as exc:
        return {"error": f"行情上游不可用: {type(exc).__name__}", "data_status": "unavailable"}
    if "~" not in raw:
        return {"error": f"未找到证券代码数据: {symbol}"}

    parts = raw.split("=")[1].strip('";\n').split("~")
    if len(parts) < 40:
        return {"error": f"行情数据格式不完整: {symbol}"}

    try:
        current_price = safe_float(parts[3], 0.0)
        yesterday_close = safe_float(parts[4], 0.0)
        open_price = safe_float(parts[5], 0.0)
        high_price = safe_float(parts[33], current_price) if len(parts) > 33 else current_price
        low_price = safe_float(parts[34], current_price) if len(parts) > 34 else current_price
        change_pct = safe_float(parts[32], 0.0) if len(parts) > 32 else 0.0
        turnover_rate = safe_float(parts[38], 0.0) if len(parts) > 38 else 0.0
        pe_ttm = safe_float(parts[39], None) if len(parts) > 39 else None
        pb = safe_float(parts[46], None) if len(parts) > 46 else None
        total_market_cap = safe_float(parts[45], None) if len(parts) > 45 else None  # 亿元
        float_market_cap = safe_float(parts[44], None) if len(parts) > 44 else None  # 亿元
        volume_hand = safe_float(parts[6], 0.0)  # 手
        turnover_amount = safe_float(parts[37], 0.0) if len(parts) > 37 else 0.0  # 万元
        turnover_billion = round(turnover_amount / 10000.0, 2)
        amplitude = safe_float(parts[43], 0.0) if len(parts) > 43 else 0.0
        # 容量中军特征: 流通市值/总市值 >= 200 亿且日成交额 >= 15 亿 (大额流动性承接)
        cap_val = float_market_cap if float_market_cap is not None else total_market_cap
        is_capacity_core = bool(cap_val is not None and cap_val >= 200.0 and turnover_billion >= 15.0)
        core_role_tag = "容量中军" if is_capacity_core else ("小盘高弹性" if cap_val is not None and cap_val < 50.0 else "常规标的")

        res = {
            "source": "P3_Tencent_Public_Gateway",
            "data_status": "ok",
            "symbol": symbol,
            "ts_code": ts_code,
            "name": parts[1] if len(parts) > 1 else symbol,
            "price": current_price,
            "change_pct": f"{change_pct:+.2f}%",
            "open": open_price,
            "close": current_price,
            "high": high_price,
            "low": low_price,
            "prev_close": yesterday_close,
            "turnover_rate": f"{turnover_rate:.2f}%",
            "amplitude": f"{amplitude:.2f}%",
            "volume_hand": volume_hand,
            "turnover_cny_wan": turnover_amount,
            "turnover_billion": turnover_billion,
            "pe_ttm": pe_ttm,
            "pb": pb,
            "total_market_cap_billion": total_market_cap,
            "float_market_cap_billion": float_market_cap,
            "is_capacity_core": is_capacity_core,
            "core_role_tag": core_role_tag,
            "as_of": parts[30] if len(parts) > 30 and len(parts[30]) >= 8 else _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
        }
        set_cached(cache_key, res)
        return res
    except Exception as e:
        return {"error": f"解析个股行情出错: {str(e)}"}


def _parse_tencent_quote_parts(symbol: str, ts_code: str, parts: List[str]) -> Optional[Dict[str, Any]]:
    """解析腾讯 qt.gtimg.cn 单行波浪线分隔字段为标准快照字典。"""
    if len(parts) < 38:
        return None
    current_price = safe_float(parts[3], 0.0)
    yesterday_close = safe_float(parts[4], 0.0)
    open_price = safe_float(parts[5], 0.0)
    high_price = safe_float(parts[33], current_price) if len(parts) > 33 else current_price
    low_price = safe_float(parts[34], current_price) if len(parts) > 34 else current_price
    change_pct = safe_float(parts[32], None) if len(parts) > 32 else None
    if change_pct is None and yesterday_close > 0 and current_price > 0:
        change_pct = round((current_price - yesterday_close) / yesterday_close * 100.0, 2)
    turnover_rate = safe_float(parts[38], 0.0) if len(parts) > 38 else 0.0
    turnover_amount = safe_float(parts[37], 0.0) if len(parts) > 37 else 0.0
    turnover_billion = round(turnover_amount / 10000.0, 2)
    total_market_cap = safe_float(parts[45], None) if len(parts) > 45 else None
    float_market_cap = safe_float(parts[44], None) if len(parts) > 44 else None
    cap_val = float_market_cap if float_market_cap is not None else total_market_cap
    is_capacity_core = bool(cap_val is not None and cap_val >= 200.0 and turnover_billion >= 15.0)
    core_role_tag = "容量中军" if is_capacity_core else ("小盘高弹性" if cap_val is not None and cap_val < 50.0 else "常规标的")
    raw_ts = parts[30].strip() if len(parts) > 30 else ""
    quote_date = normalize_date(raw_ts[:8]) if len(raw_ts) >= 8 and raw_ts[:8].isdigit() else None
    return {
        "symbol": symbol,
        "code": parts[2] if len(parts) > 2 else symbol,
        "ts_code": ts_code,
        "name": parts[1] if len(parts) > 1 else symbol,
        "price": current_price,
        "prev_close": yesterday_close,
        "open": open_price,
        "high": high_price,
        "low": low_price,
        "change_pct": change_pct,
        "turnover_rate": round(turnover_rate, 2),
        "turnover_billion": turnover_billion,
        "total_market_cap_billion": total_market_cap,
        "float_market_cap_billion": float_market_cap,
        "is_capacity_core": is_capacity_core,
        "core_role_tag": core_role_tag,
        "date": quote_date,
        "as_of": raw_ts or _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
    }


def fetch_batch_quotes(symbols: List[str], chunk_size: int = 40) -> Dict[str, Dict[str, Any]]:
    """通过腾讯 qt.gtimg.cn 批量接口一次获取多只个股最新行情快照。"""
    results: Dict[str, Dict[str, Any]] = {}
    if not symbols:
        return results
    unique_pairs: List[Tuple[str, str]] = []
    seen: set = set()
    for sym in symbols:
        clean = str(sym or "").strip()
        if not clean:
            continue
        ts_code = normalize_symbol(clean)
        if ts_code in seen:
            continue
        seen.add(ts_code)
        unique_pairs.append((clean, ts_code))

    for idx in range(0, len(unique_pairs), max(1, chunk_size)):
        batch = unique_pairs[idx:idx + max(1, chunk_size)]
        code_to_sym = {ts: orig for orig, ts in batch}
        url = f"https://qt.gtimg.cn/q={','.join(ts for _, ts in batch)}"
        try:
            raw = http_get(url, timeout=5, encoding="gbk")
        except Exception:
            continue
        for line in raw.splitlines():
            if "=" not in line or "~" not in line:
                continue
            prefix, body = line.split("=", 1)
            ts_key = prefix.strip().removeprefix("v_")
            parts = body.strip('";\n\r ').split("~")
            orig_sym = code_to_sym.get(ts_key, ts_key)
            parsed = _parse_tencent_quote_parts(orig_sym, ts_key, parts)
            if parsed:
                results[parsed["code"]] = parsed
                results[ts_key] = parsed
    return results


def fetch_index_daily_bars(ts_code: str, count: int) -> List[Dict[str, Any]]:
    """
    拉取指数日K原始序列 (多取1根用于计算首日涨跌幅)
    指数无复权概念，腾讯网关对指数代码返回 day 键 (个股才是 qfqday)
    """
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={ts_code},day,,,{count + 1},qfq"
    raw = http_get(url)
    data = json.loads(raw)
    root = data.get("data", {}).get(ts_code, {})
    bars_raw = root.get("day") or []
    bars = []
    for row in bars_raw[-(count + 1):]:
        if len(row) >= 6:
            bars.append({
                "date": str(row[0]),
                "open": float(row[1]),
                "close": float(row[2]),
                "high": float(row[3]),
                "low": float(row[4]),
                "volume": float(row[5]),
            })
    return bars


def fetch_index_kline(indices: Optional[List[str]] = None, count: int = 21) -> Dict[str, Any]:
    """
    获取核心指数 (上证指数/深证成指/创业板指/中证全指/沪深300) 最近 N 个交易日的收盘与逐日涨跌幅
    直供 sector-rotation 全窗口指数强弱判别、daily-review 大盘定调与 stock-analysis L4 宽基基准
    (count 支持 130, 覆盖 L4 的 120 日相对强度窗口),
    弥补个股K线网关无法解析指数代码 (000001 会被解析为平安银行) 的确定性缺口

    默认 `count=21`：少于 21 根时 `atr14` / `ma20` 必然为 null，而 ATR14 是 Z_ATR 判档与
    R1/S1 空间点位的必需输入。历史默认 5（6 根）导致盘中原子路径拿到全空的技术指标。
    """
    if not isinstance(count, int) or not 2 <= count <= 130:
        return {"error": "count 必须是 2 至 130 的整数", "data_status": "unavailable"}
    keys = resolve_index_keys(indices)
    if not keys:
        return {"error": "未识别到有效指数 (支持 SHCI/SZCI/CYB/CSIALL/HS300 或中文别名)", "data_status": "unavailable"}

    result: Dict[str, Any] = {}
    failures: List[str] = []
    for key in keys:
        ts_code, name = INDEX_ALIASES[key]
        cache_key = f"index_kline_{ts_code}_{count}"
        cached = get_cached(cache_key)
        if cached:
            result[key] = cached
            continue
        try:
            bars = fetch_index_daily_bars(ts_code, count)
            payload = _build_index_payload(bars, name, ts_code, count)
            if payload is None:
                raise ValueError("K线根数不足或涨跌幅序列为空")
            set_cached(cache_key, payload, ttl=600)
            result[key] = payload
        except Exception:
            failures.append(name)

    if not result:
        return {
            "source": "P3_Tencent_Index_Kline",
            "data_status": "unavailable",
            "error": f"指数日K全部获取失败: {', '.join(failures) or '未知'}",
        }
    res = {
        "source": "P3_Tencent_Index_Kline",
        "data_status": "ok" if not failures else "partial",
        "indices": result,
        "summary": "；".join(
            f"{v['name']} 最新 {v['days'][-1]['date']} {v['days'][-1]['change_pct']}"
            for v in result.values()
        ),
    }
    if failures:
        res["unavailable_indices"] = failures
    return res


def aggregate_daily_to_weekly(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    在内存中将前复权日K线无损聚合成周K线（0ms网络开销），计算周线均线系统与多周期共振趋势
    """
    if not bars:
        return {"data_status": "insufficient_data"}

    from collections import OrderedDict
    weeks_dict = OrderedDict()

    for bar in bars:
        date_str = bar.get("date", "")
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            iso_year, iso_week, _ = dt.isocalendar()
            key = (iso_year, iso_week)
        except Exception:
            key = date_str[:7]

        if key not in weeks_dict:
            weeks_dict[key] = []
        weeks_dict[key].append(bar)

    weekly_bars = []
    for key, day_list in weeks_dict.items():
        w_open = day_list[0]["open"]
        w_close = day_list[-1]["close"]
        w_high = max(d["high"] for d in day_list)
        w_low = min(d["low"] for d in day_list)
        w_vol = sum(d["volume"] for d in day_list)
        w_date = day_list[-1]["date"]
        weekly_bars.append({
            "date": w_date,
            "open": round(w_open, 2),
            "close": round(w_close, 2),
            "high": round(w_high, 2),
            "low": round(w_low, 2),
            "volume": round(w_vol, 2),
        })

    num_weeks = len(weekly_bars)
    if num_weeks == 0:
        return {"data_status": "insufficient_data"}

    w_closes = [wb["close"] for wb in weekly_bars]
    latest_w_close = w_closes[-1]

    # 周均线: MA10 (约50日线，中期波段趋势) / MA30 (约150日线，大级别牛熊分水岭)
    weekly_ma10 = round(sum(w_closes[-10:]) / 10.0, 2) if num_weeks >= 10 else None
    weekly_ma30 = round(sum(w_closes[-30:]) / 30.0, 2) if num_weeks >= 30 else None

    # 周线趋势状态判定
    if weekly_ma10 and weekly_ma30:
        if latest_w_close >= weekly_ma10 and weekly_ma10 >= weekly_ma30:
            weekly_alignment = "BULLISH_UPTREND"  # 周线多头排列，主升大趋势
        elif latest_w_close <= weekly_ma10 and weekly_ma10 <= weekly_ma30:
            weekly_alignment = "BEARISH_DOWNTREND"  # 周线空头排列，下行大趋势
        elif latest_w_close >= weekly_ma10 and weekly_ma10 < weekly_ma30:
            weekly_alignment = "REBOUND_TESTING_RESISTANCE"  # 周线超跌反弹，测试长期均线阻力
        else:
            weekly_alignment = "CONSOLIDATION"  # 周线震荡整理
    else:
        weekly_alignment = "NEUTRAL"

    # 周线高低区间 (近52周 / 约1年)
    w52_high = max([wb["high"] for wb in weekly_bars[-min(52, num_weeks):]])
    w52_low = min([wb["low"] for wb in weekly_bars[-min(52, num_weeks):]])

    return {
        "total_weeks": num_weeks,
        "latest_week_date": weekly_bars[-1]["date"],
        "latest_week_close": latest_w_close,
        "weekly_ma10": weekly_ma10,
        "weekly_ma30": weekly_ma30,
        "weekly_alignment": weekly_alignment,
        "bias_weekly_ma10": f"{((latest_w_close - weekly_ma10) / weekly_ma10 * 100):+.2f}%" if weekly_ma10 else "N/A",
        "bias_weekly_ma30": f"{((latest_w_close - weekly_ma30) / weekly_ma30 * 100):+.2f}%" if weekly_ma30 else "N/A",
        "high_52_weeks": w52_high,
        "low_52_weeks": w52_low,
        "summary": f"周线共振: 覆盖 {num_weeks} 周; 趋势定调: {weekly_alignment}; MA10: {weekly_ma10}, MA30: {weekly_ma30}",
    }


def compute_wyckoff_signals(
    bars: List[Dict[str, Any]],
    ma20: float,
    ma50: float,
    ma120: Optional[float],
    ma250: Optional[float],
    ma500: Optional[float],
    atr14: float,
    latest_close: float,
    bias_ma20: float,
    high_year: float,
    low_year: float,
    high_3y: float,
    low_3y: float,
    weekly_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """预计算三层威科夫时空模型（3年宏观大周期 + 周线共振大势 + 60日微观交易区间与量价触发），消除大模型数值对比幻觉"""
    valid_count = len(bars)
    if valid_count < 20:
        return {"data_status": "insufficient_bars"}

    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    volumes = [b["volume"] for b in bars]

    vol_ma20 = sum(volumes[-20:]) / 20.0
    latest_vol = volumes[-1]
    latest_high = highs[-1]
    latest_low = lows[-1]
    bar_range = latest_high - latest_low if latest_high > latest_low else 0.01

    # 1. 宏观威科夫大周期定调 (Macro Wyckoff Phase, 结合 3年大时空坐标与 MA250/MA500)
    range_3y = high_3y - low_3y if high_3y > low_3y else 1.0
    percentile_3y = round((latest_close - low_3y) / range_3y * 100, 1)

    year_range = high_year - low_year if high_year > low_year else 1.0
    year_percentile = round((latest_close - low_year) / year_range * 100, 1)

    bias_ma250 = round((latest_close - ma250) / ma250 * 100, 2) if ma250 else None
    bias_ma120 = round((latest_close - ma120) / ma120 * 100, 2) if ma120 else None
    bias_ma500 = round((latest_close - ma500) / ma500 * 100, 2) if ma500 else None

    macro_note = None
    if ma250 and ma500:
        if latest_close >= ma250 and ma250 >= ma500 * 0.98 and percentile_3y >= 50.0:
            macro_phase = "STAGE_2_MACRO_MARKUP_BULLISH"  # 站稳年线与两年线之上，3年大级别牛市主升
        elif latest_close <= ma250 and ma250 <= ma500 * 1.02 and percentile_3y <= 40.0:
            if percentile_3y <= 20.0:
                macro_phase = "STAGE_1_MACRO_ACCUMULATION"  # 3年历史大底部吸筹区 (铁底沉淀蓄势)
            else:
                macro_phase = "STAGE_4_MACRO_MARKDOWN_BEARISH"  # 3年大级别空头阴跌通道 (年线/两年线强压)
        elif percentile_3y <= 25.0:
            macro_phase = "STAGE_1_MACRO_ACCUMULATION"  # 3年周期极度低估与大吸筹区
        elif percentile_3y >= 85.0:
            macro_phase = "STAGE_3_MACRO_DISTRIBUTION"  # 3年高位筹码派发区 (天花板筑顶风险)
        else:
            macro_phase = "STAGE_REACCUMULATION_OR_CONSOLIDATION"  # 3年中继箱体震荡整理
    elif ma250:
        if latest_close >= ma250 and year_percentile >= 50.0:
            macro_phase = "STAGE_2_MARKUP_BULLISH"
        elif latest_close <= ma250 and year_percentile <= 40.0:
            macro_phase = "STAGE_1_MACRO_ACCUMULATION" if percentile_3y <= 25.0 else "STAGE_4_MARKDOWN_BEARISH"
        elif percentile_3y <= 25.0:
            macro_phase = "STAGE_1_MACRO_ACCUMULATION"
        elif percentile_3y >= 80.0:
            macro_phase = "STAGE_3_MACRO_DISTRIBUTION"
        else:
            macro_phase = "STAGE_REACCUMULATION_OR_CONSOLIDATION"
    else:
        # 无年线（有效K线不足 200 根）时，所谓「3年分位」并非真实 3 年窗口，证据不可靠。
        # 旧实现默认返回 STAGE_2_MARKUP_BULLISH（牛市主升），属乐观默认值：
        # 在缺少年线/两年线证据时不得断言大级别主升，改为显式标注不可判定。
        macro_phase = "STAGE_UNKNOWN_INSUFFICIENT_LONG_TERM"
        macro_note = "有效K线不足 200 根，缺少年线/两年线证据，宏观大周期阶段不可判定"

    # 2. 中微观局部交易区间 (Trading Range, 观察近 60 日震荡箱体)
    tr_window = min(60, valid_count)
    tr_high = max(highs[-tr_window:])
    tr_low = min(lows[-tr_window:])
    tr_span = tr_high - tr_low if tr_high > tr_low else 1.0
    tr_position_pct = round((latest_close - tr_low) / tr_span * 100, 1)

    if tr_position_pct <= 20.0:
        tr_location = "AT_SUPPORT_ICE"  # 紧贴近 60 日支撑冰线
    elif tr_position_pct >= 80.0:
        tr_location = "AT_RESISTANCE_CREEK"  # 紧贴近 60 日阻力跨溪线
    else:
        tr_location = "MID_RANGE"  # 处于交易区间中轴震荡

    # 3. 量价微观触发 (Spring / UT / 地量 / 放量)
    volume_dry_up = latest_vol < (vol_ma20 * 0.60)  # 地量：低于20日均量60%
    volume_expansion = latest_vol > (vol_ma20 * 1.80)  # 放量：高于20日均量1.8倍
    vol_ratio_to_ma20 = round(latest_vol / vol_ma20, 2) if vol_ma20 > 0 else 1.0

    min_prev_10_low = min(lows[-11:-1]) if len(lows) >= 11 else min(lows)
    lower_shadow = min(latest_close, bars[-1]["open"]) - latest_low
    spring_detected = bool(
        (latest_low < min_prev_10_low)
        and (lower_shadow / bar_range >= 0.50)
        and (latest_close > latest_low + bar_range * 0.40)
    )

    max_prev_10_high = max(highs[-11:-1]) if len(highs) >= 11 else max(highs)
    upper_shadow = latest_high - max(latest_close, bars[-1]["open"])
    upthrust_detected = bool(
        (latest_high >= max_prev_10_high)
        and (upper_shadow / bar_range >= 0.50)
        and (latest_close < latest_high - bar_range * 0.40)
    )

    recent_10_high = max(highs[-10:])
    recent_10_low = min(lows[-10:])
    range_10 = recent_10_high - recent_10_low
    absorption_detected = bool((range_10 <= 3.0 * atr14) and (latest_close >= ma20 * 0.97))

    # 4. 均线乖离状态
    if bias_ma20 > 12.0:
        bias_status = "OVERHEAT_OVERBOUGHT"  # 严重正乖离过热
    elif bias_ma20 < -12.0:
        bias_status = "DEEP_OVERSOLD"  # 严重负乖离超跌
    else:
        bias_status = "NORMAL_RANGE"

    weekly_summary_str = weekly_info.get("summary", "") if weekly_info else ""

    return {
        "macro_wyckoff_phase": macro_phase,
        "macro_phase_note": macro_note,
        "percentile_3y": f"{percentile_3y}%",
        "year_price_percentile": f"{year_percentile}%",
        "bias_ma500": f"{bias_ma500:+.2f}%" if bias_ma500 is not None else "N/A",
        "bias_ma250": f"{bias_ma250:+.2f}%" if bias_ma250 is not None else "N/A",
        "bias_ma120": f"{bias_ma120:+.2f}%" if bias_ma120 is not None else "N/A",
        "trading_range_60d": {
            "tr_high": tr_high,
            "tr_low": tr_low,
            "tr_position": f"{tr_position_pct}%",
            "tr_location": tr_location,
        },
        "micro_signals": {
            "volume_dry_up": volume_dry_up,
            "volume_expansion": volume_expansion,
            "vol_ratio_to_ma20": vol_ratio_to_ma20,
            "spring_detected": spring_detected,
            "upthrust_detected": upthrust_detected,
            "absorption_detected": absorption_detected,
            "bias_status": bias_status,
        },
        "summary": (
            f"宏观阶段: {macro_phase} (3年分位: {percentile_3y}%, 1年分位: {year_percentile}%, 年线乖离: {bias_ma250 if bias_ma250 is not None else 'N/A'}%, 两年线乖离: {bias_ma500 if bias_ma500 is not None else 'N/A'}%); "
            f"60日箱体: {tr_location} ({tr_position_pct}%位置); "
            f"量能: {'地量萎缩' if volume_dry_up else ('放量异动' if volume_expansion else '量能平稳')}({vol_ratio_to_ma20}x MA20); "
            f"形态: {'[Spring测试]' if spring_detected else ''}{'[UT假突破风险]' if upthrust_detected else ''}{'[筹码紧凑吸收]' if absorption_detected else ''}{'无异常形态' if not (spring_detected or upthrust_detected or absorption_detected) else ''}"
            + (f"; {weekly_summary_str}" if weekly_summary_str else "")
        ),
    }


def _window_return_pct(closes: List[float], window: int) -> Optional[float]:
    """计算 N 个交易日区间涨幅（收盘 vs window 个交易日前收盘），序列不足时退化为可得区间。

    与 `_sector_return` 采用完全一致的基期口径（`closes[-(w+1)]`），避免个股与板块
    同名字段相差一个交易日造成跨标的比较的系统性偏差。
    """
    n = len(closes)
    w = min(window, n - 1)
    if w <= 0:
        return None
    base = closes[-(w + 1)]
    return ((closes[-1] - base) / base * 100) if base > 0 else None


def fetch_stock_kline(symbol: str, count: int = 750, compact: bool = True) -> Dict[str, Any]:
    """
    获取 750 日 (约3年) 前复权日K线、全套均线矩阵 (MA20/50/120/250/500)、3年宏观时空坐标、内存周线共振与双层威科夫模型
    默认开启 compact=True 瘦身模式（保留3年宏观全景指标、周线共振趋势与最近30日微观K线），供 full/reduced/event 数据模式裁定
    """
    ts_code = normalize_symbol(symbol)
    cache_key = f"kline_{ts_code}_{count}_{compact}"
    cached = get_cached(cache_key)
    if cached:
        return cached

    if not isinstance(count, int) or not 20 <= count <= 800:
        return {"error": "count 必须是 20 至 800 的整数", "data_status": "unavailable"}
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={ts_code},day,,,{count},qfq"
    try:
        raw = http_get(url)
        data = json.loads(raw)
        root = data.get("data", {}).get(ts_code, {})
        # 仅接受明确返回的前复权序列，不能以未复权序列伪装通过硬门槛。
        bars_raw = root.get("qfqday") or []
        if not bars_raw:
            return {"error": f"未获取到前复权 K 线序列: {symbol}", "data_status": "unavailable"}

        # 格式化每根 K 线: [日期, 开盘, 收盘, 最高, 最低, 成交量]
        bars = []
        for row in bars_raw[-count:]:
            if len(row) >= 6:
                bars.append({
                    "date": str(row[0]),
                    "open": float(row[1]),
                    "close": float(row[2]),
                    "high": float(row[3]),
                    "low": float(row[4]),
                    "volume": float(row[5]),
                })

        valid_count = len(bars)
        if valid_count == 0:
            return {"error": "有效 K 线数量为 0"}

        closes = [b["close"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]

        # 计算全周期均线矩阵: MA20 / MA50 / MA120 (半年线) / MA250 (年线) / MA500 (两年线)
        # 除数必须取 min(窗口, valid_count)：有效K线不足满窗口时用满窗口值作除数会系统性低估均线。
        ma20 = sum(closes[-20:]) / min(20, valid_count) if valid_count >= 5 else closes[-1]
        ma50 = sum(closes[-50:]) / min(50, valid_count) if valid_count >= 10 else closes[-1]
        ma120 = round(sum(closes[-120:]) / min(120, valid_count), 2) if valid_count >= 100 else None
        ma250 = round(sum(closes[-250:]) / min(250, valid_count), 2) if valid_count >= 200 else None
        ma500 = round(sum(closes[-500:]) / min(500, valid_count), 2) if valid_count >= 400 else None

        latest_close = closes[-1]
        bias_ma20 = (latest_close - ma20) / ma20 * 100 if ma20 else 0.0
        bias_ma50 = (latest_close - ma50) / ma50 * 100 if ma50 else 0.0

        # 计算 ATR(14) 真实波幅
        trs = []
        for i in range(1, valid_count):
            h = highs[i]
            l = lows[i]
            prev_c = closes[i - 1]
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            trs.append(tr)
        atr14 = sum(trs[-14:]) / min(14, len(trs)) if trs else (highs[-1] - lows[-1])

        # 3年历史高低区间 (750根日线) 与 1年高低区间 (250根)
        high_3y = max(highs[-min(750, valid_count):])
        low_3y = min(lows[-min(750, valid_count):])
        high_year = max(highs[-min(250, valid_count):])
        low_year = min(lows[-min(250, valid_count):])

        # 内存无损聚合周线多周期共振体系
        weekly_analysis = aggregate_daily_to_weekly(bars)

        # 量能结构: 20日量比与120日量能分位 (盘中时当日成交量为未完成值)
        volumes = [b["volume"] for b in bars]
        latest_vol = volumes[-1]
        vol_20_mean = sum(volumes[-20:]) / min(20, valid_count) if valid_count >= 5 else latest_vol
        volume_ratio_20d = round(latest_vol / vol_20_mean, 2) if vol_20_mean and vol_20_mean > 0 else None
        vol_window = volumes[-min(120, valid_count):]
        if latest_vol and latest_vol > 0 and vol_window:
            volume_percentile_120d = round(sum(1 for v in vol_window if v <= latest_vol) / len(vol_window) * 100.0, 1)
        else:
            volume_percentile_120d = None

        # 预计算三层威科夫宏观与微观信号
        wyckoff_signals = compute_wyckoff_signals(
            bars, ma20, ma50, ma120, ma250, ma500, atr14, latest_close, bias_ma20,
            high_year, low_year, high_3y, low_3y, weekly_analysis
        )

        ret_5d = _window_return_pct(closes, 5)
        ret_20d = _window_return_pct(closes, 20)
        res = {
            "source": "P3_Tencent_QFQ_KLine",
            "data_status": "ok",
            "adjustment": "qfq",
            "symbol": symbol,
            "ts_code": ts_code,
            "valid_bars": valid_count,
            "hard_gate_passed": valid_count >= 120,
            "compact_mode": compact,
            "latest_date": bars[-1]["date"],
            "latest_close": latest_close,
            "ma20": round(ma20, 2),
            "ma50": round(ma50, 2),
            "ma120_half_year": ma120,
            "ma250_year_line": ma250,
            "ma500_2year_line": ma500,
            "bias_ma20": f"{bias_ma20:+.2f}%",
            "bias_ma50": f"{bias_ma50:+.2f}%",
            "bias_ma250_year": wyckoff_signals["bias_ma250"],
            "bias_ma500_2year": wyckoff_signals["bias_ma500"],
            "atr14": round(atr14, 2),
            "atr14_pct": f"{(atr14 / latest_close * 100):.2f}%",
            "high_120": max(highs[-min(120, valid_count):]),
            "low_120": min(lows[-min(120, valid_count):]),
            "high_year": high_year,
            "low_year": low_year,
            "high_3y": high_3y,
            "low_3y": low_3y,
            "percentile_3y": wyckoff_signals["percentile_3y"],
            "recent_5d_return": f"{ret_5d:+.2f}%" if ret_5d is not None else "N/A",
            "recent_20d_return": f"{ret_20d:+.2f}%" if ret_20d is not None else "N/A",
            "volume_ratio_20d": volume_ratio_20d,
            "volume_percentile_120d": volume_percentile_120d,
            "weekly_timeframe": weekly_analysis,
            "wyckoff_multi_timeframe": wyckoff_signals,
            "bars_summary": f"已检验 {valid_count} 根前复权日K线 (覆盖3年宏观时空，含MA120/MA250/MA500均线矩阵及周线共振)，可供数据模式裁定" + (" [精简视图：附最近30/60日K线]" if compact else " [完整视图：附全量K线]"),
        }

        # Token 瘦身模式：精简模式附最近 30 根与 60 根 K 线（60 根供模型独立判定交易区间/威科夫适用性）
        if compact:
            res["recent_30_bars"] = bars[-min(30, valid_count):]
            res["recent_60_bars"] = bars[-min(60, valid_count):]
        else:
            res["bars"] = bars

        set_cached(cache_key, res, ttl=CACHE_TTL_SECONDS * 2)
        return res
    except Exception as exc:
        return {"error": f"获取或解析前复权日K线出错: {type(exc).__name__}", "data_status": "unavailable"}


EM_UT = "7eea3edcaed734bea9cbfc24409ed989"
EM_DPT = "wz.ztzt"


def fetch_em_index_daily(secid: str, n: int) -> List[Dict[str, Any]]:
    """
    拉取东财指数日K序列 (含成交额，用于历史交易日的指数涨跌幅与两市成交额备源回补)
    fields2 顺序: f51日期, f52开, f53收, f54高, f55低, f56量, f57成交额(元)
    """
    url = (
        "/api/qt/stock/kline/get?secid=" + secid
        + f"&klt=101&fqt=0&lmt={n}&end=20500101"
        + "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
    )
    raw = em_kline_get(url, timeout=5)
    klines = (json.loads(raw).get("data") or {}).get("klines") or []
    out = []
    for line in klines[-n:]:
        parts = line.split(",")
        if len(parts) >= 7:
            out.append({
                "date": parts[0],
                "close": safe_float(parts[2], 0.0),
                "amount_yuan": safe_float(parts[6], 0.0),
            })
    return out


def fetch_ths_index_daily(ths_code: str, n: int) -> List[Dict[str, Any]]:
    """
    拉取同花顺指数日K序列 (含成交额，作为历史交易日两市成交额与涨跌幅的默认主源)
    典型代码: zs_1A0001 (上证指数), zs_399106 (深证综指)
    fields 顺序: 日期, 开, 高, 低, 收, 量, 成交额(元)...
    """
    cache_key = make_cache_key("ths_index_daily", code=ths_code, count=n)
    cached = get_cached(cache_key)
    if cached:
        return cached
    url = f"https://d.10jqka.com.cn/v6/line/{ths_code}/01/last.js"
    raw = http_get(url, timeout=5, encoding="gbk")
    if "(" not in raw or ")" not in raw:
        return []
    data_str = raw[raw.index("(") + 1: raw.rindex(")")]
    obj = json.loads(data_str)
    parts = [b for b in str(obj.get("data") or "").split(";") if b]
    out: List[Dict[str, Any]] = []
    for p in parts:
        fields = p.split(",")
        if len(fields) < 7:
            continue
        d = fields[0].strip()
        fmt_date = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else d
        close_val = safe_float(fields[4], None)
        if close_val is None or close_val <= 0:
            continue
        # 盘前/停牌占位行可能只填收或昨收而无开高低/成交额，空串不得伪装成 0 成交额
        amount_val = safe_float(fields[6], None)
        open_val = safe_float(fields[1], None)
        high_val = safe_float(fields[2], None)
        low_val = safe_float(fields[3], None)
        if open_val is None and high_val is None and low_val is None and (amount_val is None or amount_val <= 0):
            continue
        out.append({
            "date": fmt_date,
            "close": close_val,
            "amount_yuan": amount_val if (amount_val is not None and amount_val > 0) else None,
        })
    result = out[-n:] if n > 0 else out
    if result:
        set_cached(cache_key, result, ttl=ttl_for_history(result[-1]["date"], live=True))
    return result


def fetch_market_sentiment(date_str: Optional[str] = None) -> Dict[str, Any]:
    """
    获取全市场情绪与量能总定调 (涨停数、炸板数、精确全市场炸板率、两市总成交额)
    直供 daily-review L1 情绪引擎与 market-prediction E4 量价簇
    历史日期的指数涨跌幅与成交额取自指数日K，不再混入实时快照
    """
    norm_date = normalize_date_str(date_str) if date_str else None
    if date_str and not norm_date:
        return {"error": "date_str 必须为 YYYYMMDD 或 YYYY-MM-DD", "data_status": "unavailable"}
    compact_date = norm_date.replace("-", "") if norm_date else _now_cn().strftime("%Y%m%d")
    is_today = compact_date == _now_cn().strftime("%Y%m%d")
    if _is_non_trading_day(compact_date):
        return {
            "source": "P3_Public_Financial_Gateways",
            "data_status": "unavailable",
            "date": compact_date,
            "error": f"{compact_date} 非交易日（周末或休市日），涨停/炸板/跌停池空数据不得视为 0 家事实",
            "reason": "non_trading_day",
        }

    cache_key = make_cache_key("sentiment", as_of=norm_date, date=compact_date)
    cached = get_cached(cache_key)
    if cached:
        return cached

    # 1. 抓取东方财富公开打板专题池 (免密 CDN)
    # 抓取失败的池保持 None，不得留在 0 伪装成「0 家涨停/0 家跌停、封单 0 亿」的事实。
    zt_count: Optional[int] = None
    zb_count: Optional[int] = None
    dt_count: Optional[int] = None
    max_height: Optional[int] = None
    # 跌停池扩展指标：封单资金(元)、单只最大封单、开盘即封死的一字跌停近似家数
    dt_sealed_amount_yuan: Optional[float] = None
    dt_max_sealed_yuan: Optional[float] = None
    dt_nuclear_approx: Optional[int] = None
    unavailable_sources: List[str] = []

    try:
        # 涨停池
        zt_url = f"https://push2ex.eastmoney.com/getTopicZTPool?ut={EM_UT}&dpt={EM_DPT}&Pageindex=0&pagesize=500&sort=fbt:asc&date={compact_date}"
        zt_data = json.loads(http_get(zt_url, timeout=4)).get("data", {}).get("pool", [])
        zt_count = len(zt_data)
        max_height = max([int(x.get("lbc", 1) or 1) for x in zt_data]) if zt_data else 0
    except Exception as exc:
        unavailable_sources = [f"涨停池: {type(exc).__name__}"]

    try:
        # 炸板池
        zb_url = f"https://push2ex.eastmoney.com/getTopicZBPool?ut={EM_UT}&dpt={EM_DPT}&Pageindex=0&pagesize=500&sort=fbt:asc&date={compact_date}"
        zb_data = json.loads(http_get(zb_url, timeout=4)).get("data", {}).get("pool", [])
        zb_count = len(zb_data)
    except Exception as exc:
        unavailable_sources.append(f"炸板池: {type(exc).__name__}")

    try:
        # 跌停池（fund=封单资金；fbt=首次封板时间，09:25 即封死近似为一字跌停/核按钮）
        dt_url = f"https://push2ex.eastmoney.com/getTopicDTPool?ut={EM_UT}&dpt={EM_DPT}&Pageindex=0&pagesize=500&sort=fund:asc&date={compact_date}"
        dt_data = json.loads(http_get(dt_url, timeout=4)).get("data", {}).get("pool", [])
        dt_count = len(dt_data)
        dt_sealed_amount_yuan = 0.0
        dt_max_sealed_yuan = 0.0
        dt_nuclear_approx = 0
        for item in dt_data:
            fund = safe_float(item.get("fund"), 0.0) or 0.0
            dt_sealed_amount_yuan += fund
            dt_max_sealed_yuan = max(dt_max_sealed_yuan, fund)
            if str(item.get("fbt", "")).startswith("09:25"):
                dt_nuclear_approx += 1
    except Exception as exc:
        unavailable_sources.append(f"跌停池: {type(exc).__name__}")

    # 2. 指数涨跌幅与两市成交额: 当日用腾讯实时快照, 历史日期用东财指数日K回补 (不混用实时数据)
    sh_amount = 0.0
    sz_amount = 0.0
    sh_change = "0.00%"
    if is_today:
        try:
            idx_url = "https://qt.gtimg.cn/q=s_sh000001,s_sz399001,s_sz399006"
            idx_raw = http_get(idx_url)
            lines = [line for line in idx_raw.split(";") if line.strip()]
            for line in lines:
                if "s_sh000001" in line:
                    p = line.split("~")
                    sh_change_raw = p[5].strip('\\"')
                    sh_change = f"{float(sh_change_raw):+.2f}%"
                    sh_amount = float(p[7].strip('\\\"')) / 10000.0  # 成交额(万元) -> 亿元
                elif "s_sz399001" in line:
                    p = line.split("~")
                    sz_amount = float(p[7].strip('\\\"')) / 10000.0  # 成交额(万元) -> 亿元
        except Exception as exc:
            unavailable_sources.append(f"指数成交额: {type(exc).__name__}")
    else:
        lookback = 30  # 容忍长假后的历史回看窗口
        sh_close: Optional[float] = None
        sh_prev_close: Optional[float] = None
        date_found = False

        # 指数涨跌幅主源: 腾讯指数日K (独立通道, 限流概率低)
        try:
            sh_bars = fetch_index_daily_bars(INDEX_ALIASES["SHCI"][0], lookback)
            for i, bar in enumerate(sh_bars):
                if bar["date"] == norm_date:
                    date_found = True
                    if i > 0 and sh_bars[i - 1]["close"] > 0:
                        sh_prev_close = sh_bars[i - 1]["close"]
                        sh_close = bar["close"]
                    break
        except Exception:
            pass

        # 历史两市成交额主源: 同花顺指数日K (zs_1A0001 上证 + zs_399106 深证综指, 绕开东财 push2his 限流)
        ths_sh_rows: List[Dict[str, Any]] = []
        ths_sz_rows: List[Dict[str, Any]] = []
        try:
            ths_sh_rows = fetch_ths_index_daily("zs_1A0001", lookback)
            if not date_found:
                for i, r in enumerate(ths_sh_rows):
                    if r["date"] == norm_date:
                        date_found = True
                        if i > 0 and ths_sh_rows[i - 1]["close"] > 0:
                            sh_prev_close = ths_sh_rows[i - 1]["close"]
                            sh_close = r["close"]
                        break
        except Exception:
            ths_sh_rows = []
        try:
            ths_sz_rows = fetch_ths_index_daily("zs_399106", lookback)
        except Exception:
            ths_sz_rows = []

        ths_sh_row = next((r for r in ths_sh_rows if r["date"] == norm_date), None)
        ths_sz_row = next((r for r in ths_sz_rows if r["date"] == norm_date), None)
        ths_sh_amt = safe_float((ths_sh_row or {}).get("amount_yuan"), None)
        ths_sz_amt = safe_float((ths_sz_row or {}).get("amount_yuan"), None)

        # 仅当同花顺未覆盖该日期/成交额或指数涨跌幅尚未定位时，按需回退东财指数日K备源
        em_sh_rows: List[Dict[str, Any]] = []
        em_sh_needed = (not date_found) or (ths_sh_amt is None or ths_sh_amt <= 0)
        em_sh_ok = True
        if em_sh_needed:
            try:
                em_sh_rows = fetch_em_index_daily("1.000001", lookback)
                if not date_found:
                    for i, r in enumerate(em_sh_rows):
                        if r["date"] == norm_date:
                            date_found = True
                            if i > 0 and em_sh_rows[i - 1]["close"] > 0:
                                sh_prev_close = em_sh_rows[i - 1]["close"]
                                sh_close = r["close"]
                            break
            except Exception:
                em_sh_ok = False

        if not date_found:
            return {
                "source": "P3_Public_Financial_Gateways",
                "data_status": "unavailable",
                "date": compact_date,
                "error": f"{norm_date} 非交易日或指数日K未覆盖该日期",
            }
        if sh_close is not None and sh_prev_close:
            sh_change = f"{((sh_close - sh_prev_close) / sh_prev_close * 100):+.2f}%"

        # 历史两市成交额: 沪市取上证指数、深市取深证综指 (同花顺优先，缺失才回退东财备源)
        if ths_sh_amt is not None and ths_sh_amt > 0:
            sh_amount = ths_sh_amt / 100000000.0
        elif not em_sh_ok:
            unavailable_sources.append("沪市历史成交额: 同花顺与东财指数日K均不可用")
        else:
            sh_amount_row = next((r for r in em_sh_rows if r["date"] == norm_date), None)
            em_sh_amt = safe_float((sh_amount_row or {}).get("amount_yuan"), None)
            if em_sh_amt is not None and em_sh_amt > 0:
                sh_amount = em_sh_amt / 100000000.0
            else:
                unavailable_sources.append("沪市历史成交额: 指数日K未覆盖该日期")

        if ths_sz_amt is not None and ths_sz_amt > 0:
            sz_amount = ths_sz_amt / 100000000.0
        else:
            try:
                sz_rows = fetch_em_index_daily("0.399106", lookback)
                sz_row = next((r for r in sz_rows if r["date"] == norm_date), None)
                em_sz_amt = safe_float((sz_row or {}).get("amount_yuan"), None)
                if em_sz_amt is not None and em_sz_amt > 0:
                    sz_amount = em_sz_amt / 100000000.0
                else:
                    unavailable_sources.append("深市历史成交额: 深证综指未覆盖该日期")
            except Exception as exc:
                unavailable_sources.append(f"深市历史成交额: {type(exc).__name__}")

    all_touch_pools_ok = zt_count is not None and zb_count is not None and dt_count is not None
    zero_touch = all_touch_pools_ok and (zt_count + zb_count + dt_count) == 0
    now = _now_cn()
    if zero_touch and is_today and (now.hour * 60 + now.minute) < 9 * 60 + 30 and not unavailable_sources:
        # 盘前空池不是「0 家涨停、炸板率 0%」的事实：尚未开盘，必须显式不可用。
        return {
            "source": "P3_Public_Financial_Gateways",
            "data_status": "unavailable",
            "date": compact_date,
            "zt_count": 0,
            "zb_count": 0,
            "dt_count": 0,
            "empty_pool": True,
            "market_not_open": True,
            "reason": "empty_pool_preopen",
            "note": "盘前涨停/炸板/跌停池尚未产生：不得把 0 当作真实情绪，也不得据此判定「良性分歧」",
        }

    turnover_ok = not any("成交额" in item for item in unavailable_sources)
    total_turnover = sh_amount + sz_amount
    total_touch = (zt_count + zb_count) if zt_count is not None and zb_count is not None else None
    break_rate = (
        (zb_count / total_touch * 100) if total_touch is not None and total_touch > 0 and zb_count is not None else None
    )

    # 极端大面防爆雷的确定性输入（供 calculate_extreme_loss_effect 使用）。
    # big_face_count 可由全市场个股快照（fetch_full_market_snapshot）推导；若当日快照已在缓存中
    # 则直接复用，未抓到快照时保持缺失而不是估算。
    extreme_loss_inputs = {
        "limit_down_count": dt_count,
        "limit_down_sealed_amount_yi": (
            None if dt_sealed_amount_yuan is None else round(dt_sealed_amount_yuan / 100000000.0, 2)
        ),
        "nuclear_sealed_max_yi": (
            None if dt_max_sealed_yuan is None else round(dt_max_sealed_yuan / 100000000.0, 2)
        ),
        "nuclear_count_approx": dt_nuclear_approx,
        "nuclear_count_basis": "跌停池 fbt 以 09:25 开头（集合竞价即封死）近似为一字跌停，非交易所口径",
        "big_face_count": None,
        "big_face_note": "日内最高>=5% 且收盘<=-3% 的大面家数可由全市场个股快照推导；快照不可用时保持缺失，不得估算",
        "extreme_loss_ratio_basis": "big_face_count / max(zt_count + zb_count, 1) × 100",
        "touched_limit_stocks": total_touch,
    }
    cached_snapshot = get_cached(make_cache_key("full_market_snapshot"))
    if _core_result_ready(cached_snapshot) and cached_snapshot.get("big_face_count") is not None:
        extreme_loss_inputs["big_face_count"] = cached_snapshot["big_face_count"]
        extreme_loss_inputs["big_face_source"] = "full_market_snapshot"
        extreme_loss_inputs["big_face_note"] = "日内最高>=5% 且收盘<=-3% 的大面家数，由全市场个股快照（f15/f2/f18）推导"

    res = {
        "source": "P3_Public_Financial_Gateways",
        "data_status": "ok",
        "date": compact_date,
        "sh_index_change": sh_change,
        "total_turnover_billion": round(total_turnover, 2) if turnover_ok else None,
        "zt_count": zt_count,
        "zb_count": zb_count,
        "dt_count": dt_count,
        "exact_break_rate": f"{break_rate:.2f}%" if break_rate is not None else None,
        "max_ladder_height": None if max_height is None else f"{max_height} 连板",
        "market_broad_status": (
            "良性分歧" if break_rate < 30 else ("高位退潮" if break_rate > 45 else "震荡博弈")
        ) if break_rate is not None else None,
        "extreme_loss_inputs": extreme_loss_inputs,
        "timestamp": _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if total_touch == 0 and all_touch_pools_ok:
        res["empty_pool"] = True
        res["zero_touch_note"] = "当日盘中暂无触板个股；炸板率与广度状态不计算，不得据此判定「良性分歧」"
    if unavailable_sources:
        # partial 时保留已成功抓到的字段（历史实现整块丢弃，等于无谓把覆盖率打到 70% 以下），
        # 同时继续标 partial + unavailable_sources，按契约不得参与精确计算。
        res["data_status"] = "partial"
        res["unavailable_sources"] = unavailable_sources
        res["message"] = "部分上游数据不可用，缺失字段不得参与精确计算或方向结论。"
        missing_fields = []
        if zt_count is None:
            missing_fields.extend(["zt_count", "max_ladder_height"])
        if zb_count is None:
            missing_fields.extend(["zb_count", "exact_break_rate", "market_broad_status"])
        if dt_count is None:
            missing_fields.extend(["dt_count", "limit_down_count", "limit_down_sealed_amount_yi",
                                   "nuclear_count_approx", "nuclear_sealed_max_yi"])
        if not turnover_ok:
            missing_fields.append("total_turnover_billion")
        res["missing_fields"] = missing_fields
    set_cached(cache_key, res, ttl=CACHE_TTL_SECONDS if is_today else HISTORICAL_CACHE_TTL_SECONDS)
    return res


def fetch_limit_up_ladder(date_str: Optional[str] = None) -> Dict[str, Any]:
    """获取 A 股连板天梯矩阵 (各板高度代表票与晋级梯队)"""
    norm_date = normalize_date_str(date_str) if date_str else None
    if date_str and not norm_date:
        return {"error": "date_str 必须为 YYYYMMDD 或 YYYY-MM-DD", "data_status": "unavailable"}
    if norm_date and norm_date > _now_cn().strftime("%Y-%m-%d"):
        # 未来日期不得查询：上游池接口可能忽略未来 date 并回传最新交易日，造成日期标签错位。
        return {
            "source": "P3_Eastmoney_LimitUp_Ladder",
            "data_status": "unavailable",
            "date": norm_date,
            "error": f"{norm_date} 晚于当前日期，连板天梯不可查询",
        }
    compact_date = norm_date.replace("-", "") if norm_date else _now_cn().strftime("%Y%m%d")
    is_today = compact_date == _now_cn().strftime("%Y%m%d")
    if _is_non_trading_day(compact_date):
        return {
            "source": "P3_Eastmoney_LimitUp_Ladder",
            "data_status": "unavailable",
            "date": compact_date,
            "error": f"{compact_date} 非交易日（周末或休市日），空涨停池不得视为 0 家涨停事实",
            "reason": "non_trading_day",
        }

    cache_key = make_cache_key("ladder", as_of=norm_date, date=compact_date)
    cached = get_cached(cache_key)
    if cached:
        return cached

    url = f"https://push2ex.eastmoney.com/getTopicZTPool?ut={EM_UT}&dpt={EM_DPT}&Pageindex=0&pagesize=500&sort=fbt:asc&date={compact_date}"
    try:
        data = json.loads(http_get(url, timeout=4)).get("data", {}).get("pool", [])

        if not data:
            now = _now_cn()
            minutes = now.hour * 60 + now.minute
            if (not is_today) or minutes < 9 * 60 + 30:
                # 空池不是「0 家涨停」的事实：非交易日或尚未开盘，必须显式不可用。
                return {
                    "source": "P3_Eastmoney_LimitUp_Ladder",
                    "data_status": "unavailable",
                    "date": compact_date,
                    "total_limit_up": 0,
                    "max_height": 0,
                    "ladder_distribution": [],
                    "empty_pool": True,
                    "reason": "empty_pool_preopen_or_nontrading",
                    "note": "该日期涨停池为空：非交易日或尚未开盘；不得当作 0 家涨停的事实",
                }

        ladder: Dict[int, List[Dict[str, Any]]] = {}
        for item in data:
            height = int(item.get("lbc", 1))
            ladder.setdefault(height, []).append({
                "code": item.get("c"),
                "name": item.get("n"),
                "industry": item.get("hybk", "其他"),
                "first_time": item.get("fbt"),
                "last_time": item.get("lbt"),
                "fund_million": round(float(item.get("fund", 0)) / 10000.0, 2),
            })

        summary = []
        for h in sorted(ladder.keys(), reverse=True):
            stocks = ladder[h]
            all_leader_strs = [f"{s['name']}({s['code']})" for s in stocks]
            ind_counts: Dict[str, int] = {}
            for s in stocks:
                ind = s.get("industry", "其他")
                ind_counts[ind] = ind_counts.get(ind, 0) + 1
            top_industries = [f"{k}({v}家)" for k, v in sorted(ind_counts.items(), key=lambda x: x[1], reverse=True)[:5]]

            summary.append({
                "height": f"{h} 连板",
                "count": len(stocks),
                "leaders": all_leader_strs if (h > 1 or len(stocks) <= 12) else all_leader_strs[:10],
                "all_leaders": all_leader_strs,
                "industry_distribution": top_industries,
            })

        res = {
            "source": "P3_Eastmoney_LimitUp_Ladder",
            "data_status": "ok",
            "date": compact_date,
            "total_limit_up": len(data),
            "max_height": max(ladder.keys()) if ladder else 0,
            "ladder_distribution": summary,
        }
        if not data:
            res["empty_pool"] = True
            res["note"] = "当日盘中暂无涨停；开盘初期需区分「尚未产生」与「真实 0」"
        set_cached(cache_key, res, ttl=CACHE_TTL_SECONDS if is_today else HISTORICAL_CACHE_TTL_SECONDS)
        return res
    except Exception as e:
        return {"error": f"获取连板天梯失败: {str(e)}"}


def fetch_topic_pool(pool_path: str, compact_date: str, sort_field: str) -> List[Dict[str, Any]]:
    """东财涨停/炸板/跌停池通用拉取 (push2ex, 支持历史 date 回补)"""
    url = (f"https://push2ex.eastmoney.com/{pool_path}?ut={EM_UT}&dpt={EM_DPT}"
           f"&Pageindex=0&pagesize=500&sort={sort_field}&date={compact_date}")
    return json.loads(http_get(url, timeout=4)).get("data", {}).get("pool", []) or []


PUSH2_LIST_HOSTS = [
    "push2.eastmoney.com",
    "23.push2.eastmoney.com",
    "48.push2.eastmoney.com",
    "push2delay.eastmoney.com",
]

EM_KLINE_HOSTS = [
    "push2his.eastmoney.com",
    "23.push2his.eastmoney.com",
    "48.push2his.eastmoney.com",
]


def em_kline_get(path: str, timeout: int = 5) -> str:
    """push2his 家族K线接口抓取; 主域被限流时自动切换镜像域名 (与板块表同一边缘, 同命运)"""
    last_exc: Optional[Exception] = None
    for host in EM_KLINE_HOSTS:
        try:
            return http_get(f"https://{host}{path}", timeout=timeout)
        except Exception as exc:
            last_exc = exc
    raise last_exc


EM_CLIST_NEGATIVE_TTL_SECONDS = 60


def fetch_industry_board_rows(fields: str, fid: str = "f3", max_pages: int = 8) -> List[Dict[str, Any]]:
    """
    东财行业板块全量行 (m:90+t:2), 跨分页聚合并按 f12 去重.
    clist 单页上限实测 100 行且东财行业板块 total 已达 ~496, 不翻页则成员表
    按当日涨跌幅截断漂移 (约 80% 板块随机缺席); 主域被限流时自动切换镜像域名.
    响应无 total 视为单页数据源 (兼容测试桩); 已知 total 但未取满视为该主机失败.
    主机族整体失败进入 60s 负缓存: THS 兜底曾逐名重试酿成 42.9s/135 次调用的解析风暴.
    """
    if get_cached("em_clist_failed"):
        raise ConnectionError("东财 clist 网关近期整体失败 (60s 负缓存)")
    last_exc: Optional[Exception] = None
    for host in PUSH2_LIST_HOSTS:
        try:
            rows: List[Dict[str, Any]] = []
            total: Optional[int] = None
            for pn in range(1, max_pages + 1):
                url = (f"https://{host}/api/qt/clist/get?pn={pn}&pz=100&po=1&np=1"
                       f"&fltt=2&invt=2&fid={fid}&fs=m:90+t:2+f:!50&fields={fields}")
                data = json.loads(http_get(url, timeout=5)).get("data") or {}
                if isinstance(data.get("total"), int):
                    total = data["total"]
                page_rows = data.get("diff") or []
                rows.extend(page_rows)
                if not page_rows or len(page_rows) < 100:
                    break
                if total is None:
                    break
                if len(rows) >= total:
                    break
            if rows and (total is None or len(rows) >= total):
                unique: Dict[str, Dict[str, Any]] = {}
                for r in rows:
                    key = str(r.get("f12", ""))
                    if key:
                        unique.setdefault(key, r)
                return list(unique.values())
        except Exception as exc:
            last_exc = exc
    set_cached("em_clist_failed", True, ttl=EM_CLIST_NEGATIVE_TTL_SECONDS)
    if last_exc:
        raise last_exc
    return []


def fetch_industry_board_list() -> List[Dict[str, str]]:
    """东财全量行业板块表 (代码+名称, 日级缓存); 兼作 hybk 缩写前缀歧义判定基准"""
    cached = get_cached("industry_board_list")
    if cached:
        return cached
    rows = fetch_industry_board_rows("f12,f14")
    boards = [{"code": str(r.get("f12", "")), "name": str(r.get("f14", "")).strip()}
              for r in rows if str(r.get("f12", "")).startswith("BK")]
    if not boards:
        raise ValueError("行业板块表为空")
    set_cached("industry_board_list", boards, ttl=86400)
    return boards


def industry_hybk_matches(hybk: str, board_name: str) -> bool:
    """涨停/炸板池 hybk 为 <=4 字行业缩写 (如"农产品加工"->"农产品加"), 全称相等或缩写为全称前缀才算同板块"""
    short = (hybk or "").strip()
    full = (board_name or "").strip()
    if not short or not full:
        return False
    return full == short or full.startswith(short)


def _industry_board_rejection(error: str, boards: Optional[List[Dict[str, str]]]) -> Dict[str, Any]:
    """拒绝无效板块时回传全量可用行业板块清单, 让调用方一次改对传参而非逐个试错"""
    payload = {
        "error": error,
        "data_status": "unavailable",
        "hint": "仅接受东财行业板块 (t:2, 含一/二/三级行业, 名称可能带Ⅱ/Ⅲ后缀); 概念/题材板块无 hybk 归属, 不支持",
    }
    if boards:
        payload["available_industry_boards"] = boards
    return payload


def fetch_sector_limit_quality(sector: str, date_str: Optional[str] = None) -> Dict[str, Any]:
    """
    板块级触板/炸板结构与板块炸板率 (直供 Q=(1-板块炸板率)×100 的确定性输入)
    涨停池/炸板池 hybk 为 <=4 字行业缩写, 此处按前缀规则匹配并对全板块表做歧义校验,
    杜绝"按板块全称精确匹配漏票"导致的板块炸板率失真; 触板 <3 家时 Q 记 null (小样本不稳定)
    """
    if not isinstance(sector, str) or not sector.strip():
        return {"error": "sector 必须是非空字符串", "data_status": "unavailable"}
    norm_date = normalize_date_str(date_str) if date_str else None
    if date_str and not norm_date:
        return {"error": "date_str 必须为 YYYYMMDD 或 YYYY-MM-DD", "data_status": "unavailable"}
    compact_date = norm_date.replace("-", "") if norm_date else _now_cn().strftime("%Y%m%d")
    is_today = compact_date == _now_cn().strftime("%Y%m%d")

    clean = sector.strip()
    upper = clean.upper().replace("90.", "")
    sector_code = upper if upper.startswith("BK") and upper[2:].isdigit() else resolve_sector_code(clean)
    try:
        boards = fetch_industry_board_list()
    except Exception as exc:
        return {
            "error": f"行业板块表不可用: {type(exc).__name__}",
            "data_status": "unavailable",
            "sector_taxonomy_available": False,
            "note": (
                "封板质量依赖东财行业板块表做 hybk 归属；板块表不可用时无法按任何口径计算。"
                "注意此时资金流可能已降级为 ths_industry 口径，两者板块名体系不兼容"
                "（如 传媒↔文化传媒），不得用同花顺板块名反推东财封板质量，也不得用全市场炸板率替代"
            ),
        }
    if not sector_code:
        return _industry_board_rejection(f"无法解析板块: {clean} (仅支持行业板块中文名或 BK 代码)", boards)
    target = next((b for b in boards if b["code"] == sector_code or b["name"] == clean), None)
    if not target:
        return _industry_board_rejection(
            f"{sector_code} 不在东财行业板块表内 (仅支持行业板块, 概念板块无 hybk 归属)", boards)
    sector_code = target["code"]

    cache_key = make_cache_key("sector_limit_quality", as_of=norm_date, sector=sector_code, date=compact_date)
    cached = get_cached(cache_key)
    if cached:
        return cached

    unavailable_sources: List[str] = []
    try:
        zt_pool = fetch_topic_pool("getTopicZTPool", compact_date, "fbt:asc")
    except Exception:
        zt_pool = []
        unavailable_sources.append(f"涨停池@{compact_date}")
    try:
        zb_pool = fetch_topic_pool("getTopicZBPool", compact_date, "fbt:asc")
    except Exception:
        zb_pool = []
        unavailable_sources.append(f"炸板池@{compact_date}")
    if not zt_pool and not zb_pool:
        res = {"error": f"{compact_date} 涨停池与炸板池均为空 (可能为非交易日或数据源未覆盖)",
               "data_status": "unavailable"}
        return res

    def attribute(pool: List[Dict[str, Any]], extra_fields) -> Tuple[List, List]:
        """按 hybk 归属目标板块: 精确同名唯一归属; 否则前缀匹配, 与多个板块前缀冲突的缩写剔除并返回歧义清单"""
        matched, ambiguous = [], []
        for item in pool:
            hybk = str(item.get("hybk", "") or "").strip()
            exact = next((b for b in boards if b["name"] == hybk), None)
            entry = {"code": item.get("c"), "name": item.get("n"), "industry_raw": hybk or "N/A"}
            entry.update(extra_fields(item))
            if exact is not None:
                if exact["code"] == target["code"]:
                    matched.append(entry)
                continue
            if not industry_hybk_matches(hybk, target["name"]):
                continue
            collisions = [b["name"] for b in boards
                          if b["code"] != target["code"] and industry_hybk_matches(hybk, b["name"])]
            if collisions:
                entry["ambiguous_with"] = collisions
                ambiguous.append(entry)
            else:
                matched.append(entry)
        return matched, ambiguous

    sealed, ambiguous_zt = attribute(zt_pool, lambda it: {"lbc": int(it.get("lbc", 1) or 1), "first_time": it.get("fbt")})
    broken, ambiguous_zb = attribute(zb_pool, lambda it: {"break_count": int(it.get("zbc", 1) or 1)})

    sealed_count, broken_count = len(sealed), len(broken)
    touched = sealed_count + broken_count
    rate = round(broken_count / touched * 100.0, 2) if touched else 0.0
    q_value = round((1 - broken_count / touched) * 100.0, 1) if touched >= 3 else None
    if touched >= 3:
        q_note = "Q=(1-板块炸板率)×100; 供评分层直接使用"
    elif touched > 0:
        q_note = "触板不足 3 家, Q 记 null (小样本炸板率不稳定), 评分层对可得权重归一化, 不得借用全市场炸板率"
    else:
        q_note = "本板块当日无触板个股, Q 记 null"

    ambiguous = ambiguous_zt + ambiguous_zb
    res = {
        "source": "P3_Eastmoney_Sector_Limit_Quality",
        "data_status": "partial" if unavailable_sources else "ok",
        "sector": target["name"],
        "sector_code": target["code"],
        "date": compact_date,
        "sealed_count": sealed_count,
        "broken_count": broken_count,
        "touched_count": touched,
        "sector_break_rate": f"{rate:.2f}%",
        "seal_quality_q": q_value,
        "q_note": q_note,
        "industry_match_rule": "hybk 与板块全称精确相等时唯一归属; 否则 hybk(<=4字缩写)按前缀匹配全称, 与多个板块前缀冲突的缩写剔除并披露",
        "limit_up_stocks": sealed,
        "broken_stocks": broken,
    }
    if ambiguous:
        res["ambiguous_industry_stocks"] = ambiguous
    if unavailable_sources:
        res["unavailable_sources"] = unavailable_sources
    set_cached(cache_key, res, ttl=CACHE_TTL_SECONDS if is_today else HISTORICAL_CACHE_TTL_SECONDS)
    return res


def fetch_market_breadth(days: int = 5) -> Dict[str, Any]:
    """
    获取全市场广度 N 个交易日序列:
    - 最新交易日: 东财涨跌分布快照给出精确的上涨/下跌/平盘家数与红盘率 (快照仅支持最新交易日)
    - 历史交易日: 官方公开网关不提供全市场涨跌家数, 以涨停/炸板/跌停池与沪指逐日涨跌幅替代,
      并通过 breadth_precision 字段显式标注精度, 绝不估算
    直供 sector-rotation 全窗口市场广度温度计与情绪退潮识别
    """
    if not isinstance(days, int) or not 2 <= days <= 10:
        return {"error": "days 必须是 2 至 10 的整数", "data_status": "unavailable"}

    cached = get_cached(f"breadth_{days}")
    if cached:
        return cached

    # 1. 交易日序列以沪指日K为准 (不自行维护交易日历)
    try:
        sh_bars = fetch_index_daily_bars(INDEX_ALIASES["SHCI"][0], days)
    except Exception as exc:
        return {"error": f"交易日序列(沪指日K)不可用: {type(exc).__name__}", "data_status": "unavailable"}
    if len(sh_bars) < 2:
        return {"error": "沪指日K序列不足，无法构建交易日窗口", "data_status": "unavailable"}

    unavailable_sources: List[str] = []

    # 2. 最新交易日的精确涨跌家数快照
    exact = None
    exact_date = None
    try:
        raw = http_get(f"https://push2ex.eastmoney.com/getTopicZDFenBu?ut={EM_UT}&dpt={EM_DPT}")
        data = json.loads(raw).get("data", {}) or {}
        qdate = str(data.get("qdate", ""))
        fenbu: Dict[str, int] = {}
        for item in data.get("fenbu", []) or []:
            if isinstance(item, dict):
                fenbu.update(item)
        up = sum(v for k, v in fenbu.items() if str(k).lstrip("-").isdigit() and int(k) > 0)
        down = sum(v for k, v in fenbu.items() if str(k).lstrip("-").isdigit() and int(k) < 0)
        flat = sum(v for k, v in fenbu.items() if str(k) == "0")
        total = up + down + flat
        if total > 0:
            bins_order = [
                ("-11", -11.0, -10.0), ("-10", -10.0, -9.0), ("-9", -9.0, -8.0), ("-8", -8.0, -7.0),
                ("-7", -7.0, -6.0), ("-6", -6.0, -5.0), ("-5", -5.0, -4.0), ("-4", -4.0, -3.0),
                ("-3", -3.0, -2.0), ("-2", -2.0, -1.0), ("-1", -1.0, 0.0), ("0", 0.0, 0.0),
                ("1", 0.0, 1.0), ("2", 1.0, 2.0), ("3", 2.0, 3.0), ("4", 3.0, 4.0),
                ("5", 4.0, 5.0), ("6", 5.0, 6.0), ("7", 6.0, 7.0), ("8", 7.0, 8.0),
                ("9", 8.0, 9.0), ("10", 9.0, 10.0), ("11", 10.0, 11.0)
            ]
            target = total / 2.0
            cum = 0
            median_val = 0.0
            for b_key, low, high in bins_order:
                cnt = fenbu.get(b_key, 0) or fenbu.get(int(b_key), 0)
                if not cnt:
                    continue
                if cum + cnt >= target:
                    if low == high:
                        median_val = low
                    else:
                        fraction = (target - cum) / cnt
                        median_val = round(low + fraction * (high - low), 2)
                    break
                cum += cnt

            exact = {
                "up_count": up, "down_count": down, "flat_count": flat,
                "total_stocks": total, "red_rate": round(up / total * 100.0, 2),
                "median_change_pct": f"{median_val:+.2f}%",
                "median_pct": median_val,
                "median_precision": "1% 分桶内线性插值，误差约 ±0.5%",
                "median_precision_note": (
                    "median_pct 由东财 1% 宽涨跌分布桶插值得到，判定阈值（如 -1.0%）正好落在桶边界，"
                    "边界附近应改用 red_rate 或披露精度，不得当作精确中位数"
                ),
            }
            exact_date = f"{qdate[:4]}-{qdate[4:6]}-{qdate[6:8]}" if len(qdate) == 8 else None
    except Exception as exc:
        unavailable_sources.append(f"涨跌分布快照: {type(exc).__name__}")

    # 3. 逐交易日组装: 指数涨跌幅 + 情绪池 (东财池支持历史 date 回补)
    def pool_json(pool_path: str, d_compact: str, sort_field: str) -> List[Dict[str, Any]]:
        return fetch_topic_pool(pool_path, d_compact, sort_field)

    day_rows: List[Dict[str, Any]] = []
    for i in range(max(1, len(sh_bars) - days), len(sh_bars)):
        cur, prev = sh_bars[i], sh_bars[i - 1]
        d_dash = cur["date"]
        d_compact = d_dash.replace("-", "")
        row: Dict[str, Any] = {
            "date": d_dash,
            "sh_index_change": f"{((cur['close'] - prev['close']) / prev['close'] * 100):+.2f}%" if prev["close"] > 0 else "N/A",
            "breadth_precision": "limit_pools_only",
        }
        if exact and d_dash == exact_date:
            row.update({
                "up_count": exact["up_count"],
                "down_count": exact["down_count"],
                "flat_count": exact["flat_count"],
                "total_stocks": exact["total_stocks"],
                "red_rate": f"{exact['red_rate']:.2f}%",
                "median_change_pct": exact["median_change_pct"],
                "median_pct": exact["median_pct"],
                "breadth_precision": "exact",
            })
        try:
            zt_rows = pool_json("getTopicZTPool", d_compact, "fbt:asc")
            row["zt_count"] = len(zt_rows)
            row["max_ladder_height"] = max([int(x.get("lbc", 1) or 1) for x in zt_rows]) if zt_rows else 0
        except Exception:
            unavailable_sources.append(f"涨停池@{d_dash}")
        try:
            row["zb_count"] = len(pool_json("getTopicZBPool", d_compact, "fbt:asc"))
        except Exception:
            unavailable_sources.append(f"炸板池@{d_dash}")
        try:
            row["dt_count"] = len(pool_json("getTopicDTPool", d_compact, "fund:asc"))
        except Exception:
            unavailable_sources.append(f"跌停池@{d_dash}")
        day_rows.append(row)

    res = {
        "source": "P3_Public_Financial_Gateways",
        "data_status": "partial" if (unavailable_sources or exact is None) else "ok",
        "days_window": day_rows,
        "note": ("最新交易日为精确全市场涨跌家数口径 (breadth_precision=exact)；"
                 "历史交易日官方公开网关不提供全市场涨跌家数，以涨停/炸板/跌停池与沪指涨跌幅替代 "
                 "(breadth_precision=limit_pools_only)，不进行估算"),
    }
    if exact:
        res["latest_exact_snapshot"] = {"date": exact_date, **exact}
    if unavailable_sources:
        res["unavailable_sources"] = unavailable_sources
    set_cached(f"breadth_{days}", res)
    return res


def fetch_full_market_snapshot() -> Dict[str, Any]:
    """全市场个股快照（沪深京 A 股），一次抓取同时供低位扩散比率与大面家数使用。

    字段：f3 当日涨跌幅、f24 60 日涨跌幅、f2 最新价、f15 最高价、f18 昨收。
    - low_position_spillover：60 日涨跌幅<=0 的低位股中当日上涨家数占比（样本 <100 只时置 None）；
    - big_face_count：日内最高相对昨收 >= +5% 且收盘相对昨收 <= -3% 的家数（供极端大面分支）。
    """
    cache_key = make_cache_key("full_market_snapshot")
    cached = get_cached(cache_key)
    if cached:
        return cached
    fields = "f12,f14,f2,f3,f15,f18,f24"
    fs = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"

    def _fetch_page(host: str, pn: int, pz: int) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        query = urllib.parse.urlencode({
            "pn": pn, "pz": pz, "po": 1, "np": 1, "fltt": 2, "invt": 2,
            "fid": "f3", "fs": fs, "fields": fields,
        })
        raw = http_get(f"https://{host}/api/qt/clist/get?{query}", timeout=6)
        data = json.loads(raw).get("data") or {}
        total = data.get("total") if isinstance(data.get("total"), int) else None
        return data.get("diff") or [], total

    try:
        rows: List[Dict[str, Any]] = []
        total: Optional[int] = None
        last_exc: Optional[Exception] = None
        for host in PUSH2_LIST_HOSTS:
            try:
                page_rows, total = _fetch_page(host, 1, 1000)
                if not page_rows:
                    raise ValueError("clist 返回空列表")
                if total is None or len(page_rows) >= total:
                    rows = page_rows
                    break
                # 上游限制单页条数时按 100 条并发翻页（只在不同镜像主机间分配以降低单主机频控）
                page_size = 100
                total_pages = (total + page_size - 1) // page_size
                if total_pages > 70:
                    raise ValueError(f"全市场快照页数 {total_pages} 超出上限")
                page_tasks: Dict[str, Callable[[], Tuple[List[Dict[str, Any]], Optional[int]]]] = {
                    str(pn): (lambda p=pn: _fetch_page(PUSH2_LIST_HOSTS[(p - 1) % len(PUSH2_LIST_HOSTS)], p, page_size))
                    for pn in range(2, total_pages + 1)
                }
                page_res = _run_parallel_tasks(page_tasks, max_workers=8)
                rows = list(page_rows)
                failed_pages = []
                for pn in range(2, total_pages + 1):
                    pr, pexc = page_res.get(str(pn), (None, None))
                    if pexc is not None or not isinstance(pr, tuple) or not pr[0]:
                        failed_pages.append(str(pn))
                        continue
                    rows.extend(pr[0])
                if failed_pages:
                    raise ValueError(f"分页失败: {','.join(failed_pages[:5])}")
                break
            except Exception as exc:
                last_exc = exc
                rows = []
                total = None
        if not rows:
            return {"error": f"全市场快照不可用: {type(last_exc).__name__ if last_exc else 'empty'}",
                    "data_status": "unavailable"}

        deduped: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            code = str(row.get("f12") or "")
            if code:
                deduped.setdefault(code, row)
        valid: List[Dict[str, Any]] = []
        for code, row in deduped.items():
            change_pct = safe_float(row.get("f3"), None)
            change_60d = safe_float(row.get("f24"), None)
            price = safe_float(row.get("f2"), None)
            high = safe_float(row.get("f15"), None)
            prev_close = safe_float(row.get("f18"), None)
            valid.append({
                "code": code, "name": str(row.get("f14") or ""),
                "change_pct": change_pct, "change_60d": change_60d,
                "price": price, "high": high, "prev_close": prev_close,
            })
        advancers = [x for x in valid if x["change_pct"] is not None and x["change_pct"] > 0]
        low_position = [x for x in valid if x["change_60d"] is not None and x["change_60d"] <= 0]
        low_up = [x for x in low_position if x["change_pct"] is not None and x["change_pct"] > 0]
        low_position_spillover = (
            round(len(low_up) / len(low_position), 4)
            if len(low_position) >= 100 else None
        )
        ohlc_rows = [x for x in valid if x["price"] and x["high"] and x["prev_close"]]
        big_face_count = None
        if ohlc_rows:
            big_face_count = sum(
                1 for x in ohlc_rows
                if x["high"] / x["prev_close"] - 1 >= 0.05 and x["price"] / x["prev_close"] - 1 <= -0.03
            )
        complete = total is None or len(deduped) >= total
        res = {
            "source": "P3_Eastmoney_Full_Market_Snapshot",
            "data_status": "ok" if complete and len(valid) >= 100 else "partial",
            "date": _now_cn().strftime("%Y-%m-%d"),
            "timestamp": _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
            "total_rows": len(deduped),
            "sample_count": len(valid),
            "advancer_count": len(advancers),
            "low_position_sample": len(low_position),
            "low_position_up_count": len(low_up),
            "low_position_spillover": low_position_spillover,
            "low_position_definition": "全市场 60 日涨跌幅<=0 的低位股中当日上涨家数占比（样本>=100）",
            "big_face_count": big_face_count,
            "big_face_definition": "日内最高相对昨收>=+5% 且收盘相对昨收<=-3% 的家数",
            "note": "全市场个股实时快照（沪深京 A 股）；用于 SEI 低位扩散比率与大面家数，缺失字段不得估算",
        }
        set_cached(cache_key, res, ttl=CACHE_TTL_SECONDS)
        return res
    except Exception as exc:
        return {"error": f"全市场快照不可用: {type(exc).__name__}", "data_status": "unavailable"}


def fetch_sector_fund_history(sector_code: str, days: int) -> List[Dict[str, Any]]:
    """
    获取单个行业板块的主力资金流日K历史 (东财 fflow daykline 网关, 带板块级缓存)
    每行字段序: 日期, 主力净额(元), 小单, 中单, 大单, 超大单, 各占比..., 收盘, 涨跌幅...
    """
    cache_key = make_cache_key("fflow", sector=sector_code, days=days)
    cached = get_cached(cache_key)
    if cached:
        return cached
    url = (
        "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
        f"?lmt={days}&klt=101&secid=90.{sector_code}&secid2=90.{sector_code}"
        "&fields1=f1,f2,f3,f7&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"
    )
    raw = http_get(url, timeout=4)
    klines = (json.loads(raw).get("data") or {}).get("klines") or []
    hist = []
    for line in klines[-days:]:
        parts = line.split(",")
        if len(parts) >= 13:
            hist.append({
                "date": parts[0],
                "main_net_inflow_billion": round(safe_float(parts[1], 0.0) / 100000000.0, 2),
                "change_pct": f"{safe_float(parts[12], 0.0):+.2f}%",
            })
    if not hist:
        raise ValueError("资金流历史为空")
    set_cached(cache_key, hist, ttl=ttl_for_history(hist[-1]["date"], live=True))
    return hist


def fund_flow_trend_label(hist: List[Dict[str, Any]]) -> str:
    """根据逐日主力净额符号序列给出资金趋势定性"""
    if not hist:
        return "N/A"
    values = [h["main_net_inflow_billion"] for h in hist]
    if all(v == 0 for v in values):
        return "零净流入"  # 全零序列按符号判定会被误标为"连续净流出"
    signs = [1 if v > 0 else -1 for v in values]
    if all(s > 0 for s in signs):
        return "连续净流入"
    if all(s < 0 for s in signs):
        return "连续净流出"
    return "净流出转净流入" if signs[-1] > 0 else "净流入转净流出"


# 代码均经东财 suggest 网关 (MktNum=90 行业) 与 clist 全量表交叉核实 (2026-10 复核)。
# 旧表大量串号 (如 电池→一般零售/煤炭→工程建设/通信设备→银行), 已全部修正;
# 无法核实的别名 (消费电子/人工智能/算力/稀土 等概念词) 一律删除, 交由动态解析,
# 解析失败时错误信息会回传 available_industry_boards 全量清单。
STATIC_SECTOR_MAP: Dict[str, str] = {
    "半导体": "BK1036", "芯片": "BK1036", "集成电路": "BK1036",
    "半导体设备": "BK1326",
    "通信设备": "BK0448", "通信": "BK0448",
    "电子元件": "BK0459", "元件": "BK0459", "PCB": "BK0459", "覆铜板": "BK0459",
    "光学光电子": "BK1038", "显示面板": "BK1038", "LED": "BK1038",
    "计算机设备": "BK0735",
    "互联网服务": "BK0447",
    "游戏": "BK1046", "网络游戏": "BK1046",
    "信创": "BK1104",
    "光伏设备": "BK1031", "光伏": "BK1031", "太阳能": "BK1031",
    "风电设备": "BK1032", "风电": "BK1032", "海上风电": "BK1032",
    # 电池/锂电池 暂无经验证的东财静态代码（历史 BK1033 实为燃气，已移除）→ 走全量板块表动态解析
    "电网设备": "BK0457", "特高压": "BK0457", "智能电网": "BK0457",
    "电力行业": "BK0428", "电力": "BK0428",
    "证券": "BK0473", "券商": "BK0473", "证券行业": "BK0473",
    "银行": "BK0475", "银行业": "BK0475",
    "保险": "BK0474", "保险业": "BK0474",
    "多元金融": "BK0738", "信托": "BK0738", "期货": "BK0738",
    "汽车整车": "BK1029", "整车": "BK1029",
    "汽车零部件": "BK0481", "汽配": "BK0481",
    "通用设备": "BK0545",
    "专用设备": "BK0910",
    "化学制药": "BK0465",
    "创新药": "BK1106",
    "中药": "BK1040", "中药Ⅱ": "BK1040",
    "生物制品": "BK1044",
    "医疗器械": "BK1041",
    "医疗服务": "BK0727",
    "贵金属": "BK0732", "黄金": "BK0732", "白银": "BK0732",
    "钢铁行业": "BK0479", "钢铁": "BK0479",
    "煤炭行业": "BK0437", "煤炭": "BK0437",
    "石油行业": "BK0496", "石油": "BK0496",
    "化学制品": "BK0538",
    "白酒": "BK0896",
    "商业百货": "BK0482",
    "旅游酒店": "BK0485", "旅游": "BK0485", "酒店餐饮": "BK0485",
    "文化传媒": "BK0486", "传媒": "BK0486",
    "房地产开发": "BK0488", "房地产": "BK0488", "地产": "BK0488",
    "航天航空": "BK0480",
    "军工": "BK0490", "国防军工": "BK0490",
    "军工电子": "BK1233",
    "航运港口": "BK0450", "航运": "BK0450", "港口": "BK0450",
    "环保行业": "BK0728", "环保": "BK0728",
    "玻璃玻纤": "BK0546", "玻璃": "BK0546",
    "农牧饲渔": "BK0433",
    "养殖业": "BK1259",
    "建筑装饰": "BK1209",
    "工程建设": "BK0425",
    "物流": "BK0422",
    "教育": "BK0740",
}

# 核心行业权重股等权篮子映射 (当东财板块K线网关不可用时自动作为代理序列源)
# 键位与 STATIC_SECTOR_MAP 的核实代码保持一致 (2026-10 复核)
STATIC_SECTOR_BASKETS = {
    "BK1036": ["688981", "002371", "688256"],  # 半导体
    "BK0448": ["000063", "600941", "601728"],  # 通信设备
    "BK0459": ["002475", "300476", "002384"],  # 电子元件 / PCB
    "BK1031": ["601012", "300274", "688599"],  # 光伏设备
    "BK1033": ["300750", "300014", "002812"],  # 电池
    "BK0473": ["600030", "000776", "601688"],  # 证券
    "BK0896": ["600519", "000858", "000568"],  # 白酒
    "BK0475": ["600036", "601398", "601288"],  # 银行
    "BK0474": ["601318", "601628", "601601"],  # 保险
    "BK0488": ["000002", "600048", "001979"],  # 房地产
    "BK1029": ["002594", "601238", "600104"],  # 汽车整车
    "BK0490": ["600760", "600893", "000768"],  # 军工
    "BK0538": ["600309", "002493", "600426"],  # 化学制品
    "BK0437": ["601088", "601225", "600188"],  # 煤炭
    "BK0496": ["601857", "600028", "600938"],  # 石油
    "BK0465": ["600276", "000538", "600085"],  # 化学制药
    "BK0450": ["601919", "600018", "601872"],  # 航运港口
    "BK0735": ["002230", "300308", "600845"],  # 计算机设备 / 算力
}

# 同花顺 6 位行业板块代码字典 (881xxx)，全部经 d.10jqka.com.cn/v6/line/bk_881xxx/01/last.js 实测核验。
# 已清除旧表中的串号与废弃代码（如 881185/881186/881187 不存在；881146 为燃气而非电池；
# 881145 为电力而非光伏设备；881165 为综合；881158 为零售；881115 为建筑材料；881273 为白酒）。
THS_SECTOR_MAP: Dict[str, str] = {
    "种植业与林业": "881101",
    "养殖业": "881102",
    "农产品加工": "881103",
    "煤炭开采加工": "881105", "煤炭": "881105", "煤炭行业": "881105",
    "油气开采及服务": "881107",
    "化学制品": "881109", "基础化工": "881109",
    "钢铁": "881112", "钢铁行业": "881112",
    "金属新材料": "881114",
    "建筑材料": "881115",
    "建筑装饰": "881116",
    "通用设备": "881117",
    "专用设备": "881118",
    "仪器仪表": "881119",
    "半导体": "881121", "BK1036": "881121",
    "光学光电子": "881122", "BK1038": "881122",
    "其他电子": "881123",
    "消费电子": "881124",
    "汽车整车": "881125", "BK1029": "881125",
    "汽车零部件": "881126", "BK0481": "881126",
    "汽车服务及其他": "881128",
    "通信设备": "881129", "BK0448": "881129",
    "计算机设备": "881130", "BK0735": "881130",
    "白色家电": "881131",
    "黑色家电": "881132",
    "饮料制造": "881133", "食品饮料": "881133",
    "食品加工制造": "881134",
    "纺织制造": "881135",
    "服装家纺": "881136",
    "造纸": "881137",
    "家居用品": "881139",
    "化学制药": "881140", "BK0465": "881140",
    "中药": "881141", "BK1040": "881141",
    "生物制品": "881142", "BK1044": "881142",
    "医药商业": "881143",
    "医疗器械": "881144", "BK1041": "881144",
    "电力": "881145", "电力行业": "881145", "BK0428": "881145",
    "燃气": "881146",
    "港口航运": "881148", "航运港口": "881148", "BK0450": "881148",
    "公路铁路运输": "881149",
    "机场航运": "881151",
    "物流": "881152", "BK0422": "881152",
    "房地产": "881153", "房地产开发": "881153", "BK0488": "881153",
    "银行": "881155", "银行业": "881155", "BK0475": "881155",
    "保险": "881156", "保险业": "881156", "BK0474": "881156",
    "证券": "881157", "券商": "881157", "证券行业": "881157", "BK0473": "881157",
    "零售": "881158", "商业百货": "881158",
    "贸易": "881159",
    "旅游及酒店": "881160", "旅游酒店": "881160", "BK0485": "881160",
    "酒店及餐饮": "881161",
    "通信服务": "881162",
    "文化传媒": "881164", "传媒": "881164", "BK0486": "881164",
    "综合": "881165",
    "军工装备": "881166", "国防军工": "881166", "军工": "881166", "BK0490": "881166",
    "非金属材料": "881167",
    "工业金属": "881168", "有色金属": "881168",
    "贵金属": "881169", "黄金": "881169", "BK0732": "881169",
    "小金属": "881170",
    "自动化设备": "881171",
    "电子化学品": "881172",
    "小家电": "881173",
    "厨卫电器": "881174",
    "医疗服务": "881175", "BK0727": "881175",
    "房地产服务": "881176",
    "互联网电商": "881177",
    "教育": "881178", "BK0740": "881178",
    "其他社会服务": "881179",
    "石油加工贸易": "881180",
    "环境治理": "881181",
    "美容护理": "881182",
    "农化制品": "881263",
    "化学纤维": "881264",
    "塑料制品": "881265",
    "橡胶制品": "881266",
    "能源金属": "881267",
    "工程机械": "881268",
    "轨交设备": "881269",
    "元件": "881270", "电子元件": "881270", "PCB": "881270", "BK0459": "881270",
    "IT服务": "881271",
    "软件开发": "881272",
    "白酒": "881273", "BK0896": "881273",
    "影视院线": "881274",
    "游戏": "881275", "BK1046": "881275",
    "军工电子": "881276", "BK1233": "881276",
    "电机": "881277",
    "电网设备": "881278", "特高压": "881278", "BK0457": "881278",
    "光伏设备": "881279", "光伏": "881279", "BK1031": "881279",
    "风电设备": "881280", "风电": "881280", "BK1032": "881280",
    "电池": "881281",
    "其他电源设备": "881282",
    "多元金融": "881283", "BK0738": "881283",
    "环保设备": "881284", "环保": "881284", "BK0728": "881284",
}

_THS_DYNAMIC_CODE_MAP: Dict[str, str] = {}


def _extract_ths_raw_code(token: str) -> Optional[str]:
    """把 THS_881121 / bk_881121 / 881121 归一化为 6 位同花顺代码。"""
    clean = token.strip()
    upper = clean.upper()
    if upper.startswith("THS_"):
        candidate = clean[4:]
        return candidate if candidate.isdigit() and len(candidate) == 6 else None
    if clean.lower().startswith("bk_"):
        candidate = clean[3:]
        return candidate if candidate.isdigit() and len(candidate) == 6 else None
    if clean.isdigit() and clean.startswith("881") and len(clean) == 6:
        return clean
    return None


def resolve_ths_sector_code(sector: str, sector_code: Optional[str] = None) -> Optional[str]:
    """解析为同花顺 6 位行业代码 (881xxx)，模糊命中多个不同代码时不静默挑一。"""
    direct = _extract_ths_raw_code(sector)
    if direct:
        return direct
    if sector_code:
        direct_code = _extract_ths_raw_code(sector_code)
        if direct_code:
            return direct_code
        if sector_code in THS_SECTOR_MAP:
            return THS_SECTOR_MAP[sector_code]
    clean = sector.strip()
    if clean in _THS_DYNAMIC_CODE_MAP:
        return _THS_DYNAMIC_CODE_MAP[clean]
    if clean in THS_SECTOR_MAP:
        return THS_SECTOR_MAP[clean]
    stripped = clean.rstrip("行业").rstrip("板块")
    if stripped in _THS_DYNAMIC_CODE_MAP:
        return _THS_DYNAMIC_CODE_MAP[stripped]
    if stripped in THS_SECTOR_MAP:
        return THS_SECTOR_MAP[stripped]
    combined = {**THS_SECTOR_MAP, **_THS_DYNAMIC_CODE_MAP}
    fuzzy_codes = {
        v for k, v in combined.items()
        if not k.startswith("BK") and (k == clean or k in clean or clean in k)
    }
    if len(fuzzy_codes) == 1:
        return next(iter(fuzzy_codes))
    return None




def resolve_sector_code(keyword: str) -> Optional[str]:
    """解析板块名称或代码为东财行业板块代码 (BKxxxxxx)；
    优先级: 静态别名字典 → 全量板块表精确同名 → 联想网关(优先行业MktNum=90) → 全量板块表唯一子串模糊。
    精确同名先于联想: 联想首个命中可能是概念板块或子行业, 会静默解析到字面不同的板块。
    """
    clean = keyword.strip()
    upper = clean.upper().replace("90.", "")
    if upper.startswith("BK") and upper[2:].isdigit():
        return upper

    # 1. 优先查内置高可靠标准板块映射
    if clean in STATIC_SECTOR_MAP:
        return STATIC_SECTOR_MAP[clean]
    stripped = clean.rstrip("行业").rstrip("板块")
    if stripped in STATIC_SECTOR_MAP:
        return STATIC_SECTOR_MAP[stripped]

    cache_key = f"sector_lookup_{clean}"
    cached = get_cached(cache_key)
    if cached:
        return cached

    def _remember(code: str) -> str:
        set_cached(cache_key, code, ttl=86400)
        return code

    # 2. 全量行业板块表精确同名 (日级缓存, 命中即字面一致)
    try:
        boards = fetch_industry_board_list()
        exact = next((b["code"] for b in boards if b["name"] == clean), None)
        if exact:
            return _remember(exact)
    except Exception:
        boards = None

    # 3. 东财建议网关联想 (轻量稳定; 行业板块 MktNum=90 优先于概念)
    try:
        suggest_url = f"https://searchapi.eastmoney.com/api/suggest/get?input={urllib.parse.quote(clean)}&type=14"
        sug_raw = http_get(suggest_url, timeout=3)
        sug_items = json.loads(sug_raw).get("QuotationCodeTable", {}).get("Data", []) or []
        bk_items = [x for x in sug_items
                    if x.get("Classify") == "BK" and str(x.get("Code", "")).startswith("BK")]
        pick = next((x for x in bk_items if x.get("MktNum") == "90"), None) or (bk_items[0] if bk_items else None)
        if pick:
            return _remember(str(pick["Code"]))
    except Exception:
        pass

    # 4. 兜底全量行业板块表唯一子串模糊 (多个命中视为歧义, 返回 None 由调用方报候选)
    if boards:
        fuzzy = [b for b in boards if clean in b["name"]]
        if len(fuzzy) == 1:
            return _remember(fuzzy[0]["code"])
    return None


def _sector_ma(closes: List[float], window: int) -> Optional[float]:
    return round(sum(closes[-window:]) / window, 2) if len(closes) >= window else None


def _sector_derived_metrics(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从板块日K rows 推导 SEI / 四层轮动所需的确定性指标。

    - new_high_shrink_days：最近 5 个交易日中「最高价创前 20 日新高且成交额较前一日缩量」的天数；
      需要完整 OHLCV + 成交额与至少 21 根 K 线，否则为 None（不得用收盘价或均额替代）。
    - consecutive_up_days：截至最新交易日连续收阳（close > 前收）天数。
    - above_ma20_days：截至最新交易日连续收盘站上 MA20 的天数。
    - days_since_20d_low：自近 20 日低点（含低点当日）以来的交易日数，作为趋势持续天数代理。
    - ma20_slope / ma20_change_pct_5d：MA20 相对 5 个交易日前的变化方向与幅度（±0.2% 阈值）。
    """
    metrics: Dict[str, Any] = {
        "new_high_shrink_days": None,
        "consecutive_up_days": None,
        "above_ma20_days": None,
        "days_since_20d_low": None,
        "ma20_slope": None,
        "ma20_change_pct_5d": None,
    }
    if not isinstance(rows, list) or not rows:
        return metrics
    closes = [safe_float(row.get("close"), None) for row in rows]
    if any(value is None or value <= 0 for value in closes):
        return metrics
    n = len(closes)

    if n >= 2:
        up_days = 0
        for idx in range(n - 1, 0, -1):
            if closes[idx] > closes[idx - 1]:
                up_days += 1
            else:
                break
        metrics["consecutive_up_days"] = up_days

    if n >= 20:
        ma20_series: List[Optional[float]] = [None] * n
        for idx in range(19, n):
            ma20_series[idx] = sum(closes[idx - 19: idx + 1]) / 20.0
        above_days = 0
        for idx in range(n - 1, 18, -1):
            if ma20_series[idx] is not None and closes[idx] > ma20_series[idx]:
                above_days += 1
            else:
                break
        metrics["above_ma20_days"] = above_days
        window = min(20, n)
        lowest = None
        lowest_idx = None
        for idx in range(n - window, n):
            value = safe_float(rows[idx].get("low"), None)
            if value is None or value <= 0:
                value = closes[idx]
            if lowest is None or value <= lowest:
                lowest = value
                lowest_idx = idx
        if lowest_idx is not None:
            metrics["days_since_20d_low"] = n - lowest_idx

    if n >= 25:
        ma20_now = sum(closes[-20:]) / 20.0
        ma20_prev = sum(closes[-25:-5]) / 20.0
        if ma20_prev > 0:
            change_pct = (ma20_now - ma20_prev) / ma20_prev * 100.0
            metrics["ma20_change_pct_5d"] = round(change_pct, 3)
            metrics["ma20_slope"] = ("up" if change_pct > 0.2 else "down" if change_pct < -0.2 else "flat")

    if n >= 21:
        highs = [safe_float(row.get("high"), None) for row in rows]
        amounts = [safe_float(row.get("amount_billion"), None) for row in rows]
        if all(value is not None and value > 0 for value in highs) and \
                all(value is not None and value >= 0 for value in amounts):
            shrink_high_days = 0
            evaluable = 0
            for idx in range(max(20, n - 5), n):
                prior_highs = highs[idx - 20: idx]
                if len(prior_highs) < 20 or idx < 1:
                    continue
                evaluable += 1
                if highs[idx] > max(prior_highs) and amounts[idx] < amounts[idx - 1]:
                    shrink_high_days += 1
            if evaluable > 0:
                metrics["new_high_shrink_days"] = shrink_high_days
    return metrics


def _fetch_ths_native_sector_kline(
    ths_code: str,
    requested_name: str,
    sector_code: Optional[str] = None,
    count: int = 60,
) -> Optional[Dict[str, Any]]:
    """同花顺行业原生日K网关（完整 OHLCV + 成交额），供东财兜底与同花顺口径直连复用。

    同一口径（ths_industry）下直接用同花顺 6 位行业代码取数，避免拿同花顺板块名去查东财
    板块表导致名称相同但成分不同（如 电池/燃气、传媒/文化传媒）的静默错配。
    """
    if not ths_code or not isinstance(count, int) or not 20 <= count <= 250:
        return None
    cache_key = make_cache_key("ths_sector_kline", sector=f"bk_{ths_code}", count=count)
    cached = get_cached(cache_key)
    if cached:
        return cached
    try:
        ths_url = f"https://d.10jqka.com.cn/v6/line/bk_{ths_code}/01/last.js"
        raw_ths = http_get(ths_url, timeout=4, encoding="gbk")
        if "(" not in raw_ths or ")" not in raw_ths:
            return None
        data_str = raw_ths[raw_ths.index("(") + 1: raw_ths.rindex(")")]
        obj = json.loads(data_str)
        parts = [b for b in obj.get("data", "").split(";") if b]
        rows = []
        for p in parts:
            fields = p.split(",")
            if len(fields) >= 7:
                d = fields[0]
                fmt_date = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else d
                close_val = safe_float(fields[4], None)
                open_val = safe_float(fields[1], None)
                high_val = safe_float(fields[2], None)
                low_val = safe_float(fields[3], None)
                amount_val = safe_float(fields[6], None)
                if close_val is None or close_val <= 0:
                    continue
                if open_val is None or high_val is None or low_val is None:
                    continue
                rows.append({
                    "date": fmt_date,
                    "open": open_val,
                    "high": high_val,
                    "low": low_val,
                    "close": close_val,
                    "amount_billion": (round(amount_val / 100000000.0, 2)
                                       if amount_val is not None and amount_val >= 0 else None),
                })
        rows = rows[-count:]
        closes = [r["close"] for r in rows]
        n = len(closes)
        if n < 2 or closes[-1] <= 0:
            return None
        amounts = [r["amount_billion"] for r in rows]
        prev_amount = amounts[-2] if n >= 2 else None
        latest_amount = amounts[-1]
        valid_5d_amounts = [a for a in amounts[-min(5, n):] if a is not None]
        res = {
            "source": "P3_THS_Sector_Kline",
            "sector_taxonomy": "ths_industry",
            "data_status": "ok",
            "ohlc_source": True,
            "sector_code": sector_code or f"THS_{ths_code}",
            "ths_code": f"bk_{ths_code}",
            "sector_name": obj.get("name") or requested_name,
            "requested_name": requested_name,
            "valid_bars": n,
            "latest_date": rows[-1]["date"],
            "latest_close": closes[-1],
            "latest_open": rows[-1]["open"],
            "latest_high": rows[-1]["high"],
            "latest_low": rows[-1]["low"],
            "latest_change_pct": _sector_return(closes, 1),
            "ma5": _sector_ma(closes, 5),
            "ma10": _sector_ma(closes, 10),
            "ma20": _sector_ma(closes, 20),
            "ma60": _sector_ma(closes, 60),
            "recent_3d_return": _sector_return(closes, 3),
            "recent_5d_return": _sector_return(closes, 5),
            "recent_10d_return": _sector_return(closes, 10),
            "recent_20d_return": _sector_return(closes, 20),
            "recent_60d_return": _sector_return(closes, 60),
            "high_20d": max(r["high"] for r in rows[-min(20, n):]),
            "low_20d": min(r["low"] for r in rows[-min(20, n):]),
            "high_60d": max(r["high"] for r in rows[-min(60, n):]),
            "low_60d": min(r["low"] for r in rows[-min(60, n):]),
            "latest_amount_billion": latest_amount,
            "prev_amount_billion": prev_amount,
            "amount_ratio_1d": (
                round(latest_amount / prev_amount, 2)
                if latest_amount is not None and prev_amount and prev_amount > 0 else None
            ),
            **_compute_sector_volume_horizon(amounts),
            "note": "同花顺行业原生日K网关(完整OHLCV+真实成交额口径)；使用前核对 latest_date；amount_ratio_1d 即板块资金延续评分成交连续度 V 项的直接输入",
        }
        res.update(_sector_derived_metrics(rows))
        if n < count:
            res["data_status"] = "partial"
            res["note"] += f"；实际仅取得 {n} 根 (不足请求的 {count} 根)"
        set_cached(cache_key, res, ttl=ttl_for_history(rows[-1]["date"], live=True))
        return res
    except Exception:
        return None


def _sector_return(closes: List[float], window: int) -> str:
    n = len(closes)
    w = min(window, n - 1)  # 序列不足窗口时退化为可得区间
    base = closes[-(w + 1)]
    return f"{((closes[-1] - base) / base * 100):+.2f}%" if base > 0 else "N/A"


def _compute_sector_volume_horizon(amounts: List[Optional[float]]) -> Dict[str, Any]:
    """计算板块 3/5/10 日成交额均值与活跃度斜率，补齐资金延续时间维度。"""
    n = len(amounts)
    if n == 0:
        return {}

    def _window_avg(window: int) -> Optional[float]:
        slice_vals = amounts[-min(window, n):]
        valid = [v for v in slice_vals if v is not None]
        if len(valid) != len(slice_vals) or not valid:
            return None
        return round(sum(valid) / len(valid), 2)

    avg_3 = _window_avg(3)
    avg_5 = _window_avg(5)
    avg_10 = _window_avg(10)
    return {
        "avg_amount_3d_billion": avg_3,
        "avg_amount_5d_billion": avg_5,
        "avg_amount_10d_billion": avg_10,
        "amount_ratio_3d_vs_10d": round(avg_3 / avg_10, 2) if avg_3 is not None and avg_10 and avg_10 > 0 else None,
        "amount_ratio_5d_vs_10d": round(avg_5 / avg_10, 2) if avg_5 is not None and avg_10 and avg_10 > 0 else None,
    }


def fetch_sector_kline(sector: str, count: int = 130, prefer_ths: bool = True) -> Dict[str, Any]:
    """
    获取行业板块指数日K序列、均线体系、区间涨幅与资金证据。
    主源策略（同花顺主源化）：
    - 传入 THS 代码或中文行业名时优先直连同花顺行业原生日K（完整 OHLCV + 成交额，绕开东财 clist/push2his）；
    - 显式传入东财 BK 代码，或同花顺未覆盖/不可用时，走东财标准K线 → fflow daykline → 等权篮子兜底。
    - `prefer_ths=False`（供东财资金流口径的轮动证据包强制同口径取数）：跳过所有
      同花顺主源/兜底，只允许东财板块 K 线、东财 fflow 或等权篮子代理。
    """
    if not isinstance(count, int) or not 20 <= count <= 250:
        return {"error": "count 必须是 20 至 250 的整数", "data_status": "unavailable"}

    clean = sector.strip()
    upper = clean.upper().replace("90.", "")
    explicit_bk = upper.startswith("BK") and upper[2:].isdigit()
    explicit_ths = _extract_ths_raw_code(clean)
    failed_sources: List[str] = []

    cache_key = make_cache_key("sector_kline", sector=(f"THS_{explicit_ths}" if explicit_ths else clean), count=count)
    cached = get_cached(cache_key)
    if cached:
        return cached

    # 1. 同花顺显式代码或中文行业名优先走同花顺原生行业K线（避免触发东财 clist/push2his）
    if prefer_ths and explicit_ths:
        ths_res = _fetch_ths_native_sector_kline(explicit_ths, clean, None, count)
        if ths_res:
            set_cached(cache_key, ths_res, ttl=ttl_for_history(ths_res.get("latest_date"), live=True))
            return ths_res
        return {
            "error": f"未获取到同花顺板块日K序列: {sector}",
            "data_status": "unavailable",
            "source_unavailable": True,
            "unavailable_sources": [f"ths_native_kline(bk_{explicit_ths})"],
        }

    ths_primary_code = None if (explicit_bk or not prefer_ths) else resolve_ths_sector_code(clean)
    if ths_primary_code:
        ths_res = _fetch_ths_native_sector_kline(ths_primary_code, clean, None, count)
        if ths_res:
            set_cached(cache_key, ths_res, ttl=ttl_for_history(ths_res.get("latest_date"), live=True))
            return ths_res
        failed_sources.append("ths_native_kline(响应无有效K线)")

    # 2. 显式 BK 代码或同花顺未覆盖/失败：回退东财行业解析与标准K线
    sector_code = resolve_sector_code(sector)
    if not sector_code:
        err: Dict[str, Any] = {
            "error": f"无法解析板块: {sector} (支持行业中文名、同花顺 THS_881xxx 或东财 BK 代码)",
            "data_status": "unavailable",
        }
        try:
            boards = fetch_industry_board_list()
            candidates = [f"{b['name']}({b['code']})" for b in boards if clean and clean in b["name"]][:8]
            if candidates:
                err["sector_candidates"] = candidates
                err["error"] += f"；相关行业板块候选: {', '.join(candidates)}"
        except Exception:
            pass
        return err

    bk_cache_key = make_cache_key("sector_kline", sector=sector_code, count=count)
    cached_bk = get_cached(bk_cache_key)
    if cached_bk:
        return cached_bk

    # 东财标准K线 (完整 OHLCV + 成交额)
    try:
        kline_url = (
            "/api/qt/stock/kline/get"
            f"?secid=90.{sector_code}&klt=101&fqt=1&lmt={count}&end=20500101"
            "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57"
        )
        data = (json.loads(em_kline_get(kline_url, timeout=5)).get("data") or {})
        klines = data.get("klines") or []
        rows = []
        for line in klines[-count:]:
            parts = line.split(",")
            if len(parts) >= 7:
                rows.append({
                    "date": parts[0],
                    "open": safe_float(parts[1], 0.0),
                    "close": safe_float(parts[2], 0.0),
                    "high": safe_float(parts[3], 0.0),
                    "low": safe_float(parts[4], 0.0),
                    "amount_billion": round(safe_float(parts[6], 0.0) / 100000000.0, 2),
                })
        closes = [r["close"] for r in rows]
        n = len(closes)
        if n >= 2 and closes[-1] > 0:
            amounts = [r["amount_billion"] for r in rows]
            prev_amount = amounts[-2] if n >= 2 else None
            res = {
                "source": "P3_Eastmoney_Sector_Kline",
                "sector_taxonomy": "eastmoney_industry",
                "data_status": "ok",
                "ohlc_source": True,
                "sector_code": sector_code,
                "sector_name": data.get("name", sector),
                "valid_bars": n,
                "latest_date": rows[-1]["date"],
                "latest_close": closes[-1],
                "latest_open": rows[-1]["open"],
                "latest_high": rows[-1]["high"],
                "latest_low": rows[-1]["low"],
                "latest_change_pct": _sector_return(closes, 1),
                "ma5": _sector_ma(closes, 5),
                "ma10": _sector_ma(closes, 10),
                "ma20": _sector_ma(closes, 20),
                "ma60": _sector_ma(closes, 60),
                "recent_3d_return": _sector_return(closes, 3),
                "recent_5d_return": _sector_return(closes, 5),
                "recent_10d_return": _sector_return(closes, 10),
                "recent_20d_return": _sector_return(closes, 20),
                "recent_60d_return": _sector_return(closes, 60),
                "high_20d": max(r["high"] for r in rows[-min(20, n):]),
                "low_20d": min(r["low"] for r in rows[-min(20, n):]),
                "high_60d": max(r["high"] for r in rows[-min(60, n):]),
                "low_60d": min(r["low"] for r in rows[-min(60, n):]),
                "latest_amount_billion": amounts[-1],
                "prev_amount_billion": prev_amount,
                "amount_ratio_1d": round(amounts[-1] / prev_amount, 2) if prev_amount and prev_amount > 0 else None,
                **_compute_sector_volume_horizon(amounts),
                "note": "完整OHLCV+成交额口径 (东财板块标准K线)；amount_ratio_1d 即板块资金延续评分 (Capital Continuity) 成交连续度 V 项的直接输入",
            }
            res.update(_sector_derived_metrics(rows))
            if n < count:
                res["data_status"] = "partial"
                res["note"] += f"；实际仅取得 {n} 根 (不足请求的 {count} 根)"
            set_cached(bk_cache_key, res, ttl=ttl_for_history(rows[-1]["date"], live=True))
            return res
        failed_sources.append("eastmoney_standard_kline(响应无有效K线)")
    except Exception as exc:
        failed_sources.append(f"eastmoney_standard_kline({type(exc).__name__})")

    # 备源 1: 同花顺板块原生日K (主要兜底显式 BK 代码传入且东财失败场景)
    ths_code = resolve_ths_sector_code(sector, sector_code)
    if prefer_ths and ths_code and ths_code != ths_primary_code:
        ths_res = _fetch_ths_native_sector_kline(ths_code, sector, sector_code, count)
        if ths_res:
            set_cached(bk_cache_key, ths_res, ttl=ttl_for_history(ths_res.get("latest_date"), live=True))
            return ths_res
        failed_sources.append("ths_native_kline(响应无有效K线)")

    # 备源 2: fflow daykline (收盘序列 + 主力净额, 无盘中高低价与成交额)
    url = (
        "/api/qt/stock/fflow/daykline/get"
        f"?lmt={count}&klt=101&secid=90.{sector_code}&secid2=90.{sector_code}"
        "&fields1=f1,f2,f3,f7&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"
    )
    try:
        data = json.loads(em_kline_get(url, timeout=5)).get("data") or {}
        klines = data.get("klines") or []
        if len(klines) >= 2:
            rows = []
            for line in klines[-count:]:
                parts = line.split(",")
                if len(parts) >= 13:
                    rows.append({
                        "date": parts[0],
                        "close": safe_float(parts[11], 0.0),
                        "change_pct": f"{safe_float(parts[12], 0.0):+.2f}%",
                        "main_net_inflow_billion": round(safe_float(parts[1], 0.0) / 100000000.0, 2),
                    })
            closes = [r["close"] for r in rows]
            n = len(closes)
            if n >= 2 and closes[-1] > 0:
                res = {
                    "source": "P3_Eastmoney_Sector_Kline",
                    "sector_taxonomy": "eastmoney_industry",
                    "data_status": "ok",
                    "ohlc_source": False,
                    "sector_code": sector_code,
                    "sector_name": data.get("name", sector),
                    "valid_bars": n,
                    "latest_date": rows[-1]["date"],
                    "latest_close": closes[-1],
                    "latest_change_pct": rows[-1]["change_pct"],
                    "ma5": _sector_ma(closes, 5),
                    "ma10": _sector_ma(closes, 10),
                    "ma20": _sector_ma(closes, 20),
                    "ma60": _sector_ma(closes, 60),
                    "recent_5d_return": _sector_return(closes, 5),
                    "recent_20d_return": _sector_return(closes, 20),
                    "recent_60d_return": _sector_return(closes, 60),
                    "high_close_20d": max(closes[-min(20, n):]),
                    "low_close_20d": min(closes[-min(20, n):]),
                    "high_close_60d": max(closes[-min(60, n):]),
                    "low_close_60d": min(closes[-min(60, n):]),
                    "cum_main_net_inflow_5d_billion": round(sum(r["main_net_inflow_billion"] for r in rows[-5:]), 2),
                    "cum_main_net_inflow_20d_billion": round(sum(r["main_net_inflow_billion"] for r in rows[-min(20, n):]), 2),
                    "note": "收盘序列来自东财板块资金流日K网关 (无盘中高低价与成交额, 高低点为收盘价口径)；近5/20日主力净流入累计为板块资金延续证据",
                }
                res.update(_sector_derived_metrics(rows))
                if n < count:
                    res["data_status"] = "partial"
                    res["note"] += f"；实际仅取得 {n} 根 (不足请求的 {count} 根)"
                set_cached(cache_key, res, ttl=ttl_for_history(rows[-1]["date"], live=True))
                return res
        failed_sources.append("eastmoney_fflow_daykline(响应无有效K线)")
    except Exception as exc:
        failed_sources.append(f"eastmoney_fflow_daykline({type(exc).__name__})")

    # 兜底2: 若东财板块K线与资金流日K皆不可用，但该板块在 STATIC_SECTOR_BASKETS 中，自动由 fetch_basket_index 构造等权代理日K
    try:
        basket_stocks = STATIC_SECTOR_BASKETS.get(sector_code)
        if not basket_stocks:
            for k, v in STATIC_SECTOR_MAP.items():
                if v == sector_code and v in STATIC_SECTOR_BASKETS:
                    basket_stocks = STATIC_SECTOR_BASKETS[v]
                    break
        if basket_stocks:
            basket_res = fetch_basket_index(basket_stocks, count=min(count, 60))
            if isinstance(basket_res, dict) and not basket_res.get("error") and basket_res.get("series"):
                bars = basket_res.get("series", [])
                closes = [b["level"] for b in bars]
                n = len(closes)
                if n >= 2:
                    res = {
                        "source": "P3_Constructed_Basket_Proxy",
                        "sector_taxonomy": "eastmoney_industry",
                        "data_status": "partial",
                        "ohlc_source": False,
                        "sector_code": sector_code,
                        "sector_name": sector,
                        "valid_bars": n,
                        "latest_date": bars[-1]["date"],
                        "latest_close": closes[-1],
                        "latest_change_pct": bars[-1].get("change_pct", "0.00%"),
                        "ma5": _sector_ma(closes, 5),
                        "ma10": _sector_ma(closes, 10),
                        "ma20": _sector_ma(closes, 20),
                        "ma60": _sector_ma(closes, 60),
                        "recent_5d_return": _sector_return(closes, 5),
                        "recent_20d_return": _sector_return(closes, 20),
                        "recent_60d_return": _sector_return(closes, 60),
                        "note": f"东财板块日K源不可用，已自动采用核心权重股 ({','.join(basket_stocks)}) 等权篮子代理序列（日度再平衡口径，仅供方向参考）",
                    }
                    set_cached(cache_key, res, ttl=ttl_for_history(bars[-1]["date"], live=True))
                    return res
    except Exception:
        pass

    return {
        "error": f"未获取到板块日K序列: {sector}",
        "data_status": "unavailable",
        "source_unavailable": True,
        "unavailable_sources": failed_sources,
        "note": "东财板块K线网关临时不可用 (含镜像域名), 同花顺与资金流日K兜底亦未取到有效数据; 稍后重试",
        "hint": "可改用 get_basket_index 传入板块主要成分股构造等权代理序列 (使用边界见公共研究契约)",
    }


def fetch_basket_index(stocks: List[str], count: int = 20) -> Dict[str, Any]:
    """
    以腾讯前复权日K构造等权篮子指数（日度再平衡口径：篮子日收益 = 成分股当日收益的等权均值）
    用途：东财板块指数网关抖动时的代理序列（如保险 BK0474、银行 BK0475 等大票行业，等权覆盖度高）、
    主线篮子相对强度对照。输出为构造序列（series_type=equal_weight_constructed），
    只能用于方向性对照，不得用于精确评分阈值——使用边界见公共研究契约
    """
    if not isinstance(stocks, list) or len(stocks) < 2 or len(stocks) > 10:
        return {"error": "stocks 必须是 2 至 10 个标的的数组", "data_status": "unavailable"}
    if not all(isinstance(s, str) and s.strip() for s in stocks):
        return {"error": "stocks 必须是非空字符串数组", "data_status": "unavailable"}
    if not isinstance(count, int) or not 5 <= count <= 60:
        return {"error": "count 必须是 5 至 60 的整数", "data_status": "unavailable"}

    cache_key = f"basket_{'|'.join(dict.fromkeys(s.strip() for s in stocks))}_{count}"
    cached = get_cached(cache_key)
    if cached:
        return cached

    # 1. 逐标的拉取前复权收盘序列 (去重; 停牌/未上市日期自然缺失, 由 ffill 与按日可用集处理)
    series_by_stock: Dict[str, Dict[str, float]] = {}
    succeeded: List[str] = []
    failed: List[str] = []
    for raw in dict.fromkeys(stocks):
        ts_code = normalize_symbol(raw)
        try:
            url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={ts_code},day,,,{count + 1},qfq"
            data = json.loads(http_get(url, timeout=5)).get("data", {}).get(ts_code, {})
            bars = data.get("qfqday") or []
            if not bars:
                # 与 fetch_stock_kline 的前复权硬门槛保持一致：缺失前复权序列即判失败，
                # 不得静默回退未复权 day 序列，否则同一篮子内会混用两种复权口径污染相对强度。
                failed.append(f"{raw}(无前复权序列)")
                continue
            closes = {str(r[0]): float(r[2]) for r in bars[-(count + 1):] if len(r) >= 3}
            if len(closes) >= 2:
                series_by_stock[ts_code] = closes
                succeeded.append(f"{raw}({ts_code})")
            else:
                failed.append(str(raw))
        except Exception:
            failed.append(str(raw))

    if len(series_by_stock) < 2:
        return {
            "error": f"有效成分股不足 2 只 (成功: {succeeded or '无'}; 失败: {failed or '无'})",
            "data_status": "unavailable",
        }

    # 2. 交易日并集 + 逐标的 ffill; 每日收益只纳入当日有前收盘价的标的
    all_dates = sorted({d for s in series_by_stock.values() for d in s})
    basket_dates = all_dates[-(count + 1):]
    if len(basket_dates) < 2:
        return {"error": "有效交易日不足", "data_status": "unavailable"}

    levels: List[Dict[str, Any]] = []
    level = 100.0
    prev_date: Optional[str] = None
    for d in basket_dates:
        if prev_date is not None:
            rets = []
            for closes in series_by_stock.values():
                cur = closes.get(d) or _last_close_on_or_before(closes, d)
                prev = closes.get(prev_date) or _last_close_on_or_before(closes, prev_date)
                if cur is not None and prev is not None and prev > 0:
                    rets.append(cur / prev - 1.0)
            if rets:
                level *= (1.0 + sum(rets) / len(rets))
            levels.append({
                "date": d,
                "level": round(level, 2),
                "change_pct": f"{(sum(rets) / len(rets) * 100):+.2f}%" if rets else "0.00%",
                "stocks_counted": len(rets),
            })
        else:
            levels.append({"date": d, "level": 100.0, "change_pct": "0.00% (基期)", "stocks_counted": len(series_by_stock)})
        prev_date = d

    ret_5 = _basket_return(levels, 5)
    ret_20 = _basket_return(levels, 20)
    res = {
        "source": "P3_Tencent_Constructed_Basket",
        "data_status": "partial" if failed else "ok",
        "series_type": "equal_weight_constructed",
        "basket_size": len(series_by_stock),
        "stocks_succeeded": succeeded,
        "stocks_failed": failed,
        "valid_bars": len(levels) - 1,
        "latest_date": levels[-1]["date"],
        "latest_level": levels[-1]["level"],
        "recent_5d_return": ret_5,
        "recent_20d_return": ret_20,
        "series": levels,
        "note": ("等权构造序列 (日度再平衡口径, 腾讯前复权收盘): 与板块官方市值加权指数存在口径差异, "
                 "只能用于方向性强弱对照, 不得用于精确评分阈值或赔率计算; 报告中必须标注'代理序列'并披露成分覆盖度"),
    }
    if failed:
        res["note"] += f"；未纳入成分: {', '.join(failed)}"
    set_cached(cache_key, res, ttl=300)
    return res


def _last_close_on_or_before(closes: Dict[str, float], date_str: str) -> Optional[float]:
    """返回 closes 中不晚于 date_str 的最近收盘价 (处理停牌/迟到上市)"""
    earlier = [d for d in closes if d <= date_str]
    return closes[max(earlier)] if earlier else None


def _basket_return(levels: List[Dict[str, Any]], window: int) -> str:
    if len(levels) < window + 1:
        w = len(levels) - 1
    else:
        w = window
    if w <= 0 or levels[-(w + 1)]["level"] <= 0:
        return "N/A"
    return f"{((levels[-1]['level'] - levels[-(w + 1)]['level']) / levels[-(w + 1)]['level'] * 100):+.2f}%"


DEFENSIVE_SECTOR_KEYWORDS = (
    "银行", "保险", "电力", "公用事业", "煤炭", "石油", "燃气", "高速公路",
    "港口", "水务", "白酒", "食品饮料", "红利",
)
SECTOR_FLOW_SNAPSHOT_KEEP = 30


def _defensive_flow_summary(sectors: List[Dict[str, Any]]) -> Tuple[Optional[float], Optional[bool]]:
    """从全量行业资金流计算防御板块净流入合计与是否净流入（用于轮动 State 2/3 分流证据）。"""
    matched = [
        item for item in sectors
        if isinstance(item, dict) and any(key in str(item.get("name") or "") for key in DEFENSIVE_SECTOR_KEYWORDS)
    ]
    if not matched:
        return None, None
    total = round(sum(safe_float(item.get("net_inflow_billion"), 0.0) or 0.0 for item in matched), 2)
    return total, total > 0


def _sector_flow_cache_dir() -> Optional[Path]:
    """本地按日板块资金流快照目录（东财限流/同花顺兜底时恢复多日覆盖）。"""
    try:
        override = os.environ.get("STOCK_PROMPT_SECTOR_CACHE_DIR")
        base = Path(override).expanduser() if override else (
            Path(os.environ["STOCK_PROMPT_HOME"]).expanduser() / "cache" / "sector_fund_flow"
            if os.environ.get("STOCK_PROMPT_HOME")
            else Path.home() / ".stock-prompt" / "cache" / "sector_fund_flow"
        )
        return base
    except Exception:
        return None


def _persist_sector_flow_snapshot(res: Dict[str, Any], sectors: List[Dict[str, Any]]) -> Optional[str]:
    """收盘后把当日全量板块资金流快照落盘（仅 15:00 后；盘中快照不固化，避免污染历史）。

    仅保存与响应一致的 sector_taxonomy，后续回补只在相同 taxonomy 内拼接，避免同花顺/东财口径混用。
    """
    try:
        now = _now_cn()
        if now.hour < 15:
            return None
        cache_dir = _sector_flow_cache_dir()
        if not cache_dir:
            return None
        date_str = normalize_date(res.get("date")) or now.strftime("%Y-%m-%d")
        if not date_str:
            return None
        payload = {
            "date": date_str,
            "source": res.get("source"),
            "sector_taxonomy": res.get("sector_taxonomy") or "eastmoney_industry",
            "captured_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "sectors": [
                {
                    "name": item.get("name"),
                    "code": item.get("code"),
                    "ths_code": item.get("ths_code"),
                    "change_pct": item.get("change_pct"),
                    "change_val": item.get("change_val"),
                    "net_inflow_billion": item.get("net_inflow_billion"),
                    "turnover_billion": item.get("turnover_billion"),
                    "top_stock_name": item.get("top_stock_name"),
                    "top_stock_code": item.get("top_stock_code"),
                }
                for item in sectors if isinstance(item, dict) and item.get("name")
            ],
        }
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / f"{date_str}.json"
        tmp = cache_dir / f".{date_str}.json.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, target)
        # 只保留最近 N 个交易日快照，避免目录无限增长
        files = sorted(cache_dir.glob("????-??-??.json"))
        for stale in files[:-SECTOR_FLOW_SNAPSHOT_KEEP]:
            try:
                stale.unlink()
            except OSError:
                pass
        return date_str
    except Exception:
        return None


def _load_sector_flow_snapshots(taxonomy: str, days: int, before_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """加载与当前 taxonomy 一致的历史日快照（按日期升序，最多 days 个）。"""
    cache_dir = _sector_flow_cache_dir()
    if not cache_dir or not cache_dir.is_dir():
        return []
    snapshots: List[Dict[str, Any]] = []
    for path in sorted(cache_dir.glob("????-??-??.json")):
        date_str = path.stem
        if before_date and date_str >= before_date:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict) or (payload.get("sector_taxonomy") or "eastmoney_industry") != taxonomy:
            continue
        if not isinstance(payload.get("sectors"), list) or not payload["sectors"]:
            continue
        payload["date"] = normalize_date(payload.get("date") or date_str) or date_str
        snapshots.append(payload)
    return snapshots[-max(days, 1):]


def _merge_local_sector_history(
    res: Dict[str, Any],
    sectors: List[Dict[str, Any]],
    taxonomy: str,
    days: int,
    anchor_date: Optional[str],
) -> None:
    """把同日历本地快照合并进资金流历史，并输出实际观测天数与逐日领涨排行。

    - 远程历史优先（同日期覆盖本地快照），本地只补缺失日期；
    - 仅合并同 taxonomy 快照，跨口径不拼接；
    - observed_dates 包含当日（当前响应日期），供覆盖率审计按实际覆盖天数计。
    """
    if days <= 1:
        return
    anchor = anchor_date or normalize_date(res.get("date")) or _now_cn().strftime("%Y-%m-%d")
    snapshots = _load_sector_flow_snapshots(taxonomy, days - 1, before_date=anchor)
    by_date: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for snap in snapshots:
        date_str = snap.get("date")
        if not date_str:
            continue
        mapping: Dict[str, Dict[str, Any]] = {}
        for item in snap.get("sectors") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            mapping[str(item["name"])] = item
            if item.get("code"):
                mapping[str(item["code"])] = item
        by_date[date_str] = mapping
    # 当日响应自身作为 T 日行参与合并（仅当至少有一个历史本地快照可合并时才补，避免伪造历史）
    today_map: Dict[str, Dict[str, Any]] = {}
    for item in sectors or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        today_map[str(item["name"])] = item
        if item.get("code"):
            today_map[str(item["code"])] = item

    used_local = False
    for entry_key in ("top_inflow_sectors", "top_outflow_sectors"):
        for entry in res.get(entry_key) or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            code = str(entry.get("code") or "")
            existing = [row for row in (entry.get("history") or []) if isinstance(row, dict) and row.get("date")]
            merged: Dict[str, Dict[str, Any]] = {
                normalize_date(row.get("date")) or str(row.get("date")): dict(row) for row in existing
            }
            added_local = False
            for date_str, mapping in by_date.items():
                if date_str in merged:
                    continue
                snap_item = mapping.get(name) or (mapping.get(code) if code else None)
                if not snap_item:
                    continue
                merged[date_str] = {
                    "date": date_str,
                    "main_net_inflow_billion": round(safe_float(snap_item.get("net_inflow_billion"), 0.0) or 0.0, 2),
                    "change_pct": snap_item.get("change_pct") or "N/A",
                    "source": "local_snapshot_cache",
                }
                used_local = True
                added_local = True
            date_today_current = normalize_date(res.get("date")) or anchor
            if added_local and date_today_current:
                if date_today_current not in merged:
                    today_item = today_map.get(name) or (today_map.get(code) if code else None)
                    if today_item:
                        merged[date_today_current] = {
                            "date": date_today_current,
                            "main_net_inflow_billion": round(
                                safe_float(today_item.get("net_inflow_billion"), 0.0) or 0.0, 2),
                            "change_pct": today_item.get("change_pct") or "N/A",
                            "source": "current_response",
                        }
            if merged:
                rows = [merged[key] for key in sorted(merged)][-days:]
                entry["history"] = rows
                entry["cum_net_inflow_billion"] = round(
                    sum(safe_float(row.get("main_net_inflow_billion"), 0.0) or 0.0 for row in rows), 2)
                entry["fund_flow_trend"] = fund_flow_trend_label(rows)
                row_sources = {row.get("source") for row in rows}
                if "local_snapshot_cache" in row_sources:
                    non_local = row_sources - {"local_snapshot_cache", "current_response"}
                    entry["history_source"] = "remote+local_snapshot" if non_local else "local_snapshot_cache"

    # 当前交易日领涨排行（用于 migration_rankings 的 T 日）
    snapshot_rankings: Dict[str, List[str]] = {}
    date_today = normalize_date(res.get("date")) or anchor
    if sectors:
        sorted_today = sorted(
            [s for s in sectors if isinstance(s, dict) and s.get("name")],
            key=lambda s: safe_float(s.get("net_inflow_billion"), 0.0) or 0.0,
            reverse=True,
        )
        snapshot_rankings[date_today] = [str(s["name"]) for s in sorted_today[:12]]
    for snap in snapshots:
        date_str = snap.get("date")
        if not date_str:
            continue
        sorted_snap = sorted(
            [s for s in snap["sectors"] if isinstance(s, dict) and s.get("name")],
            key=lambda s: safe_float(s.get("net_inflow_billion"), 0.0) or 0.0,
            reverse=True,
        )
        snapshot_rankings[date_str] = [str(s["name"]) for s in sorted_snap[:12]]

    observed_dates = {date_today} if date_today else set()
    for entry_key in ("top_inflow_sectors", "top_outflow_sectors"):
        for entry in res.get(entry_key) or []:
            if not isinstance(entry, dict):
                continue
            for row in entry.get("history") or []:
                if isinstance(row, dict) and row.get("date"):
                    normalized = normalize_date(row.get("date"))
                    if normalized:
                        observed_dates.add(normalized)
    observed = sorted(day for day in observed_dates if day <= (anchor or day))[-days:]
    res["history_days_requested"] = days
    res["history_days_observed"] = len(observed)
    res["history_days"] = len(observed)
    res["observed_dates"] = observed
    res["history_status"] = (
        "complete" if len(observed) >= days else "partial" if len(observed) > 1 else "unavailable"
    )
    res["history_unavailable"] = len(observed) <= 1
    if len(observed) <= 1:
        reason = res.get("history_unavailable_reason") or (
            "上游无 N 日历史回补，且本地尚无同口径按日快照；history/cum/trend 字段缺失"
        )
        res["history_unavailable_reason"] = reason
    if used_local:
        res["history_source"] = "local_snapshot_cache"
    if snapshot_rankings:
        res["local_snapshot_rankings"] = snapshot_rankings
    res["history_note"] = (
        f"实际观测 {len(observed)}/{days} 个交易日；本地按日快照仅在同 sector_taxonomy 内拼接，"
        "远程历史优先，缺失日才用本地快照补齐；不得跨口径合并"
    )


def _fetch_ths_sector_fund_flow(count: int, days: int) -> Dict[str, Any]:
    """同花顺行业资金流主源抓取与结构化组装（同口径本地快照补历史）。"""
    ths_url = "https://data.10jqka.com.cn/funds/hyzjl/"
    ths_raw = http_get(ths_url, timeout=5, encoding="gbk")
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", ths_raw, re.DOTALL)
    sectors: List[Dict[str, Any]] = []
    for r in rows[1:]:
        cols = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.DOTALL)]
        if len(cols) >= 10:
            code_match = re.search(r"/detail/code/(\d+)/", r)
            ths_code = code_match.group(1) if code_match else ""
            stock_match = re.search(r"stockpage\.10jqka\.com\.cn/(\d+)/", r)
            stock_code = stock_match.group(1) if stock_match else ""
            s_name = cols[1]
            if ths_code and s_name:
                _THS_DYNAMIC_CODE_MAP[s_name] = ths_code
            stripped_name = s_name.rstrip("行业").rstrip("板块")
            # 同花顺口径保留原生 THS_881xxx 身份，避免映射到东财 BK 代码后跨口径串号
            s_code = (f"THS_{ths_code}" if ths_code else "") or STATIC_SECTOR_MAP.get(s_name) \
                or STATIC_SECTOR_MAP.get(stripped_name) or "N/A"
            chg_val = safe_float(cols[3].rstrip("%"), 0.0)
            net_inflow_b = safe_float(cols[6], 0.0)
            inflow_b = safe_float(cols[4], 0.0)
            outflow_b = safe_float(cols[5], 0.0)
            turnover_b = round(inflow_b + outflow_b, 2)
            sectors.append({
                "code": s_code,
                "ths_code": ths_code,
                "name": s_name,
                "change_pct": f"{chg_val:+.2f}%",
                "change_val": chg_val,
                "turnover_billion": turnover_b,
                "net_inflow_billion": net_inflow_b,
                "top_stock_name": cols[8],
                "top_stock_code": stock_code,
                "top_stock_pct": cols[9],
            })
    if not sectors:
        raise ValueError("同花顺行业资金流返回为空")

    sorted_by_inflow = sorted(sectors, key=lambda x: x["net_inflow_billion"], reverse=True)
    top_inflows = sorted_by_inflow[:count]
    top_outflows = sorted_by_inflow[-count:][::-1]
    sorted_by_gain = sorted(sectors, key=lambda x: x["change_val"], reverse=True)
    top_gainers = sorted_by_gain[:count]
    top_losers = sorted_by_gain[-count:][::-1]

    res: Dict[str, Any] = {
        "source": "P3_THS_Sector_Fund_Flow",
        "data_status": "ok",
        "sector_taxonomy": "ths_industry",
        "date": _live_fund_flow_date(),
        "note": (
            "同花顺 50 大行业资金流主源（ths_industry 口径，绕开东财 push2 限流）；"
            "主力净流入与成交额为实时口径，跨时点对比前先核对 sector_taxonomy"
        ),
        "active_sectors_count": sum(1 for s in sectors if abs(s["change_val"]) >= 2.0),
        "active_sectors_definition": "涨跌幅绝对值 >= 2.0% 的行业板块数",
        "total_sectors_tracked": len(sectors),
        "top_inflow_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "code": s["code"],
                "ths_code": s.get("ths_code"),
                "change_pct": s["change_pct"],
                "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                "net_inflow_billion": f"{s['net_inflow_billion']:+.2f} 亿",
                "leading_stock": f"{s['top_stock_name']}({s['top_stock_code']})" if s["top_stock_code"] else s["top_stock_name"],
            }
            for i, s in enumerate(top_inflows)
        ],
        "top_outflow_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "code": s["code"],
                "ths_code": s.get("ths_code"),
                "change_pct": s["change_pct"],
                "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                "net_outflow_billion": f"{s['net_inflow_billion']:+.2f} 亿",
                "leading_stock": f"{s['top_stock_name']}({s['top_stock_code']})" if s["top_stock_code"] else s["top_stock_name"],
            }
            for i, s in enumerate(top_outflows)
        ],
        "top_gainer_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "code": s["code"],
                "change_pct": s["change_pct"],
                "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                "net_inflow": f"{s['net_inflow_billion']:+.2f} 亿",
                "leader": f"{s['top_stock_name']}({s['top_stock_code']})" if s["top_stock_code"] else s["top_stock_name"],
            }
            for i, s in enumerate(top_gainers)
        ],
        "top_loser_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "code": s["code"],
                "change_pct": s["change_pct"],
                "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                "net_inflow": f"{s['net_inflow_billion']:+.2f} 亿",
            }
            for i, s in enumerate(top_losers)
        ],
        "timestamp": _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
    }
    defensive_total, defensive_flag = _defensive_flow_summary(sectors)
    res["defensive_net_inflow_billion"] = defensive_total
    res["defensive_flow"] = defensive_flag
    if days > 1:
        res["history_unavailable_reason"] = (
            "同花顺主源仅提供当日主力净流入, 由同口径本地按日快照补齐 N 日历史；缺失日不得估算"
        )
        _merge_local_sector_history(res, sectors, "ths_industry", days, res["date"])
        if res.get("history_status") != "complete":
            res["data_status"] = "partial"
    else:
        res["observed_dates"] = [res["date"]]
    _persist_sector_flow_snapshot(res, sectors)
    return res


def _fetch_em_sector_fund_flow(count: int, days: int, primary_err: Exception) -> Dict[str, Any]:
    """东财行业资金流备源（当同花顺主源不可用时启用，显式标注 partial）。"""
    data = fetch_industry_board_rows("f12,f14,f2,f3,f5,f6,f62,f184,f204,f205", fid="f62")
    if not data:
        raise ValueError("东财行业资金流返回为空")

    sectors = []
    for item in data:
        net_inflow_yuan = safe_float(item.get("f62"), 0.0)
        net_inflow_billion = round(net_inflow_yuan / 100000000.0, 2)
        turnover_yuan = safe_float(item.get("f6"), None)
        sectors.append({
            "code": item.get("f12"),
            "name": item.get("f14"),
            "change_pct": f"{safe_float(item.get('f3'), 0.0):+.2f}%",
            "change_val": safe_float(item.get("f3"), 0.0),
            "net_inflow_billion": net_inflow_billion,
            "net_inflow_ratio": f"{safe_float(item.get('f184'), 0.0):+.2f}%",
            "turnover_billion": None if turnover_yuan is None else round(turnover_yuan / 100000000.0, 2),
            "top_stock_name": item.get("f204", "--"),
            "top_stock_code": item.get("f205", "--"),
        })

    sorted_by_inflow = sorted(sectors, key=lambda x: x["net_inflow_billion"], reverse=True)
    top_inflows = sorted_by_inflow[:count]
    top_outflows = sorted_by_inflow[-count:][::-1]
    sorted_by_gain = sorted(sectors, key=lambda x: x["change_val"], reverse=True)
    top_gainers = sorted_by_gain[:count]
    top_losers = sorted_by_gain[-count:][::-1]

    res: Dict[str, Any] = {
        "source": "P3_Eastmoney_Sector_Fund_Flow",
        "data_status": "partial",
        "sector_taxonomy": "eastmoney_industry",
        "unavailable_sources": [f"ths_sector_fund_flow({type(primary_err).__name__})"],
        "date": _live_fund_flow_date(),
        "note": f"同花顺主源不可用({type(primary_err).__name__})，已切换东财行业资金流备源（eastmoney_industry 口径）",
        "active_sectors_count": sum(1 for s in sectors if abs(s["change_val"]) >= 2.0),
        "active_sectors_definition": "涨跌幅绝对值 >= 2.0% 的行业板块数",
        "total_sectors_tracked": len(sectors),
        "top_inflow_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "code": s["code"],
                "change_pct": s["change_pct"],
                "net_inflow_billion": f"{s['net_inflow_billion']:+.2f} 亿",
                "inflow_ratio": s["net_inflow_ratio"],
                "turnover_billion": s["turnover_billion"],
                "leading_stock": f"{s['top_stock_name']}({s['top_stock_code']})",
            }
            for i, s in enumerate(top_inflows)
        ],
        "top_outflow_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "code": s["code"],
                "change_pct": s["change_pct"],
                "net_outflow_billion": f"{s['net_inflow_billion']:+.2f} 亿",
                "leading_stock": f"{s['top_stock_name']}({s['top_stock_code']})",
            }
            for i, s in enumerate(top_outflows)
        ],
        "top_gainer_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "change_pct": s["change_pct"],
                "net_inflow": f"{s['net_inflow_billion']:+.2f} 亿",
                "turnover_billion": s["turnover_billion"],
                "leader": f"{s['top_stock_name']}({s['top_stock_code']})",
            }
            for i, s in enumerate(top_gainers)
        ],
        "top_loser_sectors": [
            {
                "rank": i + 1,
                "name": s["name"],
                "change_pct": s["change_pct"],
                "net_inflow": f"{s['net_inflow_billion']:+.2f} 亿",
            }
            for i, s in enumerate(top_losers)
        ],
        "timestamp": _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
    }
    defensive_total, defensive_flag = _defensive_flow_summary(sectors)
    res["defensive_net_inflow_billion"] = defensive_total
    res["defensive_flow"] = defensive_flag

    if days > 1:
        target_codes = list(dict.fromkeys([s["code"] for s in top_inflows + top_outflows]))
        history_map: Dict[str, List[Dict[str, Any]]] = {}
        failed_history: List[str] = []
        for code in target_codes:
            try:
                history_map[str(code)] = fetch_sector_fund_history(str(code), days)
            except Exception:
                failed_history.append(str(next((s["name"] for s in sectors if s["code"] == code), code)))
            time.sleep(0.12)
        for entry in res["top_inflow_sectors"] + res["top_outflow_sectors"]:
            hist = history_map.get(str(entry.get("code")))
            if hist:
                entry["history"] = hist
                entry["cum_net_inflow_billion"] = round(sum(h["main_net_inflow_billion"] for h in hist), 2)
                entry["fund_flow_trend"] = fund_flow_trend_label(hist)
        if failed_history:
            res["history_unavailable_sectors"] = failed_history
            res["history_unavailable_reason"] = "东财 N 日历史回补失败且本地无同口径快照"
        _merge_local_sector_history(res, sectors, res["sector_taxonomy"], days, res["date"])
    else:
        res["observed_dates"] = [res["date"]]
    _persist_sector_flow_snapshot(res, sectors)
    return res


def fetch_sector_fund_flow(count: int = 20, days: int = 1) -> Dict[str, Any]:
    """
    获取 A 股全行业板块主力资金流向、涨跌幅排行与领涨龙头；days>1 时附各板块 N 日主力净流入历史。
    默认主源为同花顺 (绕开东财 push2 限流, 历史由本地同口径日快照拼接)；
    主源不可用时依次降级东财行业资金流备源与新浪行业网关。
    """
    if not isinstance(count, int) or not 1 <= count <= 100:
        return {"error": "count 必须是 1 至 100 的整数", "data_status": "unavailable"}
    if not isinstance(days, int) or not 1 <= days <= 10:
        return {"error": "days 必须是 1 至 10 的整数", "data_status": "unavailable"}
    if days > 1 and count > 12:
        return {"error": "days > 1 时 count 上限为 12 (控制上游请求数)", "data_status": "unavailable"}

    cache_key = make_cache_key("sector_fund_flow", count=count, days=days)
    cached = get_cached(cache_key)
    if cached:
        return cached

    ths_exc: Optional[Exception] = None
    try:
        ths_res = _fetch_ths_sector_fund_flow(count, days)
        set_cached(cache_key, ths_res)
        return ths_res
    except Exception as exc:
        ths_exc = exc

    em_exc: Optional[Exception] = None
    try:
        em_res = _fetch_em_sector_fund_flow(count, days, ths_exc)
        set_cached(cache_key, em_res)
        return em_res
    except Exception as exc:
        em_exc = exc

    # 降级备源 2: 新浪全行业 49 大板块实时网关 (总成交额与涨跌排行口径)
    try:
        sina_url = "https://money.finance.sina.com.cn/q/view/newSinaHy.php"
        sina_raw = http_get(sina_url, timeout=5, encoding="gbk")
        if "=" in sina_raw:
            payload_str = sina_raw.split("=", 1)[1].strip().rstrip(";")
            sina_data = json.loads(payload_str)
            sectors = []
            for _, val_str in sina_data.items():
                parts = val_str.split(",")
                if len(parts) >= 13:
                    s_name = parts[1].strip()
                    s_code = resolve_sector_code(s_name) or "N/A"
                    chg = safe_float(parts[5], 0.0)
                    turnover_b = round(safe_float(parts[7], 0.0) / 100000000.0, 2)
                    sectors.append({
                        "code": s_code,
                        "name": s_name,
                        "change_pct": f"{chg:+.2f}%",
                        "change_val": chg,
                        "turnover_billion": turnover_b,
                        "net_inflow_billion": 0.0,
                        "top_stock_name": parts[12].strip(),
                        "top_stock_code": parts[8].strip(),
                    })
            if sectors:
                sorted_by_turnover = sorted(sectors, key=lambda x: x["turnover_billion"], reverse=True)
                top_turnovers = sorted_by_turnover[:count]
                sorted_by_gain = sorted(sectors, key=lambda x: x["change_val"], reverse=True)
                top_gainers = sorted_by_gain[:count]
                top_losers = sorted_by_gain[-count:][::-1]

                fallback_res = {
                    "source": "P3_Sina_Industry_Fallback",
                    "data_status": "partial",
                    "sector_taxonomy": "sina_industry",
                    "date": _live_fund_flow_date(),
                    "unavailable_sources": [
                        f"ths_sector_fund_flow({type(ths_exc).__name__})",
                        f"eastmoney_main_net_flow({type(em_exc).__name__})",
                    ],
                    "note": f"同花顺与东财主力净流入均不可用，已降级为新浪行业全景网关(全天总成交额与涨跌排行口径)；跨时点对比前先核对 sector_taxonomy",
                    "active_sectors_count": sum(1 for s in sectors if abs(s["change_val"]) >= 2.0),
                    "active_sectors_definition": "涨跌幅绝对值 >= 2.0% 的行业板块数",
                    "defensive_net_inflow_billion": None,
                    "defensive_flow": None,
                    "total_sectors_tracked": len(sectors),
                    "top_inflow_sectors": [
                        {
                            "rank": i + 1,
                            "name": s["name"],
                            "code": s["code"],
                            "change_pct": s["change_pct"],
                            "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                            "net_inflow_billion": "N/A (新浪降级)",
                            "leading_stock": f"{s['top_stock_name']}({s['top_stock_code']})",
                        }
                        for i, s in enumerate(top_turnovers)
                    ],
                    "top_gainer_sectors": [
                        {
                            "rank": i + 1,
                            "name": s["name"],
                            "code": s["code"],
                            "change_pct": s["change_pct"],
                            "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                            "leader": f"{s['top_stock_name']}({s['top_stock_code']})",
                        }
                        for i, s in enumerate(top_gainers)
                    ],
                    "top_loser_sectors": [
                        {
                            "rank": i + 1,
                            "name": s["name"],
                            "code": s["code"],
                            "change_pct": s["change_pct"],
                            "turnover_billion": f"{s['turnover_billion']:.2f} 亿",
                        }
                        for i, s in enumerate(top_losers)
                    ],
                    "timestamp": _now_cn().strftime("%Y-%m-%d %H:%M:%S"),
                }
                if days > 1:
                    fallback_res["history_days_requested"] = days
                    fallback_res["history_days_observed"] = 1
                    fallback_res["history_days"] = 1
                    fallback_res["observed_dates"] = [fallback_res["date"]]
                    fallback_res["history_status"] = "unavailable"
                    fallback_res["history_unavailable"] = True
                    fallback_res["history_unavailable_reason"] = "新浪兜底源仅提供当日总成交额与涨跌排行, 无主力净流入及 N 日历史"
                else:
                    fallback_res["observed_dates"] = [fallback_res["date"]]
                set_cached(cache_key, fallback_res)
                return fallback_res
    except Exception:
        pass
    return {"error": f"获取行业资金流向出错: {str(ths_exc or em_exc)}"}


def fetch_longhubang_detail(symbol: Optional[str] = None, date_str: Optional[str] = None) -> Dict[str, Any]:
    """
    获取 A 股交易所公开龙虎榜席位明细（全市场概览或个股前五大买卖席位穿透）
    直供 daily-review 席位品质与 stock-analysis L5 筹码结构
    """
    clean_symbol = symbol.strip() if symbol else ""
    if clean_symbol:
        resolved_symbol = normalize_symbol(clean_symbol)
        code_match = re.search(r"(\d{6})", str(resolved_symbol or ""))
        code_only = code_match.group(1) if code_match else ""
        if not code_only:
            return {"error": f"无法解析证券代码: {symbol}", "data_status": "unavailable"}
    else:
        code_only = ""

    norm_date = normalize_date_str(date_str) if date_str else None
    if date_str and not norm_date:
        return {"error": "date_str 必须为 YYYYMMDD 或 YYYY-MM-DD", "data_status": "unavailable"}

    cache_key = make_cache_key("lhb", as_of=norm_date, code=code_only, scope=norm_date or "latest")
    cached = get_cached(cache_key)
    if cached:
        return cached

    try:
        if code_only:
            filter_expr = f'(SECURITY_CODE="{code_only}")'
            if norm_date:
                filter_expr += f"(TRADE_DATE='{norm_date}')"
            buy_url = (
                "https://datacenter-web.eastmoney.com/api/data/v1/get?"
                + urllib.parse.urlencode({
                    "reportName": "RPT_BILLBOARD_DAILYDETAILSBUY",
                    "columns": "ALL",
                    "pageNumber": 1,
                    "pageSize": 5,
                    "sortTypes": -1,
                    "sortColumns": "TRADE_DATE",
                    "filter": filter_expr,
                    "source": "WEB",
                    "client": "WEB",
                })
            )
            sell_url = (
                "https://datacenter-web.eastmoney.com/api/data/v1/get?"
                + urllib.parse.urlencode({
                    "reportName": "RPT_BILLBOARD_DAILYDETAILSSELL",
                    "columns": "ALL",
                    "pageNumber": 1,
                    "pageSize": 5,
                    "sortTypes": -1,
                    "sortColumns": "TRADE_DATE",
                    "filter": filter_expr,
                    "source": "WEB",
                    "client": "WEB",
                })
            )
            summary_url = (
                "https://datacenter-web.eastmoney.com/api/data/v1/get?"
                + urllib.parse.urlencode({
                    "reportName": "RPT_BILLBOARD_DAILYDETAILS",
                    "columns": "ALL",
                    "pageNumber": 1,
                    "pageSize": 1,
                    "sortTypes": -1,
                    "sortColumns": "TRADE_DATE",
                    "filter": filter_expr,
                    "source": "WEB",
                    "client": "WEB",
                })
            )
            buy_rows = em_dc_rows(json.loads(http_get(buy_url, timeout=4)))

            sell_rows = em_dc_rows(json.loads(http_get(sell_url, timeout=4)))

            sum_rows = em_dc_rows(json.loads(http_get(summary_url, timeout=4)))

            if not buy_rows and not sell_rows and not sum_rows:
                return {
                    "source": "P3_Eastmoney_LHB_Details",
                    "data_status": "ok",
                    "symbol": symbol,
                    "status": "未上榜 / 近期无龙虎榜记录",
                    "explanation": "标的近期未触发龙虎榜披露标准 (日涨跌偏离度达7%或日换手达20%等)",
                }

            sum_item = sum_rows[0] if sum_rows else {}
            trade_date = (sum_item.get("TRADE_DATE") or (buy_rows[0].get("TRADE_DATE") if buy_rows else "近期"))[:10]

            def parse_seat(row):
                dept_name = row.get("OPERATEDEPT_NAME", "")
                buy_amt = round(safe_float(row.get("BUY"), 0.0) / 10000.0, 2)
                sell_amt = round(safe_float(row.get("SELL"), 0.0) / 10000.0, 2)
                net_amt = round(safe_float(row.get("NET"), 0.0) / 10000.0, 2)
                # 只认名称明确为「机构专用」的席位；普通券商/基金/资管营业部名称里
                # 即使含「机构」二字也不是交易所机构专用席位，不能据此归为机构。
                seat_type = (
                    "机构专用" if "机构专用" in dept_name
                    else "北向专用" if ("深股通" in dept_name or "沪股通" in dept_name)
                    else "游资营业部"
                )
                return {
                    "seat_name": dept_name,
                    "seat_type": seat_type,
                    "buy_wan": f"{buy_amt:+.2f} 万",
                    "sell_wan": f"{sell_amt:+.2f} 万",
                    "net_wan": f"{net_amt:+.2f} 万",
                }

            buyer_seats = [parse_seat(r) for r in buy_rows]
            seller_seats = [parse_seat(r) for r in sell_rows]

            # 机构专用席位净额: 买卖两榜合并到席位粒度再取 NET 合计 (单边 BUY/SELL 相减会丢失席位自身对冲)
            org_seats: Dict[str, Dict[str, float]] = {}
            for r in buy_rows + sell_rows:
                dept = r.get("OPERATEDEPT_NAME", "") or ""
                if "机构专用" not in dept:
                    continue
                cur = org_seats.setdefault(dept, {"buy": 0.0, "sell": 0.0, "net": 0.0})
                cur["buy"] += safe_float(r.get("BUY"), 0.0) or 0.0
                cur["sell"] += safe_float(r.get("SELL"), 0.0) or 0.0
                cur["net"] += safe_float(r.get("NET"), 0.0) or 0.0
            org_net_wan = round(sum(v["net"] for v in org_seats.values()) / 10000.0, 2)

            res = {
                "source": "P3_Eastmoney_LHB_Details",
                "data_status": "ok",
                "symbol": symbol,
                "name": sum_item.get("SECURITY_NAME_ABBR", symbol),
                "trade_date": trade_date,
                "explanation": sum_item.get("EXPLANATION", "上榜异动"),
                "total_lhb_buy_million": round(safe_float(sum_item.get("TOTAL_BUY"), 0.0) / 1000000.0, 2),
                "total_lhb_sell_million": round(safe_float(sum_item.get("TOTAL_SELL"), 0.0) / 1000000.0, 2),
                "total_lhb_net_million": round(safe_float(sum_item.get("TOTAL_NET"), 0.0) / 1000000.0, 2),
                "org_seat_net_wan": f"{org_net_wan:+.2f} 万元",
                "org_seat_count": len(org_seats),
                "org_seat_net_details": [
                    {
                        "seat_name": dept,
                        "buy_wan": f"{v['buy'] / 10000.0:+.2f} 万",
                        "sell_wan": f"{v['sell'] / 10000.0:+.2f} 万",
                        "net_wan": f"{v['net'] / 10000.0:+.2f} 万",
                    }
                    for dept, v in sorted(org_seats.items(), key=lambda kv: kv[1]["net"], reverse=True)
                ],
                "seat_quality_judgment": "机构席位净买入" if org_net_wan > 0 else ("机构席位净卖出" if org_net_wan < 0 else "未见机构席位净方向"),
                "seat_quality_note": "仅基于披露席位的机构专用净额，不推断外资、游资或散户资金性质。",
                "top5_buyers": buyer_seats,
                "top5_sellers": seller_seats,
            }
            set_cached(cache_key, res, ttl=ttl_for_history(trade_date, live=not bool(norm_date)))
            return res

        else:
            filter_expr = f"(TRADE_DATE='{norm_date}')" if norm_date else ""
            params = {
                "reportName": "RPT_BILLBOARD_DAILYDETAILS",
                "columns": "ALL",
                "pageNumber": 1,
                "pageSize": 20,
                "sortTypes": -1,
                "sortColumns": "TOTAL_NET",
                "source": "WEB",
                "client": "WEB",
            }
            if filter_expr:
                params["filter"] = filter_expr

            url = "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urllib.parse.urlencode(params)
            data_rows = em_dc_rows(json.loads(http_get(url, timeout=4)))

            stocks = []
            for r in data_rows:
                net_amt_wan = round(safe_float(r.get("TOTAL_NET"), 0.0) / 10000.0, 2)
                stocks.append({
                    "code": r.get("SECURITY_CODE"),
                    "name": r.get("SECURITY_NAME_ABBR"),
                    "change_pct": f"{safe_float(r.get('CHANGE_RATE'), 0.0):+.2f}%",
                    "close_price": safe_float(r.get("CLOSE_PRICE"), 0.0),
                    "net_inflow_wan": f"{net_amt_wan:+.2f} 万",
                    "turnover_rate": f"{safe_float(r.get('TURNRATE'), 0.0):.2f}%",
                    "reason": r.get("EXPLANATION", ""),
                })

            # 自动为龙虎榜净买入前 3 只核心标的穿透席位画像，避免二次调用导致数据缺失
            seat_previews = []
            for item in stocks[:3]:
                c = item.get("code")
                if c:
                    try:
                        detail = fetch_longhubang_detail(symbol=c, date_str=norm_date)
                        if isinstance(detail, dict) and not detail.get("error"):
                            top_b = detail.get("top5_buyers", [{}])[0].get("seat_name") if detail.get("top5_buyers") else "--"
                            top_s = detail.get("top5_sellers", [{}])[0].get("seat_name") if detail.get("top5_sellers") else "--"
                            preview = {
                                "code": c,
                                "name": item.get("name"),
                                "org_seat_net": detail.get("org_seat_net_wan"),
                                "seat_judgment": detail.get("seat_quality_judgment"),
                                "top_buyer": top_b,
                                "top_seller": top_s,
                            }
                            item["seat_preview"] = preview
                            seat_previews.append(preview)
                    except Exception:
                        pass

            res = {
                "source": "P3_Eastmoney_LHB_Daily_Summary",
                "data_status": "ok",
                "date": norm_date or (data_rows[0].get("TRADE_DATE", "")[:10] if data_rows else _now_cn().strftime("%Y-%m-%d")),
                "total_stocks_on_list": len(stocks),
                "top_net_buy_stocks": stocks[:10],
                "core_seat_previews": seat_previews,
            }
            set_cached(cache_key, res, ttl=ttl_for_history(res["date"], live=not bool(norm_date)))
            return res

    except Exception as e:
        return {"error": f"获取龙虎榜席位明细出错: {str(e)}"}


def fetch_company_quality(symbol: str) -> Dict[str, Any]:
    """
    获取 A 股个股基本面质量、财务指标、商誉、解禁与排雷数据
    直接满足 stock-analysis L8 公司质量与事件风险评估
    东财 datacenter 对无记录/被频控标的返回 {"success": false, "result": null}，
    因此各段查询独立容错：单段失败或为空仅降级为 N/A 与告警，不拖垮整体排雷结果
    """
    clean_symbol = symbol.strip()
    code_only = clean_symbol.split(".")[0].replace("sh", "").replace("sz", "").replace("bj", "")
    cache_key = make_cache_key("quality", code=code_only)
    cached = get_cached(cache_key)
    if cached:
        return cached

    def dc_rows(report_name: str, page_size: int, sort_types: int, sort_columns: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        url = (
            "https://datacenter-web.eastmoney.com/api/data/v1/get?"
            + urllib.parse.urlencode({
                "reportName": report_name,
                "columns": "ALL",
                "pageNumber": 1,
                "pageSize": page_size,
                "sortTypes": sort_types,
                "sortColumns": sort_columns,
                "filter": f'(SECURITY_CODE="{code_only}")',
                "source": "WEB",
                "client": "WEB",
            })
        )
        try:
            body = json.loads(http_get(url, timeout=4))
        except Exception as exc:
            return [], f"上游请求失败: {exc}"
        result = body.get("result")
        if not isinstance(result, dict):
            # result=null 是服务端对无记录标的的正常返回，不是异常
            return [], None
        data = result.get("data")
        return (data if isinstance(data, list) else []), None

    try:
        warnings_list: List[str] = []
        fina_rows, fina_err = dc_rows("RPT_F10_FINANCE_MAINFINADATA", 2, -1, "REPORT_DATE")
        if fina_err:
            warnings_list.append(f"财务指标查询失败: {fina_err}")
        # 解禁必须按 FREE_DATE 降序：升序会让历史解禁挤出 pageSize 窗口，漏报未来解禁
        lift_rows, lift_err = dc_rows("RPT_LIFT_STAGE", 5, -1, "FREE_DATE")
        if lift_err:
            warnings_list.append(f"解禁查询失败: {lift_err}")
        balance_rows, balance_err = dc_rows("RPT_DMSK_FN_BALANCE", 1, -1, "REPORT_DATE")
        if balance_err:
            warnings_list.append(f"资产负债查询失败: {balance_err}")

        f0 = fina_rows[0] if fina_rows else {}
        b0 = balance_rows[0] if balance_rows else {}

        if not f0 and not b0:
            return {
                "source": "P3_Eastmoney_Company_Quality_Gateway",
                "data_status": "unavailable",
                "symbol": symbol,
                "error": "该标的无财务指标/资产负债/解禁记录（可能未覆盖或数据源暂不可用），无法完成公司质量排雷筛查",
                "restricted_shares_lifting": [],
                "warnings": warnings_list,
            }

        if f0:
            report_period = f0.get("REPORT_DATE_NAME", "最新报告期")
            financial_summary = {
                "revenue_billion": f"{round(safe_float(f0.get('TOTALOPERATEREVE'), 0.0) / 100000000.0, 2)} 亿元",
                "revenue_yoy": f"{safe_float(f0.get('TOTALOPERATEREVETZ'), 0.0):+.2f}%",
                "net_profit_wan": f"{round(safe_float(f0.get('PARENTNETPROFIT'), 0.0) / 10000.0, 2)} 万元",
                "net_profit_yoy": f"{safe_float(f0.get('PARENTNETPROFITTZ'), 0.0):+.2f}%",
                "gross_margin": f"{safe_float(f0.get('XSMLL'), 0.0):.2f}%",
                "weighted_roe": f"{safe_float(f0.get('ROEJQ'), 0.0):.2f}%",
                "debt_to_assets_ratio": f"{safe_float(f0.get('ZCFZL'), 0.0):.2f}%",
                "operating_cashflow_per_share": f"{round(safe_float(f0.get('MGJYXJJE'), 0.0), 2)} 元",
            }
        else:
            report_period = "N/A"
            financial_summary = {
                key: "N/A" for key in (
                    "revenue_billion", "revenue_yoy", "net_profit_wan", "net_profit_yoy",
                    "gross_margin", "weighted_roe", "debt_to_assets_ratio", "operating_cashflow_per_share",
                )
            }

        if b0:
            goodwill_yuan = safe_float(b0.get("GOODWILL"), 0.0)
            total_equity_yuan = safe_float(b0.get("TOTAL_EQUITY"), None)
            # 净资产缺失时不得默认 1.0（会把商誉占比放大成天文数字并误报高风险）；
            # 净资产为负（资不抵债）时商誉占比无经济意义，须显式提示偿债风险而非置 0 掩盖。
            if total_equity_yuan is None:
                goodwill_ratio = None
                goodwill_note = "净资产字段缺失，商誉占比未计算"
            elif total_equity_yuan <= 0:
                goodwill_ratio = None
                goodwill_note = "净资产为负（资不抵债），商誉占比不适用，需单独评估偿债与退市风险"
            else:
                goodwill_ratio = round((goodwill_yuan / total_equity_yuan) * 100.0, 2)
                goodwill_note = None
            balance_and_goodwill = {
                "goodwill_million": f"{round(goodwill_yuan / 10000.0, 2)} 万元",
                "goodwill_to_equity_ratio": f"{goodwill_ratio:.2f}%" if goodwill_ratio is not None else "N/A",
                "inventory_million": f"{round(safe_float(b0.get('INVENTORY'), 0.0) / 10000.0, 2)} 万元",
            }
            if goodwill_note:
                balance_and_goodwill["goodwill_ratio_note"] = goodwill_note
        else:
            goodwill_ratio = None
            goodwill_note = None
            balance_and_goodwill = {
                "goodwill_million": "N/A",
                "goodwill_to_equity_ratio": "N/A",
                "inventory_million": "N/A",
            }

        future_lifts = []
        now_date = _now_cn().strftime("%Y-%m-%d")
        for lr in lift_rows:
            free_date_str = str(lr.get("FREE_DATE", ""))[:10]
            if free_date_str >= now_date:
                future_lifts.append({
                    "lift_date": free_date_str,
                    "lift_shares_wan": round(safe_float(lr.get("CURRENT_FREE_SHARES"), 0.0), 2),
                    "ratio_of_total_shares": f"{(safe_float(lr.get('TOTAL_RATIO'), 0.0) * 100):.2f}%",
                    "shares_type": lr.get("FREE_SHARES_TYPE", "首发原股东/定增"),
                    "is_future": True,
                })

        restricted_note = ""
        if not lift_err and not lift_rows:
            restricted_note = "该标的数据源无解禁记录（可能未覆盖或已全部解禁），不构成排雷异常"

        audit_opinion_status = "N/A（当前数据源未提供审计意见；需以年度审计报告或交易所公告核验）"

        debt_val = safe_float(f0.get("ZCFZL"), 0.0) if f0 else None
        risk_level = "待补充核验"
        risk_reasons = []
        if debt_val is not None:
            if debt_val > 70:
                risk_level = "高"
                risk_reasons.append(f"资产负债率偏高 ({financial_summary['debt_to_assets_ratio']})")
            elif debt_val > 50:
                risk_level = "中"
                risk_reasons.append(f"资产负债率中等 ({financial_summary['debt_to_assets_ratio']})")
        else:
            risk_reasons.append("财务指标缺失，负债率筛查未执行")
        if goodwill_ratio is not None:
            if goodwill_ratio > 30:
                risk_level = "高"
                risk_reasons.append(f"商誉占净资产比例过高 ({goodwill_ratio}%)")
        elif goodwill_note:
            if "资不抵债" in goodwill_note:
                risk_level = "高"
            risk_reasons.append(goodwill_note)
        else:
            risk_reasons.append("资产负债数据缺失，商誉筛查未执行")
        if not risk_reasons:
            risk_reasons.append("仅完成负债率与商誉占比筛查；现金流、减持、监管、诉讼及审计意见未覆盖")

        res = {
            "source": "P3_Eastmoney_Company_Quality_Gateway",
            "data_status": "partial",
            "symbol": symbol,
            "name": f0.get("SECURITY_NAME_ABBR", symbol) if f0 else symbol,
            "report_period": report_period,
            "financial_summary": financial_summary,
            "balance_and_goodwill": balance_and_goodwill,
            "restricted_shares_lifting": future_lifts[:3],
            "audit_opinion_status": audit_opinion_status,
            "company_risk_level": risk_level,
            "company_risk_assessment": "；".join(risk_reasons),
            "uncovered_risks": ["审计意见", "股东减持", "监管问询/处罚", "诉讼仲裁", "退市风险"],
        }
        if restricted_note:
            res["restricted_shares_lifting_note"] = restricted_note
        if warnings_list:
            res["warnings"] = warnings_list
        set_cached(cache_key, res, ttl=ttl_for_history(f0.get("REPORT_DATE") if f0 else None, live=True))
        return res

    except Exception as e:
        return {"error": f"获取公司质量排雷数据出错: {str(e)}"}


def fetch_stock_timeline(symbol: str) -> Dict[str, Any]:
    """
    获取 A 股个股当日分时走势全景、分时均线 (VWAP)、盘口放量脉冲与集合竞价数据
    支持数字代码或纯中文名称 (如 '301489', '贵州茅台')
    直供 market-prediction 竞价承接力研判与 stock-analysis 分时异动研判
    """
    ts_code = normalize_symbol(symbol)
    mkt = "1" if ts_code.startswith("sh") else "0"
    code = ts_code[2:] if len(ts_code) > 2 and ts_code.startswith(("sh", "sz", "bj")) else ts_code

    cache_key = f"timeline_{ts_code}"
    cached = get_cached(cache_key)
    if cached:
        return cached

    secid = f"{mkt}.{code}"
    url = f"https://push2.eastmoney.com/api/qt/stock/trends2/get?secid={secid}&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13&fields2=f51,f52,f53,f54,f55,f56,f57,f58"
    try:
        raw = http_get(url, timeout=4)
        res_json = json.loads(raw)
        data = res_json.get("data", {})
        if not data or not data.get("trends"):
            return {"error": f"未获取到 {symbol} 的分时走势数据"}

        trends = data.get("trends", [])
        pre_close = safe_float(data.get("preClose"), 0.0)
        stock_name = data.get("name", symbol)

        parsed_points = []
        max_price = -1.0
        min_price = 9999999.0
        max_time = ""
        min_time = ""
        morning_point = None

        for item in trends:
            parts = item.split(",")
            if len(parts) < 8:
                continue
            tm_str = parts[0]
            c_p = safe_float(parts[2], 0.0)
            h_p = safe_float(parts[3], 0.0)
            l_p = safe_float(parts[4], 0.0)
            vol_hand = safe_float(parts[5], 0.0)
            amt_yuan = safe_float(parts[6], 0.0)
            avg_p = safe_float(parts[7], 0.0)

            if "09:25" in tm_str:
                morning_point = {
                    "time": tm_str,
                    "auction_price": c_p,
                    "auction_change_pct": f"{((c_p - pre_close) / pre_close * 100):+.2f}%" if pre_close > 0 else "0.00%",
                    "volume_hand": round(vol_hand, 2),
                    "amount_yuan": round(amt_yuan, 2),
                    "amount_billion": round(amt_yuan / 100000000.0, 4),
                }

            if h_p > max_price:
                max_price = h_p
                max_time = tm_str
            if l_p < min_price and l_p > 0:
                min_price = l_p
                min_time = tm_str

            parsed_points.append({
                "time": tm_str,
                "price": c_p,
                "volume": vol_hand,
                "amount": amt_yuan,
                "avg_price": avg_p,
            })

        if not parsed_points:
            return {"error": "分时数据点解析为空"}

        latest = parsed_points[-1]
        latest_price = latest["price"]
        latest_avg = latest["avg_price"]
        latest_change_pct = f"{((latest_price - pre_close) / pre_close * 100):+.2f}%" if pre_close > 0 else "0.00%"
        bias_to_avg = f"{((latest_price - latest_avg) / latest_avg * 100):+.2f}%" if latest_avg > 0 else "0.00%"

        sorted_by_amt = sorted(parsed_points, key=lambda x: x["amount"], reverse=True)
        top_surge = [
            {
                "time": p["time"],
                "price": p["price"],
                "minute_amount_million": f"{round(p['amount'] / 1000000.0, 2)} 百万",
                "avg_price": p["avg_price"],
            }
            for p in sorted_by_amt[:3]
        ]

        if latest_price > latest_avg and safe_float(latest_change_pct.rstrip('%')) > 0:
            timeline_status = "强势放量：全天站上分时均线上方运行"
        elif latest_price < latest_avg:
            timeline_status = "弱势承压：处于分时均线下方震荡"
        else:
            timeline_status = "震荡拉锯：紧贴分时均线缠绕"

        res = {
            "source": "P3_Eastmoney_Intraday_Timeline",
            "data_status": "ok",
            "symbol": code,
            "ts_code": ts_code,
            "name": stock_name,
            "pre_close": pre_close,
            "latest_price": latest_price,
            "change_pct": latest_change_pct,
            "intraday_avg_price": latest_avg,
            "bias_to_avg_line": bias_to_avg,
            "intraday_high": f"{max_price} ({max_time})",
            "intraday_low": f"{min_price} ({min_time})",
            "morning_call_auction": morning_point or "9:25 未录入",
            "intraday_strength_label": timeline_status,
            "volume_surge_moments": top_surge,
            "total_intraday_points": len(parsed_points),
        }
        set_cached(cache_key, res)
        return res
    except Exception as e:
        return {"error": f"获取分时走势失败: {str(e)}"}


# -----------------------------------------------------------------------------
# 2.1 上下文聚合型数据包引擎 (Context-Oriented Aggregators)
# -----------------------------------------------------------------------------
def _iso_offset(moment: datetime) -> str:
    """把 UTC 偏移格式化为 +08:00 形式（%z 原生输出 +0800）。"""
    offset = moment.strftime("%z") or "+0800"
    return f"{offset[:3]}:{offset[3:]}" if len(offset) == 5 else offset


def _make_context_envelope(
    context_name: str,
    payload: Dict[str, Any],
    missing: List[str],
    conflicts: Optional[List[str]] = None,
    data_date: Optional[str] = None,
    source: Optional[str] = None,
    core_data_available: Optional[bool] = None,
    requested_date: Optional[str] = None,
    date_consistency: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """标准化上下文证据信封，保证统一输出与优雅降级。

    core_data_available 用于显式声明「核心真实数据块」是否有任意一块可用：
    - 传 False 时强制 data_status=unavailable，避免恒真存在的合成字段（如
      data_mode/archetype/position_context 等派生块）掩盖全量数据降级，
      让消费方正确识别「无真实数据」而非误判 partial。
    - 传 None 时回退到「payload 非空即 partial」的启发式，保持其它上下文行为不变。

    requested_date / date_consistency 仅在调用方显式传入时出现在信封中，用于披露
    「请求日期 vs 各子块真实数据日期」的一致性，避免跨日拼接被静默当成当日数据。
    """
    now = _now_cn()
    now_str = f"{now.strftime('%Y-%m-%d %H:%M:%S')} {_iso_offset(now)}"
    today_date = now.strftime("%Y-%m-%d")
    total_expected = len(payload) + len(missing)
    if core_data_available is False:
        status = "unavailable"
    elif not missing:
        status = "ok"
    elif payload and len(payload) > 0:
        status = "partial"
    else:
        status = "unavailable"
    envelope = {
        "source": source or f"P3_MarketGraph_{context_name}",
        "source_family": "MarketGraph_Aggregator",
        "independence_group": "MarketGraph_Context",
        "data_status": status,
        "data_date": data_date or today_date,
        "as_of": now_str,
        "payload": payload,
        "missing": missing,
        "conflicts": conflicts or [],
    }
    if core_data_available is not None:
        envelope["core_data_available"] = core_data_available
    if requested_date is not None:
        envelope["requested_date"] = requested_date
    if date_consistency is not None:
        envelope["date_consistency"] = date_consistency
    return envelope


MAX_CONTEXT_WORKERS = 6

# 收盘复盘指数窗口：至少 21 根才能算出 ATR14（Z_ATR 判档必需）与 MA20。
# 历史实现用 count=2，导致 atr14/ma5/ma20/ma60 全为 null、high_20d/low_20d 实为 3 根极值。
CLOSE_REVIEW_INDEX_COUNT = 25


def _run_parallel_tasks(
    tasks: Dict[str, Callable[[], Any]],
    max_workers: int = MAX_CONTEXT_WORKERS,
) -> Dict[str, Tuple[Optional[Any], Optional[Exception]]]:
    """并发执行一组无依赖的数据抓取任务，收集执行结果或捕获异常。"""
    results: Dict[str, Tuple[Optional[Any], Optional[Exception]]] = {}
    if not tasks:
        return results
    worker_count = min(len(tasks), max(max_workers, 1))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_map = {executor.submit(fn): name for name, fn in tasks.items()}
        for future in as_completed(future_map):
            name = future_map[future]
            try:
                res = future.result()
                results[name] = (res, None)
            except Exception as exc:
                results[name] = (None, exc)
    return results


def _last_completed_bar_date(index_result: Any, now: Optional[datetime] = None) -> Optional[str]:
    """最近一根「已完成」日 K 的日期（盘前锚定 T-1，盘中锚定上一交易日）。

    盘前（08:30-09:25）必须使用 T-1 的情绪/天梯；若网关已带当日未完成 bar，
    回退一根；15:00 收盘后当日 bar 视为已完成。无法核验时返回 None，
    调用方不得回退为「今天」，否则会把尚未开盘的空池当成真实 0。
    """
    latest = index_latest_date(index_result)
    if not latest:
        return None
    now = now or _now_cn()
    if latest != now.strftime("%Y-%m-%d"):
        return latest
    if now.hour * 60 + now.minute >= 15 * 60:
        return latest
    for item in (index_result.get("indices") or {}).values():
        days = item.get("days") if isinstance(item, dict) else None
        if isinstance(days, list) and len(days) >= 2:
            if normalize_date(days[-1].get("date")) == latest:
                return normalize_date(days[-2].get("date"))
    return None


def fetch_preopen_context(
    indices: Optional[List[str]] = None,
    date_str: Optional[str] = None,
    sectors: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """聚合 A 股盘前推演标准化证据包：T-1 指数日K与点位、市场情绪、连板天梯、市场广度。

    日期门禁（v8.1.8）：情绪/天梯必须锚定「最近已完成交易日」，与指数/广度同源；
    锚点无法核验时不取这两块，绝不以「今天」空池冒充 T-1 数据。所有子块日期
    写入 `date_consistency`，不一致或无法核验的一律按缺失处理。
    """
    idx_keys = indices or ["SHCI", "SZCI", "CYB", "CSIALL"]
    missing: List[str] = []
    conflicts: List[str] = []
    payload: Dict[str, Any] = {}
    requested = normalize_date_str(date_str) if date_str else None
    if date_str and not requested:
        return {"error": "date_str 必须为 YYYYMMDD 或 YYYY-MM-DD", "data_status": "unavailable"}

    # 1. 指数先取：它同时是盘前证据锚点（情绪/天梯不得自行默认今天）。
    #    count=21：剔除当日未完成 bar 后仍保留 20 根，保证 MA20 与真实 20 日高低可用。
    idx_res = None
    idx_failed = False
    try:
        idx_res = fetch_index_kline(idx_keys, count=21)
    except Exception as exc:
        idx_failed = True
        missing.append(f"indices({exc})")
    anchor = requested or _last_completed_bar_date(idx_res)
    if idx_res is not None and anchor:
        # 盘前不得把当日未完成 bar 当作 T-1 收盘：先剔除晚于锚点的 bar 再校验。
        idx_res = _restrict_index_result(idx_res, anchor)
    date_consistency: Dict[str, Any] = {"requested_date": anchor, "blocks": {}}

    def _accept(block: str, actual: Optional[Any]) -> bool:
        actual_norm = normalize_date(actual) if actual else None
        if anchor is None:
            date_consistency["blocks"][block] = actual_norm or "unverified"
            return True
        if actual_norm is None:
            missing.append(f"{block}(date_unverifiable)")
            conflicts.append(f"{block} 数据日期无法核验（锚点 {anchor}），已按缺失处理；禁止跨日拼接")
            date_consistency["blocks"][block] = "unverified"
            return False
        if actual_norm != anchor:
            missing.append(f"{block}(date_mismatch:{actual_norm})")
            conflicts.append(f"{block} 数据日期 {actual_norm} 与锚点 {anchor} 不一致，已按缺失处理；禁止跨日拼接")
            date_consistency["blocks"][block] = actual_norm
            return False
        date_consistency["blocks"][block] = actual_norm
        return True

    if idx_res is not None and _core_result_ready(idx_res):
        if _accept("indices", index_latest_date(idx_res)):
            payload["indices"] = idx_res.get("indices", {})
    elif idx_res is not None and idx_res.get("error"):
        missing.append(f"indices({idx_res.get('error')})")
    elif not idx_failed:
        missing.append("indices")

    if anchor is None:
        missing.append("date_anchor")
        tasks = {"breadth": lambda: fetch_market_breadth(days=2)}
    else:
        tasks = {
            "sentiment": lambda: fetch_market_sentiment(anchor),
            "ladder": lambda: fetch_limit_up_ladder(anchor),
            "breadth": lambda: fetch_market_breadth(days=2),
        }
        if idx_res is not None and isinstance(idx_res.get("indices"), dict):
            tasks["volume_ratio_5d"] = lambda: _preopen_volume_block(idx_res, anchor)
    task_res = _run_parallel_tasks(tasks)

    # 2. sentiment（锚定 T-1；partial 保留用于定性，精确评分禁用）
    sent_res, sent_exc = task_res.get("sentiment", (None, None))
    if sent_exc is not None:
        missing.append(f"sentiment({sent_exc})")
    elif isinstance(sent_res, dict) and not sent_res.get("error") and normalize_data_status(sent_res.get("data_status")) in {"ok", "partial"}:
        if _accept("sentiment", sent_res.get("date")):
            payload["sentiment"] = sent_res
            if normalize_data_status(sent_res.get("data_status")) != "ok":
                missing.append("sentiment(partial)")
    elif "sentiment" in tasks:
        missing.append("sentiment")

    # 3. ladder（锚定 T-1；date 必须透传，否则下游无法审计跨日）
    ladder_res, ladder_exc = task_res.get("ladder", (None, None))
    if ladder_exc is not None:
        missing.append(f"ladder({ladder_exc})")
    elif ladder_res is not None and _core_result_ready(ladder_res):
        if _accept("ladder_summary", ladder_res.get("date")):
            payload["ladder_summary"] = {
                "date": normalize_date(ladder_res.get("date")),
                "max_height": ladder_res.get("max_height"),
                "total_limit_up": ladder_res.get("total_limit_up"),
                "ladder_distribution": ladder_res.get("ladder_distribution", {}),
                "highest_tier_stocks": ladder_res.get("highest_tier_stocks", []),
            }
    elif "ladder" in tasks:
        missing.append("ladder")

    # 4. breadth（最新精确快照；日期必须与锚点一致）
    breadth_res, breadth_exc = task_res.get("breadth", (None, None))
    if breadth_exc is not None:
        missing.append(f"breadth({breadth_exc})")
    elif breadth_res is not None and _core_result_ready(breadth_res):
        if anchor:
            breadth_res = _restrict_breadth_result(breadth_res, anchor)
        snapshot = breadth_res.get("latest_exact_snapshot") or {}
        breadth_date = snapshot.get("date")
        if not breadth_date:
            window = breadth_res.get("days_window") or []
            breadth_date = (window[-1] or {}).get("date") if window else None
        if _accept("breadth", breadth_date):
            payload["breadth"] = breadth_res
    else:
        missing.append("breadth")

    # 5. volume（T-1 两市成交额 / 前5日均量；供 Regime 量化分类）
    volume_task_present = "volume_ratio_5d" in tasks
    volume_block, volume_exc = task_res.get("volume_ratio_5d", (None, None))
    if volume_exc is not None:
        missing.append(f"volume_ratio_5d({type(volume_exc).__name__})")
    elif volume_block:
        payload["volume"] = volume_block
    elif volume_task_present:
        missing.append("volume_ratio_5d")

    if sectors and isinstance(sectors, list):
        clean_sectors = [s.strip() for s in sectors if isinstance(s, str) and s.strip()]
        if clean_sectors:
            sector_date = anchor or requested
            sec_tasks = {
                s: (lambda sec=s: fetch_sector_limit_quality(sec, sector_date))
                for s in clean_sectors
            }
            sec_task_res = _run_parallel_tasks(sec_tasks)
            sector_results = {}
            for s in clean_sectors:
                q_res, q_exc = sec_task_res.get(s, (None, None))
                if q_exc is None and isinstance(q_res, dict) and not q_res.get("error"):
                    sector_results[s] = q_res
            if sector_results:
                payload["sectors_preview"] = sector_results

    # 核心真实数据块显式判定；sectors_preview 为可选派生块，不得抬高可用性。
    core_keys = ("indices", "sentiment", "ladder_summary", "breadth")
    core_data_available = any(key in payload for key in core_keys)
    if not core_data_available:
        missing.append("core_data_unavailable")
    return _make_context_envelope(
        "Preopen", payload, missing, conflicts, anchor or index_latest_date(idx_res) or "unverified",
        core_data_available=core_data_available,
        requested_date=anchor,
        date_consistency=date_consistency,
    )


def _index_latest_change_pct(index_payload: Any) -> Optional[float]:
    """取指数最新交易日涨跌幅（%）。

    生产 payload 的涨跌幅在 `days[-1].change_pct`，没有顶层 `change_pct`；历史冲突检测
    直接读顶层键，恒为 None，「指数涨但红盘率低」的二八分化提示在生产中永不触发。
    """
    if not isinstance(index_payload, dict):
        return None
    days = index_payload.get("days")
    if isinstance(days, list) and days and isinstance(days[-1], dict):
        return safe_float(str(days[-1].get("change_pct", "")).rstrip("%"), None)
    return safe_float(str(index_payload.get("change_pct", "")).rstrip("%"), None)


def _breadth_block_date(breadth: Any) -> Optional[str]:
    """从广度信封取真实数据日期（优先精确快照，其次窗口最后一日）。"""
    if not isinstance(breadth, dict):
        return None
    snapshot = breadth.get("latest_exact_snapshot")
    if isinstance(snapshot, dict) and snapshot.get("date"):
        return normalize_date(snapshot.get("date"))
    window = breadth.get("days_window")
    if isinstance(window, list) and window and isinstance(window[-1], dict):
        return normalize_date(window[-1].get("date"))
    return None


def _breadth_row(breadth: Any, target_date: Optional[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(breadth, dict) or not target_date:
        return None
    window = breadth.get("days_window")
    if not isinstance(window, list):
        return None
    for row in window:
        if isinstance(row, dict) and normalize_date(row.get("date")) == target_date:
            return row
    return None


SENTIMENT_VOLUME_WINDOW = 5


def _session_dates_ending_at(index_result: Any, anchor: str, need: int) -> List[str]:
    """从上证指数日K取「以 anchor 结尾」的最近 need 个交易日（升序）。"""
    # 兼容两种入参：fetch_index_kline 的完整信封 {"indices": {...}} 或已拆出的 indices 字典。
    container = index_result if isinstance(index_result, dict) else {}
    indices = container.get("indices") if isinstance(container.get("indices"), dict) else container
    sh = (indices or {}).get("SHCI") or {}
    dates = [normalize_date(day.get("date")) for day in (sh.get("days") or []) if isinstance(day, dict)]
    dates = [item for item in dates if item]
    if anchor not in dates:
        return []
    position = dates.index(anchor)
    return dates[max(0, position - need + 1): position + 1]


def _amount_billion(value: Optional[Any]) -> Optional[float]:
    """把板块成交额解析为亿元：兼容 2295.74 / "2295.74 亿" / "+12.00 亿" / "0.00"。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("亿", "").replace("+", "").replace("%", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _extract_turnover_mapping(
    wanted: List[str],
    sh_rows: List[Dict[str, Any]],
    sz_rows: List[Dict[str, Any]],
) -> Dict[str, float]:
    sh_map = {row.get("date"): row.get("amount_yuan") for row in sh_rows if isinstance(row, dict)}
    sz_map = {row.get("date"): row.get("amount_yuan") for row in sz_rows if isinstance(row, dict)}
    mapping: Dict[str, float] = {}
    for item in wanted:
        sh_amount = safe_float(sh_map.get(item), None)
        sz_amount = safe_float(sz_map.get(item), None)
        if sh_amount is None or sz_amount is None or sh_amount <= 0 or sz_amount <= 0:
            continue
        total = (sh_amount + sz_amount) / 100000000.0
        if total > 0:
            mapping[item] = total
    return mapping


def _historical_turnovers_from_index(dates: List[str]) -> Optional[Tuple[Dict[str, float], str]]:
    """用沪深指数日K成交额回补历史两市成交额（亿元）。任一市场不可用返回 None。

    默认主源取同花顺指数日K（zs_1A0001 上证 + zs_399106 深证综指），绕开东财 push2his 限流；
    同花顺不可用或未覆盖足量日期时回退东财指数日K（1.000001 + 0.399106）。
    """
    wanted = [item for item in dates if item]
    if len(wanted) < 2:
        return None
    lookback = len(wanted) + 3

    try:
        sh_rows = fetch_ths_index_daily("zs_1A0001", lookback)
        sz_rows = fetch_ths_index_daily("zs_399106", lookback)
        ths_mapping = _extract_turnover_mapping(wanted, sh_rows, sz_rows)
        if len(ths_mapping) >= 3:
            return ths_mapping, "fetch_ths_index_daily(同花顺沪深指数日K成交额)"
    except Exception:
        pass

    try:
        sh_rows = fetch_em_index_daily("1.000001", lookback)
        sz_rows = fetch_em_index_daily("0.399106", lookback)
    except Exception:
        return None
    em_mapping = _extract_turnover_mapping(wanted, sh_rows, sz_rows)
    if len(em_mapping) < 3:
        return None
    return em_mapping, "fetch_em_index_daily(沪深指数日K成交额)"


def _preopen_volume_block(index_result: Any, anchor: Optional[str]) -> Optional[Dict[str, Any]]:
    """T-1 两市成交额相对前 5 日均量比（供 Regime 量化分类）；缺失返回 None。"""
    if not anchor:
        return None
    cache_key = f"preopen_volume_{anchor}"
    cached = get_cached(cache_key)
    if cached:
        return cached
    dates = _session_dates_ending_at(index_result, anchor, 6)
    if len(dates) < 6:
        return None
    pair = _historical_turnovers_from_index(dates)
    if not pair:
        return None
    mapping, source = pair
    today = mapping.get(anchor)
    previous = [mapping.get(item) for item in dates[-6:-1]]
    if today is None or today <= 0 or any(value is None or value <= 0 for value in previous):
        return None
    average = sum(previous) / len(previous)
    if average <= 0:
        return None
    block = {
        "date": anchor,
        "turnover_billion": round(today, 4),
        "avg_turnover_5d_billion": round(average, 4),
        "ratio_5d": round(today / average, 4),
        "samples": len(previous),
        "basis": "T-1 两市成交额 / 前5个交易日两市成交额均值",
        "source": source,
    }
    set_cached(cache_key, block, ttl=HISTORICAL_CACHE_TTL_SECONDS)
    return block


INDEX_REALTIME_CODES = {
    "SHCI": "s_sh000001",
    "SZCI": "s_sz399001",
    "CYB": "s_sz399006",
    "CSIALL": "s_sh000985",
    "HS300": "s_sh000300",
}


def fetch_index_realtime_quotes(indices: Optional[List[str]] = None) -> Dict[str, Any]:
    """集合竞价期间指数实时涨跌幅快照（腾讯简版行情），供 9:25 竞价 index_gap 使用。"""
    keys = resolve_index_keys(indices)
    queries = [INDEX_REALTIME_CODES[key] for key in keys if key in INDEX_REALTIME_CODES]
    if not queries:
        return {"error": "未识别到有效指数", "data_status": "unavailable"}
    reverse = {code: key for key, code in INDEX_REALTIME_CODES.items()}
    try:
        raw = http_get(f"https://qt.gtimg.cn/q={','.join(queries)}")
    except Exception as exc:
        return {"error": f"指数实时行情上游不可用: {type(exc).__name__}", "data_status": "unavailable"}
    result: Dict[str, Any] = {}
    for line in raw.split(";"):
        if "=" not in line or "~" not in line:
            continue
        prefix, body = line.split("=", 1)
        code = prefix.strip().removeprefix("v_")
        key = reverse.get(code)
        if not key:
            continue
        parts = body.strip('";\n\r ').split("~")
        if len(parts) < 8:
            continue
        current = safe_float(parts[3], 0.0)
        change_pct = safe_float(parts[5], None)
        if change_pct is None and current > 0:
            change_points = safe_float(parts[4], None)
            if change_points is not None and current - change_points > 0:
                change_pct = change_points / (current - change_points) * 100.0
        result[key] = {
            "name": parts[1] if len(parts) > 1 else key,
            "code": key,
            "price": current,
            "change_pct": round(change_pct, 4) if change_pct is not None else None,
            "amount_billion": round(safe_float(parts[7], 0.0) / 10000.0, 4),
            "as_of": _now_cn().isoformat(timespec="seconds"),
        }
    if not result:
        return {"error": "指数实时行情解析为空", "data_status": "unavailable"}
    return {
        "source": "P3_Tencent_Index_Quote",
        "data_status": "ok" if len(result) == len(queries) else "partial",
        "indices": result,
    }


def _extract_codes_from_ladder(ladder_obj: Any) -> List[str]:
    """从连板天梯结构中提取去重后的 6 位股票代码列表。"""
    if not isinstance(ladder_obj, dict):
        return []
    dist = ladder_obj.get("ladder_distribution")
    if not isinstance(dist, list):
        return []
    codes: List[str] = []
    seen: set = set()
    for tier in dist:
        if not isinstance(tier, dict):
            continue
        items = tier.get("all_leaders") or tier.get("leaders") or []
        for entry in items:
            match = re.search(r"(\d{6})", str(entry))
            if match:
                code = match.group(1)
                if code not in seen:
                    seen.add(code)
                    codes.append(code)
    return codes


def collect_sentiment_raw_inputs(
    anchor_date: Optional[str],
    session_dates: Optional[List[str]] = None,
    *,
    today_turnover: Optional[float] = None,
    up_ratio: Optional[float] = None,
    break_rate: Optional[float] = None,
    ladder_today: Optional[Any] = None,
    market_benchmark_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """凑齐 `calculate_sentiment_subscores` 所需的五项原始指标，能确定性推导的就推导。

    背景：情绪五项分里「昨涨停溢价」「连板晋级率」「量能偏离」在公开网关都没有直接接口，
    只拿到红盘率与炸板率时权重仅 45% < 70% 门禁，情绪总分与下游仓位预算/机会分会整条 N/A。

    - `volume_dev`：当日成交额 vs 前 5 个交易日均量，用 `get_market_sentiment(date)` 历史回补；
    - `promotion`：今日 2 板及以上家数 / 昨日涨停家数（计数近似，`basis=count_proxy`）；
    - `premium`：昨日涨停股今日批量报价平均涨幅（相对市场基准超额%）；仅当日期核验与 `anchor` 一致时启用。

    返回值只承载「可核验的原始指标与其来源」，不做评分；分项由 `calculate_sentiment_subscores`
    统一映射，避免 MCP 与纯函数两套口径。
    """
    anchor = normalize_date(anchor_date)
    missing: List[str] = []
    provenance: Dict[str, Any] = {}
    result: Dict[str, Any] = {
        "anchor_date": anchor,
        "up_ratio": up_ratio,
        "break_rate": break_rate,
        "volume_dev": None,
        "promotion": None,
        "premium": None,
        "unavailable": [],
        "unavailable_reasons": {},
        "provenance": provenance,
    }

    dates = [normalize_date(item) for item in (session_dates or [])]
    dates = [item for item in dates if item]
    if anchor is None or not dates or dates[-1] != anchor:
        missing.append("anchor_session_dates")
    previous_dates = dates[:-1][-SENTIMENT_VOLUME_WINDOW:] if dates else []
    if len(previous_dates) < 3:
        missing.append("previous_sessions>=3")

    if today_turnover is not None and len(previous_dates) >= 3:
        turnovers, failed, sources_used = [], [], []
        # 主源：直接取沪深指数日K成交额（2 次调用覆盖全部历史日），比逐日回补情绪包
        # （每日 6 个上游请求）轻得多，也避免并发突发触发东财限流。
        mapping: Dict[str, float] = {}
        for attempt in range(3):
            pair = _historical_turnovers_from_index(dates[-(len(previous_dates) + 1):])
            if pair:
                mapping, primary_source = pair
                sources_used.append(primary_source)
                break
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
        # 备源：只补主源没拿到的那些日期（不是整体回退），逐日串行 + 单次重试。
        for item in previous_dates:
            value = mapping.get(item)
            if value is None:
                for attempt in range(2):
                    payload = fetch_market_sentiment(item)
                    if isinstance(payload, dict) and normalize_data_status(payload.get("data_status")) == "ok":
                        candidate = safe_float(payload.get("total_turnover_billion"), None)
                        if candidate is not None and candidate > 0:
                            value = candidate
                            if "get_market_sentiment(逐日补缺)" not in sources_used:
                                sources_used.append("get_market_sentiment(逐日补缺)")
                            break
                    if attempt == 0:
                        time.sleep(0.5)
            if value is None:
                failed.append(item)
                continue
            turnovers.append(value)
        source_used = " + ".join(sources_used) if sources_used else None
        if len(turnovers) >= 3:
            deviation = calculate_volume_deviation(today_turnover, turnovers)
            if deviation.get("status") in {"complete", "partial"} and deviation.get("value") != "N/A":
                result["volume_dev"] = deviation["value"]
                provenance["volume_dev"] = {
                    "source": source_used or "未标注",
                    "samples": previous_dates[-len(turnovers):],
                    "average_turnover_billion": deviation.get("average"),
                    "formula_version": deviation.get("formula_version"),
                }
            else:
                missing.append("volume_dev")
        else:
            missing.append("volume_dev(history<3)")
        if failed:
            provenance["volume_dev_failed_dates"] = failed
    else:
        missing.append("volume_dev")

    previous_ladder_date = previous_dates[-1] if previous_dates else None
    previous_ladder = None
    if ladder_today and previous_ladder_date:
        previous_ladder, exc = fetch_limit_up_ladder(previous_ladder_date), None
        if exc is None and isinstance(previous_ladder, dict) and normalize_data_status(
                previous_ladder.get("data_status")) == "ok":
            promotion = calculate_promotion_rate(ladder_today.get("ladder_distribution"),
                                                 previous_ladder.get("ladder_distribution"))
            if promotion.get("status") in {"complete", "partial"} and promotion.get("value") != "N/A":
                result["promotion"] = promotion["value"]
                provenance["promotion"] = {
                    "source": f"P3 get_limit_up_ladder({normalize_date(previous_ladder_date)} 与 {anchor})",
                    "promoted": promotion.get("promoted"),
                    "base": promotion.get("base"),
                    "basis": promotion.get("basis"),
                    "formula_version": promotion.get("formula_version"),
                }
            else:
                missing.append("promotion")
        else:
            missing.append("promotion(ladder_history_unavailable)")
    else:
        missing.append("promotion")

    prev_zt_codes = _extract_codes_from_ladder(previous_ladder)
    if anchor and prev_zt_codes:
        try:
            batch_quotes = fetch_batch_quotes(prev_zt_codes)
        except Exception:
            batch_quotes = {}
        valid_quotes: List[Dict[str, Any]] = []
        big_face_stocks: List[Dict[str, Any]] = []
        for code in prev_zt_codes:
            q = batch_quotes.get(code)
            if not q or q.get("date") != anchor:
                continue
            prev_close = q.get("prev_close") or 0.0
            price = q.get("price") or 0.0
            chg = q.get("change_pct")
            if prev_close <= 0 or price <= 0 or chg is None:
                continue
            valid_quotes.append(q)
            high_p = q.get("high") or price
            intraday_high_pct = (high_p - prev_close) / prev_close * 100.0
            if intraday_high_pct >= 5.0 and chg <= -3.0:
                big_face_stocks.append({
                    "code": code,
                    "name": q.get("name"),
                    "intraday_high_pct": round(intraday_high_pct, 2),
                    "change_pct": round(chg, 2),
                })
        min_required = max(1, min(len(prev_zt_codes), 5))
        if len(valid_quotes) >= min_required and len(valid_quotes) / len(prev_zt_codes) >= 0.5:
            avg_zt_pct = sum(q["change_pct"] for q in valid_quotes) / len(valid_quotes)
            if market_benchmark_pct is not None:
                result["premium"] = round(avg_zt_pct - float(market_benchmark_pct), 4)
                premium_basis = "excess_over_benchmark"
            else:
                result["premium"] = round(avg_zt_pct, 4)
                premium_basis = "raw_avg_change"
            provenance["premium"] = {
                "source": f"P3 qt.gtimg.cn 批量行情({len(valid_quotes)}/{len(prev_zt_codes)}只昨日涨停股)",
                "avg_change_pct": round(avg_zt_pct, 4),
                "benchmark_pct": market_benchmark_pct,
                "basis": premium_basis,
                "sample_date": anchor,
            }
            result["yesterday_zt_big_face_count"] = len(big_face_stocks)
            result["yesterday_zt_big_face_stocks"] = big_face_stocks

    if result["premium"] is None:
        result["unavailable"].append("premium")
        result["unavailable_reasons"]["premium"] = (
            "昨涨停溢价仅最近交易日可由昨日涨停池批量行情推导（相对市场基准超额）；"
            "历史回溯日、批量行情不可得或日期未核验匹配时保持 null；"
            "不得用指数涨跌幅或板块涨幅替代，缺此项按权重归一化并披露覆盖率"
        )
        missing.append("premium")

    try:
        from tools.calculations.market import calculate_sentiment_subscores as _subscores

        subscores = _subscores(
            up_ratio=result["up_ratio"], premium=result["premium"],
            promotion=result["promotion"], break_rate=result["break_rate"],
            volume_dev=result["volume_dev"],
        )
        result["subscores"] = {
            "status": subscores.get("status"),
            "value": subscores.get("value"),
            "missing": subscores.get("missing"),
            "formula_version": subscores.get("formula_version"),
        }
        # value 在全部缺失时是字符串 "N/A"，必须先判类型，否则 .get 会抛 AttributeError
        # 并把本来正确的结果覆盖成 detail=AttributeError。
        subscores_value = subscores.get("value")
        result["scored_weight"] = (subscores_value.get("scored_weight")
                                   if isinstance(subscores_value, dict) else None)
    except Exception as exc:  # noqa: BLE001 计算模块缺失时降级，不阻断证据包
        result["subscores"] = {"status": "unavailable", "detail": type(exc).__name__}
        result["scored_weight"] = None

    result["missing"] = sorted(set(missing))
    result["data_status"] = "unavailable" if len(missing) >= 5 else ("partial" if missing else "ok")
    result["note"] = (
        "五项原始指标按「能核验才给」原则收集：volume_dev/promotion 为确定性推导，"
        "premium 缺公开批量接口。把 up_ratio/break_rate/volume_dev/promotion 透传 "
        "calculate_sentiment_subscores 即得分项；情绪总分仍需回灌撕裂扣分"
    )
    return result


def fetch_close_review_context(
    date_str: Optional[str] = None,
    top_sectors_count: int = 5,
) -> Dict[str, Any]:
    """聚合 A 股收盘复盘标准化证据包：收盘核心指数、情绪指标、广度红盘率、主力资金板块及领头封板质量（并发多线程）。

    日期一致性门禁：`date_str` 只对情绪/天梯/龙虎榜/板块封板质量生效；指数、广度与资金流网关
    没有历史日期参数，永远返回「最新交易日」。因此请求日期与子块真实日期不一致（或无法核验）时，
    该子块按**缺失**处理并写入 `missing` / `conflicts` / `date_consistency`，绝不跨日拼接；
    省略 `date_str` 时同样会以最新数据锚点日期校验并剔除过期子块。
    """
    requested = normalize_date_str(date_str) if date_str else None
    if date_str and not requested:
        return {"error": "date_str 必须为 YYYYMMDD 或 YYYY-MM-DD", "data_status": "unavailable"}

    missing: List[str] = []
    conflicts: List[str] = []
    payload: Dict[str, Any] = {}
    data_date: Optional[str] = None
    date_consistency: Dict[str, Any] = {"requested_date": requested, "blocks": {}}

    tasks = {
        "indices": lambda: fetch_index_kline(["SHCI", "SZCI", "CYB", "CSIALL", "HS300"], count=CLOSE_REVIEW_INDEX_COUNT),
        "sentiment": lambda: fetch_market_sentiment(date_str),
        "breadth": lambda: fetch_market_breadth(days=2),
        "sector_fund_flow": lambda: fetch_sector_fund_flow(count=max(top_sectors_count, 1), days=1),
        "ladder": lambda: fetch_limit_up_ladder(date_str),
        "longhubang": lambda: fetch_longhubang_detail(date_str=date_str),
    }
    task_res = _run_parallel_tasks(tasks)

    latest_session_date: Optional[str] = None

    def _accept(block: str, actual_date: Optional[str], *, latest_snapshot: bool = False) -> bool:
        """日期一致性门禁：请求日期（或省略时以最新数据锚点日期）与子块真实日期不一致时按缺失处理。"""
        if requested is None:
            anchor = latest_session_date or data_date
            if actual_date and anchor and actual_date != anchor:
                missing.append(f"{block}(date_mismatch:{actual_date})")
                conflicts.append(
                    f"{block} 数据日期 {actual_date} 与最新数据锚点 {anchor} 不一致，已按缺失处理；禁止跨日拼接"
                )
                date_consistency["blocks"][block] = actual_date
                return False
            date_consistency["blocks"][block] = actual_date or "unverified"
            return True
        if actual_date is None:
            if latest_snapshot and requested == (latest_session_date or _now_cn().strftime("%Y-%m-%d")):
                date_consistency["blocks"][block] = f"{requested}(latest_session_snapshot)"
                return True
            missing.append(f"{block}(date_unverifiable)")
            conflicts.append(
                f"{block} 数据日期无法核验（请求 {requested}），按缺失处理；禁止与其它日期的子块拼接计算"
            )
            date_consistency["blocks"][block] = "unverified"
            return False
        if actual_date != requested:
            missing.append(f"{block}(date_mismatch:{actual_date})")
            conflicts.append(
                f"{block} 数据日期 {actual_date} 与请求日期 {requested} 不一致，已按缺失处理；禁止跨日拼接"
            )
            date_consistency["blocks"][block] = actual_date
            return False
        date_consistency["blocks"][block] = actual_date
        return True

    # 1. indices（count>=25：收盘复盘需要 ATR14/MA5/MA20 与真实 20 日高低，历史 count=2 会让这些指标全为 null）
    idx_res, idx_exc = task_res.get("indices", (None, None))
    if idx_exc is not None:
        missing.append(f"indices({idx_exc})")
    elif _core_result_ready(idx_res):
        latest_session_date = index_latest_date(idx_res)
        if _accept("indices", latest_session_date):
            payload["indices"] = idx_res.get("indices", {})
            data_date = latest_session_date
    else:
        missing.append("indices")

    # 2. sentiment（partial 保留用于定性，精确评分禁用）
    sent_res, sent_exc = task_res.get("sentiment", (None, None))
    if sent_exc is not None:
        missing.append(f"sentiment({sent_exc})")
    elif isinstance(sent_res, dict) and not sent_res.get("error") and normalize_data_status(sent_res.get("data_status")) in {"ok", "partial"}:
        sent_date = normalize_date(sent_res.get("date"))
        if _accept("sentiment", sent_date):
            payload["sentiment"] = sent_res
            data_date = data_date or sent_date
            if normalize_data_status(sent_res.get("data_status")) != "ok":
                missing.append("sentiment(partial)")
    else:
        missing.append("sentiment")

    # 3. breadth
    breadth_res, breadth_exc = task_res.get("breadth", (None, None))
    if breadth_exc is not None:
        missing.append(f"breadth({breadth_exc})")
    elif _core_result_ready(breadth_res):
        breadth_date = _breadth_block_date(breadth_res)
        if _accept("breadth", breadth_date):
            payload["breadth"] = breadth_res
            data_date = data_date or breadth_date
            row = _breadth_row(breadth_res, requested or breadth_date)
            if row is not None and row.get("breadth_precision") != "exact":
                missing.append("breadth_exact_snapshot")
                conflicts.append(
                    f"广度在 {row.get('date')} 只有涨停/炸板/跌停池口径（breadth_precision="
                    f"{row.get('breadth_precision')}），红盘率与中位数缺失，二八撕裂审计不可执行"
                )
    else:
        missing.append("breadth")

    # 4. sector_fund_flow（网关无日期字段，只能视为「最新交易日快照」；partial 保留用于定性分析）
    fund_res, fund_exc = task_res.get("sector_fund_flow", (None, None))
    if fund_exc is not None:
        missing.append(f"sector_fund_flow({fund_exc})")
    elif isinstance(fund_res, dict) and not fund_res.get("error") and normalize_data_status(fund_res.get("data_status")) in {"ok", "partial"}:
        if _accept("sector_fund_flow", None, latest_snapshot=True):
            payload["top_fund_flow_sectors"] = (
                fund_res.get("top_inflow_sectors", []) or fund_res.get("rankings", [])
            )
            payload["top_gainer_sectors"] = fund_res.get("top_gainer_sectors", [])
            payload["top_outflow_sectors"] = fund_res.get("top_outflow_sectors", [])
            payload["sector_taxonomy"] = fund_res.get("sector_taxonomy")
            payload["sector_fund_flow_status"] = normalize_data_status(fund_res.get("data_status"))
            if payload["sector_fund_flow_status"] != "ok":
                missing.append("sector_fund_flow(partial)")
    else:
        missing.append("sector_fund_flow")

    # 5. ladder
    ladder_res, ladder_exc = task_res.get("ladder", (None, None))
    if ladder_exc is not None:
        missing.append(f"ladder({ladder_exc})")
    elif _core_result_ready(ladder_res):
        if _accept("limit_up_ladder", normalize_date(ladder_res.get("date"))):
            payload["limit_up_ladder"] = ladder_res
    else:
        missing.append("ladder")

    # 6. longhubang
    lhb_res, lhb_exc = task_res.get("longhubang", (None, None))
    if lhb_exc is not None:
        missing.append(f"longhubang({lhb_exc})")
    elif _core_result_ready(lhb_res):
        if _accept("longhubang", normalize_date(lhb_res.get("date"))):
            payload["longhubang"] = lhb_res
    else:
        missing.append("longhubang")

    # 情绪原始指标：把「有公开来源的」四项凑齐（量能偏离由 5 日成交额回补推导、晋级率由天梯推导），
    # 否则只剩红盘率+炸板率 45% 权重，情绪总分与下游仓位预算/机会分会整条 N/A。
    sentiment_block = payload.get("sentiment") or {}
    # partial 情绪块只保留定性用途：成交额、炸板率不得进入原始指标，更不得把失败池的 0 当事实。
    sentiment_block_ok = _core_result_ready(sentiment_block)
    breadth_block = payload.get("breadth") or {}
    breadth_snapshot = breadth_block.get("latest_exact_snapshot") if isinstance(breadth_block, dict) else None
    raw_anchor = data_date or requested
    snapshot_date = normalize_date((breadth_snapshot or {}).get("date")) if isinstance(breadth_snapshot, dict) else None
    session_dates = (
        _session_dates_ending_at(payload.get("indices"), raw_anchor, SENTIMENT_VOLUME_WINDOW + 1)
        if raw_anchor else []
    )
    indices_map = payload.get("indices") or {}
    benchmark_info = indices_map.get("CSIALL") or indices_map.get("SHCI") or indices_map.get("sh000001")
    benchmark_pct = _index_latest_change_pct(benchmark_info) if isinstance(benchmark_info, dict) else None
    payload["sentiment_raw_inputs"] = collect_sentiment_raw_inputs(
        raw_anchor,
        session_dates,
        today_turnover=(safe_float(sentiment_block.get("total_turnover_billion"), None)
                        if sentiment_block_ok else None),
        up_ratio=(safe_float((breadth_snapshot or {}).get("red_rate"), None)
                  if snapshot_date == raw_anchor else None),
        break_rate=(safe_float(str(sentiment_block.get("exact_break_rate", "")).rstrip("%"), None)
                    if sentiment_block_ok else None),
        ladder_today=payload.get("limit_up_ladder"),
        market_benchmark_pct=benchmark_pct,
    )

    # 阶段2：领涨主线（涨幅榜优先，Q 不可用时回退主力净流入榜）前 2 个板块的封板质量并发抓取
    gainers = payload.get("top_gainer_sectors") or []
    inflow = payload.get("top_fund_flow_sectors") or []

    def _sector_names(items, limit=2):
        names = []
        for item in items:
            if not isinstance(item, dict):
                continue
            sec_name = item.get("sector_name") or item.get("name")
            if sec_name and sec_name not in names:
                names.append(sec_name)
            if len(names) >= limit:
                break
        return names

    def _fetch_quality(names):
        """返回 (ok_q, no_q, partial_q, failed)。

        - ok_q：data_status=ok 且 seal_quality_q 非空，可用于机会分；
        - no_q：data_status=ok 但触板<3 家导致 Q=null，只能作审计；
        - partial_q：data_status=partial，禁止进入精确评分；
        - failed：请求失败或日期不一致。
        """
        if not names:
            return {}, {}, {}, []
        quality_tasks = {name: (lambda n=name: fetch_sector_limit_quality(n, date_str)) for name in names}
        quality_res = _run_parallel_tasks(quality_tasks, max_workers=2)
        ok_q, no_q, partial_q, failed = {}, {}, {}, []
        for name in names:
            q, q_exc = quality_res.get(name, (None, None))
            if q_exc is not None or not isinstance(q, dict) or q.get("error"):
                failed.append({"sector": name, "reason": str(q_exc or (q or {}).get("error") or "unavailable")})
                continue
            if requested and normalize_date(q.get("date")) != requested:
                failed.append({"sector": name, "reason": f"date_mismatch:{q.get('date')}"})
                continue
            status = normalize_data_status(q.get("data_status"))
            if status != "ok":
                partial_q[name] = q
            elif q.get("seal_quality_q") is None:
                no_q[name] = q
            else:
                ok_q[name] = q
        return ok_q, no_q, partial_q, failed

    primary_names = _sector_names(gainers)
    secondary_names = [name for name in _sector_names(inflow) if name not in primary_names]
    quality_basis = "top_gainer_sectors" if primary_names else "top_fund_flow_sectors"
    attempted_names = list(primary_names)
    usable_quality, no_q_quality, partial_quality, quality_failures = _fetch_quality(primary_names)
    if not usable_quality and secondary_names:
        # 涨幅榜前 2 全部 Q=null/失败时，回退净流入榜（SKILL 的「其次」）
        attempted_names.extend(secondary_names)
        secondary_ok, secondary_no_q, secondary_partial, secondary_failed = _fetch_quality(secondary_names)
        usable_quality.update(secondary_ok)
        no_q_quality.update(secondary_no_q)
        partial_quality.update(secondary_partial)
        quality_failures.extend(secondary_failed)
        if secondary_ok:
            quality_basis = "top_fund_flow_sectors"
    if usable_quality:
        payload["mainline_limit_quality"] = usable_quality
        payload["mainline_limit_quality_basis"] = quality_basis
        payload["mainline_limit_quality_status"] = "partial" if partial_quality else "ok"
    else:
        payload["mainline_limit_quality_status"] = "unavailable"
        missing.append("mainline_limit_quality")
    if no_q_quality:
        payload["mainline_limit_quality_no_q"] = no_q_quality
    if partial_quality:
        payload["mainline_limit_quality_partial"] = partial_quality
        missing.append("mainline_limit_quality(partial)")
    if attempted_names:
        payload["mainline_limit_quality_coverage"] = {
            "sampled_sectors": attempted_names,
            "usable_sectors": list(usable_quality),
            "no_q_sectors": list(no_q_quality),
            "partial_sectors": list(partial_quality),
            "failed_sectors": quality_failures,
            "coverage_pct": round(len(usable_quality) / len(attempted_names) * 100, 2),
        }
    if payload.get("sector_taxonomy") not in (None, "eastmoney_industry"):
        conflicts.append(
            f"sector_fund_flow 使用 {payload.get('sector_taxonomy')} 口径，"
            "封板质量按东财行业板块名匹配，存在口径差异，不得把两者当作同一板块直接拼接"
        )

    # 多维候选板块池（涨幅榜前3 ∪ 净流入前3 ∪ 天梯涨停最多行业前2）：消除仅看涨幅前2的入口偏差
    ladder_top_names: List[str] = []
    for tier in (payload.get("limit_up_ladder") or {}).get("ladder_distribution") or []:
        if not isinstance(tier, dict):
            continue
        for ind_raw in tier.get("industry_distribution") or []:
            ind_name = re.sub(r"\(\d+家\)$", "", str(ind_raw or "")).strip()
            if ind_name and ind_name not in ladder_top_names:
                ladder_top_names.append(ind_name)
            if len(ladder_top_names) >= 2:
                break
        if len(ladder_top_names) >= 2:
            break

    multi_pool_names: List[str] = []
    for name in _sector_names(gainers, limit=3) + _sector_names(inflow, limit=3) + ladder_top_names:
        if name not in multi_pool_names:
            multi_pool_names.append(name)
    multi_pool_names = multi_pool_names[:6]
    extra_candidates = [n for n in multi_pool_names if n not in attempted_names]
    extra_ok, extra_no_q, extra_partial, _ = _fetch_quality(extra_candidates)

    all_quality_records: Dict[str, Dict[str, Any]] = {}
    for bucket in (usable_quality, no_q_quality, partial_quality, extra_ok, extra_no_q, extra_partial):
        for s_name, q_obj in bucket.items():
            if s_name not in all_quality_records and isinstance(q_obj, dict):
                all_quality_records[s_name] = q_obj

    if all_quality_records:
        quality_dimensions: Dict[str, Any] = {}
        for s_name, q_obj in all_quality_records.items():
            zt_stocks = q_obj.get("limit_up_stocks") or []
            heights = []
            for st in zt_stocks:
                if not isinstance(st, dict):
                    continue
                # fetch_sector_limit_quality 的涨停股明细用东财原始字段 lbc 记录连板高度；
                # height 只是旧形状/测试桩别名，不能只读 height 导致最高板恒为 1。
                raw_height = st.get("lbc", st.get("height"))
                try:
                    height = int(raw_height) if raw_height is not None else 1
                except (TypeError, ValueError):
                    height = 1
                heights.append(max(1, height))
            max_h = max(heights) if heights else 0
            consecutive_cnt = sum(1 for h in heights if h >= 2)
            first_cnt = sum(1 for h in heights if h == 1)
            quality_dimensions[s_name] = {
                "seal_stability_q": q_obj.get("seal_quality_q"),
                "limit_up_diffusion": {
                    "sealed_count": q_obj.get("sealed_count"),
                    "broken_count": q_obj.get("broken_count"),
                    "touched_count": q_obj.get("touched_count"),
                    "break_rate": q_obj.get("sector_break_rate"),
                },
                "ladder_completeness": {
                    "max_height": max_h,
                    "consecutive_count": consecutive_cnt,
                    "first_board_count": first_cnt,
                    "has_tier_structure": bool(consecutive_cnt >= 1 and first_cnt >= 2),
                },
                "data_status": normalize_data_status(q_obj.get("data_status")),
            }
        payload["sector_quality_dimensions"] = quality_dimensions

    # 阶段3：主线板块量价（1d/3d/5d/10d 成交与涨幅 + 均线 + 净流入），为资金延续与演变提供确定性输入
    def _flow_yi(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        match = re.search(r"[-+]?\d+(?:\.\d+)?", str(value or ""))
        return float(match.group(0)) if match else None

    flow_map = {}
    turnover_map = {}
    for item in inflow + gainers:
        if isinstance(item, dict) and item.get("name"):
            flow_map[item["name"]] = _flow_yi(
                item.get("net_inflow_billion") or item.get("net_inflow") or item.get("inflow")
            )
            if item.get("turnover_billion") is not None:
                turnover_map[item["name"]] = _flow_yi(item.get("turnover_billion"))

    mainline_names = list(dict.fromkeys(list(usable_quality) + list(partial_quality) + attempted_names + multi_pool_names))
    mainline_kline = {}
    kline_failed = []
    if mainline_names:
        kline_tasks = {
            name: (lambda n=name: fetch_sector_kline(n, count=60)) for name in mainline_names
        }
        kline_res = _run_parallel_tasks(kline_tasks, max_workers=2)
        for name in mainline_names:
            k, k_exc = kline_res.get(name, (None, None))
            if k_exc is not None or not isinstance(k, dict) or k.get("error"):
                kline_failed.append(name)
                continue
            close = k.get("latest_close")
            ma5, ma20 = k.get("ma5"), k.get("ma20")
            if close is None or ma20 is None:
                core_trend_hint = None
            elif close < ma20:
                core_trend_hint = "break_ma20"
            elif ma5 is not None and close < ma5:
                core_trend_hint = "break_ma5"
            else:
                core_trend_hint = "above_ma20"
            mainline_kline[name] = {
                "name": k.get("sector_name") or name,
                "code": k.get("sector_code"),
                "data_status": normalize_data_status(k.get("data_status")),
                "latest_date": normalize_date(k.get("latest_date")),
                "latest_close": close,
                "latest_change_pct": k.get("latest_change_pct"),
                "turnover_billion": turnover_map.get(name) or k.get("latest_amount_billion"),
                "amount_ratio_1d": k.get("amount_ratio_1d"),
                "amount_ratio_3d_vs_10d": k.get("amount_ratio_3d_vs_10d"),
                "amount_ratio_5d_vs_10d": k.get("amount_ratio_5d_vs_10d"),
                "avg_amount_3d_billion": k.get("avg_amount_3d_billion"),
                "avg_amount_5d_billion": k.get("avg_amount_5d_billion"),
                "avg_amount_10d_billion": k.get("avg_amount_10d_billion"),
                "ma5": ma5,
                "ma20": ma20,
                "ma60": k.get("ma60"),
                "recent_3d_return": k.get("recent_3d_return"),
                "recent_5d_return": k.get("recent_5d_return"),
                "recent_10d_return": k.get("recent_10d_return"),
                "net_inflow_billion": flow_map.get(name),
                "core_trend_hint": core_trend_hint,
            }
    if mainline_kline:
        payload["mainline_sector_kline"] = {
            "sectors": mainline_kline,
            "failed_sectors": kline_failed,
            "note": "amount_ratio_1d 为板块当日成交额/前一日成交额，直接供 calculate_capital_continuity；"
                    "core_trend_hint 由收盘价与 ma5/ma20 推导，供 calculate_leader_core_divergence。",
        }
        continuity_inputs = {}
        for name, kline in mainline_kline.items():
            q = usable_quality.get(name) or partial_quality.get(name) or no_q_quality.get(name) or {}
            if name in usable_quality:
                quality_status = "ok"
            elif name in partial_quality:
                quality_status = "partial"
            elif name in no_q_quality:
                quality_status = "q_null"
            else:
                quality_status = "unavailable"
            continuity_inputs[name] = {
                "amount_ratio": kline.get("amount_ratio_1d"),
                "break_rate": q.get("sector_break_rate"),
                "trigger_count": q.get("touched_count"),
                "quality_status": quality_status,
                "core_trend_hint": kline.get("core_trend_hint"),
                "core_net_flow": kline.get("net_inflow_billion"),
            }
        payload["capital_continuity_inputs"] = continuity_inputs
        if (kline_failed or any(item.get("data_status") != "ok" for item in mainline_kline.values())) \
                and "mainline_sector_kline(partial)" not in missing:
            missing.append("mainline_sector_kline(partial)")
    else:
        missing.append("mainline_sector_kline")

    indices_data = payload.get("indices", {})
    sh_info = indices_data.get("SHCI", {}) or indices_data.get("sh000001", {})
    breadth_data = payload.get("breadth", {})

    # 指数 K 线确定性审计：假阳线诱多与日内回落幅度（取代模型目测）
    sh_days = sh_info.get("days") if isinstance(sh_info, dict) else None
    if isinstance(sh_days, list) and len(sh_days) >= 2:
        cur_day, prev_day = sh_days[-1], sh_days[-2]
        candle = calculate_fake_positive_candle(
            open_price=cur_day.get("open"), high=cur_day.get("high"), low=cur_day.get("low"),
            close=cur_day.get("close"), previous_close=prev_day.get("close"),
        )
        payload["index_candle_audit"] = {
            "SHCI": {
                "status": candle.get("status"),
                "missing": candle.get("missing", []),
                "value": candle.get("value"),
                "date": cur_day.get("date"),
                "formula_version": candle.get("formula_version"),
            }
        }

    # 二八撕裂输入与冲突提示：阈值与 calculate_market_divergence_index 完全同口径，
    # 避免同一份报告出现两套「二八撕裂」定义。
    if sh_info and breadth_data:
        sh_chg = _index_latest_change_pct(sh_info)
        red_ratio = breadth_red_ratio(breadth_data)
        snapshot = breadth_data.get("latest_exact_snapshot") if isinstance(breadth_data, dict) else None
        median_pct = safe_float(snapshot.get("median_pct"), None) if isinstance(snapshot, dict) else None
        candle_value = (payload.get("index_candle_audit", {}).get("SHCI") or {}).get("value")
        if sh_chg is not None and red_ratio is not None:
            payload["divergence_inputs"] = {
                "index_pct": sh_chg,
                "breadth_ratio": red_ratio,
                "median_pct": median_pct,
                "fake_positive_trap": candle_value.get("is_fake_positive_trap") if isinstance(candle_value, dict) else None,
                "intraday_pullback_pct": candle_value.get("intraday_pullback_pct") if isinstance(candle_value, dict) else None,
                "median_precision": (snapshot or {}).get("median_precision") if isinstance(snapshot, dict) else None,
                "note": "直接透传 calculate_market_divergence_index；缺项按该函数规则记 missing，不得估算",
            }
            if sh_chg >= 0.2 and (red_ratio <= 35.0 or (median_pct is not None and median_pct <= -1.0)):
                conflicts.append(
                    "extreme_polarization：指数上涨但红盘率≤35% 或中位数≤-1.0%（与 calculate_market_divergence_index 同口径）"
                )
            elif sh_chg < -0.6 and red_ratio > 60.0:
                conflicts.append("指数明显下跌但红盘率超60%，呈现权重拖累中小题材活跃")

    # 阶段4：核心作战池候选股轻量快照（最高板/主线龙头/龙虎榜前3的现价、成交额、均线与容量中军标签）
    try:
        cand_codes: List[str] = []
        cand_roles: Dict[str, str] = {}

        def _add_cand(code_raw: Any, role: str) -> None:
            m = re.search(r"(\d{6})", str(code_raw or ""))
            if not m:
                return
            c = m.group(1)
            if c not in cand_roles:
                cand_codes.append(c)
                cand_roles[c] = role

        ladder_dist = (payload.get("limit_up_ladder") or {}).get("ladder_distribution") or []
        for tier in ladder_dist[:2]:
            if isinstance(tier, dict):
                for item in (tier.get("leaders") or [])[:2]:
                    _add_cand(item, f"高标({tier.get('height', '')})")
        for sec in (gainers[:2] + inflow[:2]):
            if isinstance(sec, dict):
                leader_raw = sec.get("leading_stock") or sec.get("leader")
                if leader_raw:
                    _add_cand(leader_raw, f"主线领涨({sec.get('name', '')})")
        lhb_stocks = (payload.get("longhubang") or {}).get("top_net_buy_stocks") or []
        for item in lhb_stocks[:3]:
            if isinstance(item, dict) and item.get("code"):
                _add_cand(item.get("code"), "龙虎榜净买前3")

        # 高标最多 4 + 主线领涨最多 4 + 龙虎榜前 3（去重后最多 12），确保龙虎榜不被高标截断
        cand_codes = cand_codes[:12]
        if cand_codes and (requested is None or raw_anchor == latest_session_date):
            quotes_map = fetch_batch_quotes(cand_codes)
            kline_cand_tasks = {
                c: (lambda code=c: fetch_stock_kline(code, count=25, compact=True))
                for c in cand_codes
            }
            kline_cand_res = _run_parallel_tasks(kline_cand_tasks, max_workers=3)
            snapshots: List[Dict[str, Any]] = []
            for c in cand_codes:
                q = quotes_map.get(c)
                if not q:
                    continue
                k_res, k_exc = kline_cand_res.get(c, (None, None))
                k_data = k_res if (k_exc is None and isinstance(k_res, dict) and not k_res.get("error")) else {}
                ma_block = k_data.get("moving_averages") or {}
                snapshots.append({
                    "code": c,
                    "name": q.get("name"),
                    "candidate_role": cand_roles.get(c),
                    "price": q.get("price"),
                    "change_pct": q.get("change_pct"),
                    "turnover_billion": q.get("turnover_billion"),
                    "turnover_rate": q.get("turnover_rate"),
                    "float_market_cap_billion": q.get("float_market_cap_billion"),
                    "is_capacity_core": q.get("is_capacity_core"),
                    "core_role_tag": q.get("core_role_tag"),
                    "ma5": ma_block.get("ma5") or k_data.get("ma5"),
                    "ma10": ma_block.get("ma10") or k_data.get("ma10"),
                    "ma20": ma_block.get("ma20") or k_data.get("ma20"),
                    "recent_5d_return": k_data.get("recent_5d_return"),
                    "quote_date": q.get("date"),
                })
            if snapshots:
                payload["candidate_snapshots"] = snapshots
    except Exception:
        pass

    # 核心真实数据块显式判定；mainline_limit_quality / index_candle_audit 为派生块，不得掩盖核心缺失。
    core_keys = (
        "indices", "sentiment", "breadth", "top_fund_flow_sectors",
        "limit_up_ladder", "longhubang",
    )
    core_data_available = any(key in payload for key in core_keys)
    if not core_data_available:
        missing.append("core_data_unavailable")
    return _make_context_envelope(
        "Close_Review", payload, missing, conflicts, data_date or requested,
        core_data_available=core_data_available,
        requested_date=requested,
        date_consistency=date_consistency,
    )


ROTATION_WEIGHT_PLAN_5D = (0.05, 0.05, 0.20, 0.30, 0.40)


def _rotation_weights(days: int) -> List[float]:
    """按 T-days+1 至 T 生成归一化的近期加权权重（近期权重不低于远期）。

    days<=5 直接截取 5 日基准计划的后 days 段；days>5（调用方允许 2..10）则以 5 日计划
    的首尾权重 (0.05, 0.40) 为端点做线性内插，保证单调递增与归一化。该分支可达，
    并非死代码，由 test_rotation_context_weight_monotonic_and_gate 的 2..10 用例覆盖。
    """
    if days <= len(ROTATION_WEIGHT_PLAN_5D):
        base = list(ROTATION_WEIGHT_PLAN_5D[-days:])
    else:
        step = (ROTATION_WEIGHT_PLAN_5D[-1] - ROTATION_WEIGHT_PLAN_5D[0]) / (days - 1)
        base = [ROTATION_WEIGHT_PLAN_5D[0] + step * index for index in range(days)]
    total = sum(base)
    return [round(weight / total, 6) for weight in base]


def _describe_ma_alignment(kline_res: Dict[str, Any]) -> str:
    """根据均线与最新收盘价的相对位置描述板块多周期趋势级别。"""
    close = kline_res.get("latest_close")
    ma5 = kline_res.get("ma5")
    ma20 = kline_res.get("ma20")
    ma60 = kline_res.get("ma60")
    if close is None or ma20 is None:
        return "N/A"
    above_5 = ma5 is not None and close >= ma5
    above_20 = close >= ma20
    above_60 = ma60 is not None and close >= ma60
    if ma60 is None:
        if above_20:
            return "above_ma20_only: 收盘价站上 20 日均线，60 日均线数据不足，长期趋势待核验"
        return "below_ma20_only: 收盘价跌破 20 日均线（60 日均线数据不足，不得表述为跌破 60 日线）"
    if above_5 and above_20 and above_60:
        return "bullish_alignment: 收盘价站上 5/20/60 日均线，多周期趋势向上"
    if above_20 and above_60:
        return "above_ma20_ma60: 收盘价站上 20/60 日均线，中期趋势未破"
    if above_20:
        return "above_ma20_only: 仅站上 20 日均线，趋势待确认"
    if not above_20 and not above_60:
        return "below_ma20_ma60: 跌破 20/60 日均线，中期趋势走弱"
    return "mixed: 均线排列分歧，需结合量能确认"


ROTATION_INDEX_COUNT = 65


def _normalize_sector_token(name: Any) -> str:
    text = str(name or "").strip()
    for suffix in ("行业", "板块", "Ⅱ", "Ⅲ", "Ⅰ", "II", "III", "I"):
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
    return text.replace(" ", "")


def _sector_names_compatible(requested: Any, returned: Any) -> bool:
    """校验同源板块名一致性：允许别名包含关系（传媒↔文化传媒），拒绝 电池↔燃气 式串号。"""
    left = _normalize_sector_token(requested)
    right = _normalize_sector_token(returned)
    if not left or not right:
        return False
    return left == right or left in right or right in left


def _parse_ladder_code_heights(ladder_res: Any) -> Dict[str, int]:
    """从连板天梯提取 {6位代码: 连板高度}。"""
    mapping: Dict[str, int] = {}
    if not isinstance(ladder_res, dict) or ladder_res.get("error"):
        return mapping
    distribution = ladder_res.get("ladder_distribution")
    if not isinstance(distribution, list):
        return mapping
    for entry in distribution:
        if not isinstance(entry, dict):
            continue
        match = re.search(r"(\d+)", str(entry.get("height") or ""))
        if not match:
            continue
        height = int(match.group(1))
        for leader in entry.get("all_leaders") or entry.get("leaders") or []:
            code_match = re.search(r"\((\d{6})\)", str(leader))
            if code_match:
                mapping[code_match.group(1)] = height
    return mapping


def _extract_six_digit_code(text: Any) -> Optional[str]:
    match = re.search(r"(\d{6})", str(text or ""))
    return match.group(1) if match else None


def _attach_big_face_to_sentiment(sent_res: Any, snapshot_res: Any) -> Any:
    """把全市场快照推导的大面家数回注到市场情绪副本（不修改缓存原对象）。"""
    if not _core_result_ready(sent_res):
        return sent_res
    big_face = snapshot_res.get("big_face_count") if _core_result_ready(snapshot_res) else None
    if big_face is None:
        return sent_res
    patched = dict(sent_res)
    extreme = dict(sent_res.get("extreme_loss_inputs") or {})
    extreme["big_face_count"] = big_face
    extreme["big_face_source"] = "full_market_snapshot"
    extreme["big_face_note"] = "日内最高>=5% 且收盘<=-3% 的大面家数，由全市场个股快照（f15/f2/f18）推导"
    patched["extreme_loss_inputs"] = extreme
    return patched


def _ladder_total_count(ladder_res: Any) -> Optional[int]:
    """涨停家数：优先 total_limit_up，缺失时回退 ladder_distribution 各层 count 之和。"""
    if not isinstance(ladder_res, dict) or ladder_res.get("error"):
        return None
    total = ladder_res.get("total_limit_up")
    if isinstance(total, int) and not isinstance(total, bool):
        return total
    distribution = ladder_res.get("ladder_distribution")
    if isinstance(distribution, list) and distribution:
        counts = [tier.get("count") for tier in distribution if isinstance(tier, dict)]
        if any(isinstance(c, (int, float)) and not isinstance(c, bool) for c in counts):
            return int(sum(c for c in counts if isinstance(c, (int, float)) and not isinstance(c, bool)))
    return None


def _net_flow_for_sector(fund_payload: Dict[str, Any], names: List[str]) -> Optional[float]:
    """从资金流响应（流入/流出/涨幅榜/跌幅榜）提取指定板块的主力净流入（亿元）。"""
    targets = {str(name) for name in names if name}
    if not targets:
        return None
    for key in ("top_inflow_sectors", "top_outflow_sectors", "top_gainer_sectors", "top_loser_sectors"):
        for item in fund_payload.get(key) or []:
            if not isinstance(item, dict) or str(item.get("name")) not in targets:
                continue
            for field in ("net_inflow_billion", "net_outflow_billion", "net_inflow"):
                value = _amount_billion(item.get(field))
                if value is not None:
                    return value
    return None


def _core_trend_label(kline_res: Dict[str, Any]) -> Optional[str]:
    """把板块 K 线收盘价与 ma5/ma20 的相对位置映射为 Layer 3 的 core_trend 枚举。"""
    if not isinstance(kline_res, dict):
        return None
    close = safe_float(kline_res.get("latest_close"), None)
    ma20 = safe_float(kline_res.get("ma20"), None)
    ma5 = safe_float(kline_res.get("ma5"), None)
    if close is None or ma20 is None:
        return None
    if close < ma20:
        return "break_ma20"
    if ma5 is None:
        return "above_ma20"
    if close < ma5:
        return "break_ma5"
    if ma5 >= ma20:
        return "above_ma5"
    return "mixed"


def _limit_up_clusters_from_ladder(ladder_res: Any, sector_name: Optional[str]) -> Optional[int]:
    """从连板天梯各层 industry_distribution（hybk 缩写）累加目标板块涨停家数。

    天梯每层仅列前 5 个行业，未命中不等于 0 家，因此只在命中时返回计数，否则 None。
    """
    if not isinstance(ladder_res, dict) or ladder_res.get("error") or not sector_name:
        return None
    distribution = ladder_res.get("ladder_distribution")
    if not isinstance(distribution, list) or not distribution:
        return None
    total = 0
    matched = False
    for tier in distribution:
        if not isinstance(tier, dict):
            continue
        for item in tier.get("industry_distribution") or []:
            match = re.match(r"^(.+?)\((\d+)\s*家\)$", str(item).strip())
            if not match:
                continue
            industry, count = match.group(1), int(match.group(2))
            if industry_hybk_matches(industry, sector_name) or _sector_names_compatible(industry, sector_name):
                total += count
                matched = True
    return total if matched else None


def fetch_rotation_context(
    days: int = 5,
    sector_count: int = 10,
) -> Dict[str, Any]:
    """聚合 A 股 N 日板块轮动标准化证据包（并发多线程）。

    payload 包含 4 个核心区块 + 3 个 SEI 区块 + 5 个四层框架输入区块：
    - sector_fund_flows      行业主力净流入/净流出与涨幅榜（东财/同花顺口径显式标注）
    - index_trend            核心宽基指数走势对比（≥65 根窗口，含 MA20 斜率）
    - breadth_trend          市场广度 / 红盘率序列
    - dominant_sectors_kline 核心主线板块 5/20/60 日区间涨幅、均线排列与逐日派生指标
    - coverage_audit         计划权重、日覆盖、分块覆盖与量化评分门槛判定
    - sei_inputs / sei_inputs_source  SEI 客观推导输入与来源披露
    - timeframe_inputs / rotation_effectiveness_inputs / leader_core_inputs
    - migration_rankings / rotation_state_inputs  四层框架其余输入（无源字段显式 unavailable）

    日期门禁（v8.1.9）：指数/广度按「最近已完成交易日」锚定，盘中调用会剔除当日
    未完成 bar 并强制 partial；资金流保留 `partial` 兜底（同花顺口径），可结合同口径
    本地按日快照补齐历史覆盖，但跨 taxonomy 绝不拼接。
    """
    if not isinstance(days, int) or isinstance(days, bool) or not 2 <= days <= 10:
        return {"error": "days 必须是 2 至 10 的整数", "data_status": "unavailable"}
    if not isinstance(sector_count, int) or isinstance(sector_count, bool) or not 5 <= sector_count <= 30:
        return {"error": "sector_count 必须是 5 至 30 的整数", "data_status": "unavailable"}

    missing: List[str] = []
    conflicts: List[str] = []
    payload: Dict[str, Any] = {}
    # days>1 时上游资金流历史回补限制 count<=12；显式截断并披露，避免合法入参直接报错。
    fund_count = min(sector_count, 12) if days > 1 else sector_count

    tasks = {
        "sector_fund_flows": lambda: fetch_sector_fund_flow(count=fund_count, days=days),
        # 至少 65 根：支持 MA20/MA60 与 MA20 斜率（Layer 1 trend_ma20_slope 必需）
        "index_trend": lambda: fetch_index_kline(["SHCI", "CYB", "CSIALL"], count=ROTATION_INDEX_COUNT),
        "breadth_trend": lambda: fetch_market_breadth(days=min(10, days + 1)),
        # 全市场快照：供 SEI low_position_spillover 与大面家数复用
        "full_market_snapshot": lambda: fetch_full_market_snapshot(),
    }
    task_res = _run_parallel_tasks(tasks)

    # 1. 指数先定锚点：盘中不得把当日未完成 bar 当作已完成交易日
    idx_res, idx_exc = task_res.get("index_trend", (None, None))
    anchor = None
    intraday_incomplete = False
    if idx_exc is not None:
        missing.append(f"index_trend({idx_exc})")
    elif _core_result_ready(idx_res):
        latest_raw = index_latest_date(idx_res)
        anchor = _last_completed_bar_date(idx_res)
        intraday_incomplete = bool(anchor and latest_raw and anchor != latest_raw)
        if anchor and latest_raw and latest_raw != anchor:
            idx_res = _restrict_index_result(idx_res, anchor)
        for _index_payload in (idx_res.get("indices") or {}).values():
            if isinstance(_index_payload, dict):
                # 参数多取 2 根：剔除当日未完成 bar 后仍保留完整的 N 日窗口
                _index_payload["days"] = (_index_payload.get("days") or [])[-days:]
        payload["index_trend"] = idx_res.get("indices", {})
    else:
        missing.append("index_trend")

    # 2. sector_fund_flows：ok / partial 都可进入 payload（partial 会在信封与审计里降级）
    fund_res, fund_exc = task_res.get("sector_fund_flows", (None, None))
    if fund_exc is not None:
        missing.append(f"sector_fund_flows({fund_exc})")
    elif isinstance(fund_res, dict) and not fund_res.get("error") and normalize_data_status(fund_res.get("data_status")) in {"ok", "partial"}:
        payload["sector_fund_flows"] = fund_res
        if normalize_data_status(fund_res.get("data_status")) != "ok":
            missing.append("sector_fund_flows(partial)")
    else:
        missing.append("sector_fund_flows")

    # 3. breadth_trend（与锚点对齐）
    breadth_res, breadth_exc = task_res.get("breadth_trend", (None, None))
    if breadth_exc is not None:
        missing.append(f"breadth_trend({breadth_exc})")
    elif _core_result_ready(breadth_res):
        if anchor:
            breadth_res = _restrict_breadth_result(breadth_res, anchor)
        payload["breadth_trend"] = breadth_res
    else:
        missing.append("breadth_trend")

    # 核心主线板块量价结构：取净流入前列板块，并发补 5/20/60 日区间涨幅与均线排列。
    # 口径规则：同花顺兜底时直接走同花顺原生行业 K 线（THS 代码），不再拿同花顺板块名查东财板块
    # 表/K线；东财口径取数后校验返回板块名与请求名一致，拒绝 电池→燃气 式静默串号。
    dominant_sectors: List[Dict[str, Any]] = []
    dominant_failed: List[str] = []
    failed_reasons: Dict[str, str] = {}
    taxonomy_mismatches: List[Dict[str, Any]] = []
    fund_payload = payload.get("sector_fund_flows") or {}
    fund_source = str(fund_payload.get("source") or "")
    fund_taxonomy = fund_payload.get("sector_taxonomy") or (
        "eastmoney_industry" if "Eastmoney" in fund_source else "unknown"
    )
    leader_entries = [
        item for item in (fund_payload.get("top_inflow_sectors") or [])
        if isinstance(item, dict) and item.get("name")
    ][: min(sector_count, 5)]
    leader_names = [str(item.get("name")) for item in leader_entries]

    if leader_entries:
        pending_sectors: List[Tuple[str, str, str, Optional[str], Any]] = []
        sector_tasks: Dict[str, Callable[[], Any]] = {}
        for idx, entry in enumerate(leader_entries):
            name = str(entry.get("name"))
            key = f"{idx}:{name}"
            if fund_taxonomy == "ths_industry":
                raw_code = str(entry.get("code") or "")
                ths_code = entry.get("ths_code") or (
                    raw_code[4:] if raw_code.startswith("THS_") else None
                ) or resolve_ths_sector_code(name)
                if not ths_code:
                    dominant_failed.append(name)
                    failed_reasons[name] = "ths_code_unresolved"
                    continue
                pending_sectors.append((key, name, "ths_industry", str(ths_code), entry.get("leading_stock")))
                sector_tasks[key] = (
                    lambda code=str(ths_code), n=name: _fetch_ths_native_sector_kline(
                        code, n, None, max(60, days))
                )
            else:
                pending_sectors.append((key, name, "eastmoney_industry", None, entry.get("leading_stock")))
                # 东财资金流口径只能配东财 K 线：显式禁用同花顺主源/兜底，
                # 避免拿到 THS 原生 K 线后仍被外层标注成 eastmoney_industry。
                sector_tasks[key] = (
                    lambda n=name: fetch_sector_kline(n, count=max(60, days), prefer_ths=False)
                )
        sec_kline_res = _run_parallel_tasks(sector_tasks, max_workers=5) if sector_tasks else {}
        for key, name, kline_taxonomy, ths_code, leading_stock in pending_sectors:
            kline_res, k_exc = sec_kline_res.get(key, (None, None))
            if k_exc is not None or not _core_result_ready(kline_res):
                dominant_failed.append(name)
                failed_reasons[name] = f"kline_unavailable({type(k_exc).__name__ if k_exc else 'no_data'})"
                continue
            actual_taxonomy = kline_res.get("sector_taxonomy")
            if actual_taxonomy != fund_taxonomy:
                dominant_failed.append(name)
                failed_reasons[name] = (
                    f"taxonomy_mismatch: expected={fund_taxonomy}, returned={actual_taxonomy}, "
                    f"source={kline_res.get('source')}"
                )
                taxonomy_mismatches.append({
                    "requested": name,
                    "requested_taxonomy": fund_taxonomy,
                    "returned_taxonomy": actual_taxonomy,
                    "returned_source": kline_res.get("source"),
                    "returned_code": kline_res.get("sector_code"),
                    "reason": "K 线返回口径与资金流口径不一致，已拒绝跨口径冒充",
                })
                continue
            returned_name = kline_res.get("sector_name") or name
            if not _sector_names_compatible(name, returned_name):
                dominant_failed.append(name)
                failed_reasons[name] = f"taxonomy_mismatch: requested={name}, returned={returned_name}"
                taxonomy_mismatches.append({
                    "requested": name,
                    "returned": returned_name,
                    "returned_code": kline_res.get("sector_code"),
                    "reason": "板块名不一致，已拒绝静默错配",
                })
                continue
            dominant_sectors.append({
                "name": returned_name,
                "requested_name": name,
                "code": kline_res.get("sector_code"),
                "source": kline_res.get("source"),
                "taxonomy": actual_taxonomy,
                "ths_code": kline_res.get("ths_code") or (f"bk_{ths_code}" if ths_code else None),
                "data_status": kline_res.get("data_status"),
                "valid_bars": kline_res.get("valid_bars"),
                "latest_date": kline_res.get("latest_date"),
                "recent_5d_return": kline_res.get("recent_5d_return"),
                "recent_20d_return": kline_res.get("recent_20d_return"),
                "recent_60d_return": kline_res.get("recent_60d_return"),
                "ma5": kline_res.get("ma5"),
                "ma10": kline_res.get("ma10"),
                "ma20": kline_res.get("ma20"),
                "ma60": kline_res.get("ma60"),
                "ma20_slope": kline_res.get("ma20_slope"),
                "ma20_change_pct_5d": kline_res.get("ma20_change_pct_5d"),
                "latest_close": kline_res.get("latest_close"),
                "avg_amount_5d_billion": kline_res.get("avg_amount_5d_billion"),
                "new_high_shrink_days": kline_res.get("new_high_shrink_days"),
                "consecutive_up_days": kline_res.get("consecutive_up_days"),
                "above_ma20_days": kline_res.get("above_ma20_days"),
                "days_since_20d_low": kline_res.get("days_since_20d_low"),
                "leading_stock": leading_stock,
                "ma_alignment": _describe_ma_alignment(kline_res),
            })
    mainline_coverage = (len(dominant_sectors) / len(leader_names)) if leader_names else 0.0
    used_kline_taxonomies = sorted({
        str(item.get("taxonomy")) for item in dominant_sectors if item.get("taxonomy")
    })
    kline_taxonomy_used = (
        used_kline_taxonomies[0] if len(used_kline_taxonomies) == 1
        else ("mixed" if used_kline_taxonomies else None)
    )
    if fund_taxonomy in {"eastmoney_industry", "ths_industry"} and used_kline_taxonomies:
        taxonomy_consistent = (
            all(tax == fund_taxonomy for tax in used_kline_taxonomies) and not taxonomy_mismatches
        )
    else:
        taxonomy_consistent = None
    taxonomy_validation = {
        "fund_taxonomy": fund_taxonomy,
        "kline_taxonomy": kline_taxonomy_used,
        "consistent": taxonomy_consistent,
        "mode": (
            "native_same_taxonomy" if fund_taxonomy == "ths_industry" and kline_taxonomy_used == "ths_industry"
            else "eastmoney_name_verified" if fund_taxonomy == "eastmoney_industry" and kline_taxonomy_used == "eastmoney_industry"
            else "unverified_or_mixed"
        ),
        "mismatched": taxonomy_mismatches,
        "note": (
            "同花顺资金流只配同花顺原生行业K线（THS 代码），东财资金流只配东财板块K线并校验返回板块名与 "
            "sector_taxonomy；跨 taxonomy（含标签东财实为 THS 兜底）一律拒绝并列入 failed_sectors"
        ),
    }
    if dominant_sectors:
        payload["dominant_sectors_kline"] = {
            "sectors": dominant_sectors,
            "failed_sectors": dominant_failed,
            "failed_reasons": failed_reasons,
            "mainline_coverage_pct": round(mainline_coverage * 100, 2),
            "taxonomy_validation": taxonomy_validation,
            "note": "均线排列由 ma5/ma10/ma20/ma60 与最新收盘价推导，用于判定多周期趋势级别；"
                    "K线口径与资金流 sector_taxonomy 保持一致（见 taxonomy_validation）",
        }
    else:
        missing.append("dominant_sectors_kline")

    # ── 共享证据准备：连板天梯 / 市场情绪 / 封板质量 / 全市场快照（SEI 与四层框架输入复用，只抓一次） ──
    ladder_today = ladder_prev = promotion_value = leader_quality = None
    market_sentiment = market_sentiment_prev = None
    quality_by_name: Dict[str, Any] = {}
    quality_taxonomy_status = "not_requested"
    full_snapshot_res, full_snapshot_exc = task_res.get("full_market_snapshot", (None, None))
    full_snapshot_ready = _core_result_ready(full_snapshot_res)

    index_days = ((payload.get("index_trend") or {}).get("SHCI") or {}).get("days") or []
    prev_session = normalize_date(index_days[-2].get("date")) if len(index_days) >= 2 else None
    # 盘中调用时锚点已回退至上一交易日：天梯/情绪必须取锚点当日，不能拿当日未完成数据
    ladder_sentiment_date = anchor if intraday_incomplete and anchor else None
    inflow_ranked = [item for item in (fund_payload.get("top_inflow_sectors") or []) if isinstance(item, dict)]
    flow_entries = [
        item for item in ((fund_payload.get("top_inflow_sectors") or []) + (fund_payload.get("top_outflow_sectors") or []))
        if isinstance(item, dict)
    ]
    leader_turnover = next(
        (_amount_billion(item.get("turnover_billion")) for item in inflow_ranked
         if _amount_billion(item.get("turnover_billion")) is not None),
        None,
    )

    prep_tasks: Dict[str, Callable[[], Any]] = {
        "ladder_today": lambda: fetch_limit_up_ladder(ladder_sentiment_date),
        "market_sentiment": lambda: fetch_market_sentiment(ladder_sentiment_date),
    }
    if prev_session:
        prep_tasks["ladder_prev"] = lambda: fetch_limit_up_ladder(prev_session)
        prep_tasks["market_sentiment_prev"] = lambda: fetch_market_sentiment(prev_session)
    quality_keys: List[Tuple[str, str]] = []
    if fund_payload and fund_taxonomy == "eastmoney_industry":
        for idx, item in enumerate(inflow_ranked[:2]):
            if not item.get("name"):
                continue
            q_key = f"quality:{idx}:{item['name']}"
            quality_keys.append((q_key, str(item["name"])))
            prep_tasks[q_key] = (
                lambda code_or_name=str(item.get("code") or item["name"]): fetch_sector_limit_quality(code_or_name)
            )
        if quality_keys:
            quality_taxonomy_status = "eastmoney_verified"
    elif fund_payload and fund_taxonomy not in {"eastmoney_industry", "unknown"}:
        # 同花顺板块名与东财 hybk/板块表体系不同，禁止用同花顺名称反推东财封板质量
        quality_taxonomy_status = f"skipped_taxonomy_mismatch({fund_taxonomy})"

    prep_res = _run_parallel_tasks(prep_tasks, max_workers=5)
    ladder_today, _ = prep_res.get("ladder_today", (None, None))
    ladder_prev, _ = prep_res.get("ladder_prev", (None, None))
    market_sentiment, _ = prep_res.get("market_sentiment", (None, None))
    market_sentiment_prev, _ = prep_res.get("market_sentiment_prev", (None, None))
    # 全市场快照推导的大面家数回注到当日情绪副本（共享同一次抓取）
    if full_snapshot_ready and _core_result_ready(market_sentiment):
        market_sentiment = _attach_big_face_to_sentiment(market_sentiment, full_snapshot_res)
    if _core_result_ready(ladder_today) and _core_result_ready(ladder_prev):
        promotion = calculate_promotion_rate(ladder_today.get("ladder_distribution"),
                                             ladder_prev.get("ladder_distribution"))
        if promotion.get("status") in {"complete", "partial"} and promotion.get("value") != "N/A":
            promotion_value = promotion["value"]
    break_rates = []
    for q_key, q_name in quality_keys:
        quality, _ = prep_res.get(q_key, (None, None))
        quality_by_name[q_name] = quality
        if _core_result_ready(quality) and quality.get("sector_break_rate"):
            break_rates.append(quality.get("sector_break_rate"))
    if leader_names:
        leader_quality = quality_by_name.get(leader_names[0])
    market_amount = (safe_float(market_sentiment.get("total_turnover_billion"), None)
                     if _core_result_ready(market_sentiment) else None)
    prev_market_amount = (safe_float(market_sentiment_prev.get("total_turnover_billion"), None)
                          if _core_result_ready(market_sentiment_prev) else None)
    market_amount_ratio = (
        round(market_amount / prev_market_amount, 4)
        if market_amount is not None and prev_market_amount and prev_market_amount > 0 else None
    )
    low_position_spillover = (
        full_snapshot_res.get("low_position_spillover") if full_snapshot_ready else None
    )
    today_ladder_heights = _parse_ladder_code_heights(ladder_today)
    prev_ladder_heights = _parse_ladder_code_heights(ladder_prev)
    ladder_total_limit_up = _ladder_total_count(ladder_today) if _core_result_ready(ladder_today) else None

    # SEI 输入供给：顶背离占比/断板率/炸板率/成交额占比/缩量创新高/低位扩散逐项推导并披露来源。
    if payload.get("dominant_sectors_kline"):
        payload["sei_inputs"] = calculate_sei_inputs(
            dominant_sectors=(payload.get("dominant_sectors_kline") or {}).get("sectors"),
            sector_flows=flow_entries,
            promotion=promotion_value,
            sector_break_rates=break_rates,
            leader_turnover_yi=leader_turnover,
            market_total_amount_yi=market_amount,
            low_position_spillover=low_position_spillover,
        )
        shrink_sector = next(
            (item.get("name") for item in dominant_sectors if item.get("new_high_shrink_days") is not None),
            None,
        )
        payload["sei_inputs_source"] = {
            "leader_turnover_billion": leader_turnover,
            "market_total_amount_billion": market_amount,
            "sector_taxonomy": fund_taxonomy,
            "new_high_shrink_days_sector": shrink_sector,
            "low_position_spillover_source": (
                "full_market_snapshot" if full_snapshot_ready else
                f"unavailable({type(full_snapshot_exc).__name__})" if full_snapshot_exc
                else "unavailable"
            ),
            "low_position_snapshot_sample": (
                full_snapshot_res.get("low_position_sample") if full_snapshot_ready else None
            ),
            "limit_quality_taxonomy_status": quality_taxonomy_status,
            "taxonomy_validation": taxonomy_validation,
            "note": ("板块成交额：东财口径取板块列表 f6 字段；同花顺兜底口径为主动买+主动卖合计，"
                     "两者同为当日口径，可与当日两市成交额相比。板块 K 线严格按同 taxonomy 取数"
                     "（同花顺→THS 原生 K 线，东财→东财 K 线并校验名称）；同花顺兜底时跳过东财封板质量，"
                     "不得用同花顺名称反推东财 hybk；上游不返回成交额时保持缺失，不得用净流入额或 5 日均额替代"),
        }

    # ── 四层轮动框架输入（Layer 1–4）：能确定性推导的推导，无源字段显式 unavailable ──
    sei_values = ((payload.get("sei_inputs") or {}).get("value") or {}).get("values") or {}
    mainline_sector = dominant_sectors[0] if dominant_sectors else {}
    mainline_name = str(mainline_sector.get("name") or "").strip() or (
        str(leader_entries[0].get("name")).strip() if leader_entries and leader_entries[0].get("name") else None
    )
    mainline_requested = str(mainline_sector.get("requested_name") or mainline_name or "").strip() or None
    sh_info = payload.get("index_trend", {}).get("SHCI") or {}
    sh_days = (sh_info.get("days") if isinstance(sh_info, dict) else None) or []

    # Layer 1：resolve_rotation_timeframe(catalyst_scope, duration_days, trend_ma20_slope)
    duration_days = None
    duration_basis = None
    if mainline_sector:
        candidate_days = mainline_sector.get("days_since_20d_low")
        if isinstance(candidate_days, int) and not isinstance(candidate_days, bool) and candidate_days >= 1:
            duration_days = candidate_days
            duration_basis = "主线板块 K 线 days_since_20d_low（自近 20 日低点以来交易日数）"
        else:
            candidate_days = mainline_sector.get("above_ma20_days")
            if isinstance(candidate_days, int) and not isinstance(candidate_days, bool) and candidate_days >= 1:
                duration_days = candidate_days
                duration_basis = "主线板块 K 线 above_ma20_days（连续站上 20 日均线天数，趋势持续天数代理）"
    # 周期级别判定针对的是主线板块自身趋势：只能取主线板块 K 线的 ma20_slope，
    # 不得用上证指数斜率顶替；主线斜率缺失即保持 None/unavailable。
    trend_ma20_slope = None
    trend_ma20_slope_source = "unavailable"
    if mainline_sector:
        sector_slope = mainline_sector.get("ma20_slope")
        if sector_slope in {"up", "flat", "down"}:
            trend_ma20_slope = sector_slope
            trend_ma20_slope_source = f"dominant_sectors_kline[{mainline_name}].ma20_slope"
    tf_unavailable: List[str] = []
    tf_reasons: Dict[str, str] = {}
    if duration_days is None:
        tf_unavailable.append("duration_days")
        tf_reasons["duration_days"] = "主线板块 K 线未提供 days_since_20d_low / above_ma20_days（OHLCV 或有效根数不足）"
    if trend_ma20_slope is None:
        tf_unavailable.append("trend_ma20_slope")
        tf_reasons["trend_ma20_slope"] = "主线板块 K 线未给出 MA20 斜率（有效窗口不足 25 根或均线缺失）；不得用指数斜率顶替"
    tf_unavailable.append("catalyst_scope")
    tf_reasons["catalyst_scope"] = (
        "催化级别需由模型结合消息面定性判定（macro_trend / industry_revolution / event_pulsed 等），数据层不得推断"
    )
    payload["timeframe_inputs"] = {
        "layer": "Layer 1 resolve_rotation_timeframe",
        "catalyst_scope": None,
        "duration_days": duration_days,
        "trend_ma20_slope": trend_ma20_slope,
        "duration_days_basis": duration_basis,
        "trend_ma20_slope_source": trend_ma20_slope_source if trend_ma20_slope else "unavailable",
        "mainline_sector": mainline_name,
        "unavailable": tf_unavailable,
        "unavailable_reasons": tf_reasons,
        "derivable_inputs_ready": duration_days is not None and trend_ma20_slope is not None,
        "ready": duration_days is not None and trend_ma20_slope is not None,
        "requires_model_input": ["catalyst_scope"],
        "note": ("Layer 1 三项证据必填；数据层已推导出 duration_days 与 trend_ma20_slope，"
                 "catalyst_scope 属定性输入，本数据包不伪造，需模型给出后再调用 resolve_rotation_timeframe"),
    }

    # Layer 2：assess_rotation_effectiveness(active_sectors_count, leader_turnover_share,
    #                                       limit_up_clusters, market_amount_ratio)
    active_sectors_count = fund_payload.get("active_sectors_count")
    if isinstance(active_sectors_count, bool) or not isinstance(active_sectors_count, int):
        active_sectors_count = None
    leader_turnover_share = sei_values.get("sector_turnover_share")
    if leader_turnover_share is None and leader_turnover is not None and market_amount and market_amount > 0:
        leader_turnover_share = round(leader_turnover / market_amount * 100.0, 4)
    limit_up_clusters = None
    limit_up_clusters_basis = None
    if mainline_name:
        quality = quality_by_name.get(mainline_requested) or quality_by_name.get(mainline_name)
        if _core_result_ready(quality) and isinstance(quality.get("sealed_count"), int):
            limit_up_clusters = quality["sealed_count"]
            limit_up_clusters_basis = "东财板块封板质量 sealed_count（板块涨停家数）"
        elif fund_taxonomy == "eastmoney_industry" and ladder_total_limit_up is not None:
            clusters = _limit_up_clusters_from_ladder(ladder_today, mainline_requested or mainline_name)
            if clusters is not None:
                limit_up_clusters = clusters
                limit_up_clusters_basis = "连板天梯 industry_distribution 按 hybk 归属累加"
    l2_unavailable: List[str] = []
    l2_reasons: Dict[str, str] = {}
    if active_sectors_count is None:
        l2_unavailable.append("active_sectors_count")
        l2_reasons["active_sectors_count"] = "资金流响应未提供 active_sectors_count（上游未返回板块涨跌幅全量分布）"
    if leader_turnover_share is None:
        l2_unavailable.append("leader_turnover_share")
        l2_reasons["leader_turnover_share"] = "缺少主线板块当日成交额或当日两市成交额，无法计算占比"
    if limit_up_clusters is None:
        l2_unavailable.append("limit_up_clusters")
        l2_reasons["limit_up_clusters"] = (
            f"资金流口径为 {fund_taxonomy}，与东财封板质量 hybk 体系不一致，已跳过跨口径取数"
            if fund_taxonomy not in {"eastmoney_industry"}
            else "主线板块封板质量与连板天梯 industry_distribution 均未给出可核验的板块涨停家数"
        )
    if market_amount_ratio is None:
        l2_unavailable.append("market_amount_ratio")
        l2_reasons["market_amount_ratio"] = "需当日与前一交易日两市成交额（两日 market_sentiment 均为 ok 才可用）"
    payload["rotation_effectiveness_inputs"] = {
        "layer": "Layer 2 assess_rotation_effectiveness",
        "active_sectors_count": active_sectors_count,
        "active_sectors_definition": fund_payload.get("active_sectors_definition"),
        "leader_turnover_share": leader_turnover_share,
        "limit_up_clusters": limit_up_clusters,
        "limit_up_clusters_basis": limit_up_clusters_basis,
        "market_amount_ratio": market_amount_ratio,
        "market_total_amount_billion": market_amount,
        "prev_market_total_amount_billion": prev_market_amount,
        "mainline_sector": mainline_name,
        "unavailable": l2_unavailable,
        "unavailable_reasons": l2_reasons,
        "ready": not l2_unavailable,
        "note": "Layer 2 四项输入缺一即不可评估；不得为缺失项填乐观默认值",
    }

    # Layer 3：calculate_leader_core_divergence(core_trend, core_net_flow, leader_state,
    #                                          leader_height, inner_up_ratio)
    # Layer 3 的主体是「板块核心中军个股」，不是板块指数/板块资金。当前公开网关
    # 未给出可核验的中军身份及其个股行情、个股主力净流入，因此保持缺失，禁止
    # 用板块指数趋势和板块净流入冒充中军证据。
    core_trend = None
    core_net_flow = None
    core_stock_basis = "unavailable: 缺少可核验的核心中军个股及其 K 线/均线数据；板块指数 K 线不得顶替中军趋势"
    leading_stock_text = mainline_sector.get("leading_stock") if mainline_sector else None
    if not leading_stock_text and leader_entries:
        leading_stock_text = leader_entries[0].get("leading_stock")
    leader_code = _extract_six_digit_code(leading_stock_text)
    leader_state = None
    leader_height = None
    leader_state_basis = None
    if leader_code and _core_result_ready(ladder_today):
        if leader_code in today_ladder_heights:
            leader_state = "limit_up"
            leader_height = today_ladder_heights[leader_code]
            leader_state_basis = "今日连板天梯命中（涨停）"
        elif leader_code in prev_ladder_heights:
            leader_state = "failed"
            leader_height = 0
            leader_state_basis = "昨日连板天梯命中、今日未涨停（断板）"
        else:
            leader_state = "neutral"
            leader_height = 0
            leader_state_basis = "今日连板天梯未包含该股（非涨停）；缺少个股跌停/核按钮明细，按中性处理"
    l3_unavailable: List[str] = []
    l3_reasons: Dict[str, str] = {}
    if core_trend is None:
        l3_unavailable.append("core_trend")
        l3_reasons["core_trend"] = core_stock_basis
    if core_net_flow is None:
        l3_unavailable.append("core_net_flow")
        l3_reasons["core_net_flow"] = "缺少核心中军个股当日主力净流入；板块主力净流入不得顶替中军资金数据"
    if leader_state is None:
        l3_unavailable.append("leader_state")
        l3_reasons["leader_state"] = "缺少主线板块领涨股代码，或今日连板天梯不可用，无法判定龙头状态"
    if leader_height is None:
        l3_unavailable.append("leader_height")
        l3_reasons["leader_height"] = "领涨股未出现在今日连板天梯，无法取得连板高度"
    l3_unavailable.append("inner_up_ratio")
    l3_reasons["inner_up_ratio"] = (
        "需主线板块成分股当日涨跌家数；全市场快照不含板块归属，公开网关未提供批量成分映射，"
        "不得用全市场红盘率或板块涨跌幅替代"
    )
    payload["leader_core_inputs"] = {
        "layer": "Layer 3 calculate_leader_core_divergence",
        "core_trend": core_trend,
        "core_trend_basis": core_stock_basis,
        "core_net_flow": core_net_flow,
        "core_net_flow_basis": "unavailable: 缺少核心中军个股主力净流入；板块净流入不得顶替",
        "leader_state": leader_state,
        "leader_state_basis": leader_state_basis,
        "leader_height": leader_height,
        "inner_up_ratio": None,
        "mainline_sector": mainline_name,
        "leading_stock": leading_stock_text,
        "leader_code": leader_code,
        "unavailable": l3_unavailable,
        "unavailable_reasons": l3_reasons,
        "ready": not l3_unavailable,
        "note": "Layer 3 五项证据全为必填；缺 inner_up_ratio 时函数返回 N/A，不得用代理指标补齐后输出背离结论",
    }

    # Layer 4a：calculate_rotation_migration(daily_rankings, top_n) 的逐日排名序列
    migration_dates = [normalize_date(day.get("date")) for day in sh_days if isinstance(day, dict)]
    migration_dates = [d for d in migration_dates if d][-days:]
    if not migration_dates and anchor:
        migration_dates = [anchor]
    remote_rank_map: Dict[str, Dict[str, float]] = {}
    for entry in flow_entries:
        name = str(entry.get("name") or "")
        if not name:
            continue
        for row in entry.get("history") or []:
            if not isinstance(row, dict):
                continue
            date_str = normalize_date(row.get("date"))
            amount = safe_float(row.get("main_net_inflow_billion"), None)
            if date_str and amount is not None:
                remote_rank_map.setdefault(date_str, {})[name] = amount
    local_rankings = fund_payload.get("local_snapshot_rankings")
    if not isinstance(local_rankings, dict):
        local_rankings = {}
    daily_rankings: List[Optional[List[str]]] = []
    rank_source_by_date: Dict[str, str] = {}
    for date_str in migration_dates:
        ranking: Optional[List[str]] = None
        source = None
        if remote_rank_map.get(date_str):
            ranking = [
                name for name, _ in sorted(
                    remote_rank_map[date_str].items(), key=lambda item: (-item[1], item[0])
                )
            ]
            source = "remote_history"
        elif isinstance(local_rankings.get(date_str), list) and local_rankings.get(date_str):
            ranking = [str(name) for name in local_rankings[date_str]]
            source = "local_snapshot_cache"
        daily_rankings.append(ranking)
        rank_source_by_date[date_str] = source or "unavailable"
    migration_observed = sum(1 for ranking in daily_rankings if ranking)
    payload["migration_rankings"] = {
        "layer": "Layer 4 calculate_rotation_migration",
        "as_of": anchor,
        "taxonomy": fund_taxonomy,
        "dates": migration_dates,
        "daily_rankings": daily_rankings,
        "days_observed": migration_observed,
        "min_days_required": 3,
        "rank_source_by_date": rank_source_by_date,
        "ranking_basis": (
            "逐日主力净流入降序；远程历史仅覆盖流入/流出榜样本板块（≤24），"
            "本地快照覆盖全量行业榜前 12；缺失日保持 null，不插值不补零"
        ),
        "ready": migration_observed >= 3,
        "note": "daily_rankings 可直接传给 calculate_rotation_migration(daily_rankings=...)；观测不足 3 日时函数返回 N/A",
    }

    # Layer 4b：calculate_rotation_state(core_share, positive_days, limit_up_count,
    #                                   defensive_flow, high_level_selloff, low_position_inflow)
    core_share = sei_values.get("sector_turnover_share")
    if core_share is None:
        core_share = leader_turnover_share
    positive_days = None
    if mainline_sector:
        candidate_positive = mainline_sector.get("consecutive_up_days")
        if isinstance(candidate_positive, int) and not isinstance(candidate_positive, bool) and candidate_positive >= 0:
            positive_days = candidate_positive
    limit_up_count = ladder_total_limit_up
    if limit_up_count is None and _core_result_ready(market_sentiment):
        zt_count = market_sentiment.get("zt_count")
        if isinstance(zt_count, int) and not isinstance(zt_count, bool):
            limit_up_count = zt_count
    defensive_flow = fund_payload.get("defensive_flow")
    if not isinstance(defensive_flow, bool):
        defensive_flow = None
    high_level_selloff = None
    low_position_inflow = None
    low_position_inflow_is_proxy = None
    if low_position_spillover is not None:
        low_position_inflow = bool(low_position_spillover >= 0.5)
        low_position_inflow_is_proxy = True
    l4b_unavailable: List[str] = []
    l4b_reasons: Dict[str, str] = {}
    if core_share is None:
        l4b_unavailable.append("core_share")
        l4b_reasons["core_share"] = "缺少主线板块当日成交额或两市成交额，无法计算核心成交占比"
    if positive_days is None:
        l4b_unavailable.append("positive_days")
        l4b_reasons["positive_days"] = "主线板块 K 线未提供 consecutive_up_days（OHLCV 不足）"
    if limit_up_count is None:
        l4b_unavailable.append("limit_up_count")
        l4b_reasons["limit_up_count"] = "连板天梯与市场情绪的涨停家数均不可得"
    if defensive_flow is None:
        l4b_unavailable.append("defensive_flow")
        l4b_reasons["defensive_flow"] = "资金流响应未提供防御板块（银行/电力/煤炭/白酒等）净流入汇总或当前为新浪兜底"
    l4b_unavailable.append("high_level_selloff")
    l4b_reasons["high_level_selloff"] = (
        "需高位连板股当日涨跌明细（核按钮/跌停家数），天梯仅覆盖涨停股；不得用炸板率或断板率替代"
    )
    if low_position_inflow is None:
        l4b_unavailable.append("low_position_inflow")
        l4b_reasons["low_position_inflow"] = "全市场快照未给出可用的低位扩散比率，无法判断资金是否转向低位"
    payload["rotation_state_inputs"] = {
        "layer": "Layer 4 calculate_rotation_state",
        "core_share": core_share,
        "positive_days": positive_days,
        "limit_up_count": limit_up_count,
        "defensive_flow": defensive_flow,
        "defensive_net_inflow_billion": fund_payload.get("defensive_net_inflow_billion"),
        "high_level_selloff": high_level_selloff,
        "low_position_inflow": low_position_inflow,
        "low_position_inflow_is_proxy": low_position_inflow_is_proxy,
        "low_position_spillover": low_position_spillover,
        "proxy_evidence": {
            "big_face_count": full_snapshot_res.get("big_face_count") if full_snapshot_ready else None,
            "limit_down_count": market_sentiment.get("dt_count") if _core_result_ready(market_sentiment) else None,
            "promotion_pct": promotion_value,
            "ladder_max_height_today": ladder_today.get("max_height") if _core_result_ready(ladder_today) else None,
            "ladder_max_height_prev": ladder_prev.get("max_height") if _core_result_ready(ladder_prev) else None,
        },
        "unavailable": l4b_unavailable,
        "unavailable_reasons": l4b_reasons,
        "sufficient_for_rules": high_level_selloff is not None or (
            core_share is not None and positive_days is not None
        ),
        "note": ("low_position_inflow 由 low_position_spillover>=0.5 代理（仅补充 state_2 证据状态）；"
                 "high_level_selloff 缺失时无法判定 state_2/3/4，仅当 core_share>=8 且 positive_days>=3 时可判 state_1"),
    }

    # 日期一致性：指数/广度为锚点日；资金流优先取真实数据日期，取不到则记未核验（不拿采集时间冒充交易日）
    def _breadth_date(res: Any) -> Optional[str]:
        if not isinstance(res, dict):
            return None
        snapshot = res.get("latest_exact_snapshot") or {}
        if isinstance(snapshot, dict) and snapshot.get("date"):
            return normalize_date(snapshot.get("date"))
        window = res.get("days_window") or []
        return normalize_date((window[-1] or {}).get("date")) if window else None

    def _fund_date(res: Any) -> Optional[str]:
        if not isinstance(res, dict):
            return None
        observed = [
            normalize_date(day) for day in (res.get("observed_dates") or [])
            if normalize_date(day)
        ]
        if observed:
            return max(observed)
        if res.get("date"):
            return normalize_date(res.get("date"))
        dates = []
        for entry in (res.get("top_inflow_sectors") or []) + (res.get("top_outflow_sectors") or []):
            if not isinstance(entry, dict):
                continue
            for row in entry.get("history") or []:
                if isinstance(row, dict):
                    dates.append(normalize_date(row.get("date")))
        valid = [day for day in dates if day]
        return max(valid) if valid else None

    block_dates = {
        "index_trend": index_latest_date(idx_res) if "index_trend" in payload else None,
        "breadth_trend": _breadth_date(payload.get("breadth_trend")) if "breadth_trend" in payload else None,
        "sector_fund_flows": _fund_date(payload.get("sector_fund_flows"))
        if "sector_fund_flows" in payload else None,
    }
    date_consistency = {"requested_date": anchor, "blocks": {}}
    known_mismatch = False
    unknown_date = False
    for block, actual in block_dates.items():
        actual_norm = normalize_date(actual) if actual else None
        date_consistency["blocks"][block] = actual_norm or "unverified"
        if actual_norm is None:
            unknown_date = True
        elif anchor and actual_norm != anchor:
            known_mismatch = True
            conflicts.append(f"{block} 数据日期 {actual_norm} 与锚点 {anchor} 不一致；禁止跨日拼接计算")
    if anchor is None:
        date_consistency["consistent"] = None
    elif intraday_incomplete or known_mismatch:
        date_consistency["consistent"] = False
    elif unknown_date:
        date_consistency["consistent"] = None
    else:
        date_consistency["consistent"] = True

    # 覆盖率审计：日权重覆盖 + 分块覆盖 + 主线块覆盖 + 量化评分门槛
    planned_sections = ("sector_fund_flows", "index_trend", "breadth_trend", "dominant_sectors_kline")
    available_sections = [name for name in planned_sections if name in payload]
    section_coverage = len(available_sections) / len(planned_sections) * 100.0

    sh_info = payload.get("index_trend", {}).get("SHCI") or {}
    index_days = len(sh_info.get("days") or []) if isinstance(sh_info, dict) else 0
    breadth_days = len((payload.get("breadth_trend") or {}).get("days_window") or [])
    fund_days = 0
    if "sector_fund_flows" in payload:
        fund_cov = payload["sector_fund_flows"]
        observed_dates = [
            normalize_date(day) for day in (fund_cov.get("observed_dates") or [])
            if normalize_date(day)
        ]
        if observed_dates:
            # 本地按日快照补齐后按真实观测到的交易日数计（同日历去重）
            fund_days = min(len(set(observed_dates)), days)
        elif not fund_cov.get("history_unavailable"):
            fund_days = min(int(fund_cov.get("history_days") or 1), days)
        else:
            fund_days = 1
    observed_candidates = [count for count in (index_days, breadth_days, fund_days) if count > 0]
    days_observed = min(observed_candidates) if observed_candidates else 0
    weights = _rotation_weights(days)
    min_days_required = min(3, days)
    weighted_coverage = round(sum(weights[-days_observed:]) * 100, 2) if 0 < days_observed <= days else 0.0
    mainline_ready = bool(dominant_sectors) and mainline_coverage >= 0.5
    fund_status_ok = normalize_data_status(fund_payload.get("data_status")) == "ok"
    taxonomy_ok = taxonomy_validation.get("consistent") is True
    date_ok = date_consistency.get("consistent") is True
    section_ok = section_coverage >= 70.0
    score_ready = (
        days_observed >= min_days_required
        and weighted_coverage >= 70.0
        and section_ok
        and mainline_ready
        and fund_status_ok
        and taxonomy_ok
        and date_ok
        and not intraday_incomplete
    )
    if score_ready:
        gate_note = "日权重覆盖、分块覆盖、资金流状态/口径与日期一致性均达标，可输出 5 日量化分。"
    elif intraday_incomplete:
        gate_note = "盘中调用：5 日窗口包含未完成交易日，按契约禁止输出精确量化分，仅输出定性观察。"
    elif days_observed < min_days_required:
        gate_note = f"覆盖天数 {days_observed} < {min_days_required}，按契约禁止输出精确量化分。"
    elif weighted_coverage < 70.0:
        gate_note = f"日权重覆盖率 {weighted_coverage}% < 70%，按契约禁止输出精确量化分。"
    elif not section_ok:
        gate_note = f"分块覆盖率 {round(section_coverage, 2)}% < 70%，按契约禁止输出精确量化分。"
    elif not mainline_ready:
        gate_note = "主线板块量价块覆盖不足（需至少 50% 领涨板块成功），禁止输出精确量化分。"
    elif not fund_status_ok:
        gate_note = (
            f"资金流 data_status={normalize_data_status(fund_payload.get('data_status'))}（非 ok），"
            "按资金数据隔离规则禁用精确量化分。"
        )
    elif not taxonomy_ok:
        gate_note = "资金流与板块 K 线口径不一致或未验证，按跨口径隔离规则禁用精确量化分。"
    elif not date_ok:
        gate_note = "数据日期一致性未通过（与锚点不一致或无法核验），按跨日隔离规则禁用精确量化分。"
    else:
        gate_note = "量化分门槛未全部满足，按契约禁止输出精确量化分。"

    payload["coverage_audit"] = {
        "planned_days": days,
        "planned_weights": weights,
        "weight_order": f"T-{days - 1} 至 T（近期权重不低于远期，合计归一化为 1）",
        "sections_planned": list(planned_sections),
        "sections_available": available_sections,
        "section_coverage_pct": round(section_coverage, 2),
        "days_observed": days_observed,
        "min_days_required": min_days_required,
        "weighted_coverage_pct": weighted_coverage,
        "component_days": {
            "index_trend": index_days,
            "breadth_trend": breadth_days,
            "sector_fund_flows": fund_days,
        },
        "mainline_block_present": bool(dominant_sectors),
        "mainline_coverage_pct": round(mainline_coverage * 100, 2),
        "intraday_incomplete": intraday_incomplete,
        "sector_count_effective": fund_count,
        "score_gate": "enabled" if score_ready else "disabled_qualitative_only",
        "gate_note": gate_note,
    }

    if intraday_incomplete:
        missing.append("completed_trading_day")
        conflicts.append("盘中调用：5 日轮动证据包含当日未完成交易日，已按 partial 处理，15:00 后再做确定性复盘")

    # 核心真实数据块显式判定；coverage_audit 为派生审计块，不得抬高可用性。
    core_data_available = any(name in payload for name in planned_sections)
    if not core_data_available:
        missing.append("core_data_unavailable")
    return _make_context_envelope(
        "Rotation", payload, missing, conflicts, anchor or "unverified",
        core_data_available=core_data_available,
        requested_date=anchor,
        date_consistency=date_consistency,
    )


def fetch_stock_diagnostic_context(
    symbol: str,
    benchmark: str = "CSIALL",
    sector: Optional[str] = None,
    archetype_hints: Optional[Dict[str, Any]] = None,
    position_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """聚合个股证据并预计算数据模式、生态分型、威科夫适用性和持仓场景（并发多线程）。"""
    missing: List[str] = []
    conflicts: List[str] = []
    payload: Dict[str, Any] = {}
    data_date = None

    bm_key = benchmark or "CSIALL"
    input_hints = dict(archetype_hints or {})
    tasks = {
        "quote": lambda: fetch_stock_quote(symbol),
        "kline_structure": lambda: fetch_stock_kline(symbol, count=750, compact=True),
        "company_quality": lambda: fetch_company_quality(symbol),
        "timeline": lambda: fetch_stock_timeline(symbol),
        "longhubang": lambda: fetch_longhubang_detail(symbol=symbol),
        "benchmark_kline": lambda: fetch_index_kline([bm_key], count=130),
    }
    if sector:
        tasks["sector_kline"] = lambda: fetch_sector_kline(sector, count=130)
        if input_hints.get("sector_role") is None:
            tasks["sector_fund_flow"] = lambda: fetch_sector_fund_flow(count=10, days=1)
    else:
        missing.append("sector_kline(sector_not_provided)")
    if input_hints.get("limit_up_streak") is None:
        tasks["limit_up_ladder"] = lambda: fetch_limit_up_ladder()

    task_res = _run_parallel_tasks(tasks, max_workers=6)

    # 1. quote
    quote_res, quote_exc = task_res.get("quote", (None, None))
    if quote_exc is not None:
        missing.append(f"quote({quote_exc})")
    elif _core_result_ready(quote_res):
        payload["quote"] = quote_res
        data_date = normalize_date(quote_res.get("as_of"))
    else:
        missing.append("quote")

    # 2. kline_structure
    kline_res, kline_exc = task_res.get("kline_structure", (None, None))
    if kline_exc is not None:
        missing.append(f"kline_structure({kline_exc})")
    elif _core_result_ready(kline_res):
        payload["kline_structure"] = kline_res
        if not data_date:
            data_date = normalize_date(kline_res.get("latest_date"))
    else:
        missing.append("kline_structure")

    # 3. company_quality（partial 保留用于 L8 定性/风险披露，精确评分禁用）
    quality_res, quality_exc = task_res.get("company_quality", (None, None))
    if quality_exc is not None:
        missing.append(f"company_quality({quality_exc})")
    elif isinstance(quality_res, dict) and not quality_res.get("error") and normalize_data_status(quality_res.get("data_status")) in {"ok", "partial"}:
        payload["company_quality"] = quality_res
        if normalize_data_status(quality_res.get("data_status")) != "ok":
            missing.append("company_quality(partial)")
    else:
        missing.append("company_quality")

    # 4. timeline
    timeline_res, timeline_exc = task_res.get("timeline", (None, None))
    if timeline_exc is not None:
        missing.append(f"timeline({timeline_exc})")
    elif _core_result_ready(timeline_res):
        payload["timeline"] = timeline_res
    else:
        missing.append("timeline")

    # 5. longhubang
    lhb_res, lhb_exc = task_res.get("longhubang", (None, None))
    if lhb_exc is not None:
        payload["longhubang"] = {"status": "unavailable", "message": "龙虎榜接口暂时不可用"}
    elif isinstance(lhb_res, dict) and not lhb_res.get("error"):
        payload["longhubang"] = lhb_res
    else:
        payload["longhubang"] = {"status": "none", "message": "近期无公开龙虎榜异动"}

    # 6. benchmark_kline
    bm_res, bm_exc = task_res.get("benchmark_kline", (None, None))
    if bm_exc is not None:
        missing.append(f"benchmark_kline({bm_exc})")
    elif _core_result_ready(bm_res):
        payload["benchmark_kline"] = bm_res.get("indices", {})
    else:
        missing.append("benchmark_kline")

    # 7. sector_kline
    if sector:
        sec_res, sec_exc = task_res.get("sector_kline", (None, None))
        if sec_exc is not None:
            missing.append(f"sector_kline({sec_exc})")
        elif _core_result_ready(sec_res):
            payload["sector_kline"] = sec_res
        else:
            missing.append("sector_kline")

    kline = payload.get("kline_structure", {})
    quote = payload.get("quote", {})
    timeline = payload.get("timeline", {})
    hints = dict(archetype_hints or {})
    hint_sources = {key: "caller" for key in hints}
    code_digits = "".join(ch for ch in str(symbol) if ch.isdigit()) or str(symbol)

    # 涨停天梯：从当日连板池推导连板身位（只在调用方未提供时补采）
    if hints.get("limit_up_streak") is None:
        ladder_res = task_res.get("limit_up_ladder", (None, None))[0]
        if isinstance(ladder_res, dict) and not ladder_res.get("error"):
            streak = 0
            for entry in ladder_res.get("ladder_distribution") or []:
                if not isinstance(entry, dict):
                    continue
                leaders = entry.get("leaders") or entry.get("all_leaders") or []
                if any(code_digits in str(leader) for leader in leaders):
                    try:
                        streak = max(streak, int(str(entry.get("height", "0")).split()[0]))
                    except (TypeError, ValueError):
                        continue
            if streak > 0:
                hints["limit_up_streak"] = streak
                hint_sources["limit_up_streak"] = "derived_limit_up_ladder"

    # 板块资金流：若本股是该板块领涨股，补 sector_role=leader
    if hints.get("sector_role") is None and sector:
        fund_res = task_res.get("sector_fund_flow", (None, None))[0]
        if isinstance(fund_res, dict) and not fund_res.get("error"):
            sector_token = str(sector).strip()
            for item in (fund_res.get("top_gainer_sectors") or []) + (fund_res.get("top_inflow_sectors") or []):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("sector_name") or "")
                leading = str(item.get("leading_stock") or item.get("leader") or "")
                if sector_token and (sector_token == name or sector_token in name or name in sector_token) and code_digits in leading:
                    hints["sector_role"] = "核心龙头"
                    hint_sources["sector_role"] = "derived_sector_fund_flow_leader"
                    break

    turnover = safe_float(str(quote.get("turnover_rate", "")).rstrip("%"), None)
    weekly = kline.get("weekly_timeframe", {}) if isinstance(kline, dict) else {}
    financial = (payload.get("company_quality", {}) or {}).get("financial_summary", {})
    earnings_growth = safe_float(str(financial.get("net_profit_yoy", "")).rstrip("%"), None)
    if hints.get("turnover_rate") is None and turnover is not None:
        hints["turnover_rate"] = turnover
        hint_sources["turnover_rate"] = "derived_quote"
    if hints.get("earnings_growth") is None and earnings_growth is not None:
        hints["earnings_growth"] = earnings_growth
        hint_sources["earnings_growth"] = "derived_financial"

    # 周线趋势缺失或中性时，用日线均线排列做保守替代；不冒充周线结论。
    if hints.get("trend_alignment") is None:
        weekly_alignment = weekly.get("weekly_alignment") if isinstance(weekly, dict) else None
        weekly_token = str(weekly_alignment or "").strip().lower()
        if weekly_token in {"bullish", "bullish_uptrend", "多头", "多头排列"}:
            hints["trend_alignment"] = "bullish"
            hint_sources["trend_alignment"] = "derived_weekly"
        elif weekly_token in {"bearish", "bearish_downtrend", "空头", "空头排列"}:
            hints["trend_alignment"] = "bearish"
            hint_sources["trend_alignment"] = "derived_weekly"
        else:
            close, ma20, ma50 = kline.get("latest_close"), kline.get("ma20"), kline.get("ma50")
            if all(isinstance(value, (int, float)) for value in (close, ma20, ma50)):
                if close > ma20 > ma50:
                    hints["trend_alignment"] = "bullish"
                    hint_sources["trend_alignment"] = "derived_ma_alignment"
                elif close < ma20:
                    hints["trend_alignment"] = "bearish"
                    hint_sources["trend_alignment"] = "derived_ma_alignment"

    # 机构净买入从龙虎榜公开席位推导（只认「机构专用」，不猜游资/量化）。
    if hints.get("institutional_net_buy") is None:
        lhb_payload = payload.get("longhubang") or {}
        org_net = None
        if isinstance(lhb_payload, dict):
            # 实际 MCP 龙虎榜席位金额是带单位的字符串：org_seat_net_details[].net_wan
            # 为 '+2000.00 万'，顶层 org_seat_net_wan 为 '+2000.00 万元'；旧实现只读
            # 永不存在的 net_buy 字段，导致机构净买入派生恒缺失。
            org_values = []
            details = lhb_payload.get("org_seat_net_details")
            if isinstance(details, list):
                for entry in details:
                    if not isinstance(entry, dict):
                        continue
                    seat_name = str(entry.get("seat_name") or entry.get("name") or "")
                    if "机构专用" not in seat_name:
                        continue
                    value = (_wan_number(entry.get("net_wan"))
                             if entry.get("net_wan") is not None else _wan_number(entry.get("net_buy")))
                    if value is not None:
                        org_values.append(value)
            if org_values:
                org_net = sum(org_values)
            else:
                top_level = _wan_number(lhb_payload.get("org_seat_net_wan"))
                if top_level is not None:
                    org_net = top_level
                else:
                    for key in ("buy_seats", "sell_seats", "seats"):
                        entries = lhb_payload.get(key)
                        if not isinstance(entries, list):
                            continue
                        for entry in entries:
                            if not isinstance(entry, dict):
                                continue
                            seat_name = str(entry.get("seat_name") or entry.get("name") or "")
                            if "机构专用" in seat_name:
                                value = _wan_number(entry.get("net_wan"))
                                if value is None:
                                    value = safe_float(entry.get("net_buy"), None)
                                if value is not None:
                                    org_values.append(value)
                    if org_values:
                        org_net = sum(org_values)
        if org_net is not None:
            hints["institutional_net_buy"] = org_net
            hint_sources["institutional_net_buy"] = "derived_longhubang_org_seats"

    if hints.get("operating_cashflow_positive") is None:
        raw_cashflow = str(financial.get("operating_cashflow_per_share", "") or "").strip()
        cashflow = safe_float(raw_cashflow.split()[0], None) if raw_cashflow else None
        if cashflow is not None:
            hints["operating_cashflow_positive"] = cashflow > 0
            hint_sources["operating_cashflow_positive"] = "derived_cashflow_per_share"

    data_mode = resolve_stock_data_mode(
        bar_count=kline.get("valid_bars"),
        adjusted=kline.get("adjustment") == "qfq",
        benchmark_complete=bool(payload.get("benchmark_kline")),
        industry_complete=bool(payload.get("sector_kline")),
        days_listed=hints.get("days_listed"),
        event_driven=bool(hints.get("event_driven", False)),
        resumed_recently=bool(hints.get("resumed_recently", False)),
        quote_available=bool(quote), timeline_available=bool(timeline),
        turnover_available=turnover is not None,
    )
    payload["data_mode"] = data_mode
    payload["full_mode_requires_sector"] = not bool(sector)

    archetype_keys = (
        "limit_up_streak", "recent_limit_up_count", "turnover_rate", "sector_role",
        "trend_alignment", "institutional_net_buy", "earnings_growth", "dividend_yield",
        "payout_stable", "operating_cashflow_positive", "event_driven", "resumed_recently", "days_listed",
    )
    archetype = classify_stock_archetype(**{key: hints.get(key) for key in archetype_keys})
    payload["archetype"] = archetype
    payload["archetype_hints"] = {
        "values": {key: hints.get(key) for key in archetype_keys},
        "sources": {key: hint_sources.get(key, "unavailable") for key in archetype_keys},
        "note": "caller 提供的 hints 未经 MCP 独立核验；报告必须为分型证据回指可核验来源，derived_* 才视为网关证据",
    }
    if archetype.get("value") != "N/A":
        payload["selected_model"] = select_stock_model(
            archetype["value"]["archetype"], data_mode["value"]["mode"]
        )
    else:
        payload["archetype_hint_required"] = True
        missing.append("archetype_evidence")

    range_days = hints.get("range_days")
    payload["wyckoff_applicability"] = assess_wyckoff_applicability(
        data_mode["value"]["mode"], range_days=range_days,
        limit_up_streak=hints.get("limit_up_streak"),
        event_driven=bool(hints.get("event_driven", False)),
        one_word_limit_days=hints.get("one_word_limit_days"),
    )
    payload["wyckoff_range_days_source"] = "caller" if range_days is not None else "not_provided"
    allowed_position_fields = {
        "position_state", "cost_price", "position_ratio", "holding_horizon", "risk_tolerance"
    }
    position_args = {
        key: value for key, value in (position_context or {}).items()
        if key in allowed_position_fields
    }
    payload["position_context"] = validate_position_context(**position_args)

    lhb = payload.get("longhubang", {})
    seat_entries = []
    if isinstance(lhb, dict):
        def _normalized_seat(item):
            entry = dict(item)
            if entry.get("net_buy") is None and entry.get("net_wan") is not None:
                parsed = _wan_number(entry.get("net_wan"))
                if parsed is not None:
                    entry["net_buy"] = parsed
            return entry

        # 生产明细用 top5_buyers / top5_sellers；旧别名 buy_seats/sell_seats/seats 仅作兼容。
        primary_keys = ("top5_buyers", "top5_sellers")
        for key in primary_keys:
            value = lhb.get(key)
            if isinstance(value, list):
                seat_entries.extend(_normalized_seat(item) for item in value if isinstance(item, dict))
        if not seat_entries:
            for key in ("buy_seats", "sell_seats", "seats", "org_seat_net_details"):
                value = lhb.get(key)
                if isinstance(value, list):
                    seat_entries.extend(_normalized_seat(item) for item in value if isinstance(item, dict))
    payload["seat_evidence"] = summarize_seat_evidence(seat_entries)
    payload["chip_structure"] = {
        "status": "unavailable",
        "reason": "当前公开 MCP 未提供可审计筹码峰/获利盘分布；不得估算或用换手率替代",
    }

    # 日期一致性：quote 是盘中快照，kline/benchmark/sector 是日K最新交易日；
    # 不强制相等（盘中 quote 天然领先），但必须并列披露，禁止把不同截止日数据直接拼接计算。
    quote_date = normalize_date((payload.get("quote") or {}).get("as_of"))
    kline_date = normalize_date((payload.get("kline_structure") or {}).get("latest_date"))
    benchmark_date = index_latest_date({"indices": payload.get("benchmark_kline") or {}})
    sector_date = normalize_date((payload.get("sector_kline") or {}).get("latest_date"))
    payload["date_consistency"] = {
        "blocks": {
            "quote": quote_date or "unverified",
            "kline_structure": kline_date or "unverified",
            "benchmark_kline": benchmark_date or "unverified",
            "sector_kline": sector_date or "unverified",
        },
        "note": "quote 为盘中/收盘快照日，日K块为最新交易日；盘中 quote 领先日K 属正常，但跨截止日不得直接拼接计算",
    }

    # 核心真实数据块是否至少有一块可用。longhubang 恒有占位 dict（status=none/unavailable），
    # 不计入核心判定，避免「无龙虎榜」被误当作有数据。派生块（data_mode/archetype/
    # position_context 等）恒存在，因此不能作为可用性依据。
    core_data_keys = (
        "quote", "kline_structure", "company_quality",
        "timeline", "benchmark_kline", "sector_kline",
    )
    core_data_available = any(key in payload for key in core_data_keys)
    if not core_data_available:
        missing.append("core_data_unavailable")

    return _make_context_envelope(
        "Stock_Diagnostic", payload, missing, conflicts, data_date,
        core_data_available=core_data_available,
    )


# -----------------------------------------------------------------------------
# 3. 标准 MCP JSON-RPC 2.0 协议处理器 (stdio 管道)
# -----------------------------------------------------------------------------
SERVER_INFO = {
    "name": "marketgraph-data",
    "version": "2.6.0",
}

def _dispatch_tool_call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(arguments, dict):
        return {"error": "arguments 必须是对象", "data_status": "unavailable"}
    if name in {"get_stock_quote", "get_stock_kline", "get_stock_timeline", "get_company_quality"}:
        if not isinstance(arguments.get("symbol"), str) or not arguments["symbol"].strip():
            return {"error": "symbol 必须是非空字符串", "data_status": "unavailable"}
    if name == "get_sector_kline":
        if not isinstance(arguments.get("sector"), str) or not arguments["sector"].strip():
            return {"error": "sector 必须是非空字符串", "data_status": "unavailable"}
        if arguments.get("count", 130) is not None and (not isinstance(arguments.get("count", 130), int) or not 20 <= arguments.get("count", 130) <= 250):
            return {"error": "count 必须是 20 至 250 的整数", "data_status": "unavailable"}
    if name == "get_sector_limit_quality":
        if not isinstance(arguments.get("sector"), str) or not arguments["sector"].strip():
            return {"error": "sector 必须是非空字符串", "data_status": "unavailable"}
    if name == "get_basket_index":
        stocks = arguments.get("stocks")
        if not isinstance(stocks, list) or len(stocks) < 2 or len(stocks) > 10 or not all(isinstance(s, str) and s.strip() for s in stocks):
            return {"error": "stocks 必须是 2 至 10 个非空字符串的数组", "data_status": "unavailable"}
        if arguments.get("count", 20) is not None and (not isinstance(arguments.get("count", 20), int) or not 5 <= arguments.get("count", 20) <= 60):
            return {"error": "count 必须是 5 至 60 的整数", "data_status": "unavailable"}
    if name == "get_sector_fund_flow" and (not isinstance(arguments.get("count", 20), int) or not 1 <= arguments.get("count", 20) <= 100):
        return {"error": "count 必须是 1 至 100 的整数", "data_status": "unavailable"}
    if name == "get_sector_fund_flow" and arguments.get("days", 1) is not None:
        days = arguments.get("days", 1)
        count = arguments.get("count", 20)
        if not isinstance(days, int) or not 1 <= days <= 10:
            return {"error": "days 必须是 1 至 10 的整数", "data_status": "unavailable"}
        if days > 1 and count > 12:
            return {"error": "days > 1 时 count 上限为 12 (控制上游请求数)", "data_status": "unavailable"}
    if name == "get_index_kline" and arguments.get("count", 21) is not None and (not isinstance(arguments.get("count", 21), int) or not 2 <= arguments.get("count", 21) <= 130):
        return {"error": "count 必须是 2 至 130 的整数", "data_status": "unavailable"}
    if name == "get_market_breadth" and arguments.get("days", 5) is not None and (not isinstance(arguments.get("days", 5), int) or not 2 <= arguments.get("days", 5) <= 10):
        return {"error": "days 必须是 2 至 10 的整数", "data_status": "unavailable"}
    if name == "get_index_kline" and arguments.get("indices") is not None and (
        not isinstance(arguments.get("indices"), list) or not all(isinstance(x, str) for x in arguments["indices"])
    ):
        return {"error": "indices 必须是字符串数组", "data_status": "unavailable"}
    if name == "get_stock_diagnostic_context":
        if not isinstance(arguments.get("symbol"), str) or not arguments["symbol"].strip():
            return {"error": "symbol 必须是非空字符串", "data_status": "unavailable"}
        for field in ("archetype_hints", "position_context"):
            if arguments.get(field) is not None and not isinstance(arguments[field], dict):
                return {"error": f"{field} 必须是对象", "data_status": "unavailable"}
    if name == "get_rotation_context":
        if arguments.get("days", 5) is not None and (not isinstance(arguments.get("days", 5), int) or not 2 <= arguments.get("days", 5) <= 10):
            return {"error": "days 必须是 2 至 10 的整数", "data_status": "unavailable"}
        if arguments.get("sector_count", 10) is not None and (not isinstance(arguments.get("sector_count", 10), int) or not 5 <= arguments.get("sector_count", 10) <= 30):
            return {"error": "sector_count 必须是 5 至 30 的整数", "data_status": "unavailable"}
    if name == "get_close_review_context":
        if arguments.get("top_sectors_count", 5) is not None and (not isinstance(arguments.get("top_sectors_count", 5), int) or not 1 <= arguments.get("top_sectors_count", 5) <= 20):
            return {"error": "top_sectors_count 必须是 1 至 20 的整数", "data_status": "unavailable"}
    if name == "get_preopen_context":
        if arguments.get("indices") is not None and (
            not isinstance(arguments.get("indices"), list) or not all(isinstance(x, str) for x in arguments["indices"])
        ):
            return {"error": "indices 必须是字符串数组", "data_status": "unavailable"}
        if arguments.get("sectors") is not None and (
            not isinstance(arguments.get("sectors"), list) or not all(isinstance(x, str) for x in arguments["sectors"])
        ):
            return {"error": "sectors 必须是字符串数组", "data_status": "unavailable"}
    if name == "save_artifact" and not isinstance(arguments.get("artifact"), dict):
        return {"error": "artifact 必须是对象", "data_status": "unavailable"}
    if name == "load_artifact" and not any(arguments.get(key) for key in ("snapshot_id", "artifact_type", "trading_date", "subject")):
        return {"error": "至少提供 snapshot_id 或一个筛选条件", "data_status": "unavailable"}
    if name == "evaluate_prediction" and not all(
        isinstance(arguments.get(key), str) and arguments[key].strip()
        for key in ("prediction_snapshot_id", "actual_snapshot_id")
    ):
        return {"error": "prediction_snapshot_id 和 actual_snapshot_id 必须是非空字符串", "data_status": "unavailable"}
    if name == "get_stock_quote":
        return fetch_stock_quote(arguments.get("symbol", ""))
    elif name == "get_stock_kline":
        return fetch_stock_kline(
            arguments.get("symbol", ""),
            arguments.get("count", 750),
            arguments.get("compact", True)
        )
    elif name == "get_stock_timeline":
        return fetch_stock_timeline(arguments.get("symbol", ""))
    elif name == "get_market_sentiment":
        return fetch_market_sentiment(arguments.get("date_str"))
    elif name == "get_limit_up_ladder":
        return fetch_limit_up_ladder(arguments.get("date_str"))
    elif name == "get_sector_limit_quality":
        return fetch_sector_limit_quality(arguments.get("sector", ""), arguments.get("date_str"))
    elif name == "get_index_kline":
        return fetch_index_kline(arguments.get("indices"), arguments.get("count", 21))
    elif name == "get_market_breadth":
        return fetch_market_breadth(arguments.get("days", 5))
    elif name == "get_sector_fund_flow":
        return fetch_sector_fund_flow(arguments.get("count", 20), arguments.get("days", 1))
    elif name == "get_sector_kline":
        return fetch_sector_kline(arguments.get("sector", ""), arguments.get("count", 130))
    elif name == "get_basket_index":
        return fetch_basket_index(arguments.get("stocks", []), arguments.get("count", 20))
    elif name == "get_longhubang_detail":
        return fetch_longhubang_detail(arguments.get("symbol"), arguments.get("date_str"))
    elif name == "get_company_quality":
        return fetch_company_quality(arguments.get("symbol", ""))
    elif name == "get_preopen_context":
        return fetch_preopen_context(
            arguments.get("indices"),
            arguments.get("date_str"),
            arguments.get("sectors"),
        )
    elif name == "get_close_review_context":
        return fetch_close_review_context(
            arguments.get("date_str"),
            arguments.get("top_sectors_count", 5),
        )
    elif name == "get_rotation_context":
        return fetch_rotation_context(
            arguments.get("days", 5),
            arguments.get("sector_count", 10),
        )
    elif name == "get_stock_diagnostic_context":
        return fetch_stock_diagnostic_context(
            arguments.get("symbol", ""),
            arguments.get("benchmark", "CSIALL"),
            arguments.get("sector"),
            arguments.get("archetype_hints"),
            arguments.get("position_context"),
        )
    elif name == "save_artifact":
        return save_artifact_tool(arguments["artifact"])
    elif name == "load_artifact":
        return load_artifact_tool(
            arguments.get("snapshot_id"),
            artifact_type=arguments.get("artifact_type"),
            trading_date=arguments.get("trading_date"),
            subject=arguments.get("subject"),
        )
    elif name == "evaluate_prediction":
        return evaluate_prediction_tool(
            arguments["prediction_snapshot_id"], arguments["actual_snapshot_id"]
        )
    elif name == "render_report":
        return render_report_tool(
            snapshot_id=arguments.get("snapshot_id"),
            report_type=arguments.get("report_type"),
            report_data=arguments.get("report_data"),
            theme=arguments.get("theme", "light"),
            output_format=arguments.get("output_format", "png"),
            output_name=arguments.get("output_name"),
        )
    else:
        return {"error": f"未知工具: {name}"}


def response_envelope(result: Dict[str, Any]) -> Dict[str, Any]:
    """增加 v2 标准信封，同时保留旧顶层字段供已安装客户端兼容读取。"""
    legacy = dict(result) if isinstance(result, dict) else {"value": result}
    error = legacy.get("error")
    warnings = legacy.get("warnings", [])
    if isinstance(warnings, str):
        warnings = [warnings]
    status = legacy.get("data_status") or ("unavailable" if error else "ok")
    source = str(legacy.get("source") or "marketgraph-data")
    as_of = legacy.get("as_of") or legacy.get("timestamp") or legacy.get("latest_date") or legacy.get("date")
    enriched = dict(legacy)
    enriched.update({
        "api_version": "2.0",
        "source": source,
        "data_status": status,
        "as_of": as_of,
        "data": legacy,
        "errors": [str(error)] if error else [],
        "warnings": list(warnings),
        "legacy_fields_retained": True,
    })
    return enriched


def handle_tool_call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    return response_envelope(_dispatch_tool_call(name, arguments))


def run_stdio_server():
    """标准 MCP stdio 消息循环 (JSON-RPC 2.0)"""
    sys.stderr.write("[MarketGraph-MCP] 服务已启动，正在监听 stdio JSON-RPC...\n")
    sys.stderr.flush()

    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue

        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            sys.stdout.flush()
            continue

        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}) + "\n")
            sys.stdout.flush()
            continue

        msg_id = req.get("id")
        method = req.get("method")

        # 1. 握手与初始化 (initialize)
        if method == "initialize":
            res = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {
                        "tools": {},
                    },
                    "serverInfo": SERVER_INFO,
                },
            }
            sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
            sys.stdout.flush()

        # 2. 客户端完成通知 (notifications/initialized)
        elif method == "notifications/initialized":
            pass

        # 3. 列出工具 (tools/list)
        elif method == "tools/list":
            res = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "tools": AVAILABLE_TOOLS,
                },
            }
            sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
            sys.stdout.flush()

        # 4. 执行工具调用 (tools/call)
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name")
            arguments = params.get("arguments", {})
            tool_res = handle_tool_call(name, arguments)

            res = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(tool_res, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": "error" in tool_res,
                },
            }
            sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
            sys.stdout.flush()

        # 5. 心跳检测 (ping)
        elif method == "ping":
            res = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {},
            }
            sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
            sys.stdout.flush()

        else:
            if msg_id is not None:
                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {
                        "code": -32601,
                        "message": f"Method not found: {method}",
                    },
                }
                sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
                sys.stdout.flush()


# -----------------------------------------------------------------------------
# 4. 命令行直接测试模式 (方便开发者免配置验证)
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        tool_name = sys.argv[2] if len(sys.argv) > 2 else "get_stock_quote"
        target_symbol = sys.argv[3] if len(sys.argv) > 3 else "300308"
        print(f"[*] 正在本地直接调试工具: {tool_name} (标的: {target_symbol})")
        if tool_name == "get_stock_quote":
            out = fetch_stock_quote(target_symbol)
        elif tool_name == "get_stock_kline":
            is_compact = True if len(sys.argv) <= 4 or sys.argv[4] != "full" else False
            out = fetch_stock_kline(target_symbol, 750, compact=is_compact)
        elif tool_name == "get_stock_timeline":
            out = fetch_stock_timeline(target_symbol)
        elif tool_name == "get_market_sentiment":
            out = fetch_market_sentiment()
        elif tool_name == "get_limit_up_ladder":
            out = fetch_limit_up_ladder()
        elif tool_name == "get_sector_limit_quality":
            # --test 默认标的是个股代码, 板块工具需独立默认板块名
            out = fetch_sector_limit_quality(sys.argv[3] if len(sys.argv) > 3 else "半导体")
        elif tool_name == "get_index_kline":
            out = fetch_index_kline()
        elif tool_name == "get_market_breadth":
            out = fetch_market_breadth()
        elif tool_name == "get_sector_fund_flow":
            days = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 1
            out = fetch_sector_fund_flow(10 if days > 1 else 20, days)
        elif tool_name == "get_sector_kline":
            # --test 默认标的是个股代码, 板块工具需独立默认板块名
            out = fetch_sector_kline(sys.argv[3] if len(sys.argv) > 3 else "半导体")
        elif tool_name == "get_basket_index":
            default_stocks = ["601318", "601628", "601601", "601366"]  # 保险板块四大成分
            stocks = sys.argv[3].split(",") if len(sys.argv) > 3 and sys.argv[3].strip() else default_stocks
            out = fetch_basket_index(stocks)
        elif tool_name == "get_longhubang_detail":
            out = fetch_longhubang_detail(target_symbol)
        elif tool_name == "get_company_quality":
            out = fetch_company_quality(target_symbol)
        elif tool_name == "get_preopen_context":
            out = fetch_preopen_context()
        elif tool_name == "get_close_review_context":
            out = fetch_close_review_context()
        elif tool_name == "get_rotation_context":
            out = fetch_rotation_context()
        elif tool_name == "get_stock_diagnostic_context":
            # 本地调试必须能复现 full 模式：benchmark / sector 都要透传，否则永远只能拿到 reduced
            out = fetch_stock_diagnostic_context(
                target_symbol,
                sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] else "CSIALL",
                sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] else None,
            )
        else:
            out = {"error": "未知工具"}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        run_stdio_server()
