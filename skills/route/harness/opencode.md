# OpenCode 2 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 OpenCode 2 中，仅当所选方法涉及子代理、模型参数或 Cursor 专属工具时按本表映射；已装 `route/SKILL.md` 已直接给出具体技能路径，无需额外读取 `here.md`。可用参数以当前会话的工具 schema 为准。

项目级安装时，`pstack` 与平铺后的 `matt` 技能均位于项目 `.claude/skills/<name>/SKILL.md`，子代理定义位于 `.opencode/agents/`；若与个人目录出现同名技能，优先核对项目 `.claude/skills/` 路径。派发子代理时，在 `prompt` 开头明确允许的修改范围与禁止的分支、提交、开 PR 动作。

## Tools

| Cursor | OpenCode 2 |
| --- | --- |
| `Task` | `subagent` |
| `AskQuestion` | `question`；子代理没有该工具时直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | 会话提供 `todowrite` 时使用它（默认关闭）；未启用时直接在回复中维护阶段步骤清单并随进度更新，不中断询问。 |
| Run another pstack skill (`/name` or "the **name** skill") | 用 `read` 按已装 `route/SKILL.md` 表内路径直接读取对应 `SKILL.md` 并照着做（项目级均位于 `.claude/skills/<name>/SKILL.md`）。 |
| `Grep`, `Glob` | `grep`、`glob`。 |

## Subagent fields

子代理以空上下文启动，需把所需路径全部写进 `prompt`；默认嵌套不超过两层。

| Cursor | OpenCode 2 |
| --- | --- |
| `subagent_type: generalPurpose` | `agent: "general"` |
| `poteto-agent`, `comment-sicko` | `agent: "poteto-agent"`、`agent: "comment-sicko"`（个人安装在 `~/.config/opencode/agents/`，项目级在 `.opencode/agents/`）。 |
| The `model:` line in `poteto-agent`'s file | 安装器已从已装副本中去掉固定 `model`，未显式传 `model` 时子代理跟随主会话模型。 |
| `readonly: true` | `agent: "explore"`（注意 `explore` 与 `general` 仍保有 `shell` 权限，实际只读边界以宿主权限为准）。 |
| `readonly: false` | `agent: "general"` |
| `environment: "cloud"` | 无等价字段。本地可用 `git worktree` 隔离文件。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 无独立字段，可在 `prompt` 中指定基线分支 `<b>`。 |
| `run_in_background: true` | 省略；子代理默认后台运行并在空闲时回报，不要轮询。 |
| `resume` | 传入先前的 `sessionID`。 |
| `file_attachments` | 在任务说明中列出文件路径。 |

## Models

仅在用户要求指定模型时设置 `subagent` 的 `model`。

| Cursor | OpenCode 2 |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | 使用 `opencode models` 列出的 ID，格式为 `model: "<provider>/<model>#<effort>"`，去掉 `-fast`。 |
| A `gemini-*` or other non-Claude slug | `opencode models` 列出时按同格式映射；否则省略 `model` 跟随主会话并说明。 |
| `auto` or `inherit-parent` | 省略 `model`。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | OpenCode 不加载 Cursor 的 `.mdc` 规则；`setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化写入，在 OpenCode 中调用时仅展示角色预算预览，不写入宿主不读的文件、不声称已持久化生效，子代理默认继承当前会话模型。 |
| A role value `<model> <effort>`, such as `opus high` | 支持时映射为 `<provider>/<model>#<effort>`。 |

## Paths

| Cursor | OpenCode 2 |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.opencode/skills/`、`~/.config/opencode/skills/`；OpenCode 也会读取项目与用户级的 `.claude/skills/` 和 `.agents/skills/`。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | 个人安装位于 `$OPENCODE_CONFIG_DIR/jstack/{pstack,matt}`，项目级位于 `.claude/`（均已在已装 `route/SKILL.md` 中投影为具体路径）。 |
| `.cursor/rules/*.mdc`, always-applied rules | `AGENTS.md`（无 `AGENTS.md` 时读 `CLAUDE.md`），全局为 `~/.config/opencode/AGENTS.md`。 |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | 本地 `<pstack>/<path>` 存在时直接读本地副本，不要联网抓取（精选集不含 `docs/guide/`、`README.md` 与形式化验证链）；给用户贴链接时保留原 URL。 |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | 无直接会话文件；用 `opencode session list --format json` 列出并用 `opencode session export <id>` 导出，仅读当前工作区会话。 |

## Cursor-only features

| Cursor | OpenCode 2 |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 宿主无对应的 Cursor 自动化接口。 |
| Bugbot | 已有评论可通过托管平台的 PR 评审线程读取。 |
| Cursor cloud agents | 本地 worktree 可隔离文件，无法提供云端运行环境。 |
| A built-in PR tool | 宿主可用的托管平台工具或 CLI。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 宿主无上述 Cursor 内置工具时不中断、不询问：跳过 `/deslop` 并改用项目现有 lint/格式检查与 diff 自检（回复中单行注明未执行 `/deslop`）；`control-cli` 改用已授权的真实 CLI 与测试复现验证；`control-ui` 改用会话可用的浏览器/UI 工具（无可用工具时注明界面未实测）；`/loop` 改在会话内分步二分排查；新技能按宿主 `SKILL.md` 规范在本地编写验证。 |
