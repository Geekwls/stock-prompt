"""市场状态、概率、空间与机会函数。"""

import math
import re

from tools.probability_contract import SUM_TOLERANCE, probability_scale
from tools.data_gate import normalize_data_status

from .common import clamp, coerce_percent, require_range, result


REGIME_PRIORS = {
    "S0": {"up": 15.0, "side": 25.0, "down": 60.0},
    "S1": {"up": 40.0, "side": 40.0, "down": 20.0},
    "S2": {"up": 30.0, "side": 50.0, "down": 20.0},
    "S3": {"up": 55.0, "side": 30.0, "down": 15.0},
    "S4": {"up": 60.0, "side": 30.0, "down": 10.0},
    "S5": {"up": 25.0, "side": 45.0, "down": 30.0},
    "S6": {"up": 10.0, "side": 25.0, "down": 65.0},
}

REGIME_ORDER = ("S0", "S1", "S2", "S3", "S4", "S5", "S6")
# 跨大类用于状态机防抖：同类内部切换不触发滞回。
REGIME_GROUPS = {
    "S0": "panic", "S6": "panic",
    "S1": "repair_range", "S2": "repair_range",
    "S3": "trend", "S4": "trend",
    "S5": "distribution",
}

# Regime 量化评分：理想区间为经验值（未校准），仅用于横向比较 S0-S6 匹配度。
REGIME_SCORE_WEIGHTS = {
    "ma5_gap_pct": 0.10,
    "ma20_gap_pct": 0.20,
    "amount_ratio_5d": 0.15,
    "break_rate": 0.20,
    "red_rate": 0.20,
    "limit_down_count": 0.15,
}
REGIME_SCORE_TOLERANCES = {
    "ma5_gap_pct": 2.0,
    "ma20_gap_pct": 2.5,
    "amount_ratio_5d": 0.25,
    "break_rate": 20.0,
    "red_rate": 20.0,
    "limit_down_count": 8.0,
}
REGIME_SCORE_PROFILES = {
    "S0": {"ma5_gap_pct": (-15.0, -1.0), "ma20_gap_pct": (-18.0, -1.5),
           "amount_ratio_5d": (0.2, 0.85), "break_rate": (35.0, 90.0),
           "red_rate": (0.0, 25.0), "limit_down_count": (10.0, 100.0)},
    "S1": {"ma5_gap_pct": (0.0, 2.5), "ma20_gap_pct": (-2.5, 0.5),
           "amount_ratio_5d": (1.0, 1.6), "break_rate": (0.0, 25.0),
           "red_rate": (30.0, 65.0), "limit_down_count": (0.0, 5.0)},
    "S2": {"ma5_gap_pct": (-1.5, 1.5), "ma20_gap_pct": (-2.0, 2.0),
           "amount_ratio_5d": (0.8, 1.2), "break_rate": (15.0, 35.0),
           "red_rate": (40.0, 60.0), "limit_down_count": (0.0, 5.0)},
    "S3": {"ma5_gap_pct": (0.3, 2.8), "ma20_gap_pct": (0.5, 3.0),
           "amount_ratio_5d": (1.2, 1.8), "break_rate": (0.0, 25.0),
           "red_rate": (50.0, 68.0), "limit_down_count": (0.0, 5.0)},
    "S4": {"ma5_gap_pct": (0.8, 5.0), "ma20_gap_pct": (1.5, 8.0),
           "amount_ratio_5d": (1.0, 1.8), "break_rate": (0.0, 20.0),
           "red_rate": (60.0, 90.0), "limit_down_count": (0.0, 3.0)},
    "S5": {"ma5_gap_pct": (-1.0, 2.5), "ma20_gap_pct": (0.0, 6.0),
           "amount_ratio_5d": (1.2, 2.5), "break_rate": (35.0, 80.0),
           "red_rate": (20.0, 55.0), "limit_down_count": (0.0, 10.0)},
    "S6": {"ma5_gap_pct": (-6.0, -0.5), "ma20_gap_pct": (-8.0, -0.5),
           "amount_ratio_5d": (0.9, 1.8), "break_rate": (35.0, 80.0),
           "red_rate": (0.0, 40.0), "limit_down_count": (5.0, 20.0)},
}
REGIME_HYSTERESIS_MARGIN = 15.0
REGIME_SOFT_MIX_MARGIN = 15.0
REGIME_SOFT_MIX_WEIGHTS = (0.7, 0.3)

# 贝叶斯证据簇相关性折扣与 90% 上限解锁参数。
EVIDENCE_CLUSTER_LABELS = ("E1", "E2", "E3", "E4")
BAYES_CORRELATION_LR_THRESHOLD = 1.5
BAYES_CORRELATION_POWER = 0.6
BAYES_E1_E2_EFFECTIVE_CLUSTERS = 1.5

# 9:25 竞价抓取重试与 ⚪ 归因（减少接口未刷新导致的误杀，同时保留缺失即 N/A 纪律）。
AUCTION_REQUIRED_FIELDS = ("index_gap", "leader_gap", "leader_amount_ratio", "nuclear_count")
AUCTION_RETRY_TIMES = ("09:25:05", "09:25:15", "09:25:30")
AUCTION_ABORT_DEADLINE = "09:25:45"
AUCTION_ABORT_REASONS = ("API_TIMEOUT", "FIELD_MISSING", "MARKET_EXTREME")

# 触发器核销权属：竞价强弱在 9:25 竞价窗口终态核销，分时均线/中军承接在收盘复盘终态核销。
TRIGGER_PHASE_OWNERS = {
    "竞价强弱": "auction",
    "分时均线": "close_review",
    "中军承接": "close_review",
}
TRIGGER_RECONCILE_PHASES = ("auction", "close_review")


def _band_match(value, low, high, tolerance):
    """0-1 区间匹配度：落在理想区间得 1，越界按容差线性衰减。"""
    if low <= value <= high:
        return 1.0
    if tolerance <= 0:
        return 0.0
    distance = (low - value) if value < low else (value - high)
    return max(0.0, 1.0 - distance / tolerance)


def _time_key(value):
    """把 HH:MM:SS / ISO 时间戳归一为可比较的 "HH:MM:SS"；无法解析返回 None。"""
    if value is None:
        return None
    match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(value))
    if not match:
        return None
    try:
        hour, minute = int(match.group(1)), int(match.group(2))
        second = int(match.group(3)) if match.group(3) else 0
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return f"{hour:02d}:{minute:02d}:{second:02d}"


SENTIMENT_WEIGHTS = {
    "breadth_score": 0.25,
    "limit_score": 0.20,
    "ladder_score": 0.20,
    "blown_score": 0.20,
    "amount_score": 0.15,
}

# 情绪五项分映射表（唯一确定性口径，报告与台账不得自行发明分档）。
SENTIMENT_SUBSCORE_MAPPING = {
    "breadth_score": "红盘率 up_ratio(%) 直接映射：0→0，50→50，100→100",
    "limit_score": "昨涨停溢价超额 premium(%)：50 + premium×10，-5%→0，0→50，+5%→100",
    "ladder_score": "连板晋级率 promotion(%)：promotion/80×100，≥80% 满分",
    "blown_score": "全市场炸板率 break_rate(%)：100 - break_rate×2，0%→100，≥50%→0",
    "amount_score": "两市成交额较 5 日均量偏离 volume_dev(%)：50 + volume_dev×2.5，-20%→0，0→50，+20%→100",
}


def calculate_sentiment_subscores(
        up_ratio=None, premium=None, promotion=None, break_rate=None, volume_dev=None,
        input_snapshot_id=None):
    """把五项原始指标映射为 0–100 情绪分项（`calculate_market_sentiment_score` 的唯一入口）。

    历史实现只接收五个 0–100 分项，分项怎么算没有任何函数或文档，导致
    `sentiment_total` 不可复现、`report-daily` 的分位校准失去意义。本函数把映射表
    固化为确定性口径；缺失指标返回 None，由调用方决定是否继续（缺失会被
    `calculate_market_sentiment_score` 计入 `scored_weight` 与 `missing`）。

    分档为经验设定、未经历史样本校准，报告不得表述为已验证阈值。
    """
    missing = []
    scores = {}

    if up_ratio is None:
        missing.append("up_ratio")
        scores["breadth_score"] = None
    else:
        scores["breadth_score"] = clamp(coerce_percent("up_ratio", up_ratio))

    if premium is None:
        missing.append("premium")
        scores["limit_score"] = None
    else:
        scores["limit_score"] = clamp(50.0 + coerce_percent("premium", premium, -100.0, 100.0) * 10.0)

    if promotion is None:
        missing.append("promotion")
        scores["ladder_score"] = None
    else:
        scores["ladder_score"] = clamp(coerce_percent("promotion", promotion) / 80.0 * 100.0)

    if break_rate is None:
        missing.append("break_rate")
        scores["blown_score"] = None
    else:
        scores["blown_score"] = clamp(100.0 - coerce_percent("break_rate", break_rate) * 2.0)

    if volume_dev is None:
        missing.append("volume_dev")
        scores["amount_score"] = None
    else:
        # 量能偏离是相对均量的百分比，数学上可超过 +100%（成交额大于均量两倍），
        # 不得把 +100% 当取值上界抛错；得分在本行 clamp 到 0–100 饱和。
        deviation = coerce_percent("volume_dev", volume_dev, -100.0, float("inf"))
        scores["amount_score"] = clamp(50.0 + deviation * 2.5)

    available = {name: value for name, value in scores.items() if value is not None}
    scored_weight = round(sum(SENTIMENT_WEIGHTS[name] for name in available) * 100, 2)
    value = {
        name: (round(item, 4) if isinstance(item, float) else item)
        for name, item in scores.items()
    }
    value["scored_weight"] = scored_weight
    value["mapping"] = dict(SENTIMENT_SUBSCORE_MAPPING)
    value["calibration_status"] = "uncalibrated"
    if not available:
        return result("N/A", "sentiment-subscores-v1", input_snapshot_id, missing, "unavailable")
    return result(
        value, "sentiment-subscores-v1", input_snapshot_id, missing,
        scored_weight=scored_weight, calibration_status="uncalibrated",
    )


def calculate_volume_deviation(current_turnover=None, previous_turnovers=None, window=5,
                               input_snapshot_id=None):
    """量能偏离：当日两市成交额相对前 N 个交易日均量的偏离百分比。

    输入单位必须一致（亿元或元皆可，只做比率）。`previous_turnovers` 允许短于 `window`，
    但至少需要 3 个有效样本，否则返回 `N/A`（小样本均量不足以定调放量/缩量）。
    """
    if current_turnover is None:
        return result("N/A", "volume-deviation-v1", input_snapshot_id, ["current_turnover"], "unavailable")
    try:
        current = float(current_turnover)
    except (TypeError, ValueError):
        return result("N/A", "volume-deviation-v1", input_snapshot_id, ["numeric_current_turnover"], "unavailable")
    if current <= 0:
        return result("N/A", "volume-deviation-v1", input_snapshot_id, ["current_turnover>0"], "unavailable")
    values = []
    for item in previous_turnovers or []:
        if item is None or isinstance(item, bool):
            continue
        try:
            number = float(item)
        except (TypeError, ValueError):
            continue
        if number > 0:
            values.append(number)
    values = values[-window:]
    missing = []
    if len(values) < 3:
        missing.append("previous_turnovers>=3")
    if missing:
        return result("N/A", "volume-deviation-v1", input_snapshot_id, missing, "unavailable",
                      samples=len(values))
    average = sum(values) / len(values)
    deviation = (current - average) / average * 100.0
    return result(round(deviation, 4), "volume-deviation-v1", input_snapshot_id,
                  current=round(current, 4), average=round(average, 4), samples=len(values),
                  basis="volume_dev = (当日成交额 - 前 N 日均量) / 前 N 日均量 × 100")


def calculate_promotion_rate(today_ladder=None, previous_ladder=None, input_snapshot_id=None):
    """连板晋级率的计数近似：Σ今日(n+1 板) / Σ昨日(n 板)，n ≥ 1。

    这是**计数口径近似**（不是逐只跟踪昨日涨停股），用于在只有天梯分布时给出可复算的
    晋级率；报告必须标注 `basis=count_proxy`，不得表述为逐股晋级率。

    兼容 MCP 的 `[{"height": "N 连板", "count": n}]` 与 `{层级: 家数}` 两种形状。
    """
    from .sector import normalize_ladder_distribution

    if today_ladder is None or previous_ladder is None:
        return result("N/A", "promotion-rate-v1", input_snapshot_id,
                      [name for name, value in (("today_ladder", today_ladder),
                                                 ("previous_ladder", previous_ladder)) if value is None],
                      "unavailable")
    try:
        today = normalize_ladder_distribution(today_ladder)
        previous = normalize_ladder_distribution(previous_ladder)
    except (TypeError, ValueError) as exc:
        return result("N/A", "promotion-rate-v1", input_snapshot_id, ["ladder_shape"], "unavailable",
                      detail=str(exc))

    promoted = sum(count for level, count in today.items() if level >= 2)
    base = sum(count for level, count in previous.items() if level >= 1)
    if base <= 0:
        return result("N/A", "promotion-rate-v1", input_snapshot_id, ["previous_ladder>0"], "unavailable",
                      promoted=promoted)
    rate = promoted / base * 100.0
    return result(round(rate, 4), "promotion-rate-v1", input_snapshot_id,
                  promoted=promoted, base=base, basis="count_proxy",
                  basis_note="Σ今日(n+1 板)/Σ昨日(n 板) 的计数近似，非逐只跟踪昨日涨停股",
                  per_level={level: {"previous": previous.get(level, 0), "today": today.get(level + 1, 0)}
                             for level in sorted(previous) if level >= 1})


