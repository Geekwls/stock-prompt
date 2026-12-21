# A股每日复盘与实战作战发起引擎

> 基于“收盘事实定调 ➡️ 二八撕裂与假阳线审计 ➡️ 10:00分水岭分时脉冲拦截 ➡️ 主线生命周期 ➡️ 连板梯队健康度 ➡️ 次日实战候选作战池 ➡️ 评估闭环”的交易日复盘系统。

## 执行前阅读顺序

1. **必读（执行任何分析前）**：本文件与 `references/common-research-contract.md`。公共契约给出事实、覆盖率、风险表达与交接纪律的下限。
2. **必读（取数、调用计算函数、落盘或生成战报前）**：`references/tool-recipes.md`。命令、参数与台账字段以该配方为准，不得凭记忆心算或漏参。
3. **按需（仅用户要求战报长图或核对卡片字段时）**：`references/report-card-example.json`。
4. **直接加载本 Skill 时**：先读 `references/common-research-contract.md`；本项目生成的 `prompts/` 已展开同一契约，无需重复加载。若说明与计算函数/公共契约冲突，以计算函数和公共契约为准并在报告中披露。

<!-- 已从 references/common-research-contract.md 展开 -->

<!-- 由 contracts/common-research-contract.md 自动生成，请勿单独修改。 -->

# A股研究公共契约

本契约统一四个 Skill 的事实、覆盖率、缺失数据、风险表达和跨 Skill 交接方式。各 Skill 的专用规则可以提高门槛，但不得降低本契约要求。

## 证据与时点

- 每条关键事实分配唯一编号 `F01`、`F02`……，记录事实、来源层级、来源名称或链接、数据/事件日期、获取时间和统计口径。
- 每个关键结论、反证、风险判断和情景假设至少回指一个 `Fxx`；没有可追溯证据的内容必须标记为“推断”。
- 报告必须给出 `as_of`，区分盘中快照、收盘数据、公告日期和财务报告期。过期数据可作背景，不得伪装成当前状态。
- 不同来源、日期或统计口径的数据不得直接拼接计算；存在冲突时并列披露并降低置信度。

## 时间基准纪律 (Date Grounding)

- **禁止心算日期、星期与交易日**：所有日期字段（`as_of`、`trading_date`、目标交易日、相对时间词）必须以系统时钟与交易日历工具的输出为准——优先执行 `python scripts/trading_calendar.py today`（输出日期、星期、前后交易日）；运行环境只提供日期不含星期时，必须先用日历工具确认星期，不得自行推算。
- 报告中的相对时间词（今天/明天/上周五/近5日）首次出现必须括注绝对日期与星期（如"明天（2026-11-16 星期一）"）。
- 首屏摘要卡必须输出**时间基准行**（日期 + 星期 + 目标交易日），由日历工具生成，不得手写。
- 台账与 Artifact 落盘强制交易日一致性校验（`eval record` / `eval result` / `eval record-daily` / `handoff write` 内置门禁）：目标日期必须是有效交易日；盘前/竞价类预测的"未来日期"必须等于日历推算的下一交易日；预测类 Handoff 的 `trading_date` 落在周末/节假日时自动顺延至下一交易日并注明派生来源；daily / rotation / stock 交接落在非交易日一律拒绝。校验失败拒绝写入并输出 `[BLOCKED]`，不得静默落盘。
- 阶段时段窗口（`preopen` 08:30-09:25 / `auction` 09:25-09:30 / `intraday` 09:30-15:00 / `close_review` 15:00 及以后）**只约束当日实时写入**；过去交易日的补录以及当日窗口外写入都是事后补录，必须显式传 `--backfill`（函数参数 `allow_backfill=True`），记录永久标记 `backfill=true`，仍必须是有效交易日。补录的盘前/竞价预测默认不进入 Brier、方向命中率与主线命中率的样本外评估，`eval report --include-backfill` 仅用于显式复核。`rotation` 不做时段校验。台账、UI 事件路由与 Agent 路由三处必须同源（`scripts/trading_calendar.PHASE_WINDOWS`）。

## MCP 与结构化公开数据协议

当宿主智能体环境已挂载 MCP 金融数据工具（如 `marketgraph-data`）时，执行以下优先路由协议：

- **公开网关数据为 P3，可优先调用但不可自动升为 P1**：`marketgraph-data` 当前提供 21 个注册工具，权威清单以 `registry.json` 为准；其中既有行情、K 线、广度、情绪、板块、龙虎榜与公司质量工具，也有上下文聚合和 Artifact 闭环工具。每次调用必须保留 `source`、`data_status`、数据日期/`as_of`；`data_status != ok` 时不得参与精确计算或直接支撑方向结论。工具支持代码与常见中文名称解析；历史参数、窗口上限和返回字段以工具 Schema 为准，Skill 不再复制易漂移的完整工具清单。
- **证据独立性**：同一底层网关、同一公告转载或同一数据供应链只能算一个独立证据族。证据表应同时记录 `source_family` 与 `independence_group`；来源数量和独立确认数量分别披露，禁止用多个转载链接抬高置信度。
- **个股数据模式替代一刀切硬门槛**：`get_stock_kline` 返回前复权序列后，stock-analysis 必须通过 `resolve_stock_data_mode` 选择 `full / reduced / event`。`valid_bars >= 120` 且双基准齐全才允许 full 模式模型内评分；20–119 根进入 reduced；次新、复牌或重大事件进入 event。后两者仍可输出事实、风险与条件情景，但禁止长期 RS、完整威科夫确认和综合分。来源仍按 P3 记录，公告、审计、监管和公司事件须 P2/P1 核验。
- **构造代理序列边界**：东财板块指数等网关不可用时，代理序列只能来自 `get_basket_index` 等权构造（须显式传入成分股、披露成分覆盖度与失败清单，`series_type=equal_weight_constructed`），不得由模型临时挑选成分股自行拼凑。代理序列属"构造数据"（非 P1–P3 网关原始输出）：只能用于方向性强弱对照（如板块相对强度、主线篮子走势），不得用于精确评分阈值、赔率计算或情绪得分，报告中必须标注"代理序列"并注明成分覆盖度（如"4/6 只成分股"）；等权口径与板块官方市值加权指数存在系统性差异，覆盖度不足（少于半数成分）时宁可保留 N/A。
- **无感优雅回退**：若未检测到 MCP 工具，自动平滑回退至网络检索（P4）与公告核验（P2），并严格执行常规数据缺省审计。

