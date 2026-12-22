import unittest

from tools.calculations.sector import (
    calculate_capital_continuity,
    calculate_ladder_health,
    calculate_sector_cannibalization,
    calculate_sector_exhaustion,
    normalize_ladder_distribution,
)


class SectorAdvancedCalculationTest(unittest.TestCase):
    def test_ladder_health_pyramid(self):
        output = calculate_ladder_health({"5": 1, "4": 2, "3": 3, "2": 5, "1": 10})
        self.assertEqual(output["value"]["max_height"], 5)
        self.assertEqual(output["value"]["fault_gap"], 0)
        self.assertEqual(output["value"]["warning_level"], "healthy")
        self.assertEqual(output["value"]["ladder_score"], 100.0)

    def test_ladder_health_mild_and_severe_faults(self):
        mild = calculate_ladder_health({"4": 1, "3": 1, "2": 0, "1": 3})
        self.assertEqual(mild["value"]["fault_gap"], 1)
        self.assertEqual(mild["value"]["warning_level"], "mild_gap")
        severe = calculate_ladder_health({"7": 1, "6": 0, "5": 0, "4": 0, "3": 0, "2": 2, "1": 15})
        self.assertEqual(severe["value"]["fault_gap"], 4)
        self.assertEqual(severe["value"]["warning_level"], "severe_fault")
        self.assertIn("isolated_leader_risk", severe["value"]["risk_flag"])

    def test_ladder_health_rejects_invalid_distribution(self):
        with self.assertRaises(ValueError):
            calculate_ladder_health({"4": -1})
        self.assertEqual(calculate_ladder_health({"4": 0})["status"], "unavailable")

    def test_sector_cannibalization_regimes(self):
        balanced = calculate_sector_cannibalization(5, 1.15, 0.5)
        self.assertEqual(balanced["value"]["market_dynamic"], "balanced_growth")
        self.assertAlmostEqual(balanced["value"]["siphon_index"], 24.1667, places=3)
        extreme = calculate_sector_cannibalization(12.5, 0.95, 2.1)
        self.assertEqual(extreme["value"]["market_dynamic"], "siphon_extreme")
        self.assertGreaterEqual(extreme["value"]["siphon_index"], 70)
        self.assertTrue(extreme["value"]["affected_sectors"])
        diffuse = calculate_sector_cannibalization(6, 0.98, 1.0)
        self.assertEqual(diffuse["value"]["market_dynamic"], "diffuse_rotation")

    def test_sector_cannibalization_matrix_and_transfer(self):
        output = calculate_sector_cannibalization(
            10, 1.0, 1.8,
            outflow_sectors=[
                {"name": "红利", "loss_rate": 2.2, "net_outflow": 100, "flow_to_leader": 40},
                {"name": "医药", "loss_rate": 1.9, "net_outflow": 50, "flow_to_leader": 10},
                {"name": "地产", "loss_rate": 1.6, "net_outflow": 25, "flow_to_leader": 5},
                {"name": "传媒", "loss_rate": 1.2, "net_outflow": 10, "flow_to_leader": 0},
            ],
        )
        self.assertEqual(output["value"]["affected_sectors"], ["红利", "医药", "地产"])
        self.assertAlmostEqual(output["value"]["redirected_flow_ratio"], 29.7297, places=3)

    def test_sector_exhaustion_objective_mode_matches_direct_mode(self):
        objective = calculate_sector_exhaustion(
            new_high_shrink_days=2,
            divergence_ratio=0.5,
            relay_failed_ratio=0.4,
            break_rate=0.2,
            sector_turnover_share=12,
            low_position_spillover=0.2,
            auto_derive=True,
        )
        direct = calculate_sector_exhaustion(18, 9, 28)
        self.assertEqual(objective["value"], direct["value"])
        self.assertEqual(objective["derivation"], "objective")
        self.assertEqual(calculate_sector_exhaustion(auto_derive=True)["value"], "N/A")

    def test_ratio_disambiguation(self):
        # 1. 数值 1 / 1.0 按 0–1 比例口径明确等于 100%，不再把合法边界值当歧义抛异常。
        res_one_int = calculate_sector_exhaustion(
            new_high_shrink_days=0, relay_risk=0, capital_spillover=0,
            divergence_ratio=1, auto_derive=True,
        )
        res_one_float = calculate_sector_exhaustion(
            new_high_shrink_days=0, relay_risk=0, capital_spillover=0,
            divergence_ratio=1.0, auto_derive=True,
        )
        self.assertEqual(res_one_int["value"], 20.0)
        self.assertEqual(res_one_float["value"], 20.0)

        # 晋级率为 0 时推导出的接力失败率 1.0 必须可直接计算，不得抛异常。
        relay_full = calculate_sector_exhaustion(
            new_high_shrink_days=0, divergence_ratio=0, break_rate=0,
            sector_turnover_share=0, low_position_spillover=1.0,
            relay_failed_ratio=1.0,
        )
        self.assertEqual(relay_full["status"], "complete")
        self.assertAlmostEqual(relay_full["value"], 15.0, places=4)

        continuity_full = calculate_capital_continuity(amount_ratio=1.0, break_rate=1)
        self.assertEqual(continuity_full["status"], "complete")
        self.assertAlmostEqual(continuity_full["value"], 60.0, places=4)

        # 2. 百分比字符串无歧义解析：'1%' 严格等同于 0.01
        res_pct_str = calculate_sector_exhaustion(
            new_high_shrink_days=0,
            relay_risk=0,
            capital_spillover=0,
            divergence_ratio="1%",
            auto_derive=True,
        )
        res_decimal = calculate_sector_exhaustion(
            new_high_shrink_days=0,
            relay_risk=0,
            capital_spillover=0,
            divergence_ratio=0.01,
            auto_derive=True,
        )
        self.assertEqual(res_pct_str["value"], res_decimal["value"])
        self.assertAlmostEqual(res_pct_str["value"], 0.2, places=3)

        # 3. 100% 的明确形式：100 与 '100%' 均解析为 1.0
        res_100_num = calculate_sector_exhaustion(
            new_high_shrink_days=0,
            relay_risk=0,
            capital_spillover=0,
            divergence_ratio=100,
            auto_derive=True,
        )
        res_100_str = calculate_sector_exhaustion(
            new_high_shrink_days=0,
            relay_risk=0,
            capital_spillover=0,
            divergence_ratio="100%",
            auto_derive=True,
        )
        self.assertEqual(res_100_num["value"], 20.0)
        self.assertEqual(res_100_str["value"], 20.0)

        # 4. calculate_capital_continuity 支持带 % 字符串
        cap_pct = calculate_capital_continuity(amount_ratio=1.0, break_rate="25%")
        cap_dec = calculate_capital_continuity(amount_ratio=1.0, break_rate=0.25)
        self.assertEqual(cap_pct["value"], cap_dec["value"])

    def test_turnover_share_is_percent_and_not_rescaled_as_ratio(self):
        """0.75% / 1% 必须按百分数口径参与 SEI，不得放大成 75% / 100% 或抛异常。"""
        low_share = calculate_sector_exhaustion(
            new_high_shrink_days=0, divergence_ratio=0, relay_failed_ratio=0,
            break_rate=0, sector_turnover_share=0.75, low_position_spillover=1.0,
        )
        # 成交占比按百分数输入：0.75% / 12% × 20 = 1.25（若误当小数 0.75 会得满分 20，抬高 SEI 至 25.5）。
        self.assertEqual(low_share["status"], "complete")
        self.assertAlmostEqual(low_share["value"], 1.25, places=4)
        self.assertAlmostEqual(low_share["derived_components"]["capital_spillover"], 1.25, places=4)

        one_percent = calculate_sector_exhaustion(
            new_high_shrink_days=0, divergence_ratio=0, relay_failed_ratio=0,
            break_rate=0, sector_turnover_share=1, low_position_spillover=1.0,
        )
        self.assertAlmostEqual(one_percent["value"], (1 / 100.0) / 0.12 * 20.0, places=2)

        twelve_percent = calculate_sector_exhaustion(
            new_high_shrink_days=0, divergence_ratio=0, relay_failed_ratio=0,
            break_rate=0, sector_turnover_share=12, low_position_spillover=1.0,
        )
        self.assertAlmostEqual(twelve_percent["value"], 20.0, places=4)

        with self.assertRaises(ValueError):
            calculate_sector_exhaustion(
                new_high_shrink_days=0, divergence_ratio=0, relay_failed_ratio=0,
                break_rate=0, sector_turnover_share=120, low_position_spillover=1.0,
            )



