<!-- BEGIN jstack:route -->

## JStack workflow

For code changes, reviews, debugging, or questions about this repository, load its `route` skill first (or read `.jstack/vendor/plugins/flow/skills/route/SKILL.md`). If `.jstack/vendor/` is missing, run `jstack hydrate`; without `jstack`, reproduce/inspect tests, make the minimal change, verify checks, and stop at PR-ready.

Skip routing for ordinary conversation or an explicit other workflow entry.

<!-- END jstack:route -->

# jstack 维护不变量

改动工作流前先阅读核心 ADR：[ADR-0002](docs/adr/0002-flow-is-the-product.md)（阶段边界）、[ADR-0003](docs/adr/0003-two-tier-models.md)（`work`/`gate` 语义）、[ADR-0004](docs/adr/0004-attention-protocol.md)（未决需求）与 [ADR-0016](docs/adr/0016-harness-boundary.md)（权限、回合结束和交互验收以此为准）、[ADR-0005](docs/adr/0005-task-ledger-replaces-trellis.md)（只用 tracker）、[ADR-0006](docs/adr/0006-project-level-install.md) / [0011](docs/adr/0011-compiled-fast-paths-and-entry-slimming.md) / [0012](docs/adr/0012-cas-hydration-replaces-committed-vendor.md) / [0013](docs/adr/0013-out-of-tree-contract-lock-and-tree-receipt-gate.md) / [0014](docs/adr/0014-composable-providers-and-managed-capabilities.md) / [0015](docs/adr/0015-autonomous-managed-contract.md)。详细五端能力见 [docs/harness.md](docs/harness.md)，CI 与发布见 [docs/operations.md](docs/operations.md)。

- **目录所有权（严禁越界手改）**：
  - `upstream/<插件>/`：仅由 `./jstack sync <插件>` 写入（`pstack` 为整棵 Claude 树，`spec` 只取 `jstack` 脚本 `PICK` 的 10 个 skill，禁止收入 `implement*`/`ask-matt`）。
  - `patches/<插件>/`：只修上游脚本、frontmatter 与缺失 fallback；能由运行时 `docs/harness/agents.md` 映射的不要打补丁。Cursor 转换规则在 `patches/pstack-cursor/rules.tsv`，勿复制第二份正文。
  - `src/flow/`：`flow` 源码（`route`/`execute`/`verify`/`review`/`land`/`archive` + `hooks/` + `extensions/`）；`plugins/<插件>/` 与 `plugins/pstack-cursor/` 仅由 `./jstack build` 生成。
  - `.jstack/vendor/` 与 `.jstack/lock.json`：仅由 `install`/`refresh`/`hydrate`/`migrate-cas`/`uninstall` 维护；同步本仓 dogfood 运行 `./jstack build && ./jstack refresh --repo .`。
- **插件名与清单不变量**：必须保持 `pstack`、`spec`、`flow`（`pstack-cursor` 的 manifest `name` 也必须是 `pstack`）。`spec`/`flow` 同时维护 `.claude-plugin/plugin.json` 与 `.cursor-plugin/plugin.json` 并由 `build` 同步版本；增删 `spec` skill 需同步 `jstack` `PICK` 与 `patches/spec/0001`。根 `package.json` 的 `pi.skills` / `pi.extensions` 必须与 `plugins/*/skills`、`./plugins/flow/extensions/pi.ts` 一致。
- **阶段表、协议与导出**：所有阶段/提供者/profile 只写在 `src/flow/skills/route/stages.md` 与 `tool-policy.json`，`locate.sh` 在 7 种安装布局下核对所有提供者均可定位。`./jstack build` 运行 `scripts/compile-protocols.py` 编译 5 份 `plugins/flow/protocols/*.md`（`<= 900` Tokens，严禁二次跳转）。
- **门禁与模型规则**：`src/flow/hooks/{hooks.json,hooks.cursor.json}` 与 `extensions/{common,pi,omp}.ts` 只负责阶段提示和会话衔接。权限、审批与回合结束交给 harness；显式验证和证据核对见 ADR-0016。不在 skill 或规则里写死具体模型；`flow:verify` 缺独立模型映射不算 blocked，如实报告所用模型即可。
- **提交与发布门禁**：每次提交前必须通过 `./jstack check`（含 macOS Bash 3.2、自检评测与代码/文档体积门禁）。改动 adapter、manifest 或安装接线后，发布前须运行 `./jstack check --smoke`。
