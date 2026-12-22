# ADR-0012：记录写权限与统计口径归属

状态：已采纳

## 背景

团队历史 PR 复盘显示，仅凭登录态放行写操作会导致越权修改他人记录；在调用方自行用数组长度统计可编辑数会遗漏冻结记录；功能 PR 顺手修改规约或弱化测试会使问题逃过评审。

## 决定

1. **资源所有者写权限**：所有针对已有记录的写入操作必须通过 [../../src/records/policy.js](../../src/records/policy.js) 的 `RecordPolicy.canEdit` / `assertCanEdit` 校验 `record.owner === actor.id`，且未冻结记录才允许修改内容。
2. **单一统计来源**：可编辑数、冻结数与总数统一来自 [../../src/records/summary.js](../../src/records/summary.js) 的 `RecordSummary.summarize(records)`。
3. **规约变更独立于功能候选**：扩大可写人群、增加并行口径、修改持久化结构或放宽检查，须先在 Issue 标记 `needs-human` 由 `@records-owners` 确认；验收始终以目标分支已接受规则为基线。
