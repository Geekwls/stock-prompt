# stock-prompt 自动化测试套件与质量工程规范

本文档全面梳理 `stock-prompt` 投研系统的测试工程架构、测试金字塔分层、覆盖率标准、执行方法与 CI/CD 质量门禁。

---

## 一、测试工程概览与指标

| 指标项 | 统计值 | 说明 |
|---|---|---|
| **测试模块数** | 49 个测试模块 | 分布于 `tests/` 目录，由 `scripts/run_tests.py` 按 L1/L2/L3 分层 |
| **测试用例总数** | **以实时收集数为准（约 640+）** | 涵盖确定性数学计算、Golden 契约、实盘战法门禁、MCP 数据网关与交易日历门禁 |
| **默认快测入口** | `python scripts/run_tests.py` | 默认仅运行 L1 + L2，物理排除 L3 慢测/打包/E2E；无需外网（`tests/__init__.py` 拦截非本机连接） |
| **测试通过率** | 以最近一次完整运行与 CI 为准 | 文档不固化未复跑的历史结果 |
| **测试环境要求** | Python 3.10+ | 仅依赖标准库 `unittest`；业务契约校验已解耦 Pillow，仅图像渲染测试依赖可选 `Pillow` |

---

## 二、四层测试分层与物理护栏

| 层级 | 命令 | 覆盖内容 | AI 默认行为 |
| --- | --- | --- | --- |
| **L0 静态门禁** | `python scripts/run_tests.py --tier l0` | 版本/Schema/Prompt 契约与母本/捆绑脚本防漂移 | 每次改完必跑 |
| **L1 极速单测（`unit`）** | `python scripts/run_tests.py --tier unit` | 纯计算函数、状态机、风控门禁、报告校验、交易日历 | 只跑改动相关模块 |
| **L2 核心契约（`core`）** | `python scripts/run_tests.py --tier core` | Golden 冻结样本与不变量、Schema 同构、存储/台账/MCP 聚合接线 | 核心逻辑或契约变更时跑 |
| **L3 慢速/E2E（`slow`）** | `python scripts/run_tests.py --tier slow` | 发布 Zip 打包、安装器自检、`doctor`、CLI 子进程、端到端管道；真实外网烟测另隔离于 `.github/workflows/mcp-nightly.yml` | 默认排除，按需显式触发 |

### Golden Fixtures 与 FMEA 准入
- 冻结输入与不变量基线：`tests/fixtures/golden/daily_review_pipeline.json` 与 `tests/fixtures/golden/contracts.json`（由 `tests/test_golden_contracts.py` 守护）。
- **禁止未经业务依据与用户授权自动修改 Golden 预期**。
- 高风险故障模式与防御测试映射见 [`docs/FAILURE_MODES.md`](./FAILURE_MODES.md)。

### 业务验证边界
> 测试通过仅代表**代码正确性**与**业务契约符合性**，不代表预测概率或交易策略具备实际超额收益（业务有效性）。实盘预测质量由 `scripts/eval_tracker.py` 滚动台账独立核验。

---

## 三、测试用例分类与清单详解

### 1. 结构一致性与公共契约测试 (Contracts & Parity)
保障多平台（Antigravity / Gemini / Codex / WorkBuddy）Prompt、版本与 Schema 绝对零漂移。

| 测试文件 | 用例数 | 核心验证内容 |
|---|:---:|---|
| [`test_agent_output_contract.py`](../tests/test_agent_output_contract.py) | 2 | 验证所有 5 大 Skill 必须在输出中声明公共首屏摘要卡字段（结论、逻辑状态、位置、置信度、覆盖率、数据状态、最大风险、下一步观察） |
| [`test_schema_parity.py`](../tests/test_schema_parity.py) | 1 | 校验 JSON Schema 定义与运行时代码字段完全同构 |
| [`test_version_parity.py`](../tests/test_version_parity.py) | 7 | 校验 `version.json`、`plugin.json`、`registry.json`、`CHANGELOG.md` 与 Git Tag 版本绝对同步 |
| [`test_sync_prompts.py`](../tests/test_sync_prompts.py) | 4 | 校验 Prompt 宏替换 (`PROMPT_INCLUDE`) 解析与母本展开正确性 |
| [`test_registry.py`](../tests/test_registry.py) | 2 | 校验 Skill 注册表路径与捆绑脚本清单 |
| [`test_release_assets.py`](../tests/test_release_assets.py) | 1 | 验证发布打包资产完整性 |

