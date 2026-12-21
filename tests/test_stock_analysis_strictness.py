# -*- coding: utf-8 -*-
"""stock-analysis 严格性回归：硬门禁、输入纪律与缺省证据。"""

import unittest

from tools.calculations.stock import (
    calculate_chip_structure,
    calculate_dynamic_trailing_stop,
    classify_stock_archetype,
    validate_position_context,
    validate_stock_hard_gate,
)


class HardGateLifecycleTest(unittest.TestCase):
    def test_canonical_retreat_and_acceleration_are_blocked(self):
        retreat = validate_stock_hard_gate(
            bar_count=120, adjusted=True, benchmark_complete=True, industry_complete=True,
            sector_lifecycle_state="退潮",
        )
        self.assertFalse(retreat["value"])
        self.assertTrue(retreat["tactical_gate_blocked"])
        self.assertEqual(retreat["blocked_reason"], "sector_retreat")

        accel = validate_stock_hard_gate(
            bar_count=120, adjusted=True, benchmark_complete=True, industry_complete=True,
            sector_lifecycle_state="加速", stock_role="跟风",
        )
        self.assertFalse(accel["value"])
        self.assertTrue(accel["tactical_gate_blocked"])
        self.assertEqual(accel["blocked_reason"], "acceleration_follower")

    def test_kline_count_alias_does_not_require_is_st(self):
        res = validate_stock_hard_gate(
            kline_count=150, adjusted=True, benchmark_complete=True, industry_complete=True,
        )
        self.assertTrue(res["value"])
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["st_status"], "unverified")

    def test_st_true_still_blocks(self):
        res = validate_stock_hard_gate(
            kline_count=150, adjusted=True, benchmark_complete=True, industry_complete=True,
            is_st=True,
        )
        self.assertFalse(res["value"])
        self.assertIn("not_st", res["missing"])


class PositionInputTest(unittest.TestCase):
    def test_zero_cost_for_holding_loss_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "cost_price"):
            validate_position_context(
                position_state="holding_loss", cost_price=0, position_ratio=30,
                holding_horizon="short_swing", risk_tolerance="medium",
            )

    def test_zero_ratio_for_holding_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "position_ratio"):
            validate_position_context(
                position_state="holding_profit", cost_price=20, position_ratio=0,
                holding_horizon="short_swing", risk_tolerance="medium",
            )


class ChipAndTrailingStrictnessTest(unittest.TestCase):
    def test_chip_metrics_must_be_percentages(self):
        res = calculate_chip_structure(
            profit_ratio=150, concentration_90=120, data_source="x", as_of="2026-09-10",
        )
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("profit_ratio_0_100", res["missing"])

    def test_trailing_stop_requires_current_price(self):
        res = calculate_dynamic_trailing_stop(entry_price=20)
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("current_price>0", res["missing"])

    def test_trailing_stop_missing_highest_price_uses_current_price(self):
        res = calculate_dynamic_trailing_stop(entry_price=10.0, current_price=12.0)
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"]["highest_price"], 12.0)
        self.assertEqual(res["value"]["stage"], "profit_lock_major")

    def test_hard_gate_invalid_bar_count_is_unavailable_not_type_error(self):
        for bad in ("abc", -1):
            with self.subTest(bar_count=bad):
                res = validate_stock_hard_gate(
                    bar_count=bad, adjusted=True, benchmark_complete=True, industry_complete=True,
                )
                self.assertEqual(res["status"], "unavailable")
                self.assertIs(res["value"], False)
                self.assertFalse(res["entry_allowed"])
                self.assertTrue(res["missing"])
                self.assertEqual(res["blocked_reason"], "data_mode_unavailable")


class ArchetypeInputTest(unittest.TestCase):
    def test_non_numeric_turnover_is_rejected(self):
        res = classify_stock_archetype(turnover_rate="22")
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("invalid_turnover_rate", res["missing"])

    def test_bool_payout_is_required(self):
        res = classify_stock_archetype(payout_stable="yes")
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("invalid_payout_stable", res["missing"])


if __name__ == "__main__":
    unittest.main()
