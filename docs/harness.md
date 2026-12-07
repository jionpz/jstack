# Harness 能力、模型、权限与工具映射

flow 只注册两类门禁：阶段提示与 Stop 证据/回执检查（均经由单进程 `src/flow/hooks/hooks.py` 与 `config.py` 状态引擎执行）；命令权限已交还各 harness 原生权限与资源侧边界（[ADR-0010](adr/0010-command-permissions-belong-to-the-harness.md)）。模型选择由 harness 与用户决定，jstack 仅保留语义层（[ADR-0009](adr/0009-model-choice-belongs-to-the-harness.md)）。

## 五端统一对照矩阵

| 维度 | Claude Code | Pi | OMP | Cursor | Codex |
|---|---|---|---|---|---|
| **发布分级** | 一等 | 一等 | 尽力而为 | 尽力而为 | 尽力而为 |
| **用户级入口** | marketplace (`/flow:route`) | package (`install-pi`, `/skill:route`) | plugin (`omp`, `/skill:route`) | 本地副本 (`install-cursor`, `/route`) | plugin cache (`$flow:route`) |
| **项目级入口** | `.claude/skills` (`/route`) + `.claude/rules/jstack-route.md` | `.agents/skills` + `.pi/extensions/jstack-flow-gates.ts` + `AGENTS.md` | `.agents/skills` + `.omp/extensions/jstack-flow-gates.ts` + `AGENTS.md` | `.agents/skills` + `.cursor/hooks.json` + `AGENTS.md` | `.agents/skills` + `.codex/agents/*.toml` + `AGENTS.md` |
| **Prompt 门禁** | 原生 `UserPromptSubmit` | `before_agent_start` 隐藏消息 | `before_agent_start` 隐藏消息 | `beforeSubmitPrompt` -> `additional_context` | 原生 `UserPromptSubmit` -> `additionalContext` |
| **Stop 门禁** | 原生 `Stop` (`stop_hook_active`) | `agent_before_settle`（扩展自限 3 次） | `session_stop` (`decision: block`) | `stop` -> `followup_message`（`loop_limit` 3） | 原生 `Stop` (`stop_hook_active`) |
| **work 模型绑定** | 子 agent `model` 别名或会话模型 | `--model provider/model` 或子 agent | 会话或 task 模型 | 原生模型 slug | `--model` 或 `~/.codex/config.toml` |
| **gate 模型绑定** | 主会话模型或审查子 agent | 同左，可为审查会话单配 | 同左 | 同左 | 同左 |
| **命令权限边界** | `.claude/settings.json` (`allow`/`ask`/`deny`) + 沙箱 | 无内置层；靠容器/OS 与子代理边界 | 无内置层（`--auto-approve` 跳过确认） | Command allowlist / denylist + 沙箱 | `approval_policy` / `sandbox_mode` |

## 门禁运行机制、会话 id 与已知降级

- **会话 id 优先级**：Hook 输入中的 `session_id` / `conversation_id` -> `JSTACK_SESSION_ID` -> `PI_SESSION_ID` -> `CLAUDE_CODE_SESSION_ID` -> `CURSOR_CONVERSATION_ID` -> `CODEX_SESSION_ID`。OMP 由 `extensions/omp.ts` 在 `session_start` 向进程环境写入 `JSTACK_SESSION_ID`。
- **提示标记与 Stop 验证**：提示 hook 每轮输出 `jstack 提示门禁注入：session=<id>` 供模型核对，但这不等于 Stop 已执行；收尾报告必须按实测分别填写「提示注入」和「Stop」。配置了 `verify.command` 时，Stop 最多同步等待 4 秒后启动/返回，长命令持续到 `verify.timeout_s`，并用单轨 `tree receipt`（Git `HEAD` + index + tracked/untracked 文件树快照）绑定代码状态（`stage.sh verify` / `stage.sh end` 共用）。
- **改动范围复核与阻塞**：`--recheck-size` 在修改前记录快照，进入 `verify` 或 `land` 时复核 diff；跨模块、超 3 个路径或触及接口/hook 边界时自动插入 `review`。`stage.sh ask` 排队的阻塞问题需在回复原文出现；缺独立模型映射不算 `verify` blocked，只有无法开出新上下文才算 blocked。
- **五端已知降级**：
  1. **Pi**：无内置 `stop_hook_active`，连续拦截 3 次后第 4 次放行（`stage.sh end` 仍卡门禁）。项目扩展首次加载需 `--approve` 或手动信任。
  2. **Cursor**：`stop` 拿不到最后一条回复，只检查队列问题与证据；用户级插件、Claude 兼容导入共存时以项目 `.cursor/hooks.json` 为准（低优先级副本自动退出）。
  3. **OMP**：缺 `~/.omp/agent/extensions/jstack-flow-gates.ts`（用户级）或 `.omp/extensions/jstack-flow-gates.ts`（项目级）时门禁不触发，`stage.sh` 报错缺少会话 id。
  4. **Codex**：`.codex/hooks.json` 默认需交互式信任；非交互 `codex exec` 必须带 `--dangerously-bypass-hook-trust`（否则静默跳过 hooks）。
  5. **子代理权限**：Pi/OMP 扩展跳过 `parentSession`，`stage.sh` 拒绝 `JSTACK_SUBAGENT_ID`；子 shell 可能继承环境变量，主会话必须亲自重验并写入凭据，真隔离靠 OS/容器/工作目录边界。

