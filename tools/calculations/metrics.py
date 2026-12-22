"""预测评估纯函数。"""

import math

from tools.probability_contract import STATES, probability_scale

from .common import result


# 三分类误差平方和取值 0–2；除以 K-1 归一化到 0–1，均匀基线为 1/3。
# v1 直接输出 0–2 的平方和却套用二值 Brier 的 0.15/0.25 评级阈值，恒判「差」。
BRIER_FORMULA_VERSION = "multiclass-brier-v2"
BRIER_NORMALIZER = float(len(STATES) - 1)
BRIER_UNIFORM_BASELINE = 1.0 / len(STATES)

BRIER_GRADE_GOOD = 0.15
BRIER_GRADE_FAIR = 0.25


def brier_grade(score):
    """归一化 Brier 的评级；非法分数返回 N/A。"""
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return "N/A"
    return "优" if score < BRIER_GRADE_GOOD else "良" if score < BRIER_GRADE_FAIR else "差"


def calculate_multiclass_brier(probabilities, actual_state, input_snapshot_id=None):
    """归一化三分类 Brier：Brier = Σ_c(f_c - o_c)^2 / (K-1)，K=3，取值 0–1。

    低于均匀基线 1/3 才算有信息量。概率分布不合法（合计非 100/1、越界、
    非数值）一律返回 N/A，不再把非概率向量硬算成一个看似有效的分数。
    """
    if (
        actual_state not in STATES
        or not isinstance(probabilities, dict)
        or any(state not in probabilities for state in STATES)
    ):
        return result("N/A", BRIER_FORMULA_VERSION, input_snapshot_id,
                      ["probabilities_or_actual"], "unavailable")
    scale, error = probability_scale([probabilities[state] for state in STATES])
    if error:
        return result("N/A", BRIER_FORMULA_VERSION, input_snapshot_id,
                      ["invalid_probability_distribution"], "unavailable")
    raw = sum(
        (probabilities[state] / scale - (1.0 if state == actual_state else 0.0)) ** 2
        for state in STATES
    )
    score = raw / BRIER_NORMALIZER
    return result(round(score, 8), BRIER_FORMULA_VERSION, input_snapshot_id,
                  normalized=True, raw_squared_error=round(raw, 8),
                  uniform_baseline=round(BRIER_UNIFORM_BASELINE, 8), grade=brier_grade(score))


def calculate_interval_score(lower, upper, actual, alpha=0.2, input_snapshot_id=None):
    """计算 Winkler 区间评分（越小越好）并返回 `covered`；上下界倒置或 alpha 越界抛 ValueError。"""
    if upper < lower or not 0 < alpha < 1:
        raise ValueError("区间上下界或 alpha 非法")
    score = upper - lower
    if actual < lower:
        score += 2 / alpha * (lower - actual)
    elif actual > upper:
        score += 2 / alpha * (actual - upper)
    return result(round(score, 8), "interval-score-winkler-v1", input_snapshot_id, covered=lower <= actual <= upper)


def calculate_topk_metrics(predicted, actual, k=3, input_snapshot_id=None):
    """计算 Top-K 命中数、精确率、召回率与是否至少命中一次（空集合时对应比率为 0.0）。"""
    predicted, actual = list(predicted)[:k], set(actual)
    hits = sum(item in actual for item in predicted)
    value = {"hits": hits, "precision": hits / len(predicted) if predicted else 0.0, "recall": hits / len(actual) if actual else 0.0, "any_hit": hits > 0}
    return result(value, "topk-metrics-v1", input_snapshot_id)


def calculate_ndcg(predicted, relevance, k=None, input_snapshot_id=None):
    """按给定相关性得分计算 NDCG@k；理想 DCG 为 0 时返回 0.0。"""
    ranked = list(predicted)[:k]
    dcg = sum((2 ** relevance.get(item, 0) - 1) / math.log2(index + 2) for index, item in enumerate(ranked))
    ideal = sorted(relevance.values(), reverse=True)[:len(ranked)]
    idcg = sum((2 ** score - 1) / math.log2(index + 2) for index, score in enumerate(ideal))
    return result(round(dcg / idcg, 8) if idcg else 0.0, "ndcg-v1", input_snapshot_id)


def calculate_lifecycle_accuracy(predicted, actual, input_snapshot_id=None):
    """计算等长非空生命周期序列的逐项准确率；序列为空或不等长时返回 `N/A`（unavailable）。"""
    if len(predicted) != len(actual) or not predicted:
        return result("N/A", "lifecycle-accuracy-v1", input_snapshot_id, ["aligned_nonempty_sequences"], "unavailable")
    hits = sum(left == right for left, right in zip(predicted, actual))
    return result(round(hits / len(predicted), 8), "lifecycle-accuracy-v1", input_snapshot_id, hits=hits, total=len(predicted))


def calculate_calibration_curve(probabilities, outcomes, bins=10, input_snapshot_id=None):
    """分箱计算预测概率与实测频率（自动兼容 0–1 与 0–100 量纲）；样本无效时返回 `N/A`。"""
    if len(probabilities) != len(outcomes) or not probabilities:
        return result("N/A", "calibration-curve-v1", input_snapshot_id, ["aligned_nonempty_samples"], "unavailable")
    buckets = [[] for _ in range(bins)]
    scale = 100.0 if any(p > 1.0 for p in probabilities) else 1.0
    for probability, outcome in zip(probabilities, outcomes):
        prob = min(1.0, max(0.0, float(probability) / scale))
        index = min(bins - 1, max(0, int(prob * bins)))
        buckets[index].append((prob, 1.0 if outcome else 0.0))
    curve = []
    for index, bucket in enumerate(buckets):
        if bucket:
            curve.append({"bin": index, "count": len(bucket), "predicted": round(sum(item[0] for item in bucket) / len(bucket), 8), "observed": round(sum(item[1] for item in bucket) / len(bucket), 8)})
    return result(curve, "calibration-curve-v1", input_snapshot_id)
