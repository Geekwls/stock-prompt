#!/usr/bin/env python3
"""检查产品 Prompt / Skill / 公共文档的事实引用与信息层级契约。

这不是业务计算器，也不替代 sync_prompts.py / sync_skill_contracts.py 的漂移检查；
它守卫的是维护 Prompt 时最容易回退的几类错误：失效脚本或函数引用、过期规则文案、
未声明读取时机的 references，以及失控的 Prompt 体量。
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import calculations


SKILL_READING_HEADING = "## 执行前阅读顺序"
MAX_PROMPT_CHARS = 30000
MAX_SKILL_CHARS = 18000

# 全部使用「去 markdown 标记、去空白、统一连字符后的小写文本」比较。
STALE_PHRASES = {
    "08:30-09:15": "旧盘前窗口（应为 08:30–09:25）",
    "8:30-9:15": "旧盘前窗口（应为 08:30–09:25）",
    "无批量接口恒为null": "过期 premium 数据边界说明",
    "公开网关无直接接口": "过期数据边界说明",
    "含左不含右": "旧 SEI 分档区间表述",
    "由deepmind": "不可核验的身份背书",
}

FUNCTION_PREFIXES = (
    "calculate_", "classify_", "assess_", "resolve_", "validate_",
    "map_", "filter_", "reconcile_", "normalize_", "select_", "summarize_",
)


def load_product_skills(root=ROOT):
    registry = json.loads((root / "registry.json").read_text(encoding="utf-8"))
    return [
        (item["id"], root / item["source"], root / item["prompt_target"])
        for item in registry["skills"]
    ]


def content_files(root=ROOT):
    """列出需要做事实/文案守卫的当前内容，不含历史 CHANGELOG 与维护 Skill。"""
    files = [
        root / "README.md",
        root / "AGENTS.md",
    ]
    for pattern in ("prompts/**/*.md", "contracts/**/*.md", "agents/*.md", "docs/**/*.md"):
        files.extend(root.glob(pattern))
    for _skill_id, skill_dir, _prompt in load_product_skills(root):
        files.append(skill_dir / "SKILL.md")
        files.extend((skill_dir / "references").glob("*.md"))
    seen = set()
    result = []
    for path in files:
        resolved = path.resolve()
        if resolved in seen or not path.is_file():
            continue
        seen.add(resolved)
        result.append(path)
    return sorted(result)


def prompt_surfaces(root=ROOT):
    """只检查模型实际读取的 Prompt/Skill/契约表面，避免把开发者文档里的示例函数当业务引用。"""
    files = []
    for pattern in ("prompts/**/*.md", "contracts/**/*.md", "agents/*.md"):
        files.extend(root.glob(pattern))
    for _skill_id, skill_dir, _prompt in load_product_skills(root):
        files.append(skill_dir / "SKILL.md")
        files.extend((skill_dir / "references").glob("*.md"))
    seen = set()
    result = []
    for path in files:
        resolved = path.resolve()
        if resolved in seen or not path.is_file():
            continue
        seen.add(resolved)
        result.append(path)
    return sorted(result)


def normalize_for_scan(text):
    text = text.replace("`", "").replace("–", "-").replace("—", "-").lower()
    return re.sub(r"\s+", "", text)


def stale_issues(path, text, root=ROOT):
    normalized = normalize_for_scan(text)
    issues = []
    for phrase, description in STALE_PHRASES.items():
        if phrase in normalized:
            issues.append(f"{path.relative_to(root)}: {description}")
    return issues


def function_references(text):
    names = set()
    for span in re.findall(r"`([^`\n]+)`", text):
        name = span.split("(", 1)[0].strip()
        if not name.startswith(FUNCTION_PREFIXES):
            continue
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            names.add(name)
    return names


def script_names(root=ROOT):
    names = set()
    for folder in ("scripts", "tools", "mcp", "tests"):
        base = root / folder
        if base.is_dir():
            names.update(path.name for path in base.rglob("*.py"))
    return names


def reading_order_block(text):
    match = re.search(r"^## 执行前阅读顺序\s*$", text, re.MULTILINE)
    if not match:
        return None
    rest = text[match.end():]
    next_heading = re.search(r"^##\s+", rest, re.MULTILINE)
    return rest[:next_heading.start()] if next_heading else rest


def check_repo(root=ROOT):
    errors = []
    available_functions = set(dir(calculations))
    available_scripts = script_names(root)
    product_skills = load_product_skills(root)

    for path in content_files(root):
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(root)
        errors.extend(stale_issues(path, text, root))

        for name in sorted(set(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*\.py)\b", text))):
            if name not in available_scripts:
                errors.append(f"{relative}: 引用了不存在的脚本 `{name}`")

    for path in prompt_surfaces(root):
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(root)
        for name in sorted(function_references(text)):
            if name not in available_functions:
                errors.append(f"{relative}: 引用了不存在的计算函数 `{name}`")

    for skill_id, skill_dir, prompt_path in product_skills:
        skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        if len(skill_text) > MAX_SKILL_CHARS:
            errors.append(
                f"{skill_dir.relative_to(root)}/SKILL.md: {len(skill_text)} 字符超过预算 {MAX_SKILL_CHARS}"
            )
        block = reading_order_block(skill_text)
        if block is None:
            errors.append(f"{skill_dir.relative_to(root)}/SKILL.md: 缺少 `{SKILL_READING_HEADING}` 阅读顺序")
            continue
        references = sorted(
            path.name for path in (skill_dir / "references").glob("*") if path.is_file()
        )
        for reference in references:
            if reference not in block:
                errors.append(
                    f"{skill_dir.relative_to(root)}/SKILL.md: 阅读顺序未声明 references/{reference} 的读取时机"
                )

        prompt_text = prompt_path.read_text(encoding="utf-8")
        if len(prompt_text) > MAX_PROMPT_CHARS:
            errors.append(
                f"{prompt_path.relative_to(root)}: {len(prompt_text)} 字符超过 Prompt 预算 {MAX_PROMPT_CHARS}"
            )

    return sorted(set(errors))


def main(argv=None):
    parser = argparse.ArgumentParser(description="检查 Prompt / Skill / 公共文档的事实与信息层级契约")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根目录（默认当前仓库）")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    errors = check_repo(root)
    if errors:
        print("[FAIL] Prompt 契约检查未通过：")
        for error in errors:
            print(f"  - {error}")
        return 1
    print("[SUCCESS] Prompt 契约检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
