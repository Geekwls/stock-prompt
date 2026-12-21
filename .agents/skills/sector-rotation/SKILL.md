---
name: sector-rotation
description: >-
  用于复盘A股近5个交易日的行业与概念轮动，分析资金迁移、主线与补涨节奏、主线衰竭指数及次日跟踪矩阵，输出完整轮动报告。不适用于单日收盘复盘或盘前概率推演。
---

# A股近5日板块轮动与市场结构复盘

> 先判断市场环境和板块内部结构，再确认主线候选与阶段，最后给出可验证的观察条件。5 日涨幅榜只是证据之一，不是分析起点。

## 执行前阅读顺序

1. **必读（执行任何分析前）**：本文件与 `references/common-research-contract.md`。公共契约给出事实、覆盖率、风险表达与交接纪律的下限。
2. **必读（取数、调用计算函数、落盘或生成战报前）**：`references/tool-recipes.md`。命令、参数与台账字段以该配方为准，不得凭记忆心算或漏参。
3. **按需（仅用户要求战报长图或核对卡片字段时）**：`references/report-card-example.json`。
4. **直接加载本 Skill 时**：先读 `references/common-research-contract.md`；本项目生成的 `prompts/` 已展开同一契约，无需重复加载。若说明与计算函数/公共契约冲突，以计算函数和公共契约为准并在报告中披露。

<!-- PROMPT_INCLUDE: references/common-research-contract.md -->

---

## 一、核心定位与实战作战体系

系统从单纯的“5 日资金流统计表”全面升级为“真假轮动甄别、多周期主线穿透与离散战法指南系统”，彻底解耦为四大实战层级：
1. **Layer 1 多周期尺度识别 (Multi-Timeframe Scope)**：
   破除“单一 5 日机械窗口”的周期错配，调用 `resolve_rotation_timeframe` 区分：
   - **超短脉冲 (1–3日)**：突发事件短命催化，次日 9:35 决断，破开盘价或分时均线坚决离场；
   - **题材波段 (5–10日)**：产业催化与情绪主升，依托 5 日均线滚动操作，高位滞涨切出；
   - **季度趋势大主线 (20–60日)**：产业革命与宏观大逻辑（如自主可控/AI算力），缩量回踩 10/20 日线属黄金加仓点，不以单周资金流出误判为衰竭。
2. **Layer 2 电风扇无效轮动过滤器 (Electric-Fan Rotation Filter)**：
   调用 `assess_rotation_effectiveness`，量化日内异动板块数与成交集中度：
   - 存量缩量市中，若出现 4 个以上板块日内乱窜但成交额占比低、涨停缺乏梯队，直接触发【无效轮动防诱多预警】，实战指令：管住手，严禁盘中追逐任何脉冲题材。
3. **Layer 3 中军 vs 龙头背离度审计 (Core-Leader Divergence)**：
   调用 `calculate_leader_core_divergence`，穿透板块内部撕裂：
   - 警惕“百亿中军破位出货、小票龙头硬顶连板”的假繁荣诱多陷阱；
   - 警惕“总龙头核按钮跌停 A 杀、后排杂毛虚假拉板掩护出货”的抽血陷阱。
4. **Layer 4 真假高低切审计与生命周期战法速查表**：
   - 仅认可“同主线产业链下游扩散”与“宏观大风格切换”两种有效高低切，坚决将无逻辑超跌杂毛一日游打上无效标签；
   - 针对板块生命周期阶段（启动/强化/加速/分歧/退潮），输出清清楚楚的“允许战法”与“操作禁忌”。

### 🗣️ 口语化自然语言意图映射 (Natural Language Intent Mapping)
当用户输入以下口语提问时，自动路由并激活本 Skill：
- **板块轮动**：“最近哪几个板块在轮动”、“这周主线是谁”、“主力资金最近几天在往哪跑”、“5日轮动怎么看”、“现在是不是电风扇行情”
- **高低切换**：“现在去哪个板块比较安全”、“高位题材还能不能追”、“有什么低位补涨板块推荐”、“现在是不是假高低切”
- **轮动指令**：“板块轮动”、“5日复盘”、“行业轮动”、“主线衰竭分析”、“中军龙头背离分析”

