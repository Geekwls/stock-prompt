#!/usr/bin/env python3
"""安装、更新或校验 stock-prompt Skills。

默认安装到 Gemini、Antigravity 与 Codex。使用 manifest 只清理本项目曾经
安装、但新版本已删除的文件，不触碰用户自行添加的文件。
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_registration
from project_registry import load_registry, resolve_path


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = ROOT / ".agents" / "skills"
REGISTRY = load_registry()
SKILL_NAMES = tuple(item["id"] for item in REGISTRY["skills"])
MANIFEST_NAME = ".stock-prompt-manifest.json"
# 母本与分发目标均由 registry.json 声明。
BUNDLED_SCRIPTS = {
    name: (
        resolve_path(relative),
        tuple(item["id"] for item in REGISTRY["skills"] if name in item["bundled_scripts"]),
    )
    for name, relative in REGISTRY["script_sources"].items()
}
MCP_SERVER = resolve_path(REGISTRY["mcp"]["entrypoint"])
MCP_ROOT = MCP_SERVER.parent
MCP_BUNDLED_PATH = "marketgraph-mcp/server.py"
RUNTIME_REGISTRY_PATH = ".stock-prompt-runtime.json"
REPORT_CARD_PACKAGE = ROOT / "scripts" / "report_card"
TOOLS_PACKAGE = ROOT / "tools"
ARTIFACT_SCHEMA_ROOT = ROOT / "contracts" / "artifacts"
# MCP 配置发现统一交给 mcp_registration，避免与 doctor.py 给出相反结论。


def target_roots(target):
    home = Path.home()
    codex_root = Path(os.environ.get("CODEX_HOME", home / ".codex")) / "skills"
    roots = {
        "gemini": home / ".gemini" / "skills",
        "antigravity": home / ".gemini" / "antigravity" / "skills",
        "codex": codex_root,
        # WorkBuddy 桌面端实际读取 ~/.workbuddy/skills；.workbuddy-ai 是历史路径。
        "workbuddy": home / ".workbuddy" / "skills",
    }
    legacy = home / ".workbuddy-ai" / "skills"
    if legacy.is_dir():
        roots["workbuddy-legacy"] = legacy
    if target == "all":
        return list(roots.items())
    if target == "workspace":
        return []
    if target == "workbuddy" and "workbuddy-legacy" in roots:
        return [("workbuddy", roots["workbuddy"]), ("workbuddy-legacy", legacy)]
    return [(target, roots[target])]


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_files():
    files = {}
    for skill in SKILL_NAMES:
        skill_root = SOURCE_ROOT / skill
        if not skill_root.is_dir():
            raise FileNotFoundError(f"Skill 母本不存在: {skill_root}")
        for path in skill_root.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                relative = Path(skill) / path.relative_to(skill_root)
                files[relative.as_posix()] = path
    for name, (source, skills) in BUNDLED_SCRIPTS.items():
        if not source.is_file():
            raise FileNotFoundError(f"捆绑脚本母本不存在: {source}")
        for skill in skills:
            files[f"{skill}/scripts/{name}"] = source
    report_card_skills = BUNDLED_SCRIPTS.get("generate_report_card.py", (None, ()))[1]
    for path in REPORT_CARD_PACKAGE.rglob("*.py"):
        for skill in report_card_skills:
            files[f"{skill}/scripts/report_card/{path.relative_to(REPORT_CARD_PACKAGE).as_posix()}"] = path
    for path in TOOLS_PACKAGE.rglob("*.py"):
        files[f"tools/{path.relative_to(TOOLS_PACKAGE).as_posix()}"] = path
    for path in ARTIFACT_SCHEMA_ROOT.glob("*.schema.json"):
        files[f"contracts/artifacts/{path.name}"] = path
    if not MCP_SERVER.is_file():
        raise FileNotFoundError(f"MCP 服务端母本不存在: {MCP_SERVER}")
    for path in MCP_ROOT.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            files[f"marketgraph-mcp/{path.relative_to(MCP_ROOT).as_posix()}"] = path
    files[RUNTIME_REGISTRY_PATH] = ROOT / "registry.json"
    return files


def sync_workspace_scripts(dry_run=False):
    """按 `BUNDLED_SCRIPTS` 将母本脚本同步至各工作区 Skill 目录，返回发生差异的文件数。"""
    changed = 0
    for name, (source, skills) in BUNDLED_SCRIPTS.items():
        for skill in skills:
            destination = SOURCE_ROOT / skill / "scripts" / name
            if destination.exists() and file_hash(destination) == file_hash(source):
                continue
            changed += 1
            print(f"[SYNC] {destination.relative_to(ROOT)}")
            if not dry_run:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
    report_card_skills = BUNDLED_SCRIPTS.get("generate_report_card.py", (None, ()))[1]
    for source in REPORT_CARD_PACKAGE.rglob("*.py"):
        for skill in report_card_skills:
            destination = SOURCE_ROOT / skill / "scripts" / "report_card" / source.relative_to(REPORT_CARD_PACKAGE)
            if destination.exists() and file_hash(destination) == file_hash(source):
                continue
            changed += 1
            print(f"[SYNC] {destination.relative_to(ROOT)}")
            if not dry_run:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
    return changed


def load_manifest(root):
    """读取安装目录下的 Manifest 文件哈希表；缺失或损坏时返回空字典。"""
    path = root / MANIFEST_NAME
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        hashes = payload.get("hashes", {})
        if isinstance(hashes, dict):
            return hashes
        return {relative: None for relative in payload.get("managed_files", [])}
    except (OSError, ValueError, TypeError):
        print(f"[WARN] 无法读取旧 manifest，不执行旧文件清理: {path}")
        return {}


def write_manifest(root, files):
    """将当前安装文件哈希与可选 git HEAD commit 写入 Manifest v2 文件。"""
    try:
        source_commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        source_commit = None
    payload = {
        "format": 2,
        "project": "stock-prompt",
        "project_version": REGISTRY["project"]["version"],
        "source_repo": str(REGISTRY["project"].get("homepage", "")).removeprefix("https://github.com/"),
        "source_channel": "stable",
        "source_type": "git" if (ROOT / ".git").exists() else "release-zip",
        "source_commit": source_commit,
        "installed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "managed_files": sorted(files),
        "hashes": {relative: file_hash(source) for relative, source in sorted(files.items())},
    }
    path = root / MANIFEST_NAME
    temporary = root / f"{MANIFEST_NAME}.tmp"
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def remove_empty_parents(path, stop):
    current = path.parent
    while current != stop and stop in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def install_to(label, root, files, dry_run=False):
    old_manifest = load_manifest(root)
    old_managed = set(old_manifest)
    new_managed = set(files)
    stale = sorted(old_managed - new_managed)
    changed = []

    for relative, source in files.items():
        destination = root / relative
        if not destination.exists() or file_hash(destination) != file_hash(source):
            changed.append((relative, source, destination))

    print(f"[*] {label}: 新增/更新 {len(changed)}，清理旧文件 {len(stale)}")
    for relative, _, _ in changed:
        print(f"  [WRITE] {relative}")
    for relative in stale:
        print(f"  [DELETE] {relative}")

    if dry_run:
        return

    root.mkdir(parents=True, exist_ok=True)
    backup_candidates = []
    for relative, _, destination in changed:
        if not destination.is_file():
            continue
        previous_hash = old_manifest.get(relative)
        if previous_hash is None or file_hash(destination) != previous_hash:
            backup_candidates.append((relative, destination))
    if backup_candidates:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_root = root / ".stock-prompt-backups" / stamp
        for relative, destination in backup_candidates:
            backup = backup_root / relative
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination, backup)
        print(f"[BACKUP] 已备份 {len(backup_candidates)} 个用户修改或旧版文件到 {backup_root}")
    for _, source, destination in changed:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    for relative in stale:
        destination = root / relative
        if destination.is_file():
            destination.unlink()
            remove_empty_parents(destination, root)
    write_manifest(root, files)


def check_target(label, root, files):
    failures = 0
    for relative, source in files.items():
        destination = root / relative
        if not destination.is_file():
            print(f"[MISS] {label}/{relative}")
            failures += 1
        elif file_hash(destination) != file_hash(source):
            print(f"[DRIFT] {label}/{relative}")
            failures += 1
    for relative in sorted(set(load_manifest(root)) - set(files)):
        print(f"[STALE] {label}/{relative}")
        failures += 1
    if failures == 0:
        print(f"[OK] {label}: Skill 全量文件一致")
    return failures


def parse_args():
    parser = argparse.ArgumentParser(description="安装或校验 stock-prompt Skills")
    parser.add_argument("--check", action="store_true", help="只校验，不写入")
    parser.add_argument("--dry-run", action="store_true", help="显示计划，不写入")
    parser.add_argument(
        "--target",
        choices=("all", "gemini", "antigravity", "codex", "workbuddy", "workspace"),
        default="all",
        help="安装目标；workspace 只同步仓库内报告卡脚本",
    )
    return parser.parse_args()


def mcp_registered(home=None):
    """配置层检测（与 doctor.py 共用同一套宿主路径发现逻辑）。"""
    return mcp_registration.mcp_registered(home=home)


def print_post_install_guide(target):
    print()
    print("=" * 62)
    print("🚀 stock-prompt 五大技能已就绪 —— 30 秒快速上手")
    print("=" * 62)
    print("🗣 直接用自然语言提问，Agent 会自动激活对应技能：")
    print('   盘前 08:30-09:25 : "做一份今天的盘前全景预测"')
    print('   收盘 15:00 后  : "帮我深度复盘今天的强势板块与产业链共振"')
    print('   周五 / 周末    : "分析近 5 个交易日的板块轮动和主线节奏"')
    print('   任意时段       : "诊断 300308" / "中际旭创现在能买吗"')
    print("🎨 战报长图（仓库根目录运行，需 Pillow）:")
    print("   python3 -m pip install -r requirements.txt")
    print("   python scripts/generate_report_card.py --demo --type stock")
    print("🔄 检查更新: python scripts/stock_prompt.py update check")
    print("⬆️ 确认更新: python scripts/stock_prompt.py update apply --yes")
    print("🩺 环境诊断: python3 scripts/doctor.py（配置 / 进程握手 / 会话加载三层）")
    print("📖 安装与排障: docs/INSTALL_AND_TROUBLESHOOTING.md")
    print()
    if MCP_SERVER.is_file() and not mcp_registered():
        print("🔌 [建议] 尚未检测到 MarketGraph MCP 注册，当前为联网搜索降级模式。")
        print("   在宿主 MCP 配置中加入（args 必须是绝对路径，勿照抄 plugin.json 的相对路径）：")
        target_paths = target_roots(target)
        installed_server = target_paths[0][1] / MCP_BUNDLED_PATH if target_paths else MCP_SERVER
        print(f'     "marketgraph-data": {{"command": "python3", "args": ["{installed_server}"]}}')
        print(f"   快速自测: python3 {installed_server} --test get_stock_quote 贵州茅台")
        print("   ⚠️ 仅写配置不会生效：宿主需信任该自定义 MCP 并重启应用；")
        print("      以后修改 command / args / env 键名会让信任失效，需重新信任。")
        print("   验证: python3 scripts/doctor.py（握手失败或会话未加载会返回非零）")
        print("   完整说明: mcp/marketgraph-mcp/README.md 与 docs/INSTALL_AND_TROUBLESHOOTING.md")
    elif MCP_SERVER.is_file():
        print("🔌 已检测到 MCP 配置；配置存在不等于服务可用，请运行 python3 scripts/doctor.py 做真实握手与会话核对。")


def main():
    args = parse_args()
    missing = [str(source) for source, _ in BUNDLED_SCRIPTS.values() if not source.is_file()]
    if missing:
        print(f"[ERR] 捆绑脚本母本不存在: {', '.join(missing)}")
        return 1

    if args.check:
        failures = 0
        for name, (source, skills) in BUNDLED_SCRIPTS.items():
            master_hash = file_hash(source)
            for skill in skills:
                bundled = SOURCE_ROOT / skill / "scripts" / name
                if not bundled.is_file() or file_hash(bundled) != master_hash:
                    print(f"[DRIFT] workspace/{skill}/scripts/{name}")
                    failures += 1
        report_card_skills = BUNDLED_SCRIPTS.get("generate_report_card.py", (None, ()))[1]
        for source in REPORT_CARD_PACKAGE.rglob("*.py"):
            for skill in report_card_skills:
                bundled = SOURCE_ROOT / skill / "scripts" / "report_card" / source.relative_to(REPORT_CARD_PACKAGE)
                if not bundled.is_file() or file_hash(bundled) != file_hash(source):
                    print(f"[DRIFT] workspace/{bundled.relative_to(SOURCE_ROOT)}")
                    failures += 1
        files = source_files()
        for label, root in target_roots(args.target):
            failures += check_target(label, root, files)
        if failures:
            print(f"[FAIL] 共发现 {failures} 处缺失、漂移或残留")
            return 1
        print("[SUCCESS] Skill 一致性检查通过")
        return 0

    sync_workspace_scripts(args.dry_run)
    files = source_files()
    for label, root in target_roots(args.target):
        install_to(label, root, files, args.dry_run)
    if args.dry_run:
        print("[SUCCESS] 演练完成，未写入文件")
    else:
        print("[SUCCESS] Skill 安装/同步完成")
        if args.target != "workspace":
            print_post_install_guide(args.target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
