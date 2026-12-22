# JStack

> **把 `spec` 的清晰拆解、`pstack` 的严谨工程方法，以及独立验收与 PR-ready 交付边界干净地装进五端 AI 宿主——零本地状态机、零每轮记账税。**

[![CI](https://github.com/jionpz/jstack/actions/workflows/check.yml/badge.svg)](https://github.com/jionpz/jstack/actions/workflows/check.yml)

JStack 将 `pstack`、`spec` 与极薄的 `flow` 组合成面向 **Claude Code、Pi、OMP、Cursor、Codex** 的统一工程技能分发层：

- **方法归还原生上游技能**：需求澄清与拆票直接用 `spec`（`grill-with-docs`、`to-spec`、`to-tickets`、`wayfinder`、`handoff`），排错、重构、设计、影响面分析与对抗审查直接用 `pstack`（`poteto-mode`、`interrogate`、`tdd`、`blast-radius`、`why`、`how`、`figure-it-out`）。
- **零状态机，以 Git / Issue / PR / CI 为唯一事实源**：移除本地运行账本、每轮 prompt hook 与协议编译压缩；模型选择、权限审批与回合结束完全归宿主（[ADR-0019](docs/adr/0019-thin-skill-first-flow.md)）。
- **守住 5 条核心交付底线**：独立上下文盲测验真（`flow:verify`）、连续失败 2 次强制停手查根因、止步于绿灯 CI 的 **PR-ready**（显式覆盖自动 merge，合并由人点名）、注意力协议与一屏摘要、两段式归档（`flow:archive`）。

[v4 架构决策](docs/adr/0019-thin-skill-first-flow.md) · [现行架构](docs/architecture.md) · [五端映射](docs/harness.md) · [交付边界](docs/adr/0007-flow-ends-at-pr-ready.md) · [运维与评测](docs/operations.md)

## 快速开始

### 方式一：安装到项目仓库（推荐团队使用）

```bash
git clone https://github.com/jionpz/jstack.git
cd jstack
./jstack install --all --scope project --repo /absolute/path/to/your-project
./jstack doctor --repo /absolute/path/to/your-project
```

- **默认原生精选入口（`--entry-mode full`）**：在 `.agents/skills/` 与 `.claude/skills/` 直接链接 **18 个精选高信噪比技能**（`flow` 3 个、`pstack` 7 个、`spec` 8 个），由宿主原生按需加载；仅链接 `route` 时传 `--entry-mode minimal`。
- **OpenCode 2**：仅给它安装时用 `./jstack install --scope project --harnesses opencode --repo <path>`，复用 `.agents/skills/` 与 `AGENTS.md` 原生技能入口；不注册子代理或插件，不变更宿主权限，也不代表已完成独立验收。
- **个人项目安装（`--local-only`）**：在无其他 worktree 的独立 Git 克隆中可加 `--local-only`（仅 CAS）。只为本次新增入口写入 `.git/info/exclude`，不改 `.gitignore` 或 Git 索引；已跟踪的 `AGENTS.md` 保持原样，遇到其他已跟踪入口则拒绝覆盖。
- **瘦锁与团队入口模式（默认 `--vendor-mode cas`）**：默认仅提交 `.jstack/lock.json` 和项目入口，`.jstack/vendor/` 经 `<git-common-dir>/info/exclude` 排除跟踪并从 `~/.cache/jstack/cas/` 以 `0444`/`0555` 硬链水合；协作者克隆业务仓后运行 `/path/to/jstack/jstack hydrate --repo .`（`hydrate` 支持按 `lock.json` 的提交/标签从 Git 历史还原精确树）。**团队免安装入口**可选 `--vendor-mode flow`（推荐搭配 `--entry-mode minimal`）：仅将极薄的 `.jstack/vendor/plugins/flow/`（约 52 KB）入库，未装 `jstack` 的协作者克隆即可直接读取 `route`/`verify`/`archive`，上游 `pstack`/`spec` 仍走 CAS 水合（[ADR-0020](docs/adr/0020-team-repo-flow-and-constraint-loop.md)）。离线仓可传 `--vendor-mode committed`，旧仓可用 `./jstack migrate-cas` 迁移。
- **升级与清退**：运行 `./jstack refresh --repo <path>` 刷新已有接线（自动无损清理旧版 hook/扩展残留）；预览清理运行 `./jstack uninstall --scope project --repo <path> --dry-run`。请勿对同一宿主同时启用用户级和项目级 JStack。可选 `gbrain` 记忆配置见 [`docs/agents/jstack-config.md`](docs/agents/jstack-config.md#接入-gbrain-项目记忆)。

### 方式二：安装到用户级（个人跨仓库）

```bash
# Claude Code 插件市场
claude plugin marketplace add jionpz/jstack
claude plugin install pstack@jstack
claude plugin install spec@jstack
claude plugin install flow@jstack

# 或一键安装已探测到的本机宿主（Claude Code / Pi / OMP / Cursor / Codex）
./jstack install --all --scope user
```

## 可选本地验证与 `pre-push` 防线

如仓库在 `.jstack/config.json` 配置了 `verify.command`（配置字段见 [docs/agents/jstack-config.md](docs/agents/jstack-config.md)），可按需启用基于只读 Git 内容树哈希的本地验证回执与 `pre-push` 钩子：

```bash
./jstack verify --repo /path/to/repo              # 运行 verify.command（可追加 -- <extra_cmd>）并签发工作树回执
./jstack pre-push install --repo /path/to/repo    # 安装可与用户钩子共存的 pre-push 核验
./jstack pre-push status --repo /path/to/repo
./jstack pre-push uninstall --repo /path/to/repo
```

## 常用维护命令

```bash
./jstack sync [pstack|spec]          # 拉取上游并原子校验补丁与 Cursor 转换
./jstack build                       # 构建 plugins/{pstack,spec,flow,pstack-cursor}
./jstack check [--smoke]             # 静态一致性、预算、单测、Bash 3.2、插件校验与 eval selftest
./jstack eval --harness pi --provider <P> --model <M> --group all <task...>
```