---

## 二、研判链条：先判断结构，再做板块排序

报告按下面的顺序形成结论，不得直接用 5 日涨幅榜代替研判。

### 1. 市场环境拆成两条线

- **指数趋势**：用同一 5 日窗口的指数涨跌、均线位置与斜率、成交变化判断，说明指数是强、震荡还是弱。
- **个股赚钱效应**：用同一 5 日窗口的每日红盘率、涨跌家数、涨跌幅中位数、涨停与跌停变化判断。只有单日广度数据时，必须写明“仅代表某日单日广度，不能代表近 5 日赚钱效应”，不得把单日广度外推成 5 日结论。
- 两条线分别给结论，再合并成一句市场环境判断。出现“指数不弱、个股偏弱”时，直接指出这是分化行情，不强行写成全面偏弱。

### 2. 板块强度三维确认

板块强度要同时看三组证据，缺哪组就标“未验证”：

- **指数表现**：板块 5 日、20 日涨跌及相对基准指数同窗口表现、均线位置、量能变化。
- **内部广度**：板块成分股上涨比例、涨跌幅中位数、涨停家数变化。
- **领涨结构**：龙头与中军相对强弱、是否由少数权重股推动、核心股是否守住结构。

只有指数表现、没有内部广度和领涨结构时，只能写“指数涨幅居前”或“趋势候选”，不得写“板块整体强势”或“主线确认”。

### 3. 板块状态分类（只用现有字段，不新增指标）

| 状态 | 判定口径（有数据时） | 报告写法 |
|---|---|---|
| 趋势强势 | 5 日与 20 日均正且相对基准占优，收盘在 20 日线上方，5 日未破结构 | 可称趋势强势；内部广度未验证时标注“待确认” |
| 短线爆发 | 5 日强、20 日不明显或弱于基准 | 只能称短线爆发，不外推为中期趋势 |
| 高位钝化 | 20 日强、5 日转弱或跌破 5 日线 | 高位钝化或分歧，不得直接称退潮 |
| 弱势反弹 | 5 日正、20 日仍负 | 只能称反弹，不进入主线候选 |
| 资金扩散 | 龙头强且内部上涨比例、涨停数同步增加 | 需内部广度数据支持，缺数据标待验证 |
| 资金退潮 | 指数仍强但内部广度、核心股表现、相对强度恶化 | 需多日内部与核心股证据，单日下跌不能确认 |

“趋势强势”不等于“资金持续流入”，也不等于“主线地位”。成交额只说明容量和流动性，主线需要趋势、内部扩散、领涨结构和持续性共同确认。

### 4. 主线识别与阶段

主线不是涨幅榜第一名。报告要给出：

- 主线候选、核心板块、扩散板块、竞争板块；
- 核心股（仅当数据存在且口径一致时写，否则 `N/A`）；
- 强化证据和衰退证据，逐条回指数据字段或证据编号；
- 当前阶段：形成、强化、扩散、分歧、退潮、无主线或证据不足。送入生命周期计算函数时按规范映射归一化（形成→启动、扩散→加速）；无主线/证据不足不是可计算的阶段枚举（返回 `N/A`/`unavailable`），不得据此给出健康或退潮结论。

缺少内部广度、核心股或资金持续性证据时，阶段只能写“候选/待验证”或“证据不足”，不得确认主线或退潮。

### 5. 强势回踩和资金退潮分开判断

- 强势回踩需要：回调缩量、核心股守住结构、板块内仍有承接、相对强度没有持续下降。
- 资金退潮需要：放量下跌、核心股补跌、内部上涨家数减少、相对强度下降、涨停溢价恶化。
- 如果只有“多数强势板块当日回调”，结论只能写“短线分歧，是否转入退潮尚未确认”，不得写成“分歧回踩”或“退潮”。

### 6. 资金数据隔离

- 日期或口径冲突、历史覆盖不足（没有至少 3 个同口径交易日）的资金流，放入“未采用数据”清单，不参与评分、状态判断、主线确认和观察触发条件，也不在正文中写成当前资金偏好。
- 只有日期与市场锚点一致、口径一致且覆盖达标的资金流，才可进入资金持续性、主线确认和轮动状态分析。

