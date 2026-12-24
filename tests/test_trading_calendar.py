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
from datetime import date
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "trading_calendar.py"
SPEC = importlib.util.spec_from_file_location("trading_calendar", MODULE_PATH)
TC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TC)

HANDOFF_PATH = Path(__file__).resolve().parents[1] / "scripts" / "handoff_store.py"
HANDOFF_SPEC = importlib.util.spec_from_file_location("handoff_store_tc", HANDOFF_PATH)
STORE = importlib.util.module_from_spec(HANDOFF_SPEC)
HANDOFF_SPEC.loader.exec_module(STORE)

TRACKER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "eval_tracker.py"
TRACKER_SPEC = importlib.util.spec_from_file_location("eval_tracker_tc", TRACKER_PATH)
TRACKER = importlib.util.module_from_spec(TRACKER_SPEC)
TRACKER_SPEC.loader.exec_module(TRACKER)

EMPTY_CLOSED = set()
FAKE_TODAY_ENV = {
    "STOCK_PROMPT_FAKE_TODAY": "2026-11-15",
    "STOCK_PROMPT_ALLOW_FAKE_TODAY": "1",
}


class TradingCalendarPureTest(unittest.TestCase):
    """周末规则 + closed_dates 节假日表的确定性推算 (显式传入 closed_days, 不依赖真实时钟)。"""

    def test_is_trading_day_weekend_and_weekday(self):
        self.assertFalse(TC.is_trading_day(date(2026, 11, 15), EMPTY_CLOSED))  # 星期日
        self.assertFalse(TC.is_trading_day(date(2026, 11, 14), EMPTY_CLOSED))  # 星期六
        self.assertTrue(TC.is_trading_day(date(2026, 11, 13), EMPTY_CLOSED))  # 星期五
        self.assertTrue(TC.is_trading_day(date(2026, 11, 16), EMPTY_CLOSED))  # 星期一

    def test_closed_dates_table_is_honored(self):
        closed = {date(2026, 11, 16)}
        self.assertFalse(TC.is_trading_day(date(2026, 11, 16), closed))
        self.assertEqual(TC.next_trading_day(date(2026, 11, 13), closed), date(2026, 11, 17))

    def test_next_and_prev_across_weekend(self):
        self.assertEqual(TC.next_trading_day(date(2026, 11, 13), EMPTY_CLOSED), date(2026, 11, 16))
        self.assertEqual(TC.prev_trading_day(date(2026, 11, 16), EMPTY_CLOSED), date(2026, 11, 13))

    def test_resolve_target_trading_day(self):
        self.assertEqual(TC.resolve_target_trading_day(date(2026, 11, 15), EMPTY_CLOSED), date(2026, 11, 16))
        self.assertEqual(TC.resolve_target_trading_day(date(2026, 11, 16), EMPTY_CLOSED), date(2026, 11, 16))

    def test_repo_calendar_covers_november_2026(self):
        # 真实日历文件下的 2026-11 案例回归 (11 月无 A 股法定假日)
        self.assertEqual(TC.resolve_target_trading_day(date(2026, 11, 15)), date(2026, 11, 16))
        self.assertEqual(TC.next_trading_day(date(2026, 11, 13)), date(2026, 11, 16))


class ValidateRecordDateGateTest(unittest.TestCase):
    def test_future_date_must_equal_next_trading_day(self):
        ok, message = TC.validate_record_date("2026-11-17", "preopen", EMPTY_CLOSED, today=date(2026, 11, 15))
        self.assertFalse(ok)
        self.assertIn("应为 2026-11-16", message)

    def test_next_trading_day_target_passes(self):
        ok, _ = TC.validate_record_date("2026-11-16", "preopen", EMPTY_CLOSED, today=date(2026, 11, 15))
        self.assertTrue(ok)

    def test_non_trading_day_is_rejected_even_for_backfill(self):
        ok, message = TC.validate_record_date("2026-11-15", "preopen", EMPTY_CLOSED, today=date(2026, 11, 15))
        self.assertFalse(ok)
        self.assertIn("不是 A 股交易日", message)

    def test_backfill_past_trading_day_passes_without_future_rule(self):
        ok, _ = TC.validate_record_date("2026-11-13", "result", EMPTY_CLOSED, today=date(2026, 11, 15))
        self.assertTrue(ok)