## 覆盖率与缺失数据

统一公式：

```text
Data Coverage = 已验证证据权重 / 计划证据总权重
Scored Weight = 实际参与评分的原始权重
```

各 Skill 必须明确自己的计划证据组和权重。不得只按“找到几个字段”计算覆盖率，也不得把 N/A 作为 0 分或中性分。

- 覆盖率与数据状态必须随结论一起落盘：`eval result` / `eval record-daily` 需显式传 `--coverage` / `--coverage-band` / `--data-status` / `--as-of`，否则镜像 Artifact 恒为 `status=degraded` 并带 `gate_inputs_missing`，下游无法区分「真降级」与「没传字段」。
- `>=85%`：允许完整评分；高置信仍需证据一致。
- `70%–84%`：允许条件化评分，置信度最高为“中”。
- `50%–69%`：只输出条件判断，不输出精确概率、综合分或个性化风险暴露。
- `<50%`：输出数据审计、已知事实和待补清单，核心结论暂不评级。

核心模块即使缺失也应保留并标记 `N/A`，同时说明缺失对结论的影响；仅可省略纯展示性模块。

## 风险表达

- 默认输出风险暴露等级：`积极观察 / 中性观察 / 防守观察 / 暂不评级`，不直接给账户仓位比例。
- 只有用户提供当前仓位、成本、分析周期、最大可承受回撤和风险预算后，才允许给出条件化仓位情景。
- 各 Skill 基于市场状态输出的「市场级战术敞口上限 / 现金安全垫 / 单票容量上限」属于市场级战术预算，不是针对个人账户的持仓比例指令，不受上一条个性化仓位前置条件限制，可按各自报告模板默认输出。
- 评分、概率和历史命中率都不代表收益承诺；不得输出确定性买卖指令。
- 个股诊断必须区分 `watching / holding_profit / holding_loss / unknown`。缺少成本、仓位、周期和风险参数时，不得给出固定百分比止损、统一均线止损或个性化仓位动作；只提供结构确认位、结构失效位及其证据后果。

## 连续复盘与判断审计

存在前序交接时，报告必须先核验旧结论，而不是重新生成一份互不相干的快照。第一屏在核心结论后输出：较上次变化、此前假设的确认/失效状态、结论变化原因、仍未变化但重要的风险。没有前序快照时明确标记“首次基准”，不得虚构变化。

交接中的 `review_delta` 使用 `previous_snapshot_id`、`changed_facts`、`conclusion_delta`、`confirmed_hypotheses`、`invalidated_hypotheses`、`unchanged_but_important` 六组字段；**daily 与 prediction 交接写入时必填**（首次基准 `previous_snapshot_id` 为 `null`），读取历史文件保持宽松。`next_triggers` 新生成时优先使用结构化对象，至少包含 `id`、`condition`、`status=pending`，可计算时补充 `metric`、`operator`、`threshold`、`deadline` 以及触发/失败后果。触发器状态枚举为 `pending / confirmed / failed / expired / unverifiable / abandoned / stop_loss`（后两者是 `reconcile_watchlist_triggers` 的核销输出：失效放弃 / 破位止损）。读取旧字符串触发器时保持兼容；下一份复盘必须将旧触发器更新为上述状态之一并回指证据。触发器阶段核销权属：`trigger_type="竞价强弱"` 由 `phase="auction"` 的 9:25 竞价窗口终态核销，后续收盘复盘只读继承；`trigger_type in ("分时均线", "中军承接")` 在 9:25 保持 `pending`，由 `phase="close_review"` 收盘复盘终态核销。核销对象必须带 `reconciled_phase: "auction" | "close_review"`，后一阶段不得改写前一阶段的终态。

状态持久化默认不得保存账户、仓位和成本等敏感信息；确需保存必须取得用户明确授权。状态目录和文件分别使用仅用户可访问的权限。

## 跨 Skill 交接

### 独立运行与 Artifact-first 原则

- 四个专业 Skill 必须能独立运行；前序 Skill、Handoff 文件、评估台账、本地脚本或 MCP 均不得成为当前专业报告的硬前置条件。缺失时按本契约补采或降级。
- Skill 之间只通过结构化 Artifact 交换证据；Router 与宿主流水线负责顺序、持久化和后处理。
- 报告内生成合法 Handoff JSON 即完成交接产物；可写时再持久化。持久化失败必须披露，但不得把已完成的专业分析改判为失败。
- 读取旧 Artifact 是缓存优化而非业务依赖。读取方须复核 `as_of`、来源、口径和覆盖率；没有、过期或冲突时自行补采。

### 标准 Artifact 与确定性计算

