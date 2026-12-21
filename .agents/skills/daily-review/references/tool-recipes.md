# daily-review 工具调用与计算配方 (Tool Recipes)

## 一、数据获取配方

### 盘中快照（交易日 09:30–15:00）

- 分别调用 `get_index_kline`、`get_market_breadth`、`get_market_sentiment`、`get_sector_fund_flow`，必要时用 `get_stock_quote` 核验异动标的。
- 所有结论以当前 `as_of` 为截止点，`status=partial`；调用 `filter_intraday_impulse` 识别 10:00 分水岭真伪脉冲；`is_above_vwap` / `turnover_increasing` 只能取板块龙头股 `get_stock_timeline` 作为代理并标注代理口径，无数据时保持缺失；不写 `result` / `record-daily` 收盘台账。
- 收盘作战池写入 `next_day_watchlist`；次日由 `reconcile_watchlist_triggers` 按触发器和观测证据核销，不将自然语言建议当作已执行状态；`reconciled_phase` 记录终态核销阶段（`auction` / `close_review`），另一阶段只读继承。

### 收盘事实（15:00 后）

1. **优先调用 MCP `get_close_review_context`**：
   - 入参：`{"date_str": "YYYYMMDD", "top_sectors_count": 5}`（收盘复盘默认显式传最近已收盘交易日的 `date_str`，避免网关返回过期子块）；
   - 返回标准结构：`indices`（收盘、涨跌幅与 **OHLC**，窗口 `count=25`，含 `atr14` / `ma5` / `ma20` 与真实 20 日高低）、`sentiment`（两市量能与真实炸板率，并附 `extreme_loss_inputs`）、`breadth`（精确红盘率分布与中位数）、`top_fund_flow_sectors` / `top_gainer_sectors` / `top_outflow_sectors`、`limit_up_ladder`、`longhubang`、`mainline_limit_quality`（取样口径见 `mainline_limit_quality_basis`）、`mainline_sector_kline` / `capital_continuity_inputs`；
   - **资金流口径门禁**：只有 `data_status=ok` 且 `sector_taxonomy=eastmoney_industry` 才可作为精确评分输入；东财抖动走同花顺兜底时可能返回 `sector_fund_flow_status=ok` 但 `sector_taxonomy=ths_industry`，榜单仅保留用于定性分析，严禁精确评分或与东财封板质量跨口径拼接；
   - **封板质量门禁**：`mainline_limit_quality_status=ok` 且 `seal_quality_q` 非空才可用于机会分；`mainline_limit_quality_partial` / `mainline_limit_quality_no_q` 只作审计；`mainline_limit_quality_coverage` 披露采样/可用/失败；
   - 派生确定性块：`index_candle_audit.SHCI`（假阳线与日内回落幅度）、`divergence_inputs`（撕裂指数全部入参）与 `sentiment_raw_inputs`（情绪五项分原始指标 + `subscores` + `scored_weight`），直接透传纯函数，不要重新心算；
   - `sentiment_raw_inputs` 中 `volume_dev` / `promotion` 为确定性推导（附 `provenance` 与失败日期），`premium` 在最新交易日由昨日涨停池批量行情相对基准超额推导（历史日期或批量不可得时为 `null`）；五项权重为 25/20/20/20/15，`calculate_market_sentiment_score` 按可得权重归一化并返回 `normalized_from_weight` 与 `scored_weight`（如缺 `premium` 为 0.80，仅缺 `volume_dev` 为 0.85），有效权重 `<70%` 返回 `N/A`。
   - `candidate_snapshots`：自动汇总高标、主线领涨（涨幅榜与净流入榜龙头）与龙虎榜净买前 3 的现价、成交额、5/10/20 日均线与容量中军标签（去重后最多 12 只），供作战池直接引用。
   - **日期一致性门禁**：`date_str` 对情绪 / 天梯 / 龙虎榜 / 板块封板质量生效；指数、广度、资金流网关无历史日期参数。请求日期与子块真实日期不一致或无法核验时，该子块按**缺失**处理并写入 `missing` / `conflicts` / `date_consistency`；省略 `date_str` 时也会以数据锚点日期校验并剔除过期子块。复盘更早历史日期时二八撕裂与资金延续审计不可执行，必须降级为定性结论。
