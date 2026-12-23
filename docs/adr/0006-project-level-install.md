# 项目级接入与两级配置：仓库自带安装，配置按作用域分层

> 状态：已被 [ADR-0021](0021-self-contained-repo-and-personal-plugins.md) 取代（v5 移除项目级安装器、`.jstack/lock.json`、`.jstack/config.json` 与两级配置；仅保留为历史记录）。

为了消除各客户端入口、版本和门禁能力不对等的问题，jstack 曾把项目级安装设为团队接入的一等公民，并把配置严格分为用户级与仓库级两层（原字段表与校验位于已删除的 `docs/agents/jstack-config.md`）。

## 核心决策

1. **项目级是一等公民**：一条 `./jstack install --all --scope project [--repo <path>]` 为 Claude Code、Pi、OMP、Cursor 和 Codex 生成原生项目投影；`--harnesses` 支持增量追加，`./jstack refresh --repo <path>` 沿用 lock 升级。卸载通过 `./jstack uninstall --scope project` 按 lock 归属摘要安全清退并保留用户自有文件。
2. **目录布局、最小入口与 CAS 水合（已由 ADR-0011 / ADR-0012 演进）**：
   - `.jstack/vendor/plugins/{pstack,spec,flow}` 保持完整插件树，避免平铺丢失相对链接与 adapter。
   - **默认最小入口（[ADR-0011](0011-compiled-fast-paths-and-entry-slimming.md)）**：默认 `--entry-mode minimal` 只在 `.claude/skills` 或 `.agents/skills` 软链 `route`；传 `--entry-mode full` 时才挂载全部 9 个入口 skill。`Claude` 启动提示写 `.claude/rules/jstack-route.md`，其余四端写入根 `AGENTS.md` 受管块（Codex 存在非空 `AGENTS.override.md` 时提示回退路径）。
   - **默认瘦锁与 CAS 水合（[ADR-0012](0012-cas-hydration-replaces-committed-vendor.md)）**：默认 `--vendor-mode cas` 只提交 `.jstack/lock.json` 与原生入口，`.jstack/vendor/` 通过 `<git-common-dir>/info/exclude` 排除并用全局 CAS `0444`/`0555` 硬链水合（冷克隆运行 `./jstack hydrate`，离线仓传 `--vendor-mode committed`，旧仓用 `./jstack migrate-cas` 迁移）。
3. **v2 安装锁与可核查性**：`.jstack/lock.json` 记录来源提交、vendor 树哈希与完整性指纹、`entry_mode`/`vendor_mode` 及 `managed` 条目摘要；`./jstack doctor` 核对漂移、`info/exclude`、只读权限与原生接线，`--updates` 按发布 tag 联网比对升级。
4. **两级配置，唯一覆盖**：
   - **用户级（`~/.jstack/config.json`）**：跨仓库不变项（如 `memory.gbrain`）。模型与预算已交回 harness（[ADR-0009](0009-model-choice-belongs-to-the-harness.md)），仓内出现 `models` / `api_key` 等禁用键视为报错。
   - **仓库级（`<repo>/.jstack/config.json`）**：`tracker`、`domain_docs`、`stages_file`（整表替换，必须含 `execute`）、`verify.{command,timeout_s}`、`memory.gbrain`。
5. **不重建安装器、门禁透明降级**：全部底层复用各端原生机制（Hook 事件差异、权限分层与降级明细见 [`docs/harness.md`](../harness.md)）。