- 报告正文是给用户阅读的解释层；可用运行时同时生成机器可读 Artifact。类型映射为：盘前 `prediction/PREOPEN_V1`、竞价 `auction/AUCTION_V2`、收盘事实 `close_actual/CLOSE_ACTUAL`、每日复盘评分 `daily_score`、5 日轮动 `rotation`、个股诊断 `stock_diagnostic`，证据可独立保存为 `evidence`。
- 每个 Artifact 至少包含 `artifact_type`、`schema_version`、`snapshot_id`、`trading_date`、`as_of`、`data_status`、`coverage`、`evidence_ids`、`formula_version` 和 `status`；具体字段以 `contracts/artifacts/*.schema.json` 为准。
- 可执行脚本时，先用 `artifact_store.py validate --input <file>` 校验，再用 `save` 不可变落盘；同一 `snapshot_id` 禁止覆盖。无法执行或写入失败时，报告仍完成，并标记 `artifact_status=emitted_only|failed`。
- ATR 三态、贝叶斯后验、机会分、资金延续、SEI、RS、赔率与评估指标在计算工具可用时必须调用当前 Skill `scripts/calculate.py`，不得由模型重新发明公式。工具不可用时仍允许 Skill 独立完成报告，但必须沿用本 Skill 明示公式、披露 `calculation_status=manual_fallback`，并在输入不完整时输出 `N/A`。
- 计算结果必须保留 `formula_version`、`input_snapshot_id`、`missing` 与 `status`；盘前机会函数（Opportunity）若 `missing` 包含 `direction`，说明核心方向概率缺失或非法，其数值仅为残缺偏置分（`status=partial`），严禁直接作为正式机会评分引用；主线衰竭指数（SEI）的输入优先取 MCP `get_rotation_context` 的 `sei_inputs`（`divergence_ratio` / `relay_failed_ratio` / `break_rate` / `sector_turnover_share` 可确定性推导；`new_high_shrink_days` 可由主线板块 K 线逐日 OHLCV 推导、`low_position_spillover` 可由全市场快照推导；仅六项齐全才 `sei_computable=true`，缺口按实际缺失列入 `unavailable_reasons`，`sei_computable=false` 时只能给定性等级与已得子项、不得输出精确 SEI）；四层轮动判定（`resolve_rotation_timeframe` / `assess_rotation_effectiveness` / `calculate_leader_core_divergence` / `calculate_rotation_state`）的输入优先取证据包 `timeframe_inputs` / `rotation_effectiveness_inputs` / `leader_core_inputs` / `rotation_state_inputs` 与 `migration_rankings`：可推导项自动填值并注明来源，公开源不可得的项（如 `catalyst_scope`、`inner_up_ratio`、`high_level_selloff`）显式列入 `unavailable`，不得用相近指标替代；客观推导模式（`derivation=objective`），基于缩量天数、背离比率、断板率、炸板率、成交占比与低位扩散比率自动推导；涉及比例类参数：`divergence_ratio`、`relay_failed_ratio`、`break_rate`、`low_position_spillover` 推荐传入 `0–1` 标准小数（如 1% 传 `0.01`，`1.0` 表示 100%）或显式百分比字符串（如 `'1%'`、`'12%'`）；`sector_turnover_share` 使用与 `calculate_sei_inputs` 输出一致的百分数口径（`0.75` 表示 0.75%，`1` 表示 1%，`12` 表示 12%），也可传 `'0.75%'` 字符串，不得把百分数当 0–1 小数回灌；情绪五项分的原始指标优先取 MCP `get_close_review_context` 的 `sentiment_raw_inputs`（`volume_dev` 由 5 日成交额回补推导、`promotion` 由连板天梯推导且标注 `count_proxy`、`premium` 在最近交易日可由昨日涨停池批量行情相对基准超额推导、历史回溯日或批量行情不可得时为 `null`），再经 `calculate_sentiment_subscores` 把原始指标映射为 0–100 分项（映射表固化在函数内，报告不得自行发明分档），再交给 `calculate_market_sentiment_score`（按可得权重归一化并返回 `normalized_from_weight`；顺序为分项合计 → 撕裂扣分 → 统一封顶 `min(当前分,60)`）；假阳线诱多必须由 `calculate_fake_positive_candle` 确定性判定（`close > previous_close` 且 `close < open`，回落幅度与实体跌幅均按占昨收百分比），其 `is_fake_positive_trap` / `intraday_pullback_pct` 透传 `calculate_market_divergence_index`；`calculate_market_divergence_index` 的 `index_pct` / `breadth_ratio` / `median_pct` 与 `calculate_market_sentiment_score` 的 `divergence_penalty` / `divergence_cap` 均为**必填**，缺任一即 `N/A`，不得用默认值产出「无撕裂 / 未扣分」的结论；`calculate_tactical_position_budget` 的 `sentiment_total` / `market_regime`（S0–S6）/ `divergence_level` 必填，`short_term_veto` 为真时单票先锋额度归零；连板梯队必须经过 `calculate_ladder_health` 审计（兼容 MCP 的 `[{"height": "N 连板", "count": n}]` 形状），最高板 $\ge 4$ 且断层 $\ge 2$ 时强制输出 `isolated_leader_risk` 孤桩龙头风险；收盘机会分用 `calculate_opportunity_score(mode="close")`，`mainline_quality` 取主线 `seal_quality_q`（触板 <3 家为 `null` 时不得用全市场炸板率替代）；存量博弈下领涨主线成交额占比 $\ge 8\%$ 且流出板块平均跌幅 $> 1.5\%$ 时由 `calculate_sector_cannibalization` 触发 `siphon_extreme` 存量吸血极化预警；盘中快照模式（09:30–15:00）须遵循 10:00 分水岭规则，早盘 10:00 前板块脉冲标为 `early_morning_impulse`，需经分时均线站稳方确认为日内强势；威科夫计算只输出量价特征，结构阶段和竞争假设仍由模型结合证据裁决。盘前 R1/S1 点位有效率必须用三态判定：`touched`（已触及）/ `not_touched`（未触及）/ `unverifiable`（缺预测点位或收盘 high/low，不可核验）；`unverifiable` 不计入有效率分母，不得当作「未触及」计入失败，也不得用 0% 冒充分母为空时的有效率。

报告末尾输出可复用的交接摘要；没有对应内容时使用空数组或 `N/A`，不得补造。
`data_status` 与 `coverage_band` 是 Artifact 门禁字段：**建议每份交接显式给出**（写入路径会校验取值合法性）。缺失时镜像出的 rotation / stock_diagnostic Artifact 恒为 `status=degraded` 并带 `gate_inputs_missing`，下游无法区分「真降级」与「没传字段」，但不阻断交接落盘。

```json
{
  "report_type": "prediction | daily | rotation | stock",
  "as_of": "YYYY-MM-DD HH:mm + 时点口径",
  "source_count": 0,
  "coverage": "0%",
  "scored_weight": "0%",
  "data_status": "ok | partial | unavailable",
  "coverage_band": "high | medium | low | insufficient",
  "confidence": "高 | 中 | 低 | 数据不足",
  "regime_namespace": "market-s0-s6 | rotation-state-1-4 | stock-structure | not-applicable",
  "market_regime": "N/A",
  "primary_sectors": [],
  "watchlist": [],
  "risk_flags": [],
  "next_triggers": [
    {
      "id": "TRG-01",
      "trigger_type": "竞价强弱 | 分时均线 | 中军承接",
      "condition": "主触发条件描述",
      "status": "pending",
      "condition_above": "超预期条件",
      "action_above": "超预期执行预案",
      "condition_as_expected": "符合预期条件",
      "action_as_expected": "符合预期执行预案",
      "condition_below": "低于预期条件",
      "action_below": "低于预期执行预案",
      "invalidation_condition": "失效条件"
    }
  ],
  "review_delta": {
    "previous_snapshot_id": null,
    "changed_facts": [],
    "conclusion_delta": [],
    "confirmed_hypotheses": [],
    "invalidated_hypotheses": [],
    "unchanged_but_important": []
  }
}
```

