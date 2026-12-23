# CHANGELOG (更新日志)

## [v8.1.19] - 2026-12-23

### 🧭 轮动与复盘口径修复

- **板块轮动研判链条与门禁一致 (`sector-rotation`)**：重构轮动研判链条并统一报告写法（`eb0671d`），修复轮动门禁与计算口径不一致问题（`f8a0996`）。
- **每日复盘与数据层口径加固 (`daily-review` / `marketgraph-mcp`)**：修复复盘口径、证据包候选与日期门禁（`0d6fc63`），以及数据层与计算评估口径缺陷（`2283f81`）。

### 🧹 代码质量、文档与异常处理清理

- **注释与文案标准化**：精简 README 说明（`011b6dd`）；将代码注释、docstring 与文档中的变更历史叙述改写为现在时反事实与当前契约；补充 `report_card` 模块头及关键持久化/校验/计算函数 docstring（`22e3671`）。
- **死参数清理与异常收窄**：移除 `calculate_auction_traffic_light` 无调用方的死参数 `index_amount_ratio`；收窄 `scripts/auction_capture.py`、`scripts/build_workbuddy_package.py`、`scripts/report_card/common.py`、`mcp/marketgraph-mcp/marketgraph_mcp/{cache,symbols}.py` 中的静默 `except Exception:`；同步 `prompts/` 与 5 个产品 Skill 副本，全量 638 项单元测试及各项门禁通过。
- **仓库卫生**：在 `.gitignore` 中忽略本地工程审计 Skill 目录（`06f1331`）。

## [v8.1.18] - 2026-12-17

### 🚀 同花顺主源化与全行业映射核验

- **板块资金流默认切为同花顺主源 (`fetch_sector_fund_flow`)**：主源 `_fetch_ths_sector_fund_flow` 绕开东财 `push2 clist` 高频限流，`days=1` 或本地 `ths_industry` 快照凑齐 `days` 时标 `ok`，历史不足时显式 `partial`；东财与新浪按序退居备源并标注降级来源；缓存键升级为带日期段的 `make_cache_key`。
- **板块 K 线优先同花顺原生 & 纠偏 `THS_SECTOR_MAP` (`fetch_sector_kline`)**：经 `bk_881xxx/01/last.js` 逐一实测核验重写 `THS_SECTOR_MAP`，修复多处串号与无效代码（如 `电池→881281`、`燃气→881146`、`光伏设备→881279`、`电力→881145`、`钢铁→881112`、`工业金属→881168`、`贵金属→881169`、`计算机设备→881130`、`白酒→881273`、`多元金融→881283`、`电网设备→881278`），并支持资金流动态同步 `_THS_DYNAMIC_CODE_MAP`；中文板块名与 `THS_` 代码优先直连同花顺（同步过滤盘前空成交额占位行，保留 3/5/10 日成交额斜率）；显式 `BK` 代码与东财细分子行业保持回退兼容。
- **历史两市成交额切为同花顺指数日 K (`fetch_ths_index_daily`)**：`fetch_market_sentiment` 历史分支与 `_historical_turnovers_from_index` 默认优先采用同花顺上证 `zs_1A0001` + 深证综指 `zs_399106` 补全历史两市成交额，超窗口或不可用时自动回退东财日 K 备源。

### 🧭 轮动四层输入补齐、SEI 补格与同花顺口径加固

- **四层判定输入随证据包下发 (`get_rotation_context`)**：新增 `timeframe_inputs`（Layer 1：`duration_days` 取主线 `days_since_20d_low` / `above_ma20_days`，`trend_ma20_slope` 取 SHCI `ma20_slope`）、`rotation_effectiveness_inputs`（Layer 2：异动板块数、领涨成交占比、涨停聚集度、两市量比）、`leader_core_inputs`（Layer 3：中军趋势、净流入、龙头状态与高度）、`migration_rankings`（Layer 4 逐日排行，优先远端历史、回退本地同口径快照）、`rotation_state_inputs`（Layer 4：核心成交占比、连续阳线、涨停数、防御流向）。可推导项自动填值并注明来源，`catalyst_scope` / `inner_up_ratio` / `high_level_selloff` 等无公开源项显式列入 `unavailable`，不得用相近指标替代。
- **SEI 补出两格**：`new_high_shrink_days` 由主线板块 K 线逐日 OHLCV 推导（`_sector_derived_metrics`，东财与同花顺原生 K 线共用），`low_position_spillover` 由新增 `fetch_full_market_snapshot` 全市场快照推导；`calculate_sei_inputs` 接收两项新参数并按实际缺失动态生成 `unavailable_reasons`，`derivable_points` 可由 55/70 提升到 75（同花顺口径缺 `break_rate`）或 100（六项齐全）。东财全市场个股列表限流时快照显式 `unavailable`，不估算。
- **同花顺口径隔离与校验**：同花顺资金流使用 `THS_` 原生代码与 `ths_industry` 口径，主线板块 K 线走同花顺原生板块日K（`d.10jqka.com.cn`），并输出 `taxonomy_validation`（`fund_taxonomy` / `kline_taxonomy` / `consistent` / `mode` / `mismatched`）；东财口径下资金流与 K 线板块名不兼容时拒绝该板块并给出 `taxonomy_mismatch`，不再静默取错板块；修复 `dominant_sectors` 仅首个板块带 `leading_stock` 的串位问题；`STATIC_SECTOR_MAP` 移除误映射的 `电池/锂电池 → BK1033`（东财实为燃气）。
- **本地按日资金流快照缓存**：收盘后（≥15:00）自动落盘当日同口径资金流快照（`~/.stock-prompt/cache/sector_fund_flow/{date}.json`，保留 30 天），`days>1` 时按同口径合并补齐历史并输出 `observed_dates` / `history_days_requested` / `history_days_observed` / `history_status`；覆盖率按实际观测天数计算。
- **资金流响应补字段**：`active_sectors_count` / `active_sectors_definition` / `date` 与 `defensive_flow` / `defensive_net_inflow_billion` 防御流向摘要；`fetch_market_sentiment` 在全市场快照可用时补 `extreme_loss_inputs.big_face_count`。

### 🧠 盘前推演确定性增强与 daily-review 边界收口

- **贝叶斯证据簇相关性折扣 (`bayesian-posterior-v3`)**：`likelihoods` 支持 `cluster=E1/E2/E3/E4`；E1/E2 同向强信号（主导态似然比均 >1.5）时对较弱一簇做 `lr ** 0.6` 衰减；90% 单状态上限必须包含 E4 且方向一致有效独立簇 ≥3，E1/E2 同向合计只计 1.5 个簇；未标注簇标签的历史调用不能解锁 90% 上限。
- **Regime 量化分类 (`classify_market_regime`, `market-regime-quant-v1`)**：消费 `get_preopen_context` 的 T-1 MA5/MA20、量能比、真实炸板率、红盘率与跌停家数，为 S0–S6 打匹配分；跨大类低分差跳变时维持昨日 Regime 并输出 `regime_transition_warning`，非滞回且 top2 分差 <15 时按 0.7/0.3 软混合先验。`get_preopen_context` 新增 `payload.volume.ratio_5d`（T-1 两市成交额 / 前 5 日均量）。
- **透支审计联动 (`opportunity-preopen-v3` / `auction-traffic-light-v3`)**：`calculate_opportunity_score` 接受 `exhaustion_level`，`high` 时乘 0.75 并封顶 60；`calculate_auction_traffic_light` 在绿灯剧本 A 下遇 `high` 自动降级为「禁止竞价/开盘追高，仅限分歧回踩 S1 或 Pivot 承接低吸」，输出 `scenario_downgraded=true`。
- **9:25 竞价重试与 ⚪ 归因**：新增 `scripts/auction_capture.py`（09:25:05/15/30 阶梯重试，09:25:45 截止）；新增 `resolve_auction_capture` 纯函数与 `eval record --market-phase auction --abort-reason API_TIMEOUT|FIELD_MISSING|MARKET_EXTREME`。
- **daily-review 边界收口与提示词审计**：《次日实战全局仓位总控预算卡》豁免个性化仓位限制；情绪分按可得分项权重归一化并返回 `normalized_from_weight`，采用「分项合计 → 撕裂扣分 → 统一封顶 min(当前分,60)」；`reconcile_watchlist_triggers` 新增 `phase="auction" | "close_review"` 阶段锁；公共契约、工具配方、Handoff Schema 与打包人设全面同步对齐；全量测试与各项一致性门禁全绿，版本 8.1.18，MCP 2.6.0。

### 🧰 仓库维护质量门禁：Prompt 审计、最小检查集与测试可靠性

- 新增内部维护 Skill `repo-prompt-audit`：统一 Prompt/文档的事实核对、生成物所有权、公开内容检查和 `references/` 读取时机规则；不进入产品注册表与 WorkBuddy 发布包。
- 新增内部维护 Skill `repo-pre-push`：按改动面选择最小检查集，明确临时目录、平台差异、编码、日期注入、子进程和清理的可靠性要求。
- 新增 `scripts/check_prompt_contract.py`：检查失效计算函数/脚本引用、过期规则文案、references 阅读顺序与 Prompt/Skill 体量预算，并附正反例测试。
- 五个产品 Skill 顶部新增“执行前阅读顺序”，明确公共契约、工具配方、数据/诊断参考与报告卡示例的读取时机；清理历史实现叙述。
- WorkBuddy 发布包改为按产品 `plugin.json` 技能清单打包，内部维护 Skill 不进入用户包；同步修复 Windows CLI 测试的 UTF-8 子进程环境。

## [v8.1.17] - 2026-12-15

### 🧹 移除个股诊断的股权质押要求

- 公开网关无「控股股东质押/其持股」批量来源，该排雷项长期只能输出 `N/A` 并制造噪声，
  按需求整体移除：个股诊断 SKILL 与诊断规则不再要求「质押双比例」；`data-contract` /
  `tool-recipes` / `report-card-schema` / 示例中的质押引用同步清理。
- 报告卡：`pledge_details` 从 `REQUIRED_FIELDS["stock"]`、Schema `required` 与属性、
  parity 预期中移除；校验器不再要求两类质押比例。
- MCP `company_quality` 的 `uncovered_risks` 与风险说明移除「股权质押」。
- README「数据边界」章节删除该行。
- 全量 554 项测试全绿，prompt / 契约 / 安装 / Schema / 版本门禁通过。

## [v8.1.16] - 2026-12-10

### 🧩 SEI 最后一公里：板块成交额占比与「可推导子项」披露

- **板块当日成交额接入 (`fetch_sector_fund_flow`)**：请求字段补 `f5` / `f6`，板块条目与资金流榜单
  新增 `turnover_billion`（亿元）。上游不返回 `f6` 时为 `None` 并按缺失处理，
  **不得用净流入额或 5 日均额替代**（后者属跨口径）。
- **`sector_turnover_share` 可推导 (`calculate_sei_inputs`)**：新增 `leader_turnover_yi` /
  `market_total_amount_yi`，按「主线板块当日成交额 ÷ 当日两市成交额」计算，并将口径写入 `provenance`
  （同为当日口径）。轮动证据包同步抓取当日两市成交额并记录 `sei_inputs_source`。
- **新增 `derivable_points`（可推导子项得分）**：满分 100（量价背离 40 / 接力风险 30 / 资金溢出 30），
  当前公开源下通常可达 70/100（缺缩量创新高 20 + 低位扩散 10）。`sei_computable` 仍按「六项齐全」
  严格判定，`degradation` 明确「不得用可推导子项冒充完整 SEI」。
- **`unavailable` 改为按实际缺口动态生成**：拿到成交额占比后该项不再列为缺失（此前静态列全三项，
  会把已推导项误报为不可得）。
- **README 新增「数据边界」章节**：显式列出昨涨停溢价、股权质押双比例、大面家数、缩量创新高天数、
  低位扩散占比、板块当日成交额与席位身份这 7 类公开网关盲区，说明其影响的结论与替代口径，
  避免被误判为 bug。
- **修复 `collect_sentiment_raw_inputs` 的 `scored_weight` 提取 bug**：全部指标缺失时 `subscores.value`
  为字符串 `"N/A"`，`.get()` 抛 `AttributeError` 并被外层 `except` 覆盖成 `detail=AttributeError`，
  掩盖了真实的分项结果（v8.1.14 引入）。现按类型判断，全缺失时如实返回 `unavailable` + `scored_weight=null`。
- **测试网络护栏**：`tests/__init__.py` 拦截非本机 socket 连接，任何遗漏 mock 的用例会立即报错而不是
  静默降级为 `None`（此前轮动用例在跑真实接口，全量耗时 40s → 护栏后 23s）。
- **测试**：`tests/test_sei_inputs.py` 扩至 10 项（成交额占比同日口径、单边缺失、可推导分覆盖），
  `tests/test_sentiment_raw_inputs.py` 补 `N/A` 提取回归用例，全量 549 项测试全绿（43 模块），版本 8.1.16。

## [v8.1.15] - 2026-12-10

### 🔍 sector-rotation / stock-analysis 深度审计：SEI 输入供给与调试入口修复

