"""端到端验证 v7.3.0 Artifact 双写管线的五项关键约束。"""

import argparse
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import eval_tracker as EVAL  # noqa: E402
import handoff_store as HANDOFF  # noqa: E402
from tools.artifacts import adapters  # noqa: E402
from tools.artifacts import store as ARTIFACTS  # noqa: E402
from tools.calculations.market import calculate_atr_state  # noqa: E402
from tools.calculations.metrics import calculate_multiclass_brier  # noqa: E402


def run(func, **kwargs):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        func(argparse.Namespace(**kwargs))
    return buffer.getvalue()


def record_args(**overrides):
    base = dict(
        date="2026-09-08", regime="S3", p_up=55, p_side=30, p_down=15,
        opportunity=78, top_sector="半导体", top_sectors="半导体,PCB",
        r1=None, s1=None, model_version="test", formula_version="prediction-v2",
        source_snapshot=None, market_phase="preopen", coverage_band="high",
        coverage="100%", volatility_band=None, data_status="ok",
        backfill=True, revise=False, revision_reason=None,
        ledger=None, e1=None, e2=None, e3=None, e4=None,
    )
    base.update(overrides)
    return base


def result_args(**overrides):
    base = dict(
        date="2026-09-08", z_atr=0.62, top_sectors="半导体,农业",
        close=3842.0, high=3855.0, low=3805.0, top1_sector_change=3.8,
        model_version="test", formula_version="prediction-v2", source_snapshot=None,
        error_reasons="", revise=False, revision_reason=None, ledger=None,
        coverage="100%", coverage_band="high", data_status="ok",
        backfill=True,
    )
    base.update(overrides)
    return base


def stock_handoff(subject_id, name):
    return {
        "report_type": "stock", "as_of": f"2026-09-08 16:00 +08:00",
        "source_count": 6, "coverage": "82%", "scored_weight": "80%",
        "data_status": "ok", "coverage_band": "high",
        "confidence": "中", "regime_namespace": "stock-structure",
        "market_regime": "吸筹观察", "primary_sectors": ["半导体"],
        "summary": "机构趋势仍在，等待结构确认", "logic_health": "稳定",
        "archetype": "institutional_trend", "archetype_confidence": "高",
        "archetype_alternatives": [], "archetype_evidence": ["capacity_anchor_role"],
        "model_selected": "institutional-trend-v1", "data_mode": "full",
        "position_context": {"position_state": "watching", "holding_horizon": "trend", "risk_tolerance": "medium"},
        "wyckoff_applicability": "applicable",
        "scenario_plans": [{"trigger": "站稳确认位", "evidence_meaning": "趋势延续", "conditional_action": "观察回踩承接"}],
        "microstructure": {"chip_structure": {"status": "unavailable"}, "seat_evidence": {"status": "partial"}},
        "watchlist": [subject_id], "risk_flags": ["风险提示"],
        "next_triggers": [{"id": "TRG-1", "condition": "站稳MA5", "status": "pending",
                           "deadline": "2026-09-10T15:00:00+08:00"}],
        "subject": {"type": "stock", "id": subject_id, "name": name},
    }


