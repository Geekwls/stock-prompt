import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path


MODULE = Path(__file__).resolve().parents[1] / "scripts" / "build_release_assets.py"
SPEC = importlib.util.spec_from_file_location("build_release_assets", MODULE)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class ReleaseAssetsTest(unittest.TestCase):
    def test_skill_bundle_contains_updater_and_release_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            entries, manifest = BUILDER.skill_files("7.5.0", root)
            entries[BUILDER.RELEASE_MANIFEST] = entries.pop(manifest.name)
            archive = root / "skills.zip"
            BUILDER.write_zip(archive, entries, "stock-prompt-skills-v7.5.0")
            with zipfile.ZipFile(archive) as bundle:
                names = set(bundle.namelist())
                prefix = "stock-prompt-skills-v7.5.0/"
                self.assertIn(prefix + BUILDER.RELEASE_MANIFEST, names)
                for skill in BUILDER.install_skills.SKILL_NAMES:
                    self.assertIn(prefix + f"{skill}/scripts/update_manager.py", names)
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(payload["project_version"], "7.5.0")
            self.assertIn("stock-analysis/scripts/update_manager.py", payload["hashes"])

    def test_release_assets_include_workbuddy_expert_and_checksums(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "dist"
            self.assertEqual(BUILDER.main(["--version", "v7.5.0", "--output", str(output)]), 0)
            lines = (output / "SHA256SUMS").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 3)
            names = [line.split()[-1] for line in lines]
            expert_name = "stock-prompt-workbuddy-expert-v7.5.0.zip"
            self.assertIn(expert_name, names)
            for line in lines:
                expected, name = line.split()
                self.assertEqual(expected, BUILDER.digest(output / name))
            with zipfile.ZipFile(output / expert_name) as bundle:
                manifest = json.loads(bundle.read(".codebuddy-plugin/plugin.json"))
            # README 与安装器引用的排障文档、共用检测模块必须随包分发
            for archive_name in ("stock-prompt-v7.5.0.zip", expert_name):
                with zipfile.ZipFile(output / archive_name) as bundle:
                    names = set(bundle.namelist())
                    self.assertTrue(
                        any(n.endswith("docs/INSTALL_AND_TROUBLESHOOTING.md") for n in names),
                        archive_name,
                    )
                    self.assertTrue(
                        any(n.endswith("scripts/mcp_registration.py") for n in names),
                        archive_name,
                    )
            # 共享模块必须随三个包分发：完整包按 git ls-files 收集，新文件未暂存会静默漏打
            for archive_name in (
                "stock-prompt-v7.5.0.zip",
                "stock-prompt-skills-v7.5.0.zip",
                expert_name,
            ):
                with zipfile.ZipFile(output / archive_name) as bundle:
                    names = set(bundle.namelist())
                    for module in (
                        "tools/probability_contract.py",
                        "tools/artifacts/mirror_status.py",
                        "tools/data_gate.py",
                        "tools/calculations/lifecycle.py",
                    ):
                        self.assertTrue(
                            any(n.endswith(module) for n in names),
                            f"{archive_name} 缺少 {module}",
                        )
            self.assertEqual(manifest["version"], "7.5.0")
            self.assertEqual(
                manifest["mcpServers"]["marketgraph-data"]["args"],
                ["mcp/marketgraph-mcp/server.py"],
            )


if __name__ == "__main__":
    unittest.main()
