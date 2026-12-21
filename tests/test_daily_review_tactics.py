import unittest

from tools.calculations.market import (
    calculate_market_divergence_index,
    calculate_market_sentiment_score,
    calculate_tactical_position_budget,
    filter_intraday_impulse,
    reconcile_watchlist_triggers,
)
from tools.calculations.stock import validate_stock_hard_gate


class DailyReviewTacticsTest(unittest.TestCase):
    def test_market_divergence_extreme_polarization(self):
        # 指数上涨，但红盘率只有 25%，中位数为 -2.0% -> 极端二八撕裂
        res = calculate_market_divergence_index(
            index_pct=0.4,
            breadth_ratio=25.0,
            median_pct=-2.0,
            is_fake_positive=True,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["divergence_type"], "extreme_polarization")
        self.assertTrue(res["value"]["cap_applied"])
        self.assertEqual(res["value"]["score_penalty"], 20.0)
        self.assertIn("权重掩护出货警示", res["value"]["tactical_guidance"])

    def test_market_divergence_requires_0_2_index_gate(self):
        """指数涨幅未达 0.2% 时，即使红盘率与中位数极弱也只判中性，不得误扣 20 分。"""
        below_gate = calculate_market_divergence_index(
            index_pct=0.1,
            breadth_ratio=28.52,
            median_pct=-0.66,
            fake_positive_trap=False,
            intraday_pullback_pct=0.5946,
        )
        self.assertEqual(below_gate["value"]["divergence_type"], "neutral")
        self.assertEqual(below_gate["value"]["score_penalty"], 0.0)
        self.assertFalse(below_gate["value"]["cap_applied"])

        at_gate = calculate_market_divergence_index(
            index_pct=0.2,
            breadth_ratio=28.52,
            median_pct=-0.66,
            fake_positive_trap=False,
            intraday_pullback_pct=0.5946,
        )
        self.assertEqual(at_gate["value"]["divergence_type"], "extreme_polarization")
        self.assertEqual(at_gate["value"]["score_penalty"], 20.0)
        self.assertTrue(at_gate["value"]["cap_applied"])

    def test_market_divergence_healthy_rise(self):
        # 指数收红，红盘率 70%，中位数 +1.2% -> 健康普涨
        res = calculate_market_divergence_index(
            index_pct=0.8,
            breadth_ratio=70.0,
            median_pct=1.2,
            is_fake_positive=False,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["divergence_type"], "healthy_broad_rise")
        self.assertFalse(res["value"]["cap_applied"])
        self.assertEqual(res["value"]["score_penalty"], 0.0)

    def test_divergence_result_is_fed_back_into_sentiment_total(self):
        """报告总分必须是扣分后的最终分，不能只展示撕裂提示。"""
        divergence = calculate_market_divergence_index(
            index_pct=0.4, breadth_ratio=25.0, median_pct=-2.0, high_low_spread=2.0,
        )
        raw = calculate_market_sentiment_score(90, 90, 90, 90, 90, divergence_penalty=0.0, divergence_cap=False)
        self.assertEqual(raw["value"], 90.0)
        # 漏传回灌参数必须 N/A，杜绝「只展示撕裂提示而总分未扣分」
        self.assertEqual(calculate_market_sentiment_score(90, 90, 90, 90, 90)["status"], "unavailable")
        wired = calculate_market_sentiment_score(
            90, 90, 90, 90, 90,
            divergence_penalty=divergence["value"]["score_penalty"],
            divergence_cap=divergence["value"]["cap_applied"],
        )
        self.assertLessEqual(wired["value"], 60.0)
        self.assertLess(wired["value"], raw["value"])
        budget = calculate_tactical_position_budget(
            sentiment_total=wired["value"], market_regime="S4",
            divergence_level=divergence["value"]["divergence_type"],
        )
        self.assertLessEqual(budget["value"]["max_position_cap"], 30.0)

    def test_position_budget_requires_inputs_and_honours_veto(self):
        self.assertEqual(calculate_tactical_position_budget()["status"], "unavailable")
        self.assertEqual(
            calculate_tactical_position_budget(
                sentiment_total=55, market_regime="N/A", divergence_level="neutral",
            )["status"],
            "unavailable",
        )
        veto = calculate_tactical_position_budget(
            sentiment_total=60, market_regime="S3", divergence_level="neutral", short_term_veto=True,
        )
        self.assertEqual(veto["value"]["single_leader_cap"], 0.0)
        self.assertFalse(veto["value"]["relay_allowed"])
        self.assertLessEqual(veto["value"]["max_position_cap"], 30.0)
        unverified = calculate_tactical_position_budget(
            sentiment_total=60, market_regime="S3", divergence_level="neutral",
        )
        self.assertEqual(unverified["status"], "partial")
        self.assertTrue(unverified["value"]["extreme_loss_unverified"])
        self.assertTrue(unverified["value"]["short_term_veto_unverified"])

    def test_filter_intraday_impulse_early_trap(self):
        # 跌破分时均线 -> 早盘诱多陷阱
        res = filter_intraday_impulse(
            current_time="09:55",
            sector_gain=3.0,
            is_above_vwap=False,
            turnover_increasing=True,
            pullback_broken=True,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["impulse_quality"], "early_morning_trap")
        self.assertFalse(res["value"]["is_valid"])
        self.assertIn("诱多出货陷阱", res["value"]["tactical_guidance"])

    def test_filter_intraday_impulse_confirmed_strength(self):
        # 企稳分时黄线上方且持续放量 -> 确认日内强势
        res = filter_intraday_impulse(
            current_time="10:15",
            sector_gain=2.8,
            is_above_vwap=True,
            turnover_increasing=True,
            pullback_broken=False,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["impulse_quality"], "confirmed_intraday_strength")
        self.assertTrue(res["value"]["is_valid"])
        self.assertIn("日内真实强势主线", res["value"]["tactical_guidance"])

    def test_filter_intraday_impulse_before_ten_is_not_confirmed(self):
        res = filter_intraday_impulse(current_time="09:35", sector_gain=3.0)
        self.assertEqual(res["value"]["gate_status"], "pre_threshold")
        self.assertFalse(res["value"]["is_valid"])

    def test_watchlist_reconciliation_is_deterministic(self):
        res = reconcile_watchlist_triggers(
            [{"id": "A"}, {"id": "B"}, {"id": "C"}],
            {"A": {"met": True}, "B": {"broken": True}, "C": {"met": False}},
        )
        self.assertEqual(res["value"]["counts"], {
            "confirmed": 1, "failed": 1, "expired": 0,
            "abandoned": 0, "stop_loss": 1, "unverifiable": 0,
        })
        self.assertEqual([row["status"] for row in res["value"]["items"]], ["confirmed", "stop_loss", "failed"])

    def test_validate_stock_hard_gate_tactical_retreat_block(self):
        # 所属板块处于退潮期，触发战术硬拦截
        res = validate_stock_hard_gate(
            bar_count=120,
            adjusted=True,
            benchmark_complete=True,
            industry_complete=True,
            sector_lifecycle_state="退潮期",
        )
        self.assertEqual(res["status"], "failed")
        self.assertFalse(res["value"])
        self.assertTrue(res["tactical_gate_blocked"])
        self.assertFalse(res["entry_allowed"])
        self.assertEqual(res["position_cap"], 0)
        self.assertIn("sector_not_in_retreat", res["missing"])
        self.assertIn("退潮衰竭期", res["tactical_warning"])

    def test_validate_stock_hard_gate_tactical_follower_block(self):
        # 所属板块处于加速期，且股票为跟风杂毛，触发战术硬拦截
        res = validate_stock_hard_gate(
            bar_count=120,
            adjusted=True,
            benchmark_complete=True,
            industry_complete=True,
            sector_lifecycle_state="加速期",
            stock_role="跟风",
        )
        self.assertEqual(res["status"], "failed")
        self.assertFalse(res["value"])
        self.assertTrue(res["tactical_gate_blocked"])
        self.assertIn("not_acceleration_follower", res["missing"])
        self.assertIn("严禁追高开仓后排跟风杂毛", res["tactical_warning"])


if __name__ == "__main__":
    unittest.main()