- **轮动证据包补 `sei_inputs`（`mcp/marketgraph-mcp/server.py` + `tools/calculations/sector.py`）**：
  - 审计发现主线衰竭指数 (SEI) 客观推导需要 6 项输入，而 `get_rotation_context` 原先**一项都不提供**，
    `calculate_sector_exhaustion(auto_derive=True)` 恒为 `N/A`，报告只能凭主观打分；
  - 新增 `calculate_sei_inputs`：确定性推导 `divergence_ratio`（主线 5 日涨幅符号与主力净流入符号相反的比例）、
    `relay_failed_ratio`（1 − 连板晋级率，`count_proxy`）、`break_rate`（取样板块炸板率均值），
    并附 `provenance`；`sector_turnover_share` / `new_high_shrink_days` / `low_position_spillover`
    因无公开批量来源保持 `null` 并写入 `unavailable_reasons`；
  - 输出 `sei_computable` 与 `degradation`：`capital_spillover` 依赖成交额占比，缺失时**只能输出定性衰竭等级
    与已得子项，不得输出精确 SEI 分数**；轮动证据包同步抓取今日/昨日天梯与主线板块封板质量用于推导。
- **MCP 本地调试入口修复（`--test get_stock_diagnostic_context`）**：原先只传 symbol，丢弃 `benchmark` 与
  `sector`，导致本地永远只能复现 `reduced` 模式；现透传，可直接复现 `full` 模式（实测 300308 + 通信设备）。
- **文档**：sector-rotation SKILL 明确 SEI 输入来源与降级口径、`intraday_incomplete` 实际位于
  `coverage_audit`；配方新增 `calculate_sei_inputs` 行；公共契约补充 SEI 输入供给条款。
- **测试**：新增 `tests/test_sei_inputs.py`（7 项），全量 545 项测试全绿（43 模块），版本 8.1.15。

## [v8.1.14] - 2026-12-10

### 🔗 实盘验证驱动的数据供给修复：情绪原始指标、指数窗口与口径降级说明

- **收盘证据包补 `sentiment_raw_inputs`（`mcp/marketgraph-mcp/server.py`）**：
  - 2026-12-10 盘中实盘验证发现：只有红盘率与炸板率可得，情绪五项分权重仅 **45% < 70% 门禁**，
    情绪总分恒为 `N/A` → 仓位预算无 `sentiment_total` → SKILL 要求必须输出的《次日实战全局仓位总控预算卡》
    在真实数据上从未成功生成；
  - 新增 `collect_sentiment_raw_inputs`：`volume_dev` 由前 5 个交易日成交额回补推导——主源为沪深指数日K成交额
    （2 次调用覆盖全部历史日，`fetch_em_index_daily`），主源整体不可用时才退化为逐日情绪包串行回补（单次重试），
    并在 `provenance` 记录实际来源与失败日期；主源最多重试 3 次（0.6s/1.2s 退避），仍缺的日期再逐日补缺，
    实测并发 5 路情绪包会触发东财限流，故全程串行；缺少 3 个以上样本时 `volume_dev` 保持 `None`，权重回落到 65%
    并如实降级（不估算、不补零）；
    `promotion` 由今日与昨日连板天梯推导（`basis=count_proxy`），`premium` 因公开网关无批量接口保持 `null`
    并写入 `unavailable_reasons`；四项可得后权重 **80%**，越过精确评分门禁；
  - 证据包同时给出 `subscores`（复用 `calculate_sentiment_subscores`，MCP 与纯函数单一口径）与
    `provenance`（样本日期、失败日期、公式版本），`data_status` 随可得项数降级。
- **新增两个确定性纯函数（`tools/calculations/market.py`）**：
  - `calculate_volume_deviation`：当日成交额相对前 N 日均量偏离，不足 3 个有效样本返回 `N/A`；
  - `calculate_promotion_rate`：`Σ今日(n+1 板)/Σ昨日(n 板)` 计数近似，输出 `basis=count_proxy` 与
    `basis_note`，明确「非逐只跟踪昨日涨停股」，不得表述为逐股晋级率。
- **指数默认窗口 5 → 21（`fetch_index_kline`）**：默认 6 根 K 线时 `atr14`/`ma20` 必然为 null，
  盘中原子路径拿到全空技术指标、日内 R1/S1 不可用；现默认 21 根，Schema 默认值与描述同步。
- **板块封板质量降级说明（`fetch_sector_limit_quality`）**：东财板块表不可用时返回
  `sector_taxonomy_available=false` 与说明——资金流可能已降级为 `ths_industry` 口径，两者板块名体系不兼容，
  不得用同花顺板块名反推东财封板质量，也不得用全市场炸板率替代。
- **测试与文档**：新增 `tests/test_sentiment_raw_inputs.py`（18 项）；daily-review SKILL / 配方 / 公共契约
  明确原始指标来源与 80% 权重口径；README MCP 表格同步；全量 538 项测试全绿（42 模块），版本 8.1.14。

## [v8.1.13] - 2026-12-10

### 🧾 审计收口：概率口径去歧、点位有效率三态化与推演交接门禁

- **利好透支审计去掉了无消费方的标量似然加成 (`tools/calculations/market.py`)**：
  - `assess_catalyst_exhaustion` 升到 `catalyst-exhaustion-v3`，不再输出 `bayesian_adjustment`
    （`up_likelihood_bonus` / `up_likelihood_penalty` / `neutral_bias`）。标量加成没有到
    `{up, side, down}` 三态乘子的可复算换算口径，历史上也没有任何消费方，只会诱发模型自行
    换算造成概率口径漂移；
  - 改输出 `suggested_action`（`avoid_chasing` / `follow_opportunity` / `wait_for_confirmation`）
    与 `probability_adjustment: null` + `probability_adjustment_note`，明确「概率调整须在
    `calculate_bayesian_posterior` 的 `likelihoods` 中显式给出三态乘子」。
- **R1/S1 点位有效率三态化 (`tools/agent_tools.py`)**：
  - 新增 `point_checks`（`r1` / `s1` 各自的 `status` / `level` / `observed`）与
    `point_checks_summary`（`verified` / `unverifiable` / `touched` / `hit_rate`）；
  - 缺预测点位或收盘 `high`/`low` 时判 `unverifiable`，**不计入有效率分母**；分母为空时
    `hit_rate` 为 `null` 而非 `0%`。历史实现把「无法核验」算成「未触及」，系统性低估点位有效率；
  - 兼容字段 `r1_touched` / `s1_touched` 保留，取值改为 `True` / `False` / `None`；
    评估公式版本升至 `prediction-evaluation-v2`。
- **盘前推演交接同样强制 `review_delta` (`scripts/handoff_store.py`)**：
  - `REVIEW_DELTA_REQUIRED_TYPES = {daily, prediction}`：盘前推演最需要声明「较上次变化」
    （昨日收盘结论与触发器的确认/证伪）；`rotation` / `stock` 仍不强制，读取路径保持宽松；
  - market-prediction SKILL 交接模板补 `review_delta`，配方同步「不输出概率加成」的口径。
- **契约与文档**：公共契约明确点位有效率三态定义与 `review_delta` 强制范围；新增
  `tests/test_point_check_three_state.py`，并补催化剂透支、推演交接门禁用例，全量 520 项测试全绿。

## [v8.1.12] - 2026-12-09

### 🧭 跨 Skill 一致性收口：Router、时间基准、partial 策略与 Handoff 门禁

- **Router (`stock-research-router`)**：收盘复盘窗口由 15:00–18:00 统一为 15:00–21:00（21:00 后按意图唤醒），Phase 5 补月末轮动；首屏补时间基准与 `summary_card`；硬门禁措辞改用规范生命周期（退潮/加速）。
- **首屏协议**：stock-analysis / stock-research-router 补齐“时间基准 + `summary_card`”；daily-review 补 `summary_card`；`test_agent_output_contract` 扩到五个 Skill 强制校验。
- **partial 数据策略统一**：
  - `get_preopen_context` / `get_close_review_context` 的 `sentiment` partial 保留用于定性并标 `sentiment(partial)`，精确评分仍禁用；
  - `get_stock_diagnostic_context` 的 `company_quality` partial 保留并标 `company_quality(partial)`。
- **Handoff 门禁**：daily SKILL 与 stock tool-recipes 的交接示例补 `data_status` / `coverage_band`；契约措辞改为“建议显式给出，缺失则镜像 degraded 且带 gate_inputs_missing，不阻断落盘”。
- **个股战报卡**：新增 `time_basis` / `data_status` 必填与覆盖率门禁；渲染层补时间基准/数据状态行。
- **MCP 一致性**：`get_rotation_context` 的 `sector_count` dispatch 收紧到 5–30；`get_sector_fund_flow` 在 dispatch 层校验 `days>1` 时 count≤12；stock context 自动从涨停天梯补 `limit_up_streak`、从板块资金流领涨股补 `sector_role`，并回显来源。
- **健壮性**：`calculate_relative_strength` 非数值直接收益返回 `N/A`；`calculate_price_position` 均线/ATR 非数值返回 `N/A`；`calculate_wyckoff_features` 非数组返回 `N/A`；SEI 的 `auto_derive` 标注为历史兼容参数。
- **文档**：`docs/TESTING.md` 更新为 40 模块 / 511 用例；版本 8.1.12，MCP 2.5.5。

## [v8.1.11] - 2026-12-09

### 🔍 stock-analysis 全链路审计：硬门禁、自动分型与输入纪律

- **战术硬门禁 (`tools/calculations/stock.py`)**：
  - `validate_stock_hard_gate` v3：`sector_lifecycle_state` 先经 `normalize_lifecycle_state`，`退潮/退潮期/retreat` 与 `加速/加速期/acceleration` 均可正确拦截；`blocked_reason` 与 `sector_lifecycle_canonical` 同步输出；
  - 修复 `kline_count` 旧参数因 `shortcut_mode` 强制 `not_st` 导致满数据股票也被判失败：仅 `is_st=true` 拦截，缺省记 `st_status=unverified`。
- **自动分型与证据 (`mcp/marketgraph-mcp/server.py`)**：
  - `archetype_hints` 回显 `sources`（caller / derived_quote / derived_weekly / derived_ma_alignment / derived_longhubang_org_seats / derived_financial / derived_cashflow_per_share），caller 标签明确未经 MCP 核验；
  - 从日线均线排列、龙虎榜「机构专用」净买入、财务摘要与每股经营现金流补充分型证据；仍无证据时输出 `archetype_hint_required` 与 `archetype_evidence` 缺失；
  - `kline_structure` 精简视图新增 `recent_60_bars`（60 根 OHLCV），供模型独立判定交易区间；
  - 威科夫未收到 `range_days` 时保持 `partial` 并披露 `wyckoff_range_days_source=not_provided`，不得用 `trading_range_60d` 标签冒充已确认区间；
  - 新增 `date_consistency`（quote / kline / benchmark / sector 截止日）与 `full_mode_requires_sector` 提示。
- **输入纪律 (`tools/calculations/stock.py`)**：
  - `validate_position_context`：成本价必须 >0，持仓状态下仓位比例必须 >0；
  - `calculate_chip_structure`：获利盘/集中度/上方密度必须在 0–100；
  - `calculate_dynamic_trailing_stop`：必须提供正数 `current_price`，`highest_price` 缺省用现价，不再生成“最高价 0、回撤 -100%”的保护位；
  - `classify_stock_archetype`：数值字段类型/范围校验，非法输入返回 `invalid_*` 而非 `TypeError`；
  - `calculate_price_position` / `calculate_risk_reward`：价格、成本、失效位必须为正数，目标位必须为数组。
- **战报卡 (`scripts/report_card/validation.py`)**：
  - 新增 `archetype ↔ model_selected` 一致性、`logic_health` / `structure_timing` 枚举、`company_risk_status=高/极高` 的逻辑健康度上限、`coverage 70–84%` 的置信度上限、`coverage<70%` 必须数据不足、`event` 模式不得 applicable、7 组覆盖率名称校验。
- **文档**：SKILL/tool-recipes/archetype-models 修正函数名、payload 字段名、`sector` 对 full 模式必填、`range_days` 来源与 `is_st` 用法。
- **测试**：新增 `test_stock_analysis_strictness.py` 与个股卡一致性用例；全量单测通过。

## [v8.1.10] - 2026-12-09

### 🌇 daily-review 强势板块链路：partial 保留、封板质量分级与量价输入补齐

- **收盘证据包 (`mcp/marketgraph-mcp/server.py`)**：
  - `sector_fund_flow` 的 `partial`（同花顺兜底）保留 `top_gainer_sectors` / `top_fund_flow_sectors` / `top_outflow_sectors` 用于定性分析，新增 `sector_fund_flow_status` 与 `sector_taxonomy`；不再整块丢弃，历史日期仍受日期门禁约束；
  - `mainline_limit_quality` 分级：只有 `data_status=ok` 且 `seal_quality_q` 非空才作为可评分 Q；`partial` 进入 `mainline_limit_quality_partial`，`no_q`（触板<3 家）进入 `mainline_limit_quality_no_q`，并输出 `mainline_limit_quality_status` / `coverage`；
  - 涨幅榜前 2 的 Q 全部不可用时回退净流入榜前 2，`mainline_limit_quality_basis` 记录最终口径；
  - 新增 `mainline_sector_kline`（`amount_ratio_1d` / `avg_amount_5d_billion` / `ma5/20/60` / `net_inflow_billion` / `core_trend_hint`）与 `capital_continuity_inputs`，为资金延续与中军/龙头背离提供确定性输入；
  - `sector_taxonomy` 非东财口径时写入口径差异冲突，禁止把同花顺板块名与东财封板质量直接拼接。
- **计算层 (`tools/calculations/sector.py`)**：
  - `calculate_capital_continuity` 新增 `usable_for_opportunity`：缺 `amount_ratio` 或板块炸板率样本 <3 时标记 false，明确不得送入收盘机会分。
