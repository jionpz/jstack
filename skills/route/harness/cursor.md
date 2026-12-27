# Cursor 对照表

pstack 使用 Cursor 原生工具和字段。两家上游的安装路径见 `here.md`。

- **个人安装**：技能未出现在目录时，可用 `Read` 读取 `<pstack>/skills/<name>/SKILL.md` 或 `<matt>/skills/<分类>/<name>/SKILL.md`。
- **项目级安装（`here.md` 中 `<pstack>` 为 `../..`）**：`pstack` 与平铺后的 `matt` 技能均位于 `.claude/skills/<name>/SKILL.md`（相对 `route/` 为 `../<name>/SKILL.md`），子代理位于 `.cursor/agents/`；同名技能冲突时优先读取项目 `.claude/skills/`。jstack 精选集不含 `docs/guide/`、`pstack/README.md` 与形式化验证技能。
