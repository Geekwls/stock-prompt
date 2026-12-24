import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock
from datetime import date
from pathlib import Path


MODULE = Path(__file__).resolve().parents[1] / "scripts" / "handoff_store.py"
SPEC = importlib.util.spec_from_file_location("handoff_store", MODULE)
STORE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STORE)


def payload(as_of="2026-09-04 15:00 +08:00", report_type="daily"):
    result = {
        "report_type": report_type,
        "as_of": as_of,
        "source_count": 8,
        "coverage": "82.5%",
        "scored_weight": "80%",
        "confidence": "中",
        "market_regime": "S2",
        "primary_sectors": ["半导体"],
        "watchlist": ["300308"],
        "risk_flags": [],
        "next_triggers": ["放量突破"],
        # daily 写入路径强制要求 review_delta（连续复盘与判断审计）
        "review_delta": {
            "previous_snapshot_id": None,
            "changed_facts": [],
            "conclusion_delta": [],
            "confirmed_hypotheses": [],
            "invalidated_hypotheses": [],
            "unchanged_but_important": [],
        },
    }
    if report_type == "stock":
        result["subject"] = {"type": "stock", "id": "300308", "name": "中际旭创"}
    return result


class HandoffStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev = {k: os.environ.get(k) for k in ("STOCK_PROMPT_STATE_DIR", "STOCK_PROMPT_HOME", "STOCK_PROMPT_ARTIFACT_DIR")}
        os.environ["STOCK_PROMPT_STATE_DIR"] = str(Path(self._tmp.name) / "state")
        os.environ["STOCK_PROMPT_ARTIFACT_DIR"] = str(Path(self._tmp.name) / "artifacts")

    def tearDown(self):
        for k, v in self._prev.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_state_root_with_stock_prompt_home(self):
        with tempfile.TemporaryDirectory() as temporary:
            os.environ["STOCK_PROMPT_HOME"] = temporary
            os.environ.pop("STOCK_PROMPT_STATE_DIR", None)
            self.assertEqual(STORE.state_root(), Path(temporary) / "state")

    def test_prepare_and_atomic_write(self):
        prepared = STORE.prepare_handoff(payload(), model_version="7.0.0", allow_backfill=True)
        with tempfile.TemporaryDirectory() as temporary:
            path = STORE.atomic_write(prepared, Path(temporary))
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["schema_version"], "1.0")
            self.assertEqual(saved["trading_date"], "2026-09-04")
            self.assertEqual(saved["model_version"], "7.0.0")

    def test_legacy_enums_are_normalized_on_write_and_read(self):
        legacy = payload(report_type="close_review")
        legacy["regime_namespace"] = "daily-s0-s6"
        prepared = STORE.prepare_handoff(legacy, model_version="7.0.0", allow_backfill=True)
        self.assertEqual(prepared["report_type"], "daily")
        self.assertEqual(prepared["regime_namespace"], "market-s0-s6")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "handoff-20260904-close_review.json"
            path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            latest = STORE.select_latest(root, within_trading_days=2, reference=date(2026, 9, 7))
            self.assertEqual(latest["handoff"]["report_type"], "daily")
            self.assertEqual(latest["handoff"]["regime_namespace"], "market-s0-s6")

    def test_invalid_payload_is_rejected(self):
        bad = payload()
        bad["coverage"] = "很多"
        with self.assertRaisesRegex(ValueError, "coverage"):
            STORE.prepare_handoff(bad, allow_backfill=True)

    def test_stock_handoffs_are_isolated_by_subject(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = STORE.prepare_handoff(payload(report_type="stock"), "7.0.0", allow_backfill=True)
            second_payload = payload(report_type="stock")
            second_payload["subject"] = {"type": "stock", "id": "600519", "name": "贵州茅台"}
            second = STORE.prepare_handoff(second_payload, "7.0.0", allow_backfill=True)
            first_path = STORE.atomic_write(first, root)
            second_path = STORE.atomic_write(second, root)
            self.assertNotEqual(first_path, second_path)
            self.assertTrue(first_path.name.endswith("stock-300308.json"))
            latest = STORE.select_latest(
                root, within_trading_days=5, report_type="stock",
                reference=date(2026, 9, 7), subject="600519",
            )
            self.assertEqual(latest["handoff"]["subject"]["name"], "贵州茅台")

    def test_stock_handoff_requires_subject(self):
        with self.assertRaisesRegex(ValueError, "subject"):
            STORE.prepare_handoff(payload(report_type="stock") | {"subject": None}, allow_backfill=True)

    def test_structured_trigger_is_validated(self):
        item = payload()
        item["next_triggers"] = [{"id": "T1", "condition": "放量突破", "status": "pending"}]
        self.assertEqual(STORE.validate_handoff(item), [])
        item["next_triggers"][0]["status"] = "maybe"
        self.assertTrue(any("status" in error for error in STORE.validate_handoff(item)))

    def test_reconciled_trigger_statuses_are_accepted(self):
        """reconcile_watchlist_triggers 的核销输出必须能写回 Handoff。"""
        item = payload()
        item["next_triggers"] = [
            {"id": "T1", "condition": "放量突破", "status": "abandoned"},
            {"id": "T2", "condition": "分时均线承接", "status": "stop_loss"},
        ]
        self.assertEqual(STORE.validate_handoff(item), [])

    def test_daily_write_requires_review_delta_but_read_stays_lenient(self):
        item = payload()
        item.pop("review_delta")
        # 读取路径（validate_handoff 默认）保持宽松，历史文件仍可读
        self.assertEqual(STORE.validate_handoff(item), [])
        with self.assertRaisesRegex(ValueError, "review_delta"):
            STORE.prepare_handoff(item, "8.1.6", allow_backfill=True)

    def test_daily_write_rejects_non_trading_day(self):
        weekend = payload(as_of="2026-09-05 15:00 +08:00")  # 星期六
        with self.assertRaisesRegex(ValueError, "不是 A 股交易日"):
            STORE.prepare_handoff(weekend, "8.1.6")

    def test_prediction_write_also_requires_review_delta(self):
        item = payload(report_type="prediction")
        item.pop("review_delta")
        # 读取路径保持宽松
        self.assertEqual(STORE.validate_handoff(item), [])
        with self.assertRaisesRegex(ValueError, "review_delta"):
            STORE.prepare_handoff(item, "8.1.13", allow_backfill=True)
        allowed = STORE.prepare_handoff(payload(report_type="prediction"), "8.1.13", allow_backfill=True)
        self.assertEqual(allowed["report_type"], "prediction")

    def test_rotation_and_stock_do_not_require_review_delta(self):
        for report_type in ("rotation", "stock"):
            item = payload(report_type=report_type)
            item.pop("review_delta")
            prepared = STORE.prepare_handoff(item, "8.1.13", allow_backfill=True)
            self.assertEqual(prepared["report_type"], report_type)

    def test_optional_handoff_status_is_validated(self):
        item = payload() | {"status": "partial"}
        self.assertEqual(STORE.validate_handoff(item), [])
        item["status"] = "unknown"
        self.assertTrue(any("status" in error for error in STORE.validate_handoff(item)))

    def test_daily_write_respects_close_review_window_for_same_day(self):
        """当日完整收盘交接必须 ≥15:00；盘中快照（status=partial）不受限。"""
        # 注入固定交易日（周一），避免依赖真实时钟并在周末跳过门禁校验。
        fixed_today = "2026-11-16"
        item = payload(as_of=f"{fixed_today} 15:00 +08:00")

        def fake_validator(date_str, phase, **kwargs):
            if kwargs.get("allow_backfill"):
                return True, ""
            return False, "当前时刻 10:00 不在 close_review 阶段允许窗口"

        env_patch = {
            "STOCK_PROMPT_FAKE_TODAY": fixed_today,
            "STOCK_PROMPT_ALLOW_FAKE_TODAY": "1",
        }
        with mock.patch.dict(os.environ, env_patch), \
                mock.patch("trading_calendar.validate_record_date", side_effect=fake_validator):
            with self.assertRaisesRegex(ValueError, "时段门禁"):
                STORE.prepare_handoff(item, "8.1.6")
            partial = dict(item, status="partial")
            prepared = STORE.prepare_handoff(partial, "8.1.6")
            self.assertEqual(prepared["status"], "partial")
            allowed = STORE.prepare_handoff(item, "8.1.6", allow_backfill=True)
            self.assertEqual(allowed["report_type"], "daily")

    def test_gate_fields_are_validated_on_write(self):
        item = payload() | {"data_status": "ok", "coverage_band": "high"}
        prepared = STORE.prepare_handoff(item, "8.1.6", allow_backfill=True)
        self.assertEqual(prepared["data_status"], "ok")
        self.assertEqual(prepared["coverage_band"], "high")
        with self.assertRaisesRegex(ValueError, "data_status"):
            STORE.prepare_handoff(payload() | {"data_status": "degraded"}, "8.1.6", allow_backfill=True)
        with self.assertRaisesRegex(ValueError, "coverage_band"):
            STORE.prepare_handoff(payload() | {"coverage_band": "great"}, "8.1.6", allow_backfill=True)

    def test_handoff_artifact_is_complete_with_gate_fields(self):
        from tools.artifacts import adapters

        item = payload() | {"data_status": "ok", "coverage_band": "high"}
        rotation = dict(item, report_type="rotation", regime_namespace="rotation-state-1-4")
        artifact = adapters.mirror_handoff(rotation)
        self.assertEqual(artifact["status"], "complete")
        self.assertEqual(artifact["data_status"], "ok")
        self.assertNotIn("gate_inputs_missing", artifact)
        bare = adapters.mirror_handoff(dict(item, report_type="rotation", regime_namespace="rotation-state-1-4",
                                            data_status=None, coverage_band=None))
        self.assertEqual(bare["status"], "degraded")
        self.assertEqual(bare["gate_inputs_missing"], ["coverage_band", "data_status"])

    def test_latest_skips_corrupt_and_uses_weekday_window(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            STORE.atomic_write(STORE.prepare_handoff(payload(), "7.0.0", allow_backfill=True), root)
            (root / "handoff-20260905-daily.json").write_text("not-json", encoding="utf-8")
            latest = STORE.select_latest(root, within_trading_days=2, reference=date(2026, 9, 7))
            self.assertEqual(latest["handoff"]["trading_date"], "2026-09-04")
            self.assertEqual(latest["calendar_precision"], "holiday_calendar")

    def test_holiday_calendar_skips_exchange_closure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before_holiday = payload(as_of="2026-02-13 15:00 +08:00")
            STORE.atomic_write(STORE.prepare_handoff(before_holiday, "7.1.0", allow_backfill=True), root)
            latest = STORE.select_latest(root, within_trading_days=1, reference=date(2026, 2, 23))
            self.assertEqual(latest["calendar_precision"], "holiday_calendar")
            self.assertEqual(latest["handoff"]["trading_date"], "2026-02-13")

    def test_file_date_window_extends_acceptance_within_ten_days(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            older = payload(as_of="2026-09-03 15:00 +08:00")
            STORE.atomic_write(STORE.prepare_handoff(older, "7.0.0", allow_backfill=True), root)
            # reference=周一 9/7、within=1：工作日窗口只有 9/7，9/3 只能靠文件日期窗口（≤10 自然日）入选
            latest = STORE.select_latest(
                root, within_trading_days=1, reference=date(2026, 9, 7),
                calendar_path=str(root / "missing-calendar.json"),
            )
            self.assertIsNotNone(latest)
            self.assertEqual(latest["handoff"]["trading_date"], "2026-09-03")

    def test_file_date_window_rejects_beyond_ten_day_cap(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stale = payload(as_of="2026-08-20 15:00 +08:00")
            STORE.atomic_write(STORE.prepare_handoff(stale, "7.0.0", allow_backfill=True), root)
            latest = STORE.select_latest(root, within_trading_days=3, reference=date(2026, 9, 7))
            self.assertIsNone(latest)

    def test_calendar_provides_precise_window_and_excludes_holidays(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calendar = Path(temporary) / "calendar.json"
            calendar.write_text(json.dumps({
                "trading_days": ["2026-08-31", "2026-09-01", "2026-09-02", "2026-09-03", "2026-09-07"],
            }), encoding="utf-8")
            STORE.atomic_write(STORE.prepare_handoff(payload(as_of="2026-09-04 15:00 +08:00"), "7.0.0", allow_backfill=True), root)
            in_window = payload(as_of="2026-09-03 15:00 +08:00")
            STORE.atomic_write(STORE.prepare_handoff(in_window, "7.0.0", allow_backfill=True), root)
            latest = STORE.select_latest(
                root, within_trading_days=3, reference=date(2026, 9, 7), calendar_path=str(calendar),
            )
            self.assertEqual(latest["calendar_precision"], "calendar")
            self.assertIsNone(latest["warning"])
            self.assertEqual(latest["handoff"]["trading_date"], "2026-09-03")