- **Skill / 配方 / 战报卡**：
  - daily-review SKILL 与 tool-recipes 补 partial 资金流、Q 分级、`capital_continuity_inputs` 与“不得用净流入占比冒充 amount_ratio”规则；
  - 日线战报卡 `mainline` 表新增六列语义校验：板块名、涨幅百分比、涨停家数、净流入、Q 数值（或 N/A）、生命周期枚举。
- **测试**：新增 partial 资金流保留、partial/no_q Q 隔离、涨幅榜→净流入榜回退、板块量价输入与主线表校验用例；全量单测通过。

## [v8.1.9] - 2026-12-09

### 🔄 sector-rotation 严格化：缺参 N/A、partial 资金流保留与日权重覆盖率

- **计算层去除乐观默认值 (`tools/calculations/sector.py`)**：
  - `calculate_leader_core_divergence` v2：`core_trend` / `core_net_flow` / `leader_state` / `leader_height` / `inner_up_ratio` 五项必填，未知枚举拒绝；空调用不再返回「中性/健康共振」；
  - `resolve_rotation_timeframe` v2：三项必填，不再默认判「季度趋势大主线」；
  - `calculate_sector_exhaustion` v3：客观推导要求六个原始指标齐全，缺任一即 `N/A`，不再把缺失指标按 0 计入；
  - `validate_sector_capacity` v3：板块/两市成交额 ≤0 返回 `N/A`，移除 `max(...,1.0)` 分母放大；
  - `map_capital_seesaw_matrix` v3：`current_mainline` / `current_lifecycle` 必填，空主线不再套通用模板给指令；
  - `calculate_rotation_state`：`defensive_flow` 缺省时 state_2 返回 `partial` + `missing`，不冒充已分流；
  - `calculate_rotation_migration` v2：持续度分母改为完整窗口（缺失日按未进入前列），单日爆量在 3 日窗口也可判定；
  - 板块名统一 strip，避免同名板块因空格分裂。
- **轮动证据包 (`mcp/marketgraph-mcp/server.py`)**：
  - 指数/广度按「最近已完成交易日」锚定，盘中剔除当日未完成 bar，并输出 `requested_date` / `date_consistency`；盘中调用强制 `partial` 且量化分闸关闭；
  - `sector_fund_flows` 的 `partial`（同花顺兜底）保留用于定性分析，但按 1 日历史计入覆盖；`days>1` 时 `sector_count` 自动截断至上游上限 12 并披露；
  - `coverage_audit` 由分块计数升级为 **日权重覆盖**：`days_observed` / `weighted_coverage_pct`（T-4..T 计划权重）/ `mainline_coverage_pct`（≥50%）/ `intraday_incomplete`；门槛同时要求 `days_observed >= min(3, days)`；
  - 主线块覆盖不足 50% 或盘中未完成时禁止精确量化分；`_describe_ma_alignment` 不再在缺 ma60 时误报「跌破 60 日线」。
- **Skill 与战报卡**：
  - SKILL 首屏补「时间基准」与 `summary_card`，覆盖率段落改为日权重 + 主线块覆盖口径，明确 partial 资金流可用于定性；
  - 轮动战报卡新增 `time_basis` / `coverage` / `data_status` / `confidence` / `sei_score` 必填，并校验 5 日表日期序列、SEI 三项合计与 `sei_score`；
  - 修正示例中 `sentiment_5d` T-1 日期错写（9月3日→9月2日）与情绪分 30/31 不一致；交接配方补 `data_status` / `coverage_band`。
- **诊断与安装健壮性**：
  - `mcp_registration.handshake_probe` 与 `update_manager` 子进程输出改为 UTF-8 解码，修复中文 Windows 下 GBK 解码导致握手/更新检查误判；
  - `doctor.py` 在 Windows 按 ACL 口径报告状态目录权限，不再因目录恒报 `0o777` 误报「需收紧」；安装器盘前窗口文案同步 08:30–09:25。
- **测试**：新增 `test_sector_rotation_strictness.py` 与轮动上下文日期/覆盖/partial 用例，战报卡日期与 SEI 自洽用例；全量单测通过。

## [v8.1.8] - 2026-12-09

### 🌅 market-prediction 全链路修复：T-1 锚定、缺参 N/A 与盘前卡门禁

- **盘前证据包锚定 T-1 (`mcp/marketgraph-mcp/server.py`)**：
  - 新增 `_preopen_anchor_date`：情绪/天梯统一使用「最近已完成交易日」；当日未完成 bar 由 `_restrict_index_result` / `_restrict_breadth_result` 剔除（`count=21` 保证剔除后仍有 20 根），锚点无法核验时不取情绪/天梯，不再回退今天；
  - 信封新增 `requested_date` 与 `date_consistency`（indices / sentiment / ladder_summary / breadth），日期不一致或无法核验的子块按缺失处理并写入 `conflicts`；
  - `ladder_summary` 透传 `date`；`fetch_limit_up_ladder` 空池不再返回 `ok/0`（非当日或当日 09:30 前一律 `unavailable`），并拒绝晚于当前日期的查询；
  - `fetch_market_sentiment` 盘前空池返回 `unavailable` + `market_not_open`；0 触板时 `exact_break_rate` / `market_broad_status` 为 `None`，不再由 0/0 推出「良性分歧」。
- **纯函数去除乐观默认值 (`tools/calculations/market.py`)**：
  - `assess_catalyst_exhaustion` v2：`catalyst_level` / `yesterday_gain` / `expected_gap` / `consecutive_up_days` 必填，缺任一 `N/A` 且不输出 `bayesian_adjustment`；
  - `calculate_auction_traffic_light` v2：`index_gap` / `leader_gap` / `leader_amount_ratio` / `nuclear_count` 必填，缺参 `N/A`；未使用的 `index_amount_ratio` 标记为历史兼容参数；
  - `calculate_opportunity_score` / `calculate_sentiment_opportunity_score` v2：`coverage` 必填，漏传或 <70% 返回 `N/A`，不再默认 100%；
  - `calculate_bayesian_posterior` v2：先验必须为合法三态分布（100±0.05 或 1±0.0005），非法输入拒绝而非静默归一化；
  - `reconcile_watchlist_triggers`：`met=false` 记 `failed`，`abandoned` 仅表示主动放弃，新增 `expired` 计数，与公共契约枚举对齐。
- **Skill 与战报卡**：
  - 首屏摘要卡补「时间基准」行与机器可读 `summary_card` 字段；
  - 盘前窗口统一为 08:30–09:25（AGENTS / Router / SKILL / README / 战报卡），消除 09:15–09:25 空窗；
  - 明确昨涨停溢价 `leader_premium` 公开网关无直接接口，缺失时情绪机会分 `N/A`，删除配方中凭空写的 80 分；
  - 盘前战报卡新增 `time_basis` / `coverage` / `data_status` / `confidence` / `probabilities` 必填与自洽校验（概率合计、覆盖率↔数据状态、风险等级枚举），与收盘卡同等严格。
- **诊断与安装健壮性**：
  - `mcp_registration.handshake_probe` 与 `update_manager` 的子进程输出改按 UTF-8 解码（中文 Windows 默认 GBK，会把服务端中文工具描述解成 `UnicodeDecodeError`，使握手与更新检查误判失败）；
  - `doctor.py` 在 Windows 以 ACL 口径报告状态目录权限，不再因目录恒报 `0o777` 误报「需收紧」；
  - 安装器盘前窗口文案同步为 08:30–09:25。
- **测试**：新增/更新盘前 T-1 锚定、空池语义、缺参 N/A、覆盖率门禁、概率分布校验与触发器 `failed` 回归用例；全量 477 项单测通过。

## [v8.1.6] - 2026-12-08

### 🩺 daily-review 全链路审计修复：日期一致性、确定性口径与闭环门禁

- **收盘证据包禁止跨日拼接 (`mcp/marketgraph-mcp/server.py`)**：
  - `get_close_review_context` 新增日期一致性门禁：`date_str` 与子块真实日期不一致或无法核验时，该子块按**缺失**处理并写入 `missing` / `conflicts` / `date_consistency`，信封新增 `requested_date`；历史日期复盘不再把最新交易日的指数/广度/资金流拼进历史情绪与天梯；
  - 指数窗口由 `count=2` 扩到 `25`，`atr14` / `ma5` / `ma20` 与真实 20 日高低恢复可用；`high_20d` / `low_20d` 新增 `extreme_window_bars` / `extreme_window_is_20d` / `extreme_window_note`，窗口不足时不再冒名 20 日极值；
  - 指数每日行补 `open` / `high` / `low`；新增 `index_candle_audit`（`calculate_fake_positive_candle` 输出）与 `divergence_inputs`（撕裂指数全部入参）；
  - 修复 `index_latest_date` 与冲突检测读取生产端不存在的顶层 `date` / `change_pct`（两个死分支）；冲突阈值与 `calculate_market_divergence_index` 统一为同口径；
  - `mainline_limit_quality` 改为优先取**涨幅榜**前 2（新增 `mainline_limit_quality_basis`），并补 `top_gainer_sectors` / `top_outflow_sectors` / `sector_taxonomy`；
  - `fetch_market_sentiment` 聚合跌停池封单资金与核按钮近似家数（`extreme_loss_inputs`），partial 时保留已成功字段并列出 `missing_fields`；`fetch_market_breadth` 标注中位数精度（1% 分桶插值 ±0.5%）；
  - 全站时间戳与「是否当日」判断改用 `Asia/Shanghai` 时钟（`_now_cn`），不再把服务器本地时间硬标 `+08:00`。
- **纯函数去除乐观默认值与口径补齐 (`tools/calculations/`)**：
  - 新增 `calculate_sentiment_subscores`（情绪五项分唯一确定性映射）与 `calculate_fake_positive_candle`（假阳线与日内回落幅度，占昨收百分比）；
  - `calculate_market_divergence_index` 的 `index_pct` / `breadth_ratio` / `median_pct` 必填，假阳线证据缺失时返回 `trap_unverified=true` 与 `status=partial`；
  - `calculate_market_sentiment_score` 的 `divergence_penalty` / `divergence_cap` 必填（漏传即 `N/A`），`coverage` 接受 `"85%"` 字符串；
  - `calculate_extreme_loss_effect` 全部入参改为可空，流动性冻结证据全缺时返回 `N/A`（不再输出「安全区间」），并输出 `veto_basis` / `evidence_complete`；
  - `calculate_tactical_position_budget` 的 `sentiment_total` / `market_regime`（S0–S6）/ `divergence_level` 必填，新增 `short_term_veto`（单票先锋额度归零）并显式披露 `extreme_loss_unverified` / `short_term_veto_unverified`；
  - `calculate_ladder_health` 兼容 MCP 的 `[{"height": "N 连板", "count": n}]` 形状（新增 `normalize_ladder_distribution`）；`calculate_capital_continuity` 披露量能饱和（`volume_saturated`）。
- **台账、Artifact 与 Handoff 闭环门禁 (`scripts/`)**：
  - `eval result` / `eval record-daily` 的时段门禁由死代码 `phase="result"` 修正为 `close_review`，盘中写入收盘台账会被 `[BLOCKED]`；
  - 两者新增 `--coverage` / `--coverage-band` / `--data-status` / `--as-of`，close_actual / daily_score Artifact 不再恒为 `degraded`；缺字段时输出 `gate_inputs_missing` / `gate_note` 区分「真降级」与「没传字段」；
  - `validate_record_date` 的阶段窗口改为**只约束当日写入**（与文档一致），补录历史交易日不再受当前钟点限制；
  - `handoff_store` 触发器枚举补 `abandoned` / `stop_loss`（`reconcile_watchlist_triggers` 核销结果可写回）；所有 report_type 落盘强制交易日校验；daily 完整交接受 15:00 门禁约束（`status=partial` 盘中快照与 `--allow-backfill` 除外）；daily 写入强制 `review_delta`（读取路径保持宽松）；
  - `event_router` 阶段窗口与 `trading_calendar.PHASE_WINDOWS` 同源（close_review 15:00–24:00，rotation 不做时段校验）。
- **收盘复盘战报卡迁移到现行结构 (`scripts/report_card/`, `schemas/report-card-daily-v1.schema.json`)**：
  - daily 卡由已废弃的「产业链共振」模型改为现行八段结构（首屏摘要卡 / 情绪与撕裂 / 仓位预算 / 主线 / 作战池 / 盘前衔接矩阵 / 数据审计）；
  - 校验器复算情绪总分（分项合计 → 缩量封顶 → 撕裂扣分 → 撕裂封顶），「只展示撕裂提示而总分未扣分」直接拒绝；新增 veto↔单票额度、覆盖率↔数据状态、仓位↔现金安全垫等跨字段自洽校验；
  - `render_report_tool` 对缺失 `report_data` 的 daily_score Artifact 给出可执行提示。
- **文档与测试**：daily-review SKILL.md、tool-recipes、公共契约与 AGENTS.md 同步（`sync_prompts.py` / `sync_skill_contracts.py` / `install_skills.py` 全绿），新增日期门禁、必填回灌、梯队形状、时段窗口同源、门禁字段等回归用例，全量单测 466 项全绿。

## [v8.1.5] - 2026-12-02

### 🛡️ 核心风控门禁加固、概率/Brier 口径统一与三层 MCP 真实诊断

- **数据层门禁、缓存防串日与时段边界收紧 (`tools/data_gate.py`, `cache.py`, `trading_calendar.py`)**：
  - 统一 `data_status` / `coverage_band` 门禁并在低覆盖度下抑制精确概率输出；
  - 缓存 key 纳入交易日期，防止跨日脏读；
  - 交易日历与盘前/收盘等生产时段增加越界与补录门禁；
  - 修复 SEI 连续分档、生命周期别名映射（`tools/calculations/lifecycle.py`）、二八撕裂回灌与 Pivot 定义；
  - `scripts/check_schema_parity.py` 升级为递归深度比对。
