# stock-prompt

A 股研究用的 Skill、提示词和本地工具集。

这个仓库把盘前预判、收盘复盘、5 日板块轮动、个股诊断和跨阶段研究拆成一组可复用的 Skill。每个 Skill 都配有数据获取规则、确定性计算函数、交接格式和报告模板，既能在支持 Agent Skill 的宿主中运行，也可以把生成的提示词复制到网页版大模型中使用。

项目更关心分析过程能否追溯：数据从哪里来、哪些字段缺失、指标如何计算、结论在什么条件下失效、下一次怎样复核。具体规则以 `.agents/skills/*/SKILL.md`、`contracts/common-research-contract.md` 和代码为准，本文件只做入口说明。

> 仅用于信息整理和研究，不构成投资建议。公开数据可能延迟、缺失或受上游限流，报告中的 `N/A` 是有意保留的缺失标记。

## 包含的 Skill

| Skill | 用途 | 什么时候使用 |
|---|---|---|
| `market-prediction` | 市场环境判断、指数空间、主线机会、盘前概率情景，以及 9:25 竞价后验 | 交易日 08:30–09:25、09:25–09:30 |
| `daily-review` | 收盘事实、情绪、二八撕裂、主线生命周期、连板梯队与次日候选池 | 交易日 15:00 后；盘中可做快照 |
| `sector-rotation` | 近 5 个交易日板块资金迁移、主线衰竭与轮动节奏 | 周五收盘、周末、月末或按需 |
| `stock-analysis` | 个股分型、八层证据、量价结构与条件化执行方案 | 任意时段 |
| `stock-research-router` | 判断研究阶段、调度其他 Skill、衔接已有报告 | 跨阶段或继续已有研究时 |

每个产品 Skill 目录包含 `SKILL.md`、`references/`、`agents/` 和 `scripts/`。`prompts/` 下是根据 `SKILL.md` 生成的独立提示词，适合无法读取本地 `references/` 的网页端使用。

另外有两个仓库内部维护 Skill：`repo-prompt-audit`（提示词与文档审计）和 `repo-pre-push`（提交前检查与测试可靠性）。它们不在产品插件清单中，也不会打进用户发布包。

## 快速开始

### 1. 准备环境

需要 Python 3.10 或更高版本。核心计算和工具只使用标准库，报告卡渲染需要 Pillow。

```bash
python3 --version
python3 -m pip install -r requirements.txt
```

Windows 环境下将命令中的 `python3` 换成 `python` 即可。

### 2. 安装 Skill

如果宿主支持 Agent Skill，可以直接把本仓库作为工作区打开。要把 Skill 安装到宿主目录，可先查看计划，再执行安装：

```bash
python3 scripts/install_skills.py --dry-run
python3 scripts/install_skills.py --target workbuddy
```

`--target` 支持 `gemini`、`antigravity`、`codex`、`workbuddy`、`workspace` 和 `all`；不传时默认安装到全部宿主。`workspace` 只同步仓库内的报告卡脚本。

### 3. 注册 MarketGraph MCP

完整模式需要一个本地 stdio MCP 服务，入口文件是 `mcp/marketgraph-mcp/server.py`。在宿主配置中填写本机可读的绝对路径，例如：

```json
{
  "mcpServers": {
    "marketgraph-data": {
      "command": "python3",
      "args": ["/你的路径/stock-prompt/mcp/marketgraph-mcp/server.py"]
    }
  }
}
```

`plugin.json` 中使用的是插件包内相对路径，不能直接当作宿主配置里的绝对路径。不同宿主的配置位置、信任和重启步骤见 [安装与排障指南](docs/INSTALL_AND_TROUBLESHOOTING.md) 与 [MCP 服务说明](mcp/marketgraph-mcp/README.md)。

### 4. 检查安装

```bash
python3 scripts/doctor.py
```

`doctor` 默认检查版本、宿主配置、MCP 真实握手和会话状态；MCP 不可用时返回非零退出码。常用的排查方式：

```bash
python3 scripts/doctor.py --json        # 输出机器可读结果
python3 scripts/doctor.py --no-probe    # 只做配置静态检查
python3 scripts/doctor.py --ignore-mcp  # 明确使用纯联网搜索降级模式
```

### 5. 开始使用

在 Agent 宿主中直接使用自然语言提问即可，根目录的 [AGENTS.md](AGENTS.md) 会根据时间、意图和已有上下文路由到对应 Skill。例如：

- “做一份今天的盘前全景推演。”
- “复盘今天的市场情绪和强势板块，给出明天的观察池。”
- “分析近 5 个交易日的板块轮动。”
- “诊断 300308，看看现在是什么结构。”
- “结合今天的盘前和收盘复盘，继续跟踪这只票。”

