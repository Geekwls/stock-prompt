import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / "scripts" / "doctor.py"
SPEC = importlib.util.spec_from_file_location("doctor", MODULE)
DOCTOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DOCTOR)


class DoctorTest(unittest.TestCase):
    def test_collect_status_reports_core_components(self):
        status = DOCTOR.collect_status(probe=False)
        self.assertTrue(status["version_parity"]["ok"])
        self.assertEqual(status["skills"]["ready"], status["skills"]["total"])
        self.assertEqual(status["mcp"]["tool_count"], 21)
        # CI 无宿主 MCP 配置时为 not_configured；本地已注册但未握手时为 unverified。
        self.assertIn(status["mcp"]["state"], {"unverified", "not_configured"})
        for key in ("config", "handshake", "session", "reason", "recommendations", "live_tool_count"):
            self.assertIn(key, status["mcp"])
        self.assertIn("last_trading_day", status["calendar"])
        self.assertNotIn("network", status)

    def test_collect_status_with_ping_mocked(self):
        class MockResp:
            def read(self, n=-1):
                return b"test"
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        with patch("urllib.request.urlopen", return_value=MockResp()):
            status = DOCTOR.collect_status(check_ping=True, probe=False)
            self.assertIn("network", status)
            net = status["network"]
            self.assertEqual(net["overall"], "ok")
            self.assertEqual(net["available_count"], 3)
            self.assertEqual(len(net["targets"]), 3)
            for t in net["targets"]:
                self.assertEqual(t["status"], "ok")
                self.assertIsNotNone(t["latency_ms"])


class McpRegistrationTest(unittest.TestCase):
    def write_workbuddy_config(self, home, payload):
        config_dir = home / ".workbuddy"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "mcp.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_workbuddy_mcp_config_is_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_workbuddy_config(home, {"mcpServers": {
                "marketgraph-data": {
                    "command": "python3",
                    "args": ["/tmp/marketgraph/server.py"],
                    "disabled": False,
                },
                "wyckoff-analyzer": {"command": "python3", "args": ["/tmp/other.py"]},
            }})
            self.assertTrue(DOCTOR.mcp_registered(home=home))

    def test_disabled_marketgraph_is_not_registered(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_workbuddy_config(home, {"mcpServers": {
                "marketgraph-data": {"command": "python3", "disabled": True},
            }})
            self.assertFalse(DOCTOR.mcp_registered(home=home))

    def test_unrelated_servers_are_not_registered(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_workbuddy_config(home, {"mcpServers": {
                "wyckoff-analyzer": {"command": "python3", "args": ["/tmp/other.py"]},
            }})
            self.assertFalse(DOCTOR.mcp_registered(home=home))

    def test_nonstandard_json_falls_back_to_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            cursor = home / ".cursor"
            cursor.mkdir()
            (cursor / "mcp.json").write_text(
                '{"mcp": {"marketgraph-data": "enabled"}}', encoding="utf-8"
            )
            self.assertTrue(DOCTOR.mcp_registered(home=home))


class McpExitCodeTest(unittest.TestCase):
    def broken_status(self):
        status = DOCTOR.collect_status(probe=False)
        status["mcp"].update({
            "state": "broken",
            "reason": "配置存在，但握手失败",
            "handshake": {"ok": False, "tool_count": 0, "error": "入口文件不存在"},
            "session": {"reason": "未执行握手"},
            "recommendations": ["核对入口路径"],
        })
        return status

    def run_main(self, argv, status):
        with patch.object(sys, "argv", ["doctor.py"] + argv), \
                patch.object(DOCTOR, "collect_status", return_value=status), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            return DOCTOR.main(), output.getvalue()

    def test_broken_mcp_makes_doctor_fail(self):
        code, output = self.run_main([], self.broken_status())
        self.assertEqual(code, 1)
        self.assertIn("诊断未通过", output)
        self.assertIn("进程层: 握手失败", output)

    def test_ignore_mcp_skips_failure(self):
        code, output = self.run_main(["--ignore-mcp"], self.broken_status())
        self.assertEqual(code, 0)
        self.assertNotIn("诊断未通过", output)

    def test_no_probe_skips_failure(self):
        code, output = self.run_main(["--no-probe"], self.broken_status())
        self.assertEqual(code, 0)
        self.assertNotIn("进程层", output)

    def test_available_mcp_passes(self):
        status = self.broken_status()
        status["mcp"]["state"] = "available"
        code, _ = self.run_main([], status)
        self.assertEqual(code, 0)


class InstalledRootsTest(unittest.TestCase):
    def test_workbuddy_points_to_real_host_skills_dir(self):
        roots = DOCTOR.installed_roots()
        self.assertEqual(roots["workbuddy"], Path.home() / ".workbuddy" / "skills")
        self.assertEqual(roots["workbuddy-legacy"], Path.home() / ".workbuddy-ai" / "skills")

    def test_unmanaged_skill_copy_is_flagged_as_legacy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "market-prediction").mkdir()
            status = DOCTOR.manifest_status(root)
            self.assertFalse(status["installed"])
            self.assertTrue(status["legacy_copy"])

    def test_manifest_file_drift_is_detected_even_when_version_matches(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "market-prediction" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text("original\n", encoding="utf-8")
            manifest = {
                "project_version": DOCTOR.REGISTRY["project"]["version"],
                "hashes": {"market-prediction/SKILL.md": DOCTOR.file_digest(skill)},
            }
            (root / DOCTOR.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(DOCTOR.manifest_status(root)["drift_files"], 0)
            skill.write_text("locally edited\n", encoding="utf-8")
            status = DOCTOR.manifest_status(root)
            self.assertTrue(status["current"])
            self.assertEqual(status["drift_files"], 1)


if __name__ == "__main__":
    unittest.main()