- **概率契约统一、归一化 Brier 修正与双写失败可见 (`tools/probability_contract.py`, `tools/artifacts/mirror_status.py`)**：
  - 新增 `tools/probability_contract.py` 作为量纲、合计与容差单一事实源，统一台账、Artifact、机会函数与 Brier 口径；默认严格校验拒绝非法概率，归一化需显式传 `--normalize-probabilities`；
  - 三分类 Brier 归一化到 `0-1`（`multiclass-brier-v2`），非法概率返回 `N/A`，修正 `0.15/0.25` 评级阈值及输出 `brier_scale`；
  - Artifact 校验器支持 `$ref`/`$defs`，个股诊断 L1-L8 必填约束真正生效；
  - 新增 `tools/artifacts/mirror_status.py`，双写结果记录 `artifact_status`/`evaluation_status`/`handoff_status`，支持 `--strict-artifacts` 让失败显式可见。
- **三层真实 MCP 注册诊断与安装文档补齐 (`scripts/mcp_registration.py`, `doctor.py`, `docs/INSTALL_AND_TROUBLESHOOTING.md`)**：
  - 新增 `scripts/mcp_registration.py`，统一宿主配置发现、真实 stdio 握手探测与会话工具缓存核对；
  - `doctor.py` 输出配置/进程/会话三层状态并纳入退出码（新增 `--no-probe` / `--ignore-mcp`），修正 WorkBuddy Skill 目录检测为 `~/.workbuddy/skills` 并检测 manifest 文件漂移；
  - `install_skills.py` 与 `update_manager.py` 完善 WorkBuddy 同步支持，新增 `docs/INSTALL_AND_TROUBLESHOOTING.md` 并纳入专家包；
  - `plugin.json` 统一为相对 MCP 入口，WorkBuddy 专家包正式接入 `build_release_assets.py` 发布流与 `SHA256SUMS` 校验清单，全量单测扩充至 439 项全绿。

## [v8.1.4] - 2026-11-30

### 🚀 WorkBuddy 专家生态适配、MCP 启动修复与全链路稳定性提速 (WorkBuddy & Resilience)

- **WorkBuddy 专家发布深度适配与 MCP 启动修复**：
  - **依赖包缺失修复 (`ModuleNotFoundError: No module named 'tools'`)**：专属打包流水线（`scripts/build_workbuddy_package.py`）将 `tools/`、`data/` 及核心 `scripts/` 完整打包进专家发布根目录，彻底修复解压后找不到 `tools` 导致的闪退问题。
  - **路径占位符规范化**：移除未展开的 `${pluginRoot}` 环境变量，`args` 统一修改为 WorkBuddy 官方标准直接相对路径 `["mcp/marketgraph-mcp/server.py"]`。
  - **服务端防崩溃优雅降级**：`mcp/marketgraph-mcp/server.py` 对 `tools` 模块实施 `try ... except ImportError` 容错隔离，即使在异构无本地模块环境下，前 17 个核心公开行情工具依然 100% 坚挺在线。
  - **平台清单与结构体兼容**：自动生成 `.codebuddy-plugin/plugin.json`，将 `tags` 严格适配为平台 Go 后端要求的 `[]upload.i18nField` 双语结构体，开箱即用。
- **四大研究证据包并发抓取提速 (`ThreadPoolExecutor`)**：
  - `fetch_preopen_context`（盘前）、`fetch_close_review_context`（收盘）、`fetch_rotation_context`（轮动）与 `fetch_stock_diagnostic_context`（个股诊断）四大核心信封全面引入 6 线程并行拉取，数据抓取耗时从 3~5 秒大幅缩减至 **1 秒以内**，各子任务故障完全隔离。
- **MCP 缓存安全治理与网络容灾自愈**：
  - **内存硬上限与 LRU 淘汰 (`cache.py`)**：新增 `MAX_CACHE_ENTRIES = 1000` 容量硬上限与访问时间戳淘汰，每 50 次写入自动清理过期条目，引入互斥锁确保高并发安全。
  - **带抖动的指数退避与熔断半开自愈 (`transport.py`)**：网络重试引入均匀随机抖动算法（Jittered Backoff）；断路器引入弹性冷却（60s~600s）并实现 **Half-Open（半开）** 试探自愈探测机制。
- **官方交易日历确定性工具与落盘门禁 (`trading_calendar.py`)**：
  - 严格判定 A 股周末与法定休市日，在评估台账与交接落盘时强制执行日期门禁，根治大模型日期幻觉；全量单测套件扩充至 **339 项 100% 全绿**。
- **系统体检动态测速 (`doctor.py --ping`)**：
  - 新增 `--ping` 选项，支持毫秒级探测腾讯、东财、同花顺三大金融源网络连通性；默认保持离线极速诊断。

## [v8.1.3] - 2026-10-03

### 🩺 全项目二次审计修复：乐观默认值、死分支与口径混用 (Cross-module Audit Fixes)

- **仓位预算死分支 (`calculate_tactical_position_budget`)**：
  - 极端亏钱效应扣减原按升序判定（`>=15` 在前、`>=25` 在后），导致 `>=25 → 仓位上限 0` 的分支永不可达，实测 `extreme_loss_ratio=30` 仍返回 `max_position_cap=20`；改为**按严重度降序判定**，`>=25` 直接归零。
- **盘中脉冲乐观默认 (`filter_intraday_impulse`)**：
  - 历史签名对 `current_time` / `sector_gain` / `is_above_vwap` 设默认值，无参调用即返回 `confirmed_intraday_strength` / `is_valid=true` 的假阳性；现改为**必填**，缺失时返回 `N/A` + `unavailable` 并列出 `missing`；`turnover_increasing` 采用三态（未知既不足以确认强势也不足以判缩量废票，落中性观察）。
- **情绪机会分乐观默认 (`calculate_sentiment_opportunity_score`)**：
  - `nuclear_count` / `emotion_cycle` 原为可选默认值，漏传时静默 +5 分且无罚分；现改为**必填**并纳入 `missing` 检测，缺失即 `N/A`。
- **均线除数错配 (`fetch_stock_kline`)**：
  - `ma120/ma250/ma500` 统一改用 `min(窗口, 有效根数)` 除数，消除短历史标的均线被系统性低估的偏差。
- **区间涨幅 N/N-1 段口径不一致**：
  - 新增 `_window_return_pct`，`recent_5d_return` / `recent_20d_return` 与板块口径统一为 `closes[-(w+1)]` 基准，消除个股与板块区间涨幅不可比问题。
- **解析链空指针 (`em_dc_rows`)**：
  - 东财 `result.data` 在无记录时可能为 `None`，原解析链直接 `.get` 触发 `NoneType` 异常；统一改经 `em_dc_rows()` 安全提取，龙虎榜/板块资金流等 4 处解析受益。
- **二八分化死分支 (`breadth_red_ratio`)**：
  - 原实现读取生产中从不存在的 `red_ratio` 键，恒取默认 50%，导致「指数涨但红盘率低」冲突检测永不触发；新增 `breadth_red_ratio()` 解析真实结构（`latest_exact_snapshot.red_rate`，缺失时由涨跌家数现算，均不可得返回 `None` 而非乐观默认）。
- **`data_date` 键名错配**：
  - 6 处上下文信封的 `data_date` 由错误的键名（`date` / 自造字段）改为 `normalize_date` 归一化的真实字段（`as_of` / `latest_date` / 指数最新日），消除数据日期回退为「今天」的误导。
- **商誉口径与资不抵债 (`fetch_company_quality`)**：
  - 净资产缺失或 ≤0 时 `goodwill_ratio` 返回 `None` 并附 `goodwill_note`，不再用 0 净资产做除数；资不抵债情形风险等级置 `高`。
- **篮子指数未复权回退 (`get_basket_index`)**：
  - 移除未复权 `day` 序列回退，无前复权序列的成分股直接计入 `failed` 并说明原因，避免复权口径混算。
- **个股诊断信封恒判 partial (`_make_context_envelope`)**：
  - 新增 `core_data_available` 显式信号；个股诊断在**核心真实数据块全部失败**时判 `unavailable` 并追加 `core_data_unavailable`，不再被恒存在的派生块（`data_mode` / `archetype` / `position_context` 等）掩盖为 `partial`。
- **威科夫宏观阶段乐观默认 (`compute_wyckoff_signals`)**：
  - 无年线证据（有效 K 线不足 200 根）时不再默认 `STAGE_2_MARKUP_BULLISH`（牛市主升），改为 `STAGE_UNKNOWN_INSUFFICIENT_LONG_TERM` 并输出 `macro_phase_note`。
- **评估台账口径串线与迁移漏计 (`eval_tracker.py`)**：
  - `record-daily` 换主线时，若本次未显式提供，清理上一主线的 `mainline_state` / `sei`，杜绝跨主线口径混用；
  - `migrate` 的 `changed` 计数覆盖 `schema_version` / `model_version` / `formula_version` 全部补写字段，修复「仅缺后两者时静默不落盘」的假阴性。
- **更新器误报与缓存持久化 (`update_manager.py`)**：
  - `version_key` 解析失败改返回 `None` 哨兵（原返回空元组 `()`，小于任何非空元组，会把降级误判为升级），调用方任一侧不可解析即保守判定无更新；
  - `save_cache` 写入后补 `flush` + `fsync`，避免断电/崩溃丢失更新检查缓存。
- **测试与文档**：
  - 修复 `test_close_review_context_aggregation_and_conflict` 的**假阳性**——原 mock 注入了生产端不存在的 `red_ratio` 字段，现改用生产真实返回结构（`latest_exact_snapshot`）驱动聚合函数；
  - 新增 MCP 信封核心数据可用性、`breadth_red_ratio`、威科夫宏观阶段、轮动权重 2–10 日、台账换主线清理与迁移计数等回归用例，全量 **312** 项单元测试全绿；
  - 版本联动 version.json / registry.json / plugin.json / SERVER_INFO（MCP 组件 2.3.0→2.4.0）。

## [v8.1.2] - 2026-10-03

### 🔍 板块轮动分析逻辑交易员视角审计修复 (Rotation Logic Audit Fixes)

- **消除静默乐观结论 (`assess_rotation_effectiveness`)**：
  - 历史版本为四个入参设置偏乐观默认值（`1 / 8.0 / 3 / 1.0`），恰好落在 `mainline_focused` 判定区间内，漏传参时会静默输出「主线聚焦 / 有效 / 低风险」的假阳性结论；现改为**任一输入缺失即返回 `N/A` + `unavailable`** 并列出 `missing`，公式版本 `rotation-effectiveness-v1 → v2`。
- **修复吸血/轮动分类误判 (`calculate_sector_cannibalization`)**：
  - 分类规则改为按语义严重度自上而下互斥有序判定，新增 `concentrated_mainline`（缩量 + 强主线 + 轻微失血，最健康形态），使历史不可达的 `broad_retreat` 死分支恢复可达；`sector-cannibalization-v1 → v2`。
- **修复超级主线容量 OR 后门 (`validate_sector_capacity`)**：
  - `mega_mainline` 由「份额 ≥4% **或** 绝对额 ≥350 亿」改为「份额 ≥4% **且** 绝对额达标」，杜绝放量市里 1.75% 份额靠绝对额混入超级主线；
  - 新增可选 `market_amount_baseline_yi`，按 `baseline / 10000` 同比缩放绝对额门槛（默认 180 亿标准额），输出 `threshold_basis` 披露口径；`sector-capacity-v1 → v2`。
- **补齐轮动状态机证据 (`calculate_rotation_state`)**：
  - State 2「畏高切低」新增 `low_position_inflow` 入参与 `high_to_low_status`（`confirmed` / `failed` / `unverified`），区分「切低成功」与「切低失败后直接退潮」；`rotation-state-rules-v1 → v2`。
- **结论证据级别显式化 (`map_capital_seesaw_matrix`)**：
  - 跷跷板矩阵明确标注为**规则推演而非证据**：默认 `evidence_status=unverified_rule_only`，仅当传入对手板块实测表现（`counterpart_change_pct` / `counterpart_net_flow_yi`）才标 `verified` 并附实测证据；新增 `matched_keywords` 便于审计命中；`capital-seesaw-matrix-v1 → v2`。
- **SEI 阈值披露与一致性校验**：
  - `calculate_sector_exhaustion` 输出 `components` 三项子分并标注 `calibration_status=uncalibrated`，明确权重 (40/30/30) 与阈值 (30/60/80) 未经历史样本校准；
  - 新增 `map_exhaustion_to_lifecycle`，校验 SEI 分档与生命周期是否自洽（如 SEI=55 不得同时标注「高位分歧」），`consistent=false` 时输出 `conflict_note`。
- **新增资金迁移矩阵 (`calculate_rotation_migration`)**：
  - 接收 T-4 至 T 逐日净流入排行，输出 `migration_matrix` / `persistence_ratio`，区分 `sustained_sectors`（持续流入的真主线）与 `one_day_spike_sectors`（单日爆量脉冲），回答「这几天是持续流入还是某天一次性爆量」。