def calculate_market_sentiment_score(
        breadth_score=None, limit_score=None, ladder_score=None, blown_score=None,
        amount_score=None, shrinking_rise=False, amount_ratio=None,
        breadth_ratio=None, volume_dev=None, up_ratio=None, coverage=None, input_snapshot_id=None,
        divergence_penalty=None, divergence_cap=None):
    """计算收盘五项情绪分：有效权重归一化 -> 撕裂扣分 -> 统一封顶 60。

    二八撕裂接线：`divergence_penalty` / `divergence_cap` 为**必填**，必须把
    `calculate_market_divergence_index` 的 `score_penalty` / `cap_applied` 原样透传。
    历史实现默认 0/False，漏传时静默输出未扣分的原始加权分（口径造假），现已移除：
    缺任一项即返回 `N/A`。

    有效权重归一化：缺失分项时按可得权重合计归一化（`score = Σ分项×权重 / 可得权重`），
    并非把缺失项当 0 分直接累加；返回 `normalized_from_weight`（如 0.80）与
    `scored_weight` 百分比，便于台账区分 80% 权重日与 100% 权重日。

    惩罚顺序固定为「分项合计 → 撕裂扣分 → 统一封顶 min(当前分, 60)」：
    缩量上涨与二八撕裂任一触发时只在扣分后统一封顶一次，避免「先封顶再扣 20」
    把存量防守日过度压到 40 分。
    `coverage` 接受数值或百分比字符串（如 "85%"），便于直接透传 Handoff/Artifact 字段。
    """
    # 先做取值域校验（越界必须显式报错），再做必填校验。
    require_range("divergence_penalty", divergence_penalty, 0, 20)
    missing_divergence = [
        name for name, value in (("divergence_penalty", divergence_penalty), ("divergence_cap", divergence_cap))
        if value is None
    ]
    if missing_divergence:
        return result("N/A", "market-sentiment-v2", input_snapshot_id, missing_divergence, "unavailable")
    weights = dict(SENTIMENT_WEIGHTS)
    values = {
        "breadth_score": breadth_score,
        "limit_score": limit_score,
        "ladder_score": ladder_score,
        "blown_score": blown_score,
        "amount_score": amount_score,
    }
    missing = [name for name, value in values.items() if value is None]
    available = {name: value for name, value in values.items() if value is not None}
    if not available:
        return result("N/A", "market-sentiment-v2", input_snapshot_id, missing, "unavailable")
    for name, value in available.items():
        require_range(name, value)
    scored_weight = sum(weights[name] for name in available)
    effective_coverage = scored_weight * 100
    coverage = coerce_percent("coverage", coverage)
    if coverage is not None:
        effective_coverage = min(effective_coverage, coverage)
    if effective_coverage < 70:
        return result("N/A", "market-sentiment-v2", input_snapshot_id,
                      missing + ["coverage>=70"], "unavailable",
                      scored_weight=round(scored_weight * 100, 2),
                      normalized_from_weight=round(scored_weight, 4),
                      coverage=round(effective_coverage, 2))
    raw_score = sum(float(value) * weights[name] for name, value in available.items()) / scored_weight
    shrinking_rise = bool(shrinking_rise) or (
        amount_ratio is not None and float(amount_ratio) < 1
        and breadth_ratio is not None and float(breadth_ratio) > 50
    ) or (
        volume_dev is not None and float(volume_dev) < 0
        and up_ratio is not None and float(up_ratio) > 50
    )
    shrinking_cap_applied = shrinking_rise and raw_score > 60
    penalty_applied = float(divergence_penalty)
    score = clamp(raw_score - penalty_applied)
    divergence_cap_applied = bool(divergence_cap)
    unified_cap_applied = bool(shrinking_cap_applied or divergence_cap_applied)
    if unified_cap_applied:
        score = min(score, 60.0)
    return result(
        round(score, 4), "market-sentiment-v2", input_snapshot_id, missing,
        scored_weight=round(scored_weight * 100, 2),
        normalized_from_weight=round(scored_weight, 4),
        coverage=round(effective_coverage, 2),
        shrinking_rise=shrinking_rise,
        cap_applied=shrinking_cap_applied,
        shrinking_cap_applied=shrinking_cap_applied,
        divergence_penalty_applied=penalty_applied,
        divergence_cap_applied=divergence_cap_applied,
        unified_cap_applied=unified_cap_applied,
        pre_cap_score=round(score if not unified_cap_applied else clamp(raw_score - penalty_applied), 4),
        penalty_order="divergence_penalty_then_unified_cap",
    )


def calculate_atr_state(close, previous_close, atr14, input_snapshot_id=None):
    if atr14 is None or atr14 <= 0:
        return result("N/A", "atr-state-v1", input_snapshot_id, ["atr14"], "unavailable", z_atr=None)
    # 阈值属于十进制业务口径，先抑制二进制浮点在 ±0.3 边界的噪声。
    z_atr = round((float(close) - float(previous_close)) / float(atr14), 12)
    five_state = "strong_up" if z_atr > 0.8 else "up" if z_atr >= 0.3 else "side" if z_atr > -0.3 else "down" if z_atr >= -0.8 else "strong_down"
    three_state = "up" if z_atr >= 0.3 else "down" if z_atr <= -0.3 else "side"
    return result(three_state, "atr-state-v1", input_snapshot_id, z_atr=round(z_atr, 6), five_state=five_state)


def calculate_market_regime(features, input_snapshot_id=None):
    """按明确事实标志判定 Regime；不从单一情绪分猜趋势阶段。"""
    priority = (
        ("retreat", "S6"), ("panic", "S0"), ("distribution", "S5"),
        ("trend_continuation", "S4"), ("breakout", "S3"), ("recovery", "S1"),
    )
    for flag, regime in priority:
        if features.get(flag) is True:
            return result(regime, "market-regime-rules-v1", input_snapshot_id, matched_rule=flag, prior=REGIME_PRIORS[regime])
    required = ("volume_flat", "breadth_balanced", "rapid_rotation")
    if all(features.get(name) is True for name in required):
        return result("S2", "market-regime-rules-v1", input_snapshot_id, matched_rule="range_rotation", prior=REGIME_PRIORS["S2"])
    expected = [flag for flag, _ in priority] + list(required)
    missing = [name for name in expected if name not in features]
    if not missing:
        missing = ["decisive_regime_evidence"]
    return result("N/A", "market-regime-rules-v1", input_snapshot_id, missing, "unavailable")


def _extract_regime_feature_inputs(preopen_context):
    """从 get_preopen_context 信封/主体提取 T-1 Regime 量化输入；只读取已有字段，不补造。"""
    raw = {}
    if not isinstance(preopen_context, dict):
        return raw
    ctx = preopen_context
    for key in ("payload", "value"):
        if isinstance(ctx.get(key), dict):
            ctx = ctx[key]
            break

    indices = ctx.get("indices")
    index_block = None
    if isinstance(indices, dict):
        if isinstance(indices.get("SHCI"), dict):
            index_block = indices["SHCI"]
        else:
            index_block = next((item for item in indices.values() if isinstance(item, dict)), None)
    if isinstance(index_block, dict):
        close = index_block.get("latest_close")
        days = index_block.get("days")
        if close is None and isinstance(days, list) and days and isinstance(days[-1], dict):
            close = days[-1].get("close")
        raw["close"] = close
        raw["ma5"] = index_block.get("ma5")
        raw["ma20"] = index_block.get("ma20")

    sentiment = ctx.get("sentiment")
    if isinstance(sentiment, dict):
        raw["break_rate"] = sentiment.get("exact_break_rate")
        if raw["break_rate"] is None:
            raw["break_rate"] = sentiment.get("blown_ratio")
        extreme = sentiment.get("extreme_loss_inputs")
        limit_down = None
        if isinstance(extreme, dict):
            limit_down = extreme.get("limit_down_count")
        if limit_down is None:
            limit_down = sentiment.get("dt_count")
        if limit_down is None:
            limit_down = sentiment.get("limit_down_count")
        raw["limit_down_count"] = limit_down

    breadth = ctx.get("breadth")
    if isinstance(breadth, dict):
        snapshot = breadth.get("latest_exact_snapshot")
        red_rate = None
        if isinstance(snapshot, dict):
            red_rate = snapshot.get("red_rate")
            if red_rate is None:
                try:
                    up = float(snapshot.get("up_count"))
                    down = float(snapshot.get("down_count"))
                    flat = float(snapshot.get("flat_count") or 0)
                    total = up + down + flat
                    if total > 0:
                        red_rate = up / total * 100.0
                except (TypeError, ValueError):
                    red_rate = None
        if red_rate is None:
            window = breadth.get("days_window")
            if isinstance(window, list) and window and isinstance(window[-1], dict):
                red_rate = window[-1].get("red_rate")
        raw["red_rate"] = red_rate

    volume = ctx.get("volume")
    if isinstance(volume, dict):
        raw["amount_ratio_5d"] = volume.get("ratio_5d")
        if raw["amount_ratio_5d"] is None:
            raw["amount_ratio_5d"] = volume.get("amount_ratio_5d")
    for key in ("amount_ratio_5d", "turnover_ratio_5d", "volume_ratio_5d"):
        if raw.get("amount_ratio_5d") is None and ctx.get(key) is not None:
            raw["amount_ratio_5d"] = ctx.get(key)
    return {key: value for key, value in raw.items() if value is not None}


