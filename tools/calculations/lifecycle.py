"""板块生命周期状态的唯一规范映射。

SEI 分档、生命周期状态机、资金跷跷板矩阵、评估台账必须使用同一套规范状态，
否则「启动」与「启动期」、「高位分歧」与「分歧」会被误判为互相冲突。
"""

LIFECYCLE_STATES = ("启动", "强化", "加速", "分歧", "弱化", "退潮")

# 别名 -> 规范状态。测试可直接引用本表验证覆盖度。
LIFECYCLE_ALIASES = {
    "启动": "启动",
    "启动期": "启动",
    "形成": "启动",
    "潜伏": "启动",
    "healthy": "启动",
    "start": "启动",
    "launch": "启动",
    "initiation": "启动",
    "强化": "强化",
    "强化期": "强化",
    "strengthen": "强化",
    "strengthening": "强化",
    "reinforce": "强化",
    "加速": "加速",
    "加速期": "加速",
    "扩散": "加速",
    "acceleration": "加速",
    "accelerate": "加速",
    "accelerating": "加速",
    "分歧": "分歧",
    "分歧期": "分歧",
    "高位分歧": "分歧",
    "divergence": "分歧",
    "diverging": "分歧",
    "divergent": "分歧",
    "弱化": "弱化",
    "弱化期": "弱化",
    "declining": "弱化",
    "decline": "弱化",
    "weakening": "弱化",
    "weaken": "弱化",
    "退潮": "退潮",
    "退潮期": "退潮",
    "衰退": "退潮",
    "衰竭期": "退潮",
    "exhausted": "退潮",
    "exhaustion": "退潮",
    "retreat": "退潮",
    "retreating": "退潮",
    "fade": "退潮",
    "fading": "退潮",
}


def normalize_lifecycle_state(value):
    """把任意别名归一化为规范状态；无法识别时返回 None（绝不猜测）。"""
    if value is None or not isinstance(value, str):
        return None
    token = value.strip()
    if not token:
        return None
    canonical = LIFECYCLE_ALIASES.get(token)
    if canonical is not None:
        return canonical
    canonical = LIFECYCLE_ALIASES.get(token.lower())
    if canonical is not None:
        return canonical
    # 「启动期 / 衰竭期」等带「期」写法：先剥离后缀再查一次别名表。
    if token.endswith("期"):
        base = token[:-1].strip()
        if base in LIFECYCLE_STATES:
            return base
        canonical = LIFECYCLE_ALIASES.get(base) or LIFECYCLE_ALIASES.get(base.lower())
        if canonical is not None:
            return canonical
    return None