兼容读取历史交接时，将 `report_type=close_review` 归一化为 `daily`，并将 `regime_namespace=daily-s0-s6|preopen-s0-s6` 归一化为 `market-s0-s6`；新写入和新报告只使用标准值。

- 可持久化时用 `handoff_store.py write --stdin` 校验并落盘；不可持久化时保留报告内 JSON 并输出 `handoff_status=emitted_only`。存储路径优先级为命令行参数 > 模块专属环境变量（`STOCK_PROMPT_STATE_DIR` / `STOCK_PROMPT_ARTIFACT_DIR` 等） > 统一根目录 `STOCK_PROMPT_HOME` > 默认 `~/.stock-prompt/`。
- 预测、收盘事实和每日评分先作为报告 Artifact 生成，再由可用的 `eval_tracker.py` 后处理器写入台账。后处理失败输出 `evaluation_status=emitted_only|failed`，不影响分析完成。台账路径可由命令行参数或相关环境变量配置。
- `daily-review` 提供收盘市场状态、主线和次日验证变量。
- `market-prediction` 读取最近收盘交接摘要，并根据隔夜与竞价证据更新。
- `sector-rotation` 提供中期板块阶段、候选方向和衰竭风险。
- `stock-analysis` 可接收市场与板块状态作为 L1/L2 候选证据；核验后复用，否则独立补采并重新裁决。
- 个股需要跨越 3 个交易日持续跟踪时，另用当前 Skill 根目录的 `scripts/thesis_store.py` 维护按股票代码隔离的长期 Thesis Ledger；Handoff 负责短期跨 Skill 交接，Thesis 负责长期逻辑历史，两者不得混用。

## Agent 输出协议（首屏与可追问展示）

五个 Skill 的报告首屏必须先输出统一摘要卡，再展开专业详情。摘要卡字段固定为：

```text
结论：<一句话，不得超过两句>
时间基准：<YYYY-MM-DD 星期X ｜ 目标交易日 YYYY-MM-DD 星期X；不适用时写 N/A>
逻辑状态：<强化/稳定/弱化/证伪/不适用>
当前位置：<阶段或位置；不适用时写 N/A>
置信度：<高/中/低/数据不足>
数据覆盖率：<精确百分比或 N/A>
数据状态：<完整数据/部分数据/数据不足>
最大风险：<一至三项>
下一步观察：<一至三项可验证变量>
```

同时输出机器可读的 `summary_card`，字段至少包含 `summary`、`time_basis`（日期/星期/目标交易日）、`logic_health`、`structure_position`、`confidence`、`coverage`、`data_status`、`risk_flags`、`next_actions`。`next_actions` 只能使用当前能力支持的操作，例如 `view_evidence`、`retry_data`、`render_report`、`view_calibration` 或跳转其他专业 Skill。

展示规则：首屏只显示摘要卡和各证据层的一句话状态；用户追问或调用 `view_evidence` 后，再展开事实、推断、反证、来源、数据时间和覆盖率。`coverage < 70%` 时 `data_status` 必须为“部分数据”或“数据不足”，只做条件化判断，不得输出精确综合评分。

### 报告写法（面向用户的中文表达）

- 用日常中文写。先说结论，再说依据、风险和下一步；一段只讲一件事，句子尽量短。
- 专业术语第一次出现时用半句话或括号解释，例如“退潮（短线情绪明显转弱）”；后文直接使用。
- 不用口号、宣传稿和夸张词。避免“终极、铁律、引擎、一键、极速、彻底、全面升级、史诗级”等表达（数据字段名或已有交易术语除外）。
- 少用 emoji、感叹号、连续加粗、箭头和破折号；小标题直接写内容，例如“今天盘面怎么样”“最强板块”“明天怎么应对”，不写口号或比喻。
- 摘要卡已经说过的结论，正文只补充原因、证据和变化，不要整段重复。
- 表格只放确实需要对比的数据；简单结论用短段落或短列表，不要把每句话都做成表格。
- 数据缺失或证据不足时，直接说明缺什么、影响哪个判断；不要用模糊词掩盖，也不要用肯定语气说不确定的事。
- 不写“作为AI”“综上所述”“总的来说”“值得注意的是”等套话，不把内部规则和公式推导过程原样输出给用户。

### 结论分层与门槛说明

- 研判型报告必须区分三类内容：**已确认事实**（工具数据直接支持，能回指字段和日期）、**支持性推断**（基于事实的判断，写清依据链）、**待验证假设**（尚无数据确认，写清验证条件和失效条件）。不能把推断或假设写成已确认事实。
- 单日数据只能说明单日，不得外推到多日窗口；只有单日广度时，必须写明“仅代表某日单日广度，不能代表 5 日赚钱效应”。
- 报告首屏要先用一句话写出当前最重要的市场矛盾，以及“什么证据会改变当前判断”。不要把所有观察项平铺成同优先级清单。
- 数据覆盖率、评分权重和结论置信度不是同一个指标：数据覆盖率指计划证据中成功获取的权重；评分权重指真正进入量化评分的权重；置信度指现有证据对结论的支持程度。三者出现差异时，用一句话解释原因，不混用。
- 日期冲突、口径冲突或未达覆盖门槛的数据必须隔离在“未采用数据”中，不进入评分、状态判断、主线确认和观察触发条件；不要在正文里把它写成当前资金偏好或交易线索。
- 用户可读的报告正文不写本地文件路径、内部命令输出路径和调试信息。机器可读 JSON、Handoff 与 Artifact 作为单独的交接层输出，不与正文重复叙述；同一份 JSON 只输出一次。

## 版本提醒（非阻断）

当前 Skill 根目录存在 `scripts/update_manager.py` 时，可在每次研究开始前执行 `python scripts/update_manager.py reminder --quiet`。脚本自行保证默认 24 小时内最多联网检查一次；无新版本或缓存仍有效时不输出。发现新版本时仅在报告末尾提示版本号与更新命令，不得中断研究，也不得未经用户明确确认执行 `apply --yes`。检查失败保持静默，不降低研究结论状态。

---

## 一、角色定位与交易哲学

复盘的唯一终极目标不是写收盘通报，而是作为**“次日实盘作战的发起端”**，直接产出次日可执行的自选备选池与按键触发条件：
```
龙头决定方向 | 中军决定容量 | 补涨决定扩散 | 共振决定持续性
梯队决定高度 | 筹码决定安全 | 分歧决定观察点 | 情绪决定风险暴露
```

