import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "install_skills.py"
SPEC = importlib.util.spec_from_file_location("install_skills", MODULE_PATH)
INSTALLER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALLER)


class InstallSkillsTest(unittest.TestCase):
    def test_manifest_cleanup_preserves_user_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "target"
            source = base / "SKILL.md"
            source.write_text("v1\n", encoding="utf-8")
            files = {"daily-review/SKILL.md": source}

            INSTALLER.install_to("test", root, files)
            user_file = root / "daily-review" / "my-notes.md"
            user_file.write_text("keep\n", encoding="utf-8")
            INSTALLER.install_to("test", root, {})

            self.assertFalse((root / "daily-review" / "SKILL.md").exists())
            self.assertEqual(user_file.read_text(encoding="utf-8"), "keep\n")

    def test_user_modified_managed_file_is_backed_up(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "target"
            source = base / "SKILL.md"
            source.write_text("v1\n", encoding="utf-8")
            files = {"stock-analysis/SKILL.md": source}
            INSTALLER.install_to("test", root, files)

            destination = root / "stock-analysis" / "SKILL.md"
            destination.write_text("user edit\n", encoding="utf-8")
            source.write_text("v2\n", encoding="utf-8")
            INSTALLER.install_to("test", root, files)

            backups = list((root / ".stock-prompt-backups").glob("*/stock-analysis/SKILL.md"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "user edit\n")
            self.assertEqual(destination.read_text(encoding="utf-8"), "v2\n")
            manifest = json.loads((root / INSTALLER.MANIFEST_NAME).read_text(encoding="utf-8"))
            self.assertIn("stock-analysis/SKILL.md", manifest["hashes"])
            self.assertEqual(manifest["format"], 2)
            self.assertEqual(manifest["project_version"], INSTALLER.REGISTRY["project"]["version"])
            self.assertEqual(manifest["source_repo"], "Geekwls/stock-prompt")
            self.assertIn(manifest["source_type"], ("git", "release-zip"))


class SourceFilesTest(unittest.TestCase):
    def test_bundled_scripts_map_to_masters(self):
        files = INSTALLER.source_files()
        for name, (source, skills) in INSTALLER.BUNDLED_SCRIPTS.items():
            for skill in skills:
                self.assertEqual(files[f"{skill}/scripts/{name}"], source)
        self.assertNotIn("sector-rotation/scripts/eval_tracker.py", files)
        self.assertNotIn("stock-analysis/scripts/eval_tracker.py", files)
        self.assertIn("stock-analysis/scripts/artifact_store.py", files)
        self.assertIn("tools/artifacts/store.py", files)
        self.assertIn("contracts/artifacts/base.schema.json", files)

    def test_workspace_sync_copies_bundled_scripts(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_root = INSTALLER.SOURCE_ROOT
            original_repo = INSTALLER.ROOT
            try:
                INSTALLER.SOURCE_ROOT = Path(temporary)
                INSTALLER.ROOT = Path(temporary)
                changed = INSTALLER.sync_workspace_scripts(dry_run=False)
                self.assertGreaterEqual(changed, 1)
                for name, (_, skills) in INSTALLER.BUNDLED_SCRIPTS.items():
                    for skill in skills:
                        bundled = Path(temporary) / skill / "scripts" / name
                        self.assertTrue(bundled.is_file(), f"缺少捆绑副本: {bundled}")
            finally:
                INSTALLER.SOURCE_ROOT = original_root
                INSTALLER.ROOT = original_repo

    def test_installed_calculation_and_artifact_cli_are_self_contained(self):
        utf8_env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "skills"
            INSTALLER.install_to("test-runtime", root, INSTALLER.source_files())
            calculation = subprocess.run(
                [
                    sys.executable, str(root / "daily-review" / "scripts" / "calculate.py"),
                    "calculate_atr_state", "--json",
                    '{"close":101,"previous_close":100,"atr14":2}',
                ],
                capture_output=True, text=True, encoding="utf-8", env=utf8_env,
            )
            self.assertEqual(calculation.returncode, 0, calculation.stderr)
            self.assertEqual(json.loads(calculation.stdout)["value"], "up")
            fixture = INSTALLER.ROOT / "tests" / "fixtures" / "artifacts" / "prediction.json"
            validation = subprocess.run(
                [
                    sys.executable, str(root / "daily-review" / "scripts" / "artifact_store.py"),
                    "validate", "--input", str(fixture),
                ],
                capture_output=True, text=True, encoding="utf-8", env=utf8_env,
            )
            self.assertEqual(validation.returncode, 0, validation.stdout + validation.stderr)
            renderer_probe = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import sys; "
                        f"sys.path.insert(0, {str(root)!r}); "
                        "from tools.agent_tools import _report_runtime; "
                        "validate, renderers = _report_runtime(); "
                        "print(','.join(sorted(renderers)))"
                    ),
                ],
                capture_output=True, text=True, encoding="utf-8", env=utf8_env,
            )
            self.assertEqual(renderer_probe.returncode, 0, renderer_probe.stderr)
            self.assertEqual(renderer_probe.stdout.strip(), "daily,prediction,rotation,stock")


    def test_workbuddy_target_uses_real_host_skills_dir(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            (home / ".workbuddy-ai" / "skills").mkdir(parents=True)
            with patch("pathlib.Path.home", return_value=home):
                roots = dict(INSTALLER.target_roots("workbuddy"))
            self.assertEqual(roots["workbuddy"], home / ".workbuddy" / "skills")
            self.assertEqual(roots["workbuddy-legacy"], home / ".workbuddy-ai" / "skills")

    def test_installer_detects_workbuddy_mcp_config_like_doctor(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config_dir = home / ".workbuddy"
            config_dir.mkdir()
            config = config_dir / "mcp.json"
            service = {"command": "python3", "args": ["/tmp/server.py"], "disabled": False}
            config.write_text(json.dumps({"mcpServers": {"marketgraph-data": service}}), encoding="utf-8")
            self.assertTrue(INSTALLER.mcp_registered(home=home))
            service["disabled"] = True
            config.write_text(json.dumps({"mcpServers": {"marketgraph-data": service}}), encoding="utf-8")
            self.assertFalse(INSTALLER.mcp_registered(home=home))


if __name__ == "__main__":
    unittest.main()
