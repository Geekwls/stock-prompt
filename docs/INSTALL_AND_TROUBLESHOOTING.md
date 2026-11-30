# 真实安装与排障指南

> 这份文档写的是**实际会发生什么**，不是理想流程。README 的「零配置 / 即插即用」指的是
> 「Skill 规则可被 Agent 宿主自动读取」，**不等于 MarketGraph MCP 数据网关会自动生效**。
> 若跳过下面的 MCP 步骤，Skill 仍能运行，但行情数据退回联网搜索，属降级模式。

---

## 1. 最小可用安装（本地 Agent 宿主）

在仓库根目录依次执行：

```bash
# ① 依赖：报告长图需要 Pillow；其余功能只用标准库
python3 -m pip install -r requirements.txt

# ② 把 5 个 Skill 安装到宿主目录（按宿主选择 --target）
python3 scripts/install_skills.py --dry-run          # 先看会改哪些文件
python3 scripts/install_skills.py --target workbuddy  # WorkBuddy 桌面端
# python3 scripts/install_skills.py                  # 默认 gemini / antigravity / codex / workbuddy

# ③ 在宿主 MCP 配置里注册 marketgraph-data（见第 3 节），然后重启宿主应用

# ④ 验证：必须三层全绿才算真的可用
python3 scripts/doctor.py
```

`doctor.py` 默认会真实启动一次 MCP 进程完成 `initialize` + `tools/list` 握手（只读、不取行情），
并核对宿主工具缓存。**MCP 不可用时退出码为 1**，这是有意为之：配置写对但服务没起来，
不该再报「健康检查通过」。纯网页版 / 降级模式用户可加 `--ignore-mcp` 跳过该项。

---

## 2. Skill 安装到哪台宿主的哪个目录

| `--target` | 实际写入目录 | 说明 |
|---|---|---|
| `gemini` | `~/.gemini/skills` | Gemini CLI |
| `antigravity` | `~/.gemini/antigravity/skills` | Antigravity |
| `codex` | `$CODEX_HOME/skills`（默认 `~/.codex/skills`） | Codex CLI |
| `workbuddy` | **`~/.workbuddy/skills`** | WorkBuddy 桌面端真正加载的目录 |
| `workbuddy-legacy` | `~/.workbuddy-ai/skills` | 历史路径；若该目录已存在，`--target workbuddy` 会一并同步，避免旧客户端读到旧版 |
| `all`（默认） | 以上全部（legacy 仅当存在） | 多宿主并用时使用 |
| `workspace` | 不同步宿主，只同步仓库内 `.agents/skills/*/scripts/` | CI 与开发者用 |

> ⚠️ **历史坑**：v8.1.4 之前的安装器把 WorkBuddy 装到 `~/.workbuddy-ai/skills`，而桌面端实际读取
> `~/.workbuddy/skills`。结果是 `doctor.py` 报「最新版」，宿主加载的却是几周前的旧副本。
> 如果 `doctor.py` 里 `workbuddy` 显示「版本未知（旧副本）」，执行一次
> `python3 scripts/install_skills.py --target workbuddy` 即可修复。

升级同样走安装器，不需要手工拷文件：

```bash
python3 scripts/stock_prompt.py update check          # 24h 缓存的静默检查
python3 scripts/stock_prompt.py update apply --yes --target workbuddy
python3 scripts/install_skills.py --check --target all   # 校验多宿主副本是否一致
```

修改过 `SKILL.md` 后，开发者另需运行 `sync_prompts.py` 与 `sync_skill_contracts.py`；
普通使用者从 Release 安装不需要这两步。

---

## 3. MCP 入口路径：三套写法不能混用

| 场景 | 文件 | args 写法 | 基准目录 |
|---|---|---|---|
| Agent Plugins 1.0 清单 | 仓库根 `plugin.json` | `["mcp/marketgraph-mcp/server.py"]`（相对） | 插件根 / 仓库根，由宿主设置 cwd |
| 宿主 MCP 配置 | `~/.workbuddy/mcp.json`、`~/.cursor/mcp.json`、`~/.gemini/antigravity/mcp_config.json` 等 | **绝对路径**，如 `/home/you/stock-prompt/mcp/marketgraph-mcp/server.py` | 无，宿主可能从任意 cwd 启动 |
| WorkBuddy 专家包 | 包内 `.codebuddy-plugin/plugin.json` | 相对路径 | 专家包根 |

常见错误：

- 把 `plugin.json` 的相对路径直接抄进 `~/.workbuddy/mcp.json` → 宿主从别处启动，找不到文件。
- 写成 `${pluginRoot}/mcp/...` → **Agent Plugins 1.0 只支持 `${PLUGIN_ROOT}` / `${CLAUDE_PLUGIN_ROOT}`**，
  `${pluginRoot}` 不会被展开，会被当字面量传给进程。
- 少写一层 `mcp/`（写成 `marketgraph-mcp/server.py`）→ 入口不存在。
- 指向插件市场里的旧副本，仓库升级后副本没跟着更新。

宿主 MCP 配置最小可用片段（**路径换成你自己的绝对路径**）：

