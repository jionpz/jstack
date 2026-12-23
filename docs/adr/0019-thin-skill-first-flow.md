# ADR-0019：以原生精选技能为核，移除交互式状态机、协议编译与托管导出

状态：部分修订（2026-12-19 v4.0.0；[ADR-0021](0021-self-contained-repo-and-personal-plugins.md) 保留去除状态机的核心决定，但移除默认精选入口投影、CAS 水合与本地 `pre-push` / `jstack verify` 回执）

## 背景

`v3.1.0` 仍保留两套高复杂度基础设施：

1. **交互式重状态机覆盖了上游工程方法**：`flow:execute` / `flow:review` / `flow:land` 默认取代了 `pstack` 的排错、重构、设计、审查剧本；`--entry-mode minimal` 隐藏了 70 个上游技能，协议编译器将方法压缩为十余词简报并禁止跳转，又被迫新增 `locate.sh --guide` 手动分页器。同时 `v3.0.0`（[ADR-0016](0016-harness-boundary.md)）已将权限和回合结束交还宿主，失去强制力的 `stage.sh` 账本、`hooks.py` 每轮注入、`--rebind-worktree`、`review_basis()` 与同用户 HMAC 签验沦为高维护成本的记账税。
2. **Keel 托管导出与交互式工作流强耦合**：不再需要维护 Keel 托管协议（`managed-export` 1.0/2.0、`tools export`、`src/managed/` 与 `tool-policy.json`）。

## 决定

1. **三层彻底分离（方法、状态、门禁）**：
   - **方法归还上游精选技能**：项目级安装默认（`--entry-mode full`）直接向五端宿主原生暴露精选的高信噪比技能集：`flow`（`route`、`verify`、`archive`）、`spec`（`grill-with-docs`、`grilling`、`domain-modeling`、`to-spec`、`to-tickets`、`wayfinder`、`handoff`、`setup-matt-pocock-skills`）与 `pstack`（`poteto-mode`、`interrogate`、`tdd`、`blast-radius`、`why`、`how`、`figure-it-out`），由宿主原生按需加载；保留 `--entry-mode minimal` 仅链接 `route`。
   - **薄 `route` 只定分流与 5 条不可违背红线**：按需点调 `spec` / `pstack` 原生剧本；S/M/L 与越界改动独立上下文盲测验真；验证连续失败 2 次强制停手查根因；以 Git / Issue / PR / CI 为唯一状态源并止步于绿灯 **PR-ready**（显式覆盖 `pstack` 的自动 merge）；遵循注意力协议与一屏手机收尾摘要。
   - **移除冗余状态机、编译层与托管契约**：删除 `flow:execute` / `flow:review` / `flow:land`、`stage.sh` / `run_ledger.py` / `gate.py` / `recheck.py` / `report.py` / `stage_table.py` / `stages.md` / `commands.txt` / `reference.md`、`compile-protocols.py`、`hooks/`、`extensions/`、`jstack call|schema|runs|contract|managed-export|tools`、`src/managed/` 与 `docs/managed.md`。
2. **保留轻量可选 `pre-push` 防线**：以单文件 `scripts/pre-push.py` 提供 `jstack verify` 与 `jstack pre-push install|uninstall|status`，基于只读临时 Git 索引计算内容树哈希并签发纯 JSON 本地回执（移除仓外契约锁与同用户 HMAC 签验）。
3. **保留五端分布与 Cursor 转换**：保持 `claude-code`、`pi`、`omp`、`cursor`、`codex` 五端安装、CAS 只读水合、`pstack-cursor` 规则转换与 `doctor`；旧项目执行 `./jstack refresh` 自动无损清理历史 `prompt.sh` / `jstack-flow-gates.ts` 接线。

## 替代与沿用

- **替代**：[ADR-0002](0002-flow-is-the-product.md)（阶段表状态机）、[ADR-0008](0008-managed-workflow-boundary.md) / [ADR-0015](0015-autonomous-managed-contract.md)（Keel 托管导出）、[ADR-0011](0011-compiled-fast-paths-and-entry-slimming.md)（编译单跳协议与默认 minimal）、[ADR-0013](0013-out-of-tree-contract-lock-and-tree-receipt-gate.md)（仓外契约锁与 HMAC）、[ADR-0014](0014-composable-providers-and-managed-capabilities.md)（阶段表 provider 组合）、[ADR-0018](0018-skill-guided-flow.md)（`--guide` 分页器）。
- **沿用**：[ADR-0001](0001-multi-harness-support.md)（五端原生分发）、[ADR-0004](0004-attention-protocol.md)（注意力协议）、[ADR-0005](0005-task-ledger-replaces-trellis.md)（只用 tracker）、[ADR-0006](0006-project-level-install.md) / [0012](0012-cas-hydration-replaces-committed-vendor.md)（项目级安装与 CAS 水合）、[ADR-0007](0007-flow-ends-at-pr-ready.md)（PR-ready 终点）、[ADR-0009](0009-model-choice-belongs-to-the-harness.md) / [0010](0010-command-permissions-belong-to-the-harness.md) / [0016](0016-harness-boundary.md)（模型、权限与回合结束归宿主）。
