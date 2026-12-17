# 📈 A股量化分析 AI 提示词与 Skill 体系库 (`stock-prompt`)

<p align="center">
  <img src="https://img.shields.io/badge/Release-v8.1.18-blue.svg" alt="Release v8.1.18" />
  <img src="https://img.shields.io/badge/Tests-CI%20Passing-brightgreen.svg" alt="Tests Passing" />
  <img src="https://img.shields.io/badge/Architecture-5%20Skills%20%2B%2021%20MCP%20Tools-orange.svg" alt="Architecture" />
  <img src="https://img.shields.io/badge/Zero--Config-Built--in%20MarketGraph%20MCP-success.svg" alt="Zero-Config MCP" />
  <img src="https://img.shields.io/badge/Platform-Antigravity%20%7C%20Cursor%20%7C%20Claude%20%7C%20Gemini%20%7C%20WorkBuddy-purple.svg" alt="Platform" />
  <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License MIT" />
</p>

本项目是一套专为 **A 股市场** 打造的深度 AI 交易策略、板块分析与日内研判框架。结合大语言模型（如 DeepSeek, Gemini, ChatGPT, Claude）的推理能力与内置的 **MarketGraph MCP 结构化公开数据服务**，通过来源分级、缺失降级和判断审计降低行情字段编造风险，提供可验证、可证伪的研究支持。

项目具备极强的**跨平台兼容性**，原生支持在 **Antigravity**、**Cursor**、**Windsurf**、**WorkBuddy**、**Dify/Coze**、**ChatGPT Custom GPTs**、**Claude Projects** 及各类 Web 网页版 AI 中即插即用。

---

## ⚡ v8.1.12 核心亮点

> v8.1.12 收口跨 Skill 一致性：Router 收盘窗口、五 Skill 时间基准、partial 数据策略、Handoff 门禁与个股卡。

1. **🧭 Router 与首屏协议**
   - 收盘复盘窗口统一为 15:00–21:00（21:00 后按意图唤醒），补月末轮动；
   - 五个 Skill 首屏全部补齐“时间基准 + summary_card”，并由测试强制校验。
2. **🧩 partial 数据策略统一**
   - preopen/close 的情绪 partial、stock 的公司质量 partial 不再整块丢弃：保留用于定性并显式标 `partial`，精确评分仍禁用。
3. **🧾 Handoff 与卡片**
   - daily / stock 交接示例补 `data_status` / `coverage_band`；契约改为“建议显式给出，缺失则 degraded 不阻断”；
   - 个股战报卡新增 `time_basis` / `data_status` 与覆盖率门禁。
4. **🔧 其它一致性**
   - Router/stock 首屏、`get_rotation_context` 的 sector_count 校验、`get_sector_fund_flow` 条件上限、自动分型补采涨停/板块领涨、数值入参健壮性、TESTING 计数同步。

---

## ⚡ v8.1.11 核心亮点

> v8.1.11 聚焦 **stock-analysis（个股诊断）**：硬门禁生命周期归一化、自动分型证据来源、威科夫适用性可审计与输入纪律。

1. **🛡️ 战术硬门禁修复**
   - `sector_lifecycle_state` 先经 `normalize_lifecycle_state`，`退潮/退潮期`、`加速/加速期` 均能正确拦截。
   - 修复 `kline_count` 旧参数被 `not_st` 误杀；`is_st=true` 才拦截，缺省标 `st_status=unverified`。
2. **🔍 自动分型与证据来源**
   - `archetype_hints` 回显 `sources`（caller / derived_quote / derived_weekly / derived_ma_alignment / derived_longhubang_org_seats / derived_financial），caller 标签未经核验必须回指证据。
   - 从日线均线、龙虎榜机构席位、财务摘要补充分型证据；仍无证据时明确 `archetype_evidence` 缺失。
3. **📐 威科夫适用性**
   - `kline_structure` 新增 `recent_60_bars`；未传 `range_days` 时 applicability 恒为 `partial` 且披露 `wyckoff_range_days_source`，不再让服务端标签冒充区间确认。
4. **🧾 输入纪律与战报卡**
   - 持仓成本必须 >0、持仓比例必须 >0；筹码指标 0–100；移动止盈必须提供现价。
   - 个股战报卡新增 archetype↔model、logic_health/structure_timing 枚举、高风险→逻辑健康度上限、覆盖率→置信度、7 组覆盖率名称校验。

---

## ⚡ v8.1.10 核心亮点

> v8.1.10 聚焦 **daily-review（当天强势板块）**：partial 资金流不再整块丢弃、封板质量分级门禁、补齐板块量价输入与战报卡主线表校验。

1. **🔗 强势板块证据不再整块消失**
   - 东财抖动走同花顺兜底时，`top_gainer_sectors` / `top_fund_flow_sectors` / `top_outflow_sectors` 保留用于定性分析，信封显式 `partial` 并披露 `sector_taxonomy`。
2. **🛡️ 封板质量分级**
   - 只有 `data_status=ok` 且 `seal_quality_q` 非空才进入机会分；`partial` / `no_q` 仅作审计。
   - 涨幅榜前 2 的 Q 全部不可用时自动回退净流入榜前 2，并输出 `mainline_limit_quality_basis` / `coverage`。
3. **📐 主线板块量价输入**
   - 新增 `mainline_sector_kline` 与 `capital_continuity_inputs`：`amount_ratio_1d`、均线、净流入、`core_trend_hint` 直接供资金延续与中军/龙头背离使用，杜绝用净流入占比冒充成交额比。
4. **🖼️ 战报卡主线表校验**
   - `mainline` 表新增板块名、涨幅、涨停家数、净流入、Q 数值与生命周期枚举校验。

---

## ⚡ v8.1.9 核心亮点

> v8.1.9 聚焦 **sector-rotation（5 日轮动）全链路**：中军/龙头背离与周期判定取消乐观默认值，资金流 partial 不再整块丢弃，覆盖率改为日权重 × 主线块覆盖。

1. **🧮 缺参不再给轮动结论**
   - `calculate_leader_core_divergence` 五项证据必填，未知枚举直接 `N/A`；不再空调用返回「中性/健康共振」。
   - `resolve_rotation_timeframe` 三项必填，不再默认判「季度趋势大主线」。
   - `calculate_sector_exhaustion` 要求六个原始指标齐全，缺失指标不再按 0 参与 SEI。
   - `validate_sector_capacity` 成交额 ≤0 直接 `N/A`，不再 clamp 成 1 亿放大份额。
2. **🔗 资金流 partial 保留 + 覆盖率按日加权**
   - 东财抖动走同花顺兜底时，`sector_fund_flows` 保留用于定性分析（显式 `partial`），历史覆盖按实际观测天数计入（v8.1.18 起支持本地按日同口径快照补齐）。
   - `coverage_audit` 新增 `days_observed` / `weighted_coverage_pct` / `mainline_coverage_pct` / `intraday_incomplete`；盘中调用强制 `partial` 且禁用量化分。
3. **📐 轮动证据日期一致性**
   - 指数/广度按最近已完成交易日锚定并剔除当日未完成 bar；资金流采集日不一致时写入 `conflicts`。
4. **🖼️ 轮动战报卡门禁**
   - 新增 `time_basis` / `coverage` / `data_status` / `confidence` / `sei_score` 必填；校验 5 日表日期序列、SEI 分项合计与 `sei_score`。