class ArtifactPipelineE2E(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.ledger = str(self.base / "predictions.jsonl")
        self._env = {
            "STOCK_PROMPT_ARTIFACT_DIR": os.environ.get("STOCK_PROMPT_ARTIFACT_DIR"),
            "STOCK_PROMPT_STATE_DIR": os.environ.get("STOCK_PROMPT_STATE_DIR"),
        }
        os.environ["STOCK_PROMPT_ARTIFACT_DIR"] = str(self.base / "artifacts")
        os.environ["STOCK_PROMPT_STATE_DIR"] = str(self.base / "state")

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def test_preopen_not_overwritten_by_auction(self):
        """场景1：PREOPEN_V1 不可被竞价 Artifact 覆盖，auction 必须挂接独立 parent。"""
        output = run(EVAL.cmd_record, **record_args(ledger=self.ledger))
        self.assertIn("[ARTIFACT] 双写 prediction", output)
        run(EVAL.cmd_record, **record_args(ledger=self.ledger, market_phase="auction",
                                           p_up=70, p_side=20, p_down=10, opportunity=None))
        predictions = ARTIFACTS.select_artifacts(artifact_type="prediction")
        auctions = ARTIFACTS.select_artifacts(artifact_type="auction")
        self.assertEqual(len(predictions), 1)
        self.assertEqual(len(auctions), 1)
        self.assertEqual(auctions[0]["parent_snapshot_id"], predictions[0]["snapshot_id"])
        with self.assertRaises(FileExistsError):
            ARTIFACTS.save_artifact(predictions[0])  # 同 ID 不可覆盖

    def test_stock_diagnostics_isolated_by_subject(self):
        """场景2：同日不同股票的诊断 Artifact 互不串票。"""
        for subject_id, name in (("300308", "中际旭创"), ("600519", "贵州茅台")):
            payload = HANDOFF.prepare_handoff(stock_handoff(subject_id, name), "test")
            path = HANDOFF.atomic_write(payload, Path(os.environ["STOCK_PROMPT_STATE_DIR"]))
            self.assertTrue(path.name.endswith(f"-{subject_id}.json"))
            HANDOFF.dual_write_artifact(payload)
        first = ARTIFACTS.select_artifacts(artifact_type="stock_diagnostic", subject="300308")
        second = ARTIFACTS.select_artifacts(artifact_type="stock_diagnostic", subject="600519")
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0]["snapshot_id"], second[0]["snapshot_id"])
        self.assertEqual(first[0]["subject"]["id"], "300308")
        self.assertEqual(second[0]["subject"]["id"], "600519")
        self.assertEqual(set(first[0]["layers"]), {f"L{i}" for i in range(1, 9)})
        self.assertEqual(first[0]["layers"]["L1"]["status"], "unavailable")
        self.assertEqual(first[0]["structure_position"], "吸筹观察")
        self.assertEqual(first[0]["summary_card"]["structure_position"], "吸筹观察")
        self.assertEqual(first[0]["archetype"]["primary"], "institutional_trend")
        self.assertEqual(first[0]["summary_card"]["model_selected"], "institutional-trend-v1")
        self.assertEqual(first[0]["position_context"]["position_state"], "watching")
        self.assertEqual(first[0]["scenario_plans"][0]["trigger"], "站稳确认位")

    def test_low_coverage_suppresses_precise_scores(self):
        """场景3：覆盖率不足时 Artifact 不得携带精确概率与机会分。"""
        output = run(EVAL.cmd_record, **record_args(ledger=self.ledger, coverage_band="insufficient"))
        self.assertIn("双写 prediction", output)
        artifact = ARTIFACTS.select_artifacts(artifact_type="prediction")[0]
        self.assertIsNone(artifact["probabilities"])
        self.assertIsNone(artifact["opportunity_score"])
        self.assertEqual(artifact["status"], "degraded")
        self.assertEqual(ARTIFACTS.validate_artifact(artifact), [])

    def test_medium_low_coverage_suppresses_precise_scores(self):
        """场景3b：50%–69% 覆盖率同样只能输出条件化 Artifact。"""
        payload = adapters.mirror_prediction_record({
            "date": "2026-09-08", "coverage": "69%", "coverage_band": "medium",
            "probs": {"up": 0.55, "side": 0.30, "down": 0.15},
            "opportunity": 78, "regime": "S3", "market_phase": "preopen",
        })
        self.assertIsNone(payload["probabilities"])
        self.assertIsNone(payload["opportunity_score"])
        self.assertEqual(payload["status"], "degraded")

    def test_numeric_coverage_low_coverage_suppression(self):
        """场景3c：浮点或整数覆盖率 (如 65.0) 必须被正确格式化并触发降级。"""
        payload = adapters.mirror_prediction_record({
            "date": "2026-09-08", "coverage": 65.0, "coverage_band": "medium",
            "probs": {"up": 0.55, "side": 0.30, "down": 0.15},
            "opportunity": 78, "regime": "S3", "market_phase": "preopen",
        })
        self.assertEqual(payload["coverage"], "65%")
        self.assertIsNone(payload["probabilities"])
        self.assertIsNone(payload["opportunity_score"])
        self.assertEqual(payload["status"], "degraded")

    def test_unknown_coverage_suppresses_precise_values(self):
        """覆盖率未知（含 band 未知、解析失败）时不得输出精确概率与机会分。"""
        for record, expected_band in (
            ({"coverage": "N/A", "coverage_band": "high", "data_status": "ok"}, "high"),
            ({"coverage": "95%", "coverage_band": None, "data_status": "ok"}, "unknown"),
            ({"coverage": "bad", "data_status": "ok"}, "unknown"),
        ):
            payload = adapters.mirror_prediction_record({
                "date": "2026-09-08",
                "probs": {"up": 0.55, "side": 0.30, "down": 0.15},
                "opportunity": 78,
                **record,
            })
            self.assertEqual(payload["coverage_band"], expected_band)
            self.assertEqual(payload["status"], "degraded")
            self.assertIsNone(payload["probabilities"])
            self.assertIsNone(payload["opportunity_score"])
            self.assertTrue(payload["missing"])

    def test_missing_data_status_becomes_unavailable_and_suppresses_values(self):
        """缺失/非法 data_status 归一为 unavailable，精确值不得输出。"""
        payload = adapters.mirror_prediction_record({
            "date": "2026-09-08", "coverage": "95%", "coverage_band": "high",
            "probs": {"up": 0.55, "side": 0.30, "down": 0.15}, "opportunity": 78,
        })
        self.assertEqual(payload["data_status"], "unavailable")
        self.assertEqual(payload["status"], "degraded")
        self.assertIsNone(payload["probabilities"])
        self.assertIsNone(payload["opportunity_score"])
        self.assertTrue(any("unavailable" in item for item in payload["missing"]))

    def test_close_actual_and_daily_score_carry_gate_fields(self):
        """收盘台账补齐门禁字段后 Artifact 不再恒为 degraded；缺字段时必须显式标注来源。"""
        run(EVAL.cmd_result, **result_args(ledger=self.ledger))
        artifact = ARTIFACTS.select_artifacts(artifact_type="close_actual")[0]
        self.assertEqual(artifact["data_status"], "ok")
        self.assertEqual(artifact["coverage"], "100%")
        self.assertEqual(artifact["status"], "complete")
        self.assertNotIn("gate_inputs_missing", artifact)

        bare = adapters.mirror_result_record({
            "date": "2026-09-08", "z_atr": 0.62, "actual_state": "side", "top_sectors": [],
        })
        self.assertEqual(bare["status"], "degraded")
        self.assertEqual(bare["gate_inputs_missing"], ["coverage", "coverage_band", "data_status"])
        self.assertIn("gate_note", bare)

        daily = adapters.mirror_daily_record({
            "date": "2026-09-08", "sentiment_total": 33.55, "coverage": "85%",
            "coverage_band": "high", "data_status": "ok", "as_of": "2026-09-08 15:00 +08:00",
        })
        self.assertEqual(daily["status"], "complete")
        # as_of 语义是数据时点，显式传入时优先于写入时刻
        self.assertEqual(daily["as_of"], "2026-09-08 15:00 +08:00")

    def test_artifact_failure_does_not_block_analysis(self):
        """场景4：Artifact 双写失败时台账照常写入且仅告警。"""
        with patch.object(adapters, "mirror_and_store", side_effect=RuntimeError("disk full")):
            output = run(EVAL.cmd_record, **record_args(ledger=self.ledger))
        self.assertIn("[WARN] Artifact 双写失败", output)
        with open(self.ledger, encoding="utf-8") as stream:
            lines = [json.loads(line) for line in stream if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["type"], "prediction")

    def test_prediction_artifact_keeps_probabilities_when_coverage_provided(self):
        """盘前/竞价记录补齐 --coverage / --as-of 后，概率与机会分不得再被抑制。"""
        run(EVAL.cmd_record, **record_args(ledger=self.ledger, opportunity=76, as_of="2026-09-08 08:30 +08:00"))
        prediction = ARTIFACTS.select_artifacts(artifact_type="prediction")[0]
        self.assertEqual(prediction["status"], "complete")
        self.assertEqual(prediction["coverage"], "100%")
        self.assertEqual(prediction["as_of"], "2026-09-08 08:30 +08:00")
        self.assertIsNotNone(prediction["probabilities"])
        self.assertEqual(prediction["opportunity_score"], 76)
        self.assertNotIn("gate_inputs_missing", prediction)

        run(EVAL.cmd_record, **record_args(
            ledger=self.ledger, market_phase="auction", p_up=70, p_side=20, p_down=10,
            opportunity=None, as_of="2026-09-08 09:25 +08:00",
        ))
        auction = ARTIFACTS.select_artifacts(artifact_type="auction")[0]
        self.assertEqual(auction["status"], "complete")
        self.assertIsNotNone(auction["posterior_probabilities"])

    def test_prediction_artifact_degrades_without_coverage(self):
        """缺 --coverage 时必须降级并显式标注门禁字段缺失（而不是静默失败）。"""
        run(EVAL.cmd_record, **record_args(ledger=self.ledger, coverage=None))
        prediction = ARTIFACTS.select_artifacts(artifact_type="prediction")[0]
        self.assertEqual(prediction["status"], "degraded")
        self.assertIsNone(prediction["probabilities"])
        self.assertIn("coverage", prediction["gate_inputs_missing"])

    def test_old_and_new_paths_agree_on_metrics(self):
        """场景5：覆盖率未知时精确值抑制；显式覆盖率下新旧路径指标一致。"""
        run(EVAL.cmd_record, **record_args(ledger=self.ledger, opportunity=76, coverage=None))
        run(EVAL.cmd_result, **result_args(ledger=self.ledger))
        with open(self.ledger, encoding="utf-8") as stream:
            ledger_pred = json.loads(stream.readline())
        artifact_pred = ARTIFACTS.select_artifacts(artifact_type="prediction")[0]
        artifact_close = ARTIFACTS.select_artifacts(artifact_type="close_actual")[0]

        # 台账记录未携带 coverage，严格门禁下不得出现精确概率与机会分。
        self.assertIsNone(artifact_pred["probabilities"])
        self.assertIsNone(artifact_pred["opportunity_score"])
        self.assertEqual(artifact_pred["status"], "degraded")

        # 显式补齐覆盖率后镜像，新旧路径的概率与 Brier 完全一致。
        enriched = dict(ledger_pred, coverage="100%", coverage_band="high", data_status="ok")
        mirrored = adapters.mirror_prediction_record(enriched)
        self.assertEqual(mirrored["probabilities"]["up"], ledger_pred["probs"]["up"])
        self.assertEqual(mirrored["opportunity_score"], ledger_pred["opportunity"])
        self.assertEqual(artifact_close["actual_state"], EVAL.zatr_to_state(0.62))
        self.assertEqual(
            calculate_atr_state(0.62, 0, 1)["value"],
            EVAL.zatr_to_state(0.62),
        )
        legacy_brier = EVAL.brier_multiclass(ledger_pred["probs"], "up")
        unified_brier = calculate_multiclass_brier(mirrored["probabilities"], "up")["value"]
        self.assertAlmostEqual(legacy_brier, unified_brier, places=10)
        self.assertEqual(ARTIFACTS.validate_artifact(artifact_close), [])


if __name__ == "__main__":
    unittest.main()
