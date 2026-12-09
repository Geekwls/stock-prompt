import unittest

from tools.calculations.market import (
    calculate_atr_state,
    calculate_bayesian_posterior,
    calculate_opportunity_score,
    calculate_price_range,
)
from tools.calculations.lifecycle import LIFECYCLE_ALIASES, LIFECYCLE_STATES, normalize_lifecycle_state
from tools.calculations.metrics import calculate_interval_score, calculate_multiclass_brier, calculate_ndcg
from tools.calculations.sector import (
    calculate_capital_continuity,
    calculate_lifecycle_state,
    calculate_sector_exhaustion,
)
from tools.calculations.stock import calculate_relative_strength, calculate_risk_reward, validate_stock_hard_gate


class MarketCalculationsTest(unittest.TestCase):
    def test_atr_boundaries_match_skill_contract(self):
        self.assertEqual(calculate_atr_state(100.3, 100, 1)["value"], "up")
        self.assertEqual(calculate_atr_state(99.701, 100, 1)["value"], "side")
        self.assertEqual(calculate_atr_state(99.7, 100, 1)["value"], "down")
        self.assertEqual(calculate_atr_state(101, 100, 0)["status"], "unavailable")

    def test_bayesian_update_normalizes_and_caps(self):
        output = calculate_bayesian_posterior(
            {"up": 60, "side": 30, "down": 10},
            [{"up": 10, "side": 0.5, "down": 0.1}],
        )
        self.assertAlmostEqual(sum(output["value"].values()), 100.0)
        self.assertLessEqual(output["value"]["up"], 80.0)

    def test_preopen_and_close_opportunity_are_distinct(self):
        preopen = calculate_opportunity_score(
            {"up": 60, "side": 30, "down": 10}, 8, 4, 80, 90, 20, coverage=100,
        )
        close = calculate_opportunity_score(80, mainline_quality=70, capital_continuity=90, mode="close", coverage=100)
        self.assertEqual(preopen["formula_version"], "opportunity-preopen-v2")
        self.assertEqual(close["value"], 79.0)
        self.assertEqual(calculate_opportunity_score(80, mainline_quality=70, capital_continuity=90, mode="close", brake_flags=4, coverage=100)["value"], 35.0)

    def test_price_range(self):
        legacy = calculate_price_range(100, 2)
        for key, expected in (("r1", 101.6), ("s1", 98.4), ("r2", 103.0), ("s2", 97.0)):
            self.assertEqual(legacy["value"][key], expected)
        self.assertEqual(legacy["value"]["pivot"], "N/A")
        self.assertIn("pivot_ohlc", legacy["missing"])

    def test_pivot_from_ohlc_then_previous_close(self):
        ohlc = calculate_price_range(price=100, atr14=2, high=103, low=97, previous_close=99)
        self.assertEqual(ohlc["value"]["pivot"], 100.0)
        self.assertEqual(ohlc["value"]["pivot_basis"], "ohlc_typical_price")
        self.assertEqual(ohlc["missing"], [])

        prev = calculate_price_range(price=100, atr14=2, previous_close=99)
        self.assertEqual(prev["value"]["pivot"], 99.0)
        self.assertEqual(prev["value"]["pivot_basis"], "previous_close")

        # ma5/ma20 与 current_price 兼容，但不得顶替 Pivot。
        legacy_alias = calculate_price_range(current_price=100, atr14=2, ma5=99, ma20=98)
        self.assertEqual(legacy_alias["value"]["r1"], 101.6)
        self.assertEqual(legacy_alias["value"]["pivot"], "N/A")
        self.assertIn("pivot_ohlc", legacy_alias["missing"])

    def test_intraday_s2_differs_from_daily_s2(self):
        res = calculate_price_range(price=100, atr14=2, high=103, low=97, intraday_atr14=0.5)
        self.assertEqual(res["value"]["s2"], 97.0)
        self.assertEqual(res["value"]["intraday_s2"], 99.25)
        self.assertEqual(res["value"]["intraday_r2"], 100.75)
        self.assertNotEqual(res["value"]["s2"], res["value"]["intraday_s2"])
        self.assertNotIn("intraday_s2", calculate_price_range(price=100, atr14=2)["value"])

    def test_lifecycle_aliases_and_state_transitions(self):
        for value, expected in (
            ("启动", "启动"), ("启动期", "启动"), ("高位分歧", "分歧"),
            ("衰竭期", "退潮"), ("retreat", "退潮"), ("healthy", "启动"),
            ("divergence", "分歧"), ("exhausted", "退潮"), ("declining", "弱化"),
            ("fade", "退潮"),
        ):
            self.assertEqual(normalize_lifecycle_state(value), expected, value)
        self.assertIsNone(normalize_lifecycle_state("未知阶段"))
        self.assertIsNone(normalize_lifecycle_state(None))
        self.assertEqual(set(LIFECYCLE_STATES), set(LIFECYCLE_ALIASES.values()))
        # 规范状态与带「期」写法转移一致。
        self.assertEqual(
            calculate_lifecycle_state("分歧", accepted=True)["value"],
            calculate_lifecycle_state("高位分歧", accepted=True)["value"],
        )
        self.assertEqual(calculate_lifecycle_state("启动", retreat=True)["value"], "退潮期")