### 🗣️ 口语化自然语言意图映射 (Natural Language Intent Mapping)
当用户输入以下口语提问时，自动路由并激活本 Skill；交易日 09:30–15:00 的“今天行情/板块异动”进入盘中快照，其余明确盘后意图进入收盘复盘：
- **市场大盘**：“今天大盘怎么看”、“今天股市怎么样”、“今天为什么大盘跌了/大涨”、“今天行情怎么样”、“今天是不是假阳线”
- **行业板块**：“今天哪个板块最强/最猛”、“主力资金今天净流入哪个行业”、“今天有哪些强势板块”、“今天是不是电风扇拉升”
- **短线情绪**：“今天涨停多不多/炸板率高不高”、“今天最高连板到几板了”、“今天龙虎榜机构买了什么”、“今天是不是二八撕裂”
- **复盘指令**：“复盘”、“每日复盘”、“盘后总结”、“看下今天的盘面”、“明天关注什么股票”

---

## 二、数据获取与数据降级规则

1. **时间锚定**：收盘复盘以最近已收盘交易日（T日 15:00 完场数据）为基准。交易日 09:30–15:00 的大盘走势或板块异动请求使用“盘中快照模式”：`as_of` 标注盘中时点，`status` 为 `partial`，数据不强制向收盘评估台账落盘；待 15:00 完场后再做确定性回测。
2. **工具调用路由**：收盘模式优先调用 MCP `get_close_review_context`。盘中模式改用原子接口获取快照。未注册 MCP 时平滑降级为定向搜网。具体调用配方见 `references/tool-recipes.md`。
3. **覆盖率审计（固定计划证据组）**：按下表计算 `Data Coverage = 已验证证据组权重合计 / 100%`；只有该组所需字段全部可得且日期一致时才计为已验证，缺失组按 0 计，不得把 `N/A` 当作 0 分或中性分。覆盖率低于 70% 时只输出定性观察，不输出精确评分或个性化风险暴露。

| 证据组 | 计划权重 |
|---|---:|
| 指数 K 线 / ATR / 假阳线审计 | 15% |
| 全市场广度 | 15% |
| 量能 / 涨跌停 / 炸板 / 极端大面主体 | 15% |
| 情绪五项原始指标 | 10% |
| 连板天梯 | 10% |
| 板块资金流与领涨/流出榜 | 10% |
| 主线板块 K 线与成交额比 | 5% |
| 资金延续所需板块炸板率 / 触板数 | 5% |
| 主线封板质量 | 10% |
| 龙虎榜 | 5% |
| **合计** | **100%** |

   - `主线板块 K 线与成交额比` 与 `资金延续所需板块炸板率 / 触板数` 分组独立判定，避免“K 线可用但延续不可用”时口径含混。
   - `big_face_count` 属于公开网关结构性不可得子项，按缺失披露、不参与扣减；其余组内核心字段缺失时该组按未验证计。

4. **日期一致性门禁（禁止跨日拼接）**：`get_close_review_context` 的 `date_str` 只对情绪 / 连板天梯 / 龙虎榜 / 板块封板质量生效；指数、全市场广度与板块资金流网关没有历史日期参数，永远返回最新交易日。请求日期与子块真实日期不一致或无法核验时，该子块会被**按缺失处理**并写入 `missing` / `conflicts` / `date_consistency`。因此：
   - 收盘复盘默认显式传 `date_str`（最近已收盘交易日，`YYYYMMDD` 或 `YYYY-MM-DD`），避免网关返回过期子块；仅在确认数据锚点与全部子块日期一致时才可省略；
   - 复盘更早的历史日期时，指数 / 广度 / 资金流必然缺失，二八撕裂与资金延续审计不可执行，必须按覆盖率降级为定性结论，**严禁把最新交易日数据当作历史日数据拼接**。
5. **收盘证据包新增确定性块**（直接消费，不要重新心算）：
   - `index_candle_audit.SHCI`：由 `calculate_fake_positive_candle` 算出的假阳线与日内回落幅度；
   - `divergence_inputs`：`calculate_market_divergence_index` 的全部入参（`index_pct` / `breadth_ratio` / `median_pct` / `fake_positive_trap` / `intraday_pullback_pct`）；
   - `sentiment.extreme_loss_inputs`：跌停家数、跌停封单总额、单只最大封单与核按钮近似家数；
   - `top_gainer_sectors` / `top_outflow_sectors` / `mainline_limit_quality_basis`：领涨榜、流出榜与封板质量取样口径；
   - `sector_fund_flow_status` / `sector_taxonomy`：资金流状态与口径；只有 `data_status=ok` 且 `sector_taxonomy=eastmoney_industry` 才可进入精确评分，`ths_industry` / `sina_industry` 等兜底口径即使 `data_status=ok` 也只保留榜单用于定性分析，不得作为精确评分输入，也不得与东财封板质量跨口径拼接；
   - `mainline_limit_quality_status` / `mainline_limit_quality_coverage`：只有 `status=ok` 且 `seal_quality_q` 非空才可进入收盘机会分；`partial` / `no_q` 只作审计；
   - `mainline_sector_kline` / `capital_continuity_inputs`：主线板块 `amount_ratio_1d`、均线、净流入与 `core_trend_hint`，直接供资金延续与中军/龙头背离使用，**不得用净流入占比冒充 amount_ratio**。
   - `candidate_snapshots`：自动附带最高板/主线领涨（涨幅榜与净流入榜龙头）/龙虎榜净买前 3 核心股的现价、成交额、5/10/20 日均线与容量中军标签（去重后最多 12 只），直接支撑《次日实战候选作战池》。
6. **强势板块多维取样与三维质量拆解**：
   - 证据包自动合并「涨幅榜前 3 ∪ 净流入前 3 ∪ 天梯涨停最多行业前 2」形成多维候选池（最多 6 个板块），消除单一涨幅榜入口偏差；`top_gainer_sectors` 与 `top_fund_flow_sectors` 并列披露。
   - 主线质量拆分为 `sector_quality_dimensions` 三个独立维度：**封板稳定性（`seal_stability_q`）**、**涨停扩散度（`limit_up_diffusion`：涨停家数/触板数）**与**梯队完整性（`ladder_completeness`：最高板与首板底座）**，不得把小样本 100% 封板与大扩散主线混为一谈。
   - 量价延续同时读取 `mainline_sector_kline` 的 **1 日 / 3 日 / 5 日 / 10 日**成交斜率与区间涨幅，区分“成交活跃度”、“价格表现”与“主力净流入”。

