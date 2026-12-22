#!/usr/bin/env python3
"""构建符合腾讯 WorkBuddy / CodeBuddy 专家与插件规范的标准 ZIP 压缩包。"""

import argparse
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def resolve_version(explicit=None):
    """优先取发布流水线传入的版本，其次读 registry.json，最后兼容 version.json。"""
    if explicit:
        return str(explicit).lstrip("v")
    version = None
    registry_file = ROOT / "registry.json"
    if registry_file.is_file():
        try:
            version = json.loads(registry_file.read_text(encoding="utf-8")).get("project", {}).get("version")
        except (OSError, json.JSONDecodeError, AttributeError):
            # registry.json 不可读或结构异常时回退到 version.json 或 "0.0.0"。
            pass
    version_file = ROOT / "version.json"
    if version_file.is_file():
        try:
            v_data = json.loads(version_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # version.json 不可读或损坏时沿用已有 version 或 "0.0.0"。
            v_data = {}
        if isinstance(v_data, dict):
            version = version or v_data.get("latest") or v_data.get("version")
    return str(version or "0.0.0").lstrip("v")


def product_skill_names():
    """只打包产品 Skill；仓库内部维护 Skill 不进入用户发布包。"""
    plugin_file = ROOT / "plugin.json"
    plugin = json.loads(plugin_file.read_text(encoding="utf-8"))
    names = []
    for entry in plugin.get("skills", []):
        name = Path(entry).name
        if name not in names:
            names.append(name)
    return names


def build_workbuddy_zip(version=None, output_dir=None):
    tag = resolve_version(version)
    output = Path(output_dir) if output_dir else ROOT / "dist"
    output.mkdir(parents=True, exist_ok=True)
    target_zip = output / f"stock-prompt-workbuddy-expert-v{tag}.zip"
    skills_root = ROOT / ".agents" / "skills"
    product_skills = product_skill_names()

    # 规范的 WorkBuddy / CodeBuddy 专家 plugin.json 配置 (严格满足平台全部必填字段)
    codebuddy_manifest = {
        "name": "stock-prompt",
        "version": tag,
        "description": "A股量化分析与实战风控框架 (盘前研判/收盘复盘/板块轮动/个股诊断/总控路由)",
        "author": {
            "name": "Geekwls"
        },
        "homepage": "https://github.com/Geekwls/stock-prompt",
        "license": "MIT",
        "keywords": ["stock", "a-share", "trading", "quant", "investment", "workbuddy"],
        "expertType": "agent",
        "agentName": "stock-research-router",
        "displayName": {
            "zh": "A股量化投研与实战风控专家",
            "en": "A-Share Quant Research Expert"
        },
        "profession": {
            "zh": "A股资深量化投研与风控专家",
            "en": "Senior Quantitative Analyst & Risk Controller"
        },
        "displayDescription": {
            "zh": "专为 A 股市场打造的量化投研与实战风控专家。覆盖盘前推演、竞价后验、收盘客观复盘、5日板块轮动与个股多模型分型诊断，内置 MarketGraph 结构化数据服务与严格交易纪律门禁。",
            "en": "A-Share Quantitative Research and Risk Control Expert, covering pre-market prediction, daily review, sector rotation and multi-model stock diagnostics with strict tactical risk gates."
        },
        "avatar": "avatars/expert.png",
        "categoryId": "08-FinanceInvestment",
        "tags": [
            {
                "zh": "A股量化",
                "en": "A-Share Quant"
            },
            {
                "zh": "个股诊断",
                "en": "Stock Diagnostic"
            },
            {
                "zh": "实战风控",
                "en": "Risk Control"
            }
        ],
        "defaultInitPrompt": {
            "zh": "复盘今日A股收盘走势，计算情绪分与次日实战作战池",
            "en": "Review today's A-share close, sentiment score, and next-day watchlist"
        },
        "quickPrompts": [
            {
                "zh": "复盘今日A股收盘走势，计算情绪分与次日实战作战池",
                "en": "Review today's A-share close, sentiment score, and next-day watchlist"
            },
            {
                "zh": "分析今日A股大盘走势与主线机会",
                "en": "Analyze today's A-share market trends and opportunities"
            },
            {
                "zh": "深度诊断一只股票（如 600519 贵州茅台 / 300308 中际旭创）",
                "en": "Perform a comprehensive diagnostic on a stock (e.g. 600519 or 300308)"
            },
            {
                "zh": "复盘近5个交易日的行业板块轮动与资金迁移",
                "en": "Review recent 5-day sector rotation and capital flows"
            }
        ],
        "agents": [
            "./agents/stock-research-router.md"
        ],
        "skills": [f"./skills/{name}" for name in product_skills],
        "mcpServers": {
            "marketgraph-data": {
                "command": "python3",
                "args": [
                    "mcp/marketgraph-mcp/server.py"
                ]
            }
        }
    }

    mcp_json = {
        "mcpServers": {
            "marketgraph-data": {
                "command": "python3",
                "args": [
                    "mcp/marketgraph-mcp/server.py"
                ]
            }
        }
    }

    manifest_bytes = json.dumps(codebuddy_manifest, ensure_ascii=False, indent=2).encode("utf-8")
    mcp_bytes = json.dumps(mcp_json, ensure_ascii=False, indent=2).encode("utf-8")

    with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        # 1. 核心清单文件：.codebuddy-plugin/plugin.json (WorkBuddy 关键识别路径)
        zf.writestr(".codebuddy-plugin/plugin.json", manifest_bytes)

        # 2. 根目录清单
        zf.writestr("plugin.json", manifest_bytes)
        zf.writestr(".mcp.json", mcp_bytes)

        # 3. 头像文件 avatars/expert.png
        avatar_path = ROOT / "avatars" / "expert.png"
        if avatar_path.is_file():
            zf.write(avatar_path, "avatars/expert.png")

        # 4. Agent 定义文件 agents/stock-research-router.md
        agent_path = ROOT / "agents" / "stock-research-router.md"
        if agent_path.is_file():
            zf.write(agent_path, "agents/stock-research-router.md")

        for meta in ["registry.json", "README.md", "version.json"]:
            p = ROOT / meta
            if p.is_file():
                zf.write(p, meta)

        # 同时写入 skills/ 与 .agents/skills/，兼容不同宿主的 Skill 发现路径
        for skill_name in product_skills:
            skill_dir = skills_root / skill_name
            if not skill_dir.is_dir():
                raise FileNotFoundError(f"产品 Skill 目录不存在: {skill_dir}")
            for f in sorted(skill_dir.rglob("*")):
                if f.is_file() and not any(p in {"__pycache__"} for p in f.parts) and f.suffix not in {".pyc"}:
                    rel_in_skill = f.relative_to(skills_root)
                    # skills/xxx
                    zf.write(f, f"skills/{rel_in_skill}")
                    # .agents/skills/xxx (双保险兼容)
                    zf.write(f, f".agents/skills/{rel_in_skill}")

        mcp_root = ROOT / "mcp"
        for f in sorted(mcp_root.rglob("*")):
            if f.is_file() and not any(p in {"__pycache__"} for p in f.parts) and f.suffix not in {".pyc"}:
                zf.write(f, str(f.relative_to(ROOT)))

        # 随包附带 tools/，避免独立环境中出现 ModuleNotFoundError: No module named 'tools'
        tools_root = ROOT / "tools"
        if tools_root.is_dir():
            for f in sorted(tools_root.rglob("*")):
                if f.is_file() and not any(p in {"__pycache__"} for p in f.parts) and f.suffix not in {".pyc"}:
                    zf.write(f, str(f.relative_to(ROOT)))

        data_root = ROOT / "data"
        if data_root.is_dir():
            for f in sorted(data_root.rglob("*")):
                if f.is_file() and not any(p in {"__pycache__"} for p in f.parts) and f.suffix not in {".pyc"}:
                    zf.write(f, str(f.relative_to(ROOT)))

        scripts_root = ROOT / "scripts"
        if scripts_root.is_dir():
            for f in sorted(scripts_root.rglob("*")):
                if f.is_file() and not any(p in {"__pycache__"} for p in f.parts) and f.suffix not in {".pyc"}:
                    zf.write(f, str(f.relative_to(ROOT)))

        # 过滤平台禁用的路径关键字，避免上传校验被拒
        forbidden_tokens = ("WORKBUDDYPAY_", "_SKILL", "_EXPERT", "[", "]")
        for extra_dir in ("docs", "schemas", "contracts"):
            extra_root = ROOT / extra_dir
            if extra_root.is_dir():
                for f in sorted(extra_root.rglob("*")):
                    if f.is_file() and not any(p in {"__pycache__"} for p in f.parts) and f.suffix not in {".pyc"}:
                        rel_str = str(f.relative_to(ROOT)).replace("\\", "/")
                        if any(tok in rel_str for tok in forbidden_tokens):
                            continue
                        zf.write(f, rel_str)

    print(f"[OK] WorkBuddy 专用专家包构建成功: {target_zip}")
    print(f"     文件大小: {target_zip.stat().st_size} 字节 ({round(target_zip.stat().st_size / 1024, 1)} KB)")
    return target_zip


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="构建 WorkBuddy / CodeBuddy 专家发布包")
    parser.add_argument("--version", help="发布版本，例如 8.1.4 或 v8.1.4（默认读 registry.json）")
    parser.add_argument("--output", default="dist", help="输出目录（默认 dist）")
    cli_args = parser.parse_args()
    build_workbuddy_zip(version=cli_args.version, output_dir=cli_args.output)
