# 🌐 stock-prompt 跨 Skill 交易闭环协同流水线演进计划 (Cross-Skill Pipeline Roadmap)

> **目标**：以 4 个专业研究 Skill 和 1 个轻量编排 Router，形成具备 **时段感知路由 ➡️ 程序化交接 ➡️ 盘前盘后自校准 ➡️ 板块标的深度穿透** 的研究闭环。Router 只做分流和交接，不代替专业分析。

## 实施状态（v8.1.12）

- 已完成：单一 `registry.json`、版本一致性检查、21 个 MCP 工具清单对齐（17 个数据/上下文工具 + 4 个研究闭环工具）。
- 已完成：Handoff Schema、原子存储 CLI、台账版本隔离和 legacy 迁移。
- 已完成：`stock-research-router` 编排 Skill、机器产物 Schema、CI 多 Python 版本矩阵。
- 已完成：Artifact 双写适配器、Artifact 优先读取与 Handoff 降级、四类上下文型 MCP 工具。
- 已完成：UI 事件 Schema 与确定性事件路由器；真实 UI 宿主仍属于外部交付范围。
- 已完成：Git/Release ZIP 双来源更新、24 小时非打扰提醒、安装来源追踪和带校验和的自动发布资产。
- 已完成（v8.1.0）：实战风控与资金分配引擎——次日全局仓位总控、极端大面防爆雷、板块成交容量门槛、资金跷跷板矩阵、阶梯动态止盈与逆势加仓硬拦截，均以 `tools/calculations/` 纯函数落地。
- 已完成（v8.1.1）：MCP 多源数据口径显式化与数据源排雷——公司质量层恢复可用、板块按 `total` 全量分页与 37 个映射修正，资金流 / 情绪 / 板块 K 线口径标签与降级台账。
- 已完成（v8.1.2）：板块轮动逻辑交易员视角审计修复——`assess_rotation_effectiveness` 移除乐观默认值、`calculate_sector_cannibalization` 分类互斥有序、`validate_sector_capacity` 修复 OR 后门并支持基准归一化、`calculate_rotation_state` 补齐 State 2 证据、`map_capital_seesaw_matrix` 区分规则推演与实测证据；新增 `calculate_rotation_migration` 与 `map_exhaustion_to_lifecycle`，`get_rotation_context` 补齐 5 区块承诺字段，战术结论经 `eval_tracker.py` 台账化并可被次日证伪。
- 已完成（v8.1.3）：全项目二次审计修复——`tools/calculations/` 消除仓位预算死分支与盘中脉冲/情绪机会分乐观默认；MCP 服务端修正均线除数、区间涨幅 `N-1` 段口径、`data_date` 键名、商誉口径与篮子复权回退，新增 `breadth_red_ratio` 修复二八分化死分支、`core_data_available` 使个股诊断核心数据全失时判 `unavailable`、无年线证据时威科夫不再默认牛市主升；`eval_tracker.py` 换主线清理旧状态与迁移计数修正；`update_manager.py` 版本哨兵与缓存 `fsync`；修复一处测试假阳性并补齐回归用例（全量 312 项全绿）。
- 已完成（v8.1.8）：盘前推演数据锚点与门禁——`get_preopen_context` 情绪/天梯强制锚定最近已完成交易日并输出 `date_consistency`；空池改为 `unavailable`；利好透支、竞价红绿灯、机会分与贝叶斯先验的缺参/非法输入一律 `N/A`；盘前战报卡补齐时间基准、覆盖率、数据状态、置信度与三态概率校验。
- 已完成（v8.1.9）：5 日轮动严格化——中军/龙头背离与周期判定缺参 `N/A`；SEI 六项原始指标齐全才推导；资金流 `partial` 保留用于定性分析；覆盖率升级为日权重 × 主线块覆盖；盘中调用强制 `partial` 并锚定最近已完成交易日；轮动卡补时间基准、覆盖率、SEI 自洽校验。
- 已完成（v8.1.10）：当天强势板块链路——partial 资金流保留并显式标注口径；封板质量按 ok/partial/no_q 分级，Q 不可用时回退净流入榜；补齐主线板块量价（`amount_ratio_1d` / 均线 / 净流入）与资金延续输入；日线战报卡主线表增加六列语义校验。
- 已完成（v8.1.11）：个股诊断链路——硬门禁生命周期归一化与 `kline_count` 修复；分型 hints 来源回显并从均线/龙虎榜/财务补充证据；精简 K 线附 60 根供威科夫区间判定；持仓/筹码/移动止盈输入纪律；个股卡 archetype↔model、风险↔逻辑、覆盖率↔置信度校验。
- 已完成（v8.1.12）：跨 Skill 一致性——Router 收盘窗口统一 15:00–21:00、五 Skill 首屏时间基准与 summary_card；preopen/close 情绪与 stock 公司质量 partial 保留；daily/stock Handoff 补门禁字段；个股卡补 time_basis/data_status；MCP sector_count 与资金流条件上限校验；自动分型补采涨停/板块领涨。
- 兼容演进：MCP v2 信封保留旧顶层字段；传输/缓存和报告卡公共组件已从入口拆出，业务工具与四类排版继续按测试覆盖逐步细分。
- 下一阶段工程主计划以 [Agent 工具化与 Skill 解耦实施计划](AGENT_TOOLING_REFACTOR_PLAN.md) 为准；未来 UI/宿主交互边界见 [UI 交互与模型推理分层设计](UI_MODEL_SEPARATION_DESIGN.md)。本 Roadmap 只保留产品级里程碑，不重复定义机器契约。