5. **🩺 中文 Windows 诊断修复**
   - 修复 MCP 握手/更新检查的 GBK 解码失败；doctor 在 Windows 按 ACL 口径报告状态目录权限。

---

## ⚡ v8.1.8 核心亮点

> v8.1.8 聚焦 **market-prediction（盘前推演）全链路**：盘前证据强制锚定 T-1、缺参不再给乐观默认值、低覆盖率与非法概率一律拒绝。

1. **🛑 盘前证据包禁止跨日拼接 (`get_preopen_context`)**
   - 新增证据锚点：情绪/天梯统一使用「最近已完成交易日」，当日未完成 bar 自动剔除；锚点无法核验时按缺失处理，不再回退为今天。
   - 信封输出 `requested_date` 与 `date_consistency`（indices / sentiment / ladder_summary / breadth），任一块日期不一致即不得参与精确计算。
2. **🧮 缺参不再输出「乐观结论」**
   - `assess_catalyst_exhaustion` 四项核心证据必填，缺任一 `N/A`，不再空调用返回「低透支 + 0.2 看涨加成」。
   - `calculate_auction_traffic_light` 四项必填，缺参 `N/A`；9:25 红灯绿卡此时必须输出「数据不足，放弃开仓」。
   - `calculate_opportunity_score` / `calculate_sentiment_opportunity_score` 强制 `coverage`，<70% 直接 `N/A`。
   - `calculate_bayesian_posterior` 拒绝非法三态先验，不再静默归一化。
3. **📐 空池与零值语义修正**
   - 盘前涨停/炸板/跌停池为空时返回 `unavailable`（`market_not_open`），不再以 `ok / 0 家 / 0%` 冒充真实情绪；0 触板时 `exact_break_rate` 与 `market_broad_status` 为 `None`，杜绝 0/0 推出「良性分歧」。
4. **🖼️ 盘前战报卡补齐门禁**
   - 新增 `time_basis` / `coverage` / `data_status` / `confidence` / `probabilities` 必填与自洽校验（概率合计、覆盖率↔数据状态、风险等级枚举），与收盘卡同等严格。

---

## ⚡ v8.1.6 核心亮点

> v8.1.6 聚焦 **daily-review（每日复盘）全链路审计**：堵住跨日拼接、补齐确定性口径、修好闭环门禁死代码，并把战报卡迁回现行报告结构。

1. **🛑 收盘证据包禁止跨日拼接 (`get_close_review_context`)**
   - 新增日期一致性门禁：`date_str` 与子块真实日期不一致或无法核验时按**缺失**处理，并写入 `missing` / `conflicts` / `date_consistency`；历史日期复盘不再把最新交易日的指数、广度与资金流拼进历史情绪与连板天梯。
2. **📐 指数窗口与派生确定性块补齐**
   - 指数窗口由 `count=2` 扩到 `25`，`atr14` / `ma5` / `ma20` 与真实 20 日高低恢复可用；`high_20d` / `low_20d` 显式披露实际窗口，不再冒名 20 日极值。
   - 指数每日行补 OHLC，新增 `index_candle_audit`（假阳线与日内回落幅度）与 `divergence_inputs`（撕裂指数全部入参）；修复 `index_latest_date` 与二八冲突检测读取生产端不存在字段的两个死分支。
3. **🧮 纯函数去除乐观默认值**
   - 新增 `calculate_sentiment_subscores`（情绪五项分唯一映射）与 `calculate_fake_positive_candle`（假阳线确定性判定，占昨收百分比）。
   - 撕裂指数三项入参、情绪总分的撕裂回灌参数、仓位预算的 `sentiment_total` / `market_regime` / `divergence_level` 全部改为必填，缺任一即 `N/A`；极端大面缺少流动性冻结证据时不再输出「安全区间」。
   - `calculate_ladder_health` 直接兼容 MCP 梯队形状；`calculate_capital_continuity` 披露量能饱和。
4. **🔒 台账、Artifact 与 Handoff 门禁修复**
   - `eval result` / `eval record-daily` 的 15:00 时段门禁由死代码修正为 `close_review`；新增 `--coverage` / `--coverage-band` / `--data-status` / `--as-of`，close_actual / daily_score Artifact 不再恒为 `degraded`（缺字段时以 `gate_inputs_missing` 区分）。
   - 触发器枚举补 `abandoned` / `stop_loss`；所有交接落盘强制交易日校验；daily 交接强制 `review_delta`；UI 事件路由与交易日历共用同一套阶段窗口。
5. **🖼️ 收盘复盘战报卡迁回现行结构**
   - daily 卡由已废弃的「产业链共振」模型改为现行八段结构，校验器复算情绪总分（分项合计 → 缩量封顶 → 撕裂扣分 → 撕裂封顶），「只展示撕裂提示而总分未扣分」会被直接拒绝。

---

## ⚡ v8.1.5 核心亮点

> v8.1.5 围绕 **数据质量硬门禁、概率/Brier 口径统一、双写失败可观测性及三层真实 MCP 诊断** 进行了全面加固，并将 WorkBuddy 专家包正式纳入 GitHub Release 自动化发布流。

1. **🛡️ 数据门禁、缓存防串日与口径补齐 (v8.1.5)**
   - 统一 `data_status` / `coverage_band` 门禁并在低覆盖下抑制精确概率；MCP 缓存 key 纳入交易日期防止跨日脏读；交易日历与时段门禁收紧越界/补录；修复 SEI 连续分档、生命周期别名映射、二八撕裂回灌与 Pivot 定义；`check_schema_parity.py` 升级为递归深度比对。
2. **📐 概率契约统一与证据链失败可见 (v8.1.5)**
   - 新增 `tools/probability_contract.py` 统一量纲/合计/容差；三分类 Brier 归一化到 `0-1`（`multiclass-brier-v2`）；Artifact 校验器支持 `$ref`/`$defs` 使个股 L1-L8 必填真正生效；新增 `tools/artifacts/mirror_status.py` 记录双写状态并提供 `--strict-artifacts`。
3. **🩺 三层真实 MCP 诊断与发布闭环 (v8.1.5)**
   - 新增 `scripts/mcp_registration.py`，`doctor.py` 真实探测配置/stdio 握手/会话缓存三层状态；修正 WorkBuddy Skill 真实目录 `~/.workbuddy/skills` 并新增 `docs/INSTALL_AND_TROUBLESHOOTING.md`；WorkBuddy 专家包正式集成至发布资产脚本与自动发布流。
4. **🤖 WorkBuddy 专家生态与 MCP 启动根治 (v8.1.4)**
   - **依赖包缺失与闪退根治**：打包流水线完整注入 `tools/`、`data/` 与 `scripts/`，彻底解决插件解压后因找不到 `tools` 导致的 `ModuleNotFoundError` 闪退；同时对外部依赖进行优雅降级保护，绝不闪退。
   - **路径占位符规范**：移除未展开的 `${pluginRoot}`，对齐平台直接相对路径标准 `["mcp/marketgraph-mcp/server.py"]`。
