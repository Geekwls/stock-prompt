---
name: repo-pre-push
description: 用于在本仓库提交、推送或声称检查通过之前选择本次变更真正需要的最小检查集，并审计测试是否具备日期、编码、临时目录、子进程、环境变量与清理方面的可靠性。不替代具体业务 Skill 的投研规则。
---

# 提交与推送前检查

这是仓库维护 Skill，不属于五个产品 Skill；它不会生成 `prompts/` 文件，也不打进 WorkBuddy 用户发布包。目标是：**为实际改动提供一次可靠的本地证据，而不是条件反射式跑全量。**

## 1. 确认盘点与影响范围

先确认当前分支、工作区与改动范围：

```bash
git status --short --branch
git rev-parse --show-toplevel
git diff --stat
```

把改动映射到受影响的所有者：产品 Skill、公共契约、`scripts/` 母本、`tools/`、`schemas/`、`contracts/artifacts/`、`prompts/` 生成物、测试、打包脚本与文档。生成物不是母本，不能只改生成物后宣布修复。

## 2. 按变更面选择最小证据

没有适用于所有改动的固定全量基线。优先运行会因本次回归而失败的最近检查；只有改动跨多个所有者、用户明确要求或诊断 CI 时才运行全量。

- **Prompt / Skill / 公共契约 / references / 公开文档**：`.agents/skills/repo-prompt-audit/SKILL.md`、`python scripts/check_prompt_contract.py`、`python scripts/sync_prompts.py --check`、`python scripts/sync_skill_contracts.py --check`、`python scripts/install_skills.py --target workspace --check`；再按触及的内容运行输出契约、Prompt 同步、报告卡示例或 Schema 相关测试。
- **计算函数 / 风控阈值 / 数据门禁**：对应 `tests/test_*` 文件；改动阈值时同时覆盖边界值和原有的失败用例。若改动 `scripts/` 母本，再检查捆绑脚本同步。
- **Handoff / Artifact / Schema / 台账**：字段与枚举对应的 JSON Schema、`tests/test_schema_parity.py`、持久化与迁移测试；验证真实入口，而不只测试 DSL 或函数内部。
- **交付包或安装器**：构建脚本、发布资产测试以及真实目录/打包入口；不能用只挂载理想配置的测试代替真实路径。
- **仅 `CHANGELOG.md`、归档历史或纯生成物**：检查生成同步；不要为此重复跑不相关测试。

运行命令后记录**实际命令、退出结果、通过/失败数量**。检查失败时先修复或明确阻断；不能只改描述让它看起来通过。环境特定失败要给出命令、报错与为何与本次改动无关的证据。

## 3. 测试可靠性硬规则

新增或修改测试时按以下规则审查；它们比“本机跑通”更重要：

### 资源与清理

- 在测试创建目录/文件/进程/网络监听之前就登记清理；唯一临时根用 `mkdtemp` 或测试框架提供的等价隔离机制，使用 `try/finally` 或 `addCleanup`。
- 不能只调用 `close()/terminate()` 而不等待关闭、退出或线程结束；清理后要确认没有延迟回调还能改动下一个测试。
- Windows 上句柄释放、环境变量大小写和 `tempfile` 清理与 POSIX 不同；依赖平台语义的测试要么显式跨平台处理，要么注明原因按平台跳过，不能在所有平台弱化断言。
- 不要在受限宿主（例如带 ACL 的 Windows 沙箱）把临时目录清理权限错误误判为产品失败；用隔离临时根并保留真实错误，不能吞掉失败。

### 环境、时间与子进程

- `os.environ`、`cwd`、locale/timezone、模块 mock、全局 registry 和假时钟都是独占可变资源：捕获原始值（包括“不存在”）、在最小范围修改、用 `try/finally` 恢复，必要时再加 `afterEach` 兜底。
- 需要当前日期/交易日的测试必须注入固定日期（使用项目已有的 `STOCK_PROMPT_FAKE_TODAY` / 交易日历测试工具或显式 `now`），不能把期望值同时建立在固定 fixture 和真实时钟上；跨年、月底、假期和周末都要可重复。
- 子进程测试必须给子进程明确的 UTF-8 输出契约，例如在环境里设置 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`，并且父进程按同一编码读取；不能假设 Windows 控制台默认编码与 CI 相同。
- 用可观察的状态、事件、握手或有界等待同步；固定 `sleep` 不是正确的就绪/清理证据，增加超时也不能替代找出被等待的状态。超时预算要覆盖同一个 lane 的加载与清理。
- 断言外部结果（文件、日志、事件、退出码、真实入口输出），而不是只断言函数自报对象；新增静态/语义门禁时，临时注入一个应被拒绝的样例，确认它真的会失败。

### 不要用这些方式掩盖 flake

不要用无条件重试、全局串行化、加大超时、吞异常、弱化断言或删掉实际行为来让测试通过。只有明确的外部服务瞬时错误可以在外部边界使用有界重试，并记录原因；确定性错误必须修根因。

## 4. Push 与历史保护

- 提交前确认 staged 内容只包含预期文件或路径；不要把不可访问的临时目录、缓存或未审查文件 Stage/Commit。
- 普通推送完成后核对 `git rev-parse HEAD` 与 `git rev-parse origin/<branch>`；如果远端拒绝，检查认证、网络和分支状态，不通过强制推送绕过。
- 确实需要改写历史时，先确认远端分支当前 OID，并使用 `--force-with-lease=<branch>:<observed-oid>`；不得使用裸 `--force`。改写后重新核对远端 ref 及受影响检查。
- 如果使用 PR，推送后查看远端 CI 状态；待定就是待定，失败要定位后再归因。

## 5. 完成报告

用简短清单报告：改动范围、运行的每条命令及结果、实际覆盖了什么、明确未验证什么（平台/场景）、以及任何环境限制。不要只说“全部通过”。