---

## 三、数据获取与多周期覆盖率审计

1. **时间锚定与周期适配**：以最近已收盘交易日（T日 15:00 完场数据）为锚点，以 T-4 至 T 日为主观察面，并由 `resolve_rotation_timeframe` 自适应扩展或收敛观察周期。盘中调用 `get_rotation_context` 会剔除当日未完成 bar，并在 `coverage_audit.intraday_incomplete=true` 中标注、强制 `partial`，此时不得输出量化分，15:00 后再做确定性复盘。
2. **工具调用路由**：优先调用 MCP `get_rotation_context`（入参 `days` / `sector_count`）获取指数走势、行业资金流、广度序列、主线板块量价与四层/SEI 输入区块（`timeframe_inputs` / `rotation_effectiveness_inputs` / `leader_core_inputs` / `migration_rankings` / `rotation_state_inputs` / `sei_inputs`）；资金流为 `partial` 时先核对日期锚点和口径：同口径、同日期锚点仅历史不足的部分只能保守定性，日期或口径冲突的按“资金数据隔离”处理，不进入结论。覆盖率按 `observed_dates` 实际观测天数计入（本地按日同口径快照可补齐历史，跨口径不合并），未达门槛时不得输出精确量化分。未挂载 MCP 时平滑降级为定向搜索。
3. **覆盖率门槛与量化分开关**：默认 5 日窗口计划权重为 T日 40%、T-1日 30%、T-2日 20%、T-3与T-4各 5%（其他 `days` 由服务端按近期不低于远期生成）。服务端按实际观测天数计算 `weighted_coverage_pct`（缺失日按未覆盖计），仅当 `days_observed >= min(3, days)`、`weighted_coverage_pct >= 70%`、`section_coverage_pct >= 70%`、`dominant_sectors_kline` 主线块覆盖率 ≥50%、`sector_fund_flows.data_status=ok`、`date_consistency.consistent=true`、`taxonomy_validation.consistent=true` 且非盘中未完成窗口时，才允许 `score_gate=enabled`。资金流为 `partial`、日期或口径冲突时一律 `disabled_qualitative_only`，对应资金流列入“未采用数据”；`score_gate=disabled_qualitative_only` 时只输出定性观察与待补清单，不得输出精确量化分。
4. **四层输入区块直接可用**：`get_rotation_context` 已随证据包返回 `timeframe_inputs`（`duration_days` / `trend_ma20_slope`，`catalyst_scope` 需模型给出，合法值 `macro_trend` / `industry_revolution` / `major` / `pulsed` / `event_pulsed` / `news_flash` / `rumor`）/ `rotation_effectiveness_inputs`（异动板块数、领涨成交占比、涨停聚集度、两市量比）/ `leader_core_inputs`（中军趋势、净流入、龙头状态与高度）/ `migration_rankings`（逐日净流入排行）/ `rotation_state_inputs`（核心成交占比、连续阳线、涨停数、防御流向）；可推导项自动填值并附来源，`inner_up_ratio` / `high_level_selloff` 等无公开源的项显式列在 `unavailable`，**不得**用红盘率/炸板率等相近指标替代。

---

## 四、核心量化模型与纯计算配方

模型负责特征归类与风险分档，精确计算统一调用 `scripts/calculate.py` 纯函数库。**任一必填证据缺失即 `N/A`**：不得用默认值补足，也不得把缺失指标当作 0 参与评分。

### 1. 资金轮动 4 种状态转移矩阵
- **State 1: 主线主升**：核心板块成交占比 $\ge 8\%$，连续 3 日阳线，产业链共振齐涨；
- **State 2: 畏高切低/补涨**：核心主线高位滞涨，资金向同属性低位个股或细分产业链补涨扩散；
- **State 3: 避险防御**：题材高位杀跌退潮，资金向高股息、红利、大银行抱团防守；
- **State 4: 冰点衰退**：涨停 $<20$ 家，跌停蔓延，高位股连续 A 杀，维持防守等待出清。