5. **🚀 四大证据包并发多线程抓取提速 (v8.1.4)**
   - 盘前推演、收盘复盘、5日板块轮动及个股诊断四大核心证据包全面引入 `ThreadPoolExecutor` 6 线程并行拉取，数据获取耗时从 3~5 秒大幅压缩至 **1 秒以内**。
6. **🛡️ 交易日历确定性工具与时间门禁 (v8.1.4)**
   - 新增 `scripts/trading_calendar.py`，法定休市日与周末强制校验，台账落盘拦截非法日期，根治大模型日期幻觉；全量测试套件保持全绿（实时数量以 CI 为准，避免文档计数漂移）。
7. **🩺 MCP 缓存安全治理与网络容灾自愈 (v8.1.4)**
   - 引入容量硬上限 `MAX_CACHE_ENTRIES = 1000` 与 LRU 淘汰机制；带随机抖动的指数退避重试（Jittered Backoff）与弹性断路器 Half-Open 试探自愈；`doctor.py` 支持 `--ping` 动态测速。
8. **🩺 全项目二次审计修复：乐观默认值 / 死分支 / 口径混用 (v8.1.3)**
   - **仓位与情绪**：修复 `calculate_tactical_position_budget` 极端亏钱效应扣减的死分支（升序判定导致仓位归零分支不可达）；`filter_intraday_impulse` 与 `calculate_sentiment_opportunity_score` 的关键入参改为必填，缺失即 `N/A`，杜绝无参调用返回「强势确认 / 高分」的假阳性。
   - **MCP 数据口径**：`ma120/250/500` 除数改用 `min(窗口, 有效根数)` 消除短历史偏差；个股与板块区间涨幅统一 `N-1` 段基准；6 处上下文信封 `data_date` 修正为真实字段并经 `normalize_date` 归一；商誉在净资产缺失/≤0 时返回 `None` 并附说明，资不抵债置高风险；篮子指数移除未复权回退。
   - **降级诚实性**：新增 `breadth_red_ratio` 修复「二八分化」死分支；`_make_context_envelope` 新增 `core_data_available`，个股诊断在核心数据全失时判 `unavailable` 而非被派生块掩盖为 `partial`；无年线证据时威科夫不再默认「牛市主升」。
   - **台账与更新器**：`record-daily` 换主线时清理未显式提供的旧主线状态与 SEI；`migrate` 计数覆盖全部补写字段；`version_key` 解析失败返回 `None` 哨兵（修复降级被误判为升级）；`save_cache` 补 `fsync`。
   - **测试诚实性**：修复一处 mock 注入生产端不存在字段导致的**测试假阳性**，并补齐信封可用性、广度解析、威科夫阶段、轮动权重、台账迁移等回归用例，全量 **312** 项单元测试全绿。
9. **🛡️ 实战风控与资金分配引擎 (v8.1.0)**
   - 将全市场情绪分、Market Regime、二八割裂度与大面率直接映射为**次日全局最大仓位上限与单票风控配额**，并在《次日实战候选作战池》上方强制显示仓位预算卡与现金安全垫底线。
   - 覆盖极端大面与流动性踩踏防爆雷（跌停封单金额 + 日内大面率）、板块成交容量门槛（`mega_mainline` 需份额 ≥4% **且** 绝对额达标）、资金跷跷板外溢矩阵、个股阶梯动态移动止盈，以及逆势加仓摊平一票否决。
10. **🔍 板块轮动逻辑审计修复 (v8.1.2)**
    - `assess_rotation_effectiveness` 移除乐观默认值——任一输入缺失即返回 `N/A`，杜绝漏传参时静默输出「主线聚焦 / 有效 / 低风险」的假阳性；`calculate_sector_cannibalization` 分类改为互斥有序并新增 `concentrated_mainline`，历史死分支 `broad_retreat` 恢复可达。
    - `validate_sector_capacity` 修复「份额或绝对额任一达标」的 OR 后门并支持成交额基准归一化；`calculate_rotation_state` 补齐 State 2「畏高切低」证据状态；`map_capital_seesaw_matrix` 显式区分「规则推演」与「已核验证据」。
    - 新增 `calculate_rotation_migration`（区分持续流入与单日爆量）与 `map_exhaustion_to_lifecycle`（SEI 与生命周期一致性校验）；`get_rotation_context` 补齐承诺的 `dominant_sectors_kline` 与 `coverage_audit` 字段；战术结论经 `eval_tracker.py record-daily / reconcile-tactics / report-tactics` 纳入评估台账，可被次日行情证伪。
11. **🔧 MCP 数据源排雷与多源口径显式化 (v8.1.1)**
    - 公司质量层恢复可用（`result` 显式判空、财务/解禁/资产负债三段独立容错、解禁查询降序修复漏报假阴性）；板块传参体系改为按 `total` 全量翻页聚合，`STATIC_SECTOR_MAP` 等 37 个映射逐一核验修正，无效传参回传全量可用板块清单。
    - 资金流三来源全部打 `sector_taxonomy` 口径标签，兜底源 `data_status` 显式降为 `partial` 并列 `unavailable_sources`；`get_sector_kline` 全链路失败显式 `source_unavailable`，杜绝盘后静默切口径导致结论不可复现。
12. **🔌 内置 21 个结构化数据与研究闭环 MCP 工具 (`marketgraph-mcp`)**
    - 零注册、免 Token；MCP 核心使用 Python 3.10+ 标准库实现，报告卡依赖 Pillow。
    - 直连腾讯证券与东方财富公开网络节点，涵盖 750 日 K 线、周线共振、当日分时、龙虎榜席位、行业资金流及等权篮子容灾；所有输出仍按 P3 公开网关证据记录，显著降低而不能宣称彻底消除幻觉风险。
13. **🔤 纯中文股票名秒级智能联想解析**
    - 无论输入数字代码（`301489`）、带前后缀代码（`sz301489`, `600519.SH`）还是**纯中文股票名称**（如“贵州茅台”、“中际旭创”），底层毫秒级自动解析标准化，彻底告别繁琐代码查找。
14. **🎯 四类股票生态分型 + 三档数据模式**
    - 自动识别情绪连板、机构趋势、红利价值、事件特型，分别使用不同模块权重；威科夫仅在适用时参与研判。
    - `full / reduced / event` 模式避免用 120 根 K 线一刀切次新与复牌股；降级模式只给条件情景，不给虚假精确分。
15. **💬 散户友好：首屏「30 秒大白话速览」与持仓场景分流**
    - **结论前置**：研报第一屏直截了当回答 3 句话——*“现在发生了什么 / 为什么这么看 / 什么情况说明判断错了（认赔止损点）”*，大白话决策一目了然。
    - **通俗比喻**：首次出现的威科夫技术黑话强制附带生活化比喻（如 Bias 偏离 ➡️ 像皮筋拉伸；ATR 波动率 ➡️ 股票单日心跳振幅；Spring 弹簧 ➡️ 假摔诱空坑），在八层量化证据纪律不减分毫的前提下，让小白也能轻松读懂。
16. **🧭 全流程 5 大 Skill 协同编排与程序化交接 (`stock-research-router`)**
    - 新增总控路由 Skill，自动协调 **盘前推演 ➡️ 盘中竞价 ➡️ 收盘复盘 ➡️ 5日轮动 ➡️ 穿透个股诊断** 的跨时段闭环。
    - 跨技能交接升级为程序化强校验的 `handoff_store.py` 与 Schema 资产，市场与板块结论无缝向下游继承，避免重复分析。
