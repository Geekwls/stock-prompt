# market-prediction 工具调用与计算配方 (Tool Recipes)

## 一、数据获取与证据采集配方

### 1. 盘前 08:30–09:25 证据簇采集顺序
1. **优先调用 MCP `get_preopen_context`**：
   - 入参：`{"indices": ["SHCI", "SZCI", "CYB", "CSIALL"], "sectors": ["候选主线A", "候选主线B"], "date_str": "YYYYMMDD"}`；
   - `date_str` 是**证据基准日（T-1）**，不是目标交易日；省略时服务端自动取「最近已完成交易日」，锚点无法核验时情绪/天梯按缺失处理，绝不回退为今天；
   - 返回标准结构：`indices`（含 ATR14 与 MA5/20/60）、`sentiment`（两市量能/炸板率）、`ladder_summary`（连板天梯，含 `date`）、`breadth`（红盘率）；信封附 `requested_date` 与 `date_consistency`；
   - `payload.volume` 为 T-1 量能块：`ratio_5d` = T-1 两市成交额 / 前 5 个交易日均量（`turnover_billion`、`avg_turnover_5d_billion`、`samples`、`source` 一并返回）；缺失时 `missing` 含 `volume_ratio_5d`，不得心算或拿当日数据替代；
   - 检查 `data_status`：`ok` 或 `partial` 时正常提取，缺失项以 `missing` 审计；`date_consistency.blocks` 中任一块日期不一致都不得再参与精确计算；未注册 MCP 时平滑降级为网络搜索。
2. **隔夜外盘与宏观流动性补数（网络搜索）**：
   - 检索截至 8:30 的美股三指、费城半导体 SOX、中概金龙、亚太日韩股市开盘、离岸人民币 USDCNH 与富时 A50 期指。
3. **隔夜重磅利好反身性审计**：
   - 调用 `assess_catalyst_exhaustion` 评估冲高回落诱多风险。
4. **量化 Regime 分类**：
   - 调用 `classify_market_regime --json '{"preopen_context": <get_preopen_context 返回的信封或 payload>, "previous_regime": "S2"}'`；
   - 输出 `value.prior`（软混合先验）、`raw_regime`、`regime_scores`、`hysteresis_applied`、`regime_transition_warning`；`prior_basis=soft_mix` 表示 top2 分差 <15 已按 0.7/0.3 混合；
   - 五项核心输入（收盘相对 MA5/MA20、`volume.ratio_5d`、炸板率、红盘率、跌停家数）缺任一即 `N/A`。

### 2. 9:25 集合竞价极速数据与红绿灯匹配
- 调用 MCP `get_stock_timeline(symbol)` 获取第一主线龙头及容量中军的 `morning_call_auction` 字段；
- 计算龙头与指数的开盘涨跌幅、竞价量比与核按钮家数；
- 调用 `calculate_auction_traffic_light` 秒级匹配红绿灯信号与作战剧本，输出 5 行极简决策卡。
- 读取昨日 `next_triggers` 后调用 `reconcile_watchlist_triggers(..., phase="auction")`，用 9:25 观测值逐条输出 `confirmed / abandoned / stop_loss / unverifiable`，并写入 `reconciled_phase="auction"`；`竞价强弱` 在本窗口终态核销，`分时均线` / `中军承接` 保持 `pending` 留给 15:00 收盘复盘终态核销，不可凭文本猜测核销结果。
- 推荐直接执行 `python scripts/auction_capture.py --symbols 龙头A,中军B --exhaustion-level high`：内置 09:25:05 → 09:25:15 → 09:25:30 阶梯重试与 09:25:45 截止；`leader_gap`/`leader_amount_ratio` 分时与实时行情互为备源，`nuclear_count` 以情绪包核按钮近似为主源、跌停池 09:25 封死计数为备源；输出 `fields` / `missing` / `abort_reason` / `traffic_light`。若返回 `abort_reason`，调用 `eval record --market-phase auction --abort-reason <enum>` 记录归因。

