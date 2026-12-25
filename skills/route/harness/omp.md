# OMP 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 OMP（`@oh-my-pi/pi-coding-agent`）中按本表映射；`<pstack>`、`<matt>` 路径和模型配置以同目录 `here.md` 为准。工具 schema 不认识的字段直接省略并说明。

## Tools

| Cursor | OMP |
| --- | --- |
| `Task` | `task` 工具，参数为 `agent`、`task`、`context`、`name`（单次调用派一个子代理，并行工作用并行 `task` 调用）。读写与命令工具名全小写：`read`、`write`、`edit`、`bash`。 |
| `AskQuestion` | `ask`（传 `questions` 数组）；非交互模式下直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | `todo` 工具；不可用时在回复里维护步骤清单并按阶段更新。 |
| Run another pstack skill (`/name` or "the **name** skill") | OMP 没有 `Skill` 工具；用 `read` 按绝对路径读取 `<pstack>/skills/<name>/SKILL.md` 照着做（隐藏技能不要只靠 `skill://<name>`）。提示用户输入命令时写 `/skill:<name>`。 |
| 调用 `matt` 技能或没有 `Skill` 工具时 | 用 `read` 按绝对路径读取 `<matt>/skills/<分类>/<name>/SKILL.md` 或目标技能的 `SKILL.md` 照着做。 |
| `Grep`, `Glob` | `grep`、`glob`（路径查找也可用 `find`）。 |

## Subagent fields

| Cursor | OMP |
| --- | --- |
| `subagent_type: generalPurpose` | 省略 `agent`（默认即为 `task`）。 |
| `poteto-agent`, `comment-sicko` | 已装 `pstack` 插件时直接传 `agent: "poteto-agent"` 或 `"comment-sicko"`（`comment-sicko` 也可用 `"reviewer"`）；若未识别，省略 `agent` 并把读取对应文件的绝对路径写进 `task`。 |
| The `model:` line in `poteto-agent`'s file | 安装器构建 OMP 插件时已去掉固定 `model`；OMP 的 `task` 无每次调用的 `model` 参数（schema 提供 `effort` 时按 `lo`/`med`/`hi` 映射），子代理跟随宿主角色或当前会话模型。 |
| `readonly: true` | 探索用 `agent: "scout"`（纯只读）；复核用 `agent: "reviewer"` 或 `"security-reviewer"`，并在 `task` 里写明“不得修改文件”，结束后核对 `git status`。 |
| `readonly: false` | 省略 `agent`（默认 `task`）。 |
| `environment: "cloud"` | 当前 `task` schema 支持 `isolated: true` 时用它（在 worktree 中运行）；否则自己建 `git worktree` 并把路径写进 `task`。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 在 `task` 里要求子代理先检出 `<b>`。 |
| `run_in_background: true` | 无单次调用参数（由宿主 `async.enabled` 决定）；需要并行时直接发起多个并行 `task` 调用。 |
| `resume` | 新开一个 `task` 调用并把前次结果贴入 `task` 描述。 |
| `file_attachments` | 在 `task` 描述里直接列出文件路径。 |

## Models

| Cursor | OMP |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | 先查 `here.md` 对应角色；OMP 子代理不收 Cursor 模型串，去掉 `-fast`，若 `task` schema 支持 `effort` 则把 `low`→`lo`、`medium`/`high`→`med`、`xhigh`/`max`→`hi`。 |
| A `gemini-*` or other non-Claude slug | 同上，优先按 `here.md`；不可用时跟随宿主配置的默认模型并说明。 |
| `auto` or `inherit-parent` | 保持默认模型角色（跟随主会话 / `@task`）。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | 以 `here.md` 的「模型」一节为准（用户在 `~/.config/jstack/config.json` 配置后执行 `./jstack update` 生成），不改用户 `~/.omp/agent/` 下的规则文件。 |
| A role value `<model> <effort>`, such as `opus high` | 记录在 `here.md`；`task` schema 支持 `effort` 时映射对应档位，模型由宿主会话或用户自管角色承担。 |

## Paths

| Cursor | OMP |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.omp/skills/` 与 `~/.omp/agent/skills/`。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | `$OMP_PLUGINS_DIR/cache/plugins/jstack___<插件>___<版本>`，清单为 `.claude-plugin/plugin.json`；真实路径见 `here.md`。 |
| `.cursor/rules/*.mdc`, always-applied rules | `~/.omp/agent/rules/*.md`、`~/.omp/agent/RULES.md` 或仓库 `AGENTS.md`。 |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | 本地 `<pstack>/<path>` 存在时直接读本地文件，不要联网抓取；给用户贴链接时保留原 URL。 |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `~/.omp/agent/sessions/--path--/session.jsonl`（子代理在同目录 `subagents/`），只读当前工作区的会话目录。 |

## Cursor-only features

遇到 Cursor 独有功能时，在回复写一行 `Skipped in OMP: <step>. <reason>.` 然后继续下一步，不要停下反问或重试。

| Cursor | OMP |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 写一行 `Skipped in OMP` 跳过。 |
| Bugbot | PR 上已有的 Bugbot 评论按普通 GitHub 评审线程处理；若无 Bugbot，跳过启动/等待/配置步骤。 |
| Cursor cloud agents | 改用 `isolated: true` 或手工 `git worktree`；依赖云端面板或远端机器本身的步骤写一行跳过。 |
| A built-in PR tool | 直接用步骤里给的托管平台命令（如 `gh pr create`），不算跳过，无需写说明行。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 非内置：直接写 `SKILL.md`（或用 `manage_skill`）、在会话或任务执行器中循环、用仓库 lint/format 代替 `/deslop`、用真实 CLI/UI 驱动入口；仅依赖 Cursor 内置本身的步骤写一行跳过。 |
