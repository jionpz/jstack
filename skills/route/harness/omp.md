# OMP 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 OMP（`@oh-my-pi/pi-coding-agent`）中，仅当所选方法涉及子代理、模型参数或 Cursor 专属工具时按本表映射；已装 `route/SKILL.md` 已直接渲染具体技能路径，无需读取 `here.md`。项目级安装时，两家技能均平铺在 `.claude/skills/<name>/SKILL.md`，子代理定义位于 `.omp/agents/`（同名冲突时优先核对项目 `.claude/skills/`）。派发子代理时在 `task` 开头写明允许的修改范围与禁止的分支、提交、开 PR 动作。可用参数以宿主工具声明为准。

## Tools

| Cursor | OMP |
| --- | --- |
| `Task` | `task` 工具，参数为 `agent`、`task`、`context`、`name`（单次调用派一个子代理，并行工作用并行 `task` 调用）。读写与命令工具名全小写：`read`、`write`、`edit`、`bash`。 |
| `AskQuestion` | `ask`（传 `questions` 数组）；非交互模式下直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | 会话提供 `todo` 工具时使用它；不可用时直接在回复中维护阶段步骤清单，不中断询问。 |
| Run another pstack skill (`/name` or "the **name** skill") | OMP 没有 `Skill` 工具；用 `read` 按已装 `route/SKILL.md` 表内路径直接读取对应 `SKILL.md` 照着做（隐藏技能不要只靠 `skill://<name>`）。提示用户输入命令时写 `/skill:<name>`。 |
| 调用 `matt` 技能或没有 `Skill` 工具时 | 用 `read` 按已装 `route/SKILL.md` 表内路径直接读取目标 `SKILL.md` 照着做。 |
| `Grep`, `Glob` | `grep`、`glob`（路径查找也可用 `find`）。 |

## Subagent fields

| Cursor | OMP |
| --- | --- |
| `subagent_type: generalPurpose` | 省略 `agent`（默认即为 `task`）。 |
| `poteto-agent`, `comment-sicko` | 已装个人 `pstack` 插件或项目 `.omp/agents/` 存在定义时直接传 `agent: "poteto-agent"` 或 `"comment-sicko"`（`comment-sicko` 也可用 `"reviewer"`）；若未识别，省略 `agent` 并把读取对应文件的绝对路径写进 `task`。 |
| The `model:` line in `poteto-agent`'s file | 安装器构建 OMP 插件时已去掉固定 `model`；OMP 的 `task` 无每次调用的 `model` 参数（schema 提供 `effort` 时按 `lo`/`med`/`hi` 映射），子代理跟随宿主角色或当前会话模型。 |
| `readonly: true` | `agent: "scout"` 为只读角色。其他角色的权限以实际配置为准。 |
| `readonly: false` | 省略 `agent`（默认 `task`）。 |
| `environment: "cloud"` | `task` 支持 `isolated: true` 时可用它隔离工作树。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 无对应字段，可在任务描述中指定基线 `<b>`。 |
| `run_in_background: true` | 无单次调用参数（由宿主 `async.enabled` 决定）；需要并行时直接发起多个并行 `task` 调用。 |
| `resume` | `task` 无等价字段。 |
| `file_attachments` | 在 `task` 描述里直接列出文件路径。 |

## Models

| Cursor | OMP |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | OMP 子代理不收 Cursor 模型串，去掉 `-fast`，若 `task` schema 支持 `effort` 则把 `low`→`lo`、`medium`/`high`→`med`、`xhigh`/`max`→`hi`。 |
| A `gemini-*` or other non-Claude slug | 同上。不可用时跟随宿主配置的默认模型并说明。 |
| `auto` or `inherit-parent` | 保持默认模型角色（跟随主会话 / `@task`）。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | OMP 不自动加载 Cursor 的 `.mdc` 规则；`setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化写入，在 OMP 中调用时仅展示角色预算预览，不写入宿主不读的文件、不声称已持久化生效，子代理默认继承宿主角色或当前会话模型。 |
| A role value `<model> <effort>`, such as `opus high` | `task` schema 支持 `effort` 时映射对应档位，模型由宿主会话或用户自管角色承担。 |

## Paths

| Cursor | OMP |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.omp/skills/` 与 `~/.omp/agent/skills/`。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | 个人安装为 `$OMP_PLUGINS_DIR/cache/plugins/jstack___<插件>___<版本>`（清单 `.claude-plugin/plugin.json`），项目级位于 `.claude/`（均已在已装 `route/SKILL.md` 投影具体路径）。 |
| `.cursor/rules/*.mdc`, always-applied rules | `~/.omp/agent/rules/*.md`、`~/.omp/agent/RULES.md` 或仓库 `AGENTS.md`。 |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | 本地 `<pstack>/<path>` 存在时直接读本地文件，不要联网抓取；给用户贴链接时保留原 URL。 |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `~/.omp/agent/sessions/--path--/session.jsonl`（子代理在同目录 `subagents/`），只读当前工作区的会话目录。 |

## Cursor-only features

| Cursor | OMP |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 宿主无对应的 Cursor 自动化接口。 |
| Bugbot | 已有评论可通过托管平台的 PR 评审线程读取。 |
| Cursor cloud agents | 本地 worktree 可隔离文件，无法提供云端运行环境。 |
| A built-in PR tool | 宿主可用的托管平台工具或 CLI。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 宿主无上述 Cursor 内置工具时不中断、不询问：跳过 `/deslop` 并改用项目现有 lint/格式检查与 diff 自检（回复中单行注明未执行 `/deslop`）；`control-cli` 改用已授权的真实 CLI 与测试复现验证；`control-ui` 改用会话可用的浏览器/UI 工具（无可用工具时注明界面未实测）；`/loop` 改在会话内分步二分排查；新技能按宿主 `SKILL.md` 规范在本地编写验证。 |
