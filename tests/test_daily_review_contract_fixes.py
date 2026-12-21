import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

from tools.artifacts.adapters import mirror_daily_record
from tools.calculations.market import (
    calculate_daily_review_pipeline,
    calculate_market_sentiment_score,
    reconcile_watchlist_triggers,
)


ROOT = Path(__file__).resolve().parents[1]


def make_workspace_tmp():
    path = Path(__file__).resolve().parent / f".tmp-daily-fixes-{os.getpid()}-{uuid.uuid4().hex}"
    path.mkdir()
    return path


def load_module(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SentimentNormalizationAndOrderTest(unittest.TestCase):
    def test_missing_premium_uses_effective_weight_normalization(self):
        res = calculate_market_sentiment_score(
            breadth_score=60.0,
            limit_score=None,
            ladder_score=70.0,
            blown_score=80.0,
            amount_score=90.0,
            divergence_penalty=0.0,
            divergence_cap=False,
        )
        self.assertEqual(res["status"], "partial")
        self.assertAlmostEqual(res["value"], 73.125, places=3)
        self.assertEqual(res["scored_weight"], 80.0)
        self.assertEqual(res["normalized_from_weight"], 0.8)
        self.assertIn("limit_score", res["missing"])

    def test_penalty_is_applied_before_unified_cap(self):
        res = calculate_market_sentiment_score(
            90, 90, 90, 90, 90,
            volume_dev=-5, up_ratio=60,
            divergence_penalty=20.0, divergence_cap=True,
        )
        self.assertEqual(res["value"], 60.0)
        self.assertTrue(res["shrinking_cap_applied"])
        self.assertTrue(res["divergence_cap_applied"])
        self.assertTrue(res["unified_cap_applied"])
        self.assertEqual(res["pre_cap_score"], 70.0)
        self.assertEqual(res["penalty_order"], "divergence_penalty_then_unified_cap")

    def test_pipeline_summary_and_daily_score_artifact_carry_normalized_weight(self):
        artifact = mirror_daily_record({
            "date": "2026-09-08",
            "sentiment_total": 33.55,
            "normalized_from_weight": 0.8,
            "coverage": "85%",
            "coverage_band": "high",
            "data_status": "ok",
            "as_of": "2026-09-08 15:00 +08:00",
        })
        self.assertEqual(artifact["metrics"]["normalized_from_weight"], 0.8)
        self.assertEqual(artifact["normalized_from_weight"], 0.8)

        ctx = {
            "payload": {
                "sentiment": {"data_status": "ok"},
                "sentiment_raw_inputs": {
                    "up_ratio": 60.0, "premium": None, "promotion": 40.0,
                    "break_rate": 20.0, "volume_dev": 5.0,
                },
                "divergence_inputs": {
                    "index_pct": 0.5, "breadth_ratio": 60.0, "median_pct": 0.6,
                    "fake_positive_trap": False,
                },
            }
        }
        result = calculate_daily_review_pipeline(context=ctx, market_regime="S3")
        self.assertEqual(result["value"]["summary"]["sentiment_normalized_from_weight"], 0.8)


class TriggerPhaseLockTest(unittest.TestCase):
    def test_auction_and_close_review_ownership(self):
        triggers = [
            {"id": "A", "trigger_type": "竞价强弱", "condition": "竞价高开>2.5%", "status": "pending"},
            {"id": "B", "trigger_type": "分时均线", "condition": "站上分时均线", "status": "pending"},
        ]
        observations = {
            "A": {"met": True, "observed_value": "+3.8%"},
            "B": {"met": False, "observed_value": "-2.0%"},
        }
        auction = reconcile_watchlist_triggers(
            triggers, observations, phase="auction"
        )
        by_id = {row["id"]: row for row in auction["value"]["items"]}
        self.assertEqual(by_id["A"]["status"], "confirmed")
        self.assertEqual(by_id["A"]["reconciled_phase"], "auction")
        self.assertFalse(by_id["A"]["phase_locked"])
        self.assertEqual(by_id["B"]["status"], "pending")
        self.assertTrue(by_id["B"]["phase_locked"])
        self.assertEqual(by_id["B"]["reconciled_phase"], None)
        self.assertEqual(auction["value"]["pending_count"], 1)
        self.assertEqual(auction["value"]["decision"], "conditional")

        next_triggers = []
        for original, row in zip(triggers, auction["value"]["items"]):
            next_triggers.append({**original, **{
                "status": row["status"],
                "reconciled_phase": row["reconciled_phase"],
            }})
        close = reconcile_watchlist_triggers(
            next_triggers,
            {
                "A": {"met": False, "observed_value": "close pullback"},
                "B": {"met": True, "observed_value": "reclaimed vwap"},
            },
            phase="close_review",
        )
        close_by_id = {row["id"]: row for row in close["value"]["items"]}
        self.assertEqual(close_by_id["A"]["status"], "confirmed")
        self.assertEqual(close_by_id["A"]["reconciled_phase"], "auction")
        self.assertTrue(close_by_id["A"]["phase_locked"])
        self.assertEqual(close_by_id["A"]["reason"], "phase_locked_read_only")
        self.assertEqual(close_by_id["B"]["status"], "confirmed")
        self.assertEqual(close_by_id["B"]["reconciled_phase"], "close_review")
        self.assertEqual(close["value"]["pending_count"], 0)
        self.assertEqual(close["value"]["decision"], "actionable")

    def test_invalid_phase_is_rejected(self):
        res = reconcile_watchlist_triggers([], {}, phase="preopen")
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("phase", res["missing"])

    def test_handoff_validation_checks_reconciled_phase_owner(self):
        store = load_module("handoff_store_daily_fixes", "scripts/handoff_store.py")
        payload = {
            "report_type": "daily",
            "as_of": "2026-09-08 15:00",
            "source_count": 1,
            "coverage": "85%",
            "scored_weight": "80%",
            "confidence": "中",
            "market_regime": "S2",
            "primary_sectors": ["半导体"],
            "watchlist": [],
            "risk_flags": ["数据部分缺失"],
            "next_triggers": [{
                "id": "T1", "condition": "竞价高开", "status": "abandoned",
                "trigger_type": "竞价强弱", "reconciled_phase": "auction",
            }],
        }
        self.assertEqual(store.validate_handoff(payload), [])
        payload["next_triggers"][0]["reconciled_phase"] = "close_review"
        self.assertTrue(any("只能由 auction" in error for error in store.validate_handoff(payload)))
        payload["next_triggers"][0]["reconciled_phase"] = "invalid"
        self.assertTrue(any("reconciled_phase" in error for error in store.validate_handoff(payload)))


class RecordDailyNormalizedWeightCliTest(unittest.TestCase):
    def test_record_daily_accepts_and_persists_normalized_from_weight(self):
        temporary = make_workspace_tmp()
        try:
            env = dict(os.environ)
            env["STOCK_PROMPT_HOME"] = str(temporary)
            env["STOCK_PROMPT_ARTIFACT_DIR"] = str(temporary / "artifacts")
            env["STOCK_PROMPT_LEDGER"] = str(temporary / "predictions.jsonl")
            env["STOCK_PROMPT_DAILY_LEDGER"] = str(temporary / "daily_scores.jsonl")
            env.pop("STOCK_PROMPT_EVAL_DIR", None)
            completed = subprocess.run(
                [
                    sys.executable, str(ROOT / "scripts" / "stock_prompt.py"),
                    "eval", "record-daily", "--date", "2026-09-08",
                    "--sentiment-total", "33.55", "--normalized-from-weight", "0.8",
                    "--market-divergence-type", "extreme_polarization",
                    "--coverage", "100%", "--coverage-band", "high",
                    "--data-status", "ok", "--as-of", "2026-09-08 15:00 +08:00",
                    "--backfill",
                ],
                cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
            lines = (temporary / "daily_scores.jsonl").read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[0])
            self.assertEqual(record["normalized_from_weight"], 0.8)
            artifacts = list((temporary / "artifacts").glob("daily_score-2026-09-08-*.json"))
            self.assertTrue(artifacts)
            artifact = json.loads(artifacts[0].read_text(encoding="utf-8"))
            self.assertEqual(artifact["metrics"]["normalized_from_weight"], 0.8)
            self.assertEqual(artifact["normalized_from_weight"], 0.8)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
