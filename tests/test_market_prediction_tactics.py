import unittest

from tools.calculations.market import (
    assess_catalyst_exhaustion,
    calculate_auction_traffic_light,
    calculate_sentiment_opportunity_score,
)


class MarketPredictionTacticsTest(unittest.TestCase):
    def test_auction_traffic_light_green_scenario_a(self):
        # 龙头超预期大幅高开抢筹，大盘平开无拖累，无核按钮 -> 绿灯 剧本 A
        res = calculate_auction_traffic_light(
            index_gap=0.2,
            leader_gap=4.5,
            leader_amount_ratio=1.5,
            nuclear_count=0,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["traffic_light"], "green")
        self.assertEqual(res["value"]["matched_scenario"], "A")
        self.assertEqual(res["value"]["auction_sentiment"], "bullish")
        self.assertIn("允许打板第一身位先锋", res["value"]["action_guidance"])

    def test_auction_traffic_light_red_scenario_c(self):
        # 存在 2 只跌停核按钮，或龙头大低开 -> 红灯 剧本 C
        res = calculate_auction_traffic_light(
            index_gap=-0.5,
            leader_gap=-6.0,
            leader_amount_ratio=2.0,
            nuclear_count=2,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["traffic_light"], "red")
        self.assertEqual(res["value"]["matched_scenario"], "C")
        self.assertEqual(res["value"]["auction_sentiment"], "bearish")
        self.assertIn("严禁开新仓", res["value"]["action_guidance"])

    def test_auction_traffic_light_yellow_scenario_b(self):
        # 常态平开震荡，无极端核按钮与超强封单 -> 黄灯 剧本 B
        res = calculate_auction_traffic_light(
            index_gap=-0.1,
            leader_gap=1.0,
            leader_amount_ratio=0.9,
            nuclear_count=0,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["traffic_light"], "yellow")
        self.assertEqual(res["value"]["matched_scenario"], "B")
        self.assertEqual(res["value"]["auction_sentiment"], "neutral")
        self.assertIn("等待9:45分时均线确认", res["value"]["action_guidance"])

    def test_sentiment_opportunity_ice_breaking(self):
        # 冰点破局出妖股，短线情绪机会分高
        res = calculate_sentiment_opportunity_score(
            ladder_health_score=80,
            leader_premium=85,
            limit_up_count=50,
            nuclear_count=0,
            emotion_cycle="ice_breaking",
            coverage=100,
        )
        self.assertEqual(res["status"], "complete")
        self.assertGreater(res["value"], 85.0)
        self.assertEqual(res["emotion_cycle"], "ice_breaking")

    def test_sentiment_opportunity_retreat_penalty(self):
        # 退潮期且有核按钮，大幅扣减
        res = calculate_sentiment_opportunity_score(
            ladder_health_score=40,
            leader_premium=30,
            limit_up_count=20,
            nuclear_count=2,
            emotion_cycle="retreat",
            coverage=100,
        )
        self.assertEqual(res["status"], "complete")
        self.assertLess(res["value"], 30.0)

    def test_sentiment_opportunity_low_coverage(self):
        res = calculate_sentiment_opportunity_score(
            ladder_health_score=80,
            leader_premium=85,
            limit_up_count=50,
            coverage=65.0,
        )
        self.assertEqual(res["status"], "unavailable")

    def test_sentiment_opportunity_missing_premium_is_na(self):
        # 昨涨停溢价盘前尚未形成：缺失即 N/A，不得估算一个 80 分
        res = calculate_sentiment_opportunity_score(
            ladder_health_score=80,
            leader_premium=None,
            limit_up_count=50,
            nuclear_count=0,
            emotion_cycle="ice_breaking",
            coverage=100,
        )
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("leader_premium", res["missing"])

    def test_catalyst_exhaustion_high_risk(self):
        # 前期大涨 + 重磅利好 + 大幅高开 -> 高透支/冲高回落诱多风险
        res = assess_catalyst_exhaustion(
            catalyst_level="heavy",
            yesterday_gain=5.0,
            expected_gap=3.0,
            consecutive_up_days=3,
            cumulative_gain=12.0,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["exhaustion_risk"], "high")
        self.assertTrue(res["value"]["fade_warning"])
        self.assertIn("严禁开盘追高", res["value"]["tactical_advice"])

    def test_catalyst_exhaustion_low_risk(self):
        # 底部首发催化 -> 低透支风险
        res = assess_catalyst_exhaustion(
            catalyst_level="heavy",
            yesterday_gain=0.5,
            expected_gap=1.0,
            consecutive_up_days=1,
            cumulative_gain=1.5,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["exhaustion_risk"], "low")
        self.assertFalse(res["value"]["fade_warning"])

    def test_catalyst_exhaustion_missing_evidence_returns_na(self):
        # 缺昨日涨幅/预期跳空/连涨天数时不得给出「低透支 + 看涨加成」
        empty = assess_catalyst_exhaustion()
        self.assertEqual(empty["status"], "unavailable")
        self.assertNotIn("bayesian_adjustment", empty.get("value") or {})

    def test_catalyst_exhaustion_never_emits_scalar_probability_bonus(self):
        """v3 起不再输出标量似然加成：有证据时也只给定性风险与战术动作。"""
        for kwargs in (
            {"catalyst_level": "heavy", "yesterday_gain": 5.0, "expected_gap": 3.0, "consecutive_up_days": 3},
            {"catalyst_level": "heavy", "yesterday_gain": 0.5, "expected_gap": 1.0, "consecutive_up_days": 1},
            {"catalyst_level": "medium", "yesterday_gain": 2.0, "expected_gap": 1.5, "consecutive_up_days": 2},
        ):
            res = assess_catalyst_exhaustion(**kwargs)
            # 累计涨幅缺失时不得默认 0 判低透支：最多按 partial 披露缺口
            self.assertEqual(res["status"], "partial")
            self.assertIn("cumulative_gain", res["missing"])
            self.assertEqual(res["formula_version"], "catalyst-exhaustion-v3")
            value = res["value"]
            self.assertNotIn("bayesian_adjustment", value)
            self.assertIsNone(value["probability_adjustment"])
            self.assertIn("likelihoods", value["probability_adjustment_note"])
            self.assertIn(value["suggested_action"], {"avoid_chasing", "follow_opportunity", "wait_for_confirmation"})
        heavy_only = assess_catalyst_exhaustion(catalyst_level="heavy")
        self.assertEqual(heavy_only["status"], "unavailable")
        self.assertIn("expected_gap", heavy_only["missing"])

    def test_catalyst_exhaustion_missing_cumulative_is_not_low_and_unknown_level_na(self):
        missing_cum = assess_catalyst_exhaustion(
            catalyst_level="heavy", yesterday_gain=0.5, expected_gap=1.0, consecutive_up_days=1,
            cumulative_gain=None,
        )
        self.assertEqual(missing_cum["status"], "partial")
        self.assertEqual(missing_cum["value"]["exhaustion_risk"], "medium")
        self.assertNotEqual(missing_cum["value"]["suggested_action"], "follow_opportunity")
        self.assertIn("cumulative_gain", missing_cum["missing"])

        unknown = assess_catalyst_exhaustion(
            catalyst_level="super-duper", yesterday_gain=5.0, expected_gap=3.0,
            consecutive_up_days=3, cumulative_gain=12.0,
        )
        self.assertEqual(unknown["status"], "unavailable")
        self.assertEqual(unknown["value"], "N/A")
        self.assertIn("catalyst_level(invalid)", unknown["missing"])

    def test_auction_traffic_light_missing_inputs_returns_na(self):
        # 9:25 缺数据不得降级成「黄灯平开可低吸」
        empty = calculate_auction_traffic_light()
        self.assertEqual(empty["status"], "unavailable")
        self.assertIn("leader_gap", empty["missing"])
        self.assertIn("nuclear_count", empty["missing"])


if __name__ == "__main__":
    unittest.main()