```json
{
  "mcpServers": {
    "marketgraph-data": {
      "command": "python3",
      "args": ["/绝对路径/to/stock-prompt/mcp/marketgraph-mcp/server.py"],
      "env": { "PYTHONPATH": "/绝对路径/to/stock-prompt" },
      "disabled": false
    }
  }
}
```

不配 `PYTHONPATH` 时服务端通常也能靠自身目录导入，但显式指定可避免「换 cwd 后导入失败」。

自测（不依赖宿主）：

```bash
python3 mcp/marketgraph-mcp/server.py --test get_stock_quote 贵州茅台
```

---

## 4. 为什么「配置写对了，工具还是不出现」

WorkBuddy 等宿主对**自定义 MCP** 有独立的信任机制，这是最容易卡住的一步：

1. 宿主启动时读取 `~/.workbuddy/mcp.json`，按服务配置计算信任标识；
2. 未信任的服务**不会创建连接，也不会出现在连接器列表里**（列表里找不到 ≠ 没配置）；
3. 信任快照只在宿主**启动时**加载，运行中改配置不会刷新；
4. 修改 `command` / `args` / `env` 的**键名或值**都会让原信任失效，需要重新信任；
5. 只有重启整个应用（不是新开对话）后，宿主才会重新探测并写入工具缓存。

判断依据：`python3 scripts/doctor.py` 的三层输出。若显示「服务本身可启动，但当前宿主会话未加载」
（`needs_restart`），说明配置和进程都没问题，缺的是信任 + 重启。

> 不要靠 `~/.workbuddy/mcp-tool-list.json` 里有没有 `get_stock_quote` 来猜配置对不对——
> 那个文件是**宿主当前会话**的工具快照，不是配置清单。

---

## 5. doctor.py 三层诊断怎么读

| 输出 | 含义 | 该做什么 |
|---|---|---|
| `MarketGraph MCP: 可用` | 配置、真实握手、会话加载三层都通过 | 无需处理 |
| `未注册` | 所有宿主配置里都没有已启用的服务；或 `disabled: true` | 按第 3 节写配置 |
| `配置/进程异常` | 配置存在，但按它启动进程握手失败（占位符、路径不存在、启动超时、工具数不足） | 看「进程层」一行给出的具体错误 |
| `需重启宿主` | 服务能启动，但当前会话工具缓存里没有这些工具 | 信任自定义 MCP 并重启应用 |
| `未验证（静态模式）` | 用了 `--no-probe`，只查了配置 | 去掉 `--no-probe` 再跑一次 |

补充参数：

- `--no-probe`：跳过进程握手（快，约 0.1s），适合纯静态巡检；此时 MCP 不纳入退出码。
- `--ignore-mcp`：仍做完整诊断，但不因 MCP 不可用返回非零，适合只能联网搜索的降级模式。
- `--json`：输出机器可读的三层结构（`state` / `config` / `handshake` / `session` / `recommendations`）。
- `--ping`：额外探测腾讯 / 东财 / 同花顺上游站点连通性（**与 MCP 是否可用是两回事**）。

---

## 6. 排障对照表

| 现象 | 最可能的原因 | 处理 |
|---|---|---|
| 报告里行情字段大量 `N/A` | MCP 没加载，走了联网搜索降级 | `doctor.py` → 按第 3、4 节处理 |
| 连接器列表里找不到 `marketgraph-data` | 配置未被信任，宿主主动隐藏 | 信任自定义 MCP 并重启应用 |
| 日志出现 `MCP error -32000: Connection closed` | 入口路径错误 / 占位符未展开 / 进程导入失败 | 改绝对路径；`--test` 自测 |
| 改了 `mcp.json` 后工具突然全消失 | 信任标识变化，原批准失效 | 重新信任 + 重启应用 |
| `doctor.py` 报 `workbuddy: 版本未知（旧副本）` | 宿主真实目录是旧手工副本，没有 manifest | `install_skills.py --target workbuddy` |
| 战报长图中文缺字 / 报 `No module named PIL` | 缺 Pillow 或系统无 CJK 字体 | `pip install -r requirements.txt`，安装中文字体 |
| `install_skills.py --check` 报 `[DRIFT]` | 母本脚本改过但仓库内捆绑副本没同步 | `python3 scripts/install_skills.py --target workspace` |
| `update apply` 提示没有 `workbuddy` 选项 | 旧版更新器 target 列表未含 workbuddy | 升级到含 `workbuddy` 的版本 |

---

## 7. 能力边界

无法运行本地 stdio MCP 的平台（Dify / Coze / ChatGPT GPTs / 网页版 LLM）只能使用降级模式：
把 `prompts/` 下的主 Prompt 粘进系统提示词并绑定联网搜索。此时**没有** 21 个结构化工具、
Artifact 闭环与覆盖率标签，报告会按防幻觉规则输出 `N/A` 与待补清单——这是预期行为，不是故障。
降级模式运行 `doctor.py` 请加 `--ignore-mcp`。

相关文档：[README](../README.md) · [MCP 服务端说明](../mcp/marketgraph-mcp/README.md) ·
[测试说明](TESTING.md) · [AGENTS.md](../AGENTS.md)