### 2. 电风扇无效轮动过滤器 (`assess_rotation_effectiveness`)
- 输入日内异动板块数、领涨板块成交额占比与涨停聚集度；
- 输出 `rotation_type`: `mainline_focused`（主线聚焦）/ `electric_fan`（电风扇乱窜）/ `transitional`（过渡分歧）。
- **严禁缺参推断**：四个入参（`active_sectors_count` / `leader_turnover_share` / `limit_up_clusters` / `market_amount_ratio`）缺任一即返回 `N/A` 与 `unavailable`，报告须标注数据不足，**不得**凭默认值给出「主线聚焦 / 有效」结论。

### 3. 中军 vs 龙头背离审计 (`calculate_leader_core_divergence`)
- 判定 `healthy_resonance`（健康共振）、`core_desertion`（中军出货诱多）、`leader_collapse`（龙头溃退掩护），其余为 `neutral_divergence`（中性背离）。
- **五项必填**：`core_trend` 取 `above_ma5` / `above_ma20` / `break_ma5` / `break_ma20` / `mixed`，`leader_state` 取 `limit_up` / `limit_down` / `collapsed` / `failed` / `neutral`，另需 `core_net_flow`、`leader_height`、`inner_up_ratio`；缺任一或未知枚举即 `N/A`，不得用 `above_ma20 / limit_up / 3` 等默认值推断。

### 4. 主线衰竭与背离指数 (Sector Exhaustion Index, SEI: 0–100 分)
- 调用 `calculate_sector_exhaustion`（支持 auto_derive=True 客观推导）：
  - **六个原始指标必须齐全**（`new_high_shrink_days` / `divergence_ratio` / `relay_failed_ratio` / `break_rate` / `sector_turnover_share` / `low_position_spillover`）；缺任一即 `N/A`，**不得把缺失指标当作 0** 参与 SEI 计算。
  - **输入优先取证据包 `sei_inputs`**：`divergence_ratio`（主线 5 日涨幅符号与主力净流入符号相反的比例）、`relay_failed_ratio`（1 − 连板晋级率，`count_proxy`）、`break_rate`（取样板块炸板率均值）、`sector_turnover_share`（板块当日成交额 ÷ 当日两市成交额，同为当日口径）为确定性推导并附 `provenance`；`new_high_shrink_days` 由主线板块 K 线逐日 OHLCV 推导（缩量创新高天数），`low_position_spillover` 由全市场快照推导（低位扩散占比）；仅当源不可得或跨口径（如同花顺主源/兜底时东财封板质量炸板率 `break_rate` 不可跨口径替代）才列入 `unavailable` 并注明原因。
  - 结果给 `derivable_points`（可推导子项得分，满分 100：量价背离 40、接力风险 30、资金溢出 30）与 `sei_computable`。六项齐全时可达 100/100；同花顺口径下 `break_rate` 不可得扣 15 分，其余齐全时为 85/100；若再缺 `low_position_spillover`（-10）或 `new_high_shrink_days`（-20）等，按实际缺口继续扣减（如 75/55 分）。`sei_computable=false` 时**精确 SEI 仍不可计算**：报告必须写「可推导子项 X/100 + 缺口明细」，**严禁**用主观分值或可推导子项冒充完整 SEI 分数。
  - 分段区间（右闭左开 `lower < SEI <= upper`，首档额外包含 0）：`(0,30]`（另含 0）【动能充沛】；`(30,60]`【良性分歧】；`(60,80]`【动能严重衰竭/高低切确立】；`(80,100]`【全面退潮踩踏】。保证 0 分与 30.5 / 60.5 / 80.5 等连续浮点均落入唯一分档。
  - 输出 `components` 三项子分，并标注 `calibration_status=uncalibrated`：子项权重 (40/30/30) 与分档阈值 (30/60/80) 为经验设定、未经历史样本校准，报告不得表述为已验证阈值；累积 ≥30 日后用 `eval_tracker` 主线状态台账复核。
