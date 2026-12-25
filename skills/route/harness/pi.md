# Pi 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 Pi（`pi-coding-agent`）中按本表映射；子代理工具 `Agent` 来自 `@tintinweb/pi-subagents`。`<pstack>`、`<matt>` 路径和模型配置以同目录 `here.md` 为准。工具 schema 不认识的字段直接省略并说明。

## Tools

| Cursor | Pi |
| --- | --- |
| `Task` | `@tintinweb/pi-subagents` 提供的 `Agent` 工具（未安装该扩展时无法派独立子代理，按 `route` 第 4 节降级为 `direct` 并说明）。普通文件与命令工具名全小写：`read`、`write`、`edit`、`bash`。 |
| `AskQuestion` | 无提问工具；直接用纯文本提问，每次一题并给出选项。 |
| Open a todolist, or copy steps into the todolist tool | 无 todo 工具；在回复里维护步骤清单并在每阶段更新。 |
| Run another pstack skill (`/name` or "the **name** skill") | Pi 没有 `Skill` 工具；用 `read` 直接读 `<pstack>/skills/<name>/SKILL.md` 照着做。提示用户输入命令时写 `/skill:<name>`。 |
| 调用 `matt` 技能或没有 `Skill` 工具时 | 用 `read` 直接读取 `<matt>/skills/<分类>/<name>/SKILL.md` 或目标技能的 `SKILL.md` 照着做。 |
| `Grep`, `Glob` | `grep`、`glob`。 |

## Subagent fields

| Cursor | Pi |
| --- | --- |
| `subagent_type: generalPurpose` | `subagent_type: "general-purpose"`（`inherit_context` 保持默认 `false`）。 |
| `poteto-agent`, `comment-sicko` | 安装器已写入 `~/.pi/agent/agents/poteto-agent.md` 与 `comment-sicko.md`，直接传同名 `subagent_type`；若文件不存在，改派 `"general-purpose"` 并把读取对应文件的指令放进 `prompt`。 |
| The `model:` line in `poteto-agent`'s file | 安装器生成 `~/.pi/agent/agents/poteto-agent.md` 时已去掉固定 `model`，调用 `Agent` 时按 `here.md` 的角色映射传 `model` 与 `thinking`（`inherit-parent` 则省略）。 |
| `readonly: true` | `subagent_type: "Explore"`；仍保留 `bash`，因此 `prompt` 须写明“不得修改文件”，结束后核对 `git status`。 |
| `readonly: false` | `subagent_type: "general-purpose"`。 |
| `environment: "cloud"` | `isolation: "worktree"`，并在任务中写明要检出的分支或提交。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 在任务里要求子代理先检出 `<b>`。 |
| `run_in_background: true` | `run_in_background: true`（Pi 默认前台阻塞；后台调用返回 agent id，完成后用 `get_subagent_result` 取结果）。 |
| `resume` | 传 `resume: "<agent-id>"`，或新开子代理并把前次结论贴进 `prompt`。 |
| `file_attachments` | 在 `prompt` 里列出文件路径。 |

## Models

| Cursor | Pi |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | 先查 `here.md` 对应角色；确需映射时去掉 `-fast`，拆成 Pi 模型注册表认的 `model`（`provider/modelId`）和 `thinking`（如 `xhigh`），无法解析则省略 `model` 跟随主会话并说明。 |
| A `gemini-*` or other non-Claude slug | 同上，优先按 `here.md`；无法解析时省略 `model` 跟随主会话并说明。 |
| `auto` or `inherit-parent` | 省略 `model`，跟随主会话。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | 以 `here.md` 的「模型」一节为准（用户在 `~/.config/jstack/config.json` 配置后执行 `./jstack update` 生成），不改 `~/.pi/agent/AGENTS.md`。 |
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

遇到 Cursor 独有功能时，在回复写一行 `Skipped in Pi: <step>. <reason>.` 然后继续下一步，不要停下反问或重试。

| Cursor | Pi |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 写一行 `Skipped in Pi` 跳过。 |
| Bugbot | PR 上已有的 Bugbot 评论按普通 GitHub 评审线程处理；若无 Bugbot，跳过启动/等待/配置步骤。 |
| Cursor cloud agents | 改用 `isolation: "worktree"` 或手工 `git worktree`；依赖云端面板或远端机器本身的步骤写一行跳过。 |
| A built-in PR tool | 直接用步骤里给的托管平台命令（如 `gh pr create`），不算跳过，无需写说明行。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 非内置：直接写 `SKILL.md`、在会话或任务执行器中循环、用仓库 lint/format 代替 `/deslop`、用真实 CLI/UI 驱动入口；仅依赖 Cursor 内置本身的步骤写一行跳过。 |