Agent 会读取 `.agents/` 中的 Skill，并在需要时调用 MCP 工具和本地计算脚本。

## 在网页版 LLM 或工作流平台中使用

如果使用 ChatGPT、DeepSeek、Kimi、Gemini 等网页端，或 Dify、Coze 一类工作流平台，无法运行本地 stdio MCP，只能复制 `prompts/` 下的提示词，并根据平台能力使用联网搜索或手动附上行情数据。

| 场景 | 提示词文件 |
|---|---|
| 盘前推演 | `prompts/market-prediction/A股盘前全景研判与概率推演.md` |
| 收盘复盘 | `prompts/daily-review/A股每日复盘与次日实战作战池.md` |
| 5 日板块轮动 | `prompts/sector-rotation/A股近5日板块轮动与节奏复盘.md` |
| 个股诊断 | `prompts/stock-analysis/A股个股完整诊断与威科夫结构研判.md` |
| 全流程路由 | `prompts/stock-research-router/A股全流程研究总控路由.md` |

复制完整 Markdown 粘贴给模型即可。模型没有联网功能时，需要手动提供当天的行情、公告或数据文件。这种模式没有 MCP 结构化数据工具，覆盖率会低一些，报告会按规则标注缺失项和 `N/A`，这并不表示程序故障。

## 工作方式

### 数据

`mcp/marketgraph-mcp/` 提供本地 MCP 服务，使用公开网络数据源，覆盖行情、K 线、分时、市场情绪、板块资金流、龙虎榜、财务与解禁信息，以及四个研究场景的上下文包。所有数据按来源级别记录，保留 `source`、`data_status`、日期和时点；数据不可用时不会用相近指标冒充。

公开数据有天然边界。遇到无法核验的字段，工具会返回 `null`、`missing` 或 `N/A`，报告按覆盖率规则降级，而不是补零或估算。详见下方的《数据边界》。

### 计算

确定性计算集中在 `tools/calculations/`，统一通过 `scripts/calculate.py` 调用。模型负责解释和判断，数值尽量由函数产出。缺少必要参数时，函数返回 `N/A`，不会静默套用乐观默认值。低覆盖率下只保留定性判断，不输出精确概率、综合分或仓位建议。

### 交接与留痕

每份报告都可以生成结构化 Handoff JSON，经 `scripts/handoff_store.py` 校验后落盘；盘前、收盘、轮动和个股结果也可以保存为不可变 Artifact。结构定义在 `schemas/` 和 `contracts/artifacts/`，读取方通过 `artifact_store.py` 或 `handoff_store.py` 获取上下文。

### 评估与连续跟踪

盘前判断与收盘实际可以写入本地评估台账，后续用 Brier、方向命中、主线命中率和点位有效率做复核。评估采用追加式记录，已有收盘结果后不允许补写预测，避免事后信息污染回测。需要跨交易日跟踪个股时，用 Thesis Ledger 保存核心逻辑、风险、复核触发器和历史版本。

```bash
# 读取最近一份同标的研究交接
python3 scripts/handoff_store.py latest --report-type stock --subject 300308

# 查看历史 Thesis
python3 scripts/thesis_store.py get --stock-code 300308
```

## MarketGraph MCP 工具

服务端使用标准 JSON-RPC 2.0 stdio 协议。工具清单以 `registry.json` 为准，共 21 个：13 个数据工具、4 个场景上下文工具、4 个研究与 Artifact 工具。