17. **📊 盘前 ↔ 盘后自校准评估台账 (Brier Loop)**
    - 盘前推演概率与收盘实际表现自动落盘至 `~/.stock-prompt/eval/predictions.jsonl`，滚动统计方向命中率、Brier Score（归一化 0–1，均匀基线 1/3）、主线 Top3 命中率与空间有效率；情绪五项分自动落盘并支持历史滚动 P 分位自校准。三态概率合计必须为 100（±0.05），非法分布直接拒绝而不静默归一化；Artifact 双写结果追加到 `artifact_mirror_status.jsonl`，`--strict-artifacts` 可让双写失败以非零退出码暴露。
18. **🛡️ 防漂移测试套件**
    - 自动化测试覆盖行情门槛、数据降级审计、Artifact/Schema 合规性、状态隔离、确定性计算、版本防漂移与断路器容灾机制；实时数量以 CI 为准，避免文档计数漂移。
19. **⚔️ 日内实战闭环与战术门禁**
    - `daily-review` 审计二八撕裂、假阳线和 10:00 分水岭脉冲，并输出次日候选作战池。
    - `market-prediction` 可按昨日触发器逐条核销 9:25 竞价结果；`reconcile_watchlist_triggers` 只接受可追溯观测证据。
    - `stock-analysis` 对退潮期和加速期后排跟风返回 `entry_allowed=false`、`position_cap=0`；Router 校验事件是否处于对应交易时段。

---

## 📂 项目结构（四个专业 Skill + 一个编排 Router）

```text
stock-prompt/
├── registry.json                     # 🌟 单一配置源：驱动 Skill、脚本、Schema 与 MCP 工具清单
├── plugin.json                       # 🔌 核心入口：Agent Plugins 1.0 标准插件清单 (兼容 Cursor/Copilot/Gemini)
├── data/                             # 📅 A 股交易日历（支持离线交易日窗口推算）
│   └── a_share_trading_calendar.json
│
├── mcp/                              # 🔌 A 股结构化公开数据 MCP 服务端（本地 stdio、免 Token、零外部依赖）
│   └── marketgraph-mcp/              # 腾讯/东财公开网关（server.py 入口 + marketgraph_mcp/ 核心模块）
│
├── .agents/skills/                    # 🤖 Agent 专用 5 大产品 Skill + 2 个仓库维护 Skill
│   ├── market-prediction/             # 🌅 技能 1：A股盘前研判 (08:30-09:25 / 09:25 竞价)
│   ├── daily-review/                  # 🌇 技能 2：A股每日复盘 (15:00 收盘后)
│   ├── sector-rotation/               # 🔄 技能 3：A股板块轮动 (近 5 日 / 周末)
│   ├── stock-analysis/                # 🔍 技能 4：A股个股分型诊断 (四类模型 + 条件化执行)
│   ├── stock-research-router/         # 🧭 技能 5：跨阶段编排与交接总控路由
│   ├── repo-prompt-audit/             # 🧪 内部维护：Prompt / 文档事实与层级审计（不随产品发布）
│   └── repo-pre-push/                 # 🧪 内部维护：最小检查集与测试可靠性（不随产品发布）
│       （产品技能含 SKILL.md + references/ 契约 + agents/ 元数据 + scripts/ 捆绑脚本）
│
├── prompts/                           # 📄 从 Skill 母本同步生成的跨平台 Markdown 提示词库
│   ├── market-prediction/             # 🌅 A股盘前研判 Prompt
│   ├── daily-review/                  # 🌇 A股每日复盘 Prompt
│   ├── sector-rotation/               # 🔄 A股板块轮动 Prompt
│   ├── stock-analysis/                # 🔍 A股个股诊断 Prompt
│   └── stock-research-router/         # 🧭 跨阶段编排与路由 Prompt
│
├── contracts/                         # 📐 公共研究契约与标准 Artifact Schema
│   ├── common-research-contract.md
│   └── artifacts/                     # 证据、盘前、竞价、收盘、轮动、个股等 8 类 Schema
│
├── docs/                              # 📖 产品路线、工具化实施与未来 UI 接口设计
│   ├── ROADMAP_CROSS_SKILL_PIPELINE.md
│   ├── AGENT_TOOLING_REFACTOR_PLAN.md
│   └── UI_MODEL_SEPARATION_DESIGN.md
│
├── tools/                             # 🧮 可测试的 Artifact 存储与确定性计算核心
│   ├── artifacts/
│   └── calculations/
│
├── scripts/                           # 🛠 自动化工具与维护套件
│   ├── generate_report_card.py        # 🎨 高清极简金融研报长图自动生成脚本 (支持 4 类研报)
│   ├── report_card/                   # 🎨 长图渲染分模块包 (common/validation/4类研报排版)
│   ├── eval_tracker.py                # 📊 盘前↔盘后评估台账 (Brier/校准/Top3命中率闭环)
│   ├── auction_capture.py             # 🕘 9:25 竞价抓取：阶梯重试、备用源与 ⚪ 归因
│   ├── weekly_digest.py               # 🗓 周度复盘摘要聚合 (评估/评分/主线/触发器一页 Markdown)
│   ├── handoff_store.py               # 🔗 Handoff 校验、原子写入、读取与清理工具
│   ├── thesis_store.py                # 🧠 个股长期逻辑、风险与复核触发器历史
│   ├── artifact_store.py              # 🧱 标准 Artifact 校验与不可变快照存储
│   ├── calculate.py                   # 🧮 市场/板块/个股/评估统一计算 CLI
│   ├── doctor.py                      # 🩺 版本、安装、MCP、日历与权限只读诊断
│   ├── check_schema_parity.py         # 🧪 Schema/运行时/正式示例防漂移
│   ├── project_registry.py            # 🧩 架构注册表加载与路径校验
│   ├── check_version_parity.py        # 🧪 项目/插件/MCP/发布标签版本一致性检查
│   ├── install_skills.py              # 🚀 一键安装/校验所有技能到 Gemini / Antigravity / Codex
│   ├── build_release_assets.py        # 📦 构建 Release 完整包 / Skills 直装包与 SHA256SUMS
│   ├── extract_release_notes.py       # 📝 从 CHANGELOG 提取指定版本段落
│   ├── sync_skill_contracts.py        # 🔁 公共研究契约同步及漂移检查
│   ├── sync_prompts.py                # 🔁 Skill → Prompt 同步及漂移检查
│   ├── update_manager.py              # 🔄 版本检查、安全更新与非打扰提醒
│   ├── update.bat                     # 🔄 Windows 自动更新脚本
│   ├── update.sh                      # 🔄 Linux/Mac 自动更新脚本
│   └── stock_prompt.py                # 🧰 统一命令入口 (artifact/calculate/handoff/eval/card/update)
│
├── tests/                             # ✅ 自动化测试与标准 Artifact fixtures
├── schemas/                           # 🧾 Handoff、台账、报告卡与 MCP 信封 JSON Schemas
│
├── .github/workflows/                 # ⚙️ CI 防漂移流水线 (push/PR) + 夜间 MCP 网关观测 + 自动发布
├── AGENTS.md                          # 🧭 Agent 时段感知路由与跨 Skill 闭环协议
├── CHANGELOG.md                       # 📝 项目全量更新日志
├── README.md                          # 📖 项目说明文档
└── version.json                       # 📌 版本号控制配置
```

