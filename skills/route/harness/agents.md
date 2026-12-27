# 通用 `.agents` 对照表

`jstack` 在个人级（`--harness agents`）与项目级（`--project`）均提供 `.agents/skills/<name>` 平铺技能软链，两家上游路径见同目录 `here.md`。

- **特定宿主优先**：若当前会话运行在 Claude Code、Codex、Pi、OMP、OpenCode 2 或 Cursor 中，优先读取同目录对应的 `harness/<宿主>.md` 获取精确工具、子代理与模型参数映射。
- **个人安装（`~/.agents/skills/`）**：`pstack`、`matt` 与 `route` 全部技能平铺软链至 `~/.agents/skills/<name>/SKILL.md`（未占用 `~/.agents/docs` 时同步软链至 `<pstack>/docs`），也可按 `here.md` 绝对路径读取 `<pstack>/skills/<name>/SKILL.md` 与 `<matt>/skills/<分类>/<name>/SKILL.md`。
- **项目级安装（`here.md` 中 `<pstack>` 为 `../..`）**：两家技能均已平铺在项目 `.claude/skills/<name>/SKILL.md` 并软链至 `.agents/skills/<name>`，文档位于 `.agents/docs/`（软链至 `.claude/docs/`）。
- **工具映射**：在 Antigravity、Amp、Gemini CLI、Hermes 等其它 `.agents` 宿主中，将 Cursor 的文件读写、搜索、终端命令、子代理、步骤清单与提问工具映射到当前会话实际声明的同等工具，模型与权限遵守宿主限制和用户授权。
