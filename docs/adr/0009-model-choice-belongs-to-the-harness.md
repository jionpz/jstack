# 模型选择归 harness，jstack 不再写用户级模型配置

ADR-0003 的"判断 / 体力"两层分工保留：门禁点用强模型做短判断，主循环、执行和验证用能跑长上下文的模型。但"层级 → 具体模型"的映射、预算和降级不再由 jstack 维护。

jstack 删除 `jstack models` 的全部子命令，也不再写 `~/.claude/rules/pstack-models.md`、`~/.cursor/rules/pstack-models.mdc`、`~/.omp/agent/rules/pstack-models.md`、`~/.omp/agent/config.yml` 的 `modelRoles` 块或 `~/.pi/agent/AGENTS.md` 的角色表。pstack 的 `/setup-pstack` 是这些规则文件的唯一写入方；其它 harness 由用户在自己的配置里选模型。

flow 只保留层的语义：`work` 用于执行和验证，`gate` 用于审查和关键判断。各 harness 怎么把层落到具体模型写在 `docs/harness/models.md`，不写死在 skill 里。`verify` 不再因为缺少模型映射判 blocked：配了独立 work 模型就用，没配就用当前模型，报告里写明实际使用的模型。

已经生成的文件不删除、继续生效，只是不再更新；`./jstack doctor` 对它们给出一句可手动清理的提示。
