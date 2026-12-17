---
name: repo-prompt-audit
description: 用于本仓库维护时审计或修改产品 Prompt、Skill、公共契约、references、Schema 说明与公开文档；在提交提示词或公开声明改动前使用。不用于替代五个产品 Skill 执行盘前、复盘、轮动或个股分析。
---

# 提示词与公开文档审计

这是仓库维护 Skill，不属于五个产品 Skill；它不会生成 `prompts/` 文件，也不打进 WorkBuddy 用户发布包。它借用 DSH 的 prose、发布内容和文档事实校验方法，服务于本仓库的 Prompt 与公开声明质量。

## 事实源与所有权

- 产品 Skill 母本：`.agents/skills/<product>/SKILL.md`；跨平台 Prompt 由 `scripts/sync_prompts.py` 生成到 `prompts/`，不得手改生成副本。
- 跨 Skill 契约母本：`contracts/common-research-contract.md`；各 Skill 的 `references/common-research-contract.md` 由 `scripts/sync_skill_contracts.py` 同步。
- 捆绑脚本、report_card 包与 Artifact Schema 由 `scripts/install_skills.py` 同步；只改 `scripts/`、`tools/`、`contracts/artifacts/` 的母本。
- 交易时段与日期门禁以 `scripts/trading_calendar.py` 的 `PHASE_WINDOWS` 和交易日历输出为准；数据边界以 MCP 聚合/工具代码与 `README.md` 的数据边界表为准。
- 计算阈值、公式、枚举和缺参行为以 `tools/calculations/`、`tools/artifacts/`、`scripts/` 的实现与测试为准。公共契约定义跨 Skill 的最低纪律；Skill 可以提高门槛，但不得降低或改写事实层口径。
- `CHANGELOG.md` 的已发布条目是历史记录，不是当前行为的行为源；不要用它们证明现状。

## 审计工作流

1. **确定范围和当前状态**：确认本次改动的文件、影响的产品 Skill、以及是否涉及公开文档、Prompt、契约、Schema、命令、阈值或第三方声明。先运行 `git status --short --branch`。
2. **先查生成物漂移**：如果改了母本，先同步或检查生成物；不要通过修改 `prompts/` 副本来修复规则。
3. **事实核对（优先于文字润色）**：
   - 运行 `python scripts/check_prompt_contract.py`，再按改动面运行 `scripts/sync_prompts.py --check`、`scripts/sync_skill_contracts.py --check`、`scripts/install_skills.py --target workspace --check`。
   - 对照实现检查：`calculate_*` / `assess_*` / `resolve_*` / `validate_*` 等函数引用；`scripts/*.py` 路径；CLI 参数与必填字段；Schema 枚举；交易日历窗口；数据可得性说明。
   - 对 Prompt 中新增或修改的每条命令、参数、默认值、输出字段，至少在当前 checkout 运行或由现有单测覆盖；不能执行时在结论中明确说明未验证部分。
4. **文本与行为契约**：
   - 保留完整命题：条件、时点、顺序、例外、因果、失败后果、责任边界不能因压缩而丢失。
   - Prompt、README 与公开文档写当前行为；删除“历史版本曾经……”“本 PR 新增……”“旧实现……”这类编写过程叙述，纯历史只留在 `CHANGELOG.md`。
   - 一个事实只在一个权威位置维护。Skill 重复公共契约时写“遵循公共契约”，具体阈值归代码或计算函数；避免在路由层、Prompt 和函数文档中各抄一份。
   - 每条 `references/` 文件必须在 Skill 顶部的 `## 执行前阅读顺序` 中说明“何时必读/何时按需”，不得只留下没有读取时机的链接。
   - `唯一`、`永远`、`必须`、`官方`、`认证`、`保证` 等强断言必须有实现或测试支撑；不能核验的身份背书、合作方、接口可得性不得写入。
5. **公开内容检查**：本仓库和 Prompt 面向公开 GitHub 读者，检查准确性、泄密和不可核验声明；示例使用合成或已授权内容；Commit Message、分支名和 PR 标题也按公开内容处理。
6. **修复与验证**：只改母本；改完运行同步脚本、`python scripts/check_prompt_contract.py` 和受影响的最小测试集。报告实际跑过的命令与结果，不能把未运行的检查写成通过。

## 报告格式

逐条给出：文件与位置、读者会误解什么或会坏在哪里、对应事实/代码证据、已修复还是暂缓。把阻断问题与可选项分开；不要用“已全面优化”代替可核验的结论。

## 常见漂移检查清单

- 时间窗口是否与 `PHASE_WINDOWS` 和 `AGENTS.md` 一致；
- `premium` 等数据边界是否仍写成“永远不可得”；
- `leader_premium` 等单位是原始百分比还是 0–100 映射分；
- 情绪分是否同时遵守有效权重归一化与“先扣分、后统一封顶”；
- `trigger_type` 与 `reconciled_phase` 的阶段锁是否仍在；
- 触发器和 Handoff 示例是否与 Schema 枚举及校验器一致；
- 工具配方、README、ROADMAP 与既有测试注释是否还残留旧时段、旧阈值、旧公式。
