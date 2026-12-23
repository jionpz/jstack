# ADR-0020：团队仓零安装入口（`vendor-mode flow`）、约束闭环与规约候选模式

状态：部分修订（2026-12-22，回应 Issue #225；[ADR-0021](0021-self-contained-repo-and-personal-plugins.md) 移除 `--vendor-mode flow` 与 `conventions_mode` 配置键，保留“功能 PR 默认提议规约变更”与基线核验行为）

## 背景

在多人协作业务仓（多数协作者使用 Cursor 且未安装 `jstack`）的复盘中，默认 `--vendor-mode cas` 将全部 `.jstack/vendor/` 排除在 Git 外，导致冷克隆后 `.agents/skills/route` 断链；同时 `jstack` 主干前进后，冷克隆 `hydrate` 仅靠工作树现场构建会因树哈希不匹配而失败。另外，`flow:route` 缺少开工前核对项目约束与高风险分叉（权限、建表、新外部数据源、推翻已采纳 ADR）及仓内显式签核要求，而 `flow:archive` 直接向规约目录写文件也易诱发功能 PR 顺手改写规约。

## 决定

1. **新增 `--vendor-mode flow`（保持 `cas` 为默认）**：将极薄的 `.jstack/vendor/plugins/flow/`（约 52 KB）作为普通可写副本（`0644`/`0755`，不硬链至只读 CAS inode）提交进业务仓；上游 `pstack`/`spec` 与 `.claude-plugin/` 仍由 CAS `0444`/`0555` 硬链水合并经 `<git-common-dir>/info/exclude` 排除。配合 `--entry-mode minimal`，未装 `jstack` 的协作者克隆即可直读 `route`（及 `verify`/`archive`）。
2. **`hydrate` 支持从 `jstack` Git 历史还原与可执行指引**：当本地 CAS 未命中且当前工作树构建与 `lock.json` 不符时，按 `lock.jstack.commit`/`tag` 用 `git archive` 安全还原精确插件树并校验树哈希；`doctor` 对未水合或仅含 `plugins/flow` 的部分水合态返回包含可执行命令的提示。
3. **补齐约束读写闭环与高风险必停项（不引入新配置引擎）**：
   - 强化 `ROUTE_INSTRUCTIONS` 内置降级文案：无 `jstack` 时先读仓内 `AGENTS.md`/`CLAUDE.md` 与 `domain_docs`（约定、术语、ADR）并复用现成件。
   - `route` 开工先核对仓内约束与 `domain_docs`；第 4 条必停分叉显式补入写权限/认证范围、新建持久化模型/表或并行数据源、新外部数据源/服务、推翻已采纳 ADR，以及 `AGENTS.md`/`CLAUDE.md` 声明的先签核类别（命中则标 `needs-human` 并停在编码前）。
   - `verify` 明确 `"repo constraints"` 来源，将违反约定或已采纳 ADR 的验收标准或实现判为 `fail`/`blocked`，并固定 `Verdict: <pass|fail|blocked> | HEAD: <sha>` 输出行供可选远端 CI 审核任务消费。
4. **规约单文件 / 候选模式与配置校验**：`domain_docs.conventions` 支持目录或单文件；新增 `domain_docs.conventions_mode`（`write` | `propose` | `off`，默认 `write`），团队仓可设 `propose` 仅在 PR 说明中提议候选而不在功能 PR 内直改规约。`validate_repo_config` 与 `doctor` 补齐 `glossary`/`conventions`/`conventions_mode` 路径与越界校验（拒绝仓库根、`.git`/`.jstack` 及 `conventions` 误指为 `adr`/`glossary` 的父目录）。

## 明确不做

- 不新增 `fallback_instructions` 或必停类别 JSON 配置引擎（扩展规则直接写在业务仓 `AGENTS.md`/`CLAUDE.md`）。
- 不做客户端签发给 CI 核验的本地合并回执（强行合并必须由远端分支保护与外部审查约束，沿用 ADR-0007）。
- 不扩张 `capabilities` 管理 `.cursor/rules/*.mdc`（项目专有 rules 由业务仓直接提交维护，见 `docs/harness.md`）。

## 后果

- 团队仓可在 `cas`（极瘦锁）与 `flow`（零断链入口）间按需选择并可无损互转；`cas` 既有默认行为完全不变。
- `domain_docs` 误配会在 `jstack check` 与 `jstack doctor` 阶段即被拦截。
