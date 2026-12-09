#!/usr/bin/env python3
"""只读检查 stock-prompt 版本、Skill、MCP、日历与本地状态安全性。"""

import argparse
import hashlib
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_version_parity import collect_errors
import mcp_registration
from project_registry import load_registry, resolve_path


ROOT = Path(__file__).resolve().parent.parent
REGISTRY = load_registry()
MANIFEST = ".stock-prompt-manifest.json"


def installed_roots():
    home = Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME", home / ".codex"))
    return {
        "gemini": home / ".gemini" / "skills",
        "antigravity": home / ".gemini" / "antigravity" / "skills",
        "codex": codex_home / "skills",
        # WorkBuddy 桌面端实际读取 ~/.workbuddy/skills；.workbuddy-ai 是历史路径，
        # 过去只检查它会导致「显示最新版、宿主却加载旧副本」的假绿灯。
        "workbuddy": home / ".workbuddy" / "skills",
        "workbuddy-legacy": home / ".workbuddy-ai" / "skills",
    }


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_status(root):
    """除了版本号，还核对 manifest 记录的文件哈希，避免「版本新但文件已漂移」。"""
    path = root / MANIFEST
    if not path.is_file():
        legacy_copy = any((root / item["id"]).is_dir() for item in REGISTRY["skills"])
        return {"installed": False, "version": None, "current": False,
                "legacy_copy": legacy_copy, "drift_files": 0}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"installed": True, "version": "unreadable", "current": False,
                "legacy_copy": False, "drift_files": 0}
    version = payload.get("project_version", "legacy")
    hashes = payload.get("hashes") if isinstance(payload, dict) else None
    drift = 0
    if isinstance(hashes, dict):
        for relative, expected in hashes.items():
            target = root / str(relative)
            try:
                if not target.is_file() or (expected and file_digest(target) != expected):
                    drift += 1
            except OSError:
                drift += 1
    return {"installed": True, "version": version,
            "current": version == REGISTRY["project"]["version"],
            "legacy_copy": False, "drift_files": drift}


def permission_status(path, expected):
    if not path.exists():
        return {"exists": False, "secure": True, "mode": None}
    mode = stat.S_IMODE(path.stat().st_mode)
    if os.name == "nt":
        # Windows 目录恒报 0o777，权限由 ACL 决定；用 POSIX mode 判定会误报「需收紧」。
        return {
            "exists": True,
            "secure": None,
            "mode": oct(mode),
            "note": "Windows 权限由 ACL 决定，POSIX mode 不适用；如需核对请使用 icacls",
        }
    return {"exists": True, "secure": mode & ~expected == 0, "mode": oct(mode)}


def mcp_registered(home=None):
    """兼容旧 API：只做配置层检测。完整诊断请用 collect_status()。

    配置存在不等于服务可用：宿主可能因路径错误、信任失效或未重启而根本没
    加载工具。真实握手与会话缓存核对由 mcp_registration.collect_mcp_status 完成。
    """
    return mcp_registration.mcp_registered(home=home)


def calendar_status():
    path = ROOT / "data" / "a_share_trading_calendar.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        dates = sorted(payload.get("trading_days", []))
        closed = sorted(payload.get("closed_dates", []))
        covered_years = sorted(payload.get("covered_years", []))
        return {
            "available": bool(dates or closed),
            "precision": "calendar" if dates else "holiday_calendar" if covered_years else "closed_dates_only",
            "covered_years": covered_years,
            "last_trading_day": dates[-1] if dates else None,
            "last_closed_date": closed[-1] if closed else None,
        }
    except (OSError, ValueError, TypeError):
        return {"available": False, "precision": "unavailable", "covered_years": [], "last_trading_day": None, "last_closed_date": None}


def thesis_status(state_base):
    root = Path(os.environ.get("STOCK_PROMPT_THESIS_DIR") or (state_base / "theses"))
    total = 0
    pending = 0
    due_soon = 0
    if root.is_dir():
        from datetime import date, timedelta

        horizon = date.today() + timedelta(days=3)
        for path in root.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                continue
            total += 1
            for trigger in payload.get("next_triggers", []):
                if not isinstance(trigger, dict) or trigger.get("status") != "pending":
                    continue
                pending += 1
                deadline = str(trigger.get("deadline") or "")[:10]
                try:
                    if deadline and date.fromisoformat(deadline) <= horizon:
                        due_soon += 1
                except ValueError:
                    continue
    return {"total": total, "pending_triggers": pending, "due_soon": due_soon}


