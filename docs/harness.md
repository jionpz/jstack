# Harness 能力、模型、权限与工具映射

flow 通过提示 Hook 或扩展提供阶段上下文。宿主负责权限、审批和回合结束。项目验证由显式命令运行，详见 [ADR-0016](adr/0016-harness-boundary.md)。

## 宿主能力对照矩阵

| 维度 | Claude Code | Pi | OMP | Cursor | Codex | OpenCode 2 |
|---|---|---|---|---|---| --- |
| **发布分级** | 一等 | 一等 | 尽力而为 | 尽力而为 | 尽力而为 | 项目级技能入口 |
| **用户级入口** | marketplace (`/flow:route`) | package (`install-pi`, `/skill:route`) | plugin (`omp`, `/skill:route`) | 本地副本 (`install-cursor`, `/route`) | plugin cache (`$flow:route`) | 无，使用项目安装 |
| **项目级入口** | `.claude/skills` (`/route`) + `.claude/rules/jstack-route.md` | `.agents/skills` + `.pi/extensions/jstack-flow-gates.ts` + `AGENTS.md` | `.agents/skills` + `.omp/extensions/jstack-flow-gates.ts` + `AGENTS.md` | `.agents/skills` + `.cursor/hooks.json` + `AGENTS.md` | `.agents/skills` + `.codex/agents/*.toml` + `AGENTS.md` | .agents/skills/route 与 AGENTS.md（V2 skill 工具） |
| **Prompt 门禁** | 原生 `UserPromptSubmit` | `before_agent_start` 隐藏消息 | `before_agent_start` 隐藏消息 | `beforeSubmitPrompt` -> `additional_context` | 原生 `UserPromptSubmit` -> `additionalContext` | 无自动 Hook，显式加载 route |
| **结束回合** | 宿主决定 | 宿主决定 | 宿主决定 | 宿主决定 | 宿主决定 | 由宿主决定 |
| **work 模型绑定** | 子 agent `model` 别名或会话模型 | `--model provider/model` 或子 agent | 会话或 task 模型 | 原生模型 slug | `--model` 或 `~/.codex/config.toml` | 沿用宿主已选模型 |
| **gate 模型绑定** | 主会话模型或审查子 agent | 同左，可为审查会话单配 | 同左 | 同左 | 同左 | 遵循阶段要求；不自动配置原生子代理 |
| **命令权限边界** | `.claude/settings.json` (`allow`/`ask`/`deny`) + 沙箱 | 无内置层；靠容器/OS 与子代理边界 | 无内置层（`--auto-approve` 跳过确认） | Command allowlist / denylist + 沙箱 | `approval_policy` / `sandbox_mode` | OpenCode 本身执行权限；JStack 不放宽 |

## 门禁运行机制、会话 id 与已知降级

- **会话 id 优先级**：Hook 输入中的 `session_id` / `conversation_id` -> `JSTACK_SESSION_ID` -> `PI_SESSION_ID` -> `CLAUDE_CODE_SESSION_ID` -> `CURSOR_CONVERSATION_ID` -> `CODEX_SESSION_ID`。OMP 由 `extensions/omp.ts` 在 `session_start` 向进程环境写入 `JSTACK_SESSION_ID`。
- **验证**：运行 `stage.sh verify` 签发工作树回执。`status`、`gate` 和 `end` 读取现有结果。缺证据可结束对话，任务留待恢复。
- **改动范围复核**：`--recheck-size` 在修改前记录快照，跨模块、超过 3 个路径或触及接口和 hook 边界时自动插入审查。交互式委派不可用时直接执行验收，注明 `direct`。项目要求独立验收时保留该要求。
- **五端已知降级**：
  1. **Pi**：项目扩展首次加载可能需要宿主信任。
  2. **Cursor**：用户级插件、Claude 兼容导入共存时优先使用项目阶段提示。
  3. **OMP**：缺 `~/.omp/agent/extensions/jstack-flow-gates.ts`（用户级）或 `.omp/extensions/jstack-flow-gates.ts`（项目级）时门禁不触发，`stage.sh` 报错缺少会话 id。发布级别为「未验证」：由于缺少稳定可用的模型，v3.0.0–v3.1.0 的 smoke 均未完整通过。本机默认模型无效时，会退到已耗尽额度的免费模型。使用有效的 `JSTACK_SMOKE_OMP_MODEL` 时，实测阶段注入、隐藏入口、route 和 poteto-agent 通过，skill URI 未通过。在一次完整通过前，不承诺 OMP 可用。
  4. **Codex**：由宿主决定是否信任项目 hooks。提示不可用时仍可运行 CLI。
  5. **子代理权限**：Pi/OMP 扩展跳过 `parentSession`，`stage.sh` 拒绝 `JSTACK_SUBAGENT_ID`；子 shell 可能继承环境变量，主会话必须亲自重验并写入凭据，真隔离靠 OS/容器/工作目录边界。

