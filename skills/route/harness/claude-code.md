# Claude Code 对照表

已装 `route/SKILL.md` 已直接投影具体技能路径，无需读取 `here.md`。仅当所选方法涉及派发子代理、模型参数或 Cursor 专属工具时应用下列映射（需要完整工具/字段表时再读上游 `docs/harness/claude-code.md`）：

- **项目级安装（`.claude/skills/`）**：
  - 技能与子代理均以**裸名**安装在项目 `.claude/skills/` 与 `.claude/agents/`，覆盖上游表中的 `pstack:` 前缀：`Agent` 的 `subagent_type` 传 `"poteto-agent"` 或 `"comment-sicko"`，向用户提示命令时写 `/<name>`（如 `/poteto-mode`）。派发子代理时在任务开头写明允许的修改范围与禁止的分支、提交、开 PR 动作。
  - **模型字段映射**：安装器已从项目 `.claude/agents/poteto-agent.md` 与个人插件副本去除上游 Cursor 专属 `model` 与 `is_background` 字段，未显式传 `model` 时子代理跟随当前会话或用户默认模型；运行 `/poteto-mode` 等需指定角色模型的流程时，仍按上游 Models 表显式传入映射后的 `model`（`opus`/`sonnet`/`haiku`/`fable`）与 `effort`（工具 schema 支持时）；角色配置为 `auto` 或 `inherit-parent` 时按上游规定省略 `model` 并改派 `"general-purpose"`；非 Claude 模型串省略 `model` 跟随当前会话并说明。
- **个人安装**：使用上游对照表中的 `pstack:` 前缀；隐藏技能按已装 `route/SKILL.md` 表内绝对路径用 `Read` 直接打开。
- **缺失 Cursor 专属工具降级**：遇到 `cursor-team-kit` 的 `/deslop`、`control-ui`、`control-cli` 或 `/loop` 时不中断、不询问：跳过 `/deslop` 并用项目现有 lint/格式检查与 diff 自检（回复中单行写 `Skipped in Claude Code: /deslop. cursor-team-kit absent.`）；`control-cli` 改用真实 CLI 与测试验证；`control-ui` 改用当前会话可用浏览器/UI 工具（无可用工具时注明未实测）。
- **选集范围**：jstack 精选集不包含 `docs/guide/`、`pstack/README.md` 及形式化验证技能（`setup-pstack` 第 8 步提及的 `create-formal-verification-skill` / `statechart` 未收录，用户选到时直接说明）。
- 工作区路径含空格、下划线等字符时，Claude Code 的会话目录名也会把这些字符换成 `-`。例如 `/Users/you/my_proj` 对应 `~/.claude/projects/-Users-you-my-proj/`。
