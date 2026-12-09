#!/usr/bin/env python3
"""宿主 MCP 注册检测：配置发现、真实 stdio 握手、会话工具缓存核对。

供 ``doctor.py`` 与 ``install_skills.py`` 共用，避免两处对「是否已注册」给出
互相矛盾的结论。历史上只检查配置文件里是否出现 "marketgraph" 字样，会给出
「已注册」但实际连不上、宿主也没加载工具的假绿灯。

三层状态：
  1. 配置层   —— 宿主配置文件中是否存在已启用的 marketgraph 服务；
  2. 进程层   —— 按配置里的 command/args/env 真实启动服务并完成
                 initialize + tools/list 握手（只读，不调用行情工具）；
  3. 会话层   —— WorkBuddy 宿主的工具缓存里是否真的出现这些工具。

只有三层都能确认，才判定 ``available``。
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

SERVICE_KEYWORD = "marketgraph"
INVALID_PLACEHOLDER = "${pluginRoot}"
TOOL_CACHE_RELATIVE = Path(".workbuddy") / "mcp-tool-list.json"


def config_candidates(home=None):
    """返回 (宿主标签, 配置文件路径)，按检测优先级排列。"""
    home = Path(home) if home is not None else Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME", home / ".codex"))
    return (
        ("workbuddy", home / ".workbuddy" / "mcp.json"),
        ("gemini-config", home / ".gemini" / "config" / "mcp_config.json"),
        ("antigravity", home / ".gemini" / "antigravity" / "mcp_config.json"),
        ("antigravity-cli", home / ".gemini" / "antigravity-cli" / "mcp_config.json"),
        ("gemini", home / ".gemini" / "mcp_config.json"),
        ("cursor", home / ".cursor" / "mcp.json"),
        ("vscode", home / ".vscode" / "mcp.json"),
        ("workbuddy-legacy", home / ".workbuddy-ai" / "mcp.json"),
        ("claude-desktop", home / ".claude" / "claude_desktop_config.json"),
        ("antigravity-xdg", home / ".config" / "antigravity" / "mcp_config.json"),
        ("codex", codex_home / "config.toml"),
    )


def discover_services(home=None):
    """列出所有宿主配置中出现的 marketgraph 服务（含被禁用的）。"""
    found = []
    for label, path in config_candidates(home):
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        payload = None
        if path.suffix == ".json":
            try:
                payload = json.loads(text)
            except ValueError:
                payload = None
        if isinstance(payload, dict) and isinstance(payload.get("mcpServers"), dict):
            for name, config in payload["mcpServers"].items():
                if SERVICE_KEYWORD not in str(name).lower():
                    continue
                config = config if isinstance(config, dict) else {}
                found.append({
                    "label": label,
                    "path": str(path),
                    "name": str(name),
                    "source": "mcpServers",
                    "command": config.get("command"),
                    "args": list(config.get("args") or []),
                    "env": dict(config.get("env") or {}),
                    "disabled": config.get("disabled") is True,
                })
            continue
        # 非标准 JSON 与 TOML 配置：无法解析出 command/args，仅作文本兜底。
        if SERVICE_KEYWORD in text.lower():
            found.append({
                "label": label,
                "path": str(path),
                "name": SERVICE_KEYWORD,
                "source": "text",
                "command": None,
                "args": [],
                "env": {},
                "disabled": False,
            })
    return found


def resolve_entrypoint(entry, cwd=None):
    """把配置里的入口路径解析成绝对路径；相对路径以插件/仓库根为基准。"""
    if entry is None:
        return None
    path = Path(str(entry))
    if not path.is_absolute():
        path = (Path(cwd) if cwd is not None else Path.cwd()) / path
    return str(path)


def service_entrypoint(service, fallback=None):
    """从 args 中挑出 .py 入口；解析不出的配置回退到仓库母本。"""
    for arg in service.get("args") or []:
        if str(arg).endswith(".py"):
            return str(arg)
    return fallback


def handshake_probe(service=None, fallback_entrypoint=None, timeout=8.0, cwd=None):
    """按宿主配置真实启动 MCP 进程，完成 initialize + tools/list 握手（只读）。

    不调用任何行情工具，也不写文件；失败时返回人话错误原因，绝不抛异常。
    """
    service = service or {}
    entry = service_entrypoint(service, fallback_entrypoint)
    if not entry:
        return {"ok": False, "tool_count": 0, "server_info": None, "error": "未找到可探测的 MCP 入口路径"}
    if INVALID_PLACEHOLDER in entry:
        return {
            "ok": False, "tool_count": 0, "server_info": None,
            "error": "入口仍含非法占位符 " + INVALID_PLACEHOLDER + "（宿主不会展开它）",
        }
    resolved = resolve_entrypoint(entry, cwd)
    if not Path(resolved).is_file():
        return {"ok": False, "tool_count": 0, "server_info": None, "error": "入口文件不存在: " + resolved}

    command = service.get("command") or sys.executable
    args = list(service.get("args") or [])
    if not args:
        args = [resolved]
    else:
        args = [resolved if str(a) == str(entry) else str(a) for a in args]
    env = dict(os.environ)
    env.update({str(k): str(v) for k, v in (service.get("env") or {}).items()})

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "stock-prompt-doctor", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    payload = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in messages)
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            [str(command)] + args,
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            cwd=str(cwd) if cwd is not None else None,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "tool_count": 0, "server_info": None,
                "error": "进程握手超时（%.1fs），服务可能卡在导入或联网" % timeout}
    except OSError as exc:
        return {"ok": False, "tool_count": 0, "server_info": None,
                "error": "无法启动进程 %s：%s" % (command, exc)}

    responses = {}
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("id") in (1, 2):
            responses[message["id"]] = message

    initialized = responses.get(1, {}).get("result") or {}
    tools = (responses.get(2, {}).get("result") or {}).get("tools") or []
    duration = round((time.perf_counter() - started) * 1000, 1)
    if not initialized:
        detail = (completed.stderr or "").strip().splitlines()
        return {
            "ok": False, "tool_count": 0, "server_info": None, "duration_ms": duration,
            "error": "initialize 无响应（exit=%s）：%s" % (
                completed.returncode, detail[-1][:160] if detail else "stdout 无有效 JSON-RPC 响应"),
        }
    if not tools:
        return {"ok": False, "tool_count": 0, "server_info": initialized.get("serverInfo"),
                "duration_ms": duration, "error": "tools/list 返回空工具列表"}
    return {
        "ok": True,
        "tool_count": len(tools),
        "server_info": initialized.get("serverInfo"),
        "duration_ms": duration,
        "error": None,
    }


def session_status(home=None, expected_tools=(), label=None):
    """核对宿主工具缓存，区分「没这个宿主」与「配置对但会话没加载」。"""
    home = Path(home) if home is not None else Path.home()
    cache = home / TOOL_CACHE_RELATIVE
    result = {
        "status": "unknown", "matched": 0, "expected": len(expected_tools),
        "cache_path": str(cache), "reason": "未找到宿主工具缓存，无法核对当前会话",
    }
    # 工具缓存是 WorkBuddy 桌面端特有的；其他宿主不做此判断。
    if label and not label.startswith("workbuddy"):
        result["reason"] = "非 WorkBuddy 宿主，跳过会话工具缓存核对"
        return result
    if not cache.is_file():
        return result
    try:
        payload = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        result["reason"] = "宿主工具缓存不可读"
        return result
    names = set()
    for entry in (payload.get("entries") or {}).values():
        if not isinstance(entry, list):
            continue
        for tool in entry:
            if isinstance(tool, dict) and tool.get("name"):
                names.add(str(tool["name"]))
    matched = len(set(str(name) for name in expected_tools) & names)
    result["matched"] = matched
    if matched >= len(expected_tools) and expected_tools:
        result["status"] = "loaded"
        result["reason"] = "当前宿主会话已加载 %d/%d 个工具" % (matched, len(expected_tools))
    else:
        result["status"] = "not_loaded"
        result["reason"] = "当前宿主会话只加载 %d/%d 个工具（配置可能未被信任，或需重启应用）" % (
            matched, len(expected_tools))
    return result


def collect_mcp_status(home=None, fallback_entrypoint=None, expected_tools=(), probe=True, cwd=None):
    """汇总三层状态；state 为 available / needs_restart / broken / not_configured / unverified。"""
    home = Path(home) if home is not None else Path.home()
    expected_tools = list(expected_tools)
    services = discover_services(home)
    enabled = [item for item in services if not item["disabled"]]
    service = enabled[0] if enabled else None
    entry = service_entrypoint(service, fallback_entrypoint) if service else None
    config = {
        "found": bool(services),
        "enabled": bool(enabled),
        "disabled_only": bool(services) and not enabled,
        "label": service["label"] if service else None,
        "path": service["path"] if service else None,
        "service_name": service["name"] if service else None,
        "entrypoint": resolve_entrypoint(entry, cwd) if entry else None,
        "entrypoint_exists": bool(entry and Path(resolve_entrypoint(entry, cwd)).is_file()),
        "placeholder": bool(entry and INVALID_PLACEHOLDER in str(entry)),
    }

    handshake = {"skipped": True, "ok": None, "tool_count": 0, "error": None}
    session = {"status": "skipped", "matched": 0, "expected": len(expected_tools), "reason": "未执行握手"}
    recommendations = []

    if not service:
        state = "not_configured"
        reason = ("宿主配置中 marketgraph 服务被 disabled: true 禁用" if config["disabled_only"]
                  else "未在任何宿主 MCP 配置中发现已启用的 marketgraph 服务")
        recommendations.append("按 docs/INSTALL_AND_TROUBLESHOOTING.md 写入宿主 MCP 配置，并重启宿主应用")
    elif not probe:
        state = "unverified"
        reason = "仅完成配置检查；未做进程握手（--no-probe），不能确认服务可用"
        recommendations.append("去掉 --no-probe 运行 doctor.py，执行真实握手探测")
    else:
        handshake = handshake_probe(service, fallback_entrypoint=fallback_entrypoint, cwd=cwd)
        if not handshake["ok"]:
            state = "broken"
            reason = "配置存在，但按配置启动 MCP 握手失败：" + str(handshake["error"])
            recommendations.append("核对入口路径与 command/args/env；避免照抄 plugin.json 的相对路径")
            recommendations.append("直接自测：python3 " + str(config["entrypoint"] or fallback_entrypoint))
        else:
            session = session_status(home, expected_tools, config["label"])
            if expected_tools and handshake["tool_count"] < len(expected_tools):
                state = "broken"
                reason = "服务可启动，但只声明 %d/%d 个工具" % (handshake["tool_count"], len(expected_tools))
                recommendations.append("MCP 服务端版本过旧，升级到与 registry.json 一致的版本")
            elif session["status"] == "not_loaded":
                state = "needs_restart"
                reason = "服务本身可启动，但当前宿主会话未加载这些工具：" + session["reason"]
                recommendations.append("在连接器管理页信任该自定义 MCP，然后重启整个宿主应用（不是新开对话）")
                recommendations.append("若刚改过 command/args/env，宿主信任会失效，需重新信任")
            else:
                state = "available"
                reason = "配置、进程握手与宿主工具加载均正常"
                if session["status"] == "unknown":
                    reason += "（非 WorkBuddy 宿主，会话层不可核对）"

    return {
        "registered": bool(service),
        "state": state,
        "reason": reason,
        "config": config,
        "handshake": handshake,
        "session": session,
        "declared_tool_count": len(expected_tools),
        "live_tool_count": handshake.get("tool_count", 0),
        "recommendations": recommendations,
    }


def mcp_registered(home=None):
    """兼容旧调用：是否存在已启用的 marketgraph 服务（仅配置层）。"""
    return any(not item["disabled"] for item in discover_services(home))
