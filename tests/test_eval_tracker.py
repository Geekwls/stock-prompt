import argparse
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "eval_tracker.py"
SPEC = importlib.util.spec_from_file_location("eval_tracker", MODULE_PATH)
TRACKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TRACKER)


def load_fresh():
    """重新加载模块，捕获环境变量变化后的模块级状态。"""
    spec = importlib.util.spec_from_file_location("eval_tracker_fresh", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MODULE_TMP = None
_PREV_ARTIFACT_DIR = None


def setUpModule():
    global _MODULE_TMP, _PREV_ARTIFACT_DIR
    _MODULE_TMP = tempfile.TemporaryDirectory()
    _PREV_ARTIFACT_DIR = os.environ.get("STOCK_PROMPT_ARTIFACT_DIR")
    os.environ["STOCK_PROMPT_ARTIFACT_DIR"] = str(Path(_MODULE_TMP.name) / "artifacts")


def tearDownModule():
    global _MODULE_TMP, _PREV_ARTIFACT_DIR
    if _PREV_ARTIFACT_DIR is None:
        os.environ.pop("STOCK_PROMPT_ARTIFACT_DIR", None)
    else:
        os.environ["STOCK_PROMPT_ARTIFACT_DIR"] = _PREV_ARTIFACT_DIR
    if _MODULE_TMP:
        _MODULE_TMP.cleanup()


class LedgerResolutionTest(unittest.TestCase):
    def setUp(self):
        self._env = {"STOCK_PROMPT_EVAL_DIR": os.environ.get("STOCK_PROMPT_EVAL_DIR"),
                     "STOCK_PROMPT_LEDGER": os.environ.get("STOCK_PROMPT_LEDGER")}
        self._cwd = os.getcwd()

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.chdir(self._cwd)

    def test_default_ledger_is_anchored_to_home(self):
        with tempfile.TemporaryDirectory() as temporary:
            os.environ["STOCK_PROMPT_EVAL_DIR"] = temporary
            module = load_fresh()
            ledger = module.resolve_ledger()
            self.assertEqual(Path(ledger), Path(temporary) / ".stock-prompt" / "eval" / "predictions.jsonl")
            self.assertNotIn(str(Path.cwd()), str(Path(ledger).resolve()))

    def test_explicit_argument_and_env_override_win(self):
        with tempfile.TemporaryDirectory() as temporary:
            os.environ["STOCK_PROMPT_EVAL_DIR"] = temporary
            module = load_fresh()
            self.assertEqual(module.resolve_ledger("custom.json"), "custom.json")
            os.environ["STOCK_PROMPT_LEDGER"] = "env-ledger.jsonl"
            self.assertEqual(module.resolve_ledger(), "env-ledger.jsonl")

    def test_default_ledger_with_stock_prompt_home(self):
        with tempfile.TemporaryDirectory() as temporary:
            os.environ["STOCK_PROMPT_HOME"] = temporary
            os.environ.pop("STOCK_PROMPT_EVAL_DIR", None)
            module = load_fresh()
            ledger = module.resolve_ledger()
            self.assertEqual(Path(ledger), Path(temporary) / "eval" / "predictions.jsonl")

    def test_legacy_ledger_is_migrated_to_anchor(self):
        with tempfile.TemporaryDirectory() as temporary:
            os.environ["STOCK_PROMPT_EVAL_DIR"] = temporary
            os.chdir(temporary)
            try:
                legacy = Path(temporary) / "eval" / "predictions.jsonl"
                legacy.parent.mkdir()
                legacy.write_text('{"type": "prediction", "date": "2026-09-01"}\n', encoding="utf-8")

                module = load_fresh()
                anchor = Path(temporary) / ".stock-prompt" / "eval" / "predictions.jsonl"
                with redirect_stdout(io.StringIO()):
                    resolved = module.resolve_ledger()
                self.assertEqual(Path(resolved), anchor)
                self.assertIn("2026-09-01", anchor.read_text(encoding="utf-8"))
                self.assertTrue(legacy.exists(), "迁移不得删除原文件")
            finally:
                os.chdir(self._cwd)


class LedgerRoundtripTest(unittest.TestCase):
    def test_record_result_report_roundtrip(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")

            record = argparse.Namespace(
                date="2026-09-03", regime="S3", p_up=55, p_side=30, p_down=15,
                opportunity=78, top_sector="半导体", top_sectors="半导体, 低空经济",
                r1=3850.0, s1=3800.0, ledger=ledger, backfill=True,
            )
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record(record)

            result = argparse.Namespace(
                date="2026-09-03", z_atr=0.62, top_sectors="半导体, 低空经济",
                close=3842.0, high=3855.0, low=3805.0, ledger=ledger, backfill=True,
            )
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_result(result)

            with open(ledger, "r", encoding="utf-8") as stream:
                lines = [json.loads(line) for line in stream if line.strip()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0]["type"], "prediction")
            self.assertEqual(lines[0]["revision"], 1)
            self.assertEqual(lines[0]["market_phase"], "preopen")
            self.assertIs(lines[0]["backfill"], True)
            self.assertIs(lines[1]["backfill"], True)
            self.assertEqual(lines[0]["top_sectors"], ["半导体", "低空经济"])
            self.assertEqual(lines[1]["actual_state"], "up")

            report = argparse.Namespace(window=20, ledger=ledger, include_backfill=True)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                TRACKER.cmd_report(report)
            output = buffer.getvalue()
            self.assertIn("Brier Score", output)
            self.assertIn("方向命中率", output)
            self.assertIn("点位有效率", output)

    def test_backfilled_predictions_are_excluded_from_out_of_sample_report_unless_requested(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            rows = [
                {"type": "prediction", "date": "2026-09-01", "probs": {"up": 60, "side": 30, "down": 10},
                 "top_sector": "半导体", "r1": 100, "s1": 90},
                {"type": "result", "date": "2026-09-01", "actual_state": "up", "top_sectors": ["半导体"],
                 "close": 98, "high": 99, "low": 92},
                {"type": "prediction", "date": "2026-09-02", "probs": {"up": 10, "side": 20, "down": 70},
                 "top_sector": "农业", "r1": 100, "s1": 90, "backfill": True},
                {"type": "result", "date": "2026-09-02", "actual_state": "up", "top_sectors": ["农业"],
                 "close": 98, "high": 99, "low": 92},
            ]
            Path(ledger).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
            preds, _ = TRACKER.load_ledger(ledger)
            self.assertEqual(list(preds), ["2026-09-01"])
            included, _ = TRACKER.load_ledger(ledger, include_backfill=True)
            self.assertEqual(list(included), ["2026-09-01", "2026-09-02"])

            default_output = io.StringIO()
            with redirect_stdout(default_output):
                TRACKER.cmd_report(argparse.Namespace(window=20, ledger=ledger))
            self.assertIn("三态方向命中率     : 1/1 = 100.0%", default_output.getvalue())
            full_output = io.StringIO()
            with redirect_stdout(full_output):
                TRACKER.cmd_report(argparse.Namespace(window=20, ledger=ledger, include_backfill=True))
            self.assertIn("三态方向命中率     : 1/2 = 50.0%", full_output.getvalue())


class ZatrToStateTest(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(TRACKER.zatr_to_state(0.3), "up")
        self.assertEqual(TRACKER.zatr_to_state(1.5), "up")
        self.assertEqual(TRACKER.zatr_to_state(0.2999), "side")
        self.assertEqual(TRACKER.zatr_to_state(0.0), "side")
        self.assertEqual(TRACKER.zatr_to_state(-0.2999), "side")
        self.assertEqual(TRACKER.zatr_to_state(-0.3), "down")
        self.assertEqual(TRACKER.zatr_to_state(-1.2), "down")


class BrierTest(unittest.TestCase):
    def test_perfect_prediction_scores_zero(self):
        probs = {"up": 100.0, "side": 0.0, "down": 0.0}
        self.assertEqual(TRACKER.brier_multiclass(probs, "up"), 0.0)

    def test_uniform_prediction_scores_one_third(self):
        """归一化后均匀先验基线为 1/3，不再是 0–2 平方和的 2/3。"""
        probs = {"up": 100 / 3, "side": 100 / 3, "down": 100 / 3}
        self.assertAlmostEqual(TRACKER.brier_multiclass(probs, "up"), 1 / 3, places=3)

    def test_illegal_probability_sum_returns_na(self):
        self.assertEqual(TRACKER.brier_multiclass({"up": 33, "side": 33, "down": 33}, "up"), "N/A")

    def test_confident_wrong_prediction_scores_higher(self):
        wrong = {"up": 90.0, "side": 5.0, "down": 5.0}
        right = {"up": 10.0, "side": 10.0, "down": 80.0}
        self.assertGreater(
            TRACKER.brier_multiclass(wrong, "down"),
            TRACKER.brier_multiclass(right, "down"),
        )


class ParseProbsTest(unittest.TestCase):
    def test_valid_probs_pass_through(self):
        args = argparse.Namespace(p_up=55, p_side=30, p_down=15)
        probs = TRACKER.parse_probs(args)
        self.assertEqual(sum(probs.values()), 100.0)

    def test_off_total_is_rejected_by_default(self):
        """历史 ±1.5 容差会让台账 [OK] 而 Artifact 校验拒绝；现在默认严格拒绝。"""
        args = argparse.Namespace(p_up=50, p_side=30, p_down=10)
        with self.assertRaises(SystemExit):
            TRACKER.parse_probs(args)

    def test_off_total_requires_explicit_normalization(self):
        args = argparse.Namespace(p_up=50, p_side=30, p_down=10, normalize_probabilities=True)
        probs = TRACKER.parse_probs(args)
        self.assertAlmostEqual(sum(probs.values()), 100.0, places=6)
        self.assertEqual(probs["up"], 55.56)

    def test_out_of_range_exits(self):
        args = argparse.Namespace(p_up=-5, p_side=60, p_down=45)
        with self.assertRaises(SystemExit):
            TRACKER.parse_probs(args)


class SectorMatchTest(unittest.TestCase):
    def test_substring_matches_both_directions(self):
        self.assertTrue(TRACKER.sector_match("半导体", ["半导体/算力硬件"]))
        self.assertTrue(TRACKER.sector_match("半导体/算力硬件", ["半导体"]))
        self.assertFalse(TRACKER.sector_match("农业", ["半导体/算力硬件"]))


class LedgerEdgeCasesTest(unittest.TestCase):
    def write_ledger(self, path, records):
        with open(path, "w", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def test_same_date_last_write_wins(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            self.write_ledger(ledger, [
                {"type": "prediction", "date": "2026-09-01", "probs": {"up": 50, "side": 30, "down": 20}},
                {"type": "prediction", "date": "2026-09-01", "probs": {"up": 60, "side": 30, "down": 10}},
                {"type": "result", "date": "2026-09-01", "actual_state": "up"},
            ])
            preds, results = TRACKER.load_ledger(ledger)
            self.assertEqual(list(preds), ["2026-09-01"])
            self.assertEqual(preds["2026-09-01"]["probs"]["up"], 60)
            self.assertEqual(results["2026-09-01"]["actual_state"], "up")

    def test_corrupt_lines_are_skipped(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            with open(ledger, "w", encoding="utf-8") as stream:
                stream.write("not-json\n")
                stream.write(json.dumps({"type": "prediction", "date": "2026-09-02", "probs": {}}) + "\n")
            preds, _ = TRACKER.load_ledger(ledger)
            self.assertEqual(list(preds), ["2026-09-02"])

    def test_duplicate_prediction_requires_explicit_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            args = argparse.Namespace(
                date="2026-09-08", regime="S2", p_up=30, p_side=50, p_down=20,
                opportunity=50, top_sector="半导体", top_sectors="", r1=None, s1=None,
                ledger=ledger, market_phase="preopen", revise=False, backfill=True,
            )
            TRACKER.cmd_record(args)
            with self.assertRaises(SystemExit):
                TRACKER.cmd_record(args)
            args.revise = True
            args.revision_reason = "竞价前证据修正"
            TRACKER.cmd_record(args)
            rows = [json.loads(line) for line in Path(ledger).read_text(encoding="utf-8").splitlines()]
            self.assertEqual([row["revision"] for row in rows], [1, 2])
            self.assertEqual(rows[1]["supersedes"], rows[0]["snapshot_id"])

    def test_prediction_cannot_be_written_after_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            Path(ledger).write_text(json.dumps({"type": "result", "date": "2026-09-08"}) + "\n", encoding="utf-8")
            args = argparse.Namespace(
                date="2026-09-08", regime="S2", p_up=30, p_side=50, p_down=20,
                opportunity=50, top_sector="", top_sectors="", r1=None, s1=None,
                ledger=ledger,
            )
            with self.assertRaises(SystemExit):
                TRACKER.cmd_record(args)

    def test_market_phases_are_evaluated_separately(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            self.write_ledger(ledger, [
                {"type": "prediction", "date": "2026-09-08", "market_phase": "preopen", "probs": {"up": 30}},
                {"type": "prediction", "date": "2026-09-08", "market_phase": "auction", "probs": {"up": 60}},
            ])
            preopen, _ = TRACKER.load_ledger(ledger, market_phase="preopen")
            auction, _ = TRACKER.load_ledger(ledger, market_phase="auction")
            self.assertEqual(preopen["2026-09-08"]["probs"]["up"], 30)
            self.assertEqual(auction["2026-09-08"]["probs"]["up"], 60)


class ReportOutputTest(unittest.TestCase):
    def build_paired_ledger(self, path):
        Path(path).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
            {
                "type": "prediction", "date": "2026-09-01", "regime": "S3",
                "probs": {"up": 60, "side": 30, "down": 10}, "opportunity": 78,
                "top_sector": "半导体", "top_sectors": ["半导体", "PCB", "低空经济"],
                "r1": 3860, "s1": 3800,
            },
            {
                "type": "result", "date": "2026-09-01", "z_atr": 0.62, "actual_state": "up",
                "top_sectors": ["半导体/算力", "农业", "化工"], "close": 3842, "high": 3855, "low": 3805,
            },
            {
                "type": "prediction", "date": "2026-09-02", "regime": "S2",
                "probs": {"up": 25, "side": 50, "down": 25}, "opportunity": 40,
                "top_sector": "农业",
            },
            {
                "type": "result", "date": "2026-09-02", "z_atr": 0.1, "actual_state": "side",
                "top_sectors": ["农业种植", "军工"],
            },
        ]), encoding="utf-8")

    def test_report_outputs_top3_metric_lines(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            self.build_paired_ledger(ledger)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                TRACKER.cmd_report(argparse.Namespace(ledger=ledger, window=20))
            output = buffer.getvalue()
            for fragment in (
                "Brier Score",
                "三态方向命中率",
                "主线 Top1 命中率",
                "主线 Top3>=1 命中率",
                "主线 Top3>=2 命中率",
                "点位有效率",
                "概率校准度",
            ):
                self.assertIn(fragment, output)

    def test_report_without_pairs_explains_ledger_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                TRACKER.cmd_report(argparse.Namespace(ledger=ledger, window=20))
            self.assertIn("暂无配对完成", buffer.getvalue())

    def test_report_denominators_only_include_recorded_evidence(self):
        """缺主线记录不计 Top1 分母；缺 high/low 的点位是不可核验，不用 close 顶替计入。"""
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            rows = [
                {"type": "prediction", "date": "2026-09-01", "probs": {"up": 60, "side": 30, "down": 10},
                 "top_sector": "", "top_sectors": [], "r1": 96, "s1": 94},
                {"type": "result", "date": "2026-09-01", "actual_state": "up", "top_sectors": ["农业"],
                 "close": 95},
                {"type": "prediction", "date": "2026-09-02", "probs": {"up": 25, "side": 50, "down": 25},
                 "top_sector": "半导体", "top_sectors": ["半导体", "PCB"], "r1": 100, "s1": 90},
                {"type": "result", "date": "2026-09-02", "actual_state": "side", "top_sectors": ["半导体"],
                 "close": 102, "high": 105, "low": 95},
            ]
            Path(ledger).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                TRACKER.cmd_report(argparse.Namespace(window=20, ledger=ledger))
            output = buffer.getvalue()
            self.assertIn("主线 Top1 命中率   : 1/1 = 100.0%", output)
            self.assertIn("主线 Top3>=1 命中率: 1/1 = 100.0%", output)
            # 09-01 两点位缺 high/low => unverifiable 不计；09-02 r1=100 被 high=105 触及（失败），s1=90 未破（有效）
            self.assertIn("1/2 = 50.0%", output)
            self.assertNotIn("1/3 = 33.3%", output)


class DailyScoresLedgerTest(unittest.TestCase):
    def test_load_daily_ledger_normalizes_legacy_state_suffix(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = Path(temporary) / "daily_scores.jsonl"
            daily.write_text(json.dumps({
                "type": "daily_review", "date": "2026-09-04",
                "mainline_sector": "半导体", "mainline_state": "强化期",
            }, ensure_ascii=False) + "\n", encoding="utf-8")
            records = TRACKER.load_daily_ledger(str(daily))
            self.assertEqual(records[0]["mainline_state"], "强化")

    def test_record_daily_writes_metrics(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            record = argparse.Namespace(
                date="2026-09-04", up_ratio=43.44, premium=1.2, promotion=50.0,
                break_rate=48.0, volume_dev=-8.0, sentiment_total=62.0,
                capital_continuity=71.0, opportunity=66.0, top_sector="半导体",
                daily_ledger=daily, backfill=True,
            )
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(record)
            lines = [json.loads(line) for line in Path(daily).read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)
            rec = lines[0]
            self.assertEqual(rec["type"], "daily_review")
            self.assertEqual(rec["date"], "2026-09-04")
            self.assertEqual(rec["up_ratio"], 43.44)
            self.assertEqual(rec["top_sector"], "半导体")

    def test_record_daily_requires_at_least_one_metric(self):
        record = argparse.Namespace(
            date="2026-09-04", up_ratio=None, premium=None, promotion=None,
            break_rate=None, volume_dev=None, sentiment_total=None,
            capital_continuity=None, opportunity=None, top_sector="",
            daily_ledger="unused.jsonl",
        )
        with self.assertRaises(SystemExit):
            TRACKER.cmd_record_daily(record)

    def test_record_daily_rejects_out_of_range(self):
        record = argparse.Namespace(
            date="2026-09-04", up_ratio=143.0, premium=None, promotion=None,
            break_rate=None, volume_dev=None, sentiment_total=None,
            capital_continuity=None, opportunity=None, top_sector="",
            daily_ledger="unused.jsonl",
        )
        with self.assertRaises(SystemExit):
            TRACKER.cmd_record_daily(record)

    def test_report_daily_threshold_percentiles(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            # 7 个连续交易日 (每日评分语义上必须属于交易日, 不得使用周末日期)
            trading_days = ["2026-08-31", "2026-09-01", "2026-09-02", "2026-09-03",
                            "2026-09-04", "2026-09-07", "2026-09-08"]
            for day, ratio in zip(trading_days, [30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0]):
                record = argparse.Namespace(
                    date=day, up_ratio=ratio, premium=1.0,
                    promotion=50.0, break_rate=30.0, volume_dev=0.0,
                    sentiment_total=60.0, capital_continuity=None, opportunity=None,
                    top_sector="", daily_ledger=daily, backfill=True,
                )
                with redirect_stdout(io.StringIO()):
                    TRACKER.cmd_record_daily(record)
            # 同日期重复写入 => 后写覆盖, 不产生重复样本
            dup = argparse.Namespace(
                date="2026-09-07", up_ratio=95.0, premium=1.0, promotion=50.0,
                break_rate=30.0, volume_dev=0.0, sentiment_total=60.0,
                capital_continuity=None, opportunity=None, top_sector="", daily_ledger=daily,
                backfill=True,
            )
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(dup)
            report = argparse.Namespace(window=60, daily_ledger=daily)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                TRACKER.cmd_report_daily(report)
            output = buffer.getvalue()
            self.assertIn("涨跌家数比%", output)
            self.assertIn("固定阈值历史落位", output)
            # 70 阈值落位: 去重后 7 个值 (30..80,95), <=70 的有 5 个 => P71
            self.assertIn("70 -> P71", output)
            self.assertIn("样本 7 日 < 60 日", output)

def _daily_namespace(date, daily, **overrides):
    """构造 cmd_record_daily 所需的最小 Namespace，便于战术台账测试。"""
    base = dict(
        date=date, up_ratio=None, premium=None, promotion=None, break_rate=None,
        volume_dev=None, sentiment_total=None, capital_continuity=None,
        opportunity=60.0, top_sector="", daily_ledger=daily, backfill=True,
    )
    base.update(overrides)
    return argparse.Namespace(**base)


class TacticLedgerTest(unittest.TestCase):
    def test_record_daily_persists_tactic_types(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily,
                    rotation_type="electric_fan", divergence_type="core_desertion",
                ))
            rec = json.loads(Path(daily).read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["rotation_type"], "electric_fan")
            self.assertEqual(rec["divergence_type"], "core_desertion")

    def test_reconcile_tactics_backfills_outcomes(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily,
                    rotation_type="electric_fan", divergence_type="core_desertion",
                ))
                TRACKER.cmd_reconcile_tactics(argparse.Namespace(
                    date="2026-09-28", rotation_outcome="confirmed",
                    divergence_outcome="failed", note="次日主线延续", daily_ledger=daily,
                ))
            rec = TRACKER.load_daily_ledger(daily)[0]
            self.assertEqual(rec["rotation_outcome"], "confirmed")
            self.assertEqual(rec["divergence_outcome"], "failed")
            self.assertEqual(rec["tactic_outcome_note"], "次日主线延续")
            self.assertIn("tactic_reconciled_at", rec)

    def test_reconcile_requires_recorded_conclusion(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace("2026-09-28", daily))
            with self.assertRaises(SystemExit):
                TRACKER.cmd_reconcile_tactics(argparse.Namespace(
                    date="2026-09-28", rotation_outcome="confirmed",
                    divergence_outcome=None, note="", daily_ledger=daily,
                ))

    def test_report_tactics_hit_rate_excludes_unverifiable(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                # 4 个连续交易日 (每日评分语义上必须属于交易日, 不得使用周末日期)
                days = ["2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24"]
                for i, (rot, outcome) in enumerate([
                    ("electric_fan", "confirmed"),
                    ("electric_fan", "failed"),
                    ("mainline_focused", "confirmed"),
                    ("mainline_focused", "unverifiable"),
                ]):
                    day = days[i]
                    TRACKER.cmd_record_daily(_daily_namespace(day, daily, rotation_type=rot))
                    TRACKER.cmd_reconcile_tactics(argparse.Namespace(
                        date=day, rotation_outcome=outcome, divergence_outcome=None,
                        note="", daily_ledger=daily,
                    ))
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                TRACKER.cmd_report_tactics(argparse.Namespace(window=60, daily_ledger=daily))
            output = buffer.getvalue()
            # electric_fan 命中 1/2 = 50%，mainline_focused 命中 1/1 = 100%（unverifiable 不入分母）
            self.assertIn("electric_fan", output)
            self.assertIn("命中 1 / 2 (50.0%)", output)
            self.assertIn("mainline_focused", output)
            self.assertIn("[unverifiable 1]", output)
            self.assertIn("合计命中率: 2 / 3", output)


    def test_record_daily_merges_across_skills(self):
        """daily-review 落情绪分后，sector-rotation 追加战术结论不得清空情绪分。"""
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, up_ratio=55.0, sentiment_total=68.0,
                    mainline_sector="半导体", mainline_state="强化", sei=42.0,
                ))
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily,
                    rotation_type="mainline_focused", divergence_type="healthy_resonance",
                ))
            rec = TRACKER.load_daily_ledger(daily)[0]
            self.assertEqual(rec["up_ratio"], 55.0)
            self.assertEqual(rec["sentiment_total"], 68.0)
            self.assertEqual(rec["mainline_sector"], "半导体")
            self.assertEqual(rec["sei"], 42.0)
            self.assertEqual(rec["rotation_type"], "mainline_focused")
            self.assertEqual(rec["divergence_type"], "healthy_resonance")

    def test_record_daily_clears_stale_state_on_mainline_switch(self):
        """换主线且未显式提供新状态时，旧主线的 mainline_state/sei 必须清理，避免口径串线。"""
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, mainline_sector="半导体",
                    mainline_state="强化", sei=42.0,
                ))
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, mainline_sector="通信设备",
                ))
            rec = TRACKER.load_daily_ledger(daily)[0]
            self.assertEqual(rec["mainline_sector"], "通信设备")
            self.assertNotIn("mainline_state", rec)
            self.assertNotIn("sei", rec)

    def test_record_daily_keeps_explicit_state_on_mainline_switch(self):
        """换主线并显式提供新状态时，应写入新主线的 mainline_state/sei。"""
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, mainline_sector="半导体",
                    mainline_state="强化", sei=42.0,
                ))
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, mainline_sector="通信设备",
                    mainline_state="启动", sei=61.0,
                ))
            rec = TRACKER.load_daily_ledger(daily)[0]
            self.assertEqual(rec["mainline_sector"], "通信设备")
            self.assertEqual(rec["mainline_state"], "启动")
            self.assertEqual(rec["sei"], 61.0)

    def test_record_daily_keeps_state_when_mainline_unchanged(self):
        """主线未变时，追加其它批次字段不得清空既有 mainline_state/sei。"""
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, mainline_sector="半导体",
                    mainline_state="强化", sei=42.0,
                ))
                TRACKER.cmd_record_daily(_daily_namespace(
                    "2026-09-28", daily, mainline_sector="半导体",
                    rotation_type="mainline_focused",
                ))
            rec = TRACKER.load_daily_ledger(daily)[0]
            self.assertEqual(rec["mainline_state"], "强化")
            self.assertEqual(rec["sei"], 42.0)
            self.assertEqual(rec["rotation_type"], "mainline_focused")