| 工具 | 用途 |
|---|---|
| `get_stock_quote` | 实时价格、PE/PB、市值、换手率、五档盘口，支持数字代码和中文名称解析 |
| `get_stock_kline` | 默认 750 日前复权日 K，均线、ATR14、Bias、周线共振、量能分位，附精简 K 线 |
| `get_stock_timeline` | 当日 240 分钟分时、VWAP、放量脉冲时刻和 9:25 竞价成交 |
| `get_index_kline` | 核心指数 OHLC、ATR14、均线和区间高低点 |
| `get_market_breadth` | 涨跌家数与红盘率；历史日期使用替代口径并标注精度 |
| `get_market_sentiment` | 两市成交额、涨跌停与炸板池、真实炸板率、最高连板高度 |
| `get_limit_up_ladder` | 连板天梯分布、代表龙头与所属行业 |
| `get_sector_limit_quality` | 行业触板结构、涨停/炸板清单、板块炸板率与封板质量 Q |
| `get_sector_fund_flow` | 行业主力净流入/净流出与涨幅榜，支持 2–10 日历史；默认同花顺主源，东财/新浪备源 |
| `get_sector_kline` | 行业指数日 K、均线、区间涨幅、成交额与量比；优先同花顺原生 K 线 |
| `get_basket_index` | 用前复权日 K 构造等权篮子代理指数，披露成分覆盖度与失败清单 |
| `get_longhubang_detail` | 全市场龙虎榜总览或个股前五大买卖席位，公开席位归类 |
| `get_company_quality` | 财务指标、商誉占比、未来限售解禁日筛查，财务/解禁/资产负债独立容错 |
| `get_preopen_context` | 盘前证据包：指数、量能、炸板率、梯队、广度、`volume.ratio_5d` 与日期一致性 |
| `get_close_review_context` | 收盘证据包：指数、量能、红盘率分布、资金流、板块封板质量、假阳线与情绪原始输入 |
| `get_rotation_context` | 5 日轮动证据包：资金迁移、指数与广度、SEI 输入、四层判定输入 |
| `get_stock_diagnostic_context` | 个股证据包：行情、财务、分时、席位、双基准，以及数据模式与模型预计算 |
| `save_artifact` | 校验并不可变保存标准研究 Artifact，同一 `snapshot_id` 不允许覆盖 |
| `load_artifact` | 按 `snapshot_id` 读取，或按类型、交易日、标的读取最新 Artifact |
| `evaluate_prediction` | 对齐预测与收盘 Artifact，计算 Brier、方向命中、板块 Top3 和点位触碰 |
| `render_report` | 将 Artifact 渲染为 Markdown，或将完整 `report_data` 渲染为 PNG 长图 |

MCP 服务端内置缓存、频控和断路器；具体配置和工具返回字段见 [mcp/marketgraph-mcp/README.md](mcp/marketgraph-mcp/README.md)。

## 数据边界

项目的原则是能核验才给出数据。以下字段在公开数据源上缺少稳定批量接口，或需要多源组合且上游可能限流，属于已知边界：

| 指标 | 影响的结论 | 当前处理 |
|---|---|---|
| 昨涨停溢价（昨日涨停股今日平均涨幅） | 情绪五项分中的 `limit_score` | 最近交易日可由昨日涨停池批量行情推导，历史回溯日或批量不可得时保持 `null`；缺失时按可得权重归一化 |
| 大面家数（日内最高 ≥5% 且收盘 ≤-3%） | `calculate_extreme_loss_effect` 的 `big_face_count` | 可由全市场快照推导；全市场列表限流时保持 `null`，该分支不参与判定并披露“大面率未计入” |
| 缩量创新高天数 / 低位扩散占比 | 主线衰竭指数 SEI 的 `new_high_shrink_days` / `low_position_spillover` | 分别由主线板块 K 线逐日 OHLCV 和全市场快照推导；源不可用时按实际缺口记录，`sei_computable=false` 时只输出可推导子项 |
| 龙虎榜席位身份 | 席位归类 | 只做公开席位归类，不猜游资马甲；机构专用席位可识别，营业部归属不推断 |

上游接口和限流策略会变化：某项数据可能不再列为缺失，也可能因为新的来源不可用而回到 `null`。报告会如实反映当次结果。

## 报告卡

仓库内置 `scripts/generate_report_card.py`，支持 `stock`、`daily`、`rotation`、`prediction` 四种卡片，可输出浅色或深色主题：

```bash
python3 scripts/generate_report_card.py --demo --type stock
python3 scripts/generate_report_card.py --demo --type daily
python3 scripts/generate_report_card.py --demo --type rotation
python3 scripts/generate_report_card.py --demo --type prediction
python3 scripts/generate_report_card.py --demo --type stock --theme dark
```

`--demo` 使用内置示例数据。正式使用时可通过 `--json` 传入自己的报告数据；每个 Skill 的 `references/report-card-example.json` 提供了可校验的最小示例。未指定 `--output` 时，输出文件名会带日期，不会覆盖历史文件。

## 评估命令示例

```bash
# 盘前：记录当日预测
python3 scripts/eval_tracker.py record --date 2026-09-07 --market-phase preopen --regime S3 \
    --p-up 55 --p-side 30 --p-down 15 --opportunity 78 \
    --top-sector 半导体 --top-sectors 半导体,PCB,低空经济 --r1 3850 --s1 3800

# 收盘：记录当日实际
python3 scripts/eval_tracker.py result --date 2026-09-07 --z-atr 0.62 \
    --top-sectors 半导体,农业,化工 --close 3842 --high 3855 --low 3805

# 输出 20 日滚动评估
python3 scripts/eval_tracker.py report --market-phase preopen
```