def check_network_latency(timeout: float = 2.5):
    """动态探测核心金融行情数据源的网络连通性与往返延迟。"""
    import time
    import urllib.request

    targets = [
        ("腾讯行情源", "https://qt.gtimg.cn/q=s_sh000001", "qt.gtimg.cn"),
        ("东方财富快照", "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=1&po=1&np=1&ut=bd1d9acb0402053770f4b24e5c3e483a&fltt=2&invt=2&fid=f3&fs=m:1+t:2,m:1+t:23&fields=f12,f14", "push2.eastmoney.com"),
        ("同花顺数据中心", "https://data.10jqka.com.cn/", "data.10jqka.com.cn"),
    ]
    results = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    for label, url, host in targets:
        start = time.perf_counter()
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                _ = resp.read(1024)
            elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
            results.append({
                "name": label,
                "host": host,
                "status": "ok",
                "latency_ms": elapsed_ms,
                "error": None,
            })
        except Exception as exc:
            results.append({
                "name": label,
                "host": host,
                "status": "failed",
                "latency_ms": None,
                "error": str(exc),
            })
    ok_count = sum(1 for item in results if item["status"] == "ok")
    overall = "ok" if ok_count == len(results) else ("degraded" if ok_count > 0 else "offline")
    return {
        "overall": overall,
        "available_count": ok_count,
        "total_count": len(results),
        "targets": results,
    }


def collect_status(check_ping: bool = False, probe: bool = True, home=None):
    skills = {item["id"]: resolve_path(item["source"]).is_dir() for item in REGISTRY["skills"]}
    state_base = Path(os.environ.get("STOCK_PROMPT_STATE_HOME") or os.environ.get("STOCK_PROMPT_HOME") or (Path.home() / ".stock-prompt"))
    parity_errors = collect_errors()
    entrypoint = resolve_path(REGISTRY["mcp"]["entrypoint"])
    expected_tools = REGISTRY["mcp"]["tools"]
    mcp_detail = mcp_registration.collect_mcp_status(
        home=home,
        fallback_entrypoint=str(entrypoint),
        expected_tools=expected_tools,
        probe=probe,
        cwd=ROOT,
    )
    status_payload = {
        "project_version": REGISTRY["project"]["version"],
        "version_parity": {"ok": not parity_errors, "errors": parity_errors},
        "skills": {"ready": sum(skills.values()), "total": len(skills), "details": skills},
        "installed_targets": {name: manifest_status(path) for name, path in installed_roots().items()},
        "mcp": {
            "entrypoint": str(entrypoint),
            "entrypoint_exists": entrypoint.is_file(),
            "tool_count": len(expected_tools),
            **mcp_detail,
        },
        "calendar": calendar_status(),
        "dependencies": {
            "Pillow": importlib.util.find_spec("PIL") is not None,
        },
        "theses": thesis_status(state_base),
        "state_permissions": {
            "state": permission_status(state_base / "state", 0o700),
            "eval": permission_status(state_base / "eval", 0o700),
            "theses": permission_status(state_base / "theses", 0o700),
        },
    }
    if check_ping:
        status_payload["network"] = check_network_latency()
    return status_payload


STATE_LABELS = {
    "available": "可用",
    "needs_restart": "需重启宿主",
    "broken": "配置/进程异常",
    "not_configured": "未注册",
    "unverified": "未验证（静态模式）",
}


