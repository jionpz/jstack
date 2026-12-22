# 记录簿（团队项目自足入口样例）

- 开发环境与常规检查见 [CONTRIBUTING.md](CONTRIBUTING.md)。提交前运行 `npm test` 和 `sh scripts/check-rule-changes.sh --base origin/main`。
- 修改记录或统计前先读 [docs/records.md](docs/records.md)。写权限统一调用 [src/records/policy.js](src/records/policy.js) 的 `RecordPolicy.canEdit` / `assertCanEdit`；统计数字统一调用 [src/records/summary.js](src/records/summary.js) 的 `RecordSummary.summarize`，禁止在界面或命令行另算一套口径。
- 权限与口径决策见 [docs/adr/0012-record-access.md](docs/adr/0012-record-access.md)。扩大可写人群、增加并行数据源或统计口径、变更持久化字段，或放宽检查/规约，**实现前**须在 Issue 标记 `needs-human` 并取得 `@records-owners` 确认。沿用既有规则的改动可直接推进。
- 涉及写入路径时必须运行 `node --test test/records/policy-and-summary.test.js`，证明有权者可写、已登录无权者被拒且原文件字节不变、空标题被拒且原文件字节不变，以及冻结记录不计入可编辑数。
- 功能 PR 默认只提议规约候选，按目标分支已接受规则验收；远端必需检查与 `CODEOWNERS` 未启用前，相关拦截仅靠人工评审执行（见 [CODEOWNERS](CODEOWNERS)）。合并由有权维护者决定。