评估台账默认写入 `~/.stock-prompt/eval/predictions.jsonl`，不随工作目录变化；旧版 `./eval/` 台账会在首次运行时迁移。可用 `--ledger` 或 `STOCK_PROMPT_LEDGER` 覆盖路径。收盘复盘后还可以用 `record-daily` 写入情绪五项分，再用 `report-daily` 查看历史分位。

## 安装、更新与发布

更新前可以先检查状态：

```bash
python3 scripts/stock_prompt.py update check
python3 scripts/stock_prompt.py update status
python3 scripts/stock_prompt.py update apply --yes
```

`update.sh` 和 `update.bat` 保留为兼容入口。Git 来源的更新只接受 fast-forward，检测到本地修改会停止；ZIP 来源会下载 Release 资产、校验 `SHA256SUMS`，覆盖前自动备份。每个 GitHub Release 包含完整项目包、Skills 直装包、WorkBuddy 专家包和校验文件：

```text
stock-prompt-vX.Y.Z.zip
stock-prompt-skills-vX.Y.Z.zip
stock-prompt-workbuddy-expert-vX.Y.Z.zip
SHA256SUMS
```

常用命令可以通过 `scripts/stock_prompt.py` 统一转发：

```bash
python3 scripts/stock_prompt.py handoff latest --within-trading-days 3
python3 scripts/stock_prompt.py artifact list --type prediction
python3 scripts/stock_prompt.py calculate calculate_atr_state --json '{"close": 101, "previous_close": 100, "atr14": 2}'
python3 scripts/stock_prompt.py thesis get --stock-code 300308
python3 scripts/stock_prompt.py eval report
python3 scripts/stock_prompt.py doctor
python3 scripts/stock_prompt.py update check
```

## 项目结构

```text
stock-prompt/
├── .agents/skills/           # 5 个产品 Skill + 2 个内部维护 Skill
├── prompts/                  # 由 SKILL.md 生成的独立提示词
├── contracts/                # 公共研究契约与 Artifact Schema
├── schemas/                  # Handoff、台账、报告卡、MCP 信封 Schema
├── data/                     # A 股交易日历
├── mcp/marketgraph-mcp/      # MarketGraph MCP 服务端
├── tools/                    # 确定性计算与 Artifact 存储
├── scripts/                  # 安装、同步、诊断、评估、报告卡、发布脚本
├── tests/                    # 自动化测试与 fixtures
├── docs/                     # 安装排障、测试、路线图与设计文档
├── agents/                   # WorkBuddy 打包用的路由人设
├── AGENTS.md                 # Agent 路由与跨 Skill 协作规则
├── CHANGELOG.md              # 版本记录
├── registry.json             # Skill、脚本、Schema、MCP 的注册表
├── plugin.json               # Agent Plugins 1.0 插件清单
└── version.json              # 当前版本与发布地址
```

## 开发与测试

五个产品 Skill 的母本是 `.agents/skills/*/SKILL.md`，`prompts/` 和各 Skill 内的公共契约副本属于生成物，不要直接修改。修改母本后至少运行：

```bash
python3 scripts/sync_skill_contracts.py
python3 scripts/sync_prompts.py
python3 scripts/check_prompt_contract.py
python3 scripts/sync_skill_contracts.py --check
python3 scripts/sync_prompts.py --check
```

测试命令：

```bash
python3 -m unittest discover -s tests -q
```

提交前请先阅读 [repo-prompt-audit](.agents/skills/repo-prompt-audit/SKILL.md) 与 [repo-pre-push](.agents/skills/repo-pre-push/SKILL.md)，按改动范围选择必要检查。仓库结构、路由和修改纪律见 [AGENTS.md](AGENTS.md)，测试分层与覆盖率规则见 [docs/TESTING.md](docs/TESTING.md)。

PR 会运行单元测试以及版本、Schema、契约、提示词和捆绑脚本的一致性检查；夜间还有不阻断发布的 MCP 公开网关观测流程。发布前版本由 `version.json` 控制，更新内容记录在 [CHANGELOG.md](CHANGELOG.md)。

## 反馈与贡献

欢迎通过 Issue 或 PR 反馈数据源变化、工具失效和提示词问题。提交问题时，如果涉及具体行情数据，请附上日期、标的、复现命令或报告中的 `snapshot_id`，这样更容易定位是数据缺失、接口变更还是格式解析问题。

使用公开数据请遵守相应数据源的使用条款。本项目只做研究辅助，不对数据完整性、实时性或交易结果作保证。