## 原生权限、迁移与模型清理

- **权限分层**：用户与仓库界定任务范围，harness 和资源侧实施权限、沙箱及审批。JStack 遇到已授权的普通操作直接继续，真实拒绝交由宿主处理。
- **旧项目清理**：`./jstack refresh --repo <dir>` 按 lock 清理旧版 JStack 的 guard 和 Stop 接线，保留用户 hooks。用户级安装须单独升级。

## 阶段工具 Profile 与原生映射

[`stages.md`](../src/flow/skills/route/stages.md) 的 `Tool profile` 列引用 [`tool-policy.json`](../src/flow/skills/route/tool-policy.json)（单一来源）。`router`、`analyst`、`planner`、`developer`、`verifier`、`reviewer`、`releaser`、`archivist` 及辅助角色 `investigator`、`tianwen` 使用 8 个必需原语（`read`、`grep`、`find`、`ls`、`edit`、`write`、`bash`、`delegate`）与 2 个可选原语（`web_search`、`web_fetch`）。

- **导出与校验**：`./jstack tools export [--pretty]` 输出含规范化 JSON `content_digest`（删掉该字段、`sort_keys=True`、紧凑 `,`/`:`、`ensure_ascii=False` 后取 UTF-8 SHA-256）；拒绝越界路径、未知能力或重复字段。
- **原生解析**：`./jstack tools resolve --stage <阶段>|--role <profile> --harness pi|claude-code --inventory <JSON> [--allow-shell-fallback]` 输出 `native_tools`、`permissions.allowed_tools`、`degradations` 与 `missing_optional`。未显式传 `--allow-shell-fallback` 时拒绝静默用 Shell 替代缺失搜索工具。
- **Pi 与 Claude Code 候选映射**：`pi`（`read`, `edit`, `write`, `bash`, `Agent`, grep/find/ls fallback `bash`, web `@ext`）；`claude-code`（`Read`, `Edit`, `Write`, `Bash`, `Task`/`Agent`, `Grep`/`Glob`/`LS` fallback `Bash`, `WebSearch`/`WebFetch`）。
- **Pi 默认推荐子代理套件**：`./jstack install --scope project` 默认不声明第三方包；传 `--with-pi-recommended` 后按 `npm_config_ignore_scripts=true` 在 `.pi/settings.json` 与 `.jstack/lock.json` 登记 `@tintinweb/pi-subagents@0.23.2`（`--no-pi-recommended` 移除受管声明）。交互式 `route` 中 `Tool profile` 仅作职责约定，真隔离依赖执行环境。
- **阶段 Provider 组合与运行时边界**：`stages.md` 支持单提供者、`+` 组合（如 `` `flow:review` + `local:extra-check` ``）与 `|` 回退（如 `` `local:custom` | `flow:verify` ``），支持仓库内 `.jstack/providers/` 下的 `local:<skill>`；`compile-protocols.py` 与 `stage_table.py resolve` 显式校验来源与工具能力而不改动 stage gate。JStack 负责顶层工作流编排与能力选择，Keel 负责无人值守调度、运行时与权限执行边界（[ADR-0008](adr/0008-managed-workflow-boundary.md)）。

## 可选薄入口说明（无运行时包装）

未安装或不启用 `flow:route` 时，可仅用原生宿主 + Git/PR/CI 按需点调单点能力（配对复盘与去留决定见 [ADR-0017](adr/0017-minimal-interactive-baseline.md)）：
- **何时用哪个能力**：只读调查或明确小改（`<=3` 路径、单模块）直接由宿主执行并跑针对性测试；需澄清或拆票才单调 `spec`（`grill-with-docs`/`to-spec`/`to-tickets`）；需对抗质询、并行评审或复杂执行才单调 `pstack`（`interrogate`/`swarm`/`poteto-mode`），不套跑整套上游工作流，不新增命令、配置或存储。
- **从哪里读取当前任务、提交和验证结果**：以原 Issue/PR 为任务与验收条件事实源，用 `git status`、`git rev-parse HEAD`、`git diff <base>..HEAD` 读取当前候选，用针对当前 `HEAD` 的实测输出与远端必需 CI 读取验证结果；提交或验收条件变化时旧绿灯失效，禁止跨提交或跨条件复用旧证据。
- **什么情况才追加检查**：改动 `>3` 路径、跨模块、触及 `.jstack/`/`.github/`/`openapi.*`/`api`/`public`/`schema(s)`/`hooks`/`permissions` 边界或项目要求独立验收/审查时，追加独立上下文验证与 diff review；多票有接口依赖时检查组合行为（优先现有测试/CI，缺覆盖才补 1 个组合用例）；必要测试失败或要求审查缺席时不得报 **PR-ready**。