---

## 二、确定性计算函数配方 (无需模型心算)

模型负责证据判档，精确计算统一调用 `scripts/calculate.py` 纯函数库：

| 计算目标 | 命令行调用入口 | 核心输入参数 |
|---|---|---|
| **ATR 三态归类** | `python scripts/calculate.py calculate_atr_state --json '{"close": 3940, "previous_close": 3932, "atr14": 35}'` | `close`, `previous_close`, `atr14` |
| **Regime 量化分类** | `python scripts/calculate.py classify_market_regime --json '{"close": 3950, "ma5": 3920, "ma20": 3905, "amount_ratio_5d": 1.15, "break_rate": "19.5%", "red_rate": "62.5%", "limit_down_count": 3, "previous_regime": "S2"}'` | 五项核心指标与 `previous_regime`；或传 `preopen_context` 直接消费 `get_preopen_context` |
| **贝叶斯后验概率** | `python scripts/calculate.py calculate_bayesian_posterior --json '{"prior": {"up": 0.3, "side": 0.5, "down": 0.2}, "likelihoods": [{"cluster": "E1", "up": 1.25, "side": 1.0, "down": 0.8}, {"cluster": "E2", "up": 1.20, "side": 1.0, "down": 0.85}, {"cluster": "E4", "up": 1.30, "side": 1.0, "down": 0.8}]}'` | `prior`, `likelihoods`（每项带 `cluster: E1/E2/E3/E4`）；E1/E2 同向强信号时较弱簇 `lr**0.6`；90% 上限需含 E4 且有效独立簇≥3（E1/E2 同向合计 1.5） |
| **空间点位与盈亏比** | `python scripts/calculate.py calculate_price_range --json '{"price": 3940, "atr14": 35, "high": 3955, "low": 3930, "previous_close": 3932, "intraday_atr14": 12}'` | `price`/`current_price`（R/S 锚点与典型价 close）、`atr14`（日线）、`high`, `low`, `previous_close`（Pivot）、`intraday_atr14`（可选，日内阈值） |
| **趋势机会得分** | `python scripts/calculate.py calculate_opportunity_score --json '{"probabilities": {"up": 36, "side": 48, "down": 16}, "space_up": 0.70, "space_down": 0.72, "mainline_quality": 80, "capital_continuity": 75, "crowding": 35, "coverage": "85%", "exhaustion_level": "high"}'` | `probabilities`, `space_up`, `space_down`, `mainline_quality`, `capital_continuity`, `crowding`, **`coverage`（必填）**；可选 `exhaustion_level`：`high` 时乘 0.75 并封顶 60 |
| **超短情绪机会分** | `python scripts/calculate.py calculate_sentiment_opportunity_score --json '{"ladder_health_score": 85, "leader_premium": null, "limit_up_count": 65, "nuclear_count": 0, "emotion_cycle": "ice_breaking", "coverage": "85%"}'` | `ladder_health_score`、`leader_premium`（0–100 映射分，非原始百分比；收盘后取 `sentiment_raw_inputs.subscores.value.limit_score`）、`limit_up_count`、`nuclear_count`、`emotion_cycle`、**`coverage`（必填）**；盘前该溢价需昨日涨停股今日行情、尚未形成且公开盘前证据包不提供，取不到就留 `null` 接受 `N/A`，**严禁估算** |
| **利好透支审计** | `python scripts/calculate.py assess_catalyst_exhaustion --json '{"catalyst_level": "heavy", "yesterday_gain": 4.5, "expected_gap": 3.2, "consecutive_up_days": 3, "cumulative_gain": 12.0}'` | `catalyst_level` / `yesterday_gain` / `expected_gap` / `consecutive_up_days` **四项必填**，缺任一即 `N/A`；`cumulative_gain` 可选。输出 `exhaustion_risk` / `fade_warning` / `fade_probability` / `suggested_action`，**不输出任何概率加成**（v3 起移除标量 `bayesian_adjustment`：标量似然无三态换算口径、历史上无消费方）；要调整概率须在 `calculate_bayesian_posterior` 的 `likelihoods` 中显式给出 `{up, side, down}` 三态乘子 |
| **9:25 竞价极速红绿灯** | `python scripts/calculate.py calculate_auction_traffic_light --json '{"index_gap": 0.3, "leader_gap": 5.2, "leader_amount_ratio": 1.8, "nuclear_count": 0, "exhaustion_level": "high"}'` | `index_gap` / `leader_gap` / `leader_amount_ratio` / `nuclear_count` **四项必填**，缺任一即 `N/A`；此时前台输出「⚪ 数据不足，放弃开仓」，不得降级为黄灯低吸；`exhaustion_level=high` 时绿灯剧本 A 动作降级为仅限 S1/Pivot 承接低吸 |
| **9:25 竞价抓取（重试+备用源）** | `python scripts/auction_capture.py --symbols 600xxx,300xxx --exhaustion-level high` | 09:25:05/15/30 重试，09:25:45 截止；输出 `fields` / `missing` / `abort_reason` / `traffic_light`；内部调用 `resolve_auction_capture` |

