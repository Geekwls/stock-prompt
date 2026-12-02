"""数据层门禁的唯一事实源。

所有 Artifact 镜像、MCP 上下文聚合与 Agent 工具都必须复用本模块的口径：
数据状态缺失/非法一律视为 unavailable；覆盖率未知、band 缺失或覆盖率低于
70% 时禁止输出精确概率、机会分与量化分，不得补造数据。
"""

DATA_STATUS_VALUES = ("ok", "partial", "unavailable")

# 低覆盖 band（含未知与空值）：命中任一项即禁止精确值。
LOW_COVERAGE_BANDS = {"low", "insufficient", "unknown", "n/a", "na", ""}

# 合法的非低覆盖 band；其余一律归一为 unknown。
VALID_COVERAGE_BANDS = {"high", "medium"}

MIN_PRECISE_COVERAGE_PERCENT = 70.0


def normalize_data_status(value) -> str:
    """把缺失/非法 data_status 归一为 unavailable。"""
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in DATA_STATUS_VALUES:
            return normalized
    return "unavailable"


def coverage_percent(record) -> str:
    """返回 "N/A" 或 "x%"；无法解析、越界或空值一律 "N/A"。"""
    raw = record.get("coverage") if isinstance(record, dict) else None
    if raw is None or raw == "" or str(raw).strip().lower() in {"n/a", "na", "unknown", "none"}:
        return "N/A"
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if 0 <= val <= 100:
            return f"{int(val)}%" if val == int(val) else f"{round(val, 2)}%"
        return "N/A"
    coverage = str(raw).strip()
    if coverage.endswith("%"):
        coverage = coverage[:-1].strip()
    try:
        val = float(coverage)
    except (TypeError, ValueError):
        return "N/A"
    if 0 <= val <= 100:
        return f"{int(val)}%" if val == int(val) else f"{round(val, 2)}%"
    return "N/A"


def _coverage_value(record):
    text = coverage_percent(record)
    if not text.endswith("%"):
        return None
    try:
        return float(text[:-1])
    except ValueError:
        return None


def normalize_coverage_band(value) -> str:
    """把缺失/N/A/非法 band 归一为 unknown。"""
    if value is None:
        return "unknown"
    band = str(value).strip().lower()
    if not band or band in {"n/a", "na", "none", "null", "-"}:
        return "unknown"
    if band in VALID_COVERAGE_BANDS or band in {"low", "insufficient"}:
        return band
    return "unknown"


def is_low_coverage(record) -> bool:
    """band 低覆盖、覆盖率未知/解析失败或低于 70% 时返回 True。"""
    if normalize_coverage_band(record.get("coverage_band") if isinstance(record, dict) else None) in LOW_COVERAGE_BANDS:
        return True
    value = _coverage_value(record)
    if value is None:
        return True
    return value < MIN_PRECISE_COVERAGE_PERCENT


def allow_precise_values(record) -> bool:
    """仅当 data_status=ok、覆盖率>=70% 且 band 非低覆盖时允许精确值。"""
    return (
        normalize_data_status(record.get("data_status") if isinstance(record, dict) else None) == "ok"
        and not is_low_coverage(record)
    )


def precision_suppression_reason(record) -> str:
    """返回精确值被抑制的中文可读原因，供 missing 列表使用。"""
    if normalize_data_status(record.get("data_status") if isinstance(record, dict) else None) != "ok":
        return "precise_values_suppressed_data_status_unavailable"
    if normalize_coverage_band(record.get("coverage_band") if isinstance(record, dict) else None) in LOW_COVERAGE_BANDS:
        return "precise_values_suppressed_unknown_coverage_band"
    if _coverage_value(record) is None:
        return "precise_values_suppressed_unknown_coverage"
    return "precise_values_suppressed_low_coverage"