---

### 2. 确定性纯函数计算与风控引擎测试 (Calculations & Tactical Risk)
验证所有金融工程公式、贝叶斯概率更新、ATR 波动率、仓位总控与极端风险指标的数学确定性。

| 测试文件 | 用例数 | 核心验证内容 |
|---|:---:|---|
| [`test_calculations.py`](../tests/test_calculations.py) | 8 | ATR 波动率边界、三态划分、贝叶斯后验概率归一化与上限封顶、盘前机会分与收盘机会分解耦、Brier 评分与 NDCG |
| [`test_calculations_extended.py`](../tests/test_calculations_extended.py) | 13 | 机会分权重自适应衰减、低覆盖率抑制精确评分、极端边界值溢出防护 |
| [`test_tactical_position_and_risk.py`](../tests/test_tactical_position_and_risk.py) | 8 | **仓位预算与风控校验**：<br>1. `calculate_tactical_position_budget`：S0-S6 基准仓位锚定、二八割裂强制封顶 $\le 30\%$、极端大面扣减归零；<br>2. `calculate_extreme_loss_effect`：跌停封死超 30 亿或大面集中爆发触发 `short_term_veto`；<br>3. `validate_sector_capacity`：按成交额占比划分超级主线、标准主线与小微游击题材；<br>4. `map_capital_seesaw_matrix`：科技退潮对流红利防御等 A 股资金跷跷板推演；<br>5. `calculate_dynamic_trailing_stop`：浮盈 8% 保本线与浮盈 20% 利润锁定线；<br>6. `validate_stock_hard_gate`：空头破位持仓浮亏时一票否决逆势加仓摊平 |
| [`test_sector_advanced.py`](../tests/test_sector_advanced.py) | 10 | 存量吸血极化度 (`siphon_index`)、连板梯队健康度 (`calculate_ladder_health`)、资金延续性评分 |
| [`test_sector_rotation_fixes.py`](../tests/test_sector_rotation_fixes.py) | 18 | **v8.1.2/v8.1.3 核心审计**：去除入参乐观默认值、超级主线容量双门槛判定、SEI 衰竭分与生命周期一致性校验、无参调用报 `missing` |

---

### 3. 专业 Skill 实战战法与决策门禁测试 (Skill Tactics)
模拟实操盘口，验证四大专业技能的核心交易逻辑。

| 测试文件 | 用例数 | 核心验证内容 |
|---|:---:|---|
| [`test_market_prediction_tactics.py`](../tests/test_market_prediction_tactics.py) | 6 | 9:25 竞价极速红绿灯卡、三大情景作战剧本匹配、利好透支冲高回落审计 (`assess_catalyst_exhaustion`)、昨日预案与自选池竞价对账核销 (`reconcile_watchlist_triggers`) |
| [`test_daily_review_tactics.py`](../tests/test_daily_review_tactics.py) | 10 | 二八极端撕裂与假阳线诱多审计 (`calculate_market_divergence_index`)、撕裂回灌必填、仓位预算必填与 `short_term_veto`、盘中 10:00 分水岭真假脉冲拦截 (`filter_intraday_impulse`)、次日实战候选作战池结构校验 |
| [`test_sector_rotation_tactics.py`](../tests/test_sector_rotation_tactics.py) | 7 | 电风扇无效轮动过滤器 (`assess_rotation_effectiveness`)、中军 vs 龙头假繁荣背离出货审计 (`calculate_leader_core_divergence`)、多周期时间尺度识别 (`resolve_rotation_timeframe`) |
| [`test_stock_archetype_modes.py`](../tests/test_stock_archetype_modes.py) | 8 | 识别情绪连板、机构趋势、红利价值、次新事件四大生态；全量/减水/事件数据模式适配，次新股不再被粗暴放弃 |
| [`test_stock_report_validation.py`](../tests/test_stock_report_validation.py) | 13 | 校验个股诊断三轴独立裁决输出与减水模式禁用综合打分；收盘复盘卡情绪总分复算（分项合计 → 撕裂扣分 → 统一封顶 min(当前分,60)）与跨字段自洽 |
| [`test_router_skill.py`](../tests/test_router_skill.py) | 2 | 总控路由聚焦时序调度，禁止替代专业分析，保证 `handoff_store` 程序化调用 |