### Pivot 与日线 / 日内阈值口径

- Pivot 优先 `(high + low + close) / 3`；缺 high/low 时退到 `previous_close`；两者都缺则 `pivot="N/A"`、`missing=["pivot_ohlc"]`，报告原样披露，不得心算或用 MA5/MA20 替代。
- `r1/s1/r2/s2` 始终按 `price ± 乘数 × 日线 atr14` 计算，与 Pivot 来源解耦，旧调用数值不变。
- 仅当显式传入 `intraday_atr14>0` 时输出 `intraday_r2` / `intraday_s2`。9:35 前的熔断/止损只认 `intraday_s2`；日线 `s2` 是收盘空间，**禁止**当作日内阈值。

---

## 三、台账与不可变 Artifact 落地

```bash
# 盘前推演记录（写入台账并自动双写 prediction Artifact）
python scripts/stock_prompt.py eval record --date YYYY-MM-DD --market-phase preopen --regime S2 \
    --p-up 36 --p-side 48 --p-down 16 --opportunity 54 \
    --top-sector 农业种植 --top-sectors 农业种植,半导体,城市更新 --r1 3968 --s1 3912 \
    --coverage 85% --coverage-band high --data-status ok --as-of "YYYY-MM-DD 08:30 +08:00" \
    --volatility-band normal --e1 中性 --e2 中性 --e3 偏多 --e4 中性

# 9:25 竞价后验独立记录（写入台账并自动双写 auction Artifact，强制关联 parent）
python scripts/stock_prompt.py eval record --date YYYY-MM-DD --market-phase auction --regime S2 \
    --p-up 40 --p-side 45 --p-down 15 --top-sector 农业种植 \
    --coverage 85% --coverage-band high --data-status ok --as-of "YYYY-MM-DD 09:25 +08:00" \
    --abort-reason API_TIMEOUT
```

- **`--coverage` / `--as-of` 必传**：缺 `coverage` 时镜像出的 prediction / auction Artifact 会恒为 `coverage=N/A` + `status=degraded`，`probabilities` 与 `opportunity_score` 被全部抑制，`evaluate_prediction` / `view_calibration` 直接报「预测 Artifact 不含可评估概率」，Brier 闭环在 Artifact 路径上失效。
- `--data-status` 只认 `ok / partial / unavailable`（`degraded` 会被归一为 `unavailable`）。
- `--abort-reason` 仅用于 `--market-phase auction`，枚举 `API_TIMEOUT` / `FIELD_MISSING` / `MARKET_EXTREME`；`eval report` 会单独统计归因及 `API_TIMEOUT` 样本的实际上涨日/平均 Z_ATR。
