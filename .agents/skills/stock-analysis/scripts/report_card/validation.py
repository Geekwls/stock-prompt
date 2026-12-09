"""战报卡机器输入的统一校验。"""

import re


REQUIRED_FIELDS = {
    "prediction": {"title", "date", "time_basis", "regime", "sentiment_score", "position", "opportunity_score", "coverage", "data_status", "confidence", "probabilities", "top_sector", "evidence", "indices_full", "sectors_full", "chain_lines", "seat_lines", "trade_lines", "watchlist_full", "eval_summary", "risk_warning"},
    "daily": {"title", "date", "time_basis", "summary", "regime", "structure_position", "confidence", "coverage", "data_status", "risk_flags", "sentiment_total", "sentiment_raw_total", "shrinking_cap_applied", "sentiment_breakdown", "divergence", "extreme_loss", "position_budget", "mainline", "next_day_watchlist", "preopen_matrix", "data_audit"},
    "rotation": {"title", "date_range", "time_basis", "summary", "coverage", "data_status", "confidence", "sei_score", "volume_5d", "fund_flow", "institution_lines", "hotmoney_lines", "sei_breakdown", "chain_lines", "sentiment_5d", "zhongjun_anchor", "longtou_anchor", "watchlist"},
    "stock": {"stock_name", "stock_code", "date", "time_basis", "price", "coverage", "data_status", "archetype", "model_selected", "data_mode", "position_state", "wyckoff_applicability", "market_wind", "sector_role", "catalyst_level", "rs_rank", "wyckoff_phase", "position_status", "risk_reward_ratio", "logic_health", "structure_timing", "company_risk_status", "company_details", "hard_gate_status", "technical_layers_scored", "composite_score_status", "coverage_breakdown", "audit_status", "pledge_details", "dilution_status", "confidence_level", "research_status", "core_logic", "market_details", "sector_details", "catalyst_details", "rs_details", "wyckoff_details", "position_table", "rr_details", "evidence_map", "fusion_scores", "trade_strategy", "exit_plan", "falsification_rule", "next_review_triggers", "evidence_freshness"},
}

# 收盘复盘次日候选池的条目必填字段；与 report-card-daily / handoff 的嵌套 schema 对齐。
NEXT_DAY_WATCHLIST_ITEM_FIELDS = ("symbol", "entry_trigger", "defense_line", "invalidation_condition")

DAILY_CONFIDENCE_LEVELS = {"高", "中", "低", "数据不足"}
# data_status 统一使用 tools.data_gate 的规范枚举，卡片渲染层再映射为中文展示。
DAILY_DATA_STATUS = {"ok", "partial", "unavailable"}
PREDICTION_POSITIONS = {"积极观察", "中性观察", "防守观察", "暂不评级"}
PREDICTION_PROBABILITY_TOLERANCE = 0.05
ROTATION_SEI_TOLERANCE = 0.6
ROTATION_DATE_TOKEN = re.compile(r"(\d{1,2})月(\d{1,2})日")
DAILY_MAINLINE_LIFECYCLES = {
    "启动", "强化", "加速", "分歧", "弱化", "退潮",
    "启动期", "强化期", "加速期", "分歧期", "弱化期", "退潮期",
}
DAILY_NA_MARKERS = ("N/A", "n/a", "null", "None", "—", "-")
DAILY_SENTIMENT_TOLERANCE = 0.6
DAILY_COVERAGE_RE = re.compile(r"(?:100|\d{1,2})(?:\.\d+)?%")
DAILY_SHRINKING_CAP = 60.0
DAILY_BREAKDOWN_COLUMNS = 3
DAILY_MAINLINE_COLUMNS = 6
DAILY_PREOPEN_COLUMNS = 6
DAILY_AUDIT_COLUMNS = 4


def _require_rows(rows, columns, label):
    if not isinstance(rows, list) or not rows:
        return [f"{label} 必须是非空数组"]
    errors = []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) < columns:
            errors.append(f"{label}[{index}] 必须包含至少 {columns} 列")
    return errors