class MigrateLedgerTest(unittest.TestCase):
    def test_migrate_counts_and_writes_all_backfilled_fields(self):
        """migrate 须把 model_version / formula_version 的补写也计入 changed 并落盘。"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "predictions.jsonl"
            # 仅有 schema_version，缺 model_version / formula_version
            path.write_text(
                json.dumps({"type": "prediction", "date": "2026-09-01", "schema_version": "v1"}) + "\n",
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()) as out:
                changed = TRACKER.migrate_ledger(str(path))
            self.assertEqual(changed, 2)
            self.assertIn("MIGRATE", out.getvalue())
            rec = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["model_version"], "legacy")
            self.assertEqual(rec["formula_version"], "legacy")

    def test_migrate_reports_noop_when_all_fields_present(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "predictions.jsonl"
            path.write_text(
                json.dumps({"type": "prediction", "date": "2026-09-01",
                            "schema_version": "v1", "model_version": "v1",
                            "formula_version": "v1"}) + "\n",
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()) as out:
                changed = TRACKER.migrate_ledger(str(path))
            self.assertEqual(changed, 0)
            self.assertIn("无需迁移", out.getvalue())

    def test_append_record_handles_missing_trailing_newline(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "ledger.jsonl"
            # 模拟此前写入中断导致的无末尾换行符
            path.write_text('{"type": "init"}', encoding="utf-8")
            TRACKER.append_record(str(path), {"type": "second"})
            lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0]["type"], "init")
            self.assertEqual(lines[1]["type"], "second")


class BackfillGateTest(unittest.TestCase):
    """record / result / record-daily 必须透传 current_time 与 --backfill。"""

    @staticmethod
    def _validator(calls, ok=True):
        def fake_validate(date_str, phase, closed_days=None, today=None,
                          current_time=None, allow_backfill=False, allow_uncovered=False):
            calls.append({
                "date": date_str, "phase": phase, "current_time": current_time,
                "allow_backfill": allow_backfill,
            })
            return (True, "") if ok else (False, "非交易日，backfill 不可放行")
        return fake_validate

    def test_record_passes_new_signature_and_backfill(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            calls = []
            args = argparse.Namespace(
                date="2026-09-03", regime="S3", p_up=55, p_side=30, p_down=15,
                opportunity=70, top_sector="半导体", top_sectors="半导体",
                r1=None, s1=None, ledger=ledger, market_phase="preopen", backfill=True,
            )
            with mock.patch("trading_calendar.validate_record_date", self._validator(calls)):
                with redirect_stdout(io.StringIO()):
                    TRACKER.cmd_record(args)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["date"], "2026-09-03")
            self.assertEqual(calls[0]["phase"], "preopen")
            self.assertTrue(calls[0]["current_time"])
            self.assertIs(calls[0]["allow_backfill"], True)

    def test_result_and_record_daily_pass_backfill(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            daily = str(Path(temporary) / "daily_scores.jsonl")
            calls = []
            result_args = argparse.Namespace(
                date="2026-09-03", z_atr=0.5, top_sectors="半导体", ledger=ledger,
                close=None, high=None, low=None, backfill=True,
            )
            daily_args = _daily_namespace("2026-09-03", daily, backfill=True)
            with mock.patch("trading_calendar.validate_record_date", self._validator(calls)):
                with redirect_stdout(io.StringIO()):
                    TRACKER.cmd_result(result_args)
                    TRACKER.cmd_record_daily(daily_args)
            self.assertEqual([call["phase"] for call in calls], ["close_review", "close_review"])
            self.assertTrue(all(call["allow_backfill"] is True for call in calls))
            self.assertTrue(all(call["current_time"] for call in calls))

    def test_gate_still_blocks_when_validator_rejects_even_with_backfill(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            calls = []
            args = argparse.Namespace(
                date="2026-09-06", regime="S3", p_up=55, p_side=30, p_down=15,
                opportunity=70, top_sector="", top_sectors="", r1=None, s1=None,
                ledger=ledger, market_phase="preopen", backfill=True,
            )
            with mock.patch("trading_calendar.validate_record_date", self._validator(calls, ok=False)):
                with self.assertRaisesRegex(SystemExit, r"BLOCKED"):
                    with redirect_stdout(io.StringIO()):
                        TRACKER.cmd_record(args)
            self.assertEqual(len(calls), 1)
            self.assertIs(calls[0]["allow_backfill"], True)

    def test_cli_help_exposes_backfill_and_market_divergence_type(self):
        for command in ("record", "result", "record-daily"):
            output = subprocess.run(
                [sys.executable, str(MODULE_PATH), command, "--help"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
            ).stdout
            self.assertIn("--backfill", output)
        output = subprocess.run(
            [sys.executable, str(MODULE_PATH), "record-daily", "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        ).stdout
        self.assertIn("--market-divergence-type", output)
        self.assertIn("extreme_polarization", output)


class MainlineStateNormalizationTest(unittest.TestCase):
    def test_shares_lifecycle_normalization(self):
        from tools.calculations.lifecycle import LIFECYCLE_ALIASES, normalize_lifecycle_state

        for value, expected in (("启动", "启动"), ("启动期", "启动"),
                                ("高位分歧", "分歧"), ("衰竭期", "退潮"),
                                ("retreat", "退潮")):
            self.assertEqual(TRACKER.normalize_mainline_state(value), expected)
            self.assertEqual(normalize_lifecycle_state(value), expected)
        self.assertIsNone(TRACKER.normalize_mainline_state(None))
        self.assertEqual(TRACKER.normalize_mainline_state("未知阶段"), "N/A")
        self.assertNotIn("未知阶段", TRACKER.normalize_mainline_state("未知阶段"))
        self.assertTrue(set(LIFECYCLE_ALIASES.values()) <= set(TRACKER.MAINLINE_STATES))

    def test_record_daily_keeps_market_divergence_separate_from_core_divergence(self):
        with tempfile.TemporaryDirectory() as temporary:
            daily = str(Path(temporary) / "daily_scores.jsonl")
            args = _daily_namespace(
                "2026-09-28", daily,
                divergence_type="core_desertion",
                market_divergence_type="extreme_polarization",
                mainline_state="启动期", mainline_sector="半导体",
            )
            def always_ok(date_str, phase, **kwargs):
                return True, ""

            with mock.patch("trading_calendar.validate_record_date", always_ok):
                with redirect_stdout(io.StringIO()):
                    TRACKER.cmd_record_daily(args)
            rec = TRACKER.load_daily_ledger(daily)[0]
            self.assertEqual(rec["divergence_type"], "core_desertion")
            self.assertEqual(rec["market_divergence_type"], "extreme_polarization")
            self.assertEqual(rec["mainline_state"], "启动")
        self.assertNotIn("extreme_polarization", TRACKER.DIVERGENCE_TYPES)
        self.assertNotIn("core_desertion", TRACKER.MARKET_DIVERGENCE_TYPES)


if __name__ == "__main__":
    unittest.main()