2. **多日资金延续性核验**：
   - 优先消费 `capital_continuity_inputs`：`amount_ratio` 取 `mainline_sector_kline.amount_ratio_1d`，`break_rate` 取板块炸板率，`trigger_count` 取 `touched_count`；**不得用净流入占比冒充成交额比**；
   - 需要跨日核验时调用 MCP `get_sector_fund_flow(count=10, days=2)`；`days>1` 时任一板块历史失败即整体 `data_status=partial`，按公共契约不得参与精确计算，此时退化为 `days=1` 的定性描述，或直接标注资金延续不可用；
   - `calculate_capital_continuity` 返回 `usable_for_opportunity=false` 时，不得把该分值送入收盘机会分；
   - 输出结构化《次日实战候选作战池》。

---

## 二、确定性计算函数配方

| 计算目标 | 命令行调用入口 | 核心输入参数 |
|---|---|---|
| **一键收盘复盘流水线（推荐）** | `python scripts/calculate.py calculate_daily_review_pipeline --input close_ctx.json`（或 `--json '{"context": ..., "market_regime": "S2", "previous_mainline": {"sector": "化学制药", "state": "启动"}}'`） | 一次串联 ATR、假阳线、二八撕裂、情绪回灌、极端大面、梯队健康度、资金延续、容量门槛、昨日主线演变验证、机会分与仓位预算 |
| **昨日主线演变验证** | `python scripts/calculate.py calculate_mainline_evolution --json '{"previous_mainline": {"sector": "化学制药", "state": "启动"}, "today_change_pct": 2.4, "today_net_inflow_yi": 18.5, "amount_ratio_1d": 1.2, "core_trend": "above_ma20", "sealed_count": 6}'` | 输出延续裁决（`continued_strengthened` / `healthy_divergence` / `weakened_or_falsified`）与 5 阶段生命周期（潜伏/启动/扩散/加速/衰退） |
| **量能偏离** | `python scripts/calculate.py calculate_volume_deviation --json '{"current_turnover": 13836.52, "previous_turnovers": [13838.05, 13839.41, 13840.19, 13840.78, 13842.29]}'` | 当日成交额 + 前 N 日均量（单位一致即可）；不足 3 个有效样本返回 `N/A` |
| **连板晋级率（计数近似）** | `python scripts/calculate.py calculate_promotion_rate --json '{"today_ladder": [{"height": "2 连板", "count": 8}, {"height": "1 连板", "count": 41}], "previous_ladder": [{"height": "1 连板", "count": 40}]}'` | 今日与昨日天梯（列表或 `{层级: 家数}` 均可）；口径为 `Σ今日(n+1 板)/Σ昨日(n 板)`，输出 `basis=count_proxy`，不得表述为逐股晋级率 |
| **情绪五项分映射（必经）** | `python scripts/calculate.py calculate_sentiment_subscores --json '{"up_ratio": 33.19, "premium": 2.4, "promotion": 55, "break_rate": 19.5, "volume_dev": -8}'` | 五项原始指标（%）；缺失项留 `null`，函数返回 `missing` 与 `scored_weight`，映射表见函数 `mapping` 字段 |
| **假阳线与日内回落（必经）** | `python scripts/calculate.py calculate_fake_positive_candle --json '{"open_price": 3960, "high": 3975, "low": 3930, "close": 3940, "previous_close": 3932}'` | 指数 OHLC + 昨收；输出 `is_fake_positive` / `is_fake_positive_trap` / `intraday_pullback_pct`（占昨收百分比） |
| **二八撕裂与假阳线审计** | `python scripts/calculate.py calculate_market_divergence_index --json '{"index_pct": 0.45, "breadth_ratio": 24.5, "median_pct": -1.8, "fake_positive_trap": true, "intraday_pullback_pct": 1.9}'` | `index_pct` / `breadth_ratio` / `median_pct` **必填**；假阳线证据优先用 `fake_positive_trap` + `intraday_pullback_pct`（历史别名 `high_low_spread` 同为百分比）。两者都缺时返回 `trap_unverified=true` 与 `status=partial` |
| **情绪五项加权分** | `python scripts/calculate.py calculate_market_sentiment_score --json '{"breadth_score": 33.19, "limit_score": 74, "ladder_score": 68.75, "blown_score": 61, "amount_score": 30, "volume_dev": -8, "up_ratio": 33.19, "coverage": "85%", "divergence_penalty": 20, "divergence_cap": true}'` | 五个分项取自 `calculate_sentiment_subscores`；`divergence_penalty` / `divergence_cap` **必填**（缺任一即 `N/A`）；`coverage` 接受数值或 `"85%"`；按可得权重归一化并返回 `normalized_from_weight`；顺序固定为「分项合计 → 撕裂扣分 → 统一封顶 min(当前分,60)」，缩量与撕裂封顶只统一生效一次 |
| **极端大面与流动性踩踏** | `python scripts/calculate.py calculate_extreme_loss_effect --json '{"limit_down_count": 12, "limit_down_sealed_amount_yi": 12.0, "nuclear_count": 1, "nuclear_sealed_max_yi": 3.2}'` | 优先取证据包 `sentiment.extreme_loss_inputs`；`big_face_count` 公开网关不提供，保持 `null`；封单/核按钮/单只最大封单全缺时返回 `N/A`，不得输出「安全区间」 |
| **次日全局仓位预算** | `python scripts/calculate.py calculate_tactical_position_budget --json '{"sentiment_total": 33.55, "market_regime": "S5", "divergence_level": "extreme_polarization", "short_term_veto": false, "extreme_loss_ratio": null}'` | `sentiment_total` / `market_regime`（S0–S6）/ `divergence_level` **必填**；`short_term_veto` 为真时单票先锋额度归零且总仓位 ≤30%；`extreme_loss_ratio` 口径 `big_face_count / max(涨停+炸板, 1) × 100`，缺失时输出 `extreme_loss_unverified=true` |
| **连板梯队健康度** | `python scripts/calculate.py calculate_ladder_health --json '{"ladder_distribution": [{"height": "4 连板", "count": 1}, {"height": "1 连板", "count": 15}]}'` | 直接透传 MCP `limit_up_ladder.ladder_distribution`（列表或 `{层级: 家数}` 均可）；最高板 ≥4 且断层 ≥2 触发孤桩龙头预警 |
| **收盘机会分（台账 `--opportunity`）** | `python scripts/calculate.py calculate_opportunity_score --json '{"mode": "close", "sentiment_score": 33.55, "mainline_quality": 78, "capital_continuity": 70, "divergence_penalty": 20, "coverage": "85%"}'` | `mainline_quality` = 主线 `seal_quality_q`（触板 <3 家为 `null` 时不得用全市场炸板率替代） |
| **资金延续评分** | `python scripts/calculate.py calculate_capital_continuity --json '{"amount_ratio": 0.85, "break_rate": 0.0909, "trigger_count": 5}'` | 直接取 `capital_continuity_inputs` 的 `amount_ratio` / `break_rate` / `trigger_count`；`amount_ratio` 必须是板块成交额比（`amount_ratio_1d`），**不得用净流入占比**；`amount_ratio>1` 时 `volume_saturated=true`；`usable_for_opportunity=false` 时不得送入机会分 |
| **存量吸血极化度** | `python scripts/calculate.py calculate_sector_cannibalization --json '{"leader_sector_turnover_share": 12.5, "market_amount_ratio": 0.95, "outflow_sectors_loss_rate": 2.1}'` | 领涨占比、两市成交额比、流出板块跌幅；输出 siphon_index 与受损板块 |
| **盘中分时脉冲真伪拦截** | `python scripts/calculate.py filter_intraday_impulse --json '{"current_time": "09:50", "sector_gain": 3.1, "is_above_vwap": false, "pullback_broken": true}'` | `current_time`, `sector_gain`, `is_above_vwap`, `pullback_broken`；10:00 分水岭拦截诱多陷阱 |
| **实际 Z_ATR 状态** | `python scripts/calculate.py calculate_atr_state --json '{"close": 3940, "previous_close": 3932, "atr14": 35}'` | `close`, `previous_close`, `atr14`（取证据包 `indices.SHCI.atr14`，窗口已扩到 25 根） |
| **多分类 Brier 误差** | `python scripts/calculate.py calculate_multiclass_brier --json '{"probabilities": {"up": 0.36, "side": 0.48, "down": 0.16}, "actual_state": "side"}'` | `probabilities`, `actual_state` |

