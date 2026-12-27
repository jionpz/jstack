# Pi 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 Pi（`pi-coding-agent`）中按本表映射；子代理工具 `Agent` 来自 `@tintinweb/pi-subagents`（未安装该扩展时无 `Agent` 工具，按能力受限规则在主会话完成或说明）。`<pstack>`、`<matt>` 路径见 `here.md`；项目级安装经 `.pi/settings.json` 读取平铺在 `.claude/skills/<name>/SKILL.md` 的技能，子代理位于 `.pi/agents/`。可用参数以宿主工具声明为准。

## Tools

| Cursor | Pi |
| --- | --- |
| `Task` | `@tintinweb/pi-subagents` 提供的 `Agent` 工具（需安装该扩展）。普通文件与命令工具名全小写：`read`、`write`、`edit`、`bash`。 |
| `AskQuestion` | 无提问工具；直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | 无 todo 工具。 |
| Run another pstack skill (`/name` or "the **name** skill") | Pi 没有 `Skill` 工具；用 `read` 直接读 `<pstack>/skills/<name>/SKILL.md` 照着做。提示用户输入命令时写 `/skill:<name>`。 |
| 调用 `matt` 技能或没有 `Skill` 工具时 | 用 `read` 直接读取 `<matt>/skills/<分类>/<name>/SKILL.md` 或目标技能的 `SKILL.md` 照着做。 |
| `Grep`, `Glob` | `grep`、`glob`。 |

## Subagent fields

| Cursor | Pi |
| --- | --- |
| `subagent_type: generalPurpose` | `subagent_type: "general-purpose"`（`inherit_context` 保持默认 `false`）。 |
| `poteto-agent`, `comment-sicko` | 安装器已写入个人 `~/.pi/agent/agents/` 或项目 `.pi/agents/` 下的 `poteto-agent.md` 与 `comment-sicko.md`，直接传同名 `subagent_type`；若文件不存在，改派 `"general-purpose"` 并把读取对应文件的指令放进 `prompt`。 |
| The `model:` line in `poteto-agent`'s file | 安装器生成 `~/.pi/agent/agents/poteto-agent.md` 时已去掉固定 `model`，调用 `Agent` 时可传 `model` 与 `thinking`（`inherit-parent` 则省略）。 |
| `readonly: true` | `subagent_type: "Explore"` 仍可能拥有 `bash`，不保证只读。 |
| `readonly: false` | `subagent_type: "general-purpose"`。 |
| `environment: "cloud"` | `isolation: "worktree"` 可隔离本地工作树。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 无对应字段，可在任务描述中指定基线 `<b>`。 |
| `run_in_background: true` | `run_in_background: true`（Pi 默认前台阻塞；后台调用返回 agent id，完成后用 `get_subagent_result` 取结果）。 |
| `resume` | `resume: "<agent-id>"`。 |
| `file_attachments` | 在 `prompt` 里列出文件路径。 |

## Models

| Cursor | Pi |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | 确需映射时去掉 `-fast`，拆成 Pi 模型注册表认的 `model`（`provider/modelId`）和 `thinking`（如 `xhigh`），无法解析则省略 `model` 跟随主会话并说明。 |
| A `gemini-*` or other non-Claude slug | 同上。无法解析时省略 `model` 跟随主会话并说明。 |
| `auto` or `inherit-parent` | 省略 `model`，跟随主会话。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | Pi 不自动加载 Cursor 的 `.mdc` 规则。 |
| A role value `<model> <effort>`, such as `opus high` | `Agent` 传 `model: "<model>"` 和 `thinking: "<effort>"`（`thinking` 支持 `off`/`minimal`/`low`/`medium`/`high`/`xhigh`/`max`）。 |

## Paths

| Cursor | Pi |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.pi/skills/`、`.agents/skills/`、`~/.pi/agent/skills/`、`~/.agents/skills/`。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | `~/.pi/agent/jstack/{pstack,matt,jstack}` 本地 Pi package（含 `package.json`）；真实路径见 `here.md`。 |
| `.cursor/rules/*.mdc`, always-applied rules | 用户级 `~/.pi/agent/AGENTS.md` 或仓库 `AGENTS.md` / `CLAUDE.md`；Pi 不读 `.mdc`。 |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | 本地 `<pstack>/<path>` 存在时直接读本地文件，不要联网抓取；给用户贴链接时保留原 URL。 |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `~/.pi/agent/sessions/` 下当前工作区对应的会话目录（子代理临时输出在系统临时目录 `pi-subagents-<uid>/`）。 |

## Cursor-only features

| Cursor | Pi |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 宿主无对应的 Cursor 自动化接口。 |
| Bugbot | 已有评论可通过托管平台的 PR 评审线程读取。 |
| Cursor cloud agents | 本地 worktree 可隔离文件，无法提供云端运行环境。 |
| A built-in PR tool | 宿主可用的托管平台工具或 CLI。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 宿主没有这些 Cursor 内置工具。可用扩展以实际安装为准。 |