- **MCP 轮动上下文补齐承诺字段 (`get_rotation_context`)**：
  - 补齐历史缺失的 `dominant_sectors_kline`（主线板块 5/20/60 日区间涨幅与均线排列）与 `coverage_audit`（计划权重 + 分块覆盖 + 量化分门槛），payload 固定 5 区块；
  - 量化分门槛改为「分块覆盖率 ≥70% **且** 主线块在位」，缺失主线块时即便其余三块齐全（75%）也强制 `disabled_qualitative_only`。
- **战术结论纳入评估台账 (`eval_tracker.py`)**：
  - `record-daily` 新增 `--rotation-type` / `--divergence-type`；新增 `reconcile-tactics` 回填次日实际结果（`confirmed` / `failed` / `unverifiable`）与 `report-tactics` 输出历史命中率，使「电风扇预警 / 中军背离」等判断可被证伪；
  - `record-daily` 改为**合并写入**：同一交易日的情绪分（daily-review）与战术结论（sector-rotation）来自不同 Skill 批次，不再互相清空对方字段。
- **计算健壮性**：
  - `calculate_5d_sentiment_score` 新增权重单调性校验，拒绝「远期权重高于近期」的反向权重；
  - `calculate_sector_ranking` 修复 `score=None` 板块排序哨兵，缺失评分板块稳定排至末位。
- **文档与测试**：
  - `sector-rotation` SKILL.md 与 `tool-recipes.md` 同步新增函数配方、覆盖率门槛与台账命令；`get_rotation_context` 入参更正为 `days` / `sector_count`；
  - 新增 `tests/test_sector_rotation_fixes.py`（25 例）与 `eval_tracker` 战术台账用例，全量 301 项单元测试全绿；
  - 版本联动 version.json / registry.json / plugin.json / SERVER_INFO（MCP 组件 2.2.0→2.3.0）。

## [v8.1.1] - 2026-10-01

### 🛠️ MCP 数据服务排雷修复与多源口径显式化 (Hotfix for #1 #2 #3)