### 撕裂结果必须回灌情绪总分（强制）

1. 先调用 `calculate_market_divergence_index` 得到 `score_penalty` / `cap_applied`；
2. 再调用 `calculate_market_sentiment_score(..., divergence_penalty=<score_penalty>, divergence_cap=<cap_applied>)`——**两个参数必填**，漏传直接返回 `N/A`；
3. 报告、`record-daily --sentiment-total` 与仓位预算全部使用**回灌后**的最终分。
   顺序为「分项合计 → 撕裂扣分 → 统一封顶 min(当前分,60)」；`shrinking_cap_applied` 或 `divergence_cap_applied` 任一为真时最终分必须 $\le 60$。只展示「二八撕裂预警」却把未扣分的原始加权分写进总分，视为口径造假。
4. 台账字段分离：全市场撕裂写入 `record-daily --market-divergence-type`，中军/龙头背离写入 `--divergence-type`，二者不可互相替代。

### 触发器阶段锁（必须）

```bash
python scripts/calculate.py reconcile_watchlist_triggers --json '{
  "triggers": [{"id": "T1", "trigger_type": "竞价强弱", "condition": "竞价高开>2.5%", "status": "pending"}],
  "observations": {"T1": {"met": true, "observed_value": "高开+3.8%"}},
  "phase": "auction"
}'
```

