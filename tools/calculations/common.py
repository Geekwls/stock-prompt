"""计算结果公共封装。"""


def clamp(value, lower=0.0, upper=100.0):
    return max(lower, min(upper, float(value)))


def result(value, formula_version, input_snapshot_id=None, missing=None, status=None, **details):
    missing = sorted(set(missing or []))
    if status is None:
        status = "complete" if not missing else "partial"
    payload = {
        "value": value,
        "formula_version": formula_version,
        "input_snapshot_id": input_snapshot_id or "N/A",
        "missing": missing,
        "status": status,
    }
    payload.update(details)
    return payload


def require_range(name, value, lower=0.0, upper=100.0):
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lower <= value <= upper:
        raise ValueError(f"{name} 必须在 {lower}–{upper} 之间")


def coerce_percent(name, value, lower=0.0, upper=100.0):
    """把百分比入参归一为 float：接受数值与 '85%' / '85' 字符串。

    Handoff、Artifact 与报告里的 coverage 一律是百分比字符串（如 "85%"），
    此处同时接受百分比字符串与数值，避免跨层透传抛 ValueError。非法值仍按 require_range 拒绝。
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            text = text[:-1].strip()
        try:
            value = float(text)
        except ValueError as exc:
            raise ValueError(f"{name} 必须是 {lower}–{upper} 之间的数值或百分比字符串") from exc
    require_range(name, value, lower, upper)
    return float(value)