---

## 🔌 MarketGraph MCP 21 个结构化公开数据与研究闭环工具

服务端基于标准 JSON-RPC 2.0 stdio 协议运行，内置 3 分钟盘中轻量缓存与历史数据 24 小时长缓存，内置请求频控与断路器熔断机制：

> 下表前 13 项为公开行情数据工具，随后 4 项为四大研究场景的标准化上下文证据包，最后 4 项为研究闭环工具，合计 **21 个**。

| 工具名称 | 核心能力与输出指标 | 典型适配场景 |
| :--- | :--- | :--- |
| `get_stock_quote` | 实时价格、PE(TTM)、PB、总/流通市值、换手率、五档盘口、纯中文名自动联想 | 任意时段实时估值与微观盘口 |
| `get_stock_kline` | 默认 750 日（3 年）前复权日 K 线，MA20/50/120/250/500、ATR14、Bias、周线共振（MA10/30、52周区间）、三层威科夫时空模型、量比分位；附 30 日精简 K 线（省 85% Token） | `stock-analysis` 数据模式裁定与中长期结构研判 |
| `get_stock_timeline` | 当日 240 分钟分时全景、分时均价线 (VWAP)、盘中放量脉冲时刻 Top 3、9:25 集合竞价成交与开盘涨跌幅 | `market-prediction` 竞价承接力 / 盘中异动分析 |
| `get_index_kline` | 核心指数（上证/深证/创业板/全指/沪深300）最近 N 日收盘与 OHLC、ATR14（盘前 Z_ATR 判档）、MA5/20/60 与 20 日高低点（默认 `count=21`，不足则 ATR/MA20 为 null 并标注实际窗口） | `market-prediction` 点位计算与相对强度基准 |
| `get_market_breadth` | 全市场上涨/平盘/下跌家数与红盘率（东财快照），历史日期以打板池与指数替代并明确标注精度 | `daily-review` 市场整体赚钱效应审计 |
| `get_market_sentiment`| 两市总成交额、涨跌停池数量、炸板池数量、全市场精确真实炸板率、最高连板高度；支持历史日期回补 | 情绪周期量能与短线极值判定 |
| `get_limit_up_ladder` | 今日或历史指定交易日连板天梯分布、各高度板代表龙头标的与所属行业 | 市场最高连板高度与短线情绪梯队拆解 |
| `get_sector_limit_quality` | 行业板块当日/历史触板结构：涨停+炸板清单、板块炸板率与封板质量 Q（触板<3家记 null）；hybk ≤4 字缩写前缀安全匹配，杜绝按全称匹配漏票；`sector` 仅接受东财行业板块（名称可带Ⅱ/Ⅲ后缀），无效传参报错附全量可用板块清单 | `daily-review` / `market-prediction` 板块封板质量 Q 与情绪退潮判定 |
| `get_sector_fund_flow`| 东财行业板块主力资金净流入 Top 榜、净流出 Top 榜、涨幅榜与领涨龙头；支持 2-10 日历史流向回补；响应携带 `sector_taxonomy` 口径标签，兜底源自动降为 partial 并显式 `history_unavailable` | `daily-review` / `sector-rotation` 主线资金追踪 |
| `get_sector_kline` | 行业指数日 K 序列（MA5/10/20/60、区间涨幅、高低点、成交额与量比）；支持 BK 代码或中文板块名，歧义名返回候选清单，全链路失败显式 `source_unavailable` 台账 | 板块中期强度、均线支撑与资金延续判定 |
| `get_basket_index` | 以腾讯前复权日 K 构造**等权篮子代理指数**（日度再平衡口径），披露成分覆盖度与失败清单 | 行业指数接口抖动时的合规代理序列对冲 |
| `get_longhubang_detail`| 全市场日度龙虎榜总览或个股前 5 大买卖席位穿透（自动识别机构专用、外资北向与游资营业部） | 资金合力属性、机构净买入与游资溢价研判 |
| `get_company_quality` | 核心财务指标（营收/净利同比、ROE、毛利率、负债率）、商誉占比、未来限售解禁日筛查；财务/解禁/资产负债三段独立容错，无记录显式说明而非整体不可用 | `stock-analysis` L8 公司基本面排雷与解禁雷达 |
| `get_preopen_context` | 盘前标准化上下文证据包：聚合核心指数最近已完成交易日收盘/涨跌/ATR14/均线点位、两市量能与炸板率、连板梯队摘要与市场广度红盘率；新增 `volume.ratio_5d`（T-1 两市成交额 / 前 5 日均量）；情绪/天梯强制锚定 T-1 并输出 `requested_date` / `date_consistency`（统一标准化信封） | `market-prediction` 盘前全景推演 |
| `get_close_review_context` | 收盘标准化上下文证据包：聚合收盘核心指数表现、全市场量能与真实炸板率、红盘率分布、主力资金流入前列板块及领涨板块封板质量（带缺失审计）；派生块含假阳线审计、撕裂入参与 `sentiment_raw_inputs`（情绪五项分原始指标，`volume_dev`/`promotion` 确定性推导） | `daily-review` 收盘事实复盘 |
| `get_rotation_context` | 5 日轮动标准化上下文证据包：聚合近 N 个交易日板块主力资金连续迁移矩阵、核心指数走势基准、全市场情绪序列，以及 SEI 六项输入（缩量创新高/低位扩散由主线板块 K 线与全市场快照推导）与四层判定输入区块（`timeframe_inputs` / `rotation_effectiveness_inputs` / `leader_core_inputs` / `migration_rankings` / `rotation_state_inputs`；无公开源项显式 `unavailable`）；东财限流时同花顺原生 K 线兜底并按日缓存同口径资金流快照补齐历史 | `sector-rotation` 资金迁移与主线研判 |
| `get_stock_diagnostic_context` | 个股分型诊断证据包：聚合行情、财务、分时、席位与双基准，并预计算 `full / reduced / event` 数据模式、生态模型、威科夫适用性和持仓场景 | `stock-analysis` 八层诊断 |
| `save_artifact` | 校验并不可变保存标准研究 Artifact；同一 `snapshot_id` 不允许覆盖 | 跨 Skill 交接与证据留痕 |
| `load_artifact` | 按 `snapshot_id` 精确读取，或按类型、交易日、标的读取最新标准 Artifact | 继承前序 Regime 与主线结论 |
| `evaluate_prediction` | 将 prediction / auction Artifact 与同交易日 close_actual Artifact 对齐，计算 Brier、方向命中、板块 Top3 命中与点位触碰 | 盘前 ↔ 盘后自校准闭环 |
| `render_report` | 把标准 Artifact 渲染为可分享 Markdown，或把完整 `report_data` 渲染为金融研报风 PNG 长图（需 Pillow） | 战报卡片与研报输出 |

---

## 🚧 数据边界（公开网关覆盖盲区）

本项目的判定原则是「能核验才给」：拿不到的数据一律显式标 `null` / `N/A` 并写入 `unavailable_reasons`，
**绝不估算、补零或用相近口径替代**。下列指标在公开网关（腾讯 / 东方财富 / 同花顺）缺乏稳定批量接口，
或需多源组合推导且上游限流时不可得，属于已知数据边界——报告会如实标注缺失，请不要误判为 bug：