class LadderShapeAndContinuityTest(unittest.TestCase):
    def test_ladder_health_accepts_mcp_shape(self):
        """MCP 的 ladder_distribution 是 [{"height": "N 连板", "count": n}]，必须可直接消费。"""
        mcp_shape = [
            {"height": "7 连板", "count": 1},
            {"height": "2 连板", "count": 2},
            {"height": "1 连板", "count": 15},
        ]
        output = calculate_ladder_health(mcp_shape)
        self.assertEqual(output["status"], "complete")
        self.assertEqual(output["value"]["max_height"], 7)
        self.assertEqual(output["value"]["fault_gap"], 4)
        self.assertIn("isolated_leader_risk", output["value"]["risk_flag"])
        self.assertEqual(normalize_ladder_distribution(mcp_shape), {7: 1, 2: 2, 1: 15})
        self.assertEqual(normalize_ladder_distribution({"4连板": 2, "3连板": 3}), {4: 2, 3: 3})

    def test_ladder_health_rejects_invalid_shapes(self):
        with self.assertRaises(ValueError):
            calculate_ladder_health([{"count": 2}])
        with self.assertRaises(ValueError):
            calculate_ladder_health({"4": -1})
        self.assertEqual(calculate_ladder_health([])["status"], "unavailable")

    def test_capital_continuity_discloses_volume_saturation(self):
        saturated = calculate_capital_continuity(amount_ratio=1.16, break_rate=0.25, trigger_count=5)
        self.assertTrue(saturated["volume_saturated"])
        self.assertEqual(saturated["amount_ratio_raw"], 1.16)
        self.assertIn("饱和", saturated["volume_note"])
        normal = calculate_capital_continuity(amount_ratio=0.85, break_rate=0.25, trigger_count=5)
        self.assertFalse(normal["volume_saturated"])
        self.assertIsNone(normal["volume_note"])
if __name__ == "__main__":
    unittest.main()