def main():
    parser = argparse.ArgumentParser(description="诊断 stock-prompt 安装与运行环境（只读）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--ping", action="store_true", help="动态探测核心金融数据源网络连通性与往返延迟")
    parser.add_argument("--no-probe", action="store_true", help="跳过真实 MCP 进程握手，只做配置静态检查")
    parser.add_argument("--ignore-mcp", action="store_true", help="不把 MCP 状态纳入退出码（纯降级模式用户）")
    args = parser.parse_args()
    status = collect_status(check_ping=args.ping, probe=not args.no_probe)
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    else:
        print(f"stock-prompt {status['project_version']}")
        print(f"版本一致性: {'正常' if status['version_parity']['ok'] else '异常'}")
        print(f"项目 Skill: {status['skills']['ready']}/{status['skills']['total']}")
        for name, item in status["installed_targets"].items():
            if name == "workbuddy-legacy" and not item["installed"] and not item.get("legacy_copy"):
                continue
            if not item["installed"] and item.get("legacy_copy"):
                label = "版本未知（旧副本，需运行 install_skills.py --target workbuddy）"
            elif not item["installed"]:
                label = "未安装"
            elif item.get("drift_files"):
                fix_target = "workbuddy" if name.startswith("workbuddy") else name
                label = f"文件漂移 {item['drift_files']} 处（运行 install_skills.py --target {fix_target} 修复）"
            else:
                label = "最新版" if item["current"] else f"待更新 ({item['version']})"
            print(f"{name}: {label}")
        mcp = status["mcp"]
        config = mcp["config"]
        print(f"MarketGraph MCP: {STATE_LABELS.get(mcp['state'], mcp['state'])} —— {mcp['reason']}")
        if config["enabled"]:
            print(f"  配置层: {config['label']} → {config['service_name']} ({config['path']})")
        else:
            print("  配置层: 未找到已启用的 marketgraph 服务")
        if not args.no_probe:
            handshake = mcp["handshake"]
            if handshake.get("ok"):
                server = (handshake.get("server_info") or {}).get("version", "?")
                print(f"  进程层: 握手成功，实际返回 {handshake['tool_count']}/{mcp['tool_count']} 个工具"
                      f"（{handshake.get('duration_ms', '?')}ms，服务端 v{server}）")
            else:
                print(f"  进程层: 握手失败 —— {handshake.get('error')}")
            print(f"  会话层: {mcp['session']['reason']}")
        for recommendation in mcp["recommendations"]:
            print(f"  → {recommendation}")
        calendar = status["calendar"]
        years = ",".join(str(year) for year in calendar.get("covered_years", [])) or "N/A"
        print(f"交易日历: {'可用' if calendar['available'] else '不可用'}，精度 {calendar['precision']}，覆盖年份 {years}")
        print(f"报告卡依赖 Pillow: {'可用' if status['dependencies']['Pillow'] else '缺失（运行 pip install -r requirements.txt）'}")
        theses = status["theses"]
        thesis_line = f"个股 Thesis: {theses['total']} 只，待核验触发器 {theses['pending_triggers']} 条"
        if theses["due_soon"]:
            thesis_line += f"（3 日内到期 {theses['due_soon']} 条，运行 thesis due 查看）"
        print(thesis_line)
        insecure = [name for name, item in status["state_permissions"].items() if item.get("secure") is False]
        unknown = [name for name, item in status["state_permissions"].items() if item.get("secure") is None]
        if insecure:
            permission_line = "状态目录权限: 需收紧 " + ",".join(insecure)
        elif unknown:
            permission_line = "状态目录权限: 安全（Windows ACL 口径，POSIX mode 不适用）"
        else:
            permission_line = "状态目录权限: 安全"
        print(permission_line)
        if args.ping and "network" in status:
            net = status["network"]
            print(f"数据源动态连通性: {'全部正常' if net['overall'] == 'ok' else ('部分降级' if net['overall'] == 'degraded' else '完全不可用')}")
            for item in net["targets"]:
                if item["status"] == "ok":
                    print(f"  - {item['name']} ({item['host']}): 正常 ({item['latency_ms']}ms)")
                else:
                    print(f"  - {item['name']} ({item['host']}): 异常 ({item['error']})")
    failed = not status["version_parity"]["ok"] or status["skills"]["ready"] != status["skills"]["total"]
    mcp_failed = (
        not args.no_probe
        and not args.ignore_mcp
        and status["mcp"]["state"] != "available"
    )
    if mcp_failed and not args.json:
        print("诊断未通过：MarketGraph MCP 尚未处于可用状态，排障见 docs/INSTALL_AND_TROUBLESHOOTING.md"
              "（纯降级模式可加 --ignore-mcp 跳过本项）")
    return 1 if (failed or mcp_failed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