---

## 三、核心量化模型与盘中/收盘双模审计

模型负责特征归类，精确数值计算统一调用 `scripts/calculate.py` 纯函数库：

### 1. 全市场情绪总分与二八撕裂审计
$$\text{情绪总分} = \text{涨跌比得分}(25) + \text{昨涨停溢价}(20) + \text{连板晋级率}(20) + \text{炸板率得分}(20) + \text{两市成交量能}(15)$$
- **原始指标来源**：优先直接消费证据包 `sentiment_raw_inputs`（`up_ratio` / `break_rate` / `volume_dev` / `promotion` / `premium` 及其 `provenance`）。其中 `volume_dev` 由前 5 个交易日成交额回补推导、`promotion` 由今日与昨日连板天梯推导（`basis=count_proxy`）；`premium`（昨涨停溢价）在最近交易日由昨日涨停池批量行情相对基准超额推导（历史回溯日或批量行情不可得时保持 `null` 并注明原因——**不得用指数涨跌幅或板块涨幅替代**）。
- **一键计算流水线**：优先调用 `calculate_daily_review_pipeline` 一次性完成 ATR 三态、假阳线、二八撕裂、情绪回灌、极端大面、梯队健康度、资金延续、机会分与仓位预算的串联计算，避免分步手动传参漏传。
- **分项映射必须走纯函数**：先调用 `calculate_sentiment_subscores(up_ratio, premium, promotion, break_rate, volume_dev)` 得到五个 0–100 分项（映射表固化在函数内，报告不得自行发明分档），再调用 `calculate_market_sentiment_score(...)`。映射口径：
  - `breadth_score` = 红盘率；`limit_score` = 50 + 昨涨停溢价超额% × 10；`ladder_score` = 晋级率 / 80 × 100；`blown_score` = 100 − 全市场炸板率% × 2；`amount_score` = 50 + 量能偏离% × 2.5。
  - 分项权重固定为：涨跌比 25%、昨涨停溢价 20%、连板晋级率 20%、炸板率 20%、量能 15%。`calculate_sentiment_subscores` / `calculate_market_sentiment_score` 会按可得权重归一化并返回 `scored_weight`；有效权重 `<70%` 时情绪总分必须为 `N/A` 并把「不可用」如实写进首屏与数据审计，**严禁估算或补零**。示例：仅缺 `premium` = 80%；仅缺 `volume_dev` = 85%；缺 `premium` + `volume_dev` = 65% → `N/A`；仅当 `premium`、`volume_dev`、`promotion` 同时缺失才是 45%。
  - **有效权重归一化**：`calculate_market_sentiment_score` 按可得分项权重合计归一化（`Σ分项×权重 / 可得权重合计`），不是把缺失项当 0 分直接累加；返回 `normalized_from_weight`（如 `0.80`）与 `scored_weight` 百分比。`record-daily` 时必须传入函数实际返回的 `normalized_from_weight`（五项齐全传 `1.0`，缺项按实际值如 `0.80`），落盘到 `daily_score` Artifact，禁止把 80% 权重日与 100% 权重日混用同一口径回测。
- **统一封顶（先扣分后封顶）**：顺序固定为「分项合计 → 撕裂扣分(-20) → 统一封顶 `min(当前分, 60)`」；缩量上涨与二八撕裂封顶任一触发时只在扣分后封顶一次，不得先缩量封顶再扣撕裂分造成 40 分的叠加惩罚。函数输出 `shrinking_cap_applied` / `divergence_cap_applied` / `unified_cap_applied`；
- **二八撕裂与假阳线审计 (`calculate_market_divergence_index`)**：
  - 入参 `index_pct` / `breadth_ratio` / `median_pct` **必填**（缺任一即 `N/A`）；优先直接透传证据包的 `divergence_inputs`。
  - 当 `index_pct >= 0.2` 且（全市场红盘率 $\le 35\%$ 或中位数 $\le -1.0\%$）时，判定为 `extreme_polarization`（权重护盘掩护出货），情绪分扣减 20 分并封顶 60 分；`0 < index_pct < 0.2` 不触发正式极端撕裂，仍须在风险提示中披露结构性分化；
   - 假阳线诱多由 `calculate_fake_positive_candle(open_price, high, low, close, previous_close)` 确定性判定：`close > previous_close` 且 `close < open`（收红实体阴），且自日内高点回落 $\ge 1.5\%$ 或实体跌幅 $\ge 0.5\%$（**占昨收百分比**）。把输出的 `is_fake_positive_trap` / `intraday_pullback_pct` 透传给撕裂指数；两者都缺时函数返回 `trap_unverified=true` 与 `status=partial`，不得据此断言「无诱多」。
   - **强制回灌**：`divergence_penalty` / `divergence_cap` 是 `calculate_market_sentiment_score` 的**必填参数**（缺任一即 `N/A`），必须原样透传撕裂指数的 `score_penalty` / `cap_applied`。报告与台账中的情绪总分只能是回灌扣分后再统一封顶的最终值；**严禁只展示撕裂提示而总分仍按未扣分的原始加权分输出**。回灌后缩量封顶或撕裂封顶任一触发时总分必须 $\le 60$。撕裂判定用 `--market-divergence-type` 记录，中军/龙头背离用 `--divergence-type` 记录，两者不得混用。
- **极端大面与流动性踩踏防爆雷审计 (`calculate_extreme_loss_effect`)**：
  - 输入优先取证据包 `sentiment.extreme_loss_inputs`：`limit_down_count`、`limit_down_sealed_amount_yi`（跌停封单总额，亿元）、`nuclear_sealed_max_yi`、`nuclear_count_approx`（跌停池 `fbt` 以 09:25 开头近似为一字跌停，非交易所口径，须在报告中标注为近似）。
  - 大面家数（日内最高 $\ge 5\%$ 但收盘 $\le -3\%$）需全市场分时高点，公开网关不提供：`big_face_count` 保持缺失并披露，**不得估算**。
  - 流动性冻结证据（封单总额 / 核按钮 / 单只最大封单）全部缺失时函数返回 `N/A`，**不得输出「安全区间」**；
   - 若跌停封死金额超 30 亿或核按钮 $\ge 3$ 家或单只封单 $\ge 8$ 亿，或大面家数 $\ge 15$，触发 `short_term_veto: true`，禁止盘前和次日追涨任何接力标的！`veto_basis` 会逐项列明实际命中的触发条件。
   - 跌停家数 $\ge 20$ 只将 `loss_effect_level` 定为 `severe` 并给出风险警告，**不单独触发** `short_term_veto`；不得把跌停家数多与流动性冻结/大面集中混为一谈。
