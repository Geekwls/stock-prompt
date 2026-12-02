# daily-review 工具调用与计算配方 (Tool Recipes)

## 一、数据获取配方

### 盘中快照（交易日 09:30–15:00）

- 分别调用 `get_index_kline`、`get_market_breadth`、`get_market_sentiment`、`get_sector_fund_flow`，必要时用 `get_stock_quote` 核验异动标的。
- 所有结论以当前 `as_of` 为截止点，`status=partial`；调用 `filter_intraday_impulse` 识别 10:00 分水岭真伪脉冲；不写 `result` / `record-daily` 收盘台账。
- 收盘作战池写入 `next_day_watchlist`；次日由 `reconcile_watchlist_triggers` 按触发器和观测证据核销，不将自然语言建议当作已执行状态。

### 收盘事实（15:00 后）

1. **优先调用 MCP `get_close_review_context`**：
   - 入参：`{"date_str": "YYYYMMDD", "top_sectors_count": 5}`
   - 返回标准结构：`indices`（收盘与涨跌幅）、`sentiment`（两市量能与真实炸板率）、`breadth`（精确红盘率分布）、`top_fund_flow_sectors`（主力资金排行榜）与 `mainline_limit_quality`（领涨主线封板质量）；
   - 调用 `calculate_market_divergence_index` 审计二八极端撕裂与假阳线诱多。
2. **多日资金延续性核验**：
   - 调用 MCP `get_sector_fund_flow(count=10, days=2)` 获取主线板块主力资金连续性；
   - 输出结构化《次日实战候选作战池》。

---

## 二、确定性计算函数配方

| 计算目标 | 命令行调用入口 | 核心输入参数 |
|---|---|---|
| **二八撕裂与假阳线审计** | `python scripts/calculate.py calculate_market_divergence_index --json '{"index_pct": 0.45, "breadth_ratio": 24.5, "median_pct": -1.8, "is_fake_positive": true}'` | `index_pct`, `breadth_ratio`, `median_pct`, `is_fake_positive`；输出极化指数与 `score_penalty` / `cap_applied`（同义 `divergence_penalty` / `divergence_cap`） |
| **极端大面与流动性踩踏** | `python scripts/calculate.py calculate_extreme_loss_effect --json '{"limit_down_count": 18, "limit_down_sealed_amount_yi": 35.0, "nuclear_count": 3, "big_face_count": 16}'` | 跌停封单与大面数；触发 short_term_veto 时严禁追涨任何连板 |
| **次日全局仓位预算** | `python scripts/calculate.py calculate_tactical_position_budget --json '{"sentiment_total": 52.0, "market_regime": "S2", "divergence_level": "extreme_polarization"}'` | 情绪分、Regime、二八割裂度；`extreme_polarization` 为规范值，`severe_divergence` 仅为历史别名；输出次日建议最大总仓位上限与单票配额 |
| **盘中分时脉冲真伪拦截** | `python scripts/calculate.py filter_intraday_impulse --json '{"current_time": "09:50", "sector_gain": 3.1, "is_above_vwap": false, "pullback_broken": true}'` | `current_time`, `sector_gain`, `is_above_vwap`, `pullback_broken`；10:00 分水岭拦截诱多陷阱 |
| **情绪五项加权分** | `python scripts/calculate.py calculate_market_sentiment_score --json '{"amount_score": 75, "breadth_score": 60, "limit_score": 70, "blown_score": 65, "ladder_score": 60, "volume_dev": -5, "up_ratio": 58, "coverage": 100, "divergence_penalty": 20, "divergence_cap": true}'` | 5项维度分 (0-100)、`volume_dev`、`up_ratio`、`coverage`；缩量且红盘占优时自动封顶 60；**必须把撕裂指数的 `score_penalty` / `cap_applied` 透传为 `divergence_penalty` / `divergence_cap`**（0–20），顺序为缩量封顶 → 扣分 → 撕裂封顶，输出 `divergence_penalty_applied` / `divergence_cap_applied` |
| **连板梯队健康度** | `python scripts/calculate.py calculate_ladder_health --json '{"ladder_distribution": {"7": 1, "6": 0, "5": 0, "4": 0, "3": 0, "2": 2, "1": 15}}'` | `ladder_distribution` 字典；最高板 $\ge 4$ 且断层 $\ge 2$ 触发孤桩龙头预警 |
| **存量吸血极化度** | `python scripts/calculate.py calculate_sector_cannibalization --json '{"leader_sector_turnover_share": 12.5, "market_amount_ratio": 0.95, "outflow_sectors_loss_rate": 2.1}'` | 领涨占比、两市成交额比、流出板块跌幅；输出 siphon_index 与受损板块 |
| **资金延续评分** | `python scripts/calculate.py calculate_capital_continuity --json '{"amount_ratio": 0.85, "break_rate": 0.0909, "trigger_count": 5}'` | `amount_ratio`, `break_rate`, `trigger_count` |
| **实际 Z_ATR 状态** | `python scripts/calculate.py calculate_atr_state --json '{"close": 3940, "previous_close": 3932, "atr14": 35}'` | `close`, `previous_close`, `atr14` |
| **多分类 Brier 误差** | `python scripts/calculate.py calculate_multiclass_brier --json '{"probabilities": {"up": 0.36, "side": 0.48, "down": 0.16}, "actual_state": "side"}'` | `probabilities`, `actual_state` |

### 撕裂结果必须回灌情绪总分（强制）

1. 先调用 `calculate_market_divergence_index` 得到 `score_penalty` / `cap_applied`；
2. 再调用 `calculate_market_sentiment_score(..., divergence_penalty=<score_penalty>, divergence_cap=<cap_applied>)`；
3. 报告、`record-daily --sentiment-total` 与仓位预算全部使用**回灌后**的最终分。
   `cap_applied=true` 时最终分必须 $\le 60$。只展示「二八撕裂预警」却把未扣分的原始加权分写进总分，视为口径造假。
4. 台账字段分离：全市场撕裂写入 `record-daily --market-divergence-type`，中军/龙头背离写入 `--divergence-type`，二者不可互相替代。

---

## 三、台账回测与不可变 Artifact 落地

```bash
# 15:00 收盘后：记录收盘结果（自动双写 close_actual Artifact）
python scripts/stock_prompt.py eval result --date YYYY-MM-DD --z-atr 0.22     --top-sectors 农业种植,半导体,城市更新 --close 3940.55 --high 3955.0 --low 3930.0 --top1-sector-change 3.8

# 记录每日情绪与主线状态转移（自动双写 daily_score Artifact）
python scripts/stock_prompt.py eval record-daily --date YYYY-MM-DD     --sentiment-total 68 --capital-continuity 75 --opportunity 54     --mainline-sector 农业种植 --mainline-state 强化
```