- 调用 `map_exhaustion_to_lifecycle` 校验 SEI 分档与生命周期是否自洽（如 SEI=55 属于 `(30,60]` 良性分歧档，与「分歧 / 高位分歧 / 强化 / 加速」自洽，不得同时标注「启动 / 退潮」；冲突示例：`sei=55 + 启动期` 应返回 `consistent=false`）；`consistent=false` 时报告须披露 `conflict_note` 并以证据更充分的一方为准。
- 生命周期内部统一使用规范状态 `启动/强化/加速/分歧/弱化/退潮`；新版报告词 `形成→启动`、`扩散→加速`，以及 `启动期`、`高位分歧`、`衰竭期` 等写法由 `normalize_lifecycle_state` 归一化后再比较（该函数可通过 `scripts/calculate.py normalize_lifecycle_state` 调用，`map_exhaustion_to_lifecycle` 内部也已自动归一化）；`无主线`/`证据不足` 与未知枚举不是生命周期状态，返回 `N/A`（`unavailable`），不得原样透传为 `complete` 或伪造 `consistent=false`。

### 5. 板块成交容量门槛审计 (`validate_sector_capacity`)
- 量化板块日成交额及占全市场总成交额比例；可选传入 `market_amount_baseline_yi`（两市成交额基准），按 `baseline / 10000` 同比缩放绝对额门槛，避免放量市固定阈值失去区分度；
- `mega_mainline`（超级主线，支持百亿中军趋势重仓）需**同时**满足份额 $\ge 4.0\%$ 与绝对额达标（默认 $\ge 180$ 亿，随基准缩放），不得按「份额或绝对额任一达标」放宽；
- 份额 $\ge 2.0\%$ 或绝对额达标判定为 `standard_mainline`（标准主力题材）；其余为 `micro_niche`（微型游击题材），强制剥夺主线中军评级，标注仅适宜轻仓快进快出。
- 板块成交额或两市成交额 ≤ 0（未知/缺失）时返回 `N/A`，不得把分母 clamp 成 1 亿来伪造超高份额。

### 6. 资金跷跷板对立外溢矩阵 (`map_capital_seesaw_matrix`)
- 当主线进入加速赶顶或分歧退潮时，自动推演 A 股典型资金跷跷板（科技 vs 防御红利、资源 vs 新能源、超短 vs 大盘中字头），锁定外溢承接蓄水池。
- **本矩阵是基于关键词的规则推演，不是证据**：默认输出 `evidence_status=unverified_rule_only`，报告不得表述为已发生事实；仅当传入对手板块当日实测表现（`counterpart_change_pct` / `counterpart_net_flow_yi`）时才标记 `verified` 并附实测证据。`matched_keywords` 用于披露命中的关键词便于审计。
- `current_mainline` 与 `current_lifecycle` 必填；空主线不得套用通用「红利防御」模板给出战术指令。

### 7. 板块资金迁移矩阵 (`calculate_rotation_migration`)
- 接收 T-4 至 T 逐日净流入排行，输出 `migration_matrix` 与 `persistence_ratio`，区分 `sustained_sectors`（持续流入的真正资金主线）与 `one_day_spike_sectors`（疑似单日爆量脉冲）；需 ≥3 个非空日，与覆盖率门槛一致。持续度分母为完整窗口（缺失日按未进入前列计），`one_day_spike` 为最新日新进且全窗口仅出现一次。

### 8. 资金轮动 4 种状态转移矩阵 (`calculate_rotation_state`)
- State 1 主线主升 / State 2 畏高切低 / State 3 避险防御 / State 4 冰点衰退；
- State 2 额外输出 `high_to_low_status`：传入 `low_position_inflow=True` 记 `confirmed`、`False` 记 `failed`、缺省为 `unverified`，用于区分「切低成功」与「切低失败后直接退潮」。
- 只有高位杀跌、未核验资金是否转向防御（`defensive_flow` 缺省）时，state_2/state_3 无法分流：返回 `status=partial` + `missing=["defensive_flow"]`，报告须披露该缺口。

---

## 五、报告输出模版

> 行文按公共契约《报告写法》与《结论分层与门槛说明》执行：用日常中文、先结论后依据，小标题直接写内容；不要照抄本文件里的口号式标题、emoji 或夸张词。