def _is_na(value):
    text = str(value).strip()
    return any(text.startswith(marker) for marker in DAILY_NA_MARKERS)


def _validate_mainline_rows(rows):
    """校验主线表：板块名、涨幅、涨停家数、净流入、Q、生命周期六列可审计。"""
    errors = []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        sector, change, limit_count, net_flow, quality, lifecycle = row[:6]
        if not str(sector).strip() or _is_na(sector):
            errors.append(f"mainline[{index}] 板块名不得为空或 N/A")
        if not _is_na(change) and not re.fullmatch(r"[-+]?\d+(?:\.\d+)?%", str(change).strip()):
            errors.append(f"mainline[{index}] 涨幅必须是百分比或 N/A")
        if not _is_na(limit_count) and not re.fullmatch(r"\d+\s*家", str(limit_count).strip()):
            errors.append(f"mainline[{index}] 涨停家数必须是「N 家」或 N/A")
        if not _is_na(net_flow) and not re.fullmatch(r"[-+]?\d+(?:\.\d+)?\s*亿", str(net_flow).strip()):
            errors.append(f"mainline[{index}] 主力净流入必须是「N 亿」或 N/A")
        if not _is_na(quality):
            match = re.fullmatch(r"\d+(?:\.\d+)?", str(quality).strip())
            if not match:
                errors.append(f"mainline[{index}] 封板质量 Q 必须是 0-100 数值或 N/A")
            elif not 0 <= float(match.group(0)) <= 100:
                errors.append(f"mainline[{index}] 封板质量 Q 必须位于 0-100")
        if str(lifecycle).strip() not in DAILY_MAINLINE_LIFECYCLES:
            errors.append(f"mainline[{index}] 生命周期必须为启动/强化/加速/分歧/弱化/退潮（可带「期」）")
    return errors


