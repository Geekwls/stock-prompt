# -*- coding: utf-8 -*-
"""sector-rotation 严格性回归：缺参不再给乐观结论。"""

import unittest

from tools.calculations.sector import (
    calculate_leader_core_divergence,
    calculate_rotation_migration,
    calculate_rotation_state,
    calculate_sector_exhaustion,
    map_capital_seesaw_matrix,
    resolve_rotation_timeframe,
    validate_sector_capacity,
)


class LeaderCoreDivergenceStrictnessTest(unittest.TestCase):
    def test_missing_inputs_return_unavailable(self):
        for kwargs in (
            {},
            {"inner_up_ratio": 60},
            {"core_trend": "break_ma20", "core_net_flow": -15.0, "leader_state": "limit_up", "leader_height": 4},
        ):
            res = calculate_leader_core_divergence(**kwargs)
            self.assertEqual(res["status"], "unavailable", msg=str(kwargs))
            self.assertEqual(res["value"], "N/A")
            self.assertTrue(res["missing"])

    def test_unknown_enum_return_unavailable(self):
        res = calculate_leader_core_divergence(
            core_trend="sideways", core_net_flow=0.0, leader_state="limit_up",
            leader_height=3, inner_up_ratio=60,
        )
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("core_trend", res["missing"])

    def test_full_break_evidence_triggers_core_desertion(self):
        res = calculate_leader_core_divergence(
            core_trend="break_ma20", core_net_flow=-15.0, leader_state="limit_up",
            leader_height=4, inner_up_ratio=30.0,
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["divergence_type"], "core_desertion")


class RotationTimeframeStrictnessTest(unittest.TestCase):
    def test_missing_inputs_return_unavailable(self):
        res = resolve_rotation_timeframe()
        self.assertEqual(res["status"], "unavailable")
        for key in ("catalyst_scope", "duration_days", "trend_ma20_slope"):
            self.assertIn(key, res["missing"])

    def test_invalid_slope_return_unavailable(self):
        res = resolve_rotation_timeframe(catalyst_scope="macro_trend", duration_days=25, trend_ma20_slope="sideways")
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("trend_ma20_slope", res["missing"])


class SectorExhaustionStrictnessTest(unittest.TestCase):
    def test_partial_raw_metrics_do_not_default_to_zero(self):
        # 每组只给一个指标：不得把缺失指标当 0 得到 SEI=0
        res = calculate_sector_exhaustion(
            new_high_shrink_days=0, relay_failed_ratio=0, sector_turnover_share=0,
        )
        self.assertEqual(res["status"], "unavailable")
        for key in ("divergence_ratio", "break_rate", "low_position_spillover"):
            self.assertIn(key, res["missing"])

    def test_full_raw_metrics_still_compute(self):
        res = calculate_sector_exhaustion(
            new_high_shrink_days=2, divergence_ratio=0.5, relay_failed_ratio=0.4,
            break_rate=0.2, sector_turnover_share=12, low_position_spillover=0.2,
        )
        self.assertEqual(res["status"], "complete")
        self.assertAlmostEqual(res["value"], 55.0, places=3)


class SectorCapacityStrictnessTest(unittest.TestCase):
    def test_zero_market_amount_is_unavailable(self):
        res = validate_sector_capacity(45.0, 0)
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("market_total_amount_yi>0", res["missing"])

    def test_zero_sector_amount_is_unavailable(self):
        res = validate_sector_capacity(0, 12000.0)
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("sector_amount_yi>0", res["missing"])


class CapitalSeesawStrictnessTest(unittest.TestCase):
    def test_empty_mainline_is_unavailable(self):
        res = map_capital_seesaw_matrix()
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("current_mainline", res["missing"])
        self.assertIn("current_lifecycle", res["missing"])


class RotationStatePartialEvidenceTest(unittest.TestCase):
    def test_high_level_selloff_without_defensive_flow_is_partial(self):
        res = calculate_rotation_state(high_level_selloff=True)
        self.assertEqual(res["value"], "state_2")
        self.assertEqual(res["status"], "partial")
        self.assertIn("defensive_flow", res["missing"])

    def test_explicit_defensive_flow_makes_state3_complete(self):
        res = calculate_rotation_state(high_level_selloff=True, defensive_flow=True)
        self.assertEqual(res["value"], "state_3")
        self.assertEqual(res["status"], "complete")


class RotationMigrationStrictnessTest(unittest.TestCase):
    def test_missing_days_lower_persistence(self):
        # 5 日窗口只有 3 天数据：持续度分母仍为 5，不能算 100%
        res = calculate_rotation_migration([[ "半导体 "], None, ["半导体"], None, ["半导体"]])
        self.assertEqual(res["status"], "complete")
        self.assertAlmostEqual(res["value"]["persistence_ratio"]["半导体"], 0.6, places=4)
        self.assertIn("半导体", res["value"]["sustained_sectors"])

    def test_single_day_spike_is_detected_in_three_day_window(self):
        res = calculate_rotation_migration([["A", "B"], ["A", "C"], ["A", "D"]])
        self.assertIn("D", res["value"]["one_day_spike_sectors"])


if __name__ == "__main__":
    unittest.main()
