# Claude Code 对照表

按以下顺序应用映射：先读 `<pstack>/docs/harness/claude-code.md` 获取基础工具与模型规则，再根据同目录 `here.md` 的安装形态应用下列本地适配。

- **项目级安装（`here.md` 中 `<pstack>` 为 `../..`）**：
  - 技能与子代理均以**裸名**安装在项目 `.claude/skills/` 与 `.claude/agents/`，覆盖上游表中的 `pstack:` 前缀：`Agent` 的 `subagent_type` 传 `"poteto-agent"` 或 `"comment-sicko"`，向用户提示命令时写 `/<name>`（如 `/poteto-mode`）。
  - **模型字段映射**：安装器已从项目 `.claude/agents/poteto-agent.md` 与个人插件副本去除上游 Cursor 专属 `model` 与 `is_background` 字段，未显式传 `model` 时子代理跟随当前会话或用户默认模型；运行 `/poteto-mode` 等需指定角色模型的流程时，仍按上游 Models 表显式传入映射后的 `model`（`opus`/`sonnet`/`haiku`/`fable`）与 `effort`（工具 schema 支持时）；角色配置为 `auto` 或 `inherit-parent` 时按上游规定省略 `model` 并改派 `"general-purpose"`；非 Claude 模型串省略 `model` 跟随当前会话并说明。
  - `<matt>` 技能已平铺至 `.claude/skills/<name>/SKILL.md`（相对 `route/` 为 `../<name>/SKILL.md`）。
- **个人安装**：使用上游对照表中的 `pstack:` 前缀；`matt` 技能未出现在目录时，用 `Read` 读取 `<matt>/skills/<分类>/<name>/SKILL.md`。
- **选集范围**：jstack 精选集不包含 `docs/guide/`、`pstack/README.md` 及形式化验证技能（`setup-pstack` 第 8 步提及的 `create-formal-verification-skill` / `statechart` 未收录，用户选到时直接说明）。
- 工作区路径含空格、下划线等字符时，Claude Code 的会话目录名也会把这些字符换成 `-`。例如 `/Users/you/my_proj` 对应 `~/.claude/projects/-Users-you-my-proj/`。