| 指标 | 影响的结论 | 现状与替代口径 |
|---|---|---|
| **昨涨停溢价**（昨日涨停股今日平均涨幅） | 情绪五项分中的 `limit_score`（20%） | **最近交易日可由昨日涨停池批量行情推导**（平均涨幅相对市场基准超额，`provenance.premium` 记录样本数与 `basis`）；历史回溯日或批量行情不可得时保持 `null` 并披露原因。缺失时按可得权重归一化，覆盖率不足 70% 则情绪总分 `N/A` |
| **大面家数**（日内最高 ≥5% 且收盘 ≤-3%） | `calculate_extreme_loss_effect` 的 `big_face_count` | 可由全市场快照 `fetch_full_market_snapshot` 推导（需全市场分时高点与收盘涨幅分布）；东财全市场个股列表限流/不可达时保持 `null`，该分支不参与判定并披露「大面率未计入」 |
| **缩量创新高天数 / 低位扩散占比** | 主线衰竭指数 SEI 的 `new_high_shrink_days` / `low_position_spillover` | `new_high_shrink_days` 可由主线板块 K 线逐日 OHLCV 推导，`low_position_spillover` 可由全市场快照推导；任一项源不可用时按实际缺口列入 `unavailable`，`sei_computable=false` 时只输出「可推导子项得分/100」 |
| **龙虎榜席位身份** | 席位归类 | 只做公开席位归类，不猜游资马甲；机构专用席位可识别，营业部归属不推断 |

> 板块当日成交额已接入（东财板块列表 `f6` / 同花顺买卖合计），`sector_turnover_share` 在拿到主线板块成交额与当日两市成交额后即不再列为缺失；上游不返回时仍按缺失处理，不得用净流入额或 5 日均额替代（后者属跨口径）。
>
> 这些边界会随上游网关变化：若某项后续可获取，`unavailable` 会自动从结果里消失；反之若全市场快照等新增来源被限流，对应字段会回到 `null` 并披露原因。

---

## 🎨 自动生成超高清研报长图 (战报卡片引擎)

项目内置了全自动 Python 研报长图生成器 (`scripts/generate_report_card.py`)，支持将四大核心场景的全量量化数据一键渲染为极简金融研报风长图（支持浅色/深色主题）：

```bash
# 1. 个股完整诊断与威科夫结构研报长图 (输入任意个股使用)
python scripts/generate_report_card.py --demo --type stock

# 2. 每日收盘强势板块与产业链复盘长图 (15:00 收盘后使用)
python scripts/generate_report_card.py --demo --type daily

# 3. 5 日板块轮动与主线节奏复盘长图 (周五/周末/月末使用)
python scripts/generate_report_card.py --demo --type rotation

# 4. 盘前全景量化推演战报长图 (08:30-09:25 使用)
python scripts/generate_report_card.py --demo --type prediction

# 5. 深色科技风卡片 (末尾加上 --theme dark)
python scripts/generate_report_card.py --demo --type stock --theme dark
```

> Linux/macOS 环境请将 `python` 替换为 `python3`。正式报告通过 `--json` 传入完整数据（各技能内置已通过校验的最小示例 `references/report-card-example.json`，可直接复制修改）；未指定 `--output` 时输出文件名自动带日期，不会覆盖历史战报。

---

## 🌐 跨平台多场景使用指南

> **先看能力分层**：本项目的数据可靠性取决于宿主能否运行本地 MCP 服务。
> - **完整模式**（推荐）：Antigravity、Gemini CLI、Claude Code、Cursor 等**本地 Agent 宿主**——注册 `marketgraph-data` MCP 后获得 21 个结构化工具（17 个公开数据/上下文工具，以及 Artifact 保存、读取、评估、渲染 4 个研究闭环工具），联网搜索仅在 MCP 覆盖外字段（隔夜外盘、宏观汇率等）作补充。
> - **降级模式**：Dify/Coze 工作流平台、ChatGPT GPTs、网页版 LLM——**无法运行本地 stdio MCP**，只能绑定联网搜索插件获取行情（公共契约 P4 线索），数据缺失时按各 Skill 降级规则输出 N/A，不伪造。
> 两种模式下 Skill 的分析纪律完全相同，差别在数据结构化程度、可追溯性和覆盖率。

### 方式一：在 Antigravity / Agent 客户端中使用（⭐️⭐️⭐️⭐️⭐️ 最推荐）
如果你使用 **Antigravity** 或支持标准 Agent Skill 的 IDE：

> 「零配置」仅指 Skill 规则可被宿主自动读取；要解锁 21 个结构化数据工具，仍需完成本地依赖与 MCP 注册，并用 `python3 scripts/doctor.py` 验证配置 / 进程 / 会话三层状态。完整步骤见 [真实安装与排障指南](docs/INSTALL_AND_TROUBLESHOOTING.md)。

1. **直接 Clone / 打开本仓库** 作为工作区。
2. **日常口语化自然提问**，Agent 会自动识别时段与意图并唤醒对应专业技能：
   - 🌅 **盘前（08:30 - 09:25）**：
     - 🗣 *“做一份今天的盘前全景预测”*
     - 🗣 *“明天大盘怎么走？早盘看多还是看空？”*
     - 🗣 *“9:25 集合竞价怎么看？今天开盘强不强？”*
   - 🌇 **收盘后（15:00 - 21:00）**：
     - 🗣 *“帮我深度复盘今天的强势板块与产业链共振”*
     - 🗣 *“今天大盘怎么看？为什么突然大跌/大涨？”*
     - 🗣 *“今天主力资金净流入哪个行业？龙虎榜机构买了什么？”*
   - 🔄 **周五 / 周末 / 月末**：
     - 🗣 *“帮我分析近 5 个交易日的板块轮动和主线节奏”*
     - 🗣 *“最近哪几个板块在轮动？高位题材还能追吗？”*
   - 🔍 **任意时段（个股诊断）**：
     - 🗣 *“诊断 300308”* / *“中际旭创现在能买吗？”*
     - 🗣 *“301489 被套了怎么办，成本 xxx 怎么解套？”*
     - 🗣 *“帮我看下贵州茅台，财务有没有暴雷风险？”*
     - *(若会话中已有当日盘前/复盘报告，市场与板块结论将作为 L1/L2 证据自动继承)*
   - 🧭 **跨阶段连续研究**：
     - 🗣 *“按完整流程帮我研究一下这个票”* ➡️ 自动激活 `stock-research-router`

Agent 客户端会自动读取根目录 [AGENTS.md](AGENTS.md)，按交易时段路由到对应技能并执行跨 Skill 闭环协议。

---