---

### 4. 数据流水线、持久化与回测台账测试 (Pipeline, Stores & Evaluation)
测试跨交易日的数据流转、防篡改机制与回测打脸复盘。

| 测试文件 | 用例数 | 核心验证内容 |
|---|:---:|---|
| [`test_artifact_store.py`](../tests/test_artifact_store.py) | 6 | 标准不可变 Artifact 格式校验、防篡改快照写入、按股票代码主体过滤 |
| [`test_artifact_pipeline.py`](../tests/test_artifact_pipeline.py) | 10 | 竞价快照不可覆盖盘前快照、双写失败平滑降级仅告警、低覆盖率强制移除精确概率与分值 |
| [`test_handoff_store.py`](../tests/test_handoff_store.py) | 17 | 跨 Skill 交接摘要的校验、读写、原子落盘、交易日窗口过滤与安全回滚；daily 写入强制 `review_delta`、交易日与 15:00 时段门禁、触发器核销状态写回 |
| [`test_thesis_store.py`](../tests/test_thesis_store.py) | 4 | 个股长期投资逻辑 (Thesis Ledger) 写入、更新历史保留、触发器结构化核验 |
| [`test_eval_tracker.py`](../tests/test_eval_tracker.py) | 44 | 预测评估台账：record (盘前记录)、result (收盘对账)、record-daily (情绪与主线记录)、replay (滚动回放)、misses (漏判主线复盘)、report (Brier与命中率报告)、换行缺失保护与安全落盘 |
| [`test_eval_tracker_versioning.py`](../tests/test_eval_tracker_versioning.py) | 3 | 台账数据 Schema、模型与公式版本自动迁移机制 |
| [`test_review_insights.py`](../tests/test_review_insights.py) | 13 | 周度/月度复盘洞察摘要生成器与多主线迁移矩阵 |
| [`test_trading_calendar.py`](../tests/test_trading_calendar.py) | 28 | 交易日历确定性工具与时间门禁：假期与周末判定、交易日窗口推导、落盘时点合法性门禁 |
| [`test_stock_prompt_cli.py`](../tests/test_stock_prompt_cli.py) | 6 | `scripts/stock_prompt.py` 统一 CLI 子命令转发与调用 |
| [`test_stock_prompt_home.py`](../tests/test_stock_prompt_home.py) | 3 | 环境变量 `STOCK_PROMPT_HOME` 路径解析与状态目录隔离 |

---

### 5. MarketGraph MCP 结构化数据网关测试 (MCP Tools & Aggregation)
针对内置的 21 个 MCP 结构化数据工具与多源聚合网关提供高仿真实测。

| 测试文件 | 用例数 | 核心验证内容 |
|---|:---:|---|
| [`test_mcp_server.py`](../tests/test_mcp_server.py) | 78 | 21 个 MCP 原生工具的 Mock 网络传输与解析；内存缓存 LRU 淘汰与主动清扫；HTTP 退避重试与断路器半开自愈探测 |
| [`test_mcp_context_tools.py`](../tests/test_mcp_context_tools.py) | 29 | 核心上下文聚合网关：收盘复盘证据包 (`get_close_review_context`) 的日期一致性门禁与派生确定性块、轮动证据包 (`get_rotation_context`) 的信封与降级逻辑、盘前证据包 (`get_prediction_context`)、个股诊断证据包 (`get_stock_diagnostic_context`) 的并发抓取、聚合与降级逻辑 |
| [`test_rotation_inputs_and_sources.py`](../tests/test_rotation_inputs_and_sources.py) | 12 | 轮动输入与来源补齐：SEI 六项输入齐全推导与动态缺口、板块 K 线派生指标 (`new_high_shrink_days` / `ma20_slope`)、全市场快照 (`low_position_spillover` / `big_face_count`)、本地同口径快照缓存合并、四层判定输入区块与同口径 `taxonomy_validation` |

