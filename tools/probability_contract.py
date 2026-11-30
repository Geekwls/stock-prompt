"""三态概率的单一事实源：量纲判定、合计校验与显式归一化。

所有写入路径（评估台账、Artifact、机会函数）与读取路径（Brier 评估）
必须共用本模块，避免「台账打印 [OK]、Artifact 却拒绝落盘」这类静默漂移。

口径：
- 百分制 0–100，合计 100 ± SUM_TOLERANCE；
- 0–1 制仅用于确定性纯函数入参，合计 1 ± UNIT_TOLERANCE；
- 非法概率一律拒绝，禁止静默归一化（归一化只能由用户显式授权）。
"""

STATES = ("up", "side", "down")

# 百分制下允许的合计绝对误差；0-1 制按比例换算。
SUM_TOLERANCE = 0.05
UNIT_TOLERANCE = SUM_TOLERANCE / 100.0


def probability_scale(values, allow_unit_scale=True):
    """判定概率量纲并校验合计。

    返回 (scale, error)：scale 为 100.0（百分制）或 1.0（0-1 制）；
    非法输入返回 (None, 人话错误)，调用方必须拒绝而不是继续计算。
    """
    if not isinstance(values, (list, tuple)) or len(values) != len(STATES):
        return None, "概率必须包含 up/side/down 三项"
    if any(
        value is None
        or not isinstance(value, (int, float))
        or isinstance(value, bool)
        or value < 0
        or value > 100
        for value in values
    ):
        return None, "概率必须是 0-100 的非负数"
    total = float(sum(values))
    if abs(total - 100.0) <= SUM_TOLERANCE:
        return 100.0, None
    if allow_unit_scale and abs(total - 1.0) <= UNIT_TOLERANCE:
        return 1.0, None
    expected = f"100±{SUM_TOLERANCE}"
    if allow_unit_scale:
        expected += f" 或 1±{UNIT_TOLERANCE}"
    return None, (
        f"三态概率合计 {total:.4f} 不合法（应为 {expected}）；"
        "禁止静默归一化，请修正输入或显式使用归一化开关"
    )


def validate_probability_object(probabilities):
    """Artifact 校验口径：dict + 百分制 + 合计 100。返回错误列表。"""
    if not isinstance(probabilities, dict):
        return ["probabilities 必须是包含 up/side/down 的对象"]
    _, error = probability_scale(
        [probabilities.get(state) for state in STATES], allow_unit_scale=False
    )
    return [error] if error else []


def normalize_probabilities(values):
    """显式归一化到百分制；仅允许在用户显式授权时调用。"""
    if any(
        value is None
        or not isinstance(value, (int, float))
        or isinstance(value, bool)
        or value < 0
        for value in values
    ):
        return None
    total = float(sum(values))
    if total <= 0:
        return None
    return {
        state: round(float(value) * 100.0 / total, 2)
        for state, value in zip(STATES, values)
    }
