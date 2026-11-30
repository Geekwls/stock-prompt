import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "mcp_registration.py"
SPEC = importlib.util.spec_from_file_location("mcp_registration", MODULE)
MCP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MCP)

TOOLS = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))["mcp"]["tools"]

FAKE_SERVER = """\
import json
import sys

TOOLS = %s
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    method = req.get("method")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": {
            "protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-marketgraph", "version": "0.0"}}}))
    elif method == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": req.get("id") or 2, "result": {
            "tools": [{"name": name} for name in TOOLS]}}))
""" % json.dumps(TOOLS)


class RegistrationTestBase(unittest.TestCase):
    def write_config(self, home, label, servers):
        if label == "workbuddy":
            path = home / ".workbuddy" / "mcp.json"
        elif label == "cursor":
            path = home / ".cursor" / "mcp.json"
        else:
            path = home / ".workbuddy-ai" / "mcp.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        return path

    def service(self, args, disabled=False, command=None):
        return {
            "command": command or sys.executable,
            "args": args,
            "env": {},
            "disabled": disabled,
        }

    def write_fake_server(self, home):
        path = home / "fake_server.py"
        path.write_text(FAKE_SERVER, encoding="utf-8")
        return str(path)

    def write_tool_cache(self, home, names):
        path = home / ".workbuddy" / "mcp-tool-list.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"entries": {"x": [{"name": n} for n in names]}}), encoding="utf-8")
        return path


class DiscoverTest(RegistrationTestBase):
    def test_workbuddy_config_is_discovered(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_config(home, "workbuddy", {
                "marketgraph-data": self.service(["/tmp/server.py"]),
                "wyckoff-analyzer": self.service(["/tmp/other.py"]),
            })
            services = MCP.discover_services(home)
            self.assertEqual(len(services), 1)
            self.assertEqual(services[0]["label"], "workbuddy")
            self.assertEqual(services[0]["name"], "marketgraph-data")
            self.assertTrue(MCP.mcp_registered(home))

    def test_disabled_only_is_not_registered(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_config(home, "workbuddy", {
                "marketgraph-data": self.service(["/tmp/server.py"], disabled=True),
            })
            self.assertFalse(MCP.mcp_registered(home))
            status = MCP.collect_mcp_status(home=home, expected_tools=TOOLS, probe=False, cwd=ROOT)
            self.assertEqual(status["state"], "not_configured")
            self.assertTrue(status["config"]["disabled_only"])

    def test_nonstandard_json_falls_back_to_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            path = home / ".cursor" / "mcp.json"
            path.parent.mkdir()
            path.write_text('{"mcp": {"marketgraph-data": "enabled"}}', encoding="utf-8")
            self.assertTrue(MCP.mcp_registered(home))
            self.assertEqual(MCP.discover_services(home)[0]["source"], "text")

    def test_no_probe_reports_unverified(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            entry = self.write_fake_server(home)
            self.write_config(home, "workbuddy", {"marketgraph-data": self.service([entry])})
            status = MCP.collect_mcp_status(home=home, expected_tools=TOOLS, probe=False, cwd=ROOT)
            self.assertEqual(status["state"], "unverified")
            self.assertTrue(status["handshake"]["skipped"])


class HandshakeTest(RegistrationTestBase):
    def test_real_server_handshake_returns_all_tools(self):
        status = MCP.handshake_probe(
            {"command": sys.executable, "args": [str(ROOT / "mcp" / "marketgraph-mcp" / "server.py")], "env": {}},
            cwd=ROOT,
        )
        self.assertTrue(status["ok"], status.get("error"))
        self.assertEqual(status["tool_count"], len(TOOLS))
        self.assertEqual(status["server_info"]["name"], "marketgraph-data")

    def test_fake_server_handshake_and_loaded_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            entry = self.write_fake_server(home)
            self.write_config(home, "workbuddy", {"marketgraph-data": self.service([entry])})
            self.write_tool_cache(home, TOOLS)
            status = MCP.collect_mcp_status(home=home, expected_tools=TOOLS, probe=True, cwd=ROOT)
            self.assertEqual(status["state"], "available")
            self.assertEqual(status["live_tool_count"], len(TOOLS))
            self.assertEqual(status["session"]["status"], "loaded")

    def test_placeholder_entry_is_reported_as_broken(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_config(home, "workbuddy", {
                "marketgraph-data": self.service(["${pluginRoot}/mcp/marketgraph-mcp/server.py"]),
            })
            status = MCP.collect_mcp_status(
                home=home, fallback_entrypoint="mcp/marketgraph-mcp/server.py",
                expected_tools=TOOLS, probe=True, cwd=ROOT,
            )
            self.assertEqual(status["state"], "broken")
            self.assertIn("占位符", status["reason"])
            self.assertTrue(status["config"]["placeholder"])

    def test_missing_entrypoint_is_reported_as_broken(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            self.write_config(home, "workbuddy", {
                "marketgraph-data": self.service([str(home / "missing.py")]),
            })
            status = MCP.collect_mcp_status(
                home=home, expected_tools=TOOLS, probe=True, cwd=ROOT,
            )
            self.assertEqual(status["state"], "broken")
            self.assertIn("入口文件不存在", status["reason"])


class SessionTest(RegistrationTestBase):
    def test_handshake_ok_but_session_empty_needs_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            entry = self.write_fake_server(home)
            self.write_config(home, "workbuddy", {"marketgraph-data": self.service([entry])})
            self.write_tool_cache(home, ["unrelated_tool"])
            status = MCP.collect_mcp_status(home=home, expected_tools=TOOLS, probe=True, cwd=ROOT)
            self.assertEqual(status["state"], "needs_restart")
            self.assertTrue(any("重启" in item for item in status["recommendations"]))

    def test_other_host_skips_session_check(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            entry = self.write_fake_server(home)
            self.write_config(home, "cursor", {"marketgraph-data": self.service([entry])})
            status = MCP.collect_mcp_status(home=home, expected_tools=TOOLS, probe=True, cwd=ROOT)
            self.assertEqual(status["state"], "available")
            self.assertEqual(status["session"]["status"], "unknown")

    def test_tool_count_shortage_is_broken(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            entry = self.write_fake_server(home)
            self.write_config(home, "workbuddy", {"marketgraph-data": self.service([entry])})
            with patch.object(MCP, "handshake_probe", return_value={
                "ok": True, "tool_count": 3, "server_info": None, "error": None,
            }):
                status = MCP.collect_mcp_status(home=home, expected_tools=TOOLS, probe=True, cwd=ROOT)
            self.assertEqual(status["state"], "broken")
            self.assertIn("只声明", status["reason"])


if __name__ == "__main__":
    unittest.main()