class SectorAndStockCalculationsTest(unittest.TestCase):
    def test_capital_continuity_and_small_sample_degrade(self):
        self.assertEqual(calculate_capital_continuity(1.2, 0.25, 4)["value"], 90.0)
        self.assertEqual(calculate_capital_continuity(1.2, 25.0, 4)["value"], 90.0)
        degraded = calculate_capital_continuity(0.8, 0.1, 2)
        self.assertEqual(degraded["value"], 80.0)
        self.assertEqual(degraded["status"], "partial")

    def test_sector_exhaustion(self):
        output = calculate_sector_exhaustion(30, 20, 15)
        self.assertEqual(output["value"], 65.0)
        self.assertEqual(output["state"], "exhausted")

    def test_stock_gate_rs_and_risk_reward(self):
        self.assertTrue(validate_stock_hard_gate(120, True, True, True)["value"])
        self.assertFalse(validate_stock_hard_gate(80, True, True, False)["value"])
        stock = list(range(100, 121))
        benchmark = list(range(100, 121))
        industry = list(range(100, 121))
        self.assertEqual(calculate_relative_strength(stock, benchmark, industry, windows=(5,))["value"]["5"]["vs_benchmark"], 0.0)
        self.assertAlmostEqual(calculate_risk_reward(100, 95, [112, 120], friction=1)["value"], 11 / 6, places=6)


class MetricCalculationsTest(unittest.TestCase):
    def test_brier_is_normalized_to_zero_one(self):
        """三分类平方和 0–2 必须除以 K-1 归一化；0.26 的原始平方和 -> 0.13。"""
        outcome = calculate_multiclass_brier({"up": 60, "side": 30, "down": 10}, "up")
        self.assertAlmostEqual(outcome["value"], 0.13)
        self.assertEqual(outcome["formula_version"], "multiclass-brier-v2")
        self.assertTrue(outcome["normalized"])
        self.assertAlmostEqual(outcome["uniform_baseline"], 1 / 3, places=6)

    def test_brier_rejects_invalid_probability_distribution(self):
        """合计非 100/1 的概率向量不得被硬算成分数。"""
        for probs in (
            {"up": 0.4, "side": 0.4, "down": 0.4},
            {"up": 60, "side": 30, "down": 5},
            {"up": "x", "side": 30, "down": 10},
        ):
            outcome = calculate_multiclass_brier(probs, "up")
            self.assertEqual(outcome["value"], "N/A")
            self.assertEqual(outcome["status"], "unavailable")

    def test_interval_and_ndcg(self):
        self.assertEqual(calculate_interval_score(90, 110, 100)["value"], 20)
        self.assertEqual(calculate_ndcg(["a", "b"], {"a": 3, "b": 1})["value"], 1.0)


if __name__ == "__main__":
    unittest.main()