### 方式二：在 Cursor / Windsurf / Workbuddy / Claude Code / Gemini CLI 等 AI 开发工具中使用
如果你使用 **Cursor**、**Windsurf**、**Workbuddy**、**Claude Code** 或 **Gemini CLI**：
- **项目级集成**：直接 Clone 本项目作为 Workspace，编辑器会自动索引 `.agents/` 目录中的技能、规则与 `plugin.json`（Agent Plugins 1.0 标准，含 `mcpServers` 声明，Cursor / VS Code Copilot / Gemini CLI / Claude Code 可直接识别）。
- **注册 MCP 网关（解锁完整模式的关键一步）**：将 `mcp/marketgraph-mcp/server.py` 注册为本地 stdio MCP 服务（Cursor 的 `mcp.json`、WorkBuddy 的 `~/.workbuddy/mcp.json`、Claude Code 的 `claude mcp add`、Gemini CLI 的 `settings.json` 均可），配置片段与自测命令见 [mcp/marketgraph-mcp/README.md](mcp/marketgraph-mcp/README.md)。宿主配置里必须用**绝对路径**，`plugin.json` 的相对路径不能直接照抄；WorkBuddy 自定义 MCP 还需在连接器管理中信任并**重启应用**才会生效。三套路径差异与排障见 [真实安装与排障指南](docs/INSTALL_AND_TROUBLESHOOTING.md)。未注册时 Skill 仍可运行，但行情数据退回联网搜索降级模式。
- **自定义提示词库**：在 Prompt 管理面板中新增自定义提示词，将 `prompts/` 对应目录下的 `.md` 主文件全文粘贴保存即可。Prompt 由对应 `SKILL.md` 自动生成，请勿单独维护两份规则。

---

### 方式三：在 Dify / Coze / FastGPT 等 Agent 工作流平台构建 Bots
如果你想把这些提示词搭建成飞书/钉钉/微信群里的**自动化复盘机器人**：
1. **System Prompt**：新建 Bot/Workflow 节点，将 `prompts/` 目录或 `SKILL.md` 中主 Prompt 文件的文本粘贴到 **系统提示词 (System Prompt)** 中。
2. **工具集成**：为 Bot 绑定**联网搜索插件**（如 Tavily, Serper 或财经资讯 API），让 Bot 具备获取当日实时行情数据的能力。

> ⚠️ **能力边界**：这类平台无法运行本地 stdio MCP 服务，因此只能工作在**降级模式**——行情数据依赖联网搜索（P4 线索），也无法直接使用本地 Artifact 闭环工具。Skill 的防幻觉规则会要求数据不足时明确输出 N/A，但评分覆盖率和结论置信度会显著低于本地宿主。若 Bot 只需“大盘情绪 + 板块轮动”级别的粗粒度结论，降级模式可用；个股八层诊断建议在本地宿主中运行。

---

### 方式四：在 ChatGPT Custom GPTs / Claude Projects 中使用
- **ChatGPT Custom GPTs**：在 ChatGPT 中“Create a GPT”，将 Prompt 粘贴至 **Instructions**，并确保勾选 **Web Browsing (联网功能)**。
- **Claude Projects**：在 Claude 中新建 Project，将 Prompt 写入 **Project Instructions**。

> ⚠️ **能力边界**：同方式三，网页端无法运行本地 MCP，属**降级模式**（仅联网搜索）。注意区分：**Claude Projects（网页版）≠ Claude Code（CLI）**——Claude Code 可注册本地 `marketgraph-data` MCP 获得完整模式，见方式二。

---

### 方式五：在网页版 LLM (ChatGPT / DeepSeek / Kimi / Gemini) 中使用
如果在 Web 页面直接对话：
1. **盘前（8:30 - 9:25）**：打开 `prompts/market-prediction/A股盘前全景研判与概率推演.md`
2. **盘后复盘**：打开 `prompts/daily-review/A股每日主线与产业链共振复盘.md`
3. **中期节奏分析**：打开 `prompts/sector-rotation/A股近5日板块轮动与节奏复盘.md`
4. **个股完整诊断**：打开 `prompts/stock-analysis/A股个股完整诊断与威科夫结构研判.md`
5. **全流程总控**：打开 `prompts/stock-research-router/A股全流程研究总控路由.md`
6. 复制完整 Markdown 内容粘贴给大模型。如果模型没有联网功能，请手动附上当天行情数据。
7. **此方式属降级模式**（无 MCP 结构化数据工具）；数据缺失时报告会按防幻觉规则输出 `N/A` 与待补清单，属预期行为而非故障。

---

## 🧠 核心分析逻辑与防幻觉机制

1. **严谨的数据覆盖率与防幻觉**：所有提示词均设有 `Data Coverage` 和缺失值规则；关键覆盖率不足时只输出条件情景，不用中性值、0分或示例行情伪造精确结论。
2. **贝叶斯先验与机会函数双解耦**：大盘四维立体空间点位（ATR波动率 + 筹码POC + 期权对冲墙）界定安全边际，机会评分 (Opportunity Score) 解耦方向与盈亏比。
3. **多维闭环自检**：盘前预测与收盘实际统一落盘评估台账，滚动追踪 Brier Score、校准度 (Calibration)、锐度 (Sharpness) 与主线/点位命中率（用法见下方「盘前 ↔ 盘后评估闭环」一节）。
4. **跨 Skill 交接与穿透**：每份报告末尾输出标准化交接摘要 JSON，市场与板块结论可被后续技能直接继承；复盘标的支持 `诊断 <代码>` 一键穿透至个股八层诊断。
5. **个股三档数据模式**：120日复权OHLCV及宽基/行业基准齐全时使用 `full`；20–119日或基准不全使用 `reduced`；次新、复牌和突发事件使用 `event`。后两者保留可核验事实与条件情景，但不输出跨模型综合分或伪精确的长周期结论。

---

## 🔁 盘前 ↔ 盘后评估闭环 (Evaluation Loop)

盘前预测与收盘实际统一落盘到评估台账，盘前基准与 9:25 竞价后验分阶段评价。预测采用追加式不可变修订；已有收盘结果后禁止补写预测，避免事后信息污染回测：

```bash
# 盘前 8:30-9:25：落盘当日预测（三态概率 / 机会分 / 主线 Top3 / R1 / S1）
python scripts/eval_tracker.py record --date 2026-09-07 --market-phase preopen --regime S3 \
    --p-up 55 --p-side 30 --p-down 15 --opportunity 78 \
    --top-sector 半导体 --top-sectors 半导体,PCB,低空经济 --r1 3850 --s1 3800

# 收盘 15:00 后：落盘当日实际（daily-review 复盘完成后执行）
python scripts/eval_tracker.py result --date 2026-09-07 --z-atr 0.62 \
    --top-sectors 半导体,农业,化工 --close 3842 --high 3855 --low 3805

# 任意时点：输出 20 日滚动评估（Brier / 方向命中 / 校准 / 主线 Top1与Top3 / 点位有效率）
python scripts/eval_tracker.py report --market-phase preopen
```

> Linux/macOS 环境请将 `python` 替换为 `python3`。台账固定写入 `~/.stock-prompt/eval/predictions.jsonl`（不随工作目录漂移；旧 `./eval/` 台账首次运行自动迁移，`--ledger` 参数与 `STOCK_PROMPT_LEDGER` 环境变量可覆盖）。收盘复盘后另可执行 `record-daily` 将情绪五项分落盘至同目录 `daily_scores.jsonl`，`report-daily` 输出固定阈值的历史分位落位（阈值自校准依据）。`market-prediction` 与 `daily-review` 的 SKILL.md 已内置对应步骤。

## 🧠 连续复盘与个股长期记忆

每次报告优先回答“较上次变了什么、此前假设是否确认、什么证据改变了结论、下一次看什么”。短期跨 Skill 状态写入 Handoff；同日多只股票按代码隔离：

