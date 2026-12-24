# stock-prompt Agent 工作指引

本仓库是 A 股四大研究 Skill（盘前推演 / 每日复盘 / 5 日轮动 / 个股诊断）的母本仓库，内置 MarketGraph MCP 结构化公开数据服务。Agent 在此仓库内工作或被唤醒技能时，遵循以下时段路由与闭环协议；各 Skill 自身规则以 `.agents/skills/*/SKILL.md` 与公共契约为准，本文件只做总路由，不重复其内容。

## 一、时段感知路由 (Master Router)

| 触发条件 | 默认唤醒 Skill | 说明 |
|---|---|---|
| 交易日 08:30–09:25，或用户提到“盘前 / 竞价 / 9:25” | `market-prediction` | 三态概率、空间点位与机会函数；9:25 竞价证据执行后验更新 |
| 交易日 15:00–21:00，或用户提到“复盘 / 收盘” | `daily-review` | 输出收盘事实 Artifact；评估台账由独立后处理器按能力执行。15:00–21:00 是**默认唤醒窗口**而非门禁：21:00 后仍可按意图唤醒，时段门禁只约束「当日写入必须 ≥15:00」 |
| 交易日 09:30–15:00，且用户提到盘中大盘走势 / 板块异动 | `daily-review` | 使用盘中快照模式：`as_of` 标注盘中时点、`status=partial`；不强制写收盘评估台账，15:00 后再做确定性回测 |
| 周五收盘 / 周末 / 月末，或用户提到“近5日 / 轮动 / 下周行情” | `sector-rotation` | 5 日资金迁移、主线生命周期与衰竭指数；跨周研判先出 5 日矩阵，周一 8:30 再由盘前推演接力 |
| 任意时段输入股票代码 / 名称，或“诊断 XXXXXX” | `stock-analysis` | 八层个股诊断；继承已有交接摘要中的 L1/L2 证据 |
| 横跨两个以上阶段，或要求继续已有研究流程 | `stock-research-router` | 只负责读取交接、选择专业 Skill 与检查闭环，不替代专业分析 |

用户意图与多个 Skill 匹配时按上表选择或依次执行；不要在复盘 Skill 里生成盘前概率，也不要在盘前 Skill 里做收盘复盘（各 SKILL.md 的“不适用于”声明优先）。各 Skill 内置口语化意图映射，普通提问（如“帮我看一下这只票”“今天行情怎么样”）同样按上表路由。

## 二、跨 Skill 闭环协议

1. **交接摘要 (Handoff JSON)**：每份报告末尾输出公共契约定义的交接摘要 JSON；可写环境中再通过 `handoff_store.py` 校验、原子落盘。持久化失败时标注 `handoff_status=emitted_only`，不影响专业分析完成。个股交接必须携带 `subject` 并按代码隔离。读取方使用 `latest --within-trading-days 3`，个股另传 `--subject`。缺失字段用空数组或 `N/A`，不得补造。
2. **板块 → 个股穿透**：daily-review 与 sector-rotation 报告中的标的可通过 `诊断 <代码或名称>` 穿透至 stock-analysis；穿透诊断将前序 Regime 与主线结论作为候选 L1/L2 证据，必须核验时点、来源、口径和覆盖率，冲突或过期时独立补采并重新裁决。
3. **评估台账**（独立后处理，可选持久化）：
   - 盘前推演完成后：`python scripts/eval_tracker.py record ...`（三态概率 / Opportunity / 主线 Top3 / R1 / S1）。
   - 收盘复盘完成后：`python scripts/eval_tracker.py result ...`（Z_ATR / 实际主线 Top3 / 收盘高低点）与 `record-daily ...`（情绪五项分 / 资金延续 / 机会评分），随后 `report` / `report-daily` 输出滚动指标与阈值分位落位。
   - 台账路径按命令行参数、环境变量、默认用户目录解析；后处理失败标注 `evaluation_status=emitted_only|failed`，不影响专业分析完成。
4. **数据获取优先级**：已注册 MarketGraph MCP 时优先使用其结构化公开数据工具（K线/广度/资金流/龙虎榜等，按 P3 记录），MCP 不可用才走网络搜索与降级规则。
5. **标准 Artifact（兼容期双写）**：`handoff_store.py`（rotation/stock）与 `eval_tracker.py`（record/result/record-daily）写入成功后自动镜像为不可变标准 Artifact（`~/.stock-prompt/artifacts/`，snapshot 级防覆盖、低覆盖率强制条件化无精确分）。双写失败仅告警，不影响 Handoff/台账/报告完成。跨 Skill 读取上下文时**优先** `artifact_store.py latest --type <类型> --within-trading-days 3`（个股加 `--subject`），缺失、过期或损坏时回退 Handoff `latest`，并在决策中注明来源与精度。

## 三、修改本仓库时的纪律

- 修改 Prompt、Skill、公共契约、references、Schema 说明或公开文档前后，遵循 `.agents/skills/repo-prompt-audit/SKILL.md`，并运行 `python scripts/check_prompt_contract.py`。生成物（`prompts/`、各 Skill 的公共契约副本、捆绑脚本）不得手改，只改母本后同步。
- 提交、推送或声称检查通过前，遵循 `.agents/skills/repo-pre-push/SKILL.md` 选择覆盖本次改动的最小检查集；报告实际运行结果，不宣称未运行检查通过。
- **测试分层护栏（默认快测，禁止反射性全量）**：
  - L0 静态门禁：`python scripts/run_tests.py --tier l0`
  - 默认快速测试（L1 `unit` + L2 `core`，物理排除 L3）：`python scripts/run_tests.py`
  - 变更定位运行：`python scripts/run_tests.py -m <module ...>`（确认选中用例数 > 0）
  - L3 慢测/打包/E2E（`doctor` / 打包 Zip / 安装器 / E2E）：仅按改动或显式授权执行 `python scripts/run_tests.py --tier slow`
  - Golden 预期（`tests/fixtures/golden/`）未经业务依据与用户明确授权，禁止自动修改。
- `.agents/skills/*/SKILL.md` 是唯一母本：改动后必须运行 `python scripts/sync_prompts.py` 再收尾，`--check` 用于校验漂移。
- 公共契约改动后运行 `python scripts/sync_skill_contracts.py`。
- `scripts/generate_report_card.py` 与 `scripts/eval_tracker.py` 以 `scripts/` 为母本，由 `python scripts/install_skills.py --target workspace` 按安装器 `BUNDLED_SCRIPTS` 同步进各 Skill 目录，用 `--check --target workspace` 校验一致性。
- `.agents/skills/repo-prompt-audit` 与 `.agents/skills/repo-pre-push` 是仓库内部维护 Skill，不在 `registry.json` / `plugin.json` 产品清单内，也不进入 WorkBuddy 发布包。
- 任何数据缺失遵循公共契约的覆盖率与降级规则；禁止编造行情、覆盖率或评分。

详细设计见 `README.md` 与 `docs/ROADMAP_CROSS_SKILL_PIPELINE.md`。
