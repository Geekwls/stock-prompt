# 高风险故障模式与测试准入台账（FMEA）

本文档记录 `stock-prompt` 的核心高风险故障模式及其对应的自动化防御测试，作为**新增/保留测试的准入依据**。

> 准入原则：每个核心测试必须能回答“如果删除它，什么真实业务风险会逃逸？”。不以行覆盖率或用例数量为驱动目标。

| ID | 风险类别 | 故障模式与后果 | 防御测试（层级） |
| --- | --- | --- | --- |
| FM-01 | 语义漂移 | 代码无报错，但情绪总分、机会分或仓位封顶悄悄偏移 | `tests/test_golden_contracts.py`（L2 Golden） |
| FM-02 | 乐观降级 | 情绪接口 `data_status=partial` 或零涨跌停池被误算为低风险/正常评分 | `tests/test_golden_contracts.py`、`tests/test_daily_review_pipeline.py`（L2） |
| FM-03 | 日期污染 | 跨日报价/盘面数据混入当日复盘溢价或情绪分 | `tests/test_sentiment_raw_inputs.py`、`tests/test_trading_calendar.py`（L1/L2） |
| FM-04 | 时段门禁逃逸 | 当日完整收盘交接在 15:00 前写入，或周末因 `skipTest` 静默漏测 | `tests/test_handoff_store.py`、`tests/test_trading_calendar.py`（L1/L2） |
| FM-05 | 撕裂/扣分未回灌 | 报告展示“极端二八撕裂/大面一票否决”，但总分或仓位上限未实际扣减封顶 | `tests/test_stock_report_validation.py`、`tests/test_daily_review_tactics.py`（L1） |
| FM-06 | 减水/事件模式越权 | `reduced/event` 数据模式下强行输出综合评分或高置信度 | `tests/test_stock_report_validation.py`、`tests/test_stock_archetype_modes.py`（L1） |
| FM-07 | 分母污染 | R1/S1 缺预测点位或收盘高低点时，被计入“未触及”拉低/冒充有效率 | `tests/test_point_check_three_state.py`（L1） |
| FM-08 | 契约/Schema 漂移 | 运行时枚举、必填字段、MCP 信封与 JSON Schema 不一致 | `tests/test_schema_parity.py`、`tests/test_agent_output_contract.py`（L0/L2） |
| FM-09 | 母本与生成物漂移 | 手改 `prompts/` 或引用不存在的计算函数、旧窗口描述 | `scripts/check_prompt_contract.py`、`tests/test_prompt_contract.py`（L0/L3） |
| FM-10 | 不可变快照覆盖 | 竞价快照覆盖盘前快照，或双写失败阻断主流程 | `tests/test_artifact_pipeline.py`、`tests/test_artifact_store.py`（L2） |
| FM-11 | 外网耦合 / 编码炸裂 | 漏 mock 触发真实外网访问，或 Windows 默认编码读取 UTF-8 子进程失败 | `tests/__init__.py`（`network_guard`）、`tests/test_trading_calendar.py`、`tests/test_install_skills.py` |
| FM-12 | 发布包漏打/内部 Skill 泄漏 | `git ls-files` 漏打共享模块，或维护 Skill 进入产品发布包 | `tests/test_release_assets.py`、`tests/test_prompt_contract.py`（L3） |
| FM-13 | 公开网关失效 | MarketGraph MCP 上游接口变更或频控失效 | `.github/workflows/mcp-nightly.yml`（L3 Nightly，非阻断） |

## 业务有效性边界

以上测试仅证明**代码正确性**与**业务契约符合性**，**不证明**预测概率或交易策略在实盘具备超额收益（业务有效性）。策略与预测质量由独立台账 `scripts/eval_tracker.py` 通过滚动 Brier / NDCG / 命中率持续核验。
