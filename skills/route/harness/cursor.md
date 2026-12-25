# Cursor 对照表

`pstack` 上游原文就是按 Cursor 的工具名、子代理字段和 `~/.cursor/rules/pstack-models.mdc` 写的，直接按原文执行即可；模型与 `<pstack>`、`<matt>` 的真实路径以 `here.md` 为准。

只需补充一条：

- **没有 `Skill` 工具，或技能因 `disable-model-invocation: true` 未出现在目录里时**（如 `matt` 里的 `grill-with-docs`、`wayfinder` 调用 `grilling`、`domain-modeling`，或 `pstack` 技能互相调用）：直接按 `here.md` 给出的路径用 `Read` 读取对应技能的 `SKILL.md`（`<pstack>/skills/<name>/SKILL.md` 或 `<matt>/skills/<分类>/<name>/SKILL.md`），照着做。
