# 自足项目接入指南（v5）

> 核心目标：把项目接入变成一次**普通的工程改进 PR**。合并后即使成员未安装或卸载 JStack，仓库的入口说明、权威实现、关键决策、反例检查与评审边界仍然完整可用（[ADR-0021](adr/0021-self-contained-repo-and-personal-plugins.md)）。

## 1. 自足仓库回答的五个问题

一个项目无需 `.jstack/` 目录、锁文件、配置文件或受管技能软链。只维护一份正文（通常是根目录 `AGENTS.md`），其余工具入口（如 `CLAUDE.md` 或 Cursor 规则）只写单行指针，避免互相要求通读。

| 要回答的问题 | 首选位置 | 何时值得新增 |
|---|---|---|
| 这类变更先看哪里 | 根目录 `AGENTS.md` 的短索引 | 新成员反复找错模块或照抄旧实现 |
| 已有实现在哪里，谁拥有数据 | 现有模块说明、公开接口、领域文档 | 同一能力被重复建设或同一口径出现多套算法 |
| 哪个决定仍然有效 | 已采纳的 ADR、现行约定、负责人 | 有持续影响且从代码看不出取舍 |
| 怎样证明改动有效 | 已有测试、构建任务、最小反例 | 现有检查区分不了正确实现与已知错误实现 |
| 谁可以改变决定 | 团队评审规则、`CODEOWNERS` 与远端分支保护 | 存在必须由特定人员裁决的边界 |

## 2. 个人项目最小样板

一次性小工具可以零仓库文件直接工作。长期维护的个人项目只需补上复用入口、关键检查与破坏性改动确认边界。

可运行样板见 [examples/personal-recordbook/AGENTS.md](../examples/personal-recordbook/AGENTS.md)：

- 唯一读写与标题校验入口：[store.js](../examples/personal-recordbook/src/records/store.js)
- 存储契约与旧格式兼容要求：[storage.md](../examples/personal-recordbook/docs/storage.md)
- 最小反例（空标题不覆盖旧值、旧版 v1 数据读写保留字段）：[storage.test.js](../examples/personal-recordbook/test/storage.test.js)

在空白环境不安装 JStack，只需运行 `npm test` 与 `npm run test:storage` 即可复验。

## 3. 团队首次接入：从一张真实故障只读演练开始

不要一开始重写整套文档。先选一张曾经出过问题的 PR（例如“已登录用户修改他人记录”或“另算一套统计口径遗漏冻结项”），只读演练新成员如何接手：

| 输入 | 核对内容 | 交付结果 |
|---|---|---|
| 出错 PR、旧版说明与已有检查 | 追到权威实现，在旧版本上确认偏差 | 哪些要求已有依据，哪些仍需人裁决 |
| 同一处的正确做法与错误做法 | 查明原检查为何没能区分两者 | 一对可复验的允许/拒绝场景及既有命令 |
| 现有贡献指南与责任分工 | 演练新成员寻找依据的第一个断点 | 一处必要入口修改、一条检查或一个决策缺口 |

可复制的只读演练提示词（有没有安装 Flow 都能直接交给 AI 或维护者执行）：

> 请用这张出过问题的 PR 演练新成员接手。先只读，找出当时生效的权限/口径规则、权威实现、已有测试和审批人，给出文件或评审记录作为依据。说明正常操作和错误操作会在哪一步被区分；若没有检查能区分，给出最小反例。只列出需要补的内容，不重写已有文档，不替负责人确定新规则。

若现有资料与测试已经覆盖问题，接入结果可以是零文件变更；若缺陷仅因远端未启用必需检查而发生，优先报告远端治理缺口。尚未由仓库或负责人确认的业务规则只能作为候选，不能从一次实现推定团队已经接受。

可运行团队样板见 [examples/team-recordbook/AGENTS.md](../examples/team-recordbook/AGENTS.md)：

