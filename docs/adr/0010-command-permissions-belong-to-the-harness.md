# 命令权限归 harness 与资源侧，workflow 只做风险自判

> 本文记录当时的决定。Stop 检查和动作确认规则已由 [ADR-0016](0016-harness-boundary.md) 取代。

日期：2026-12-02

flow 曾经自带 `guard.sh`，在五个 harness 上拦截 shell 和编辑工具，并用 `must_stop` 清单触发确认或拒绝。它带来三份 hook 实现、两套输入协议、命令解析器、子代理绕过的持续修补，以及一份只能覆盖部分工具的“必须停”清单。真正阻止命令的从来不是这份清单：Cursor 的 `preToolUse` 不执行 `ask`，Codex 只认 `deny`，Pi/OMP 非交互模式没有确认框；资源侧的权限才是最后一道门。

决定删除 workflow 的命令守卫：

- flow 的 hook 只保留阶段提示（`UserPromptSubmit` / `beforeSubmitPrompt`）和 Stop 证据检查。
- 命令权限由 harness 的原生 allow / ask / deny、沙箱和审批负责；OS、容器、云账号、分支保护、凭据作用域负责资源侧兜底。
- route / execute / land 保留一条自然语言规则：破坏性、不可逆、安全敏感或跨边界的动作先取得用户确认。这是判断规则，不是执行门。
- 不新增跨 harness 的权限配置层；各客户端的配置位置和示例写在 `docs/harness.md`。
- 项目级安装升级时移除 jstack 写过的 guard 接线，保留用户自己的 hooks；仓库配置里残留的 `must_stop` / `must_stop_enabled` 不再生效，`doctor` 提示删除，不替用户改。

## Consequences

- 工作流不再声称“命中的命令一定被拦下”。报告只能说 harness 实际执行了什么权限策略；Stop 注入标记也不能证明命令权限。
- 子代理不再有 guard 层面的状态保护；主会话必须亲自读结果、重新验证并记录凭据。真正的隔离要靠资源侧。
- 原门禁文档里命令解析、Cursor/Codex 降级、without-UI 拦下等段落随之删除。
- managed 导出保留 `must_stop` 字段以兼容消费方，但内容固定为停用说明，`actions` 为空。

取代 ADR-0004 中“可选的必须停清单”和“审批 hook 共用清单”的部分；注意力协议的其他部分不变。
