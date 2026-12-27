# OpenCode 2 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 OpenCode 2 中按本表映射；`<pstack>`、`<matt>` 路径见 `here.md`。可用参数以当前会话的工具 schema 为准。

项目级安装时（`here.md` 中 `<pstack>` 为 `../..`），`pstack` 与平铺后的 `matt` 技能均位于项目 `.claude/skills/<name>/SKILL.md`，子代理定义位于 `.opencode/agents/`；若与个人目录出现同名技能，优先核对项目 `.claude/skills/` 路径。

## Tools

| Cursor | OpenCode 2 |
| --- | --- |
| `Task` | `subagent` |
| `AskQuestion` | `question`；子代理没有该工具时直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | 会话提供 `todowrite` 时使用它（默认关闭）。 |
| Run another pstack skill (`/name` or "the **name** skill") | 用 `read` 读取技能文件并照着做：个人安装读 `<pstack>/skills/<name>/SKILL.md`（`matt` 读 `<matt>/skills/<分类>/<name>/SKILL.md`，个人安装位于 OpenCode 默认技能目录之外）；项目级安装均读 `.claude/skills/<name>/SKILL.md`。 |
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
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | OpenCode 不加载 Cursor 的 `.mdc` 规则。 |
| A role value `<model> <effort>`, such as `opus high` | 支持时映射为 `<provider>/<model>#<effort>`。 |

## Paths

| Cursor | OpenCode 2 |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.opencode/skills/`、`~/.config/opencode/skills/`；OpenCode 也会读取项目与用户级的 `.claude/skills/` 和 `.agents/skills/`。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | `<pstack>`（无插件清单文件；项目级位于 `.claude/`）。 |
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
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 宿主没有这些 Cursor 内置工具。可用扩展以实际安装为准。 |