- `trigger_type=竞价强弱`：仅 `phase="auction"`（9:25）终态核销；`phase="close_review"` 调用只读继承原状态与 `reconciled_phase`，不得改写。
- `trigger_type=分时均线` / `中军承接`：9:25 调用保持 `pending`，由 15:00 `phase="close_review"` 终态核销。
- 核销输出行必须回写 `reconciled_phase: "auction" | "close_review"`；另一阶段不得覆盖已核销状态。

---

## 三、台账回测与不可变 Artifact 落地

```bash
# 15:00 收盘后：记录收盘结果（自动双写 close_actual Artifact）
python scripts/stock_prompt.py eval result --date YYYY-MM-DD --z-atr 0.22 \
    --top-sectors 农业种植,半导体,城市更新 --close 3940.55 --high 3955.0 --low 3930.0 --top1-sector-change 3.8 \
    --coverage 85% --coverage-band high --data-status ok --as-of "YYYY-MM-DD 15:00 +08:00"

# 记录每日情绪与主线状态（自动双写 daily_score Artifact；--normalized-from-weight 传函数实际返回值，五项齐全传 1.0）
python scripts/stock_prompt.py eval record-daily --date YYYY-MM-DD \
    --sentiment-total 33.55 --normalized-from-weight 0.80 --capital-continuity 70 --opportunity 41 \
    --mainline-sector 农业种植 --mainline-state 分歧 --market-divergence-type extreme_polarization \
    --coverage 85% --coverage-band high --data-status ok --as-of "YYYY-MM-DD 15:00 +08:00"

# 交接落盘（daily 必填 review_delta；完整交接受 15:00 时段门禁约束）
python scripts/stock_prompt.py handoff write --stdin
```

- 当日写入才受实时时段窗口约束（`close_review` 15:00 之后放行）；过去交易日的补录以及当日窗口外写入都必须显式 `--backfill`（API `allow_backfill=True`），记录标记 `backfill=true`，且仍必须是有效交易日。补录的盘前/竞价预测默认排除在 Brier、方向与主线命中率之外，`eval report --include-backfill` 仅用于显式复核。
- 不传 `--coverage / --coverage-band / --data-status` 时，镜像出的 Artifact 会恒为 `status=degraded` 并带 `gate_inputs_missing`，下游无法区分「真降级」与「没传字段」。
