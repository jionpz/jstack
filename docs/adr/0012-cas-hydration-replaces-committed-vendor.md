# ADR-0012：CAS 全局缓存水合替代业务仓库提交 vendor tree

状态：已被 [ADR-0021](0021-self-contained-repo-and-personal-plugins.md) 取代（v5 移除 `.jstack/vendor/`、全局 CAS、`hydrate` 与 `migrate-cas`；原采纳记录：2026-12-03，修订 ADR-0006 第 2 节，关联 Spec #164、Ticket #169）

## 背景

`ADR-0006` 将项目级安装定为一等公民，采用将完整 `.jstack/vendor/` 提交至业务仓库的方案，使新克隆仓库无需预装用户级插件即可直接运行。然而随着工作流迭代加快，每次升级 `jstack` 都会在业务仓库产生数十个上游与胶水文件的全量 diff，严重干扰业务 PR 的代码评审；同时业务仓库直接保存可写副本也增加了运行期被意外改动的风险。

另一方面，实测表明（`ADR-0006` F5/F9 及 Git worktree 实践），纯跨仓库符号链接存在两类真机陷阱：部分受限沙箱与 Cursor 本地插件加载器拒绝读取越出根目录的软链；云端无状态容器或未执行同步的新克隆环境会因缓存缺失而遭遇悬空软链瘫痪。

## 决定

修订 `ADR-0006` 第 2 节，将项目级安装的默认模式升级为 **CAS 瘦锁水合（`--vendor-mode cas`）**：

1. **业务仓库仅提交瘦锁与入口配置**：默认安装只将 `.jstack/lock.json`（含 `vendor_mode: "cas"`、`entry_mode` 与树内容摘要）以及各 harness 所需的最小入口配置（如 `AGENTS.md` 受管块、`.claude/`、`.cursor/`、`.codex/` 入口）纳入 Git 跟踪；`.jstack/vendor/` 不再提交进业务仓库历史。
2. **用户级内容寻址存储（`CAS store`）**：不可变插件树按内容摘要存储在 `~/.cache/jstack/cas/<tree-sha256>/`。
3. **只读本地水合（`hydration`）与 Worktree 兼容**：`jstack hydrate` 将目标插件树以只读权限（`0444`）优先通过硬链接（跨文件系统时回退只读拷贝）水合至项目本地 `.jstack/vendor/`，保持原有物理路径布局以完全兼容 Cursor、Git worktree 与 `locate.sh`；忽略规则通过 `git rev-parse --git-common-dir` 定位共享 `info/exclude` 写入，不污染业务仓库的 `.gitignore`。
4. **冷克隆自愈与离线保留**：`AGENTS.md` 与 `.claude/rules/jstack-route.md` 的受管引导块内嵌 1 行冷克隆自愈指令（缺失 `.jstack/vendor/` 时先运行 `jstack hydrate`，若本机未安装 `jstack` 则退回最小内联底线流程）。离线或气隙仓库仍可通过 `--vendor-mode committed` 保留完整入库模式。

## 后果

- 业务仓库升级工作流时，PR diff 仅包含 `.jstack/lock.json` 的版本与摘要变更，彻底消除 vendor 刷屏。
- 既保留了 `.jstack/vendor/` 物理路径对 Cursor 和受限沙箱的兼容性，又通过 `0444` 只读属性从文件系统层防止 Agent 在执行期篡改工作流协议文件。
- 已按 `ADR-0006` 提交过 `.jstack/vendor/` 的旧仓库可通过 `jstack migrate-cas` 无损迁移至 CAS 模式，且不强制既有仓库立即迁移。
