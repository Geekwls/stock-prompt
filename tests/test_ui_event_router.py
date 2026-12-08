# -*- coding: utf-8 -*-
"""UI 事件协议与调度器单元测试。"""

import unittest
import json
from pathlib import Path
from tools.orchestration import execute_ui_event, resolve_intraday_phase, route_ui_event, validate_phase_event, validate_ui_event
from tools.orchestration.event_router import PHASE_WINDOWS, VALID_EVENTS


class UIEventRouterTest(unittest.TestCase):
    def test_schema_and_router_event_sets_are_identical(self):
        """Schema 与运行时路由器必须共享同一组事件名称。"""
        schema_path = Path(__file__).resolve().parents[1] / "contracts" / "ui" / "event.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        schema_events = set(schema["properties"]["event"]["enum"])
        self.assertEqual(schema_events, VALID_EVENTS)

    def test_deterministic_events_do_not_require_llm(self):
        """测试确定性事件（查看证据、渲染战报、校准视图）不需要 LLM 介入。"""
        for event_name in ("view_evidence", "view_calibration", "retry_data", "render_report", "save_artifact", "load_artifact", "evaluate_prediction"):
            event = {
                "event": event_name,
                "timestamp": "2026-09-11T10:00:00+08:00",
                "payload": {
                    "report_type": "prediction",
                    **({"artifact": {}} if event_name == "save_artifact" else {}),
                    **({"prediction_snapshot_id": "pred-1", "actual_snapshot_id": "actual-1"}
                       if event_name in {"view_calibration", "evaluate_prediction"} else {}),
                },
            }
            res = route_ui_event(event)
            self.assertTrue(res["valid"])
            self.assertFalse(res["requires_llm"])
            self.assertIsNone(res["target_skill"])
            self.assertEqual(res["action"], f"execute_tool_{event_name}")

    def test_analysis_events_route_to_target_skills(self):
        """测试投研分析事件定向分发给对应专业 Skill。"""
        cases = [
            ("start_preopen", {}, "market-prediction", "09:00:00"),
            ("update_auction", {}, "market-prediction", "09:26:00"),
            ("run_close_review", {}, "daily-review", "16:00:00"),
            ("run_rotation", {}, "sector-rotation", "20:00:00"),
            ("diagnose_stock", {"symbol": "300308"}, "stock-analysis", "10:00:00"),
        ]
        for event_name, payload, expected_skill, clock in cases:
            event = {
                "event": event_name,
                "timestamp": f"2026-09-11T{clock}+08:00",
                "payload": payload,
            }
            res = route_ui_event(event)
            self.assertTrue(res["valid"])
            self.assertTrue(res["requires_llm"])
            self.assertEqual(res["target_skill"], expected_skill)

    def test_invalid_event_rejection(self):
        """测试未知事件与缺失字段被拒绝。"""
        # 1. 未知事件
        res1 = route_ui_event({"event": "buy_stock_now", "timestamp": "2026-09-11"})
        self.assertFalse(res1["valid"])
        self.assertIn("未知事件类型", res1["errors"][0])

        # 2. 个股诊断缺失 symbol
        res2 = route_ui_event({"event": "diagnose_stock", "timestamp": "2026-09-11", "payload": {}})
        self.assertFalse(res2["valid"])
        self.assertTrue(any("symbol" in err for err in res2["errors"]))

    def test_intraday_phase_and_event_time_guard(self):
        self.assertEqual(resolve_intraday_phase("2026-09-16T09:26:00+08:00")["phase"], "auction")
        errors = validate_phase_event({"event": "update_auction", "timestamp": "2026-09-16T10:00:00+08:00", "payload": {}})
        self.assertTrue(errors)

    def test_route_ui_event_rejects_wrong_phase(self):
        """route_ui_event 必须按阶段时段拒绝错时段分析事件。"""
        event = {
            "event": "start_preopen",
            "timestamp": "2026-09-11T16:00:00+08:00",
            "payload": {},
        }
        routed = route_ui_event(event)
        self.assertFalse(routed["valid"])
        self.assertEqual(routed["action"], "reject")
        self.assertTrue(any("不在允许阶段" in error for error in routed["errors"]))
        executed = execute_ui_event(event)
        self.assertFalse(executed["valid"])
        self.assertNotIn("result", executed)

    def test_route_ui_event_allows_explicit_phase_override(self):
        """context.allow_phase_override 保留宿主显式跨时段研究语义。"""
        event = {
            "event": "start_preopen",
            "timestamp": "2026-09-11T16:00:00+08:00",
            "payload": {},
            "context": {"allow_phase_override": True},
        }
        routed = route_ui_event(event)
        self.assertTrue(routed["valid"])
        self.assertEqual(routed["target_skill"], "market-prediction")
        self.assertIn("allow_phase_override", routed["parameters"]["context"])

    def test_phase_windows_match_trading_calendar(self):
        """UI 事件路由与台账门禁必须共用同一套阶段窗口，避免三处时段定义漂移。"""
        import importlib.util
        from pathlib import Path

        spec = importlib.util.spec_from_file_location(
            "trading_calendar", Path(__file__).resolve().parents[1] / "scripts" / "trading_calendar.py"
        )
        calendar = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(calendar)
        self.assertEqual(PHASE_WINDOWS, calendar.PHASE_WINDOWS)

    def test_close_review_allowed_after_18_and_rotation_not_time_gated(self):
        self.assertEqual(resolve_intraday_phase("2026-09-16T20:00:00+08:00")["phase"], "close_review")
        self.assertEqual(validate_phase_event({
            "event": "run_close_review", "timestamp": "2026-09-16T20:00:00+08:00", "payload": {},
        }), [])
        self.assertEqual(validate_phase_event({
            "event": "run_rotation", "timestamp": "2026-09-16T20:00:00+08:00", "payload": {},
        }), [])
        self.assertTrue(validate_phase_event({
            "event": "run_close_review", "timestamp": "2026-09-16T10:00:00+08:00", "payload": {},
        }))

    def test_deterministic_events_have_no_phase_mapping(self):
        """确定性事件无阶段映射，不应被时段门禁拒绝。"""
        event = {
            "event": "view_evidence",
            "timestamp": "2026-09-11T03:00:00+08:00",
            "payload": {"prediction_snapshot_id": "pred-1"},
        }
        self.assertEqual(validate_phase_event(event), [])
        self.assertTrue(route_ui_event(event)["valid"])


if __name__ == "__main__":
    unittest.main()
