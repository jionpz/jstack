# Codex 对照表

`pstack` 和 `matt` 原文使用 Cursor 的工具与字段名。在 Codex（`codex` CLI）中，仅当所选方法涉及子代理、模型参数或 Cursor 专属工具时按本表映射；已装 `route/SKILL.md` 已直接渲染具体技能路径，无需读取 `here.md`。可用参数以宿主工具声明为准。

项目级安装时，Codex 可直接自动发现 `.agents/skills/<name>` 下的裸名技能，两个上游的技能均平铺在 `.claude/skills/<name>/SKILL.md`（并软链至 `.agents/skills/<name>`），经 Codex 头部清洗的代理定义位于 `.claude/docs/agents/<agent-name>.md`。派发子代理时在提示词中一并写明允许的修改范围与禁止的分支、提交、开 PR 动作。下表中的插件命令用于个人 `--harness codex` 安装。

## Tools

| Cursor | Codex |
| --- | --- |
| `Task` | `spawn_agent`（取决于当前会话的工具和权限）。读写文件用 `shell`（`sed -n`、`rg`）与 `apply_patch`，查看图片用 `view_image`。 |
| `AskQuestion` | 会话提供 `request_user_input` 时用它；`codex exec` 非交互模式没有该工具，直接用纯文本提问。 |
| Open a todolist, or copy steps into the todolist tool | 会话提供 `update_plan` 时使用它；不可用时直接在回复中维护阶段步骤清单，不中断询问。 |
| Run another pstack skill (`/name` or "the **name** skill") | 用 `shell` 按已装 `route/SKILL.md` 表内路径直接读取对应 `SKILL.md`（项目级为 `.claude/skills/<name>/SKILL.md`）照着做；个人安装对用户提示命令时写 `$pstack:<name>`。 |
| 调用 `matt` 技能或没有 `Skill` 工具时 | Codex 没有 `Skill` 工具；按已装 `route/SKILL.md` 表内路径直接读取目标 `SKILL.md`（项目级为 `.claude/skills/<name>/SKILL.md`）照着做。 |
| `Grep`, `Glob` | 用 `shell` 执行 `rg` / `rg --files`。 |

## Subagent fields

| Cursor | Codex |
| --- | --- |
| `subagent_type: generalPurpose` | `agent_type: "default"`（内置有 `default`、写代码的 `worker`、探索用的 `explorer`；以当前会话实际声明的类型为准）。 |
| `poteto-agent`, `comment-sicko` | jstack 默认不生成 TOML 代理；仅当当前会话已加载并确认可调用用户自建的同名 TOML 角色时直接按名派发。否则按上游例外（`auto`/`inherit-parent` 用通用角色，`interrogate`/`swarm` 遵其自带角色）或派发内置角色（写代码用 `"worker"`/`"default"`，`comment-sicko` 等审查可用 `"explorer"`），并在提示词开头严格按顺序给出绝对路径：① 首行 `Read <poteto-mode目录绝对路径>/worker.md before anything else.`；② 次行 `Then read <代理目录绝对路径>/<agent-name>.md.`（个人安装为 `<pstack>/agents/`，项目级为 `<pstack>/docs/agents/`）；③ 第三行 `The poteto-mode SKILL.md is at <poteto-mode目录绝对路径>/SKILL.md.`。 |
| The `model:` line in `poteto-agent`'s file | 安装器已去掉 Cursor 专属 `model` 字段；在 `spawn_agent` 时可传 `model` 与推理档位（`inherit-parent` 或 `auto` 则省略）。 |
| `readonly: true` | 只读角色可用时映射到 `agent_type: "explorer"`；角色名不单独构成只读保证，实际权限以宿主沙箱为准。 |
| `readonly: false` | `agent_type: "worker"` 或 `"default"`，受当前权限限制。 |
| `environment: "cloud"` | 无等价字段。本地文件隔离可用 `git worktree`。 |
| `environment: "local"` | 省略。 |
| `cloud_base_branch: <b>` | 无对应字段，可在任务描述中指定基线 `<b>`。 |
| `run_in_background: true` | 省略；`spawn_agent` 默认后台运行，需要结果时再调用会话提供的等待工具（如 `wait_agent` / `wait`）。 |
| `resume` | 存活的子代理可用 `send_message` 或 `send_input` 接收消息。 |
| `file_attachments` | 在任务描述里直接列出文件路径。 |

## Models

| Cursor | Codex |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | 确需映射时拆为 `model` 与推理档位（`reasoning_effort`），去掉 `-fast`；不在可用列表里的模型省略 `model` 跟随主会话并说明。 |
| A `gemini-*` or other non-Claude slug | 同上。当前 Codex 模型目录不可用时省略 `model` 跟随主会话并说明。 |
| `auto` or `inherit-parent` | 省略 `model`，跟随主会话。 |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | Codex 不自动加载 Cursor 的 `.mdc` 规则；`setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化写入，在 Codex 中调用时仅展示角色预算预览，不写入宿主不读的文件、不声称已持久化生效，子代理默认继承当前会话模型。 |
| A role value `<model> <effort>`, such as `opus high` | `spawn_agent` 传 `model: "<model>"` 和 `reasoning_effort: "<effort>"`（单段无档位则只传 `model`）。 |

## Paths

| Cursor | Codex |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | 项目级 `.agents/skills/`（软链指向 `.claude/skills/`），用户级 `~/.agents/skills/` 及已安装插件内的 `skills/`（Codex 不自动扫描 `.claude/skills/`）。 |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | 个人安装为 `$CODEX_HOME/plugins/cache/jstack/<插件>/<版本>/`（清单 `.claude-plugin/plugin.json`）；项目级为 `.claude/`（均已在已装 `route/SKILL.md` 投影具体路径）。 |
| `.cursor/rules/*.mdc`, always-applied rules | 仓库 `AGENTS.md` 与用户 `~/.codex/AGENTS.md`；Codex 不读 `.mdc`。 |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | 本地 `<pstack>/<path>` 存在时直接读本地文件，不要联网抓取（精选集不含 `docs/guide/`、`README.md` 与形式化验证链）；给用户贴链接时保留原 URL。 |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`，只读当前工作区最新的会话记录。 |

## Cursor-only features

| Cursor | Codex |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | 宿主无对应的 Cursor 自动化接口。 |
| Bugbot | 已有评论可通过托管平台的 PR 评审线程读取。 |
| Cursor cloud agents | 本地 worktree 可隔离文件，无法提供云端运行环境。 |
| A built-in PR tool | 宿主可用的托管平台工具或 CLI。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | 宿主无上述 Cursor 内置工具时不中断、不询问：跳过 `/deslop` 并改用项目现有 lint/格式检查与 diff 自检（回复中单行注明未执行 `/deslop`）；`control-cli` 改用已授权的真实 CLI 与测试复现验证；`control-ui` 改用会话可用的浏览器/UI 工具（无可用工具时注明界面未实测）；`/loop` 改在会话内分步二分排查；新技能按宿主 `SKILL.md` 规范在本地编写验证。 |
