# Cursor 对照表

pstack 使用 Cursor 原生工具和字段；已装 `route/SKILL.md` 已直接投影具体技能路径，无需读取 `here.md`。

- **个人安装**：隐藏技能未出现在目录时，用 `Read` 直接打开已装 `route/SKILL.md` 表内绝对路径。
- **项目级安装**：`pstack` 与平铺后的 `matt` 技能均位于 `.claude/skills/<name>/SKILL.md`，子代理位于 `.cursor/agents/`；同名技能冲突时优先读取项目 `.claude/skills/`。派发子代理时在任务开头写明允许的修改范围与禁止的分支、提交、开 PR 动作。jstack 精选集不含 `docs/guide/`、`pstack/README.md` 与形式化验证技能。