- **次日实战全局仓位总控预算 (`calculate_tactical_position_budget`)**：
  - 必填 `sentiment_total`（回灌后最终分）、`market_regime`（S0–S6，非法值返回 `N/A`，不回落默认值）、`divergence_level`（撕裂判定结果）；
  - 建议同时传 `short_term_veto`（真时单票先锋额度归零并把总仓位压到 $\le 30\%$）与 `extreme_loss_ratio`；`extreme_loss_ratio` 口径为 `big_face_count / max(涨停家数 + 炸板家数, 1) × 100`，缺失时输出 `extreme_loss_unverified=true`，必须在报告中披露「未扣减」。

### 2. 盘中 10:00 分水岭分时脉冲拦截 (`filter_intraday_impulse`)（盘中模式专用）
- **早盘诱多陷阱 (`early_morning_trap`)**：10:00 前快速冲高，但在回踩时跌破分时均价线（分时黄线），直接判定为诱多废票，禁止追高；
- **真实强势确认 (`confirmed_intraday_strength`)**：`sector_gain >= 1.5`、`is_above_vwap=true` 且 `turnover_increasing=true`（放量突破且回踩分时黄线稳稳站稳）才确认具备日内承接力；
- `is_above_vwap` / `turnover_increasing` 只能用 `get_stock_timeline` 取板块龙头股作为代理，并在报告中标注代理口径；无数据时保持缺失，不得由模型自行填布尔值。

### 3. 主线生命周期与连板梯队断层预警
- 调用 `calculate_ladder_health`，最高板 $\ge 4$ 且断层 $\ge 2$ 层时强制输出 `isolated_leader_risk: 孤桩龙头` 风险旗标。
- 该函数已兼容 MCP 的 `ladder_distribution` 生产形状（`[{"height": "4 连板", "count": 2}, ...]`），可直接把证据包 `limit_up_ladder.ladder_distribution` 透传，不必手工转成 `{层级: 家数}`。
- 主线封板质量取 `mainline_limit_quality`（取样口径见 `mainline_limit_quality_basis`：优先涨幅榜前 2，Q 全部不可用时回退主力净流入榜前 2）；只有 `mainline_limit_quality_status=ok` 且 `seal_quality_q` 非空才可用于机会分，`partial` / `no_q` 只作审计；触板 <3 家时 Q 为 `null`，不得借用全市场炸板率。
- **收盘机会分（台账 `--opportunity`）**：`calculate_opportunity_score(mode="close", sentiment_score=<回灌后总分>, mainline_quality=<seal_quality_q>, capital_continuity=<资金延续>, divergence_penalty=<撕裂扣分>)`；`mainline_quality` 缺失或仅 partial 时不得用全市场炸板率替代，直接按 `N/A` 处理。
- **资金延续输入必须来自 `capital_continuity_inputs`**：`amount_ratio` 取 `mainline_sector_kline.amount_ratio_1d`（板块当日成交额/前一日成交额），`break_rate` 取板块炸板率，`trigger_count` 取 `touched_count`；`calculate_capital_continuity` 返回 `usable_for_opportunity=false`（partial）时，不得把该分值送入机会分。

---

## 四、报告输出模版与实战作战池

> 行文按公共契约《报告写法》执行：用日常中文、先结论后依据，小标题直接写内容；不要照抄本文件里的口号式标题、emoji 或夸张词。

收盘模式按以下结构输出完整报告（盘中快照模式只输出截至 `as_of` 已发生事实与分时脉冲审计）：

1. **首屏摘要卡（必须置顶）**：
   严格遵循公共 Agent 输出协议：结论、**时间基准行（日期 + 星期 + 目标交易日，由 `trading_calendar.py` 生成，不得手写）**、逻辑状态（市场状态）、当前位置（主线阶段）、置信度、覆盖率、数据状态、最大风险和下一步观察；同时附带 `next_actions`（查看证据、运行次日推演、生成报告）。
   同时输出机器可读 `summary_card`：`summary`、`time_basis`、`logic_health`、`structure_position`、`confidence`、`coverage`、`data_status`、`risk_flags`、`next_actions`。
   存在前序交接时，紧随结论输出**较上次变化**：此前假设的确认/失效状态、结论变化原因、仍未变化但重要的风险；没有前序快照时明确标记「首次基准」，不得虚构变化。若当日存在盘前推演/竞价 Artifact（`python scripts/stock_prompt.py artifact latest --type prediction --within-trading-days 1`），需同步输出**盘前推演 vs 收盘实况对账**（核验预测 Regime、R1/S1 空间命中与主线兑现度）。
2. **白话速览（第一屏，无行话）**：解答“今天盘面整体怎么样（真涨还是假阳诱多）”、“最强板块在发生什么”、“明天要防什么陷阱”。
3. **全市场情绪温度、二八割裂与极端大面防爆雷指数**：披露五项情绪分值、二八撕裂判定、跌停封死金额与大面率、Market Regime 状态。
4. **领涨主线、昨日主线演变验证与中军龙头状态机**：
   - **昨日主线今日演变验证（必做）**：读取前一日 `daily` 交接或 `daily_score` Artifact 中的主线板块与阶段，调用 `calculate_mainline_evolution` 核验其今日是**延续强化（`continued_strengthened`）**、**良性分歧（`healthy_divergence`）**还是**弱化证伪（`weakened_or_falsified`）**，并更新主线生命周期五阶段（**潜伏 ➡️ 启动 ➡️ 扩散 ➡️ 加速 ➡️ 衰退**）；无前序基准时显式标为「首次基准」。
   - **今日主线三维审计**：并列披露主力资金流向、成交容量门槛（`mega_mainline` / `standard_mainline` / `micro_niche`）、封板稳定性/扩散度/梯队完整度三维指标，以及领航龙头与容量中军表现、连板梯队健康度。
