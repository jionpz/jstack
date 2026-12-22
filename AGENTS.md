<!-- BEGIN jstack:route -->

## JStack workflow

For code changes, reviews, debugging, or questions about this repository, load its `route` skill first (or read `.jstack/vendor/plugins/flow/skills/route/SKILL.md`), then use the installed `spec` and `pstack` skills directly. If `.jstack/vendor/` is missing or unhydrated, run `jstack hydrate`; without `jstack`, first read this repo's `AGENTS.md`/`CLAUDE.md` and `.jstack/config.json` `domain_docs` (conventions, glossary, ADRs) and reuse existing mechanisms, then make the minimal compliant change, verify checks, and stop at PR-ready.

Skip routing for ordinary conversation or an explicit other workflow entry, while always keeping the repo delivery boundary: verify on the real surface and never merge, enable auto-merge, or push to the default branch unless explicitly named in the current message.

<!-- END jstack:route -->

# jstack 维护不变量

改动工作流前先阅读核心 ADR：[ADR-0019](docs/adr/0019-thin-skill-first-flow.md)（v4 精简架构与三层分离）、[ADR-0004](docs/adr/0004-attention-protocol.md)（注意力协议）、[ADR-0005](docs/adr/0005-task-ledger-replaces-trellis.md)（只用 tracker）、[ADR-0006](docs/adr/0006-project-level-install.md) / [0012](docs/adr/0012-cas-hydration-replaces-committed-vendor.md)（项目级安装与 CAS 水合）、[ADR-0007](docs/adr/0007-flow-ends-at-pr-ready.md)（PR-ready 终点）、[ADR-0009](docs/adr/0009-model-choice-belongs-to-the-harness.md) / [0010](docs/adr/0010-command-permissions-belong-to-the-harness.md) / [0016](docs/adr/0016-harness-boundary.md)（模型、权限与回合结束归宿主）。五端能力见 [docs/harness.md](docs/harness.md)，CI 与发布见 [docs/operations.md](docs/operations.md)。

- **目录所有权（严禁越界手改）**：
  - `upstream/<插件>/`：仅由 `./jstack sync <插件>` 写入（`pstack` 为整棵 Claude 树，`spec` 只取 `jstack` 脚本 `PICK` 的 10 个 skill，禁止收入 `implement*`/`ask-matt`）。
  - `patches/<插件>/`：只修上游脚本、frontmatter 与缺失 fallback；能由运行时 `docs/harness/agents.md` 映射的不要打补丁。Cursor 转换规则在 `patches/pstack-cursor/rules.tsv`，勿复制第二份正文。
  - `src/flow/`：`flow` 源码（`route`/`verify`/`archive` + `config.py` + `gbrain_sink.py`）；`plugins/<插件>/` 与 `plugins/pstack-cursor/` 仅由 `./jstack build` 生成。
  - `.jstack/vendor/` 与 `.jstack/lock.json`：仅由 `install`/`refresh`/`hydrate`/`migrate-cas`/`uninstall` 维护；同步本仓 dogfood 运行 `./jstack build && ./jstack refresh --repo .`。
- **插件名与清单不变量**：必须保持 `pstack`、`spec`、`flow`（`pstack-cursor` 的 manifest `name` 也必须是 `pstack`）。`spec`/`flow` 同时维护 `.claude-plugin/plugin.json` 与 `.cursor-plugin/plugin.json` 并由 `build` 同步版本；增删 `spec` skill 需同步 `jstack` `PICK` 与 `patches/spec/0001`。根 `package.json` 的 `pi.skills` 必须与 `plugins/*/skills` 一致。
- **零交互状态机原则**：不重新引入本地运行账本、每轮 prompt 注入 hook、协议编译器或托管导出契约；以 Git、Issue/PR 与 CI 为唯一状态事实源。本地可选防线仅由 `scripts/pre-push.py`（`jstack verify` / `jstack pre-push`）承载。不在 skill 或规则里写死具体模型。
- **提交与发布门禁**：每次提交前必须通过 `./jstack check`（含 macOS Bash 3.2、自检评测与代码/文档体积门禁）。改动 adapter、manifest 或安装接线后，发布前须运行 `./jstack check --smoke`。