def _validate_daily(data):
    """收盘复盘卡的跨字段自洽校验（现行 8 段报告结构）。

    情绪总分会按 `calculate_market_sentiment_score` 的口径复算：
    分项加权合计 -> 缩量封顶 60 -> 扣撕裂分 -> 撕裂封顶 60。
    「只展示撕裂提示而总分仍用未扣分原始分」会在这里被直接拒绝。
    """
    errors = []
    if data["confidence"] not in DAILY_CONFIDENCE_LEVELS:
        errors.append("confidence 只能为: 高 / 中 / 低 / 数据不足")
    if data["data_status"] not in DAILY_DATA_STATUS:
        errors.append("data_status 只能为: ok / partial / unavailable")
    coverage = str(data["coverage"])
    if not DAILY_COVERAGE_RE.fullmatch(coverage):
        errors.append("coverage 必须为可复算的精确百分比，例如 75% 或 72.5%")
    coverage_value = float(coverage[:-1]) if coverage.endswith("%") else None
    if coverage_value is not None and coverage_value > 100:
        errors.append("coverage 不得超过100%")
    if coverage_value is not None and coverage_value < 70:
        if data["data_status"] == "ok":
            errors.append("coverage < 70% 时 data_status 必须为 partial 或 unavailable")
        if data["confidence"] == "高":
            errors.append("coverage < 70% 时置信度不得为 高")

    if not isinstance(data["risk_flags"], list) or not data["risk_flags"]:
        errors.append("risk_flags 必须列出至少一项最大风险")

    total = data["sentiment_total"]
    raw_total = data["sentiment_raw_total"]
    for name, value in (("sentiment_total", total), ("sentiment_raw_total", raw_total)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            errors.append(f"{name} 必须位于 0-100")
    if not isinstance(data["shrinking_cap_applied"], bool):
        errors.append("shrinking_cap_applied 必须是布尔值")
    errors.extend(_require_rows(data["sentiment_breakdown"], DAILY_BREAKDOWN_COLUMNS, "sentiment_breakdown"))

    divergence = data["divergence"]
    if not isinstance(divergence, dict):
        errors.append("divergence 必须是对象")
    else:
        for key in ("type", "penalty", "cap_applied", "note"):
            if key not in divergence:
                errors.append(f"divergence 缺少字段: {key}")
        if not isinstance(divergence.get("cap_applied"), bool):
            errors.append("divergence.cap_applied 必须是布尔值")

    if not errors:
        try:
            parts = sum(float(row[2]) for row in data["sentiment_breakdown"])
        except (TypeError, ValueError):
            errors.append("sentiment_breakdown 第 3 列必须是加权得分数值")
        else:
            if abs(parts - float(raw_total)) > DAILY_SENTIMENT_TOLERANCE:
                errors.append(
                    f"sentiment_breakdown 分项合计 {parts:.2f} 与 sentiment_raw_total {raw_total} 不一致"
                    f"（容差 {DAILY_SENTIMENT_TOLERANCE}）"
                )
            expected = min(float(raw_total), DAILY_SHRINKING_CAP) if data["shrinking_cap_applied"] else float(raw_total)
            expected -= float(divergence.get("penalty", 0) or 0)
            if divergence.get("cap_applied"):
                expected = min(expected, DAILY_SHRINKING_CAP)
            expected = max(0.0, min(100.0, expected))
            if abs(expected - float(total)) > DAILY_SENTIMENT_TOLERANCE:
                errors.append(
                    f"sentiment_total {total} 与复算值 {expected:.2f} 不一致"
                    f"（分项合计 {raw_total}，缩量封顶={data['shrinking_cap_applied']}，"
                    f"撕裂扣分={divergence.get('penalty')}，撕裂封顶={divergence.get('cap_applied')}）；"
                    f"总分必须是回灌扣分后的最终值"
                )
            if divergence.get("cap_applied") and float(total) > DAILY_SHRINKING_CAP:
                errors.append("divergence.cap_applied=true 时 sentiment_total 必须 ≤ 60（撕裂封顶已回灌）")

    extreme = data["extreme_loss"]
    if not isinstance(extreme, dict):
        errors.append("extreme_loss 必须是对象")
    else:
        for key in ("level", "short_term_veto", "note"):
            if key not in extreme:
                errors.append(f"extreme_loss 缺少字段: {key}")
        if not isinstance(extreme.get("short_term_veto"), bool):
            errors.append("extreme_loss.short_term_veto 必须是布尔值")

    budget = data["position_budget"]
    if not isinstance(budget, dict):
        errors.append("position_budget 必须是对象")
    else:
        for key in ("max_position_cap", "cash_buffer_min", "single_leader_cap", "single_core_cap", "guidance"):
            if key not in budget:
                errors.append(f"position_budget 缺少字段: {key}")
        try:
            cap = float(budget["max_position_cap"])
            cash = float(budget["cash_buffer_min"])
            leader = float(budget["single_leader_cap"])
        except (KeyError, TypeError, ValueError):
            errors.append("position_budget 的仓位字段必须是数值")
        else:
            if not 0 <= cap <= 100 or not 0 <= cash <= 100 or not 0 <= leader <= 100:
                errors.append("position_budget 仓位字段必须位于 0-100")
            if abs((cap + cash) - 100.0) > DAILY_SENTIMENT_TOLERANCE:
                errors.append("position_budget.max_position_cap + cash_buffer_min 必须等于 100")
            if isinstance(extreme, dict) and extreme.get("short_term_veto") is True and leader != 0:
                errors.append("extreme_loss.short_term_veto=true 时 position_budget.single_leader_cap 必须为 0")

    errors.extend(_require_rows(data["mainline"], DAILY_MAINLINE_COLUMNS, "mainline"))
    if isinstance(data["mainline"], list):
        errors.extend(_validate_mainline_rows(data["mainline"]))
    errors.extend(_require_rows(data["preopen_matrix"], DAILY_PREOPEN_COLUMNS, "preopen_matrix"))
    errors.extend(_require_rows(data["data_audit"], DAILY_AUDIT_COLUMNS, "data_audit"))

    watchlist = data["next_day_watchlist"]
    if not isinstance(watchlist, list) or not watchlist:
        errors.append("next_day_watchlist 必须是非空数组（次日实战候选作战池是核心产物）")
    else:
        for index, item in enumerate(watchlist):
            if not isinstance(item, dict):
                errors.append(f"next_day_watchlist[{index}] 必须为对象")
                continue
            item_missing = [
                key for key in NEXT_DAY_WATCHLIST_ITEM_FIELDS
                if key not in item or item[key] is None or item[key] == "" or item[key] == []
            ]
            if item_missing:
                errors.append(f"next_day_watchlist[{index}] 缺少必要字段: " + ", ".join(item_missing))
    return errors


def _validate_prediction(data):
    """盘前推演卡的跨字段自洽校验（对齐 daily 卡的严格度）。

    - 时间基准、覆盖率、数据状态与置信度必须显式给出；
    - 三态概率必须为合法百分制分布（合计 100±0.05）；
    - 覆盖率 <70% 时不得标 ok / 高置信；
    - 风险暴露等级只接受公共契约枚举。
    """
    errors = []
    if not isinstance(data["time_basis"], str) or not data["time_basis"].strip():
        errors.append("time_basis 必须是非空字符串（日期 + 星期 + 目标交易日）")
    if data["confidence"] not in DAILY_CONFIDENCE_LEVELS:
        errors.append("confidence 只能为: 高 / 中 / 低 / 数据不足")
    if data["data_status"] not in DAILY_DATA_STATUS:
        errors.append("data_status 只能为: ok / partial / unavailable")
    if data["position"] not in PREDICTION_POSITIONS:
        errors.append("position 只能为: 积极观察 / 中性观察 / 防守观察 / 暂不评级")

    coverage = str(data["coverage"])
    if not DAILY_COVERAGE_RE.fullmatch(coverage):
        errors.append("coverage 必须为可复算的精确百分比，例如 75% 或 72.5%")
    else:
        coverage_value = float(coverage[:-1])
        if coverage_value > 100:
            errors.append("coverage 不得超过100%")
        elif coverage_value < 70:
            if data["data_status"] == "ok":
                errors.append("coverage < 70% 时 data_status 必须为 partial 或 unavailable")
            if data["confidence"] == "高":
                errors.append("coverage < 70% 时置信度不得为 高")

    for name in ("sentiment_score", "opportunity_score"):
        value = data[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            errors.append(f"{name} 必须位于 0-100")

    probabilities = data["probabilities"]
    if not isinstance(probabilities, dict):
        errors.append("probabilities 必须是包含 up/side/down 的对象")
    else:
        values = []
        for state in ("up", "side", "down"):
            value = probabilities.get(state)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
                errors.append(f"probabilities.{state} 必须是 0-100 的数值")
            else:
                values.append(float(value))
        if len(values) == 3 and abs(sum(values) - 100.0) > PREDICTION_PROBABILITY_TOLERANCE:
            errors.append(
                f"三态概率合计 {sum(values):.2f} 不合法（应为 100±{PREDICTION_PROBABILITY_TOLERANCE}）"
            )
    return errors


def _rotation_date_tokens(rows):
    """提取 5 日表格第二列的 M月D日 标记，用于校验两张表日期序列一致。"""
    tokens = []
    for row in rows:
        if isinstance(row, (list, tuple)) and len(row) > 1:
            match = ROTATION_DATE_TOKEN.search(str(row[1]))
            tokens.append(match.group(0) if match else None)
        else:
            tokens.append(None)
    return tokens


def _validate_rotation(data):
    """5 日轮动卡自洽校验（对齐 daily/prediction 卡的严格度）。

    - 时间基准、覆盖率、数据状态、置信度必须显式给出；
    - 量能表与情绪表各 5 行，日期序列必须一致；
    - SEI 分项合计必须与 sei_score 一致（容差 0.6）。
    """
    errors = []
    if not isinstance(data["time_basis"], str) or not data["time_basis"].strip():
        errors.append("time_basis 必须是非空字符串（日期 + 星期 + 目标交易日）")
    if data["confidence"] not in DAILY_CONFIDENCE_LEVELS:
        errors.append("confidence 只能为: 高 / 中 / 低 / 数据不足")
    if data["data_status"] not in DAILY_DATA_STATUS:
        errors.append("data_status 只能为: ok / partial / unavailable")
    if not isinstance(data["date_range"], str) or "~" not in data["date_range"]:
        errors.append("date_range 必须包含「起始 ~ 结束」区间")

    coverage = str(data["coverage"])
    if not DAILY_COVERAGE_RE.fullmatch(coverage):
        errors.append("coverage 必须为可复算的精确百分比，例如 75% 或 72.5%")
    else:
        coverage_value = float(coverage[:-1])
        if coverage_value > 100:
            errors.append("coverage 不得超过100%")
        elif coverage_value < 70:
            if data["data_status"] == "ok":
                errors.append("coverage < 70% 时 data_status 必须为 partial 或 unavailable")
            if data["confidence"] == "高":
                errors.append("coverage < 70% 时置信度不得为 高")

    volume = data["volume_5d"]
    sentiment = data["sentiment_5d"]
    for name, rows, min_columns in (("volume_5d", volume, 5), ("sentiment_5d", sentiment, 7)):
        if not isinstance(rows, list) or len(rows) != 5:
            errors.append(f"{name} 必须为 5 行（T-4 至 T）")
            continue
        if any(not isinstance(row, (list, tuple)) or len(row) < min_columns for row in rows):
            errors.append(f"{name} 每行至少 {min_columns} 列")
    if isinstance(volume, list) and isinstance(sentiment, list):
        volume_dates = _rotation_date_tokens(volume)
        sentiment_dates = _rotation_date_tokens(sentiment)
        if len(volume_dates) == 5 and len(sentiment_dates) == 5:
            if any(token is None for token in volume_dates + sentiment_dates):
                errors.append("volume_5d / sentiment_5d 的日期列必须可解析为 M月D日")
            elif volume_dates != sentiment_dates:
                errors.append(
                    "volume_5d 与 sentiment_5d 的日期序列不一致："
                    f"{volume_dates} vs {sentiment_dates}"
                )

    if not isinstance(data["summary"], list) or len(data["summary"]) != 5:
        errors.append("summary 必须为 5 项核心速览")

    breakdown = data["sei_breakdown"]
    if not isinstance(breakdown, list) or len(breakdown) != 3:
        errors.append("sei_breakdown 必须为 3 项子分")
    else:
        parts = []
        for index, row in enumerate(breakdown):
            if not isinstance(row, (list, tuple)) or len(row) < 2:
                errors.append(f"sei_breakdown[{index}] 至少 2 列")
                break
            match = re.search(r"-?\d+(?:\.\d+)?", str(row[1]))
            if not match:
                errors.append(f"sei_breakdown[{index}] 第 2 列必须可解析为数值")
                break
            parts.append(float(match.group(0)))
        if len(parts) == 3:
            sei_score = data["sei_score"]
            if isinstance(sei_score, bool) or not isinstance(sei_score, (int, float)) or not 0 <= sei_score <= 100:
                errors.append("sei_score 必须位于 0-100")
            elif abs(sum(parts) - float(sei_score)) > ROTATION_SEI_TOLERANCE:
                errors.append(
                    f"sei_breakdown 合计 {sum(parts):.2f} 与 sei_score {sei_score} 不一致"
                    f"（容差 {ROTATION_SEI_TOLERANCE}）"
                )

    watchlist = data["watchlist"]
    if not isinstance(watchlist, list) or not watchlist:
        errors.append("watchlist 必须是非空数组")
    return errors


STOCK_ARCHETYPE_MODELS = {
    "sentiment_leader": "sentiment-v1",
    "institutional_trend": "institutional-trend-v1",
    "dividend_value": "dividend-value-v1",
    "event_special": "event-special-v1",
}
STOCK_LOGIC_HEALTH = {"强化", "稳定", "弱化", "证伪", "暂不评级"}
STOCK_STRUCTURE_TIMING = {"吸筹观察", "等待确认", "推进", "过热", "派发警戒", "破位", "暂不评级"}


def validate_report_data(report_type, data):
    if report_type not in REQUIRED_FIELDS:
        raise ValueError("未知报告类型")
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须是对象")
    missing = sorted(key for key in REQUIRED_FIELDS[report_type] if key not in data or data[key] is None or data[key] == "" or data[key] == [])
    if missing:
        raise ValueError("正式报告缺少必要字段: " + ", ".join(missing) + "。请补齐真实数据；如需示例图请显式使用 --demo。")
    if report_type == "daily":
        errors = _validate_daily(data)
        if errors:
            raise ValueError("收盘复盘卡自洽校验失败: " + "；".join(errors))
        return
    if report_type == "prediction":
        errors = _validate_prediction(data)
        if errors:
            raise ValueError("盘前推演卡自洽校验失败: " + "；".join(errors))
        return
    if report_type == "rotation":
        errors = _validate_rotation(data)
        if errors:
            raise ValueError("5日轮动卡自洽校验失败: " + "；".join(errors))
        return
    if report_type != "stock":
        return
    if data["company_risk_status"] not in {"低", "中", "高", "极高", "N/A"}:
        raise ValueError("company_risk_status 只能为: 低 / 中 / 高 / 极高 / N/A")
    if data["hard_gate_status"] not in {"通过", "降级", "事件模式", "失败"}:
        raise ValueError("hard_gate_status 只能为: 通过 / 降级 / 事件模式 / 失败")
    if data["archetype"] not in {"sentiment_leader", "institutional_trend", "dividend_value", "event_special", "N/A"}:
        raise ValueError("archetype 不符合允许枚举")
    if data["data_mode"] not in {"full", "reduced", "event"}:
        raise ValueError("data_mode 只能为: full / reduced / event")
    if data["position_state"] not in {"watching", "holding_profit", "holding_loss", "unknown"}:
        raise ValueError("position_state 不符合允许枚举")
    if not isinstance(data["time_basis"], str) or not data["time_basis"].strip():
        raise ValueError("time_basis 必须是非空字符串（日期 + 星期 + 目标交易日）")
    if data["data_status"] not in DAILY_DATA_STATUS:
        raise ValueError("data_status 只能为: ok / partial / unavailable")
    if data["wyckoff_applicability"] not in {"applicable", "partial", "not_applicable"}:
        raise ValueError("wyckoff_applicability 不符合允许枚举")
    if data["composite_score_status"] not in {"calculated", "not_applicable"}:
        raise ValueError("composite_score_status 只能为: calculated / not_applicable")
    if not isinstance(data["technical_layers_scored"], bool):
        raise ValueError("technical_layers_scored 必须为布尔值")
    if data["logic_health"] not in STOCK_LOGIC_HEALTH:
        raise ValueError("logic_health 只能为: 强化 / 稳定 / 弱化 / 证伪 / 暂不评级")
    if data["structure_timing"] not in STOCK_STRUCTURE_TIMING:
        raise ValueError("structure_timing 只能为: 吸筹观察 / 等待确认 / 推进 / 过热 / 派发警戒 / 破位 / 暂不评级")
    if data["archetype"] != "N/A":
        expected_model = STOCK_ARCHETYPE_MODELS[data["archetype"]]
        if data["model_selected"] != expected_model:
            raise ValueError(
                f"archetype={data['archetype']} 时 model_selected 应为 {expected_model}"
            )
    if data["model_selected"] not in set(STOCK_ARCHETYPE_MODELS.values()) | {"N/A"}:
        raise ValueError("model_selected 不符合允许的模型枚举")
    if data["company_risk_status"] == "高" and data["logic_health"] == "强化":
        raise ValueError("公司风险为「高」时逻辑健康度最高只能为「稳定」")
    if data["company_risk_status"] == "极高" and data["logic_health"] in {"强化", "稳定"}:
        raise ValueError("公司风险为「极高」时不得给出强化/稳定的正向逻辑结论")
    if data["audit_status"] == "未经审计" and data["company_risk_status"] == "低":
        raise ValueError("审计状态为「未经审计」时不得判定公司风险为「低」")
    if data["data_mode"] == "event" and data["wyckoff_applicability"] == "applicable":
        raise ValueError("event 模式不得判定威科夫 applicable")
    expected_gate = {"full": "通过", "reduced": "降级", "event": "事件模式"}[data["data_mode"]]
    if data["hard_gate_status"] != "失败" and data["hard_gate_status"] != expected_gate:
        raise ValueError(f"data_mode={data['data_mode']} 时 hard_gate_status 应为 {expected_gate}")
    if data["hard_gate_status"] == "失败":
        if data["technical_layers_scored"]:
            raise ValueError("数据不可用时 technical_layers_scored 必须为 false")
        if data["composite_score_status"] != "not_applicable":
            raise ValueError("数据不可用时不得计算综合评分")
        if data["structure_timing"] != "暂不评级" or data["confidence_level"] != "数据不足":
            raise ValueError("数据不可用时结构必须暂不评级且证据置信度必须为数据不足")
    if data["data_mode"] in {"reduced", "event"} and data["composite_score_status"] != "not_applicable":
        raise ValueError("reduced/event 模式不得计算综合评分")
    if data["wyckoff_applicability"] == "not_applicable" and "Confirmed" in str(data.get("wyckoff_phase", "")):
        raise ValueError("威科夫不适用时不得输出 Confirmed 阶段")
    coverage = str(data["coverage"])
    if not re.fullmatch(r"(?:100|\d{1,2})(?:\.\d+)?%", coverage):
        raise ValueError("coverage 必须为可复算的精确百分比，例如 75% 或 72.5%")
    coverage_value = float(coverage[:-1])
    if coverage_value > 100:
        raise ValueError("coverage 不得超过100%")
    if coverage_value < 70 and data["confidence_level"] != "数据不足":
        raise ValueError("coverage < 70% 时 confidence_level 必须为「数据不足」")
    if coverage_value < 70 and data["data_status"] == "ok":
        raise ValueError("coverage < 70% 时 data_status 必须为 partial 或 unavailable")
    if 70 <= coverage_value < 85 and data["confidence_level"] == "高":
        raise ValueError("coverage 70%–84% 时 confidence_level 最高为「中」")
    if not data["technical_layers_scored"] and data["composite_score_status"] == "calculated":
        raise ValueError("technical_layers_scored=false 时不得计算综合评分")
    breakdown = data["coverage_breakdown"]
    if not isinstance(breakdown, list) or len(breakdown) < 7:
        raise ValueError("coverage_breakdown 必须覆盖全部7个数据组")
    expected_groups = (
        "复权行情", "市场与行业基准", "板块归属", "公告与催化",
        "财务质量", "治理与重大风险", "目标位与流动性",
    )
    for index, expected in enumerate(expected_groups):
        if index >= len(breakdown):
            break
        row = breakdown[index]
        if not isinstance(row, (list, tuple)) or not str(row[0]).strip().startswith(expected):
            raise ValueError(f"coverage_breakdown[{index}] 数据组应为「{expected}」")
    try:
        planned = [float(str(row[1]).rstrip("%")) for row in breakdown]
        obtained = [float(str(row[2]).rstrip("%")) for row in breakdown]
        if any(len(row) < 5 for row in breakdown):
            raise ValueError
    except (IndexError, TypeError, ValueError):
        raise ValueError("coverage_breakdown 每行必须包含数据组、计划权重、取得权重、证据编号和缺失项")
    if abs(sum(planned) - 100) > 0.01 or abs(sum(obtained) - coverage_value) > 0.01:
        raise ValueError("coverage 与 coverage_breakdown 权重不一致")
    if data["audit_status"] not in {"标准无保留", "保留", "否定", "无法表示", "未经审计", "N/A"}:
        raise ValueError("audit_status 不符合允许的审计状态枚举")
    if not isinstance(data["pledge_details"], list) or len(data["pledge_details"]) < 2:
        raise ValueError("pledge_details 必须同时包含两类质押比例")
    if not isinstance(data["next_review_triggers"], list) or len(data["next_review_triggers"]) < 2:
        raise ValueError("next_review_triggers 至少包含两个可观察的复核条件")
