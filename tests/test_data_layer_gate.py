"""数据层门禁唯一事实源 tools.data_gate 的单元测试。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import data_gate  # noqa: E402


class DataGateTest(unittest.TestCase):
    def test_data_status_values_and_missing_normalization(self):
        self.assertEqual(data_gate.DATA_STATUS_VALUES, ("ok", "partial", "unavailable"))
        for value in (None, "", "OKK", "unknown", 0, True):
            self.assertEqual(data_gate.normalize_data_status(value), "unavailable")
        self.assertEqual(data_gate.normalize_data_status("OK"), "ok")
        self.assertEqual(data_gate.normalize_data_status("partial"), "partial")

    def test_low_coverage_bands_contains_unknown_and_empty(self):
        for band in ("low", "insufficient", "unknown", "n/a", ""):
            self.assertIn(band, data_gate.LOW_COVERAGE_BANDS)

    def test_coverage_percent_formats(self):
        self.assertEqual(data_gate.coverage_percent({"coverage": None}), "N/A")
        self.assertEqual(data_gate.coverage_percent({"coverage": "N/A"}), "N/A")
        self.assertEqual(data_gate.coverage_percent({"coverage": "bad"}), "N/A")
        self.assertEqual(data_gate.coverage_percent({"coverage": 65.0}), "65%")
        self.assertEqual(data_gate.coverage_percent({"coverage": "87.5%"}), "87.5%")
        self.assertEqual(data_gate.coverage_percent({"coverage": 120}), "N/A")

    def test_normalize_coverage_band(self):
        for value in (None, "", "N/A", "unknown", "非法", 123):
            self.assertEqual(data_gate.normalize_coverage_band(value), "unknown")
        self.assertEqual(data_gate.normalize_coverage_band("HIGH"), "high")
        self.assertEqual(data_gate.normalize_coverage_band("medium"), "medium")

    def test_is_low_coverage_unknown_and_below_threshold(self):
        self.assertTrue(data_gate.is_low_coverage({"coverage_band": "unknown", "coverage": "99%"}))
        self.assertTrue(data_gate.is_low_coverage({"coverage_band": "medium", "coverage": None}))
        self.assertTrue(data_gate.is_low_coverage({"coverage_band": "medium", "coverage": "bad"}))
        self.assertTrue(data_gate.is_low_coverage({"coverage_band": "medium", "coverage": "69%"}))
        self.assertFalse(data_gate.is_low_coverage({"coverage_band": "high", "coverage": "95%"}))

    def test_allow_precise_values_requires_ok_and_coverage(self):
        good = {"data_status": "ok", "coverage_band": "high", "coverage": "88%"}
        self.assertTrue(data_gate.allow_precise_values(good))
        self.assertFalse(data_gate.allow_precise_values(dict(good, data_status=None)))
        self.assertFalse(data_gate.allow_precise_values(dict(good, data_status="partial")))
        self.assertFalse(data_gate.allow_precise_values(dict(good, coverage="N/A")))
        self.assertFalse(data_gate.allow_precise_values(dict(good, coverage_band="unknown")))

    def test_suppression_reason_distinguishes_status_and_coverage(self):
        self.assertIn(
            "unavailable",
            data_gate.precision_suppression_reason({"data_status": None, "coverage": "99%"}),
        )
        self.assertIn(
            "coverage",
            data_gate.precision_suppression_reason(
                {"data_status": "ok", "coverage_band": "unknown", "coverage": "99%"}
            ),
        )


if __name__ == "__main__":
    unittest.main()