---

## 🗺️ 全景流水线架构 (System Blueprint)

```text
                                  ┌─────────────────────────────┐
                                  │   🧭 智能时段与意图总路由    │
                                  │   (Master Context Router)   │
                                  └──────────────┬──────────────┘
                                                 │
          ┌───────────────────────┬──────────────┴──────────────┬─────────────────────────┐
          │ (08:30–09:25 / 09:25) │                             │ (15:00–21:00 收盘后)   │ (周末/中期分析)
          ▼                       │                             ▼                         ▼
┌──────────────────┐              │                   ┌──────────────────┐      ┌──────────────────┐
│ market-prediction│              │                   │   daily-review   │      │ sector-rotation  │
│  🌅 盘前全景推演  │              │                   │  🌇 盘后共振复盘  │      │  🔄 5日板块轮动  │
└─────────┬────────┘              │                   └─────────┬────────┘      └────────┬─────────┘
          │                       │                             │                        │
          │ 1. 写入当日预测快照    │                             │ 2. 读取盘前预测快照    │ 3. 输出强化主线中军池
          │   (Prediction State)  │                             │    自动计算 Brier 闭环 │    (Mainline Pool)
          ▼                       │                             ▼                        ▼
┌─────────────────────────────────┴──────────────────────────────────────────────────────┐
│                    🧠 共享证据与 Artifact 总线 (Evidence / Artifact Bus)              │
│   • 当日大盘 Regime / 指数空间点位 / 机会函数评分 / 主线板块强度 / 领航中军标的池      │
└─────────────────────────────────┬──────────────────────────────────────────────────────┘
                                  │
                                  │ 4. 用户输入任意个股代码 / 名称 (一键穿透)
                                  ▼
                    ┌───────────────────────────┐
                    │      stock-analysis       │
                    │  🔍 个股威科夫与赔率诊断   │
                    │ (继承L1市场+L2板块上下文) │
                    └───────────────────────────┘
```

---

## 🏛️ 四大核心支柱设计

### 1. 🧭 支柱一：智能时段感知与意图总路由 (Time & Intent Gateway)
- **时段感知调度契约**：
  - `08:30 – 09:15`：默认唤醒 `market-prediction`，输出大盘三态分布、关键阻力支撑与机会函数分。
  - `09:25 – 09:30`：输入“9:25/竞价”时，自动调度 `market-prediction` 执行竞价三维贝叶斯后验更新。
  - `15:00 – 21:00`：默认唤醒 `daily-review`，复盘全天领涨板块产业链共振，并自动对比早盘预测计算校准度。
  - `周五收盘 / 周末`：默认推荐 `sector-rotation`，复盘近 5 日资金迁移矩阵与主线生命周期。
  - `股票代码 / 名称`：任意时段输入（如 `000938` / `中际旭创`），自动唤醒 `stock-analysis` 进行八层证据深度诊断。

---

### 2. 🎯 支柱二：盘前 ↔ 盘后预测校准闭环 (Prediction ↔ Review Calibration)
- **预测快照规范 (`Prediction Snapshot`)**：
  盘前推演完成后，输出标准化轻量 JSON 预测快照至会话上下文：
  ```json
  {
    "date": "2026-09-01",
    "predicted_regime": "S3",
    "forecast_prob": {"Up": 0.55, "Side": 0.30, "Down": 0.15},
    "predicted_range": {"R1": 3885, "S1": 3840},
    "opportunity_score": 78,
    "top_themes": ["CPO光通信", "PCB覆铜板", "低空经济"]
  }
  ```