def classify_market_regime(
    preopen_context=None,
    previous_regime=None,
    close=None,
    ma5=None,
    ma20=None,
    amount_ratio_5d=None,
    break_rate=None,
    red_rate=None,
    limit_down_count=None,
    features=None,
    hysteresis_margin=None,
    mix_margin=None,
    input_snapshot_id=None,
    **aliases,
):
    """用 get_preopen_context 的 T-1 客观指标给 S0-S6 打分并输出平滑后的先验。

    五类核心输入（缺任一即 `N/A`，不猜默认值）：
    - 指数收盘相对 MA5 / MA20 的位置（由 `close`、`ma5`、`ma20` 计算）；
    - 两市量能相对前 5 日均量的比值 `amount_ratio_5d`；
    - T-1 全市场真实炸板率 `break_rate`；
    - T-1 市场广度红盘率 `red_rate`；
    - T-1 跌停家数 `limit_down_count`。

    平滑规则：
    - 跨大类跳变且 top1/top2 匹配分差小于阈值时，维持昨日 Regime（滞回），
      输出 `regime_transition_warning`；
    - 非滞回情况下 top1/top2 分差小于阈值时，按 0.7/0.3 混合两者先验，
      再送入 `calculate_bayesian_posterior`；
    - 评分区间与容差为未校准经验值，只用于横向比较，不构成收益承诺。
    """
    formula_version = "market-regime-quant-v1"
    feature_aliases = {
        "index_close": "close", "latest_close": "close", "close": "close",
        "ma5": "ma5", "ma20": "ma20",
        "amount_ratio_5d": "amount_ratio_5d", "volume_ratio": "amount_ratio_5d",
        "volume_ratio_5d": "amount_ratio_5d", "turnover_ratio": "amount_ratio_5d",
        "turnover_ratio_5d": "amount_ratio_5d", "amount_ratio": "amount_ratio_5d",
        "break_rate": "break_rate", "exact_break_rate": "break_rate",
        "red_rate": "red_rate", "up_ratio": "red_rate",
        "limit_down_count": "limit_down_count", "dt_count": "limit_down_count",
        "limit_down": "limit_down_count",
    }
    if preopen_context is None:
        for context_key in ("context", "preopen_context_result"):
            if isinstance(aliases.get(context_key), dict):
                preopen_context = aliases[context_key]
                break
    values = _extract_regime_feature_inputs(preopen_context)
    if isinstance(features, dict):
        if previous_regime is None and features.get("previous_regime") is not None:
            previous_regime = features.get("previous_regime")
        for key, value in features.items():
            target = feature_aliases.get(key)
            if target and value is not None:
                values[target] = value
    for key, value in {
        "close": close, "ma5": ma5, "ma20": ma20,
        "amount_ratio_5d": amount_ratio_5d, "break_rate": break_rate,
        "red_rate": red_rate, "limit_down_count": limit_down_count,
    }.items():
        if value is not None:
            values[key] = value
    for key, value in aliases.items():
        if key in ("yesterday_regime", "prior_regime") and previous_regime is None:
            previous_regime = value
            continue
        target = feature_aliases.get(key)
        if target and value is not None:
            values[target] = value

    required = ("close", "ma5", "ma20", "amount_ratio_5d", "break_rate", "red_rate", "limit_down_count")
    missing = [name for name in required if values.get(name) is None]
    if missing:
        return result("N/A", formula_version, input_snapshot_id, missing, "unavailable")

    try:
        close_v = float(values["close"])
        ma5_v = float(values["ma5"])
        ma20_v = float(values["ma20"])
        amount_ratio = float(values["amount_ratio_5d"])
        break_v = coerce_percent("break_rate", values["break_rate"])
        red_v = coerce_percent("red_rate", values["red_rate"])
        limit_down_v = float(values["limit_down_count"])
    except (TypeError, ValueError) as exc:
        return result("N/A", formula_version, input_snapshot_id,
                      ["numeric_regime_inputs"], "unavailable", detail=str(exc))
    if close_v <= 0 or ma5_v <= 0 or ma20_v <= 0 or amount_ratio < 0 or limit_down_v < 0:
        return result("N/A", formula_version, input_snapshot_id,
                      ["regime_input_range"], "unavailable")

    previous = None
    if previous_regime is not None:
        previous = str(previous_regime).strip().upper()
        if previous not in REGIME_PRIORS:
            return result("N/A", formula_version, input_snapshot_id,
                          ["previous_regime"], "unavailable")

    features_value = {
        "ma5_gap_pct": round((close_v - ma5_v) / ma5_v * 100.0, 4),
        "ma20_gap_pct": round((close_v - ma20_v) / ma20_v * 100.0, 4),
        "amount_ratio_5d": round(amount_ratio, 4),
        "break_rate": round(break_v, 4),
        "red_rate": round(red_v, 4),
        "limit_down_count": round(limit_down_v, 4),
    }

    scores = {}
    for regime in REGIME_ORDER:
        profile = REGIME_SCORE_PROFILES[regime]
        total = 0.0
        for feature, weight in REGIME_SCORE_WEIGHTS.items():
            low, high = profile[feature]
            total += weight * _band_match(
                features_value[feature], low, high, REGIME_SCORE_TOLERANCES[feature]
            )
        scores[regime] = round(total * 100.0, 2)

    ranked = sorted(REGIME_ORDER, key=lambda name: (-scores[name], REGIME_ORDER.index(name)))
    raw_regime, second_regime = ranked[0], ranked[1]
    margin = round(scores[raw_regime] - scores[second_regime], 2)
    hysteresis_threshold = REGIME_HYSTERESIS_MARGIN if hysteresis_margin is None else max(0.0, float(hysteresis_margin))
    mix_threshold = REGIME_SOFT_MIX_MARGIN if mix_margin is None else max(0.0, float(mix_margin))
    cross_group = bool(
        previous is not None
        and raw_regime != previous
        and REGIME_GROUPS.get(raw_regime) != REGIME_GROUPS.get(previous)
    )
    hysteresis_applied = bool(cross_group and margin < hysteresis_threshold)
    transition_warning = None
    if hysteresis_applied:
        final_regime = previous
        transition_warning = (
            f"raw_regime={raw_regime} 与昨日 Regime={previous} 跨大类跳变，"
            f"但匹配分差 {margin} < {hysteresis_threshold}，暂维持 {previous}，需次日复核"
        )
    else:
        final_regime = raw_regime

    states = ("up", "side", "down")
    if hysteresis_applied:
        prior_basis = "hysteresis_hold"
        mix_weights = {final_regime: 1.0}
        prior = {state: float(REGIME_PRIORS[final_regime][state]) for state in states}
    elif margin < mix_threshold:
        prior_basis = "soft_mix"
        mix_weights = {
            raw_regime: REGIME_SOFT_MIX_WEIGHTS[0],
            second_regime: REGIME_SOFT_MIX_WEIGHTS[1],
        }
        prior = {
            state: round(
                REGIME_PRIORS[raw_regime][state] * REGIME_SOFT_MIX_WEIGHTS[0]
                + REGIME_PRIORS[second_regime][state] * REGIME_SOFT_MIX_WEIGHTS[1],
                4,
            )
            for state in states
        }
        prior["side"] = round(100.0 - prior["up"] - prior["down"], 4)
    else:
        prior_basis = "single_regime"
        mix_weights = {raw_regime: 1.0}
        prior = {state: float(REGIME_PRIORS[raw_regime][state]) for state in states}

    value = {
        "regime": final_regime,
        "final_regime": final_regime,
        "raw_regime": raw_regime,
        "previous_regime": previous,
        "regime_scores": scores,
        "score_margin": margin,
        "top_two": [raw_regime, second_regime],
        "cross_group_transition": cross_group,
        "hysteresis_applied": hysteresis_applied,
        "regime_transition_warning": transition_warning,
        "prior": prior,
        "mixed_prior": dict(prior),
        "prior_basis": prior_basis,
        "mix_weights": mix_weights,
        "soft_mix_applied": prior_basis == "soft_mix",
        "inputs": features_value,
        "thresholds": {
            "hysteresis_margin": hysteresis_threshold,
            "mix_margin": mix_threshold,
            "soft_mix_weights": list(REGIME_SOFT_MIX_WEIGHTS),
        },
        "score_rule": "REGIME_SCORE_PROFILES 未校准经验区间；仅作 S0-S6 横向比较",
    }
    return result(value, formula_version, input_snapshot_id)


def calculate_bayesian_posterior(prior, likelihoods, input_snapshot_id=None, strong_aligned_clusters=0):
    """三态先验 -> 证据簇似然更新 -> 归一化后验（v3）。

    证据簇可在每个 likelihood 对象内用 `"cluster": "E1"|"E2"|"E3"|"E4"` 标注：
    - E1（全球科技偏好）与 E2（宏观流动性）方向一致且同为主导态强信号
      （主导态似然比均 > 1.5）时，对较弱一簇的三态似然比做 `lr ** 0.6` 幂次衰减，
      降低同源宏观因子被重复计算导致的过度自信；
    - 90% 单状态上限必须同时满足：方向一致的独立证据簇有效数 >= 3，且包含 E4
      （A股内生量价）；E1 与 E2 同向时两者合计只计 1.5 个独立簇。
    - 未标注 `cluster` 的似然仍可参与更新，但无法核验 E4，不能解锁 90% 上限；
      历史 `strong_aligned_clusters` 参数只为兼容保留，不再单独触发 90% 上限。
    """
    states = ("up", "side", "down")
    if any(state not in prior for state in states):
        return result("N/A", "bayesian-posterior-v3", input_snapshot_id, ["prior"], "unavailable")
    scale, prior_error = probability_scale([prior[state] for state in states])
    if prior_error:
        return result(
            "N/A", "bayesian-posterior-v3", input_snapshot_id,
            ["prior_distribution"], "unavailable", reason=prior_error,
        )
    try:
        raw = {state: float(prior[state]) * (100.0 if scale == 1.0 else 1.0) for state in states}
    except (TypeError, ValueError):
        return result("N/A", "bayesian-posterior-v3", input_snapshot_id, ["numeric_prior"], "unavailable")
    parsed = []
    for likelihood in likelihoods:
        if any(state not in likelihood for state in states):
            return result("N/A", "bayesian-posterior-v3", input_snapshot_id, ["likelihood"], "unavailable")
        try:
            factors = {state: float(likelihood[state]) for state in states}
        except (TypeError, ValueError):
            return result("N/A", "bayesian-posterior-v3", input_snapshot_id, ["numeric_likelihood"], "unavailable")
        if any(value < 0 for value in factors.values()):
            return result("N/A", "bayesian-posterior-v3", input_snapshot_id, ["nonnegative_likelihood"], "unavailable")
        cluster = (
            likelihood.get("cluster")
            or likelihood.get("evidence_cluster")
            or likelihood.get("id")
        )
        cluster = str(cluster).strip().upper() if isinstance(cluster, str) and cluster.strip() else None
        if cluster not in EVIDENCE_CLUSTER_LABELS:
            cluster = None
        parsed.append({"cluster": cluster, "factors": factors})

    cluster_factors = {}
    for item in parsed:
        label = item["cluster"]
        if label and label not in cluster_factors:
            cluster_factors[label] = item["factors"]

    correlation_discount = None
    if "E1" in cluster_factors and "E2" in cluster_factors:
        e1, e2 = cluster_factors["E1"], cluster_factors["E2"]
        e1_direction = max(states, key=lambda state: e1[state])
        e2_direction = max(states, key=lambda state: e2[state])
        e1_max, e2_max = max(e1.values()), max(e2.values())
        if (
            e1_direction == e2_direction
            and e1_max > BAYES_CORRELATION_LR_THRESHOLD
            and e2_max > BAYES_CORRELATION_LR_THRESHOLD
        ):
            weaker_label = "E2" if e2_max <= e1_max else "E1"
            weaker = cluster_factors[weaker_label]
            before = {state: round(weaker[state], 6) for state in states}
            for state in states:
                weaker[state] = weaker[state] ** BAYES_CORRELATION_POWER
            correlation_discount = {
                "applied": True,
                "aligned_direction": e1_direction,
                "weaker_cluster": weaker_label,
                "power": BAYES_CORRELATION_POWER,
                "lr_threshold": BAYES_CORRELATION_LR_THRESHOLD,
                "before": before,
                "after": {state: round(weaker[state], 6) for state in states},
            }

    for item in parsed:
        for state in states:
            raw[state] *= item["factors"][state]
    total = sum(raw.values())
    if total <= 0:
        return result("N/A", "bayesian-posterior-v3", input_snapshot_id, ["positive_likelihood"], "unavailable")
    posterior = {state: 100.0 * raw[state] / total for state in states}
    leader = max(states, key=posterior.get)

    aligned_clusters = []
    for label in EVIDENCE_CLUSTER_LABELS:
        factors = cluster_factors.get(label)
        if not factors:
            continue
        dominant = max(states, key=lambda state: factors[state])
        if dominant == leader and max(factors.values()) > 1.0:
            aligned_clusters.append(label)
    e1_aligned = "E1" in aligned_clusters
    e2_aligned = "E2" in aligned_clusters
    if e1_aligned and e2_aligned:
        effective_clusters = BAYES_E1_E2_EFFECTIVE_CLUSTERS
    else:
        effective_clusters = (1.0 if e1_aligned else 0.0) + (1.0 if e2_aligned else 0.0)
    if "E3" in aligned_clusters:
        effective_clusters += 1.0
    if "E4" in aligned_clusters:
        effective_clusters += 1.0
    e4_aligned = "E4" in aligned_clusters
    cap = 90.0 if (e4_aligned and effective_clusters >= 3.0) else 80.0
    if posterior[leader] > cap:
        overflow = posterior[leader] - cap
        others = [state for state in states if state != leader]
        other_total = sum(posterior[state] for state in others)
        posterior[leader] = cap
        for state in others:
            posterior[state] += overflow * (posterior[state] / other_total if other_total else 0.5)
    rounded = {state: round(posterior[state], 4) for state in states}
    rounded["side"] = round(100.0 - rounded["up"] - rounded["down"], 4)
    return result(
        rounded, "bayesian-posterior-v3", input_snapshot_id,
        cap=cap,
        aligned_clusters=aligned_clusters,
        effective_aligned_clusters=effective_clusters,
        strong_aligned_clusters=effective_clusters,
        e4_aligned=e4_aligned,
        correlation_discount=correlation_discount,
        correlation_discount_applied=bool(correlation_discount),
        legacy_strong_aligned_clusters=strong_aligned_clusters,
        cap_rule="方向一致的独立簇有效数>=3 且含 E4；E1/E2 同向时合计计 1.5 个簇",
    )


