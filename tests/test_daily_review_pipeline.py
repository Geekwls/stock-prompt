"""Tests for one-shot daily review deterministic calculation pipeline."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from tools.calculations import calculate_daily_review_pipeline, calculate_mainline_evolution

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
                    "data_status": "ok",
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

    def test_pipeline_rejects_partial_sentiment_instead_of_scoring_zero_pools(self):
        ctx = self._sample_context()
        ctx["payload"]["sentiment"] = {
            "data_status": "partial",
            "zt_count": 0, "zb_count": 0, "dt_count": 0,
            "extreme_loss_inputs": {
                "limit_down_count": 0, "limit_down_sealed_amount_yi": 0.0,
                "nuclear_count_approx": 0, "nuclear_sealed_max_yi": 0.0,
            },
        }
        res = calculate_daily_review_pipeline(context=ctx, market_regime="S3")
        summary = res["value"]["summary"]
        self.assertIsNone(summary["sentiment_total"])
        self.assertIsNone(summary["opportunity_score"])
        self.assertIsNone(summary["max_position_cap"])
        self.assertIsNone(summary["short_term_veto"])
        extreme = res["value"]["extreme_loss"]
        self.assertEqual(extreme["status"], "unavailable")
        self.assertEqual(extreme["value"], "N/A")
        self.assertIn("sentiment(data_status=partial)", extreme["missing"])
        self.assertNotIn("low", str(extreme["value"]))

    def test_cli_invocation(self):
        payload = json.dumps({"context": self._sample_context(), "market_regime": "S3"}, ensure_ascii=False)
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "calculate.py"), "calculate_daily_review_pipeline", "--json", payload],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "complete")

    def test_mainline_evolution_verdicts(self):
        no_base = calculate_mainline_evolution(previous_mainline=None)
        self.assertEqual(no_base["value"]["continuity_verdict"], "no_previous_baseline")

        strong = calculate_mainline_evolution(
            previous_mainline={"sector": "半导体", "state": "启动"},
            today_change_pct=3.2, today_net_inflow_yi=25.0,
            amount_ratio_1d=1.35, core_trend="above_ma20",
            seal_stability_q=85.0, sealed_count=6,
        )
        self.assertEqual(strong["value"]["continuity_verdict"], "continued_strengthened")
        self.assertEqual(strong["value"]["lifecycle_stage"], "加速")

        weak = calculate_mainline_evolution(
            previous_mainline={"sector": "半导体", "state": "扩散"},
            today_change_pct=-2.1, today_net_inflow_yi=-18.0,
            amount_ratio_1d=0.8, core_trend="break_ma20",
        )
        self.assertEqual(weak["value"]["continuity_verdict"], "weakened_or_falsified")
        self.assertEqual(weak["value"]["lifecycle_stage"], "衰退")

    def test_pipeline_surfaces_missing_quality_and_opportunity(self):
        """封板质量不可用时，顶层 missing/status 必须暴露机会分缺失而非 complete。"""
        ctx = self._sample_context()
        ctx["payload"]["mainline_limit_quality_status"] = "unavailable"
        ctx["payload"].pop("mainline_limit_quality", None)
        res = calculate_daily_review_pipeline(context=ctx, market_regime="S3")
        self.assertEqual(res["status"], "partial")
        self.assertIn("mainline_limit_quality", res["missing"])
        self.assertIn("opportunity_score", res["missing"])
        self.assertIsNone(res["value"]["summary"]["opportunity_score"])

    def test_pipeline_runs_capacity_and_previous_mainline_evolution(self):
        ctx = self._sample_context()
        ctx["payload"]["sentiment"]["total_turnover_billion"] = 18000.0
        ctx["payload"]["mainline_sector_kline"] = {
            "sectors": {
                "半导体": {
                    "latest_change_pct": "+3.10%",
                    "turnover_billion": 800.0,
                    "amount_ratio_1d": 1.35,
                    "amount_ratio_3d_vs_10d": 1.25,
                    "net_inflow_billion": 28.0,
                    "core_trend_hint": "above_ma20",
                }
            }
        }
        ctx["payload"]["sector_quality_dimensions"] = {
            "半导体": {
                "seal_stability_q": 82.0,
                "limit_up_diffusion": {"sealed_count": 6, "broken_count": 1, "touched_count": 7},
                "ladder_completeness": {"max_height": 3, "consecutive_count": 2, "first_board_count": 4, "has_tier_structure": True},
            }
        }
        res = calculate_daily_review_pipeline(
            context=ctx,
            market_regime="S3",
            previous_mainline={"sector": "半导体", "state": "启动"},
        )
        summary = res["value"]["summary"]
        self.assertEqual(summary["mainline_capacity_tier"], "mega_mainline")
        self.assertEqual(summary["previous_mainline_verdict"], "continued_strengthened")
        self.assertEqual(summary["previous_mainline_lifecycle"], "加速")
