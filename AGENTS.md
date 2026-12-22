# jstack 维护不变量

改动工作流或分发逻辑前先阅读核心 ADR：[ADR-0021](docs/adr/0021-self-contained-repo-and-personal-plugins.md)（v5 仓库自足与个人按需插件）、[ADR-0004](docs/adr/0004-attention-protocol.md)（注意力协议）、[ADR-0005](docs/adr/0005-task-ledger-replaces-trellis.md)（只用 tracker）、[ADR-0007](docs/adr/0007-flow-ends-at-pr-ready.md)（PR-ready 终点）、[ADR-0009](docs/adr/0009-model-choice-belongs-to-the-harness.md) / [0010](docs/adr/0010-command-permissions-belong-to-the-harness.md) / [0016](docs/adr/0016-harness-boundary.md)（模型、权限与回合结束归宿主）。历史 [ADR-0006](docs/adr/0006-project-level-install.md) / [0012](docs/adr/0012-cas-hydration-replaces-committed-vendor.md) 已被取代。五端能力见 [docs/harness.md](docs/harness.md)，架构见 [docs/architecture.md](docs/architecture.md)，CI 与发布见 [docs/operations.md](docs/operations.md)，接入样板见 [docs/onboarding.md](docs/onboarding.md)。

- **自足仓库入口（零 dogfood 安装锁）**：本仓不携带 `.jstack/`、跨目录技能软链或受管标记块。克隆后直接阅读本文件与相关模块文档，使用 `./jstack check` 运行离线门禁。
- **目录所有权（严禁越界手改）**：
  - `upstream/<插件>/`：仅由 `./jstack sync <插件>` 写入（`pstack` 为整棵 Claude 树，`spec` 只取 `jstack` 脚本 `PICK` 的 10 个 skill，禁止收入 `implement*`/`ask-matt`）。
  - `patches/<插件>/`：只修上游脚本、frontmatter 与缺失 fallback；能由运行时 `docs/harness/agents.md` 映射的不要打补丁。Cursor 转换规则在 `patches/pstack-cursor/rules.tsv`，勿复制第二份正文。
  - `src/flow/`：`flow` 源码（仅 `route`/`verify`/`archive` 三份独立 `SKILL.md` 与双端 manifest，无 `.py` 或运行时脚本）；`plugins/<插件>/`、`plugins/pstack-cursor/` 与 `plugins/release-manifest.json` 仅由 `./jstack build` 生成。
- **插件名与清单不变量**：必须保持 `pstack`、`spec`、`flow`（`pstack-cursor` 的 manifest `name` 也必须是 `pstack`）。`spec`/`flow` 同时维护 `.claude-plugin/plugin.json` 与 `.cursor-plugin/plugin.json` 并由 `build` 同步版本；增删 `spec` skill 需同步 `jstack` `PICK` 与 `patches/spec/0001`。根 `package.json` 的 `pi.skills` 必须与 `plugins/*/skills` 一致。`plugins/release-manifest.json` 记录各插件版本、上游提交、补丁 SHA-256 与构建树摘要。
- **CLI 与零交互状态机边界**：CLI 只提供个人插件 `install`/`uninstall`（`--harness`，默认仅装 `flow`）、只读双模 `doctor`（`--repo` | `--harness`）与维护命令（`sync`/`build`/`check`/`smoke`/`eval`/`release`）。不重新引入项目级安装、CAS/vendor/lock、`.jstack/config.json`、本地 `pre-push` 回执、运行账本或每轮 prompt hook；以 Git、Issue/PR 与 CI 为唯一事实源。不在 skill 或规则里写死具体模型。
- **提交与交付门禁**：每次提交前必须通过 `./jstack check`（含 macOS Bash 3.2、`doctor --repo`、离线发行清单、自检与重放评测及代码/文档体积门禁）。改动 adapter、manifest 或安装接线后，发布前须运行 `./jstack check --smoke`。自动工作止步于 `PR-ready`，除非当前消息明确点名，否则绝不合并、开启自动合并或直推默认分支。