def calculate_opportunity_score(probabilities=None, space_up=None, space_down=None, mainline_quality=None,
                                capital_continuity=None, crowding=None, coverage=None,
                                mode="preopen", divergence_penalty=0.0, brake_flags=0,
                                input_snapshot_id=None, p_up=None, p_side=None, p_down=None,
                                sentiment_score=None, exhaustion_level=None):
    """趋势机会分；`exhaustion_level == "high"` 时按 0.75 折减并封顶 60。"""
    formula_version = f"opportunity-{mode}-v3"
    if exhaustion_level is not None:
        exhaustion_level = str(exhaustion_level).strip().lower()
        if exhaustion_level not in ("high", "medium", "low"):
            return result("N/A", formula_version, input_snapshot_id,
                          ["exhaustion_level"], "unavailable")
    if probabilities is None and any(value is not None for value in (p_up, p_side, p_down)):
        probabilities = {"up": p_up, "side": p_side, "down": p_down}
    if mode == "close" and probabilities is None:
        probabilities = sentiment_score
    coverage = coerce_percent("coverage", coverage)
    if coverage is None:
        return result("N/A", formula_version, input_snapshot_id, ["coverage"], "unavailable")
    if coverage < 70:
        return result("N/A", formula_version, input_snapshot_id, ["coverage>=70"], "unavailable", coverage=coverage)
    if mode == "close":
        values = {"sentiment": probabilities, "resonance": mainline_quality, "continuity": capital_continuity}
        missing = [name for name, value in values.items() if value is None]
        if missing:
            return result("N/A", formula_version, input_snapshot_id, missing, "unavailable")
        for name, value in values.items():
            require_range(name, value)
        require_range("divergence_penalty", divergence_penalty, 0, 20)
        score = clamp(0.3 * probabilities + 0.4 * mainline_quality + 0.3 * capital_continuity - divergence_penalty)
        if brake_flags >= 4:
            score = min(score, 35.0)
        pre_exhaustion = score
        if exhaustion_level == "high":
            score = min(score * 0.75, 60.0)
        return result(
            round(score, 4), formula_version, input_snapshot_id,
            brake_applied=brake_flags >= 4,
            exhaustion_level=exhaustion_level,
            exhaustion_penalty_applied=exhaustion_level == "high",
            pre_exhaustion_score=round(pre_exhaustion, 4),
        )

    components = {}
    if isinstance(probabilities, dict):
        for state in ("up", "side", "down"):
            if probabilities.get(state) is not None:
                require_range(f"probabilities.{state}", probabilities[state])
        up = probabilities.get("up")
        side = probabilities.get("side")
        down = probabilities.get("down")
        non_null = [v for v in (up, side, down) if v is not None]
        if len(non_null) == 2:
            val1, val2 = float(non_null[0]), float(non_null[1])
            if val1 + val2 > 100.0 + SUM_TOLERANCE:
                raise ValueError("三态概率合计必须为 100")
            if down is None and up is not None and side is not None:
                probabilities = dict(probabilities)
                probabilities["down"] = round(100.0 - float(up) - float(side), 4)
            elif side is None and up is not None and down is not None:
                probabilities = dict(probabilities)
                probabilities["side"] = round(100.0 - float(up) - float(down), 4)
            elif up is None and side is not None and down is not None:
                probabilities = dict(probabilities)
                probabilities["up"] = round(100.0 - float(side) - float(down), 4)
        elif len(non_null) == 3:
            if abs(sum(float(v) for v in (up, side, down)) - 100.0) > SUM_TOLERANCE:
                raise ValueError("三态概率合计必须为 100")

    if isinstance(probabilities, dict) and all(probabilities.get(key) is not None for key in ("up", "side", "down")):
        for state in ("up", "side", "down"):
            require_range(f"probabilities.{state}", probabilities[state])
        if abs(sum(probabilities[state] for state in ("up", "side", "down")) - 100.0) > SUM_TOLERANCE:
            raise ValueError("三态概率合计必须为 100")
        components["direction"] = (clamp((probabilities["up"] + 0.5 * probabilities["side"]) / 100, 0, 1), 0.30)
    if (space_up is not None and space_up < 0) or (space_down is not None and space_down < 0):
        raise ValueError("space_up 与 space_down 必须为非负距离")
    if space_up is not None and space_down is not None and space_up >= 0 and space_down >= 0 and space_up + space_down > 0:
        components["space"] = (space_up / (space_up + space_down), 0.20)
    for name, value, weight in (
        ("quality", mainline_quality, 0.25), ("continuity", capital_continuity, 0.25),
    ):
        if value is not None:
            require_range(name, value)
            components[name] = (value / 100.0, weight)
    if crowding is not None:
        require_range("crowding", crowding)
        components["crowding"] = (1.0 - 0.5 * crowding / 100.0, 0.0)
    missing = [name for name in ("direction", "space", "quality", "continuity", "crowding") if name not in components]
    weighted = [(value, weight) for name, (value, weight) in components.items() if name != "crowding"]
    weight_sum = sum(weight for _, weight in weighted)
    if not weighted or weight_sum <= 0:
        return result("N/A", formula_version, input_snapshot_id, missing, "unavailable")
    product = math.prod(max(value, 0.0) ** (weight / weight_sum) for value, weight in weighted)
    product *= components.get("crowding", (1.0, 0.0))[0]
    score = 100.0 * product
    pre_exhaustion = score
    if exhaustion_level == "high":
        # 高透支（利好出尽/潜伏盘兑现）对趋势机会分施加折减，并封顶在 60。
        score = min(score * 0.75, 60.0)
    return result(
        round(score, 4), formula_version, input_snapshot_id, missing,
        factors=sorted(components),
        exhaustion_level=exhaustion_level,
        exhaustion_penalty_applied=exhaustion_level == "high",
        pre_exhaustion_score=round(pre_exhaustion, 4),
    )


def calculate_price_range(price=None, atr14=None, regular_multiplier=0.8, extreme_multiplier=1.5,
                          input_snapshot_id=None, current_price=None, ma5=None, ma20=None,
                          high=None, low=None, previous_close=None, intraday_atr14=None):
    """日线 R1/S1/R2/S2 与 Pivot。

    Pivot 唯一口径：优先 (high + low + close) / 3；缺 high/low 时用 previous_close；
    两者都缺失则 pivot="N/A" 且 missing 含 "pivot_ohlc"，禁止模型心算。
    close 取 price / current_price，仅用于 R/S 数值锚点与典型价，ma5/ma20 不再作为 Pivot 依据。
    传入 intraday_atr14 时额外输出 intraday_r2 / intraday_s2，专供 9:35 前日内熔断；
    日线 s2 不得当作日内阈值使用。
    """
    if price is None:
        price = current_price
    if price is None:
        return result("N/A", "price-range-atr-v1", input_snapshot_id, ["price"], "unavailable")
    if atr14 is None or atr14 <= 0:
        return result("N/A", "price-range-atr-v1", input_snapshot_id, ["atr14"], "unavailable")
    price, atr14 = float(price), float(atr14)

    pivot = None
    pivot_basis = None
    if high is not None and low is not None:
        try:
            pivot = (float(high) + float(low) + price) / 3.0
            pivot_basis = "ohlc_typical_price"
        except (TypeError, ValueError):
            pivot_basis = None
    if pivot is None and previous_close is not None:
        try:
            pivot = float(previous_close)
            pivot_basis = "previous_close"
        except (TypeError, ValueError):
            pivot_basis = None
    missing = []
    if pivot is None:
        pivot = "N/A"
        pivot_basis = "unavailable"
        missing.append("pivot_ohlc")

    value = {
        "r1": round(price + regular_multiplier * atr14, 6),
        "s1": round(price - regular_multiplier * atr14, 6),
        "r2": round(price + extreme_multiplier * atr14, 6),
        "s2": round(price - extreme_multiplier * atr14, 6),
        "pivot": round(pivot, 6) if isinstance(pivot, float) else pivot,
        "pivot_basis": pivot_basis,
    }
    if intraday_atr14 is not None:
        if intraday_atr14 <= 0:
            return result("N/A", "price-range-atr-v1", input_snapshot_id,
                          missing + ["intraday_atr14"], "unavailable")
        intraday_atr = float(intraday_atr14)
        value["intraday_r2"] = round(price + extreme_multiplier * intraday_atr, 6)
        value["intraday_s2"] = round(price - extreme_multiplier * intraday_atr, 6)
    return result(value, "price-range-atr-v1", input_snapshot_id, missing)


