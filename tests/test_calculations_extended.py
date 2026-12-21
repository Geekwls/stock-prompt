import unittest

from tools.calculations.market import (
    calculate_fake_positive_candle,
    calculate_market_divergence_index,
    calculate_market_sentiment_score,
    calculate_opportunity_score,
    calculate_price_range,
    calculate_sentiment_subscores,
    calculate_tactical_position_budget,
)
from tools.calculations.metrics import calculate_calibration_curve
from tools.calculations.sector import calculate_5d_sentiment_score, calculate_capital_continuity, calculate_sector_exhaustion
from tools.calculations.stock import calculate_price_position, calculate_relative_strength, calculate_risk_reward, validate_stock_hard_gate


class CalculationAliasesTest(unittest.TestCase):
    def test_market_sentiment_weighting_missing_audit_and_cap(self):
        self.assertEqual(
            calculate_market_sentiment_score(60, 70, 60, 65, 75, divergence_penalty=0.0, divergence_cap=False)["value"],
            65.25,
        )
        capped = calculate_market_sentiment_score(
            90, 90, 90, 90, 90, volume_dev=-5, up_ratio=60,
            divergence_penalty=0.0, divergence_cap=False,
        )
        self.assertEqual(capped["value"], 60.0)
        self.assertTrue(capped["cap_applied"])
        partial = calculate_market_sentiment_score(
            breadth_score=80, limit_score=60, divergence_penalty=0.0, divergence_cap=False,
        )
        self.assertEqual(partial["status"], "unavailable")
        self.assertEqual(partial["value"], "N/A")
        self.assertIn("amount_score", partial["missing"])
        allowed = calculate_market_sentiment_score(
            80, 70, 60, 65, amount_score=None, divergence_penalty=0.0, divergence_cap=False,
        )
        self.assertEqual(allowed["status"], "partial")

    def test_sentiment_requires_explicit_divergence_wiring(self):
        """漏传撕裂回灌参数必须返回 N/A，不得静默输出未扣分的原始加权分。"""
        for kwargs in ({}, {"divergence_penalty": 20.0}, {"divergence_cap": True}):
            res = calculate_market_sentiment_score(90, 90, 90, 90, 90, **kwargs)
            self.assertEqual(res["status"], "unavailable")
            self.assertEqual(res["value"], "N/A")
            self.assertTrue(any(name.startswith("divergence_") for name in res["missing"]))

    def test_sentiment_accepts_percentage_string_coverage(self):
        res = calculate_market_sentiment_score(
            90, 90, 90, 90, 90, coverage="85%", divergence_penalty=0.0, divergence_cap=False,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["coverage"], 85.0)

    def test_sentiment_divergence_penalty_and_cap(self):
        base = calculate_market_sentiment_score(90, 90, 90, 90, 90, divergence_penalty=0.0, divergence_cap=False)
        self.assertEqual(base["value"], 90.0)
        with_penalty = calculate_market_sentiment_score(
            90, 90, 90, 90, 90, divergence_penalty=20, divergence_cap=False
        )
        self.assertEqual(with_penalty["value"], 70.0)
        self.assertEqual(with_penalty["divergence_penalty_applied"], 20.0)
        self.assertFalse(with_penalty["divergence_cap_applied"])
        capped = calculate_market_sentiment_score(
            90, 90, 90, 90, 90, divergence_penalty=15, divergence_cap=True
        )
        self.assertEqual(capped["value"], 60.0)
        self.assertTrue(capped["divergence_cap_applied"])
        # 先扣撕裂分，再统一封顶：90 - 20 = 70 -> min(70, 60) = 60，不得叠加成 40。
        shrinking = calculate_market_sentiment_score(
            90, 90, 90, 90, 90, volume_dev=-5, up_ratio=60,
            divergence_penalty=20, divergence_cap=True,
        )
        self.assertEqual(shrinking["value"], 60.0)
        self.assertTrue(shrinking["cap_applied"])
        self.assertTrue(shrinking["shrinking_cap_applied"])
        self.assertTrue(shrinking["unified_cap_applied"])
        with self.assertRaisesRegex(ValueError, "divergence_penalty"):
            calculate_market_sentiment_score(90, 90, 90, 90, 90, divergence_penalty=21)

    def test_end_to_end_divergence_wiring(self):
        """撕裂指数输出必须可直接透传情绪总分，且报告分 <=60。"""
        divergence = calculate_market_divergence_index(
            index_pct=0.45, breadth_ratio=24.5, median_pct=-1.8, fake_positive_trap=False,
        )
        self.assertEqual(divergence["value"]["divergence_type"], "extreme_polarization")
        sentiment = calculate_market_sentiment_score(
            90, 90, 90, 90, 90,
            divergence_penalty=divergence["value"]["score_penalty"],
            divergence_cap=divergence["value"]["cap_applied"],
        )
        self.assertEqual(sentiment["value"], 60.0)
        self.assertEqual(sentiment["divergence_penalty_applied"], 20.0)
        self.assertTrue(sentiment["divergence_cap_applied"])
        # 同义键可直接 ** 透传别名语义。
        self.assertEqual(divergence["value"]["divergence_penalty"], 20.0)
        self.assertTrue(divergence["value"]["divergence_cap"])
        # 已校准值可由调用方覆盖。
        overridden = calculate_market_divergence_index(
            index_pct=0.8, breadth_ratio=70, median_pct=1.2, fake_positive_trap=False,
            score_penalty=12.0, cap_applied=True,
        )
        self.assertEqual(overridden["value"]["score_penalty"], 12.0)
        self.assertTrue(overridden["value"]["cap_applied"])
        # severe_divergence 是历史别名，与规范值等价。
        self.assertEqual(
            calculate_tactical_position_budget(
                sentiment_total=60, market_regime="S4", divergence_level="severe_divergence"
            )["value"]["max_position_cap"],
            calculate_tactical_position_budget(
                sentiment_total=60, market_regime="S4", divergence_level="extreme_polarization"
            )["value"]["max_position_cap"],
        )

    def test_divergence_requires_core_inputs_and_flags_unverified_trap(self):
        self.assertEqual(calculate_market_divergence_index()["status"], "unavailable")
        unverified = calculate_market_divergence_index(index_pct=0.4, breadth_ratio=45, median_pct=-0.3)
        self.assertEqual(unverified["status"], "partial")
        self.assertTrue(unverified["value"]["trap_unverified"])
        self.assertIn("fake_positive_evidence", unverified["missing"])

    def test_fake_positive_candle_is_deterministic(self):
        trap = calculate_fake_positive_candle(
            open_price=3950, high=3975, low=3930, close=3940, previous_close=3932,
        )
        self.assertTrue(trap["value"]["is_fake_positive"])
        self.assertFalse(trap["value"]["is_fake_positive_trap"])  # 回落 0.89% < 1.5%，实体 -0.25% > -0.5%
        deep = calculate_fake_positive_candle(
            open_price=3990, high=3995, low=3920, close=3935, previous_close=3932,
        )
        self.assertTrue(deep["value"]["is_fake_positive_trap"])
        self.assertEqual(calculate_fake_positive_candle()["status"], "unavailable")

    def test_real_bullish_candle_with_pullback_is_not_fake_positive_trap(self):
        """真实阳线即使自高点回落 ≥1.5%，K 线审计的 fake_positive_trap=False 必须被尊重。"""
        candle = calculate_fake_positive_candle(
            open_price=3900.0, high=4020.0, low=3890.0, close=3960.0, previous_close=3932.0,
        )
        self.assertFalse(candle["value"]["is_fake_positive"])
        self.assertFalse(candle["value"]["is_fake_positive_trap"])
        self.assertGreaterEqual(candle["value"]["intraday_pullback_pct"], 1.5)

        divergence = calculate_market_divergence_index(
            index_pct=0.8, breadth_ratio=70.0, median_pct=1.0,
            fake_positive_trap=candle["value"]["is_fake_positive_trap"],
            intraday_pullback_pct=candle["value"]["intraday_pullback_pct"],
        )
        self.assertEqual(divergence["value"]["divergence_type"], "healthy_broad_rise")
        self.assertEqual(divergence["value"]["score_penalty"], 0.0)
        self.assertFalse(divergence["value"]["cap_applied"])

        # 仅在完全没有显式陷阱判定时，才允许用回落幅度做历史兼容回退。
        legacy = calculate_market_divergence_index(
            index_pct=0.8, breadth_ratio=70.0, median_pct=1.0,
            intraday_pullback_pct=candle["value"]["intraday_pullback_pct"],
        )
        self.assertEqual(legacy["value"]["divergence_type"], "fake_positive_trap")
        self.assertEqual(legacy["value"]["score_penalty"], 15.0)
        self.assertTrue(legacy["value"]["cap_applied"])

    def test_sentiment_subscores_mapping(self):
        res = calculate_sentiment_subscores(
            up_ratio=58, premium=2.4, promotion=55, break_rate=18, volume_dev=16,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["breadth_score"], 58.0)
        self.assertEqual(res["value"]["limit_score"], 74.0)
        self.assertEqual(res["value"]["ladder_score"], 68.75)
        self.assertEqual(res["value"]["blown_score"], 64.0)
        self.assertEqual(res["value"]["amount_score"], 90.0)
        partial = calculate_sentiment_subscores(up_ratio=58)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["value"]["scored_weight"], 25.0)
        self.assertEqual(calculate_sentiment_subscores()["status"], "unavailable")

    def test_market_and_sector_aliases(self):
        opportunity = calculate_opportunity_score(p_up=36, p_side=48, p_down=16, space_up=.7, space_down=.72, mainline_quality=80, capital_continuity=75, crowding=35, coverage=100)
        self.assertIsInstance(opportunity["value"], float)
        self.assertEqual(calculate_opportunity_score(sentiment_score=80, mainline_quality=70, capital_continuity=90, mode="close", coverage=100)["value"], 79.0)
        self.assertEqual(calculate_price_range(current_price=100, atr14=2, ma5=99)["value"]["r1"], 101.6)
        self.assertEqual(calculate_capital_continuity(turnover_ratio=1.2, blown_ratio=.25)["value"], 90.0)
        self.assertEqual(calculate_sector_exhaustion(price_divergence=30, relay_risk=20, capital_overflow=15)["value"], 65.0)

    def test_opportunity_score_probability_guards(self):
        with self.assertRaisesRegex(ValueError, "三态概率合计必须为 100"):
            calculate_opportunity_score(p_up=60, p_side=50, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60, coverage=100)
        with self.assertRaisesRegex(ValueError, "三态概率合计必须为 100"):
            calculate_opportunity_score(probabilities={"up": 60, "side": 50}, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60, coverage=100)
        with self.assertRaisesRegex(ValueError, "三态概率合计必须为 100"):
            calculate_opportunity_score(p_up=60, p_side=30, p_down=20, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60, coverage=100)
        derived = calculate_opportunity_score(p_up=60, p_side=30, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60, crowding=30, coverage=100)
        self.assertEqual(derived["status"], "complete")
        self.assertEqual(derived["missing"], [])
        single = calculate_opportunity_score(p_up=60, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60, crowding=30, coverage=100)
        self.assertEqual(single["status"], "partial")
        self.assertIn("direction", single["missing"])

    def test_opportunity_score_requires_coverage(self):
        missing_coverage = calculate_opportunity_score(p_up=60, p_side=30, p_down=10, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60)
        self.assertEqual(missing_coverage["status"], "unavailable")
        self.assertIn("coverage", missing_coverage["missing"])
        low_coverage = calculate_opportunity_score(p_up=60, p_side=30, p_down=10, space_up=10, space_down=10, mainline_quality=60, capital_continuity=60, coverage=65)
        self.assertEqual(low_coverage["status"], "unavailable")

    def test_five_day_sentiment(self):
        self.assertAlmostEqual(calculate_5d_sentiment_score([50, 65, 55, 70, 68])["value"], 64.95)
        self.assertEqual(calculate_5d_sentiment_score([None, None, 55, 70, None])["status"], "unavailable")
        with self.assertRaisesRegex(ValueError, "5 个"):
            calculate_5d_sentiment_score([50, 60, 70], weights=[.2, .3, .5])
        with self.assertRaisesRegex(ValueError, "合计必须为 1"):
            calculate_5d_sentiment_score([50, 60, 70, 80, 90], weights=[.2] * 4 + [.3])

    def test_stock_aliases(self):
        rs = calculate_relative_strength(stock_pct_5d=8.5, sector_pct_5d=2.1, index_pct_5d=-.8, stock_pct_20d=18.2, sector_pct_20d=6, index_pct_20d=1.2)
        self.assertEqual(rs["value"]["5"]["vs_benchmark"], 9.3)
        self.assertEqual(rs["value"]["20"]["vs_industry"], 12.2)
        self.assertEqual(calculate_price_position(close=15.2, ma20=14.1, ma50=13, atr14=.65, structure_level=14.3)["status"], "complete")
        self.assertAlmostEqual(calculate_risk_reward(current_price=15.2, stop_loss=14.3, target_conservative=17)["value"], 2.0)
        shortcut_only = validate_stock_hard_gate(is_st=False, days_listed=450, kline_count=250, is_suspended=False)
        self.assertFalse(shortcut_only["value"])
        self.assertIn("adjustment_method", shortcut_only["missing"])
        self.assertTrue(validate_stock_hard_gate(
            is_st=False, days_listed=450, kline_count=250, is_suspended=False,
            adjusted=True, benchmark_complete=True, industry_complete=True,
        )["value"])

    def test_unknown_calculation_parameters_fail_fast(self):
        with self.assertRaises(TypeError):
            calculate_price_range(price=100, atr14=2, art14=2)
        with self.assertRaises(TypeError):
            calculate_relative_strength(stock_pct_5=8.5)


if __name__ == "__main__":
    unittest.main()
