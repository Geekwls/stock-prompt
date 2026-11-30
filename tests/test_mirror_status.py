"""P0 回归：概率口径统一、Artifact $ref 校验、双写状态与严格模式。"""

import argparse
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT = SCRIPTS.parent
for entry in (str(SCRIPTS), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import eval_tracker as EVAL  # noqa: E402
import handoff_store as HANDOFF  # noqa: E402
from tools.artifacts import adapters  # noqa: E402
from tools.artifacts.mirror_status import (  # noqa: E402
    append_mirror_status,
    read_mirror_status,
    summarize,
)
from tools.artifacts.store import validate_artifact  # noqa: E402
from tools.calculations.metrics import calculate_multiclass_brier  # noqa: E402
from tools.probability_contract import (  # noqa: E402
    SUM_TOLERANCE,
    probability_scale,
    validate_probability_object,
)

STORE_PATH = ROOT / "tools" / "artifacts" / "store.py"
SPEC = importlib.util.spec_from_file_location("artifact_store_module", STORE_PATH)
STORE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STORE)

PREDICTION_FIXTURE = ROOT / "tests" / "fixtures" / "artifacts" / "prediction.json"


class ProbabilityContractTest(unittest.TestCase):
    def test_off_total_is_rejected_everywhere(self):
        """sum=99 必须在台账 / Artifact / Brier 三处得到同一结论：拒绝。"""
        probs = {"up": 33, "side": 33, "down": 33}
        _, error = probability_scale(list(probs.values()), allow_unit_scale=False)
        self.assertIsNotNone(error)
        self.assertTrue(validate_probability_object(probs))
        with self.assertRaises(SystemExit):
            EVAL.parse_probs(argparse.Namespace(p_up=33, p_side=33, p_down=33))
        self.assertEqual(calculate_multiclass_brier(probs, "up")["value"], "N/A")
        payload = json.loads(PREDICTION_FIXTURE.read_text(encoding="utf-8"))
        payload["probabilities"] = probs
        self.assertTrue(any("合计" in item for item in STORE.validate_artifact(payload)))

    def test_valid_sum_uses_one_shared_tolerance(self):
        self.assertEqual(SUM_TOLERANCE, 0.05)
        scale, error = probability_scale([55, 30, 15], allow_unit_scale=False)
        self.assertIsNone(error)
        self.assertEqual(scale, 100.0)
        self.assertEqual(validate_probability_object({"up": 55, "side": 30, "down": 15}), [])
        payload = json.loads(PREDICTION_FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(validate_artifact(payload), [])

    def test_unit_scale_only_allowed_for_pure_functions(self):
        scale, error = probability_scale([0.55, 0.30, 0.15])
        self.assertIsNone(error)
        self.assertEqual(scale, 1.0)
        self.assertTrue(validate_probability_object({"up": 0.55, "side": 0.30, "down": 0.15}))
        self.assertIsNotNone(calculate_multiclass_brier(
            {"up": 0.55, "side": 0.30, "down": 0.15}, "up"
        )["value"])


class SchemaRefTest(unittest.TestCase):
    def test_empty_evidence_layer_is_rejected(self):
        fixture = ROOT / "tests" / "fixtures" / "artifacts" / "stock-diagnostic.json"
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual(STORE.validate_artifact(payload), [])
        payload["layers"]["L1"] = {}
        errors = STORE.validate_artifact(payload)
        self.assertTrue(any("L1" in item for item in errors), errors)

    def test_non_dict_probabilities_do_not_crash(self):
        payload = json.loads(PREDICTION_FIXTURE.read_text(encoding="utf-8"))
        payload["probabilities"] = "abc"
        self.assertTrue(any("probabilities" in item for item in STORE.validate_artifact(payload)))


class MirrorStatusTest(unittest.TestCase):
    def test_failure_is_recorded_and_strict_mode_exits(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = Path(temporary) / "predictions.jsonl"
            with patch.object(adapters, "mirror_and_store", side_effect=RuntimeError("disk full")):
                outcome = EVAL.dual_write_artifact(
                    "prediction", {"date": "2026-09-08"}, ledger_path=str(ledger)
                )
            self.assertEqual(outcome["artifact_status"], "failed")
            self.assertEqual(outcome["evaluation_status"], "failed")
            entries = read_mirror_status(Path(temporary))
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["artifact_status"], "failed")
            self.assertIn("artifact_status", entries[0])
            self.assertIn("evaluation_status", entries[0])
            EVAL.enforce_strict_artifacts(argparse.Namespace(), outcome)
            with self.assertRaises(SystemExit):
                EVAL.enforce_strict_artifacts(
                    argparse.Namespace(strict_artifacts=True), outcome
                )

    def test_handoff_failure_marks_both_status_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(adapters, "mirror_and_store", side_effect=RuntimeError("disk full")):
                outcome = HANDOFF.dual_write_artifact(
                    {"report_type": "stock", "as_of": "2026-09-08 16:00 +08:00"},
                    state_dir=Path(temporary),
                )
            self.assertEqual(outcome["artifact_status"], "failed")
            self.assertEqual(outcome["handoff_status"], "emitted_only")
            self.assertEqual(read_mirror_status(Path(temporary))[0]["handoff_status"], "emitted_only")

    def test_success_is_recorded_as_saved(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(adapters, "mirror_and_store", return_value=Path(temporary) / "x.json"):
                outcome = EVAL.dual_write_artifact(
                    "prediction", {"date": "2026-09-08"}, ledger_path=str(Path(temporary) / "p.jsonl")
                )
            self.assertEqual(outcome["artifact_status"], "saved")
            self.assertEqual(outcome["evaluation_status"], "complete")
            counts = summarize(read_mirror_status(Path(temporary)))
            self.assertEqual(counts["saved"], 1)
            self.assertEqual(counts["failed"], 0)

    def test_report_surfaces_incomplete_evidence_chain(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = Path(temporary) / "predictions.jsonl"
            records = [
                {
                    "type": "prediction", "date": "2026-09-08", "market_phase": "preopen",
                    "probs": {"up": 55, "side": 30, "down": 15}, "model_version": "test",
                    "formula_version": "prediction-v2", "revision": 1, "top_sector": "半导体",
                },
                {
                    "type": "result", "date": "2026-09-08", "actual_state": "up",
                    "z_atr": 0.62, "model_version": "test", "formula_version": "prediction-v2",
                    "revision": 1, "top_sectors": ["半导体"],
                },
            ]
            ledger.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in records) + "\n",
                encoding="utf-8",
            )
            append_mirror_status(Path(temporary), {
                "date": "2026-09-08", "kind": "prediction", "artifact_status": "failed",
                "detail": "disk full",
            })
            buffer = io.StringIO()
            with patch.object(sys, "argv", ["eval_tracker.py", "--ledger", str(ledger),
                                           "report", "--model-version", "test"]):
                with redirect_stdout(buffer):
                    EVAL.main()
            output = buffer.getvalue()
            self.assertIn("归一化 0–1", output)
            self.assertIn("均匀基线 0.333", output)
            self.assertIn("Artifact 双写状态", output)
            self.assertIn("失败 1", output)
            self.assertIn("证据链不完整", output)


if __name__ == "__main__":
    unittest.main()