按以下结构输出完整报告（缺失维度标注 `N/A`）：

1. **首屏摘要卡（必须置顶）**：
   - 严格遵循公共 Agent 输出协议：结论、**时间基准（日期 + 星期 + 目标交易日，由 `trading_calendar.py` 生成）**、逻辑状态（轮动 State）、当前位置（主线生命周期）、置信度、覆盖率、数据状态、最大风险和下一步观察；同时附带 `next_actions`（穿透个股、查看证据、生成报告）。
   - 摘要卡下方补充四项，全部用短句：
     - **核心矛盾**：当前最重要的一组矛盾，例如“中期科技制造趋势较强，但短期个股赚钱效应弱、强势板块同步回撤”。
     - **已确认事实**：数据直接支持的事实，回指字段或日期。
     - **支持性推断**：基于事实的判断，写清依据链。
     - **待验证假设**：尚未确认的判断，写清验证条件；再列 1–2 条“什么证据会改变当前判断”。
   - `coverage`、`scored_weight` 与置信度不一致时，用一句话解释：数据覆盖率表示证据获取比例，评分权重表示进入量化评分的比例，置信度表示证据对结论的支持程度，三者不是同一个指标。
   - 同时输出机器可读 `summary_card`：`summary`、`time_basis`、`logic_health`、`structure_position`、`confidence`、`coverage`、`data_status`、`risk_flags`、`next_actions`。
2. **市场环境：指数趋势与个股赚钱效应分开写**：
   - 指数趋势：同一 5 日窗口的指数涨跌、均线位置与斜率、成交变化。
   - 个股赚钱效应：同窗口红盘率、涨跌家数、涨跌幅中位数、涨停与跌停变化；只有单日数据时明确标注“仅代表单日，不能代表近 5 日”。
   - 最后才合并成一句市场环境判断，并指出市场结构是普涨、普跌还是分化。
3. **板块强度与状态分类**：
   - 用表格列出：板块、5 日/20 日涨跌与相对基准、当日涨跌、均线/量能、容量（仅流动性）、内部广度、领涨结构、状态分类、主线阶段。
   - 内部广度或领涨结构缺失时填 `N/A`，并写明“仅指数层面，未验证内部广度和领涨结构”，不得把指数涨幅写成板块整体强势。
   - 容量只说明流动性和承载能力，不得写成主线地位或资金持续流入。
4. **主线候选与竞争格局**：
   - 分别列出主线候选、核心板块、扩散板块、竞争板块、核心股（无一致口径数据时 `N/A`）。
   - 逐条列出强化证据和衰退证据，回指数据字段或证据编号。
   - 给出当前阶段：形成 / 强化 / 扩散 / 分歧 / 退潮 / 无主线 / 证据不足。关键证据缺失时写“候选/待验证”，不得确认主线或退潮；无明确主线或关键证据不足写入“无主线 / 证据不足”，它们不是生命周期量化函数的可计算枚举（返回 `N/A`/`unavailable`）。
5. **强势回踩还是资金退潮**：
   - 用证据表核对回调量能、核心股表现、板块相对强度、内部广度、涨停溢价。
   - 只有单日回调证据时，结论只能写“短线分歧，是否转入退潮尚未确认”。
   - 输出资金跷跷板或高低切推演时，必须标注 `evidence_status`；规则推演只能写“待验证假设”，不得写成已发生事实。
6. **资金与未采用数据**：
   - 只有日期锚点一致、口径一致且覆盖达标的资金流才能参与资金持续性和轮动状态分析。
   - 日期或口径冲突、覆盖不足的资金流列入“未采用数据”清单，只写数据名称、问题和修复条件，不做资金偏好解读，也不进入观察条件。
