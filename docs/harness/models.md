# 模型分层怎么落到各 harness

jstack 只定义两层语义，不配置具体模型：

- **work**：执行、探索、验证。要求长上下文和稳定工具调用。
- **gate**：澄清、拆解、审查结论等短而高杠杆的判断。

具体用哪个模型由 harness 和用户决定。jstack 不写用户级模型规则文件，也不管理 token 预算或降级。

## 各 harness 的绑定点

| harness | work | gate |
|---|---|---|
| Claude Code | 子 agent 的 `model` 别名，或会话自身的模型 | 主会话模型，或审查子 agent 的 `model` |
| Pi | 会话 `--model provider/model`，或子 agent 的模型配置 | 同左，可单独为审查会话指定 |
| OMP | 会话或 task 的模型配置 | 同左 |
| Cursor | 原生模型 slug | 同左 |
| Codex | 会话 `--model` 或配置里的默认模型 | 同左 |

`flow:verify` 需要独立上下文时，用 harness 的委派工具新开一个会话；模型用当前模型或用户明确指定的 work 模型。报告里写明实际运行的是哪个模型。没有独立模型映射不影响 verify 完成，只有开不出新上下文才算 blocked。

## 旧文件

旧版 `jstack models` 写过的 `pstack-models*` 规则文件、OMP `modelRoles` 块和 Pi 角色表不会被删除或更新。`./jstack doctor` 会列出它们；确认不再需要后由用户手动清理。
