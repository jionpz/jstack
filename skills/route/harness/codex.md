# Codex 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 Codex（`codex` CLI）中按本表映射；`<pstack>`、`<matt>` 路径和模型配置以同目录 `here.md` 为准。工具 schema 不认识的字段直接省略并说明，不要硬传。

## Tools

| Cursor | Codex |
| --- | --- |
| `Task` | `spawn_agent`（需开启 `multi_agent_v2`；若当前会话未暴露 `spawn_agent`，在主会话直接完成并在回复中说明）。读写文件用 `shell`（`sed -n`、`rg`）与 `apply_patch`，查看图片用 `view_image`。 |
| `AskQuestion` | 会话提供 `request_user_input` 时用它；`codex exec` 非交互模式没有该工具，直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | 会话提供 `update_plan` 时用它；否则在回复里维护步骤清单并按阶段更新。 |
| Run another pstack skill (`/name` or "the **name** skill") | 用 `shell` 直接读取 `<pstack>/skills/<name>/SKILL.md` 照着做；对用户提示命令时写 `$pstack:<name>`。 |
| 调用 `matt` 技能或没有 `Skill` 工具时 | Codex 没有 `Skill` 工具；直接读取 `<matt>/skills/<分类>/<name>/SKILL.md` 或目标技能的 `SKILL.md` 照着做。 |
| `Grep`, `Glob` | 用 `shell` 执行 `rg` / `rg --files`。 |

## Subagent fields

| Cursor | Codex |
| --- | --- |
| `subagent_type: generalPurpose` | `agent_type: "default"`（内置有 `default`、写代码的 `worker`、只读的 `explorer`）。 |
| `poteto-agent`, `comment-sicko` | 若 `~/.codex/agents/` 配有同名 TOML 自定义代理则直接用；否则派 `agent_type: "worker"` 或 `"default"`，并在任务描述开头附上读取 `<pstack>/skills/poteto-mode/SKILL.md` 或 `<pstack>/agents/comment-sicko.md` 的绝对路径指令。 |
| The `model:` line in `poteto-agent`'s file | 安装器已去掉 Cursor 专属 `model` 字段；在 `spawn_agent` 时按 `here.md` 的角色映射传 `model` 与推理档位（`inherit-parent` 则省略）。 |
| `readonly: true` | `agent_type: "explorer"`，任务开头写明“不得修改文件”，结束后核对 `git status`。 |
| `readonly: false` | 有界改代码用 `agent_type: "worker"`，其余用 `"default"`。 |
| `environment: "cloud"` | 无云端代理；自己建独立 `git worktree` 并把工作树路径传给子代理。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 在任务里要求子代理先检出 `<b>`。 |
| `run_in_background: true` | 省略；`spawn_agent` 默认后台运行，需要结果时再调用会话提供的等待工具（如 `wait_agent` / `wait`）。 |
| `resume` | 子代理仍存活时用 `send_message` / `send_input`；否则新开子代理并把前次结论贴入任务描述。 |
| `file_attachments` | 在任务描述里直接列出文件路径。 |

## Models

| Cursor | Codex |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | 先查 `here.md` 对应角色；确需映射时拆为 `model` 与推理档位（`reasoning_effort`），去掉 `-fast`；不在可用列表里的模型省略 `model` 跟随主会话并说明。 |
| A `gemini-*` or other non-Claude slug | 同上，优先按 `here.md`；当前 Codex 模型目录不可用时省略 `model` 跟随主会话并说明。 |
| `auto` or `inherit-parent` | 省略 `model`，跟随主会话。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | 以 `here.md` 的「模型」一节为准（用户在 `~/.config/jstack/config.json` 配置后执行 `./jstack update` 生成），不写 `.mdc`，也不改动 `~/.codex/AGENTS.md`。 |
| A role value `<model> <effort>`, such as `opus high` | `spawn_agent` 传 `model: "<model>"` 和 `reasoning_effort: "<effort>"`（单段无档位则只传 `model`）。 |

## Paths

| Cursor | Codex |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.agents/skills/`、`~/.agents/skills/` 及已安装插件内的 `skills/`。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | `$CODEX_HOME/plugins/cache/jstack/<插件>/<版本>/`，清单为 `.claude-plugin/plugin.json`；真实路径见 `here.md`。 |
| `.cursor/rules/*.mdc`, always-applied rules | 仓库 `AGENTS.md` 与用户 `~/.codex/AGENTS.md`；Codex 不读 `.mdc`。 |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | 本地 `<pstack>/<path>` 存在时直接读本地文件，不要联网抓取；给用户贴链接时保留原 URL。 |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`，只读当前工作区最新的会话记录。 |

## Cursor-only features

Codex 没有 Cursor Automations、Bugbot、Cursor cloud agents 或内置 PR 工具。遇到依赖它们的步骤，在回复写一行 `Skipped in Codex: <step>. <reason>.` 然后继续下一步，不要停下反问或重试；后续步骤需要占位符时在同行注明。

| Cursor | Codex |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 写一行 `Skipped in Codex` 跳过。 |
| Bugbot | PR 上已有的 Bugbot 评论按普通 GitHub 评审线程处理；若仓库未配 Bugbot，跳过启动/等待/配置 Bugbot 的步骤。 |
| Cursor cloud agents | 按 `Subagent fields` 改用本地 `git worktree`；依赖云端面板或远端机器本身的步骤写一行跳过。 |
| A built-in PR tool | 直接用步骤里给的托管平台命令（如 `gh pr create`），不算跳过，无需写说明行。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 非内置：直接编写 `SKILL.md`、在会话或任务执行器中循环、用仓库自带 lint/format 代替 `/deslop`、用真实 CLI/浏览器工具驱动入口；仅依赖 Cursor 内置本身的步骤写一行跳过。 |