- **公司质量层恢复可用 (`get_company_quality`, fixes #2)**：
  - 东财 datacenter 对「无记录」与「频控」均返回 `{"success": false, "result": null}`，原解析链在键存在而值为 None 时抛 `NoneType.get`，导致该工具对全部 A 股标的稳定不可用；
  - `result`/`result.data` 显式判空；财务/解禁/资产负债三段查询独立容错——单段失败降级 N/A + `warnings`，整体保持 `partial`；空解禁记录返回显式说明而非整体不可用；
  - 解禁查询改 `FREE_DATE` 降序，修复历史解禁超过 pageSize 时漏报未来解禁的假阴性；
  - `stock-analysis` L8 公司质量层重新进入 `get_stock_diagnostic_context` 证据包。
- **板块传参体系修正 (`get_sector_limit_quality` / `get_sector_kline`, fixes #3)**：
  - 真因: 东财 clist 单页上限 100 行而行业板块 `total≈496` 且按当日涨跌幅排序——原「行业板块表」实为当日涨幅前 100 的子集，成员随行情随机缺席（半导体/银行报错而保险可用）；改为按 `total` 全量翻页聚合，主域限流自动切换镜像域名（23/48.push2[his]、push2delay）；
  - `STATIC_SECTOR_MAP` 大面积串号全表修正（电池→一般零售、煤炭→工程建设、通信设备→银行、钢铁→农林牧渔、白酒→电力等 37 码逐一经 suggest 网关核验），`THS_SECTOR_MAP`/`STATIC_SECTOR_BASKETS` 同步修正键位；无法核实的概念词别名删除，交由动态解析；
  - 无效板块报错回传 `available_industry_boards` 全量可用清单；schema 示例改为实测可用值（'保险'/'农产品加工'/'BK1036'）；
  - 名称解析优先级重排（静态别名→全表精确同名→联想行业优先→唯一子串），歧义名返回 `sector_candidates` 候选清单，`传媒` 不再错配。
- **多源口径显式化 (`get_sector_fund_flow` / `get_market_sentiment` / `get_sector_kline`, fixes #1)**：
  - 资金流三来源（东财/同花顺/新浪）全部打 `sector_taxonomy` 口径标签；兜底源 `data_status` 降为 `partial` 并列 `unavailable_sources`；days>1 时兜底显式 `history_unavailable` + 原因，杜绝盘后静默切口径导致复盘「资金延续」结论不可复现；
  - `get_sector_kline` 全链路失败显式 `source_unavailable` + 逐源失败台账，不再返回全 None 空壳；同花顺K线兜底注明日更滞后风险；
  - 历史情绪两市成交额唯一来源 push2his 加镜像通道（`em_kline_get`），盘后 `ok→partial` 概率大幅降低。
- **文档与测试**：
  - MCP README 新增「数据口径与采集时点矩阵」（盘后源切换对照与采集守则）；
  - MCP 单测 61→74 全绿；版本联动 version.json / registry.json / plugin.json / SERVER_INFO（MCP 组件 2.1.0→2.2.0）。

## [v8.1.0] - 2026-09-28

### 🛡️ 实战策略深水区风控重构 (Tactical Risk & Capital Allocation Engine)
- **次日实战作战池动态全局仓位总控 (`calculate_tactical_position_budget`)**：
  - 将全市场情绪分、Market Regime、二八割裂度与大面率直接映射为次日全局最大仓位上限（Global Position Cap）与单票风控配额；
  - 《次日实战候选作战池》上方强制显示次日仓位预算卡与现金安全垫底线，彻底杜绝在弱市震荡中重仓追高的爆仓风险。
- **极端大面与流动性踩踏防爆雷体系 (`calculate_extreme_loss_effect`)**：
  - 统计跌停封单总金额（流动性黑洞）与日内大面率（日内振幅超 8% 且收大阴线个股数）；
  - 触发 `short_term_veto: true` 时，短线接力一票否决，坚决严禁追涨任何连板个股。
- **板块成交容量门槛审计 (`validate_sector_capacity`)**：
  - 设定板块成交额占全市场总成交额 $\ge 4.0\%$ 或 $\ge 350$ 亿的超级主线门槛；
  - 占全市场 $< 1.5\%$ 或 $< 100$ 亿的小众微型题材一律剥夺主线中军评级，明确标注为小资金游击战，大资金严禁建仓。
- **资金跷跷板对立外溢矩阵 (`map_capital_seesaw_matrix`)**：
  - 内置 A 股经典存量博弈资金跷跷板模型（科技 vs 防御红利、资源 vs 新能源、超短 vs 大盘中字头蓝筹）；
  - 主线分歧退潮时自动推演资金最可能外溢对流的对冲避险承接池。
- **个股阶梯动态移动止盈保护 (`calculate_dynamic_trailing_stop`)**：
  - 浮盈 $\ge 8\%$ 强制上移至保本线（成本 $+0.5\%$），确立“利润绝不可转为亏损”的第一铁律；
  - 浮盈 $\ge 20\%$ 锚定 10 日均线或高点回撤 $10\%$ 锁定大趋势胜果。
- **战术硬门禁拦截逆势加仓摊平 (`validate_stock_hard_gate`)**：
  - 当标的处于空头破位下行且当前持仓为浮亏时，强制触发战术硬拦截，一票否决逆势补仓摊平成本。
- **确定性计算与自动化测试**：
  - 新增 `calculate_tactical_position_budget`、`calculate_extreme_loss_effect`、`validate_sector_capacity`、`map_capital_seesaw_matrix`、`calculate_dynamic_trailing_stop` 5 大纯计算函数；
  - 新增 `tests/test_tactical_position_and_risk.py` 测试套件，全量 247 项单元测试全部绿灯通过。

## [v8.0.0] - 2026-09-16

### 🏆 全链路实战作战与日内状态机闭环系统 (Milestone Release)
- **每日复盘实战化 (`daily-review`)**：
  - 引入 `calculate_market_divergence_index` 纯函数，量化二八极端撕裂（权重掩护出货）与高开低走假阳线诱多，触发情绪总分封顶与惩罚扣分；
  - 盘中模式引入 `filter_intraday_impulse` 纯函数，精准拦截 10:00 前冲高回落跌破分时黄线的假突破脉冲陷阱；
  - 报告模版收尾强制生成《次日实战候选作战池 (Next Day Actionable Watchlist)》，明确给出次日开盘买点触发器、防守均线与失效红线，让复盘真正成为次日实战作战的发起端。
- **跨 Skill 逻辑硬闭环**：
  - 板块战术禁忌注入个股 Hard Gate：扩展 `validate_stock_hard_gate`，当所属板块处于“退潮期”或“加速高潮期且属于后排跟风”时，直接在个股诊断的第一道门禁触发战术拦截 (`tactical_gate_blocked: true`)，彻底消除上下游逻辑撕裂；
  - 盘前推演强制对账昨日预案：`market-prediction` 强制新增《昨日预案与自选池竞价对账》章节，对昨日复盘推荐标的在 9:25 竞价逐条对账核销，杜绝孤立开盲盒。
- **总控路由升级为日内 5 大时序节点状态机 (`stock-research-router`)**：
  - 明确划分 Phase 1 盘前谋定 (08:30) ➡️ Phase 2 竞价决断 (09:25) ➡️ Phase 3 盘中盯盘 (09:30) ➡️ Phase 4 收盘复盘 (15:00) ➡️ Phase 5 跨周轮动 (周末)；
  - 穿透个股诊断时自动打包传导板块生命周期与战法禁忌，打通战略到执行的硬约束。
- **确定性计算与自动化测试**：
  - 新增 `calculate_market_divergence_index` 与 `filter_intraday_impulse` 纯函数；
  - 新增 6 项专用单测，全量 234 项单元测试通过。

## [v7.9.0] - 2026-09-16

### 🧭 板块轮动实战作战与多周期主线穿透系统
- **多周期尺度分级**：新增 `resolve_rotation_timeframe` 纯函数，将板块划分为超短脉冲（1–3日）、题材波段（5–10日）与季度大主线（20–60日），破除单一 5 日机械窗口的周期错配；
- **电风扇无效轮动过滤器**：新增 `assess_rotation_effectiveness` 纯函数，在存量缩量市中量化日内多板块乱窜一日游行情，触发【无效轮动防诱多预警】，提示管住手严禁追高；
- **中军 vs 龙头背离度审计**：新增 `calculate_leader_core_divergence` 纯函数，穿透百亿中军破位出货与小票龙头硬顶诱多的假繁荣撕裂，识别主力出逃信号；
- **真假高低切甄别规则**：严格限定高低切换仅认可“同主线产业链下游扩散”与“宏观风格大反转”，坚决标记无逻辑超跌杂毛抽血，杜绝两头挨打；
- **板块生命周期实操战法速查表**：针对启动期、强化期、加速期、高位分歧期与退潮期，输出离散的“推荐执行战法”与“绝对操作禁忌”速查矩阵；
- **确定性计算与自动化测试**：新增 `assess_rotation_effectiveness`、`calculate_leader_core_divergence` 与 `resolve_rotation_timeframe` 纯函数；新增 7 项专用单测，全量 228 项测试通过。

## [v7.8.0] - 2026-09-16

### 🚀 盘前推演实战化与竞价极速作战系统
- **9:25 竞价极速红绿灯 (Auction Fast-Path)**：在 9:25–9:30 竞价 300 秒窗口，禁止生成冗长研报，改为 30 秒内输出不超过 5 行极速决策卡（全局红绿灯、命中剧本、龙头定调、开盘 5 分钟按键指令），3 秒扫视即去券商下单；台账与 Artifact 在后台静默持久化。
- **三大 If-Then 作战剧本**：用【剧本 A：超预期强攻】、【剧本 B：平开分歧震荡】、【剧本 C：核按钮退潮防守】替代单纯的静态涨跌概率，直接挂钩打板先锋、均线低吸中军与止损清仓动作。
- **A 股反身性利好透支审计 (Catalyst Exhaustion Audit)**：新增 `assess_catalyst_exhaustion` 纯函数，审计前期大涨后的重磅利好一致性透支与“高开低走大阴线”诱多风险，避免盲目追高被套。
- **交易机会双轨制 (Trend vs. Sentiment)**：解耦大盘指数趋势机会分（`calculate_opportunity_score`）与超短连板妖股情绪机会分（`calculate_sentiment_opportunity_score`），弱势市与存量博弈下不误杀穿越妖股与冰点破局。
- **持仓处置第一优先 (Portfolio-First)**：盘前报告优先输出持仓盈利保护线、均线防守线与破位硬止损线，次选自选标的开仓。
- **确定性计算与自动化测试**：新增 `calculate_auction_traffic_light`、`calculate_sentiment_opportunity_score` 与 `assess_catalyst_exhaustion` 纯函数；新增 8 项专用单测，全量 221 项测试通过。

## [v7.7.0] - 2026-09-16

### 🎯 个股分型诊断与实战场景重构
- 个股诊断先识别情绪连板、机构趋势、红利价值、事件特型四类生态，再选择独立模型模块；不同模型或版本的分数禁止横向比较。
- 将单一 120 日硬拦截改为 `full / reduced / event` 三档数据模式，次新、复牌与突发事件标的可输出条件化情景，但不得伪造长周期结构或综合分。
- 威科夫由强制核心改为适用性判断；短线与事件模型优先使用连板身位、换手、封板质量、竞价与分时证据。
- 新增观察、盈利持仓、亏损持仓和未知状态分流，只有成本、仓位、周期与风险偏好齐全时才允许个性化条件方案。
- 新增可审计筹码与龙虎榜席位边界：公开席位只识别机构专用和沪深股通，其他营业部不猜测量化、游资或锁仓身份。

### 🔌 工具与协议
- MarketGraph MCP `get_stock_diagnostic_context` 升级至 v2.1.0，直接返回数据模式、生态分型、选定模型、威科夫适用性、持仓场景与席位证据。
- Stock Diagnostic Artifact、Handoff、报告卡和确定性计算 CLI 同步承载新字段，并增加分型、降级、席位边界和持仓路由回归测试。

## [v7.6.0] - 2026-09-12

### 🧩 Skill 契约与路由对齐
- 统一五大 Skill 的公共契约、Prompt 镜像和工具配方，消除参数漂移与重复路由规则。
- `daily-review` 新增明确的盘中快照模式：盘中仅输出截至 `as_of` 的部分事实与确证条件，不写入收盘评估台账。
- Handoff 兼容历史 `close_review`、`daily-s0-s6` 与 `preopen-s0-s6` 枚举，读写时统一规范化，并校验可选 `status` 字段。
- 个股诊断 Artifact 保留 `structure_position`，避免结构阶段在转换中丢失。

### 🧮 确定性计算与数据降级
- 市场情绪分在有效覆盖率低于 70% 时强制返回 `N/A`，缩量上涨封顶所需参数与 Skill 配方完整接线。
- 5 日情绪计算严格校验 T-4 至 T 五日数组、权重合计与有效权重门槛，低于 70% 不再输出精确分。
- 个股快捷路径不再绕过前复权 K 线、大盘基准和行业基准硬门槛；未知 ST、停牌或上市天数均按不通过处理。
- 收紧计算函数参数面，移除会吞掉拼写错误的宽泛 `**kwargs`，仅保留文档化兼容别名。
- 历史每日台账读取时自动规范化旧版主线生命周期状态。

### ✅ 验证
- 新增 Handoff 别名、低覆盖率、个股硬门槛、严格参数与 Artifact 结构保留回归用例；全量测试 188 项通过。
- Release 工作流固定使用 Python 3.12 并在运行测试前安装开发依赖，避免发布环境与常规 CI 漂移。

## [v7.5.0] - 2026-09-11

- 将 `save_artifact`、`load_artifact`、`evaluate_prediction`、`render_report` 暴露为 Agent 可直接调用的 MCP 工具，MarketGraph 工具总数增至 21。
- `event_router.py` 新增确定性事件执行入口，完成 Artifact 保存、读取、证据展开、预测评估与报告渲染的真实分发，并增加端到端事件测试。
- 两份架构文档明确将独立 UI、生产监控、自动调度与断点恢复标记为 Deferred。
### ⬆️ 安装、更新与版本提醒闭环
- 新增 `update_manager.py check/status/apply`，统一 Git 快进更新与 GitHub Release ZIP 更新；任何写入必须显式传入 `--yes`。
- 新增 24 小时缓存的非打扰版本提醒：无更新或检查失败保持静默，不影响专业分析。
- 安装 Manifest 升级为 v2，记录来源仓库、稳定通道、来源类型与 Git 提交；继续对用户修改先备份、只清理项目受管文件。
- GitHub Release 自动生成完整项目包、Skills 直装包及 `SHA256SUMS`，ZIP 更新前强制校验 SHA-256 并拒绝路径穿越。
- 五个 Skill 同步捆绑更新管理器，公共研究契约增加版本提醒的非阻断与用户授权边界。

## [v7.4.0] - 2026-09-08
### ⚡ Skill 结构精简与 Tool Recipes 配方解耦
- 精简 4 大专业 Skill 主文件至规范行数区间（平均精简 65%+）：
  * `market-prediction/SKILL.md`: 105 行（原 449 行）
  * `daily-review/SKILL.md`: 105 行（原 336 行）
  * `sector-rotation/SKILL.md`: 95 行（原 248 行）
  * `stock-analysis/SKILL.md`: 110 行（原 248 行）
- 提取 4 个 Skill 的工具调用配方至 `references/tool-recipes.md`：
  * 深度沉淀 MCP 上下文工具调用（`get_preopen_context`, `get_close_review_context`, `get_rotation_context`, `get_stock_diagnostic_context`）；
  * 集中规范 `calculate.py` 确定性纯函数库的命令行参数与标准输入输出；
  * 明确交接落盘、不可变 Artifact 与长期 Thesis 持久化流程。
- 保证五大投研心智、YAML frontmatter、口语化自然语言意图映射、状态机及报告八节/十节标准结构完全保留。

### 🖥️ UI 事件协议与轻量调度器
- 新增标准 UI 交互事件规范 `contracts/ui/event.schema.json`，定义 9 类核心交互事件（start_preopen, update_auction, run_close_review, run_rotation, diagnose_stock, view_evidence, view_calibration, retry_data, render_report）及轻量状态机。
- 新增 `tools/orchestration/event_router.py`，支持将确定性事件（查看证据、长图渲染、校准视图）直接分发至确定性脚本快速响应（无 LLM 介入耗时），将投研分析事件定向分发给对应专业 Skill 执行。
- 新增单测 `tests/test_ui_event_router.py` 完整覆盖路由决策与事件校验。

## [v7.3.0] - 2026-09-08
### 🔁 Artifact 转换适配器与兼容期双写
- 新增 `tools/artifacts/adapters.py` 六类转换适配器：盘前预测→prediction（PREOPEN_V1）、9:25 修订→auction（AUCTION_V2，强制挂接同日 PREOPEN parent）、收盘结果→close_actual、每日复盘→daily_score、板块轮动→rotation、个股诊断→stock_diagnostic（按 subject 隔离）；快照 ID 确定性派生，重复镜像幂等跳过。
- 兼容期双写接线：`eval_tracker.py`（record / result / record-daily）与 `handoff_store.py`（rotation / stock 交接）写入成功后自动镜像为不可变 Artifact；任何双写失败仅输出 `[WARN]`，不影响台账、Handoff 与报告完成。
- 低覆盖率强制条件化：coverage_band=low/insufficient 或 coverage<70% 的预测 Artifact 一律 probabilities/opportunity_score=null 且 status=degraded（prediction/auction Schema 相应可空化），杜绝精确分渗入低质量样本。
- Router 编排改为 Artifact 优先：`artifact_store.py latest` 新增 `--within-trading-days`（工作日近似 + 文件日期窗口 + 10 自然日上限，过期显式 N/A (expired)）；缺失、过期、损坏或脚本不可用时回退 Handoff `latest`，并在路由决策注明上下文来源与精度；AGENTS.md 同步闭环协议。
- 新增端到端测试 `tests/test_artifact_pipeline.py` 覆盖五项关键约束：PREOPEN 不被竞价覆盖（含同 ID 不可覆盖）、同日多股不串票、低覆盖禁精确分、双写失败不阻断分析、新旧路径 ATR 三态 / Brier / 机会分完全一致。

### 🔌 MarketGraph MCP 上下文工具升级 (v1.9.0)
- 新增四个上下文型 MCP 工具：`get_preopen_context`（盘前推演证据包）、`get_close_review_context`（收盘复盘证据包）、`get_rotation_context`（5日轮动资金与指数走势包）、`get_stock_diagnostic_context`（个股八层诊断与对标基准包），工具注册总数扩充至 17 项。
- 标准化证据信封与优雅降级：统一返回 `data_status`、`source`、`source_family`、`data_date`、`as_of`、`payload`、`missing`、`conflicts`；子源异常时标记 `partial` 降级，全源故障标记 `unavailable`，坚决不做不可审计的买卖观点黑箱。
- 新增单元测试 `tests/test_mcp_context_tools.py` 完整覆盖 4 个上下文工具的 Schema 声明、入参校验、Mock 聚合、冲突检查与降级信封。

## [v7.2.0] - 2026-09-08
### 🏗 Artifact 与确定性计算边界落地（可回退基线）
- 对齐两份开发设计文档的规范边界：工程实施以 `AGENT_TOOLING_REFACTOR_PLAN.md` 为主，`UI_MODEL_SEPARATION_DESIGN.md` 只定义未来 UI/宿主消费接口，路线图只保留产品里程碑，避免三处重复定义。
- 新增 8 类标准 Artifact Schema、7 份固定 fixture 与不可变快照存储；统一入口新增 `artifact`，注册表、安装器和 Schema 漂移检查同步接线。
- 新增市场、板块、个股和评估共 21 个确定性计算函数及 `calculate` CLI；`eval_tracker.py` 开始复用统一 ATR 三态与多分类 Brier 口径。
- 公共契约明确报告解释层、Artifact 数据层、计算工具层与失败降级关系，并同步至五个 Skill 和全部 Markdown Prompt。

### 🐛 修复
- **板块炸板率 hybk 缩写匹配失真**：东财涨停池/炸板池 `hybk` 行业字段为 ≤4 字缩写（"农产品加工"→"农产品加"），原"按板块名过滤"路径若按全称精确匹配会整批漏票、虚高板块炸板率与封板质量 Q。新增 MCP 工具 `get_sector_limit_quality`（组件 v1.8.0）在确定性层完成归属：精确同名唯一归属 + 缩写前缀匹配 + 多板块歧义剔除披露；触板 <3 家 Q 记 null。`daily-review` / `market-prediction` 契约同步改为优先调用该工具，手工过滤时明确禁止全称精确匹配。

## [v7.1.1] - 2026-09-08
### 🔍 复盘洞察与自证闭环增强 (Review Insights & Self-Verification)
- 新增 `eval replay` 当日推演化回放：一屏对比盘前 (8:30) → 竞价 (9:25) → 收盘实际 (15:00) 走势与修订对错评价。
- 新增 `eval misses` 错案集复盘：按单日多分类 Brier 降序输出重错案例卡片（包含环境切片、主线偏差与错误归因）。
- 新增 `stock_prompt.py weekly` 周度复盘摘要：一页 Markdown 聚合方向命中率、Brier、主线 Top3、情绪分位与触发器核验状态。
- 新增机会分（Opportunity Score）有效性验证：按高/中/低分档对比第一主线表现与大盘超额。
- 新增主线生命周期状态机转移台账（`record-daily --mainline-*` + `report-mainline`），统计实际转移频率矩阵与停留时长。
- 新增证据簇判读力（`--e1`~`--e4`）与情绪极值（`report-daily --extremes`）后续表现统计。
- `daily-review` 模板新增复盘收尾“五问”强制自审节（必须引用机器 ID，杜绝口头声明）。

## [v7.1.0] - 2026-09-08
### 🔁 连续复盘记忆、不可变评估与状态安全
- Handoff 增加研究对象身份、Regime 命名空间、结构化触发器和复盘差异；同日多只股票按代码隔离，读取支持 `--subject`，避免个股快照相互覆盖。
- 盘前评估台账区分 `preopen` 与 `auction`，预测和结果采用显式不可变修订，已有收盘结果后禁止补写预测；滚动评估增加环境切片与错误归因。
- 新增个股长期 `thesis_store.py`，按股票代码保存逻辑健康度、催化、风险、触发器和最多 100 次历史；默认拒绝持久化仓位、成本和账户信息。
- 公共契约增加连续复盘、证据独立性与隐私规则；修复昨日涨停溢价输出口径和固定 `MA5/-5%` 止损指令。
- 新增 `doctor.py`、Schema/运行时字段一致性检查、显式 Pillow 依赖和 Python 3.10–3.12 CI 矩阵，安装 manifest 记录项目版本。
- 新增统一命令入口 `stock_prompt.py`（handoff/thesis/eval/doctor/card/update 一键直达）；`handoff clean` 同步按保留周期清理 `.backups` 历史备份；新增夜间 MCP 公开网关观测流水线（非阻断）。
- 复盘自证与洞察闭环：新增 `eval replay` 当日推演回放（盘前→竞价→收盘走势对比与修订评价）、`eval misses` 错案集复盘卡、`stock_prompt.py weekly` 周度复盘摘要、机会分有效性验证、主线状态机转移台账（`record-daily` / `report-mainline`）与复盘收尾五问强制节。

## [v7.0.0] - 2026-09-07
### 🏗 架构注册表、程序化交接与版本化研究闭环
- 新增 `registry.json` 单一配置源，统一驱动 Skill、Prompt、捆绑脚本、插件与 MCP 工具清单；新增版本一致性校验，修复插件版本和 MCP 工具数量漂移。
- 新增 Handoff Schema 与 `handoff_store.py`，支持校验、原子写入、最近交接读取、损坏文件跳过和安全清理预览，并随五个 Skill 分发。
- 评估台账新增 schema/model/formula 版本、按版本隔离统计和 legacy 备份迁移，避免跨公式样本混算。
- 新增 `stock-research-router` 总控路由 Skill，负责模糊跨阶段请求、上下文继承和板块到个股的编排，不抢占四个专业 Skill 的明确意图。
- 补充机器产物 Schema、模块化基础、Python 兼容矩阵、发布标签校验和架构路线图状态。

## [v6.9.0] - 2026-09-07
### 🔗 跨 Skill 交接闭环接线与 CI 防漂移 (Handoff Wiring & CI Gates)
- **交接摘要进入输出模板**：四份 Skill 输出模板统一新增「交接摘要 (Handoff Snapshot)」JSON 节（与公共契约 `~/.stock-prompt/state/handoff-*` 落盘规范字段一致），契约要求的跨技能上下文交接不再悬空；`stock-analysis` 报告清单同步新增交接摘要条目与「继承的 L1/L2 是否标注来源」强制自检项。
- **盘前主线 Top3 命中率**：`eval_tracker.py record` 新增 `--top-sectors`（盘前推演主线 Top3），`report` 新增 Top3≥1 / Top3≥2 命中率两档指标；`regime` 记录增加 S0-S6 约定校验，板块名模糊匹配统一为 `sector_match` 助手。
- **新增 AGENTS.md 时段路由**：Agent 客户端自动读取，按交易时段调度四大技能，并约定交接摘要与评估台账协议。
- **CI 防漂移流水线**：新增 `ci.yml`，在 push / PR 运行全部单测与契约、Prompt、捆绑脚本三项 `--check`；release 步骤命名与实际校验内容对齐。
- **测试合并扩充**：在远端既有用例基础上新增 Z_ATR 边界、Brier 数学、Top3 命中率输出、损坏行容忍、同日覆盖、Prompt 引用展开、prediction/daily/rotation 报告卡校验与安装器捆绑映射等用例。

## [v6.8.0] - 2026-09-06
### 📐 每日复盘评分逻辑修正与阈值自校准基建 (Daily-Review Logic & Calibration)
- **昨日涨停溢价定义修正（消双计权）**：从"昨日涨停股今日红盘率"（高基数指标，与涨跌家数比同族，45/100 权重重复计权且几乎恒得高分）改为"昨日涨停股今日平均涨幅 − 全市场平均涨幅"的**超额溢价幅度**（≥3%→20 | 1~3%→12 | 0~1%→6 | <0→0），并给出可执行计算路径（T-1 天梯名单 + 腾讯批量行情）。
- **连板晋级率最小样本门槛**：昨日涨停 <10 家时四档得分 ×0.5 并标注"晋级率小样本"，<5 家记 N/A 归一化——消除 2 只样本的 50% 与 40 只样本的 50% 同权的统计失真。
- **板块炸板率可执行路径**：明确用涨停池/炸板池的 `hybk` 行业字段过滤出板块触板集合与未封住集合，触板 <3 家时 Q 记缺失归一化。
- **阈值自校准基建（`eval_tracker.py` 新增 record-daily / report-daily）**：每日复盘将情绪五项分、资金延续、机会评分落盘至 `~/.stock-prompt/eval/daily_scores.jsonl`（同日去重、`--daily-ledger`/`STOCK_PROMPT_DAILY_LEDGER` 可覆盖）；`report-daily` 输出各评分的分布分位与**每个固定阈值的历史落位**（如"70% 红盘率阈值 → 历史 P71"），样本 <60 日提示继续固定回退阈值、满 60 日按分位校准——"60 日滚动分位优先"从空话变成可执行闭环。
- **量能判定的数据路径补充**：近 5 日成交额可用 `get_market_sentiment` 传历史 `date_str` 逐日回补。
- 资金延续 V 项的放量信息压缩问题按计划保留：待台账积累 ≥60 日数据后以分位证据驱动公式修订，避免拍脑袋调参。
- **测试**：新增 record-daily/report-daily 等 4 项单测（CLI 冒烟通过），全套 54 项通过。

## [v6.7.0] - 2026-09-06
### 🔀 板块指数降级通道：等权篮子代理序列 (Sector Index Fallback)
- **背景**：实战中东财保险板块指数（BK0735）因网关抖动返回 N/A，模型临时用 4 只成分股等权 proxy 替代——方向正确但不可复现、无方法论护栏。
- **新增 `get_basket_index`（第 12 个工具）**：以腾讯前复权日K构造等权篮子指数（日度再平衡口径，基期 100），披露成分覆盖度（成功/失败清单、逐日计入家数）；支持停牌 ffill 与迟到上市标的按日可用集处理；独立于东财通道（gtimg），天然对冲东财网关抖动。
- **构造代理序列契约化**：公共研究契约新增边界条款——代理序列只能来自 `get_basket_index`（显式传成分股、披露覆盖度），不得由模型临时挑选成分股拼凑；属"构造数据"，只能用于方向性强弱对照，不得用于精确评分阈值、赔率或情绪得分；等权口径与官方市值加权指数存在系统性差异，覆盖度不足半数时宁可保留 N/A。
- **降级路由闭环**：`get_sector_kline` 失败时返回 `hint` 引导改用 `get_basket_index`；stock-analysis 数据契约 L2/L4 路由同步注明替代路径。
- **测试**：新增篮子指数解析/覆盖度降级/参数校验等 3 项单测，全套 50 项通过。

## [v6.6.0] - 2026-09-06
### 💬 个股诊断报告白话化：结论前置与术语注释 (Plain-Language Output Layer)
- **白话速览前置（方案 A）**：报告第一屏改为 30 秒白话三段——"现在发生了什么 / 为什么这么看 / 什么情况说明判断错了"，用无行话中文回答；专业详情（研判基准、复权口径、覆盖率审计表、L1–L8 证据表）整体后置。数据不足时白话说明且明确"数据不足 ≠ 看空"。
- **术语首次出现强制白话注释（方案 B）**：威科夫结构词（吸筹/派发/Spring/UTAD/SOS/SOW/LPS）、技术指标（ATR/Bias/RS/均线）、证据评级词（P1–P5/Confirmed/Probable/Data Coverage）首次出现必须附一句话白话解释；白话速览段内完全禁止未解释术语。
- **表达分离原则入章程**：新增"分析纪律与表达方式分离"原则——八层证据、硬门槛、覆盖率审计等防幻觉纪律一项不减，只改表达顺序与方式；输出自检清单新增白话速览检查项。
- **动机**：意图映射把"能买吗/被套了怎么办"等小白问题路由进本 Skill，但原输出首屏即机构级审计内容，对普通用户不友好；本次只解耦表达层，分析纪律零改动。

## [v6.5.0] - 2026-09-06
### 🧭 三大 Skill 全面接线 MCP v6.4+ 能力 (Cross-Skill Data Wiring)
- **`get_index_kline` 新增指数技术指标**：每个指数输出 ATR14（`count>=15`，盘前 Z_ATR 三态判档必需）、MA5/MA20/MA60 与 20 日高低点（空间点位引擎的均线候补与 ±0.8/±1.5 ATR 波动率上下沿输入）——修复 market-prediction 的 E4 判档与空间测算此前完全无确定性数据源的断点。
- **`get_sector_kline` 升级双源口径**：主源切换东财标准K线（完整 OHLCV+成交额），新增 `latest_amount_billion`/`prev_amount_billion`/`amount_ratio_1d`（直接支撑 daily-review 资金延续评分 V 项的成交额对比）与 `avg_amount_5d_billion`；主源不可用自动兜底 fflow daykline（收盘序列+主力净额，`ohlc_source` 字段区分口径）。
- **`daily-review` 接线**：MCP 路由补齐 `get_market_breadth`（涨跌家数比 25 分项的红盘率直供）与 `get_market_sentiment` 历史 `date_str` 回补 5 日成交额（"较5日均量 ±15%"量能判定）；新增 V 项降级规则（板块成交额不可得时按剩余权重归一化，禁止以主力净流入近似替代）。
- **`market-prediction` 接线**：E4 路由补齐 `get_market_breadth`（盘前快照即 T-1 收盘口径）与 `get_index_kline`（ATR14/均线）；空间点位章节明确候补取数与期权/POC 的 N/A 降级；9:25 竞价章节接入 `get_stock_timeline`（`morning_call_auction`），并明确竞价量比不得用全天量比冒充。
- **`sector-rotation` 接线**：MCP 路由补齐 `get_sector_kline`（板块 5 日累计涨幅与 SEI 量价背离输入）；情绪温度公式新增 B_d 项精度规则——历史交易日红盘率非精确口径时 B_d 记 0 并标注覆盖率，不得用涨跌停家数估算补位。
- **测试**：新增板块 OHLC 全量口径/指数 ATR 与均线等 2 项单测并修正既有断言，全套 47 项通过。

## [v6.4.0] - 2026-09-06
### 🔍 个股诊断 Skill 接线确定性数据与板块指数日K (Stock-Analysis Data Wiring)
- **新增 `get_sector_kline`（第 11 个工具）**：东财行业板块指数日K收盘序列，输出板块 MA5/10/20/60、5/20/60 日区间涨幅、20/60 日收盘高低点与近 5/20 日主力净流入累计；支持 BK 代码或中文板块名（clist 全量表精确匹配，24h 缓存）。填补 L4"相对行业指数基准"此前只能靠搜索或记 N/A 的确定性缺口。
- **`get_index_kline` count 上限 60→130**：覆盖个股 L4 所需的 120 日宽基相对强度窗口（此前按 5 日轮动设计偏窄）。
- **`get_stock_kline` compact 模式新增量能结构字段**：`volume_ratio_20d`（20 日量比）与 `volume_percentile_120d`（120 日量能分位），模型无需全量 K 线即可完成 L5 量价分位与 L6 量能过热判断。
- **`stock-analysis` Skill 全面接线 MCP v6.3+ 能力**：L1 接入 `get_index_kline`/`get_market_breadth`/`get_market_sentiment` 确定性市场数据路由；L2 接入板块资金流 5 日历史与板块指数日K；L4 明确双基准（宽基 + 行业）的 MCP 取数路径；L5/L6 接入 750 日宏观坐标（MA250/MA500 乖离、3 年分位、周线共振）与量能字段。
- **服务端结构标签防滥用条款**：数据契约明确 `wyckoff_multi_timeframe`/`weekly_alignment` 等预计算标签按 P3 线索记录，L5 主假设与 Confirmed/Probable 分级必须由模型基于 OHLCV 独立完成，标签与独立结论冲突时并列披露——防止模型照抄服务端标签架空"四项证据"规则。
- **测试**：新增板块K线解析/中文名解析/未知板块拒绝/count 上限/量能字段等 5 项单测，全套 45 项通过。

## [v6.3.1] - 2026-09-06
### 🛡️ 上游频控自愈与缓存策略加固 (Throttle Resilience)
- **全局限速器**：`http_get` 对同一数据主机强制 0.5 秒最小请求间隔，突发密集请求不再可能触发东财 IP 级频控（此前仅 fflow 批量回补有局部节流）。
- **断路器**：同一主机连续 3 次连接类失败后熔断 10 分钟快速失败（不再空等超时加重冷却负担），冷却结束自动半开探测；熔断期间工具直接返回 `partial`/`unavailable` 并列明 `unavailable_sources`。
- **历史数据长缓存**：龙虎榜、板块资金流历史、公司财务、历史情绪/连板等收盘定格数据缓存 24 小时（当日盘中数据仍 3 分钟），大幅减少对上游的重复请求。
- **指数日K主备切换**：历史日期的指数涨跌幅改为腾讯指数日K主源（独立通道，限流概率低）、东财日K备源；两市历史成交额仍由东财提供（腾讯日K无成交额字段），缺失时降级 `partial` 而非伪造。
- **统一请求通道**：东财池接口（涨停/炸板/跌停）与龙虎榜、公司质量网关全部收敛到 `http_get`，统一享受限速/重试/熔断保护；`get_market_sentiment` 与 `get_limit_up_ladder` 的 `date_str` 现兼容 YYYY-MM-DD 格式。
- **测试**：新增限速器/断路器/主备切换/长缓存判定等 6 项单测，全套 41 项通过；测试基座增加全局缓存与熔断状态隔离。

## [v6.3.0] - 2026-09-05
### 🎯 补齐 5 日轮动复盘四类数据缺口 (Rotation Data Gap Closure)
- **新增 `get_index_kline`**：核心指数（上证指数/深证成指/创业板指/中证全指/沪深300）最近 N 个交易日逐日涨跌幅，确定性直连腾讯指数日K网关；个股网关会把 `000001` 解析为平安银行，指数此前只能依赖不稳定的网页搜索，现改为确定性数据源（支持代码别名与中文名）。
- **新增 `get_market_breadth`**：全市场广度 N 日序列——最新交易日返回精确的上涨/下跌/平盘家数与红盘率（东财涨跌分布快照）；历史交易日官方公开网关不提供全市场涨跌家数，以涨停/炸板/跌停池与沪指逐日涨跌幅替代，并以 `breadth_precision` 显式标注精度，绝不估算。
- **`get_sector_fund_flow` 支持 `days` 参数（2-10）**：对流入/流出榜板块逐个回补主力资金 N 日历史、累计净额与趋势定性（连续净流入/流出/反转），解决"历史 5 日行业资金流仅 T 日可用"的缺口；批量回补带板块级缓存与请求节流。
- **龙虎榜两处修复**：全市场概览的 `date_str` 未做 YYYYMMDD→横杠格式归一化导致必查空（个股分支原本有归一化）；机构专用席位净额从"买榜 BUY 减卖榜 SELL"改为按席位合并买卖两榜的 NET 合计，并新增逐席位机构净额明细（`org_seat_net_details`）。
- **情绪工具历史口径修复**：`get_market_sentiment` 历史日期的沪指涨跌幅与两市成交额改为指数日K回补（沪市用上证指数、深市用深证综指成交额），不再把实时快照混贴到历史日期；非交易日显式返回 `unavailable`，不以零值伪装 ok。
- **健壮性**：`http_get` 增加单次退避重试（仅连接类异常）；允许主机新增 `push2his.eastmoney.com`。
- **文档与契约**：MCP 工具清单 8→10 个并同步四 Skill 公共研究契约、`prompts/` 与 MCP README；sector-rotation 的 MCP 路由提示改为按缺口分项路由。
- **测试**：新增 9 项单测（指数解析/广度精度标注/资金流历史与上限/日期归一化/机构席位合并/历史情绪回补/非交易日拒绝），全套 35 项通过。

## [v6.2.0] - 2026-09-05
### 🌡️ 3年宏观威科夫时空引擎与周线多周期共振 (3Y Macro Wyckoff Engine)
- **`get_stock_kline` 扩展至 750 日（3年）前复权宏观时序**（支持 20–800 根自由调节），自动计算 MA20/50/120/250/500 全套均线矩阵（MA120 半年线 / MA250 年线 / MA500 两年牛熊分水岭）、3 年与 1 年高低区间及分位、年线与两年线乖离率。
- **内存无损周线多周期共振**：由日 K 直接聚合周线体系（周线 MA10/MA30、`BULLISH_UPTREND` 等四态趋势定调、52 周高低区间），支撑大级别底部/顶部结构判别，无需上游单独提供周线数据。
- **三层威科夫时空模型**：宏观牛熊阶段（MA250/MA500 + 3 年分位）+ 周线大势 + 微观 60 日交易区间与量价触发，单次网关调用同时输出三层结构信号。
- **默认 Token 精简模式**：`compact=true` 时仅附最近 30 根日 K 线与全量宏观/周线指标（节省约 85% Token），传 `false` 返回全量日线数组；行情硬门槛保持"前复权 + `data_status: ok` + ≥120 根"不变。
- **公共研究契约校准并全量同步**：MCP 优先路由协议完整枚举 8 个工具，明确 `get_market_sentiment` / `get_limit_up_ladder` / `get_longhubang_detail` 支持历史 `date_str` 回补；四大 Skill 与 `prompts/` 库跨端副本逐字节一致。
- **测试扩充**：MCP 单测覆盖 750 日序列、周线聚合与精简模式，全套单测增至 26 项并通过。

## [v6.1.1] - 2026-09-04
### 🛡 MCP 数据可信度与安装链路加固
- MarketGraph MCP 的腾讯/东财公开网关输出统一标为 P3，补充 `data_status`；上游任一关键市场情绪源不可用时直接返回 `partial`，不再用零值计算情绪结论。
- 120 日 K 线只接受明确的前复权序列；龙虎榜个股历史日期真正参与过滤，机构席位不再被推断为“外资+游资合力”；公司质量接口不再臆测审计意见或输出“无重大风险”。
- 公开请求切换 HTTPS 并限制主机与响应大小；补充输入范围约束、异常回归测试，并将 MCP 服务端随全局 Skill 安装一并分发。
- 公共研究契约改为：MCP 数据可优先调用但仍按 P3 记录；只有完整前复权序列才可通过行情结构门槛，关键公司事实仍需原始公告/报告核验。

## [v6.1.0] - 2026-09-04
### 🛠 使用链路全面打磨：MCP 补数提示、固定台账锚点、装后引导与示例模板
- **评估台账固定锚点（自动迁移）**：`eval_tracker.py` 台账默认路径从 `./eval/predictions.jsonl`（随工作目录漂移，回测闭环会静默失效）固定为 `~/.stock-prompt/eval/predictions.jsonl`；首次运行检测到旧台账时自动复制迁移（原文件保留），并支持 `--ledger` 参数与 `STOCK_PROMPT_LEDGER` 环境变量覆盖。脚本母本迁移至 `scripts/`，并捆绑分发到 `market-prediction` 与 `daily-review`，修复 daily-review 引用了自身没有的脚本的问题。
- **跨 Skill 交接落盘**：公共契约规定交接摘要（Handoff JSON）必须落盘到 `~/.stock-prompt/state/handoff-<日期>-<类型>.json`，`market-prediction` / `stock-analysis` 优先读取最近 3 个交易日的落盘文件，“免重复检索提速”不再局限于同一会话内。
- **MCP 优先补数落到各 Skill 正文**：`daily-review` / `market-prediction` / `sector-rotation` 的数据获取章节新增 MCP 工具优先路由提示（含 `get_market_sentiment` / `get_limit_up_ladder` / `get_longhubang_detail` 支持历史 `date_str` 回补 T-1~T-4 数据），避免有确定性数据源可用时直接走降级；`stock-analysis` 数据契约明确 `get_stock_kline` 成功即通过行情硬门槛。
- **安装后引导恢复**：`install_skills.py` 安装成功后输出 30 秒快速上手速查表（自然语言触发示例 / 长图命令 / 更新命令），并自动检测 MarketGraph MCP 注册状态，未注册时打印配置片段与自测命令。
- **战报长图示例模板**：四个技能各内置已通过脚本校验的 `references/report-card-example.json`（含 stock 全字段），新增测试强制保证示例与校验规则同步；未指定 `--output` 时正式报告默认文件名自动带日期（如 `report_prediction_20260904.png`），避免覆盖历史战报。
- **脚本调用统一**：SKILL.md 内所有命令统一为仓库根目录 `python scripts/...`（Windows 兼容；全局安装用户替换为技能目录路径），消除同文件内两种路径写法与 `python`/`python3` 混用。
- **更新脚本对称化**：`update.bat` 与 `update.sh` 行为对齐——先 fetch 比对再决定 pull、已是最新时明确提示、Python 探测均带 python/python3 回退、install 失败提示统一。
- **测试扩充**：新增 `tests/test_eval_tracker.py`（锚点解析/旧台账迁移/record-result-report 闭环）与 `tests/test_report_card_examples.py`（四类示例必须通过校验），全套单测增至 24 项。

## [v6.0.0] - 2026-09-03
### 🌟 对齐 Agent Plugins 1.0 标准与内置 MarketGraph MCP 确定性金融服务
- **Agent Plugins 1.0 标准对齐**：根目录新增 `plugin.json`，将 4 大核心 Skills 与 `mcpServers` 统一打包为跨智能体（Cursor / VS Code Copilot / Gemini CLI / Claude Code）通用的标准插件包。
- **内置原生金融数据 MCP (`mcp/marketgraph-mcp`)**：零注册、免 Token、零第三方外部依赖（基于 Python 3.8+ 标准库与腾讯/东财公开网关），提供 120 日前复权 K 线、ATR(14)、MA20/50、实时盘口、全市场炸板率与连板天梯。
- **打通 P1 级确定性数据闭环**：公共研究契约新增 MCP 优先路由协议，成功获取 120 根 K 线时自动通过行情硬门槛，彻底解决网页搜索不稳定与行情缺失问题。
- **自动化测试集扩展**：新增 `tests/test_mcp_server.py`，全套回归单测增至 13 项并通过一致性校验。

## [v5.1.1] - 2026-09-02
- **统一四 Skill 研究契约**：新增证据编号、数据时点、加权覆盖率、缺失值、风险暴露与跨 Skill 交接规范，并自动同步为各 Skill 的自包含 reference。
- **降低伪精确与角色误导**：移除虚构实盘履历，将默认固定仓位比例改为风险暴露等级；只有用户提供账户风险参数后才允许给出条件化仓位情景。
- **安装更新安全化**：安装器新增 Codex 目标、manifest 残留清理、用户修改自动备份、`--dry-run` 与全量文件校验；更新脚本增加脏工作区保护和 fast-forward 限制。
- **个股诊断可验证性增强**：增加事实证据编号、数据新鲜度、公司风险分级与裁决上限、复核触发条件和结论变更说明；行情硬门槛失败时强制 L4–L7 为 N/A，并禁止威科夫定级、赔率与综合评分。
- **报告卡输入校验增强**：个股正式报告强制提供硬门槛状态、覆盖率审计、审计状态、质押双比例、稀释上限、数据时效和至少两个复核条件。
- **统一 Skill 中文命名体系**：四个 Skill 统一使用“A股 + 场景 + 核心任务”的中文展示名，英文机器名保持不变。
- **统一跨平台 Prompt 文件名**：规范为盘前研判、每日复盘、近5日轮动和个股诊断四类正式名称，并同步更新脚本映射与 README 路径。
- **补充中文 UI 元数据**：四个 Skill 新增 `agents/openai.yaml`，提供统一的 `display_name`、简短说明和默认调用提示。
- **个股诊断升级**：`stock-analysis` 扩展为八层证据、双轴诊断与独立证据置信度，并补充公司质量和事件风险。

## [v5.1.0] - 2026-08-31
### 🔍 新增 A 股个股深度分析与威科夫结构研判引擎 (Individual Stock Analysis & Wyckoff Engine)
- **全新核心技能上线 (`stock-analysis`)**：构建专门针对 A 股个股的 7 层深度研判框架（市场大势顺逆风 → 板块主线共振 → RS 相对强度与动量 → 量价与威科夫结构 Phase A-E / Spring / Test / SOS / LPS / UT / SOW → 价格位置与 Overheat 惩罚 → 风险收益结构与赔率计算 → 7 维证据看板与可证伪假设）。
- **极简金融研报战报长图扩展**：`generate_report_card.py` 新增 `--type stock` 专属长图渲染能力，支持一键生成极简高定风个股深度研报卡片。
- **跨平台 Prompt 与 Skill 双向同步**：新增个股诊断 Prompt，现统一命名为 `prompts/stock-analysis/A股个股完整诊断与威科夫结构研判.md`，并通过 `sync_prompts.py` 与 `install_skills.py` 纳入自动化校验与全局分发链。
- **灵魂原则确立**：“不要告诉我这只股票会不会涨，告诉我它现在发生了什么、为什么发生、哪些证据支持这个判断，以及什么情况出现意味着这个判断错了。”

---

## [v5.0.0] - 2026-08-31
### 🧭 可复现评分与严格数据契约 (Reproducible Scoring & Strict Data Contracts)
- **正式战报启用严格输入模式（破坏性变更）**：`generate_report_card.py` 在非 `--demo` 模式下必须传入完整 `--json`；关键字段缺失时直接报错，不再把演示行情静默写入正式报告。
- **资金指标改为有界评分**：将可能超过 100、混合不同量纲的 Capital Retention 重构为 0–100 的 Capital Continuity，统一成交连续度、板块封板质量和缺失值处理。
- **修正盘前核心公式**：修复 Z_ATR 的百分比/价格点数量纲错误；Opportunity Score 的全部输入归一化至 0–1，并明确空间、质量、延续性与拥挤度权重。
- **统一竞价量比口径**：以同一标的或主线篮子相对昨日竞价成交额计算，取消含义不清的“竞价放量 ≥5%”。
- **引入 Data Coverage 门槛**：缺失数据不再自动记 0 分；覆盖率低于 70% 时只输出条件情景，不输出精确评分、概率或仓位区间。
- **重构 5 日轮动评分**：逐日计算情绪分后按 5 日权重合成，缺失日期仅在覆盖率达标时重新归一化；支持“指数趋势 + 题材情绪”双轴混合状态。
- **评估与安装脚本加固**：补充概率和机会分范围校验，修正 Z_ATR 帮助文本及项目内脚本路径，统一 Linux/macOS 文档命令为 `python3`。
- **Skill 与渲染验证通过**：三套 Skill 结构校验、Python 语法检查、三类战报渲染、严格输入拒绝测试及四份渲染脚本一致性检查全部通过。

---

## [v4.3.0] - 2026-08-31
### 🔧 更新链闭环与战报脚本全面数据驱动 (Pipeline Integrity & Data-Driven Cards)
- **战报长图全类型接入 JSON 输入**：`generate_report_card.py` 的 `--json` 此前仅对 `--type prediction` 生效，daily / rotation 会静默渲染内置演示数据；现已修复为三种类型全量数据驱动（缺省字段自动回退演示值），并补齐 Linux 中文字体候选（Noto CJK / AR PL）。
- **SKILL.md 与捆绑脚本正式接线**：三大技能文档新增"战报长图渲染"章节，写明调用命令与逐字段 JSON 契约（此前捆绑脚本在文档中零引用）。
- **盘前资金留存率可计算化**：market-prediction 的 Capital Retention 由"盘前不可知的 T 日预估成交额"重构为"T-1 收盘留存基准 + 9:25 竞价承接修正"双段口径。
- **贝叶斯引擎补齐似然体系**：4 大独立证据簇新增定性判档指引与似然倍率表，杜绝凭感觉出数；新增 Z_ATR 五档 → 三态归并评估规则。
- **新增评估台账工具 `eval_tracker.py`**：盘前预测与收盘实际落盘至 `eval/predictions.jsonl`，滚动输出多分类 Brier / 方向命中率 / 概率校准 / 锐度 / 主线命中率 / 点位有效率。
- **更新链闭环**：`update.sh` / `update.bat` 拉取最新代码后自动执行全局副本同步与一致性校验，使用者一条命令完成更新。
- **`install_skills.py` 新增 `--check`**：比对母本与全部工作区 / 全局副本的 md5，漂移即报错退出。

---

## [v4.2.0] - 2026-08-24
### 🏛️ 机构级·四维立体空间点位引擎升级 (Institutional Space Engine)
- **彻底告别单薄算术**：引入统计学波动率带 (ATR/IV)、筹码分布密集峰 (Volume Profile & POC)、衍生品期权做市商对冲防线 (Call/Put Wall) 及微观流动性猎杀区 (Liquidity Sweep)。
- **点位深度属性标注**：在四大指数关键点位表格中，强制为每一个支撑/压力点位标注其机构逻辑属性（如 `期权Put Wall铁底`、`筹码POC磁吸`、`1.5 ATR统计超买极限`）。

---

## [v4.1.0] - 2026-08-24
### 🎯 极简实战版重构 (User-Centric Redesign)
- **全面精简与回归交易实用主义**：去除冗杂的学术公式与日志代码块，专注交付交易员盘前最需要的核心信息。

---

## [v4.0.0] - 2026-08-24
### 🏆 A股指数量化概率预测模型 v1.0 发布 (Major Release)
- **正式引入“三阶段闭环架构”**：`08:30 先验预测` $\rightarrow$ `09:25 竞价验证与概率更新` $\rightarrow$ `15:00 结果验证`。