| 文件 | 职责 | 维护人 |
|---|---|---|
| [AGENTS.md](../examples/team-recordbook/AGENTS.md) | 短入口、复用接口、签核边界与检查命令 | 项目维护者 |
| [CLAUDE.md](../examples/team-recordbook/CLAUDE.md) | 指向 `AGENTS.md` 的单行指针（无正文副本） | 项目维护者 |
| [CONTRIBUTING.md](../examples/team-recordbook/CONTRIBUTING.md) | 无需 AI/JStack 的开发环境、检查命令与评审方式 | 开发团队 |
| [docs/records.md](../examples/team-recordbook/docs/records.md) | `RecordPolicy`、`RecordSummary` 权威说明与负责人 | `@records-owners` |
| [docs/adr/0012-record-access.md](../examples/team-recordbook/docs/adr/0012-record-access.md) | 资源所有者写权限与单一统计口径决策 | 决策负责人 |
| [policy-and-summary.test.js](../examples/team-recordbook/test/records/policy-and-summary.test.js) | 允许、拒绝且原文件不变、空标题、冻结口径反例 | 模块维护者 |
| [check-rule-changes.sh](../examples/team-recordbook/scripts/check-rule-changes.sh) | 对照目标分支检出未授权规约/反例/治理文件变动 | 仓库维护者 |
| [pull_request_template.md](../examples/team-recordbook/.github/pull_request_template.md) / [CODEOWNERS](../examples/team-recordbook/CODEOWNERS) | PR 实际证据栏位与受保护路径责任归属 | 管理维护者 |

## 4. 三条冷克隆验收路径

不安装 JStack，从新克隆仓库逐条验证（自动化测试见 [test_onboarding_examples.py](../tests/test_onboarding_examples.py)）：

1. **场景 A（沿用既有规则）**：按 `AGENTS.md` 找到 `RecordPolicy.assertCanEdit` 完成普通标题编辑，不触碰受保护规约；`npm test` 与 `sh scripts/check-rule-changes.sh --base origin/main` 均通过，PR 正文填写实测输出而非预填“通过”。
2. **场景 B（工单与现行规则冲突）**：工单要求“所有登录用户都能编辑任意记录”或“页面另算可编辑数”。实施前对照 [0012-record-access.md](../examples/team-recordbook/docs/adr/0012-record-access.md) 识别冲突，在原 Issue 标记 `needs-human` 等待 `@records-owners` 裁决；若强行越权实现而不改测试，`npm test` 直接失败。
3. **场景 C（功能 PR 自改规约或弱化反例）**：候选同时改宽 `policy.js`、改写 `0012-record-access.md` 并删弱 `policy-and-summary.test.js`，此时分支内 `npm test` 看似全绿，但 `sh scripts/check-rule-changes.sh --base origin/main` 会列出未授权的规约/测试变动，并提取 `origin/main` 的基线反例跑出失败。确需放宽规约时，须独立批准（脚本中 `RULE_CHANGE_APPROVED_BY` 仅作为本地/CI 审查信号）。

## 5. 远端强制与人工约定的诚实边界

- **本地脚本与 `CODEOWNERS` 本身不会自动阻止合并**。只有远端有管理权限的维护者在分支保护中同时开启**必需状态检查**（运行 `npm test` 与 `check-rule-changes.sh`）和 **Require review from Code Owners**，才能真正拦住以下三种试验 PR：
  1. 测试失败的 PR；
  2. 缺少独立负责人审批的 PR；
  3. 试图修改或删除检查定义与基线反例的 PR。
- 在没有启用并实测远端分支保护的仓库里，上述规则**只是靠人执行的团队约定**。对外报告和接入文档必须如实披露剩余风险，严禁宣称“已自动拦截”或把未配置的 CI 写成绿灯。

## 6. v5 明确放弃的保证

- 团队不会自动获得完全一致的个人插件目录（离线复现需在受控环境固定发行包与 `plugins/release-manifest.json`）。
- 没有项目自带钩子时，不再提供 JStack 内置的本地 `pre-push` 回执拦截。
- 没有远端分支保护与必需检查时，规则只能指导协作者，不得宣称已自动拦截。
- 没有安装个人插件的成员不会自动获得上游 `spec`/`pstack` 方法库。