```bash
python scripts/handoff_store.py latest --report-type stock --subject 300308
```

跨越多个交易日持续跟踪同一只股票时，使用 Thesis Ledger 保存核心逻辑、催化、风险、复核触发器和历史版本：

```bash
python scripts/thesis_store.py get --stock-code 300308
python scripts/thesis_store.py write --input thesis.json
```

Thesis 默认拒绝保存仓位、成本和账户字段；确有需要时必须由用户明确授权并显式使用 `--allow-sensitive`。本地状态目录和文件分别收紧为仅当前用户可访问。

---

## 🚀 首次安装与一键更新

五份跨平台产品 Prompt 以 `.agents/skills/*/SKILL.md` 为唯一母本；修改前先遵循 `.agents/skills/repo-prompt-audit/SKILL.md`，提交前按 `.agents/skills/repo-pre-push/SKILL.md` 选择最小检查集。修改 Skill 后运行：

```bash
python3 scripts/sync_skill_contracts.py
python3 scripts/sync_prompts.py
python3 scripts/check_prompt_contract.py
python3 scripts/sync_skill_contracts.py --check
python3 scripts/sync_prompts.py --check
```

本仓库内置完整的**独立分发与更新机制**，支持 Agent Skill 的宿主无需手动拷贝技能文件（网页版 / GPTs 等仍按上文方式三至五粘贴 Prompt）。

**环境准备**（首次安装必做；报告长图依赖 Pillow，其余功能只用标准库）：

```bash
python3 -m pip install -r requirements.txt
```

**首次安装**（默认同步到 Gemini、Antigravity、Codex 与 WorkBuddy；manifest 只清理本项目曾管理的旧文件）：

```bash
python3 scripts/install_skills.py

# 只安装到指定平台（WorkBuddy 桌面端写入 ~/.workbuddy/skills）
python3 scripts/install_skills.py --target workbuddy
python3 scripts/install_skills.py --target codex

# 先查看将新增、更新或删除哪些项目管理文件
python3 scripts/install_skills.py --dry-run
```

> 安装 Skill 不等于数据链路就绪：MCP 注册、信任与重启、各宿主目录路径、三套入口写法差异和排障对照表统一见 [真实安装与排障指南](docs/INSTALL_AND_TROUBLESHOOTING.md)。

**日常更新**采用“每日最多一次静默检查 + 用户确认后更新”。支持 Git 仓库和 GitHub Release ZIP 两类安装来源：

```bash
# 只检查，不修改文件（结果默认缓存 24 小时）
python scripts/stock_prompt.py update check

# 查看仓库、安装来源与缓存状态
python scripts/stock_prompt.py update status

# 明确确认后更新；自动识别 Git 或 ZIP 来源
python scripts/stock_prompt.py update apply --yes
```

`update.sh` 与 `update.bat` 继续作为兼容入口。Git 来源只允许 fast-forward，检测到本地修改会停止；ZIP 来源下载 Release 资产并核验 `SHA256SUMS`，覆盖前自动备份。安装器 Manifest v2 记录版本、仓库、通道、来源类型和 Git 提交，只处理本项目管理的文件。

每个 Skill 可调用 `python scripts/update_manager.py reminder --quiet` 进行非阻断提醒：24 小时内最多联网一次，无新版本或检查失败时保持静默；发现新版本时只在报告末尾提示，不会未经确认自动更新。

每次 GitHub Release 自动发布完整项目包、Skills 直装包、WorkBuddy 专家包和 SHA-256 校验文件（`SHA256SUMS` 覆盖全部三个 zip）：

```text
stock-prompt-vX.Y.Z.zip
stock-prompt-skills-vX.Y.Z.zip
stock-prompt-workbuddy-expert-vX.Y.Z.zip
SHA256SUMS
```

安装成功后会自动打印 **30 秒快速上手速查表**，并对 MarketGraph MCP 做配置层检测——未注册时给出配置片段与自测命令（手动配置见 [mcp/marketgraph-mcp/README.md](mcp/marketgraph-mcp/README.md)）。**配置存在不代表服务可用**：宿主可能因路径错误、信任失效或未重启而根本没加载工具，需用下面的诊断确认。

任何时候都可以运行只读诊断，查看版本一致性、各宿主安装版本、Skill 数量、MCP 三层状态、交易日历覆盖和状态目录权限：

```bash
python3 scripts/doctor.py               # 配置 / 真实进程握手 / 会话工具缓存三层；MCP 不可用返回非零
python3 scripts/doctor.py --json        # 机器可读结构（state / handshake / session / recommendations）
python3 scripts/doctor.py --no-probe    # 只做配置静态检查，跳过握手
python3 scripts/doctor.py --ignore-mcp  # 纯联网搜索降级模式：不因 MCP 状态返回非零
```

诊断会真实启动一次 MCP 进程完成 `initialize` + `tools/list` 握手（只读，不取行情），输出「可用 / 需重启宿主 / 配置或进程异常 / 未注册」并给出处理建议；排障对照表见 [真实安装与排障指南](docs/INSTALL_AND_TROUBLESHOOTING.md)。

也可以使用统一命令入口直达常用工具（参数原样转发）：

```bash
python scripts/stock_prompt.py handoff latest --within-trading-days 3
python scripts/stock_prompt.py artifact list --type prediction
python scripts/stock_prompt.py calculate calculate_atr_state --json '{"close": 101, "previous_close": 100, "atr14": 2}'
python scripts/stock_prompt.py thesis get --stock-code 300308
python scripts/stock_prompt.py eval report
python scripts/stock_prompt.py doctor
python scripts/stock_prompt.py update check
```

---

## 🗺️ 未来演进路线 (Roadmap)

项目正持续从“独立的单点技能”演进为“全天候跨 Skill 交易闭环协同流水线”：
- **已落地**：公共契约交接摘要、标准 Artifact Schema 与不可变快照、市场/板块/个股/评估确定性计算、板块→个股穿透、盘前↔盘后评估闭环、可执行事件路由与 21 个结构化 MCP 工具。
- 产品路线见[跨 Skill 交易闭环计划](docs/ROADMAP_CROSS_SKILL_PIPELINE.md)，工程实施边界见[Agent 工具化与 Skill 解耦计划](docs/AGENT_TOOLING_REFACTOR_PLAN.md)，未来交互接口见[UI 与模型职责分离设计](docs/UI_MODEL_SEPARATION_DESIGN.md)。

---

## 🤝 贡献与反馈

欢迎提交 PR 或 Issue 共同完善 A 股 AI 策略提示词库！

- 修改 `SKILL.md` 或公共契约后，请先运行 `python3 scripts/sync_prompts.py` 与 `python3 scripts/sync_skill_contracts.py` 再提交；仓库纪律详见 [AGENTS.md](AGENTS.md)。
- PR 会自动触发 CI：运行全部单元测试（本地可用 `python3 -m unittest discover -s tests`）与版本、Schema、契约、Prompt、捆绑脚本防漂移检查。另设夜间 MCP 公开网关观测流水线（非阻断），跟踪真实网关链路可用性。
- 当前版本受 `version.json` 控制，每次更新记录见 [CHANGELOG.md](CHANGELOG.md)。