def calculate_auction_traffic_light(
    index_gap=None,
    index_amount_ratio=None,
    leader_gap=None,
    leader_amount_ratio=None,
    nuclear_count=None,
    limit_up_seal_ratio=None,
    input_snapshot_id=None,
    exhaustion_level=None,
):
    """
    9:25 集合竞价极速红绿灯与剧本匹配纯函数。
    规则遵循 A 股开盘竞价实战盘口：
    - 红灯 (red) / 剧本 C (核按钮退潮):
      * 昨日连板核按钮 (nuclear_count >= 2) 或核心龙头惨遭重挫 (nuclear_count >= 1 且 leader_gap <= -5.0)；
      * 或指数大幅低开重挫 (index_gap <= -1.0)。
    - 绿灯 (green) / 剧本 A (超预期强攻):
      * 无核按钮 (nuclear_count == 0)；
      * 且龙头超预期抢筹 (leader_gap >= 3.0 或 limit_up_seal_ratio >= 0.05) 且竞价放量 (leader_amount_ratio >= 1.2)；
      * 且指数未大幅低开拖累 (index_gap >= -0.2)。
    - 黄灯 (yellow) / 剧本 B (平开分歧震荡):
      * 其余常态情况。

    实战约束：`index_gap` / `leader_gap` / `leader_amount_ratio` / `nuclear_count`
    均为必填——缺任一即 `N/A`，不得用 0/1 默认值伪造「黄灯平开」可执行结论。
    `index_amount_ratio` 为历史兼容参数，当前不参与判定（deprecated）。
    传入 `exhaustion_level="high"`（来自 `assess_catalyst_exhaustion` 的 `exhaustion_risk`）
    时，绿灯仍保留，但剧本 A 的执行动作自动降级为「禁止竞价/开盘追高，仅限分歧回踩
    S1 或 Pivot 承接低吸」，并输出 `scenario_downgraded=true`。
    """
    formula_version = "auction-traffic-light-v3"
    if exhaustion_level is not None:
        exhaustion_level = str(exhaustion_level).strip().lower()
        if exhaustion_level not in ("high", "medium", "low"):
            return result("N/A", formula_version, input_snapshot_id,
                          ["exhaustion_level"], "unavailable")
    required = {
        "index_gap": index_gap,
        "leader_gap": leader_gap,
        "leader_amount_ratio": leader_amount_ratio,
        "nuclear_count": nuclear_count,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing:
        return result("N/A", formula_version, input_snapshot_id, missing, "unavailable")
    try:
        idx_gap = float(index_gap)
        ldr_gap = float(leader_gap)
        ldr_amt = float(leader_amount_ratio)
        nuc_cnt = int(nuclear_count)
        seal_rt = float(limit_up_seal_ratio) if limit_up_seal_ratio is not None else 0.0
    except (TypeError, ValueError):
        return result("N/A", formula_version, input_snapshot_id, ["numeric_parameters"], "unavailable")

    scenario_downgraded = False
    if nuc_cnt >= 2 or (nuc_cnt >= 1 and ldr_gap <= -5.0) or idx_gap <= -1.0:
        light = "red"
        scenario = "C"
        sentiment = "bearish"
        action = "恶性退潮确认，严禁开新仓/低吸，持仓若冲高不及预期在9:35前果断止损或减仓防守。"
    elif nuc_cnt == 0 and (ldr_gap >= 3.0 or seal_rt >= 0.05) and ldr_amt >= 1.2 and idx_gap >= -0.2:
        light = "green"
        scenario = "A"
        sentiment = "bullish"
        action = "主线超预期强开，允许打板第一身位先锋，持仓享受溢价，切勿盲目追高无承接的后排跟风。"
        if exhaustion_level == "high":
            scenario_downgraded = True
            action = (
                "高透支预警：禁止竞价/开盘追高，仅限分歧回踩 S1 或 Pivot 承接低吸；"
                "原剧本A打板第一身位先锋动作已自动降级，严禁开盘打板追高。"
            )
    else:
        light = "yellow"
        scenario = "B"
        sentiment = "neutral"
        action = "平开震荡分歧格局，等待9:45分时均线确认承接，仅在支撑位S1低吸核心，禁止半路追高。"

    value = {
        "traffic_light": light,
        "matched_scenario": scenario,
        "original_scenario": scenario,
        "scenario_downgraded": scenario_downgraded,
        "auction_sentiment": sentiment,
        "action_guidance": action,
        "exhaustion_level": exhaustion_level,
        "risk_flags": ["exhaustion_high"] if exhaustion_level == "high" else [],
        "metrics": {
            "index_gap": round(idx_gap, 2),
            "leader_gap": round(ldr_gap, 2),
            "leader_amount_ratio": round(ldr_amt, 2),
            "nuclear_count": nuc_cnt,
        },
    }
    return result(value, formula_version, input_snapshot_id)


def resolve_auction_capture(
    attempts,
    deadline=AUCTION_ABORT_DEADLINE,
    now=None,
    market_extreme=None,
    input_snapshot_id=None,
):
    """合并 9:25 竞价阶梯重试结果，区分数据超时、字段缺失与行情极端。

    `attempts` 为按时间顺序排列的尝试列表，每项可包含：
    - `at`: "HH:MM:SS" 或 ISO 时间；
    - `fields`: 主数据源字段（`index_gap` / `leader_gap` / `leader_amount_ratio` /
      `nuclear_count`）；
    - `fallback`: 备用源字段（仅主源缺失时补齐同一字段）；
    - `error`: 本次调用异常（如 `"API_TIMEOUT"` / `"timeout"`）；
    - `market_extreme`: 是否满足极端行情（核按钮>=2 或指数<=-1%）。

    合并规则：主源取最后一次非空值；主源从未取到时才用备用源。截止时间前仍缺字段
    返回 `next_action="retry"`；到截止时间仍未齐全才给出 `abort_reason`：
    - 有超时错误证据 → `API_TIMEOUT`；
    - 否则 → `FIELD_MISSING`；
    - 字段齐全但市场极端 → `MARKET_EXTREME`（供台账记录放弃开仓归因）。
    """
    formula_version = "auction-capture-v1"
    if not isinstance(attempts, list) or not attempts:
        return result("N/A", formula_version, input_snapshot_id, ["attempts"], "unavailable")
    primary, fallback = {}, {}
    errors = []
    last_errors = []
    extreme = market_extreme is True
    last_at = None
    for item in attempts:
        if not isinstance(item, dict):
            return result("N/A", formula_version, input_snapshot_id, ["attempts_item"], "unavailable")
        fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        backup = item.get("fallback") if isinstance(item.get("fallback"), dict) else {}
        for key in AUCTION_REQUIRED_FIELDS:
            if fields.get(key) is not None:
                primary[key] = fields[key]
            if backup.get(key) is not None:
                fallback[key] = backup[key]
        if item.get("error"):
            errors.append(str(item["error"]))
        item_errors = []
        if item.get("error"):
            item_errors.append(str(item["error"]))
        if isinstance(item.get("errors"), list):
            item_errors.extend(str(error) for error in item["errors"])
        last_errors = item_errors
        if item.get("market_extreme") is True:
            extreme = True
        if item.get("at") is not None:
            last_at = item.get("at")
    merged, sources, missing = {}, {}, []
    for key in AUCTION_REQUIRED_FIELDS:
        if key in primary:
            merged[key] = primary[key]
            sources[key] = "primary"
        elif key in fallback:
            merged[key] = fallback[key]
            sources[key] = "fallback"
        else:
            missing.append(key)
    resolved = not missing
    current = _time_key(now) or _time_key(last_at)
    deadline_key = _time_key(deadline)
    deadline_reached = bool(deadline_key and current and current >= deadline_key)
    # 只认最后一次尝试的超时证据：早期超时但后续成功取数（仍缺字段）应归因字段缺失。
    timeout_evidence = any("TIMEOUT" in error.upper() or "超时" in error for error in last_errors)
    if resolved:
        next_action = "submit"
    else:
        next_action = "abort" if deadline_reached else "retry"
    abort_reason = None
    if resolved and extreme:
        abort_reason = "MARKET_EXTREME"
    elif not resolved and next_action == "abort":
        abort_reason = "API_TIMEOUT" if timeout_evidence else "FIELD_MISSING"
    value = {
        "fields": merged,
        "field_sources": sources,
        "missing": missing,
        "resolved": resolved,
        "next_action": next_action,
        "abort_reason": abort_reason,
        "market_extreme": extreme,
        "attempts": len(attempts),
        "errors": errors,
        "retry_schedule": list(AUCTION_RETRY_TIMES),
        "deadline": deadline,
        "deadline_reached": deadline_reached,
    }
    return result(
        value, formula_version, input_snapshot_id, missing,
        "complete" if resolved else "partial",
    )


def calculate_sentiment_opportunity_score(
    ladder_health_score=None,
    leader_premium=None,
    limit_up_count=None,
    nuclear_count=None,
    emotion_cycle=None,
    coverage=None,
    input_snapshot_id=None,
):
    """
    计算 A 股超短情绪与连板妖股机会分 (0–100)。
    独立于大盘指数，专门服务于短线打板、龙头接力与弱市妖股抱团穿越。

    重要：`nuclear_count` 与 `emotion_cycle` **均为必填**。历史版本默认
    `nuclear_count=0`（无罚分）与 `emotion_cycle="ferment"`（+5 分），漏传时会在
    未核验核按钮家数与情绪周期的情况下静默抬高机会分；现已移除，缺任一即返回 `N/A`。
    `coverage` 同样必填：漏传覆盖率即返回 `N/A`，不得用默认 100 绕过低覆盖率抑制。
    """
    coverage = coerce_percent("coverage", coverage)
    if coverage is None:
        return result("N/A", "opportunity-sentiment-v2", input_snapshot_id, ["coverage"], "unavailable")
    if coverage < 70:
        return result("N/A", "opportunity-sentiment-v2", input_snapshot_id, ["coverage>=70"], "unavailable", coverage=coverage)

    values = {
        "ladder_health_score": ladder_health_score,
        "leader_premium": leader_premium,
        "limit_up_count": limit_up_count,
        "nuclear_count": nuclear_count,
        "emotion_cycle": emotion_cycle,
    }
    missing = [k for k, v in values.items() if v is None]
    if missing:
        return result("N/A", "opportunity-sentiment-v2", input_snapshot_id, missing, "unavailable")

    ladder = float(ladder_health_score)
    leader = float(leader_premium)
    limit_cnt = float(limit_up_count)
    nuc_cnt = int(nuclear_count)

    require_range("ladder_health_score", ladder)
    require_range("leader_premium", leader)

    limit_score = clamp(limit_cnt * 1.25, 0.0, 100.0)
    base_score = 0.35 * ladder + 0.35 * leader + 0.30 * limit_score

    cycle = str(emotion_cycle).lower()
    cycle_bonus = {
        "ice_breaking": 15.0,
        "ferment": 5.0,
        "climax": -5.0,
        "divergence": 0.0,
        "retreat": -25.0,
    }.get(cycle, 0.0)

    nuclear_penalty = nuc_cnt * 10.0
    final_score = clamp(base_score + cycle_bonus - nuclear_penalty, 0.0, 100.0)

    return result(
        round(final_score, 4),
        "opportunity-sentiment-v2",
        input_snapshot_id,
        ladder_health=ladder,
        leader_premium=leader,
        emotion_cycle=cycle,
        nuclear_penalty=nuclear_penalty,
    )


def assess_catalyst_exhaustion(
    catalyst_level=None,
    yesterday_gain=None,
    expected_gap=None,
    consecutive_up_days=None,
    cumulative_gain=None,
    input_snapshot_id=None,
):
    """
    审计隔夜突发/重磅利好的一致性透支与利好出尽高开低走风险。

    四项核心证据（`catalyst_level` / `yesterday_gain` / `expected_gap` /
    `consecutive_up_days`）均为必填，缺任一即 `N/A`。历史版本用 0/1 默认值，
    空调用会命中 `low` 分支并输出 +0.2 看涨似然加成，等于在无证据时给出
    「底部首发、可跟进」。
    `cumulative_gain` 可选但不可用默认 0 替代：缺失时既不参与 high 判定，也不得满足
    low 判定所要求的「累计涨幅 < 3%」，结果按 partial 披露缺口，不得给出「底部首发」。
    催化剂等级只接受明确枚举（heavy/major/high、medium/mid/moderate、
    light/minor/low）；未知词返回 N/A，不得静默按 medium 继续推演。

    自 catalyst-exhaustion-v3 起不再输出 `bayesian_adjustment` 标量似然加成：
    `calculate_bayesian_posterior` 需要 `{up, side, down}` 三态乘子，标量 bonus/penalty
    没有可复算的换算口径，历史上无任何消费方，只会诱发模型自行换算造成概率口径漂移。
    本函数只输出定性风险与 `suggested_action`；概率调整须在似然表中显式给出三态乘子。
    """
    required = {
        "catalyst_level": catalyst_level,
        "yesterday_gain": yesterday_gain,
        "expected_gap": expected_gap,
        "consecutive_up_days": consecutive_up_days,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing:
        return result("N/A", "catalyst-exhaustion-v3", input_snapshot_id, missing, "unavailable")
    try:
        yest_gain = float(yesterday_gain)
        exp_gap = float(expected_gap)
        up_days = int(consecutive_up_days)
        cum_gain = float(cumulative_gain) if cumulative_gain is not None else None
    except (TypeError, ValueError):
        return result("N/A", "catalyst-exhaustion-v3", input_snapshot_id, ["numeric_parameters"], "unavailable")

    cat_lvl = str(catalyst_level).strip().lower()
    catalyst_aliases = {
        "heavy": "high", "major": "high", "high": "high",
        "medium": "medium", "mid": "medium", "moderate": "medium",
        "light": "low", "minor": "low", "low": "low",
    }
    if cat_lvl not in catalyst_aliases:
        return result("N/A", "catalyst-exhaustion-v3", input_snapshot_id,
                      ["catalyst_level(invalid)"], "unavailable")
    catalyst_band = catalyst_aliases[cat_lvl]

    is_high_exhaustion = (
        (yest_gain >= 3.5 or up_days >= 3 or (cum_gain is not None and cum_gain >= 10.0))
        and exp_gap >= 2.0
        and catalyst_band == "high"
    )
    is_low_exhaustion = (
        cum_gain is not None and up_days <= 1 and cum_gain < 3.0 and yest_gain < 2.0
    )
    if cum_gain is None:
        missing.append("cumulative_gain")

    if is_high_exhaustion:
        risk = "high"
        fade_warning = True
        fade_probability = 75.0
        advice = "利好全网发酵且前期已有显著获利盘，大幅高开极易遭遇潜伏盘兑现砸盘，严禁开盘追高，防冲高回落大阴线。"
        suggested_action = "avoid_chasing"
    elif is_low_exhaustion:
        risk = "low"
        fade_warning = False
        fade_probability = 20.0
        advice = "利好属于底部首发催化，潜伏盘较少，支持竞价超预期或分时站稳均线后积极跟进。"
        suggested_action = "follow_opportunity"
    else:
        risk = "medium"
        fade_warning = False
        fade_probability = 45.0
        advice = "利好存在一定预期差，但需观察开盘后5分钟分时均线承接，确认非脉冲后方可介入。"
        suggested_action = "wait_for_confirmation"

    value = {
        "exhaustion_risk": risk,
        "fade_warning": fade_warning,
        "fade_probability": fade_probability,
        "tactical_advice": advice,
        "suggested_action": suggested_action,
        # 不输出标量似然加成：`calculate_bayesian_posterior` 需要 {up, side, down} 三态乘子，
        # 标量 bonus/penalty 没有可复算的换算口径，历史产出无消费方、易被模型自行换算导致
        # 概率口径漂移。概率调整必须在证据簇似然表中显式给出三态乘子。
        "probability_adjustment": None,
        "probability_adjustment_note": (
            "本函数只输出定性与战术动作，不提供概率加成；"
            "如需调整三态概率，请在 calculate_bayesian_posterior 的 likelihoods 中"
            "显式给出 {up, side, down} 三态乘子并披露依据"
        ),
    }
    return result(value, "catalyst-exhaustion-v3", input_snapshot_id, missing,
                  "partial" if missing else "complete")


calculate_catalyst_exhaustion = assess_catalyst_exhaustion


def calculate_fake_positive_candle(
        open_price=None, high=None, low=None, close=None, previous_close=None,
        pullback_threshold_pct=1.5, body_threshold_pct=0.5, input_snapshot_id=None):
    """确定性判定「假阳线诱多」与日内回落幅度（唯一口径，取代模型目测）。

    口径：
    - `is_fake_positive`：收盘高于昨收（收红）但低于开盘（实体为阴），即高开低走假阳线；
    - `intraday_pullback_pct`：自日内高点回落幅度占昨收比例 = (high - close) / previous_close × 100；
    - `is_fake_positive_trap`：假阳线且（回落幅度 ≥ `pullback_threshold_pct` 或实体跌幅 ≥ `body_threshold_pct`）。

    `calculate_market_divergence_index` 的 `fake_positive_trap` / `intraday_pullback_pct`
    必须来自本函数输出，不得由模型自行判断；历史入参 `high_low_spread` 的单位（点 vs %）
    从未定义，现统一为「占昨收百分比」。
    """
    fields = {"open": open_price, "high": high, "low": low, "close": close, "previous_close": previous_close}
    missing = [name for name, value in fields.items() if value is None]
    if missing:
        return result("N/A", "fake-positive-candle-v1", input_snapshot_id, missing, "unavailable")
    try:
        open_v, high_v, low_v, close_v, prev_v = (
            float(fields[name]) for name in ("open", "high", "low", "close", "previous_close")
        )
    except (TypeError, ValueError):
        return result("N/A", "fake-positive-candle-v1", input_snapshot_id, ["numeric_ohlc"], "unavailable")
    if prev_v <= 0:
        return result("N/A", "fake-positive-candle-v1", input_snapshot_id, ["previous_close>0"], "unavailable")
    if high_v < low_v:
        return result("N/A", "fake-positive-candle-v1", input_snapshot_id, ["high>=low"], "unavailable")

    is_fake_positive = close_v > prev_v and close_v < open_v
    intraday_pullback_pct = (high_v - close_v) / prev_v * 100.0
    body_pct = (close_v - open_v) / prev_v * 100.0
    high_low_spread_pct = (high_v - low_v) / prev_v * 100.0
    is_trap = is_fake_positive and (
        intraday_pullback_pct >= float(pullback_threshold_pct) or body_pct <= -float(body_threshold_pct)
    )
    value = {
        "is_fake_positive": is_fake_positive,
        "is_fake_positive_trap": is_trap,
        "intraday_pullback_pct": round(intraday_pullback_pct, 4),
        "body_pct": round(body_pct, 4),
        "high_low_spread_pct": round(high_low_spread_pct, 4),
        "thresholds": {
            "pullback_threshold_pct": float(pullback_threshold_pct),
            "body_threshold_pct": float(body_threshold_pct),
        },
        "basis": "占昨收百分比；is_fake_positive = close>previous_close 且 close<open",
    }
    return result(value, "fake-positive-candle-v1", input_snapshot_id)


def calculate_market_divergence_index(
    index_pct=None,
    breadth_ratio=None,
    median_pct=None,
    high_low_spread=None,
    intraday_pullback_pct=None,
    is_fake_positive=None,
    input_snapshot_id=None,
    score_penalty=None,
    cap_applied=None,
    fake_positive_trap=None,
):
    """
    量化全市场二八撕裂与假阳线诱多指数。
    - 严重二八撕裂 (extreme_polarization): 指数上涨 (index_pct >= 0.2) 但全市场红盘率极低 (breadth_ratio <= 35.0 或 median_pct <= -1.0)；
    - 假阳线诱多 (fake_positive_trap): 指数收红且 K 线审计确认诱多。显式提供
      `fake_positive_trap`（或旧别名 `is_fake_positive`）时以其布尔值为准；只有两者都未提供时，
      才回退到 `intraday_pullback_pct` >= 1.5。真实阳线（收盘 > 开盘）即使自高点回落 >= 1.5%，
      只要 K 线审计给出 `fake_positive_trap=False`，不得被判为诱多；
    - 健康普涨 (healthy_broad_rise): 指数收红且红盘率 >= 60.0% 且中位数良好 (median_pct >= 0.5)；
    - 中性分化 (neutral): 常态震荡。

    必填：`index_pct`、`breadth_ratio`、`median_pct`（缺任一即 `N/A`；历史版本默认
    0/50/0，无参调用会静默产出「无撕裂」的假阴性）。假阳线证据（`fake_positive_trap`
    或 `intraday_pullback_pct`）缺失时不得判定为无诱多：返回 `trap_unverified=true`、
    `status=partial` 并在 `missing` 标注 `fake_positive_evidence`。

    `intraday_pullback_pct` 与历史别名 `high_low_spread` 统一为「占昨收百分比」，
    推荐由 `calculate_fake_positive_candle` 输出后透传。

    输出的 score_penalty / cap_applied（及同义的 divergence_penalty / divergence_cap）
    必须回灌 calculate_market_sentiment_score，不得只展示撕裂提示而保留未扣分的总分。
    """
    required = {"index_pct": index_pct, "breadth_ratio": breadth_ratio, "median_pct": median_pct}
    missing_required = [name for name, value in required.items() if value is None]
    if missing_required:
        return result("N/A", "market-divergence-v1", input_snapshot_id, missing_required, "unavailable")
    try:
        idx_p = float(index_pct)
        brd_r = float(breadth_ratio)
        med_p = float(median_pct)
    except (TypeError, ValueError):
        return result("N/A", "market-divergence-v1", input_snapshot_id, ["numeric_parameters"], "unavailable")

    require_range("breadth_ratio", brd_r, 0, 100)

    trap_flag = fake_positive_trap if fake_positive_trap is not None else is_fake_positive
    pullback = intraday_pullback_pct if intraday_pullback_pct is not None else high_low_spread
    missing: list = []
    trap_unverified = trap_flag is None and pullback is None
    if trap_unverified:
        missing.append("fake_positive_evidence")
    if pullback is not None:
        try:
            pullback = float(pullback)
        except (TypeError, ValueError):
            return result("N/A", "market-divergence-v1", input_snapshot_id, ["numeric_pullback_pct"], "unavailable")

    polarization_base = clamp((idx_p - med_p) * 20.0, 0, 80)
    breadth_penalty = clamp((50.0 - brd_r) * 0.8, 0, 40) if brd_r < 50.0 else 0.0
    polarization_index = clamp(polarization_base + breadth_penalty, 0, 100)

    is_extreme = idx_p >= 0.2 and (brd_r <= 35.0 or med_p <= -1.0)
    if trap_flag is not None:
        trap_confirmed = bool(trap_flag)
    else:
        trap_confirmed = pullback is not None and pullback >= 1.5
    is_trap = idx_p > 0 and trap_confirmed

    if is_extreme:
        div_type = "extreme_polarization"
        penalty = 20.0
        advice = "大盘指数被权重中字头护盘虚拉，全市场超六成个股阴跌崩盘，呈现极端二八撕裂；触发【权重掩护出货警示】，严禁盲目参考指数点位做多，控制仓位防守。"
        cap_60 = True
    elif is_trap:
        div_type = "fake_positive_trap"
        penalty = 15.0
        advice = "指数全天高开低走收假阳大阴线，盘中冲高资金借利好兑现抛压沉重；触发【假阳线诱多警示】，防次日惯性低开杀跌。"
        cap_60 = True
    elif idx_p > 0 and brd_r >= 60.0 and med_p >= 0.5:
        div_type = "healthy_broad_rise"
        penalty = 0.0
        advice = "指数与全市场个股形成健康普涨共振，赚钱效应扩散，量价配合良好。"
        cap_60 = False
    else:
        div_type = "neutral"
        penalty = 0.0
        advice = "市场涨跌结构中性均衡，按主线板块节奏操作。"
        cap_60 = False

    # 允许调用方透传已校准的扣分/封顶值（如台账校准后的档位），其余仍由规则推导。
    if score_penalty is not None:
        require_range("score_penalty", score_penalty, 0, 20)
        penalty = float(score_penalty)
    if cap_applied is not None:
        cap_60 = bool(cap_applied)

    value = {
        "divergence_type": div_type,
        "polarization_index": round(polarization_index, 2),
        "score_penalty": penalty,
        "cap_applied": cap_60,
        # 与 calculate_market_sentiment_score 的同名入参，便于直接 **透传。
        "divergence_penalty": penalty,
        "divergence_cap": cap_60,
        "tactical_guidance": advice,
        "trap_unverified": trap_unverified,
        "metrics": {
            "index_pct": round(idx_p, 2),
            "breadth_ratio": round(brd_r, 2),
            "median_pct": round(med_p, 2),
            "fake_positive_trap": None if trap_flag is None else bool(trap_flag),
            "intraday_pullback_pct": None if pullback is None else round(float(pullback), 4),
        },
    }
    return result(value, "market-divergence-v1", input_snapshot_id, missing, trap_unverified=trap_unverified)


def filter_intraday_impulse(
    current_time=None,
    sector_gain=None,
    is_above_vwap=None,
    turnover_increasing=None,
    pullback_broken=None,
    input_snapshot_id=None,
):
    """
    盘中快照模式（09:30–15:00）10:00 分水岭真伪脉冲拦截纯函数。
    - 早盘诱多陷阱 (early_morning_trap): 10:00 前冲高但在回踩时跌破分时黄线 (is_above_vwap=False 或 pullback_broken=True)；
    - 缩量脉冲废票 (volume_exhaustion): 冲高但成交量急剧萎缩，后续无大单承接 (turnover_increasing=False)；
    - 日内确认强势 (confirmed_intraday_strength): 回踩分时均价线站稳不破，且放量持续换手。

    重要：本函数**不设乐观默认值**。10:00 之后缺少 `sector_gain` / `is_above_vwap` 即返回
    `N/A`；`turnover_increasing` / `pullback_broken` 缺省视为「未知」——未知既不足以确认强势，
    也不足以判定缩量废票，只能落到中性观察。历史版本默认 `10:05 / 2.5% / 站上均价线 / 放量`，
    无参调用会直接产出「日内真实强势主线 / is_valid=true」的假阳性结论，现已移除。
    """
    if current_time is None:
        return result("N/A", "intraday-impulse-v2", input_snapshot_id, ["current_time_HH:MM"], "unavailable")
    try:
        time_text = str(current_time).strip()
        hour, minute = (int(part) for part in time_text.split(":", 1))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except (TypeError, ValueError):
        return result("N/A", "intraday-impulse-v2", input_snapshot_id, ["current_time_HH:MM"], "unavailable")

    broken = pullback_broken is True
    below_vwap = is_above_vwap is False

    minutes = hour * 60 + minute
    if minutes < 10 * 60 and not (broken or below_vwap):
        return result({
            "impulse_quality": "pre_10am_observation", "is_valid": False,
            "gate_status": "pre_threshold", "current_time": time_text,
            "tactical_guidance": "尚未到 10:00 分水岭，仅记录脉冲，不确认强弱或允许追价。",
        }, "intraday-impulse-v2", input_snapshot_id, ["10:00_threshold"], "partial")

    missing = [name for name, value in (("sector_gain", sector_gain), ("is_above_vwap", is_above_vwap)) if value is None]
    if missing:
        return result("N/A", "intraday-impulse-v2", input_snapshot_id, missing, "unavailable")

    try:
        gain = float(sector_gain)
    except (TypeError, ValueError):
        return result("N/A", "intraday-impulse-v2", input_snapshot_id, ["sector_gain"], "unavailable")
    above_vwap = bool(is_above_vwap)
    increasing = turnover_increasing is True
    decreasing = turnover_increasing is False

    if broken or not above_vwap:
        quality = "early_morning_trap"
        is_valid = False
        guidance = "早盘脉冲拉升后回踩跌破分时均价线（分时黄线），确认为【诱多出货陷阱】；禁止追高，已有持仓反抽果断离场。"
    elif decreasing and gain >= 2.0:
        quality = "volume_exhaustion"
        is_valid = False
        guidance = "拉升缺乏成交量持续放大支撑，量能衰竭无承接，判定为【脉冲冲高回落废票】；等待回踩确认，严禁半路追高。"
    elif above_vwap and increasing and gain >= 1.5:
        quality = "confirmed_intraday_strength"
        is_valid = True
        guidance = "放量突破且回踩分时均线稳稳站稳，大单承接良好，确认为【日内真实强势主线】；支持沿分时均线逢低试仓。"
    else:
        quality = "neutral_observation"
        is_valid = False
        guidance = "分时结构中性或量能证据不足（未明确放量），尚需观察换手确认，不得据此追价。"

    value = {
        "impulse_quality": quality,
        "is_valid": is_valid,
        "gate_status": "post_threshold",
        "current_time": str(current_time),
        "tactical_guidance": guidance,
        "metrics": {
            "sector_gain": round(gain, 2),
            "is_above_vwap": above_vwap,
            "turnover_increasing": turnover_increasing,
            "pullback_broken": pullback_broken,
        },
    }
    return result(value, "intraday-impulse-v2", input_snapshot_id)


def reconcile_watchlist_triggers(
    triggers,
    observations,
    input_snapshot_id=None,
    phase=None,
    reconcile_phase=None,
    **aliases,
):
    """按昨日触发器与观测值逐条核销，并按 trigger_type 加阶段锁。

    - `竞价强弱` 由 `phase="auction"`（9:25 竞价窗口）终态核销；收盘复盘读取时
      只读继承原状态与 `reconciled_phase`，不得改写。
    - `分时均线` / `中军承接` 在 9:25 保持 `pending`，由 `phase="close_review"`
      在 15:00 收盘复盘终态核销。
    - 核销结果行带 `reconciled_phase: "auction" | "close_review"`；
      已由另一阶段核销的触发器不得被后一阶段覆盖。
    - 兼容旧调用：未传 `phase` 且触发器无阶段归属时维持原核销行为。
    """
    if phase is None:
        phase = reconcile_phase
    if phase is None:
        for key in ("reconciled_phase", "stage", "current_phase"):
            if aliases.get(key) is not None:
                phase = aliases.get(key)
                break
    if phase is not None:
        phase = str(phase).strip().lower()
        phase = {"close": "close_review", "daily_review": "close_review"}.get(phase, phase)
        if phase not in TRIGGER_RECONCILE_PHASES:
            return result("N/A", "watchlist-reconcile-v2", input_snapshot_id, ["phase"], "unavailable")
    current_phase = phase
    if not isinstance(triggers, list) or not isinstance(observations, dict):
        return result("N/A", "watchlist-reconcile-v2", input_snapshot_id, ["triggers_and_observations"], "unavailable")
    rows = []
    for index, trigger in enumerate(triggers):
        if not isinstance(trigger, dict) or not trigger.get("id"):
            rows.append({"id": f"unknown-{index + 1}", "status": "unverifiable", "reason": "invalid_trigger"})
            continue
        trigger_id = str(trigger["id"])
        trigger_type = trigger.get("trigger_type")
        owner = TRIGGER_PHASE_OWNERS.get(trigger_type) if isinstance(trigger_type, str) else None
        existing_phase = trigger.get("reconciled_phase")
        if existing_phase not in (None,) + TRIGGER_RECONCILE_PHASES:
            existing_phase = None
        base_row = {
            "id": trigger_id,
            "trigger_type": trigger_type,
            "observed_value": trigger.get("observed_value"),
            "evidence_id": trigger.get("evidence_id"),
            "reconciled_phase": existing_phase,
        }
        if "condition" in trigger:
            base_row["condition"] = trigger.get("condition")

        locked_reason = None
        if current_phase is not None:
            if owner is not None and owner != current_phase:
                locked_reason = (
                    "phase_locked_read_only"
                    if current_phase == "close_review" and owner == "auction"
                    else "awaiting_close_review"
                )
            elif existing_phase in TRIGGER_RECONCILE_PHASES and existing_phase != current_phase:
                locked_reason = "phase_locked_read_only"
        if locked_reason:
            inherited_status = trigger.get("status")
            if inherited_status not in {"pending", "confirmed", "failed", "expired",
                                        "unverifiable", "abandoned", "stop_loss"}:
                inherited_status = "pending"
            row = dict(base_row)
            row.update({
                "status": inherited_status,
                "phase_locked": True,
                "reason": locked_reason,
            })
            if (
                current_phase == "close_review"
                and owner == "auction"
                and row["reconciled_phase"] is None
                and inherited_status != "pending"
            ):
                row["reconciled_phase"] = "auction"
            rows.append(row)
            continue

        observed = observations.get(trigger_id)
        row = dict(base_row)
        row.update({"status": "unverifiable", "observed_value": None, "evidence_id": None})
        row["phase_locked"] = False
        if isinstance(observed, dict):
            row["observed_value"] = observed.get("observed_value")
            row["evidence_id"] = observed.get("evidence_id")
            raw_status = observed.get("status")
            if observed.get("broken") is True or raw_status in {"stop_loss", "破位止损"}:
                row["status"] = "stop_loss"
            elif raw_status in {"confirmed", "达标执行"}:
                row["status"] = "confirmed"
            elif raw_status in {"abandoned", "失效放弃"}:
                row["status"] = "abandoned"
            elif raw_status == "expired":
                row["status"] = "expired"
            elif raw_status in {"failed", "失效"}:
                row["status"] = "failed"
            elif observed.get("met") is True:
                row["status"] = "confirmed"
            elif observed.get("met") is False:
                # 条件被证伪记 failed；abandoned 只用于「主动放弃执行」，二者不得混用。
                row["status"] = "failed"
        if current_phase is not None:
            row["reconciled_phase"] = current_phase
        rows.append(row)
    statuses = ("confirmed", "failed", "expired", "abandoned", "stop_loss", "unverifiable")
    counts = {status: sum(row["status"] == status for row in rows) for status in statuses}
    pending_count = sum(row["status"] == "pending" for row in rows)
    decision = "actionable" if rows and counts["unverifiable"] == 0 and pending_count == 0 else "conditional"
    value = {
        "items": rows,
        "counts": counts,
        "pending_count": pending_count,
        "phase": current_phase,
        "decision": decision,
    }
    return result(
        value, "watchlist-reconcile-v2", input_snapshot_id,
        [] if rows else ["non_empty_triggers"], "complete" if rows else "unavailable",
    )


def calculate_tactical_position_budget(
    sentiment_total=None,
    market_regime=None,
    divergence_level=None,
    extreme_loss_ratio=None,
    short_term_veto=None,
    input_snapshot_id=None,
):
    """
    计算次日实战推荐总仓位上限与单票风险配额。
    - sentiment_total: 0-100 全市场情绪得分（必填）
    - market_regime: S0-S6 市场环境（必填；非法值返回 `N/A`，历史实现回落 30% 等同于给未知环境发放仓位）
    - divergence_level: healthy / neutral / extreme_polarization / fake_positive_trap（必填）；
      severe_divergence 是 extreme_polarization 的历史别名，二者等价（仍被接受）
    - extreme_loss_ratio: 日内恶性亏钱个股占比(%)，分母为全市场触板家数（涨停+炸板）；
      缺失时不做扣减，但输出 `extreme_loss_unverified=true` 与 `status=partial`
    - short_term_veto: `calculate_extreme_loss_effect` 的一票否决；为真时单票接力额度归零

    `extreme_loss_ratio` 口径：`big_face_count / max(涨停家数 + 炸板家数, 1) × 100`。
    """
    missing = []
    if sentiment_total is None:
        missing.append("sentiment_total")
    regime = str(market_regime).upper() if market_regime is not None else ""
    if market_regime is None:
        missing.append("market_regime")
    if divergence_level is None:
        missing.append("divergence_level")
    if missing:
        return result("N/A", "tactical-position-budget-v1", input_snapshot_id, missing, "unavailable")
    try:
        sent = float(sentiment_total)
    except (TypeError, ValueError):
        return result("N/A", "tactical-position-budget-v1", input_snapshot_id, ["numeric_sentiment_total"], "unavailable")
    require_range("sentiment_total", sent)

    regime_base_map = {
        "S0": 10.0,   # 恐慌急跌底：空仓或轻仓左侧首仓试错
        "S1": 30.0,   # 止跌修复期：轻仓试错先锋龙头
        "S2": 40.0,   # 存量震荡轮动：控制半仓以下，低吸为主
        "S3": 65.0,   # 放量突破期：顺势加仓主升
        "S4": 80.0,   # 趋势主升加速：重仓锁仓核心中军
        "S5": 25.0,   # 高位滞涨出货：果断减仓防守
        "S6": 0.0,    # 无序单边阴跌退潮：绝对空仓
    }
    if regime not in regime_base_map:
        return result("N/A", "tactical-position-budget-v1", input_snapshot_id,
                      ["market_regime in S0-S6"], "unavailable")
    base_cap = regime_base_map[regime]

    # 情绪分微调
    if sent < 45.0:
        base_cap -= 10.0
    elif sent > 75.0 and regime in ("S3", "S4"):
        base_cap += 10.0

    # 二八极端割裂与假阳线诱多封顶
    div_level = str(divergence_level).lower()
    divergence_capped = div_level in ("severe_divergence", "extreme_polarization", "fake_positive_trap")
    if divergence_capped:
        base_cap = min(base_cap, 30.0)

    # 极端亏钱效应扣减（按严重度降序判定，避免高阈值分支被低阈值分支遮蔽）
    extreme_loss_unverified = extreme_loss_ratio is None
    if extreme_loss_unverified:
        missing.append("extreme_loss_ratio")
    else:
        try:
            ext_loss = float(extreme_loss_ratio)
        except (TypeError, ValueError):
            return result("N/A", "tactical-position-budget-v1", input_snapshot_id,
                          ["numeric_extreme_loss_ratio"], "unavailable")
        if ext_loss >= 25.0:
            base_cap = 0.0
        elif ext_loss >= 15.0:
            base_cap = min(base_cap, 20.0)

    # 短线接力一票否决：禁止追涨任何连板，单票先锋额度归零并压缩总仓位
    short_term_veto_unverified = short_term_veto is None
    if short_term_veto_unverified:
        missing.append("short_term_veto")
    veto_applied = bool(short_term_veto)
    if veto_applied:
        base_cap = min(base_cap, 30.0)

    max_position_cap = max(0.0, min(80.0, base_cap))
    single_leader_cap = min(15.0, round(max_position_cap * 0.4, 1)) if max_position_cap > 0 else 0.0
    if veto_applied:
        single_leader_cap = 0.0
    single_core_cap = min(25.0, round(max_position_cap * 0.6, 1)) if max_position_cap > 0 else 0.0
    cash_buffer_min = round(100.0 - max_position_cap, 1)

    guidance = (
        "绝对防守空仓" if max_position_cap == 0.0
        else "轻仓防守试错" if max_position_cap <= 30.0
        else "常态稳健博弈" if max_position_cap <= 50.0
        else "积极进取主升"
    )

    value = {
        "max_position_cap": round(max_position_cap, 1),
        "single_leader_cap": single_leader_cap,
        "single_core_cap": single_core_cap,
        "cash_buffer_min": cash_buffer_min,
        "tactical_guidance": guidance,
        "regime_base": regime_base_map[regime],
        "divergence_capped": divergence_capped,
        "short_term_veto_applied": veto_applied,
        "relay_allowed": not veto_applied,
        "extreme_loss_unverified": extreme_loss_unverified,
        "short_term_veto_unverified": short_term_veto_unverified,
        "extreme_loss_ratio_basis": "big_face_count / max(涨停家数 + 炸板家数, 1) × 100",
    }
    return result(value, "tactical-position-budget-v1", input_snapshot_id, missing,
                  divergence_capped=divergence_capped, short_term_veto_applied=veto_applied,
                  extreme_loss_unverified=extreme_loss_unverified,
                  short_term_veto_unverified=short_term_veto_unverified)


def calculate_extreme_loss_effect(
    limit_down_count=None,
    limit_down_sealed_amount_yi=None,
    nuclear_count=None,
    big_face_count=None,
    nuclear_sealed_max_yi=None,
    input_snapshot_id=None,
):
    """
    量化全市场极端亏钱效应、大面率与短线流动性冻结风险。
    - limit_down_count: 跌停家数
    - limit_down_sealed_amount_yi: 跌停封单总金额(亿元)
    - nuclear_count: 一字跌停(核按钮)家数
    - big_face_count: 日内冲高回落大面个股数量(日内最高>=5%且收盘<=-3%)
    - nuclear_sealed_max_yi: 单只标的最大一字封单金额(亿元)

    流动性冻结证据（`limit_down_sealed_amount_yi` / `nuclear_count` / `nuclear_sealed_max_yi`）
    全部缺失时**不得**输出「安全区间」：直接返回 `N/A`。历史实现全部默认 0，无参调用即
    静默产出 `loss_effect_level=low`（"极端亏钱效应处于安全区间"）的假安全结论。
    """
    missing = [
        name for name, value in (
            ("limit_down_count", limit_down_count),
            ("limit_down_sealed_amount_yi", limit_down_sealed_amount_yi),
            ("nuclear_count", nuclear_count),
            ("big_face_count", big_face_count),
            ("nuclear_sealed_max_yi", nuclear_sealed_max_yi),
        ) if value is None
    ]
    freeze_evidence_missing = all(
        value is None for value in (limit_down_sealed_amount_yi, nuclear_count, nuclear_sealed_max_yi)
    )
    if freeze_evidence_missing:
        return result("N/A", "extreme-loss-effect-v1", input_snapshot_id, missing, "unavailable")

    def _num(value, name, cast=float):
        if value is None:
            return None
        try:
            return cast(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 必须是数值")

    try:
        ld_cnt = _num(limit_down_count, "limit_down_count", int)
        ld_sealed = _num(limit_down_sealed_amount_yi, "limit_down_sealed_amount_yi")
        nuc_cnt = _num(nuclear_count, "nuclear_count", int)
        face_cnt = _num(big_face_count, "big_face_count", int)
        nuc_max = _num(nuclear_sealed_max_yi, "nuclear_sealed_max_yi")
    except ValueError:
        return result("N/A", "extreme-loss-effect-v1", input_snapshot_id, ["numeric_parameters"], "unavailable")

    liquidity_basis = []
    if ld_sealed is not None and ld_sealed >= 30.0:
        liquidity_basis.append("limit_down_sealed_amount_yi>=30")
    if nuc_cnt is not None and nuc_cnt >= 3:
        liquidity_basis.append("nuclear_count>=3")
    if nuc_max is not None and nuc_max >= 8.0:
        liquidity_basis.append("nuclear_sealed_max_yi>=8")
    is_liquidity_frozen = bool(liquidity_basis)
    # 一票否决条件：流动性冻结三项 + 大面集中爆发（big_face_count>=15）。
    # 跌停家数 >=20 只把亏钱效应定为 severe，不单独触发一票否决，避免
    # short_term_veto=true 却没有任何 veto_basis 与文案对不上。
    veto_basis = list(liquidity_basis)
    if face_cnt is not None and face_cnt >= 15:
        veto_basis.append("big_face_count>=15")
    short_term_veto = bool(veto_basis)
    severe_basis = list(veto_basis)
    if ld_cnt is not None and ld_cnt >= 20:
        severe_basis.append("limit_down_count>=20")
    is_severe_loss = bool(severe_basis)

    if is_severe_loss:
        loss_level = "severe"
        if short_term_veto and is_liquidity_frozen:
            prompt = "【高危预警：流动性踩踏】跌停巨额封死或大面个股集中爆发，高位获利盘不计成本出逃，触发短线接力一票否决，坚决严禁追涨任何连板个股！"
        elif short_term_veto:
            prompt = "【高危预警：大面集中爆发】日内冲高回落大面个股达到 15 家，短线亏钱效应极端集中，触发短线接力一票否决，坚决严禁追涨任何连板个股！"
        else:
            prompt = "【高危预警：极端亏钱效应】跌停家数达到 20 家，但未触发已声明的流动性冻结或大面集中一票否决条件；仍属极端弱市，严禁追高，仓位按风控预算执行。"
    elif (
        (face_cnt is not None and face_cnt >= 8)
        or (ld_cnt is not None and ld_cnt >= 10)
        or (ld_sealed is not None and ld_sealed >= 15.0)
        or (nuc_cnt is not None and nuc_cnt >= 1)
    ):
        loss_level = "medium"
        short_term_veto = False
        prompt = "【警惕分歧】局部亏钱效应显现，炸板大面增加，前排去弱留强，后排杂毛严禁盲目接力。"
    else:
        loss_level = "low"
        short_term_veto = False
        prompt = "极端亏钱效应处于安全区间，未触发流动性踩踏。"

    value = {
        "loss_effect_level": loss_level,
        "short_term_veto": short_term_veto,
        "is_liquidity_frozen": is_liquidity_frozen,
        "severe_basis": severe_basis,
        "veto_basis": veto_basis,
        "evidence_complete": not missing,
        "metrics": {
            "limit_down_count": ld_cnt,
            "limit_down_sealed_amount_yi": None if ld_sealed is None else round(ld_sealed, 2),
            "nuclear_count": nuc_cnt,
            "big_face_count": face_cnt,
            "nuclear_sealed_max_yi": None if nuc_max is None else round(nuc_max, 2),
        },
        "risk_prompt": prompt,
    }
    return result(value, "extreme-loss-effect-v1", input_snapshot_id, missing,
                  short_term_veto=short_term_veto, is_liquidity_frozen=is_liquidity_frozen)


def calculate_daily_review_pipeline(
    context=None,
    market_regime=None,
    mainline_sector=None,
    previous_mainline=None,
    coverage=None,
    input_snapshot_id=None,
):
    """一键执行收盘复盘全部确定性计算，避免模型手动串联 8+ 次 CLI 时漏传回灌参数。

    自动完成：
    1. 上证 ATR 三态（`calculate_atr_state`）
    2. 假阳线与日内回落审计（`calculate_fake_positive_candle`）
    3. 二八撕裂指数（`calculate_market_divergence_index`）
    4. 情绪五项分项映射与加权回灌总分（`calculate_sentiment_subscores` → `calculate_market_sentiment_score`）
    5. 极端大面与流动性踩踏审计（`calculate_extreme_loss_effect`）
    6. 连板梯队健康度（`calculate_ladder_health`）
    7. 主线资金延续评分、容量门槛校验（`validate_sector_capacity`）与昨日主线演变验证（`calculate_mainline_evolution`）
    8. 收盘机会分（`calculate_opportunity_score(mode="close", ...)`）
    9. 次日全局仓位预算（`calculate_tactical_position_budget`，未传 `market_regime` 时如实返回 N/A）
    """
    if not isinstance(context, dict):
        return result("N/A", "daily-review-pipeline-v1", input_snapshot_id, ["context"], "unavailable")

    payload = context.get("payload") if isinstance(context.get("payload"), dict) else context
    from .sector import (
        calculate_capital_continuity,
        calculate_ladder_health,
        calculate_mainline_evolution,
        validate_sector_capacity,
    )

    # 1. 上证指数 ATR 三态 & 假阳线
    indices = payload.get("indices") or {}
    shci = indices.get("SHCI") or indices.get("sh000001") or {}
    sh_days = shci.get("days") if isinstance(shci, dict) else None
    if isinstance(sh_days, list) and len(sh_days) >= 2:
        cur_day, prev_day = sh_days[-1], sh_days[-2]
        atr_res = calculate_atr_state(
            close=cur_day.get("close"),
            previous_close=prev_day.get("close"),
            atr14=shci.get("atr14"),
            input_snapshot_id=input_snapshot_id,
        )
        candle_res = calculate_fake_positive_candle(
            open_price=cur_day.get("open"),
            high=cur_day.get("high"),
            low=cur_day.get("low"),
            close=cur_day.get("close"),
            previous_close=prev_day.get("close"),
            input_snapshot_id=input_snapshot_id,
        )
    else:
        atr_res = result("N/A", "atr-state-v1", input_snapshot_id, ["indices.SHCI.days>=2"], "unavailable")
        candle_res = result("N/A", "fake-positive-candle-v1", input_snapshot_id, ["indices.SHCI.days>=2"], "unavailable")

    # 2. 二八撕裂指数
    div_in = payload.get("divergence_inputs") or {}
    candle_val = candle_res.get("value") if isinstance(candle_res.get("value"), dict) else {}
    divergence_res = calculate_market_divergence_index(
        index_pct=div_in.get("index_pct"),
        breadth_ratio=div_in.get("breadth_ratio"),
        median_pct=div_in.get("median_pct"),
        fake_positive_trap=div_in.get("fake_positive_trap") if div_in.get("fake_positive_trap") is not None else candle_val.get("is_fake_positive_trap"),
        intraday_pullback_pct=div_in.get("intraday_pullback_pct") if div_in.get("intraday_pullback_pct") is not None else candle_val.get("intraday_pullback_pct"),
        input_snapshot_id=input_snapshot_id,
    )
    div_val = divergence_res.get("value") if isinstance(divergence_res.get("value"), dict) else {}

    # 3. 情绪五项分项映射与回灌总分
    # 情绪子源不是 ok（如涨停/炸板/跌停池抓取失败只标 partial）时，只保留定性用途；
    # 精确情绪分及其下游机会分/仓位预算一律不得消费该块，也不得把缺失池当 0。
    sent_block = payload.get("sentiment")
    sent_status = (
        normalize_data_status(sent_block.get("data_status"))
        if isinstance(sent_block, dict)
        else "unavailable"
    )
    sentiment_gate_ok = ("sentiment" not in payload) or sent_status == "ok"
    if sentiment_gate_ok:
        raw_in = payload.get("sentiment_raw_inputs") or {}
        subscores_res = calculate_sentiment_subscores(
            up_ratio=raw_in.get("up_ratio"),
            premium=raw_in.get("premium"),
            promotion=raw_in.get("promotion"),
            break_rate=raw_in.get("break_rate"),
            volume_dev=raw_in.get("volume_dev"),
            input_snapshot_id=input_snapshot_id,
        )
        sub_val = subscores_res.get("value") if isinstance(subscores_res.get("value"), dict) else {}
        eff_coverage = coverage if coverage is not None else sub_val.get("scored_weight")
        sentiment_res = calculate_market_sentiment_score(
            breadth_score=sub_val.get("breadth_score"),
            limit_score=sub_val.get("limit_score"),
            ladder_score=sub_val.get("ladder_score"),
            blown_score=sub_val.get("blown_score"),
            amount_score=sub_val.get("amount_score"),
            volume_dev=raw_in.get("volume_dev"),
            up_ratio=raw_in.get("up_ratio"),
            coverage=eff_coverage,
            divergence_penalty=div_val.get("score_penalty"),
            divergence_cap=div_val.get("cap_applied"),
            input_snapshot_id=input_snapshot_id,
        )
    else:
        gate_reason = f"sentiment(data_status={sent_status})"
        sub_val = {}
        eff_coverage = None
        subscores_res = result("N/A", "sentiment-subscores-v1", input_snapshot_id,
                               [gate_reason], "unavailable")
        sentiment_res = result("N/A", "market-sentiment-v2", input_snapshot_id,
                               [gate_reason], "unavailable")

    # 4. 极端大面与流动性踩踏
    sent_block = sent_block if isinstance(sent_block, dict) else {}
    if sentiment_gate_ok:
        ext_in = sent_block.get("extreme_loss_inputs") or {}
        extreme_loss_res = calculate_extreme_loss_effect(
            limit_down_count=ext_in.get("limit_down_count", sent_block.get("dt_count")),
            limit_down_sealed_amount_yi=ext_in.get("limit_down_sealed_amount_yi"),
            nuclear_count=ext_in.get("nuclear_count", ext_in.get("nuclear_count_approx")),
            big_face_count=ext_in.get("big_face_count"),
            nuclear_sealed_max_yi=ext_in.get("nuclear_sealed_max_yi"),
            input_snapshot_id=input_snapshot_id,
        )
    else:
        extreme_loss_res = result(
            "N/A", "extreme-loss-effect-v1", input_snapshot_id,
            [f"sentiment(data_status={sent_status})"], "unavailable",
        )
    ext_val = extreme_loss_res.get("value") if isinstance(extreme_loss_res.get("value"), dict) else {}

    # 5. 连板梯队健康度
    ladder_block = payload.get("limit_up_ladder") or {}
    ladder_res = calculate_ladder_health(
        ladder_distribution=ladder_block.get("ladder_distribution"),
        input_snapshot_id=input_snapshot_id,
    )

    # 6. 主线资金延续 & 收盘机会分
    cont_map = payload.get("capital_continuity_inputs") or {}
    qual_map = payload.get("mainline_limit_quality") or {}
    qual_status = payload.get("mainline_limit_quality_status")
    target_sector = mainline_sector
    if not target_sector:
        for s_name in list(qual_map) + list(cont_map):
            target_sector = s_name
            break
    cont_in = cont_map.get(target_sector) or {}
    if cont_in:
        continuity_res = calculate_capital_continuity(
            amount_ratio=cont_in.get("amount_ratio"),
            break_rate=cont_in.get("break_rate"),
            trigger_count=cont_in.get("trigger_count"),
            input_snapshot_id=input_snapshot_id,
        )
    else:
        continuity_res = result("N/A", "capital-continuity-v1", input_snapshot_id, ["capital_continuity_inputs"], "unavailable")

    mainline_q = None
    if qual_status == "ok" and target_sector and isinstance(qual_map.get(target_sector), dict):
        mainline_q = qual_map[target_sector].get("seal_quality_q")
    cont_val = continuity_res.get("value") if isinstance(continuity_res.get("value"), (int, float)) and continuity_res.get("usable_for_opportunity", True) else None
    sent_val = sentiment_res.get("value") if isinstance(sentiment_res.get("value"), (int, float)) else None

    opportunity_res = calculate_opportunity_score(
        mode="close",
        sentiment_score=sent_val,
        mainline_quality=mainline_q,
        capital_continuity=cont_val,
        divergence_penalty=div_val.get("score_penalty"),
        coverage=eff_coverage,
        input_snapshot_id=input_snapshot_id,
    )

    # 7. 次日全局仓位预算
    budget_res = calculate_tactical_position_budget(
        sentiment_total=sent_val,
        market_regime=market_regime,
        divergence_level=div_val.get("divergence_type"),
        extreme_loss_ratio=None,
        short_term_veto=ext_val.get("short_term_veto") if ext_val else None,
        input_snapshot_id=input_snapshot_id,
    )

    # 8. 主线成交容量门槛 & 昨日主线今日演变验证
    kline_sectors = (payload.get("mainline_sector_kline") or {}).get("sectors") or {}
    target_kline = kline_sectors.get(target_sector) or {}
    market_total_yi = sent_block.get("total_turnover_billion")
    sector_turnover_yi = target_kline.get("turnover_billion")
    if sector_turnover_yi is not None and market_total_yi:
        capacity_res = validate_sector_capacity(
            sector_amount_yi=sector_turnover_yi,
            market_total_amount_yi=market_total_yi,
            market_amount_baseline_yi=market_total_yi,
            input_snapshot_id=input_snapshot_id,
        )
    else:
        capacity_res = result("N/A", "sector-capacity-v1", input_snapshot_id, ["sector_turnover_or_market_total"], "unavailable")

    prev_name = previous_mainline.get("sector") if isinstance(previous_mainline, dict) else previous_mainline
    prev_kline = kline_sectors.get(prev_name) or {} if prev_name else {}
    prev_dim = (payload.get("sector_quality_dimensions") or {}).get(prev_name) or {} if prev_name else {}
    evolution_res = calculate_mainline_evolution(
        previous_mainline=previous_mainline,
        today_change_pct=prev_kline.get("latest_change_pct"),
        today_net_inflow_yi=prev_kline.get("net_inflow_billion"),
        amount_ratio_1d=prev_kline.get("amount_ratio_1d"),
        amount_ratio_3d_vs_10d=prev_kline.get("amount_ratio_3d_vs_10d"),
        core_trend=prev_kline.get("core_trend_hint"),
        seal_stability_q=prev_dim.get("seal_stability_q"),
        sealed_count=(prev_dim.get("limit_up_diffusion") or {}).get("sealed_count"),
        input_snapshot_id=input_snapshot_id,
    )
    cap_val = capacity_res.get("value") if isinstance(capacity_res.get("value"), dict) else {}
    evo_val = evolution_res.get("value") if isinstance(evolution_res.get("value"), dict) else {}

    summary = {
        "z_atr": atr_res.get("z_atr"),
        "atr_state": atr_res.get("value"),
        "fake_positive_trap": candle_val.get("is_fake_positive_trap"),
        "market_divergence_type": div_val.get("divergence_type"),
        "divergence_penalty": div_val.get("score_penalty"),
        "sentiment_scored_weight": sub_val.get("scored_weight"),
        "sentiment_normalized_from_weight": sentiment_res.get("normalized_from_weight"),
        "sentiment_total": sent_val,
        "short_term_veto": ext_val.get("short_term_veto") if ext_val else None,
        "ladder_score": (ladder_res.get("value") or {}).get("ladder_score") if isinstance(ladder_res.get("value"), dict) else None,
        "mainline_sector": target_sector,
        "mainline_capacity_tier": cap_val.get("capacity_type"),
        "capital_continuity": cont_val,
        "opportunity_score": opportunity_res.get("value") if isinstance(opportunity_res.get("value"), (int, float)) else None,
        "max_position_cap": (budget_res.get("value") or {}).get("max_position_cap") if isinstance(budget_res.get("value"), dict) else None,
        "previous_mainline_verdict": evo_val.get("continuity_verdict"),
        "previous_mainline_lifecycle": evo_val.get("lifecycle_stage"),
    }
    value = {
        "summary": summary,
        "atr_state": atr_res,
        "fake_positive_candle": candle_res,
        "divergence": divergence_res,
        "sentiment_subscores": subscores_res,
        "sentiment_score": sentiment_res,
        "extreme_loss": extreme_loss_res,
        "ladder_health": ladder_res,
        "capital_continuity": continuity_res,
        "sector_capacity": capacity_res,
        "mainline_evolution": evolution_res,
        "opportunity": opportunity_res,
        "position_budget": budget_res,
    }
    missing = []
    if sent_val is None:
        missing.append("sentiment_total")
    if market_regime is None:
        missing.append("market_regime")
    if qual_status != "ok":
        missing.append("mainline_limit_quality")
    if continuity_res.get("usable_for_opportunity") is False:
        missing.append("capital_continuity")
    opportunity_value = opportunity_res.get("value")
    if not isinstance(opportunity_value, (int, float)) or isinstance(opportunity_value, bool):
        missing.append("opportunity_score")
    missing = list(dict.fromkeys(missing))
    status = "partial" if missing else "complete"
    return result(value, "daily-review-pipeline-v2", input_snapshot_id, missing, status)