class TradingCalendarCliTest(unittest.TestCase):
    def test_resolve_target_cli(self):
        env = dict(os.environ, **FAKE_TODAY_ENV, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        proc = subprocess.run(
            [sys.executable, "scripts/trading_calendar.py", "resolve-target", "--date", "2026-11-15"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["target_trading_date"], "2026-11-16")
        self.assertTrue(payload["derived"])

    def test_validate_record_cli_blocks_wrong_target(self):
        env = dict(os.environ, **FAKE_TODAY_ENV, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        proc = subprocess.run(
            [sys.executable, "scripts/trading_calendar.py", "validate-record", "--date", "2026-11-17", "--phase", "preopen"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
        )
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("2026-11-16", payload["message"])


class EvalRecordGateIntegrationTest(unittest.TestCase):
    """eval record 经 cmd_record 走真实门禁: 错期目标被 [BLOCKED], 正确目标落盘为 11-16。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_fake = os.environ.get("STOCK_PROMPT_FAKE_TODAY")
        self._prev_allow = os.environ.get("STOCK_PROMPT_ALLOW_FAKE_TODAY")
        self._prev_artifact = os.environ.get("STOCK_PROMPT_ARTIFACT_DIR")
        os.environ["STOCK_PROMPT_FAKE_TODAY"] = "2026-11-15"
        os.environ["STOCK_PROMPT_ALLOW_FAKE_TODAY"] = "1"
        os.environ["STOCK_PROMPT_ARTIFACT_DIR"] = str(Path(self._tmp.name) / "artifacts")

    def tearDown(self):
        if self._prev_fake is None:
            os.environ.pop("STOCK_PROMPT_FAKE_TODAY", None)
        else:
            os.environ["STOCK_PROMPT_FAKE_TODAY"] = self._prev_fake
        if self._prev_allow is None:
            os.environ.pop("STOCK_PROMPT_ALLOW_FAKE_TODAY", None)
        else:
            os.environ["STOCK_PROMPT_ALLOW_FAKE_TODAY"] = self._prev_allow
        if self._prev_artifact is None:
            os.environ.pop("STOCK_PROMPT_ARTIFACT_DIR", None)
        else:
            os.environ["STOCK_PROMPT_ARTIFACT_DIR"] = self._prev_artifact
        self._tmp.cleanup()

    @staticmethod
    def _namespace(date_str, ledger):
        return argparse.Namespace(
            date=date_str, regime="S6", p_up=6, p_side=25, p_down=69,
            opportunity=24, top_sector="影视院线", top_sectors="影视院线, 银行",
            r1=3676.0, s1=3593.0, ledger=ledger, backfill=True,
        )

    def test_wrong_future_target_is_blocked(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            with self.assertRaises(SystemExit) as ctx:
                TRACKER.cmd_record(self._namespace("2026-11-17", ledger))
            self.assertIn("[BLOCKED]", str(ctx.exception))
            self.assertFalse(Path(ledger).exists(), "门禁拦截后不得落盘")

    def test_correct_target_is_recorded(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = str(Path(temporary) / "predictions.jsonl")
            with redirect_stdout(io.StringIO()):
                TRACKER.cmd_record(self._namespace("2026-11-16", ledger))
            lines = [json.loads(line) for line in Path(ledger).read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(lines[0]["date"], "2026-11-16")
            self.assertEqual(lines[0]["market_phase"], "preopen")


class HandoffDateGateTest(unittest.TestCase):
    @staticmethod
    def _payload(as_of, report_type="prediction", trading_date=None):
        payload = {
            "report_type": report_type,
            "as_of": as_of,
            "source_count": 3,
            "coverage": "87.5%",
            "scored_weight": "87.5%",
            "confidence": "中",
            "market_regime": "S6",
            "primary_sectors": [],
            "watchlist": [],
            "risk_flags": [],
            "next_triggers": [],
            "review_delta": {
                "previous_snapshot_id": None,
                "changed_facts": [],
                "conclusion_delta": [],
                "confirmed_hypotheses": [],
                "invalidated_hypotheses": [],
                "unchanged_but_important": [],
            },
        }
        if trading_date:
            payload["trading_date"] = trading_date
        return payload

    def test_weekend_as_of_auto_advances_to_next_trading_day(self):
        with patch.dict(os.environ, FAKE_TODAY_ENV):
            prepared = STORE.prepare_handoff(self._payload("2026-11-15 22:00 + 周末盘前推演"), model_version="8.1.1")
        self.assertEqual(prepared["trading_date"], "2026-11-16")
        self.assertIn("自动顺延", prepared.get("trading_date_note", ""))

    def test_explicit_non_trading_trading_date_is_rejected(self):
        with patch.dict(os.environ, FAKE_TODAY_ENV):
            with self.assertRaises(ValueError):
                STORE.prepare_handoff(self._payload("2026-11-15 22:00", trading_date="2026-11-15"), "8.1.1")

    def test_trading_day_payload_unchanged(self):
        prepared = STORE.prepare_handoff(
            self._payload("2026-11-16 08:35", trading_date="2026-11-16"), model_version="8.1.1",
            allow_backfill=True)
        self.assertEqual(prepared["trading_date"], "2026-11-16")
        self.assertNotIn("trading_date_note", prepared)

    def test_non_prediction_types_keep_original_semantics(self):
        prepared = STORE.prepare_handoff(
            self._payload("2026-11-16 20:00", report_type="daily"),
            model_version="8.1.1", allow_backfill=True)
        self.assertEqual(prepared["trading_date"], "2026-11-16")

    def test_non_prediction_types_reject_non_trading_day(self):
        """公共契约要求所有 report_type 的 trading_date 都是有效交易日。"""
        with self.assertRaisesRegex(ValueError, "不是 A 股交易日"):
            STORE.prepare_handoff(self._payload("2026-11-15 20:00", report_type="daily"), model_version="8.1.1")


class CoverageYearGateTest(unittest.TestCase):
    """covered_years 之外的年份默认拒绝，allow_uncovered 仅显式放行。"""

    def test_uncovered_year_is_not_trading_day(self):
        self.assertFalse(TC.is_trading_day(date(2028, 1, 4), EMPTY_CLOSED))
        self.assertTrue(TC.is_trading_day(date(2028, 1, 4), EMPTY_CLOSED, allow_uncovered=True))

    def test_next_and_prev_uncovered_year_raise_instead_of_looping(self):
        with self.assertRaises(ValueError) as ctx:
            TC.next_trading_day(date(2028, 1, 1), EMPTY_CLOSED)
        self.assertIn("未覆盖", str(ctx.exception))
        self.assertEqual(
            TC.next_trading_day(date(2028, 1, 1), EMPTY_CLOSED, allow_uncovered=True),
            date(2028, 1, 3),
        )
        with self.assertRaises(ValueError):
            TC.prev_trading_day(date(2028, 1, 1), EMPTY_CLOSED)
        self.assertEqual(
            TC.prev_trading_day(date(2028, 1, 4), EMPTY_CLOSED, allow_uncovered=True),
            date(2028, 1, 3),
        )

    def test_resolve_target_uncovered_year(self):
        with self.assertRaises(ValueError):
            TC.resolve_target_trading_day(date(2028, 1, 1), EMPTY_CLOSED)
        self.assertEqual(
            TC.resolve_target_trading_day(date(2028, 1, 1), EMPTY_CLOSED, allow_uncovered=True),
            date(2028, 1, 3),
        )

    def test_validate_record_rejects_uncovered_year_unless_allowed(self):
        ok, message = TC.validate_record_date(
            "2028-01-04", "preopen", EMPTY_CLOSED, today=date(2028, 1, 3)
        )
        self.assertFalse(ok)
        self.assertIn("未覆盖", message)
        ok, _ = TC.validate_record_date(
            "2028-01-04", "preopen", EMPTY_CLOSED,
            today=date(2028, 1, 3), allow_uncovered=True,
        )
        self.assertTrue(ok)


class PhaseWindowGateTest(unittest.TestCase):
    """阶段窗口：收盘后补写 preopen 拒绝，allow_backfill 放行。"""

    TODAY = date(2026, 11, 16)

    def test_preopen_window(self):
        ok, message = TC.validate_record_date(
            "2026-11-16", "preopen", EMPTY_CLOSED,
            today=self.TODAY, current_time="09:00",
        )
        self.assertTrue(ok, message)
        ok, message = TC.validate_record_date(
            "2026-11-16", "preopen", EMPTY_CLOSED,
            today=self.TODAY, current_time="16:00",
        )
        self.assertFalse(ok)
        self.assertIn("allow_backfill", message)
        ok, _ = TC.validate_record_date(
            "2026-11-16", "preopen", EMPTY_CLOSED,
            today=self.TODAY, current_time="16:00", allow_backfill=True,
        )
        self.assertTrue(ok)

    def test_auction_and_intraday_windows(self):
        ok, message = TC.validate_record_date(
            "2026-11-16", "auction", EMPTY_CLOSED,
            today=self.TODAY, current_time="09:26",
        )
        self.assertTrue(ok, message)
        ok, _ = TC.validate_record_date(
            "2026-11-16", "intraday", EMPTY_CLOSED,
            today=self.TODAY, current_time="14:00",
        )
        self.assertTrue(ok)
        ok, _ = TC.validate_record_date(
            "2026-11-16", "intraday", EMPTY_CLOSED,
            today=self.TODAY, current_time="08:00",
        )
        self.assertFalse(ok)

    def test_close_review_and_rotation(self):
        ok, _ = TC.validate_record_date(
            "2026-11-16", "close_review", EMPTY_CLOSED,
            today=self.TODAY, current_time="16:00",
        )
        self.assertTrue(ok)
        ok, _ = TC.validate_record_date(
            "2026-11-16", "close_review", EMPTY_CLOSED,
            today=self.TODAY, current_time="10:00",
        )
        self.assertFalse(ok)
        ok, _ = TC.validate_record_date(
            "2026-11-16", "rotation", EMPTY_CLOSED,
            today=self.TODAY, current_time="03:00",
        )
        self.assertTrue(ok)


class FakeTodaySwitchTest(unittest.TestCase):
    def test_fake_today_requires_allow_switch(self):
        with patch.dict(os.environ, {"STOCK_PROMPT_FAKE_TODAY": "2020-01-01"}, clear=False):
            os.environ.pop("STOCK_PROMPT_ALLOW_FAKE_TODAY", None)
            self.assertEqual(TC.fake_today(), date.today())
        with patch.dict(os.environ, {
            "STOCK_PROMPT_FAKE_TODAY": "2020-01-01",
            "STOCK_PROMPT_ALLOW_FAKE_TODAY": "1",
        }):
            self.assertEqual(TC.fake_today(), date(2020, 1, 1))


class TradingCalendarCliMetaTest(unittest.TestCase):
    def _run(self, *args, **env_overrides):
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        env.update(FAKE_TODAY_ENV)
        env.update(env_overrides)
        proc = subprocess.run(
            [sys.executable, "scripts/trading_calendar.py", *args],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_today_and_is_trading_expose_calendar_meta(self):
        today = self._run("today")
        self.assertEqual(today["calendar_covered_years"], [2025, 2026, 2027])
        self.assertEqual(today["calendar_precision"], "holiday_calendar")
        # 2027 已纳入覆盖：元旦休市，节后首个工作日恢复交易。
        yuandan = self._run("is-trading", "--date", "2027-01-01")
        self.assertFalse(yuandan["is_trading_day"])
        self.assertEqual(yuandan["calendar_precision"], "holiday_calendar")
        first_open = self._run("is-trading", "--date", "2027-01-04")
        self.assertTrue(first_open["is_trading_day"])
        outside = self._run("is-trading", "--date", "2028-01-04")
        self.assertFalse(outside["is_trading_day"])
        self.assertEqual(outside["calendar_precision"], "weekday_fallback")
        allowed = self._run("is-trading", "--date", "2028-01-04", "--allow-uncovered")
        self.assertTrue(allowed["is_trading_day"])

    def test_validate_record_cli_phase_window_flags(self):
        same_day = {"STOCK_PROMPT_FAKE_TODAY": "2026-11-16"}
        base = ["validate-record", "--date", "2026-11-16", "--phase", "preopen"]
        rejected = self._run(*base, "--current-time", "16:00", **same_day)
        self.assertFalse(rejected["ok"])
        self.assertIn("allow_backfill", rejected["message"])
        self.assertIn("calendar_covered_years", rejected)
        backfill = self._run(*base, "--current-time", "16:00", "--allow-backfill", **same_day)
        self.assertTrue(backfill["ok"])
        # 过去交易日的补录必须显式 allow_backfill，不再因为钟点在窗口内就静默放行
        historical = self._run(
            "validate-record", "--date", "2026-11-13", "--phase", "close_review",
            "--current-time", "10:00", **same_day,
        )
        self.assertFalse(historical["ok"])
        self.assertIn("allow_backfill", historical["message"])
        historical_allowed = self._run(
            "validate-record", "--date", "2026-11-13", "--phase", "close_review",
            "--current-time", "10:00", "--allow-backfill", **same_day,
        )
        self.assertTrue(historical_allowed["ok"])
        # 当日 10:00 写收盘台账必须被拦截
        intraday_close = self._run(
            "validate-record", "--date", "2026-11-16", "--phase", "close_review",
            "--current-time", "10:00", **same_day,
        )
        self.assertFalse(intraday_close["ok"])
        uncovered = self._run(
            "validate-record", "--date", "2028-01-04", "--phase", "rotation",
            "--current-time", "09:00", "--allow-uncovered",
        )
        self.assertTrue(uncovered["ok"])
        self.assertEqual(uncovered["calendar_precision"], "weekday_fallback")


if __name__ == "__main__":
    unittest.main()
