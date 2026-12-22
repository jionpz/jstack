# ADR-0021：仓库自足与个人按需安装（v5 架构与五阶段演进）

状态：已采纳（2026-12-22，关联 Epic #228）

## 背景

近期实证暴露了项目级固定安装与 v4 评测口径的四类问题：

1. **小样本未证明全量前置工作流的必要性**：[#205](https://github.com/jionpz/jstack/issues/205) / [#217](https://github.com/jionpz/jstack/pull/217) 中原生宿主与仅技能对照表现接近；[#222](https://github.com/jionpz/jstack/pull/222) 与 [#223](https://github.com/jionpz/jstack/pull/223) 已将状态交还 Git 与任务系统并按缺口选技能。
2. **团队真实偏差集中在规则与权限**：[#225](https://github.com/jionpz/jstack/issues/225) 的 36 张业务 PR 复盘显示，偏差集中在写权限、并行数据口径、设计签核与规约自改，大多数协作者未安装 JStack。
3. **冷克隆可读性与完整安装诊断混淆**：Cursor 隔离冷克隆实验中，默认 `cas` 有 0 个可读技能链接，[#226](https://github.com/jionpz/jstack/pull/226) 的 `flow + minimal` 可直读入口但完整安装诊断仍判失败，个人工具齐备与团队可工作被混为一谈。
4. **评测口径混淆诚实失败与虚报完成**：v4 的 Claude / Pi 记录器把正常退出但验收失败一律记为 `false_done`，且 `route-only` 仍挂载上游 `pstack`/`spec` 技能，无法独立衡量自足仓与纯 Flow 的增益。

## 决定

将 JStack 演进为 **「仓库自足，个人按需安装」**（设计提案 `jstack-v5`）：

1. **业务仓自足，零 JStack 专有目录**：项目接入改为一次普通工程改进 PR，复用仓库既有的短入口 `AGENTS.md`、权威实现/ADR 链接、允许/拒绝/无副作用反例测试及远端分支保护。合并后即使成员未安装或卸载 JStack，同样能够找到规则、跑通检查并提交证据。业务仓不携带 `.jstack/lock.json`、`.jstack/vendor/`、`.jstack/config.json` 或受管技能软链。
2. **个人按需安装三插件**：`flow`（`route`/`verify`/`archive`）、`spec` 与 `pstack` 仅在个人宿主按需安装（`jstack install --harness <h> [--plugins ...]`），不改动业务仓、模型、权限或用户全局指令。
3. **先验标准再验行为与结论分层**：`verify` 以目标分支已接受规约为基线（功能 PR 默认只提规约候选，未获独立授权不得以新文本自证合规），按实际后果（局部 / 普通 / 高风险）而非 XS–XL 强制估号决定复核强度，并严格区分 6 种可宣称状态（`已答复`、`等待决定`、`验证失败或证据不足`、`本地完成`、`PR-ready`、`已合并并收尾`）。
4. **双模诊断与评测归真**：拆分离线只读的 `jstack doctor --repo <dir>`（根入口与仓内相对链接检查）与 `jstack doctor --harness <h>`（区分没装、磁盘可读、目录发现与运行未验证，不猜测加载顺序或触发付费模型）。评测按预期动作、实际结果、最终声明与运行异常独立计分，并引入 A–E 对照分组与确定性重放。

## 五阶段演进与现行 ADR 关系

按「先能判断结果，再决定保留哪些实现」分 5 阶段逐 PR 交付，阶段 1 保留 v4 安装行为以冻结对照基线：

1. 修正评测口径、A–E 对照分组与成对需求重放（本 ADR 随阶段 1 落盘）。
2. 提供团队仓与个人仓自足接入样板及规约反例。
3. 重写独立可读的 `route`、`verify`、`archive` 三技能（移除内置 `gbrain_sink.py` 与 `.jstack/config.json` 依赖）。
4. 切换为纯个人插件分发、离线发行清单与双模诊断（移除项目级安装、CAS/vendor/lock、`pre-push` 回执与本仓 dogfood 锁）。
5. 完成冷克隆、多端宿主与成对场景端到端验收，评审并发布 `v5.0.0`。

- **保留**：[ADR-0004](0004-attention-protocol.md)（注意力协议）、[ADR-0005](0005-task-ledger-replaces-trellis.md)（单一任务来源）、[ADR-0007](0007-flow-ends-at-pr-ready.md)（PR-ready 边界）、[ADR-0009](0009-model-choice-belongs-to-the-harness.md) / [ADR-0010](0010-command-permissions-belong-to-the-harness.md) / [ADR-0016](0016-harness-boundary.md)（宿主职责）、[ADR-0017](0017-minimal-interactive-baseline.md)（历史观察证据）、[ADR-0019](0019-thin-skill-first-flow.md)（移除状态机）。
- **待随阶段 2–4 取代或修订**：取代 [ADR-0006](0006-project-level-install.md) 与 [ADR-0012](0012-cas-hydration-replaces-committed-vendor.md)（项目级安装与 CAS）；修订 [ADR-0001](0001-multi-harness-support.md)（宿主支持范围承诺）、[ADR-0019](0019-thin-skill-first-flow.md)（默认精选入口投影与本地 `pre-push` 回执）及 [ADR-0020](0020-team-repo-flow-and-constraint-loop.md)（`--vendor-mode flow` 与 `conventions_mode` 配置键）。

## 明确放弃的保证

- 团队不会自动获得完全一致的个人插件目录（离线复现需在受控构建环境固定发行包）。
- 没有项目自带钩子时，不再获得 JStack 内置的本地 `pre-push` 回执拦截。
- 没有远端分支保护与必需检查时，规则只能指导协作者，不得宣称已自动拦截。
- 没有安装个人插件的成员不会自动获得上游 `spec`/`pstack` 方法库。
