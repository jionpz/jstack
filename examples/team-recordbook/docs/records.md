# 记录模块说明

- **模块负责人**：`@records-owners`
- **权威写权限**：[../src/records/policy.js](../src/records/policy.js) 中的 `RecordPolicy.canEdit(actor, record)` 与 `assertCanEdit(actor, record)`。仅记录所有者可修改或冻结自己的记录；已登录（携带 `--as <user>`）本身不授予修改他人记录的权限。
- **权威统计口径**：[../src/records/summary.js](../src/records/summary.js) 中的 `RecordSummary.summarize(records)`。历史故障中页面曾直接用 `records.length` 统计可编辑量，遗漏了 `frozen: true` 的冻结记录；因此所有统计必须复用 `summarize`，不得在 CLI 或界面重算。
- **现行决策**：[adr/0012-record-access.md](adr/0012-record-access.md)
- **反例测试**：[../test/records/policy-and-summary.test.js](../test/records/policy-and-summary.test.js)
