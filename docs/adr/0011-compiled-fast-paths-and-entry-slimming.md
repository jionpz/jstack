# ADR-0011：编译期单跳快路径协议与常驻上下文瘦身

> 本文记录当时的决定。交互模式下缺少委派能力时的处理规则已由 [ADR-0016](0016-harness-boundary.md) 取代。

状态：已采纳（2026-12-03，关联 Spec #164、Tickets #166、#168）

## 背景

`ADR-0002` 与 `ADR-0008` 将阶段表 `src/flow/skills/route/stages.md` 与 `tool-policy.json` 定为 jstack 与 Keel 托管导出（`managed-export`）的单一事实源。但在交互式会话中，跨 `flow`、`pstack`、`spec` 多文件跳转读取、9 个项目级入口 skill 的 frontmatter 常驻暴露，以及 `prompt.sh` 每轮重复注入全量命令清单，造成了高额首轮与每轮上下文税，并降低了轻量执行模型（`work model`）在短路径上的路由遵循率。

若直接废除三插件与阶段表，会同时破坏 Keel 1.0 `managed package` 导出契约与 S/M/L 任务中“作者自测不等于独立验收”的护城河。

## 决定

1. **保留源码与 Keel 单一事实源**：`pstack`、`spec`、`flow` 三插件源码布局、`stages.md` 与 `tool-policy.json` 保持为开发态与 `managed-export` 的唯一事实源，不破坏 `JT-01`、`JT-02C`、`JT-04` 导出协议（`ADR-0008`）。
2. **编译期静态内联单跳快路径（`fast-path protocol`）**：`./jstack build` 在构建期执行去重与静态内联，面向交互式会话产出按任务形态划分的单跳协议（`investigate`、`patch`、`feature`、`refactor`，外加覆盖 `L`/`XL` 多 ticket 拆解的 `epic` 规模泄压阀）。每个快路径协议保持自包含且禁止二次跨文件 `SKILL.md` 跳转，体积受 `./jstack check` 静态预算约束（≤ 900 Tokens）。
3. **保留按风险分级的独立证伪验证**：`Question`（`investigate`）与 `XS` 明确小改（`patch`）允许单跳协议 + 锁定物理回执直通；`S`、`M`、`L` 任务（`feature`、`refactor`、`epic`）继续强制保留独立新上下文证伪验证（`flow:verify`），杜绝作者自证。
4. **压缩常驻上下文底座**：`src/flow/hooks/prompt.sh` 仅在无活跃状态或阶段刚发生切换时注入完整指引与命令表，同阶段稳态续轮压缩至 3 行以内的紧凑状态指针；项目级默认入口发现列表从 9 个收敛为仅链接 `route`（`--entry-mode minimal`），保留 `--entry-mode full` 兼容需要全量挂载的仓库。目标将每轮常驻底座税控制在 ≤ 350 Tokens。

## 后果

- Keel `managed-export`、`locate.sh` 与现有 7 种安装布局测试保持向后兼容。
- 交互式短路径（`Question` / `XS`）的协议读取深度收敛至 $D_{\max} \le 1$，长会话每轮非缓存输入 Token 显著下降。
- 若后续调整某阶段规则，仍只需修改源码层与 `stages.md`，由 `./jstack build` 同步重新内联生成快路径协议，不在源码中维护第二套手写副本。