## 原生权限、迁移与模型清理

- **权限分层**：(1) Harness 权限（如 Claude `permissions.deny`/`ask`、Codex `approval_policy = "on-request"` + `sandbox_mode = "workspace-write"`）；(2) 资源侧边界（OS、容器、分支保护、凭据作用域——唯一硬保证）；(3) Workflow 风险自判（不可逆/跨边界动作先问用户）。
- **旧项目清理**：运行 `./jstack refresh --repo <dir>` 自动移除旧 `guard.sh` 接线并保留用户 hooks；`./jstack doctor` 会提示清理遗留 `must_stop` 配置或旧版 `jstack models` 生成的 `pstack-models*` / `modelRoles` 块。

## 阶段工具 Profile 与原生映射

[`stages.md`](../src/flow/skills/route/stages.md) 的 `Tool profile` 列引用 [`tool-policy.json`](../src/flow/skills/route/tool-policy.json)（单一来源）。`router`、`analyst`、`planner`、`developer`、`verifier`、`reviewer`、`releaser`、`archivist` 及辅助角色 `investigator`、`tianwen` 使用 8 个必需原语（`read`、`grep`、`find`、`ls`、`edit`、`write`、`bash`、`delegate`）与 2 个可选原语（`web_search`、`web_fetch`）。

- **导出与校验**：`./jstack tools export [--pretty]` 输出含规范化 JSON `content_digest`（删掉该字段、`sort_keys=True`、紧凑 `,`/`:`、`ensure_ascii=False` 后取 UTF-8 SHA-256）；拒绝越界路径、未知能力或重复字段。
- **原生解析**：`./jstack tools resolve --stage <阶段>|--role <profile> --harness pi|claude-code --inventory <JSON> [--allow-shell-fallback]` 输出 `native_tools`、`permissions.allowed_tools`、`degradations` 与 `missing_optional`。未显式传 `--allow-shell-fallback` 时拒绝静默用 Shell 替代缺失搜索工具。
- **Pi 与 Claude Code 候选映射**：`pi`（`read`, `edit`, `write`, `bash`, `Agent`, grep/find/ls fallback `bash`, web `@ext`）；`claude-code`（`Read`, `Edit`, `Write`, `Bash`, `Task`/`Agent`, `Grep`/`Glob`/`LS` fallback `Bash`, `WebSearch`/`WebFetch`）。
- **Pi 默认推荐子代理套件**：`./jstack install --scope project` 默认不声明第三方包；传 `--with-pi-recommended` 后按 `npm_config_ignore_scripts=true` 在 `.pi/settings.json` 与 `.jstack/lock.json` 登记 `@tintinweb/pi-subagents@0.23.2`（`--no-pi-recommended` 移除受管声明）。交互式 `route` 中 `Tool profile` 仅作职责约定，真隔离依赖执行环境。
- **阶段 Provider 组合与运行时边界**：`stages.md` 支持单提供者、`+` 组合（如 `` `flow:review` + `local:extra-check` ``）与 `|` 回退（如 `` `local:custom` | `flow:verify` ``），支持仓库内 `.jstack/providers/` 下的 `local:<skill>`；`compile-protocols.py` 与 `stage_table.py resolve` 显式校验来源与工具能力而不改动 stage gate。JStack 负责顶层工作流编排与能力选择，Keel 负责无人值守调度、运行时与权限执行边界（[ADR-0008](adr/0008-managed-workflow-boundary.md)）。