- **盘后自动校准矩阵 (`Calibration Engine`)**：
  独立 Calibration Engine 消费 Prediction Artifact 与 CloseActual Artifact，评估：
  - **大盘点位命中率**：收盘价是否落在 $[S_1, R_1]$ 预估波动区间。
  - **主线命中率 (Hit Rate)**：早盘推演的前 3 主线是否有 $\ge 2$ 个进入全市场实际领涨 Top 10%。
  - **概率精确度 (Brier Score)**：三态（涨/震/跌）归一化多分类 Brier，
    $Brier = \frac{1}{2N}\sum_{t=1}^{N}\sum_{c \in \{up,side,down\}} (f_{t,c} - o_{t,c})^2$，
    取值 **0–1**（除以 $K-1=2$ 归一化，越低越好）。均匀先验基线为 **1/3**，只有低于基线才说明预测有信息量；
    台账评级阈值为「优 < 0.15 / 良 < 0.25 / 差 ≥ 0.25」。概率分布合计不等于 100（或 0–1 制不等于 1）时
    返回 `N/A` 并排除出统计，禁止静默归一化。实现见 `tools/calculations/metrics.py`（`multiclass-brier-v2`）
    与 `tools/probability_contract.py`（量纲与合计的单一事实源）。

---

### 3. 🔗 支柱三：板块到个股的一键深度穿透 (Sector ➡️ Stock Propagation)
- **快捷穿透入口**：
  `daily-review` 与 `sector-rotation` 输出的每个领航龙头与中军标的均带有穿透参数：
  > 📌 **标的穿透池**：
  > 1. `中际旭创 (300308)` — [CPO中军 ｜ 强化期 ｜ 资金延续 88分] ➡️ *回复 `诊断 300308` 深度穿透*
  > 2. `沪电股份 (002463)` — [PCB核心 ｜ 启动期 ｜ 资金延续 82分] ➡️ *回复 `诊断 002463` 深度穿透*
- **减少重复采集机制 (Context Reuse)**：
  `stock-analysis` 可复用最近有效交接中的 Layer 1（大盘环境）和 Layer 2（板块共振）候选证据，但必须核验时点、来源、口径和覆盖率；冲突或过期时独立补采并重新裁决。不承诺未经测量的固定提速倍数。

---

### 4. 📱 支柱四：完整分析的精简展示层 (Mobile Summary View)
- **展示层边界**：单屏内容来自已经完成的完整分析，只压缩表达，不减少数据门槛、证据审计或竞争假设；个股诊断仍不提供快速/简版分析模式。
- **单屏极简交付**：
  - 盘前：大盘三态分布条 + 今日机会分 + 核心关注主线（1 屏内）。
  - 盘后：主线排行榜 + 中军标的池 + 避险提示（1 屏内）。
  - 个股：30 秒核心结论表 + 3 大关键位 + 证伪纪律（1 屏内）。

---

## 🛠️ 四阶段实施路线图 (Implementation Phases) — 四阶段均已落地

```text
Phase 1: 规范解耦与防幻觉统一 (Foundation & Parity)
   ├── 4 大 Skill 统一引入「防幻觉保险丝」与「P0-P5 数据源优先级」
   └── 将各技能详细 JSON Schema 抽离至 references/ 目录

Phase 2: 板块到个股穿透链路 (Sector-to-Stock Propagation)
   ├── 在 daily-review 与 sector-rotation 中加入标准化穿透入口
   └── 在 stock-analysis 中加入上下文感知与继承协议

Phase 3: 盘前盘后自校准引擎 (Calibration & Brier Loop)
   ├── 在 market-prediction 中定义结构化预测快照输出
   └── 在 daily-review 中实现盘前预测自动回测与 Brier Score 计算模块

Phase 4: 全局路由与长图徽章升级 (Router & Card Badges)
   ├── 升级 generate_report_card.py 支持校准度看板与社交分享卡
   └── 全量同步跨平台 prompts/ 库，并通过 install_skills.py 分发到 Gemini / Antigravity / Codex 等目标环境
```

---

*本规划由 stock-prompt 量化策略组制定 | 旨在构建 A 股严肃研究与自进化交易闭环生态。*