7. **下一交易日观察计划：按竞价、盘中、收盘分层**：
   | 层级 | 观察对象 | 时间点 | 比较基准 | 判定条件 | 触发后动作 | 失效条件 | 阈值是否校准 |
   |---|---|---|---|---|---|---|---|
   | 竞价 | 具体板块或核心股 | 09:25 | 前一日竞价或5日均值 | 写清高开幅度、竞价金额比等可测字段 | 对应动作 | 对应失效 | 已校准/未校准 |
   | 盘中 | 具体板块或核心股 | 10:00 / 10:30 | 分时均线、5日线、同一时点成交额 | 写清有效跌破或承接确认 | 对应动作 | 对应失效 | 已校准/未校准 |
   | 收盘 | 具体板块 | 15:00 | 5日/20日线、5日均额、板块广度 | 写清状态确认条件 | 对应动作 | 对应失效 | 已校准/未校准 |
   - 只保留 1–2 组最高优先级观察，其他放入次要观察；没有经过历史验证的阈值（如红盘率 40%）必须标注“观察阈值，未校准”。
   - 竞价成交额、开盘 5 分钟成交额和全天成交额不得混用比较；每个时间层只和同口径基准比较。
   - 文末保留一句：回复 `诊断 [股票代码/名称]` 可继续穿透个股。
8. **数据来源与结论边界**：简述数据来源、日期锚点、覆盖率、量化分门禁和主要缺口，不写本地文件路径或内部命令路径。
9. **机器交接**：用户报告正文到此结束。Handoff JSON 作为单独的机器交接层放在最后输出且只出现一次，不在正文重复复述；落盘结果只写“已落盘”或 `emitted_only`，不输出本地文件路径。供盘前预测与个股诊断继承：

```json
{
  "report_type": "rotation",
  "as_of": "YYYY-MM-DD 15:00",
  "source_count": 0,
  "coverage": "0%",
  "scored_weight": "0%",
  "data_status": "ok | partial | unavailable",
  "coverage_band": "high | medium | low | insufficient",
  "confidence": "高 | 中 | 低 | 数据不足",
  "regime_namespace": "rotation-state-1-4",
  "market_regime": "State 2: 畏高切低/补涨",
  "primary_sectors": ["候选主线1", "老主线"],
  "watchlist": ["候选先锋代码", "中军代码"],
  "risk_flags": ["主线SEI分值与评级", "电风扇轮动预警/中军背离预警"],
  "next_triggers": [
    {
      "id": "TRG-0925-01",
      "trigger_type": "竞价强弱",
      "condition": "强势板块核心股竞价不弱于前一日同口径竞价，板块指数开盘不跌破5日线",
      "metric": "leader_auction_amount_ratio",
      "operator": ">=",
      "threshold": "1.0（观察阈值，未校准）",
      "deadline": "09:25",
      "status": "pending",
      "condition_above": "核心股竞价金额比>=1.2且板块指数高开，站上5日线",
      "action_above": "按强势延续处理，继续观察盘中承接",
      "condition_as_expected": "核心股竞价金额比0.9-1.1，板块指数平开附近",
      "action_as_expected": "等待10:00确认板块广度和成交承接",
      "condition_below": "核心股竞价金额比<0.9且板块指数低开跌破5日线",
      "action_below": "按短线分歧处理，取消追高计划",
      "invalidation_condition": "板块核心股开盘跌停或板块指数放量跌破20日线"
    }
  ]
}
```

---

## 六、交付与持久化

1. **交接摘要落盘与标准 Artifact**：调用 `python scripts/handoff_store.py write --stdin`（自动双写 rotation Artifact）。交接 JSON 必须显式带 `data_status` 与 `coverage_band`：缺失时镜像出的 rotation Artifact 恒为 `status=degraded` 并带 `gate_inputs_missing`，下游无法区分「真降级」与「没传字段」。
2. **可选战报长图**：用户要求生成卡片时，调用 `python scripts/generate_report_card.py --type rotation --json report.json`。
3. **战术结论评估台账（可选持久化）**：为让结论可被次日证伪，收盘复盘后执行 `python scripts/eval_tracker.py record-daily --date <T> --rotation-type <类型> --divergence-type <类型>` 落盘当日结论，次日用 `reconcile-tactics` 回填 `confirmed/failed/unverifiable`，再用 `report-tactics` 输出历史命中率（`unverifiable` 不计入分母；可判定样本 <20 时仅供观察）。台账不可用时标注 `evaluation_status=emitted_only`，不影响专业分析完成。
