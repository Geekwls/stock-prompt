"""R1/S1 点位有效率的三态判定（touched / not_touched / unverifiable）。

历史实现把「预测未给出点位」与「收盘实际缺 high/low」一律算成 False（未触及），
等于把「无法核验」当成「预测失败」，系统性低估点位有效率。本模块锁定三态语义。
"""

import unittest

from tools.agent_tools import _point_checks


class PointCheckThreeStateTest(unittest.TestCase):
    def test_both_verified_and_touched(self):
        result = _point_checks({"r1": 3950, "s1": 3900}, {"high": 3960, "low": 3895})
        self.assertEqual(result["point_checks"]["r1"]["status"], "touched")
        self.assertEqual(result["point_checks"]["s1"]["status"], "touched")
        summary = result["point_checks_summary"]
        self.assertEqual((summary["verified"], summary["unverifiable"], summary["touched"]), (2, 0, 2))
        self.assertEqual(summary["hit_rate"], 100.0)
        self.assertIs(result["r1_touched"], True)
        self.assertIs(result["s1_touched"], True)

    def test_both_verified_and_missed(self):
        result = _point_checks({"r1": 4000, "s1": 3800}, {"high": 3960, "low": 3895})
        self.assertEqual(result["point_checks"]["r1"]["status"], "not_touched")
        self.assertEqual(result["point_checks_summary"]["hit_rate"], 0.0)
        self.assertIs(result["r1_touched"], False)

    def test_missing_prediction_levels_is_unverifiable(self):
        result = _point_checks({"r1": None, "s1": None}, {"high": 3960, "low": 3895})
        self.assertEqual(result["point_checks"]["r1"]["status"], "unverifiable")
        summary = result["point_checks_summary"]
        self.assertEqual((summary["verified"], summary["unverifiable"]), (0, 2))
        # 分母为空时不得用 0% 冒充有效率
        self.assertIsNone(summary["hit_rate"])
        self.assertIsNone(result["r1_touched"])
        self.assertIsNone(result["s1_touched"])

    def test_missing_actual_extremes_is_unverifiable(self):
        result = _point_checks({"r1": 3950, "s1": 3900}, {"high": None, "low": None})
        self.assertEqual(result["point_checks"]["r1"]["status"], "unverifiable")
        self.assertIsNone(result["point_checks_summary"]["hit_rate"])

    def test_partial_verification_counts_only_verified_in_denominator(self):
        result = _point_checks({"r1": 3950, "s1": None}, {"high": 3960, "low": 3895})
        self.assertEqual(result["point_checks"]["r1"]["status"], "touched")
        self.assertEqual(result["point_checks"]["s1"]["status"], "unverifiable")
        summary = result["point_checks_summary"]
        self.assertEqual((summary["verified"], summary["unverifiable"], summary["touched"]), (1, 1, 1))
        self.assertEqual(summary["hit_rate"], 100.0)
        self.assertIs(result["s1_touched"], None)

    def test_boolean_values_are_not_treated_as_numeric(self):
        result = _point_checks({"r1": True, "s1": False}, {"high": 3960, "low": 3895})
        self.assertEqual(result["point_checks"]["r1"]["status"], "unverifiable")
        self.assertEqual(result["point_checks"]["s1"]["status"], "unverifiable")


if __name__ == "__main__":
    unittest.main()
