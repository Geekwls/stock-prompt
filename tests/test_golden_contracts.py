"""Golden fixture & business invariant contract tests (L2 core).

Protects core business semantics against silent drift where code runs cleanly
without raising exceptions but numeric outputs or degrade rules change.
Do NOT update golden expected values without business justification and approval.
"""

import json
import unittest
from pathlib import Path

from tools.calculations import calculate_daily_review_pipeline

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_DIR = ROOT / "tests" / "fixtures" / "golden"
ARTIFACT_FIXTURES = ROOT / "tests" / "fixtures" / "artifacts"


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class GoldenDailyReviewPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contracts = _load_json(GOLDEN_DIR / "contracts.json")
        cls.golden = _load_json(GOLDEN_DIR / "daily_review_pipeline.json")

    def test_golden_s3_healthy_broad_rise_exact_semantics(self):
        case = next(c for c in self.golden["cases"] if c["id"] == "s3_healthy_broad_rise")
        res = calculate_daily_review_pipeline(
            context=case["context"],
            market_regime=case["market_regime"],
        )
        expected = case["expected"]
        self.assertEqual(res["status"], expected["status"])
        self.assertEqual(res["missing"], expected["missing"])

        summary = res["value"]["summary"]
        for key, exp_val in expected["summary"].items():
            with self.subTest(field=key):
                if isinstance(exp_val, float):
                    self.assertAlmostEqual(summary[key], exp_val, places=4)
                else:
                    self.assertEqual(summary[key], exp_val)

        inv = self.contracts["invariants"]["daily_review_pipeline"]
        for field, (low, high) in (
            ("sentiment_total", inv["sentiment_total_range"]),
            ("opportunity_score", inv["opportunity_score_range"]),
            ("max_position_cap", inv["max_position_cap_range"]),
        ):
            self.assertGreaterEqual(summary[field], low)
            self.assertLessEqual(summary[field], high)

    def test_golden_partial_sentiment_blocks_downstream_scores(self):
        case = next(c for c in self.golden["cases"] if c["id"] == "partial_sentiment_blocks_downstream_scores")
        res = calculate_daily_review_pipeline(
            context=case["context"],
            market_regime=case["market_regime"],
        )
        expected = case["expected"]
        self.assertEqual(res["status"], expected["status"])
        summary = res["value"]["summary"]
        for field in expected["must_be_none"]:
            with self.subTest(field=field):
                self.assertIsNone(summary[field])
        self.assertEqual(res["value"]["extreme_loss"]["status"], expected["extreme_loss_status"])

    def test_golden_artifact_fixtures_and_probability_invariant(self):
        required = self.contracts["invariants"]["artifact_fixtures"]["required_types"]
        for filename in required:
            with self.subTest(fixture=filename):
                path = ARTIFACT_FIXTURES / filename
                self.assertTrue(path.is_file(), f"缺少冻结 Artifact fixture: {path}")

        prob_inv = self.contracts["invariants"]["probability_contract"]
        prediction = _load_json(ARTIFACT_FIXTURES / "prediction.json")
        probs = prediction["probabilities"]
        self.assertEqual(set(probs.keys()), set(prob_inv["states"]))
        self.assertAlmostEqual(
            sum(probs.values()),
            prob_inv["sum_target"],
            delta=prob_inv["sum_tolerance"],
        )


if __name__ == "__main__":
    unittest.main()