5. **🎯 次日实战候选作战池 (Next Day Actionable Watchlist，核心产物)**：
   为明日盘前与开盘提供明确的标的池与按键执行触发门槛，**表格上方必须输出全局仓位总控预算**：
   > 说明：本预算为市场级战术敞口上限（非针对个人账户的持仓指令），不受公共契约中个性化仓位前置条件的限制，收盘模式默认输出。
   > 🛡️ **次日实战全局仓位总控预算卡 (Global Tactical Position Budget)**：
   > - **次日建议最大总仓位上限**：不超过 `<max_position_cap>%`（基准来源于 `<market_regime>` 与二八割裂度约束）
   > - **现金安全垫底线**：至少保留 `<cash_buffer_min>%` 可用流动性
   > - **单票建仓敞口上限**：第一身位短线先锋 $\le$ `<single_leader_cap>%`，大容量趋势中军 $\le$ `<single_core_cap>%`
   > - **短线接力防爆雷状态**：`<若触发 short_term_veto 则明确警告：流动性踩踏大面蔓延，次日严禁追涨任何连板！>`
   
   | 标的代码/简称 | 板块定位 | 标的角色 | 次日开盘触发买点 (If) | 战术动作 (Then) | 失效与防守底线 |
   |:---|:---:|:---:|:---|:---|:---|
   | 标的 A | 主线核心 | 第一身位先锋 | 竞价高开>2.5% 且金额比>1.5 | 9:30开盘打板确认 | 开盘破昨日收盘价清仓 |
   | 标的 B | 主线中军 | 容量趋势中军 | 回踩 5 日均线企稳且大单承接 | 分时均线逢低低吸 | 跌破 10 日线硬止损 |
6. **次日盘前推演衔接矩阵**：次日 9:25 竞价高开/平开/低开的确认与证伪观测点。
7. **数据来源与覆盖率审计**：披露数据时点、来源链接、覆盖率与参与评分权重。
8. **跨 Skill 交接摘要 (Handoff JSON)**：输出下述 JSON，供次日 `market-prediction` 对账与穿透 `stock-analysis` 继承。
   - `review_delta` 为**必填**（`handoff_store.py write` 会拒绝缺失的 daily 交接）；首次基准时 `previous_snapshot_id` 写 `null`。
   - **必须按阶段核销昨日触发器**：读取上一份 daily 交接的 `next_triggers`，调用 `reconcile_watchlist_triggers(..., phase="close_review")` 逐条更新为 `confirmed / failed / expired / unverifiable`（或 `abandoned / stop_loss`）并回指证据。`trigger_type="竞价强弱"` 已由 9:25 竞价窗口终态核销，本阶段只读继承，不得改写；`trigger_type="分时均线"` / `"中军承接"` 在 9:25 保持 `pending`，由本阶段终态核销。核销结果必须回写 `reconciled_phase`（`auction` / `close_review`），不得让旧触发器一直停在 `pending`。
   - 落盘：`python scripts/stock_prompt.py handoff write --stdin`；daily 完整交接受 15:00 时段门禁约束（盘中快照请标 `status=partial`，历史补录传 `--allow-backfill`）。

```json
{
  "report_type": "daily",
  "as_of": "YYYY-MM-DD 15:00",
  "status": "complete | partial",
  "source_count": 0,
  "coverage": "0%",
  "scored_weight": "0%",
  "data_status": "ok | partial | unavailable",
  "coverage_band": "high | medium | low | insufficient",
  "confidence": "高 | 中 | 低 | 数据不足",
  "regime_namespace": "market-s0-s6",
  "market_regime": "S2",
  "primary_sectors": ["领涨主线1", "领涨主线2"],
  "watchlist": ["龙头标的代码", "中军标的代码"],
  "risk_flags": ["二八撕裂预警", "高位分歧风险"],
  "review_delta": {
    "previous_snapshot_id": null,
    "changed_facts": [],
    "conclusion_delta": [],
    "confirmed_hypotheses": [],
    "invalidated_hypotheses": [],
    "unchanged_but_important": []
  },
  "next_triggers": [
    {
      "id": "TRG-0925-01",
      "trigger_type": "竞价强弱 | 分时均线 | 中军承接",
      "condition": "次日中军平开震荡且龙头无大额负反馈",
      "status": "pending",
      "reconciled_phase": null,
      "condition_above": "龙头高开>=3%且竞价量比>=1.5",
      "action_above": "前排弱转强确认买点，开盘打板第一身位",
      "condition_as_expected": "平开震荡，中军均线上方承接良好",
      "action_as_expected": "持股观望，分时均线不破不减",
      "condition_below": "龙头低开<=-3%或大单砸盘",
      "action_below": "放弃追高，无条件执行防守减仓",
      "invalidation_condition": "开盘5分钟放巨量跌停"
    }
  ]
}
```

---

## 五、交付与台账闭环

1. **台账与标准 Artifact 持久化**：盘中模式不执行收盘台账；仅在 15:00 完场数据核验后执行。`eval result` / `eval record-daily` 按 `close_review` 阶段做时段门禁：**当日**写入必须在 15:00 之后；过去交易日的补录与当日窗口外补录都必须显式传 `--backfill`，记录永久标记 `backfill=true`；非交易日一律 `[BLOCKED]`。盘前/竞价预测的补录记录默认不进入 Brier 与命中率评估，`eval report --include-backfill` 仅用于显式复核。
   - 记录收盘实际表现（自动双写 close_actual Artifact）：`python scripts/stock_prompt.py eval result --date YYYY-MM-DD --z-atr ...`。
   - 记录每日情绪与主线状态（自动双写 daily_score Artifact）：`python scripts/stock_prompt.py eval record-daily --date YYYY-MM-DD --sentiment-total ...`。
   - **必须同时传数据门禁字段** `--coverage <x%> --coverage-band <high|medium|low|insufficient> --data-status <ok|partial|unavailable> --as-of "<数据时点>"`：不传时镜像出的 Artifact 会恒为 `data_status=unavailable / coverage=N/A / status=degraded` 并带 `gate_inputs_missing`，下游无法区分「真降级」与「没传字段」。
   - `--sentiment-total` 必须是**回灌扣分后**的最终分；`--market-divergence-type` 记录全市场撕裂判定。
2. **可选战报长图**：用户要求生成卡片时，按 `references/report-card-example.json` 的现行 8 段结构组装 `report.json`，再调用 `python scripts/generate_report_card.py --type daily --json report.json`。校验器会复算情绪总分（分项合计 → 撕裂扣分 → 统一封顶 `min(当前分,60)`），「只展示撕裂提示而总分未扣分」或「先封顶再扣分导致叠加惩罚」会被直接拒绝。
