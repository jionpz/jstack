# ADR-0015：支持 Keel 自主工作轮次的最小 managed 契约（协议 2.0）

状态：已采纳（2026-12-09，关联 Issue #187、Keel #428）

## 背景

`managed-export` 协议 `1.0`（[ADR-0008](0008-managed-workflow-boundary.md)）将阶段表的 `execute → verify → review → land` 作为硬性逐阶段游标导出，且 `--completion-target` 仅接受 `branch_ready` / `pr_ready`。Keel 运行时若为每步内部动作强制启动独立会话和路线规划，会显著拉高延迟、失败面与注意力消耗；但若单边绕过包摘要校验，又会破坏 `stages.md` 单一事实源与独立验收底线。

## 决定

1. **保持 `1.0` 默认不变，显式协商 `2.0`**：`./jstack managed-export` 缺省继续导出 `protocol_version="1.0"`，既有内容与摘要零变化；显式传入 `--protocol-version 2.0`（仅限 `--route` 与 `--ticket-id`）才导出自治包，未知协议版本或不支持组合立即非零退出并输出诊断，不静默回退。
2. **分离可组合工作能力与独立验收义务**：`2.0` 仍从 `src/flow/skills/route/stages.md` 与 `tool-policy.json` 派生 `stage_templates` / `stages`、`sources` 与 `content_digest`，新增 `execution_model="autonomous_cycle"`、route 包 `direct_single_ticket_sizes=["XS","S"]`（允许简单任务免独立 planner 以单逻辑节点建图归档）及结构化 `obligations`：
   - `author_turn`：`execute`（`developer`）可在单轮内自主组合调查、实现、自测与纠错，以作用域内干净提交结算（`receipt_policy="optional_on_clean_commit"`）；
   - `independent_gates`：`verify` 与 `review` 均要求 `after=["execute"]`、`fresh_context=true`、`author_self_report_excluded=true` 且工具 profile 严禁包含 `edit`/`write` 权限（允许二者并行核验，且 `verify` 允许项目级确定性检查契约）；
   - `delivery_settlement`：`land` 在 `verify`、`review` 通过后由 Keel Control 确定性合成结算（`mode="deterministic_control"`）。
3. **补齐三类完成目标边界**：`--route` 与 `--ticket-id` 统一接受 `branch_ready | pr_ready | merged`（默认仍分别为 `pr_ready` 与 `branch_ready`）；推送、开 PR 与合并权限完全由 Keel 项目级 `DelegationPolicy` 与受控网关执行，jstack 包绝不授予外部写权限。

## 后果

- 交互式 `route` 与既有 `1.0` 固定包 100% 兼容，不新增第二张阶段表或通用 DSL。
- Keel 可按 `2.0` 契约合法消除简单票独立 planner 与 `land` LLM 会话、并行执行独立 `verify`/`review`，同时拒绝篡改摘要、缺门禁或以作者自报替代独立验收。
