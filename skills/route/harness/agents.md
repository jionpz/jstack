# 通用 `.agents` 对照表

`jstack` 在个人级（`--harness agents`）与项目级（`--project`）均提供 `.agents/skills/<name>` 平铺技能软链，且已装 `route/SKILL.md` 已直接渲染具体技能路径，无需读取 `here.md`。

- **特定宿主优先**：若当前会话运行在 Claude Code、Codex、Pi、OMP、OpenCode 2 或 Cursor 中，且所选方法涉及子代理或特殊工具映射，优先读取同目录对应的 `harness/<宿主>.md`。
- **个人安装（`~/.agents/skills/`）**：全部技能平铺软链至 `~/.agents/skills/<name>/SKILL.md`（未占用 `~/.agents/docs` 时同步软链至 `jstack/pstack/docs`），也可按已装 `route/SKILL.md` 表内绝对路径直接读取。
- **项目级安装（`.claude/skills/`）**：两家技能均平铺在项目 `.claude/skills/<name>/SKILL.md` 并软链至 `.agents/skills/<name>`，文档位于 `.agents/docs/`（软链至 `.claude/docs/`）。
- **工具映射与降级**：在 Antigravity、Amp、Gemini CLI、Hermes 等其它 `.agents` 宿主中，将 Cursor 的文件读写、搜索、终端命令、子代理、步骤清单与提问工具映射到当前会话实际声明的同等工具；`setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化写入，其余宿主子代理默认继承会话模型；遇到 `/deslop`、`control-cli`、`control-ui` 等缺失的 Cursor 专属工具时不中断，改用项目现有 lint/CLI/可用浏览器工具验证并在回复中注明差异；派发子代理时显式传递允许范围与禁止的分支、提交、开 PR 动作。