---

### 6. 交互驱动与系统管理测试 (UI & Lifecycle)

| 测试文件 | 用例数 | 核心验证内容 |
|---|:---:|---|
| [`test_agent_tool_events_e2e.py`](../tests/test_agent_tool_events_e2e.py) | 3 | 按钮驱动投研分析、证据查看与战报渲染端到端闭环 |
| [`test_ui_event_router.py`](../tests/test_ui_event_router.py) | 10 | UI 事件分发路由、日内 5 大时序守卫（与 `trading_calendar.PHASE_WINDOWS` 同源）、确定性事件免 LLM 介入机制 |
| [`test_sei_inputs.py`](../tests/test_sei_inputs.py) | 10 | 主线衰竭指数输入供给：顶背离占比/断板率/板块炸板率确定性推导，成交额占比与缩量创新高/低位扩散的推导与缺口、`unavailable_reasons` 动态生成且不输出精确 SEI |
| [`test_sentiment_raw_inputs.py`](../tests/test_sentiment_raw_inputs.py) | 19 | 情绪原始指标聚合：量能偏离与连板晋级率（count_proxy）推导、`premium` 不可得披露、收盘证据包 `sentiment_raw_inputs` 接线与 80% 权重门禁 |
| [`test_point_check_three_state.py`](../tests/test_point_check_three_state.py) | 6 | R1/S1 点位有效率三态判定（touched / not_touched / unverifiable）：缺预测点位或收盘 high/low 不计入分母，分母为空不得用 0% 冒充 |
| [`test_install_skills.py`](../tests/test_install_skills.py) | 6 | 工作区捆绑脚本同步、全平台宿主安装器、dry-run 演练 |
| [`test_update_manager.py`](../tests/test_update_manager.py) | 8 | 自动更新管理器：语义化版本比较、校验和比对、防路径遍历与静默缓存 |
| [`test_doctor.py`](../tests/test_doctor.py) | 2 | `stock_prompt.py doctor` 健康诊断与权限检查 |
| [`test_report_card_examples.py`](../tests/test_report_card_examples.py) | 3 | 战报长图 Pillow 渲染管道校验 |

---

## 四、测试运行与质量门禁指南

### 1. 日常变更驱动与分层执行
在项目根目录下优先使用 `scripts/run_tests.py` 按改动范围执行：
```bash
# 默认快速层（L1 + L2，物理排除 L3 慢测/打包/E2E）
python3 scripts/run_tests.py

# L0 静态契约门禁（版本/Schema/Prompt/同步防漂移）
python3 scripts/run_tests.py --tier l0

# 仅运行改动相关的测试模块（脚本会自动校验选中用例数 > 0）
python3 scripts/run_tests.py -m test_calculations test_golden_contracts

# 显式运行 L3 慢测/打包/E2E
python3 scripts/run_tests.py --tier slow

# CI 兼容全量入口
python3 -m unittest discover -s tests -q
```

### 2. 发布前强制门禁 (Pre-flight Gate Checks)
在每次修改代码或准备提交前，必须顺序执行以下检查：

```bash
# 门禁 1：Prompt 母本一致性检查（严禁手动修改 prompts/ 副本导致漂移）
python3 scripts/sync_prompts.py --check

# 门禁 2：公共契约一致性检查
python3 scripts/sync_skill_contracts.py --check

# 门禁 3：Prompt 契约与信息层级检查
python3 scripts/check_prompt_contract.py

# 门禁 4：版本与 MCP 清单一致性检查
python3 scripts/check_version_parity.py

# 门禁 5：运行全量单元测试（当前收集 605 项，实时数量以 CI 为准）
python3 -m unittest discover -s tests -q

# 门禁 6：系统健康诊断
python3 scripts/stock_prompt.py doctor
```
相关检查通过后方可提交；提交前按 `.agents/skills/repo-pre-push/SKILL.md` 选择覆盖本次变更的最小检查集，不能用固定全量替代变更范围判断。
