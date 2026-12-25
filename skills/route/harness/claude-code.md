# Claude Code 对照表

先读 `<pstack>/docs/harness/claude-code.md`（路径见 `here.md`），再叠加下面三处补充；冲突时以本页和 `route` 为准：

| Cursor / 上游写法 | Claude Code 实际做法 |
| --- | --- |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `~/.claude/projects/<slug>/<session>.jsonl`。`<slug>` 是把工作区路径里**所有非英文字母和数字的字符**（`[^A-Za-z0-9]`，含 `/`、`.`、`_`、空格）都换成 `-`，例如 `/Users/you/my_proj` 变成 `-Users-you-my-proj`。子代理记录在 `<session>/subagents/`。只读当前工作区的目录。 |
| 调用另一个技能（`Skill` 工具找不到或拒绝隐藏技能，含 `pstack` 和 `matt`） | 没有或调不动 `Skill` 工具时，直接按 `here.md` 里的 `<pstack>`、`<matt>` 路径用 `Read` 读对应技能的 `SKILL.md`（如 `<pstack>/skills/<name>/SKILL.md`、`<matt>/skills/engineering/<name>/SKILL.md` 或 `<matt>/skills/productivity/<name>/SKILL.md`）照着做。 |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | `create-skill`：按 `poteto-mode` 的写法直接写 `SKILL.md`；`/loop`：用已装的 `loop` 技能或在当前会话/任务执行器里循环；`/deslop`：跳过并跑仓库自己的 lint/format；`control-ui` / `control-cli`：改用浏览器工具或仓库自己的 CLI 驱动真实入口，仅依赖 Cursor 内置本身时写一行 `Skipped in Claude Code: <step>. <reason>.` 继续。 |

模型角色已由安装器同步到 `here.md` 和 `~/.claude/rules/pstack-models.md`（若后者原本由用户自建则不覆盖，以 `here.md` 为准）。上游 `poteto-agent` 文件头保留了 Cursor 的 `model: claude-opus-5-5-xhigh-fast`：当 `here.md` 对应角色配了具体模型（`opus` / `sonnet` / `haiku` / `fable` 及 `effort`）时，调用 `pstack:poteto-agent` 必须显式传 `model` 和 `effort`；当角色为 `inherit-parent`（跟随主会话）时，按上游 `poteto-mode` 第 90 行改派 `subagent_type: "general-purpose"` 并省略 `model`（在 `prompt` 开头附上读取 `<pstack>/skills/poteto-mode/SKILL.md` 的绝对路径指令），真正跟随当前主会话模型。
