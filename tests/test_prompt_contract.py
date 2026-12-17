"""Prompt 契约检查器的正反例，以及内部维护 Skill 不进入发布包的守卫。"""

import importlib.util
import json
import os
import shutil
import unittest
import uuid
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHECK = load_module("check_prompt_contract", "scripts/check_prompt_contract.py")
BUILD = load_module("build_workbuddy_package", "scripts/build_workbuddy_package.py")


def make_workspace_tmp():
    path = Path(__file__).resolve().parent / f".tmp-prompt-contract-{os.getpid()}-{uuid.uuid4().hex}"
    path.mkdir()
    return path


def build_minimal_repo(root):
    skill = root / ".agents" / "skills" / "demo"
    references = skill / "references"
    references.mkdir(parents=True)
    (references / "common-research-contract.md").write_text("公共契约\n", encoding="utf-8")
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: 测试\n---\n\n"
        "# Demo\n\n## 执行前阅读顺序\n\n"
        "1. 必读：`references/common-research-contract.md`。\n",
        encoding="utf-8",
    )
    prompt = root / "prompts" / "demo.md"
    prompt.parent.mkdir()
    prompt.write_text("# Demo\n", encoding="utf-8")
    (root / "registry.json").write_text(json.dumps({
        "skills": [{
            "id": "demo",
            "source": ".agents/skills/demo",
            "prompt_target": "prompts/demo.md",
        }]
    }, ensure_ascii=False), encoding="utf-8")
    return skill, references, prompt


class PromptContractTest(unittest.TestCase):
    def test_real_repo_passes_prompt_contract(self):
        self.assertEqual(CHECK.check_repo(ROOT), [])

    def test_negative_controls_for_function_reading_order_and_stale_phrase(self):
        temporary = make_workspace_tmp()
        try:
            skill, references, prompt = build_minimal_repo(temporary)
            self.assertEqual(CHECK.check_repo(temporary), [])

            (references / "common-research-contract.md").write_text(
                "调用 `calculate_missing_function` 获取结果。\n", encoding="utf-8"
            )
            errors = CHECK.check_repo(temporary)
            self.assertTrue(any("不存在的计算函数" in error for error in errors), errors)

            (references / "common-research-contract.md").write_text("公共契约\n", encoding="utf-8")
            skill_text = (skill / "SKILL.md").read_text(encoding="utf-8")
            (skill / "SKILL.md").write_text(
                skill_text.replace("references/common-research-contract.md", "references/missing.md"),
                encoding="utf-8",
            )
            errors = CHECK.check_repo(temporary)
            self.assertTrue(any("阅读顺序未声明" in error for error in errors), errors)

            (skill / "SKILL.md").write_text(skill_text, encoding="utf-8")
            prompt.write_text("# Demo\n\n盘前窗口 08:30–09:15。\n", encoding="utf-8")
            errors = CHECK.check_repo(temporary)
            self.assertTrue(any("旧盘前窗口" in error for error in errors), errors)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    def test_internal_maintenance_skills_are_not_product_skills(self):
        registry = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
        product = BUILD.product_skill_names()
        self.assertEqual(product, [item["id"] for item in registry["skills"]])
        self.assertNotIn("repo-pre-push", product)
        self.assertNotIn("repo-prompt-audit", product)
        self.assertTrue((ROOT / ".agents" / "skills" / "repo-pre-push" / "SKILL.md").is_file())
        self.assertTrue((ROOT / ".agents" / "skills" / "repo-prompt-audit" / "SKILL.md").is_file())

        temporary = make_workspace_tmp()
        try:
            archive = BUILD.build_workbuddy_zip(version="test", output_dir=temporary)
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
            self.assertTrue(any(name.startswith("skills/market-prediction/") for name in names))
            self.assertFalse(any("repo-pre-push" in name or "repo-prompt-audit" in name for name in names))
        finally:
            shutil.rmtree(temporary, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
