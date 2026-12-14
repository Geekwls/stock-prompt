"""Tests for one-shot daily review deterministic calculation pipeline."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tools.calculations import calculate_daily_review_pipeline

ROOT = Path(__file__).resolve().parents[1]


class DailyReviewPipelineTest(unittest.TestCase):
    def _sample_context(self):
        return {
            "payload": {
                "indices": {
                    "SHCI": {
                        "atr14": 35.0,
                        "days": [
                            {"date": "2026-12-11", "open": 3900.0, "high": 3920.0, "low": 3890.0, "close": 3910.0},
                            {"date": "2026-12-14", "open": 3915.0, "high": 3955.0, "low": 3912.0, "close": 3950.0},
                        ],
                    }
                },
                "divergence_inputs": {
                    "index_pct": 1.02,
                    "breadth_ratio": 78.5,
                    "median_pct": 1.45,
                },
                "sentiment_raw_inputs": {
                    "up_ratio": 78.5,
                    "premium": 1.5,
                    "promotion": 35.0,
                    "break_rate": 18.0,
                    "volume_dev": 8.0,
                },
                "sentiment": {
                    "dt_count": 2,
                    "extreme_loss_inputs": {
                        "limit_down_count": 2,
                        "limit_down_sealed_amount_yi": 1.5,
                        "nuclear_count_approx": 0,
                        "nuclear_sealed_max_yi": 1.0,
                    },
                },
                "limit_up_ladder": {
                    "ladder_distribution": [
                        {"height": "4 连板", "count": 1},
                        {"height": "3 连板", "count": 2},
                        {"height": "2 连板", "count": 8},
                        {"height": "1 连板", "count": 45},
                    ]
                },
                "mainline_limit_quality_status": "ok",
                "mainline_limit_quality": {
                    "半导体": {"seal_quality_q": 82.0}
                },
                "capital_continuity_inputs": {
                    "半导体": {
                        "amount_ratio": 1.12,
                        "break_rate": 0.18,
                        "trigger_count": 11,
                    }
                },
            }
        }

    def test_pipeline_computes_all_sections_and_budget(self):
        res = calculate_daily_review_pipeline(context=self._sample_context(), market_regime="S3")
        self.assertEqual(res["status"], "complete")
        summary = res["value"]["summary"]
        self.assertEqual(summary["market_divergence_type"], "healthy_broad_rise")
        self.assertEqual(summary["sentiment_scored_weight"], 100.0)
        self.assertIsInstance(summary["sentiment_total"], float)
        self.assertIsInstance(summary["opportunity_score"], float)
        self.assertIsInstance(summary["max_position_cap"], float)
        self.assertFalse(summary["short_term_veto"])
        self.assertEqual(summary["mainline_sector"], "半导体")

    def test_pipeline_requires_regime_for_budget(self):
        res = calculate_daily_review_pipeline(context=self._sample_context())
        self.assertEqual(res["status"], "partial")
        self.assertIn("market_regime", res["missing"])
        self.assertIsNone(res["value"]["summary"]["max_position_cap"])

    def test_cli_invocation(self):
        payload = json.dumps({"context": self._sample_context(), "market_regime": "S3"}, ensure_ascii=False)
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "calculate.py"), "calculate_daily_review_pipeline", "--json", payload],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "complete")
