---
name: daily-review
description: >-
  用于A股交易日收盘后的每日复盘，或盘中大盘走势与板块异动快照；分析市场情绪与二八撕裂、极端大面防爆雷、主线生命周期、连板梯队、资金延续与龙头中军状态，并产出次日实战候选作战池。不适用于盘前预测或近5日轮动复盘。
---

# A股每日复盘与实战作战发起引擎

> 基于“收盘事实定调 ➡️ 二八撕裂与假阳线审计 ➡️ 10:00分水岭分时脉冲拦截 ➡️ 主线生命周期 ➡️ 连板梯队健康度 ➡️ 次日实战候选作战池 ➡️ 评估闭环”的交易日复盘系统。

## 执行前阅读顺序

1. **必读（执行任何分析前）**：本文件与 `references/common-research-contract.md`。公共契约给出事实、覆盖率、风险表达与交接纪律的下限。
2. **必读（取数、调用计算函数、落盘或生成战报前）**：`references/tool-recipes.md`。命令、参数与台账字段以该配方为准，不得凭记忆心算或漏参。
3. **按需（仅用户要求战报长图或核对卡片字段时）**：`references/report-card-example.json`。
4. **直接加载本 Skill 时**：先读 `references/common-research-contract.md`；本项目生成的 `prompts/` 已展开同一契约，无需重复加载。若说明与计算函数/公共契约冲突，以计算函数和公共契约为准并在报告中披露。

<!-- PROMPT_INCLUDE: references/common-research-contract.md -->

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
