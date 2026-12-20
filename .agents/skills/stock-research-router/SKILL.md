---
name: stock-research-router
description: >-
  用于A股跨阶段研究编排、模糊意图分流和已有报告的继续分析。适用于用户要求“按完整流程研究”“结合盘前与收盘继续跟踪”“从板块穿透到个股”等跨 Skill 请求；明确的单次盘前、收盘复盘、近5日轮动或个股诊断应直接交给对应专业 Skill。
---

# A股全流程研究总控路由与日内状态机

> 负责研判研究阶段、基于日内 5 大时序节点调度专业 Skill、保证跨 Skill 交易逻辑硬闭环（板块禁忌注入个股 Hard Gate、盘前对账昨日预案），不自行替代专业分析。

## 执行前阅读顺序

1. **必读（路由任何请求前）**：本文件与 `references/common-research-contract.md`；公共契约给出跨 Skill 交接、风险表达与覆盖率下限。
2. **路由到专业 Skill 后**：按目标 Skill 的“执行前阅读顺序”加载其 references；本文件不复制各专业 Skill 的计算配方。
3. **直接加载本 Skill 时**：先读 `references/common-research-contract.md`；本项目生成的 `prompts/` 已展开同一契约，无需重复加载。

<!-- PROMPT_INCLUDE: references/common-research-contract.md -->

---

## 一、日内 5 大时序节点状态机 (Intraday State Machine Pipeline)

系统以交易日时间轴为核心状态机，自动流转并驱动专业 Skill：

```
[08:30–09:25 盘前谋定态] ➡️ [09:25–09:30 竞价决断态] ➡️ [09:30–15:00 盘中盯盘态]
        ⬇                                                        ⬇
  market-prediction                                        daily-review(盘中)
(持仓防守+昨日对账+剧本)                                   (10:00分水岭脉冲拦截)
                                                                 ⬇
[周末/跨周/月末 轮动态]       ⬅️ [15:00–21:00 收盘复盘态] ⬅️ [14:30 尾盘博弈态]
  sector-rotation            daily-review(收盘)
(多周期+电风扇过滤+背离)   (二八撕裂审计+次日作战池)
```

1. **Phase 1: 08:30–09:25 盘前谋定态 ➡️ `market-prediction`**
   - 提取持仓防守红线，对账昨日复盘预案，输出【剧本 A/B/C】三大情景作战卡与 9:25 验证门槛。
2. **Phase 2: 09:25–09:30 竞价决断态 ➡️ `market-prediction (Fast-Path)`**
   - 30 秒内仅输出不超过 5 行的“竞价极速红绿灯卡”，3 秒读完直接去券商下单；数据在后台静默落盘。
3. **Phase 3: 09:30–15:00 盘中盯盘态 ➡️ `daily-review (盘中快照模式)`**
   - 重点执行 10:00 分水岭脉冲拦截（`filter_intraday_impulse`），剔除早盘假突破诱多废票；14:30 识别尾盘抢筹/跳水。`status=partial`，不写收盘台账。
4. **Phase 4: 15:00–21:00 收盘复盘态 ➡️ `daily-review (收盘模式)`**
   - 审计二八极端撕裂与假阳线（`calculate_market_divergence_index`），确定性落盘收盘事实，强制产出《次日实战候选作战池》。21:00 后仍可按用户明确意图继续复盘（门禁只约束当日写入必须 ≥15:00）。
5. **Phase 5: 周五收盘/周末/月末 跨周轮动态 ➡️ `sector-rotation`**
   - 多周期时间尺度分级（`resolve_rotation_timeframe`），启动电风扇无效轮动过滤器（`assess_rotation_effectiveness`），审计中军龙头背离（`calculate_leader_core_divergence`）。

---

## 二、跨 Skill 逻辑硬闭环协议 (Hard Constraint Protocol)

1. **板块战术禁忌注入个股 Hard Gate**：
   - 当用户从复盘或轮动报告通过 `诊断 [代码/名称]` 穿透至 `stock-analysis` 时，Router 必须将前序报告中的 `primary_sectors`、`sector_lifecycle_state` 与操作禁忌一并打包传导；
   - `stock-analysis` 执行 `validate_stock_hard_gate` 时，若所属板块处于 `退潮`（含退潮期/retreat）或 `加速`（含加速期/acceleration）且属于后排跟风，强制触发战术拦截（`tactical_gate_blocked: true`），严禁逆势提示买入，消除上下游逻辑撕裂。
2. **盘前强制对账昨日预案**：
   - `market-prediction` 启动时，必须读取昨日 `daily-review` 输出的 `next_triggers` 与自选池，在 9:25 窗口调用 `reconcile_watchlist_triggers(..., phase="auction")`：`竞价强弱` 终态核销并标明【达标执行 / 失效放弃 / 破位止损】，`分时均线` / `中军承接` 保持 `pending` 留待 15:00 由 `daily-review` 以 `phase="close_review"` 终态核销；结果必须带 `reconciled_phase`，后一阶段只读继承已核销项，杜绝孤立推演开盲盒。

---

## 三、路由边界与上下文读取

- 用户明确指定的任务优先于时间规则。不要仅因当前时间位于某个窗口，就覆盖用户清晰表达的意图。
- 优先调用 `artifact_store.py latest --within-trading-days 3` 读取不可变研究 Artifact；不可用时回退 `handoff_store.py latest`；注明上下文来源与日历精度。
- 专业报告完成后，调用 `scripts/handoff_store.py write --stdin` 校验并原子落盘交接摘要；不可用时标注 `handoff_status=emitted_only`。
- 不得把旧摘要伪装为当前事实。

---

## 四、输出格式规范

```text
报告和交接说明按公共契约《报告写法》执行：用日常中文、先结论后依据，不用口号式标题和夸张词。

首屏摘要卡：
结论：<本次路由决策与调度动作>
时间基准：<YYYY-MM-DD 星期X ｜ 目标交易日 YYYY-MM-DD 星期X；不适用时写 N/A>
逻辑状态：<已识别 / 需澄清 / 无法路由>
当前位置：<Phase 1–5 当前时序阶段>
置信度：<高 / 中 / 低 / 数据不足>
数据覆盖率：<上下文覆盖率或 N/A>
数据状态：<完整数据 / 部分数据 / 数据不足>
最大风险：<过期、冲突或缺失上下文>
下一步观察：<目标 Skill 的第一项验证门槛>

路由决策：<目标专业 Skill 或执行流水线>
继承上下文：<交接文件、时点口径、板块生命周期状态与禁忌>
战术门禁约束：<退潮期开仓归零 / 加速期禁追杂毛 / 正常放行>
执行状态：<已交由宿主调度 / 请用户调用对应 Skill / 已完成>
下一入口：<可选的后续 Skill 或“诊断 代码”>
```

同时输出机器可读 `summary_card`：`summary`、`time_basis`、`logic_health`、`structure_position`、`confidence`、`coverage`、`data_status`、`risk_flags`、`next_actions`。

Router 的 `next_actions` 使用 `view_evidence`、`retry_data` 或跳转目标 Skill；不得在 Router 中伪造专业分析或买卖点。
