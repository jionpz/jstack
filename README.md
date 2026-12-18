# JStack

> **让 AI 不止于写代码，而是把工程任务推进到有证据、可审查的交付状态。**

[![CI](https://github.com/jionpz/jstack/actions/workflows/check.yml/badge.svg)](https://github.com/jionpz/jstack/actions/workflows/check.yml)

JStack 将不同来源的插件、技能和工作流组合起来，服务个人日常任务和项目开发，支持 Claude Code、Pi、OMP、Cursor 和 Codex。开发时，flow 按任务规模选择阶段和工具，记录进度和验收结果。宿主负责权限、审批和回合结束。中途结束对话后，可以继续上次的任务。远程仓库默认交付到 CI 通过的 **PR-ready**，由用户决定合并。

[工作流设计](docs/adr/0002-flow-is-the-product.md) · [宿主职责与消融实验](docs/adr/0016-harness-boundary.md) · [最小入口基线复盘](docs/adr/0017-minimal-interactive-baseline.md) · [交付边界](docs/adr/0007-flow-ends-at-pr-ready.md)

## 按需使用专业技能

改一行配置可以直接修改、验证。遇到跨模块变更时，先复用现有规格和任务，再请 Matt 协助补齐拆分。需要追查影响范围时可选 PStack，项目有对应技能时优先用项目技能。详见 [按需编排与消融评测](docs/adr/0018-skill-guided-flow.md)。

项目安装后可以只查看一个技能的指引。以下命令均在项目根目录执行。

```bash
.agents/skills/route/locate.sh --guide local --harness codex
.agents/skills/route/locate.sh --guide spec:to-tickets
.agents/skills/route/locate.sh --guide pstack:blast-radius
```

## 快速开始

### 方式一：安装到 Claude Code 插件市场（个人）

```bash
claude plugin marketplace add jionpz/jstack
claude plugin install pstack@jstack
claude plugin install spec@jstack
claude plugin install flow@jstack
```

更新运行 `claude plugin marketplace update jstack` 与对应 `claude plugin update`。新开会话或执行 `/reload-plugins` 后使用 `/flow:route <任务描述>`（若需用 `spec` 生成需求/任务单，先在该仓库运行 `/spec:setup-matt-pocock-skills`）。

### 方式二：安装到项目仓库（推荐团队使用）

```bash
git clone https://github.com/jionpz/jstack.git
cd jstack
./jstack install --all --scope project --repo /absolute/path/to/your-project
./jstack doctor --repo /absolute/path/to/your-project
```

- **OpenCode 2**：仅给它安装时用 `./jstack install --scope project --harnesses opencode --repo <path>`。在该项目的 OpenCode 会话中调用 `route` skill；它与其他宿主共享阶段表。此接线不注册原生子代理或插件，不变更宿主权限，也不表示完成了独立审查。
- **个人项目安装**：在不共享工作树的独立 Git 克隆中，可加 `--local-only`（仅 CAS）。只为本次安装新增的管理入口写入本地排除，不改 `.gitignore` 或 Git 索引；已跟踪的 `AGENTS.md` 保持原样，可手动调用本地 route 技能。遇到其他已跟踪入口时拒绝安装，不会覆盖团队配置。
- **瘦锁与只读水合（默认 `--vendor-mode cas`）**：仅提交 `.jstack/lock.json` 和原生入口，`.jstack/vendor/` 经 `<git-common-dir>/info/exclude` 排除跟踪并从 `~/.cache/jstack/cas/` 以 `0444`/`0555` 硬链水合；协作者 `git clone` 后运行 `./jstack hydrate`。离线仓可传 `--vendor-mode committed`，旧仓可用 `./jstack migrate-cas` 迁移。
- **最小入口（默认 `--entry-mode minimal`）**：仅链接 `route`，压低常驻上下文；需暴露全部 9 个入口时传 `--entry-mode full`。
- **升级与清退**：运行 `./jstack refresh --repo <path> ...` 刷新已有接线；预览清理运行 `./jstack uninstall --scope project --repo <path> --dry-run`。请勿对同一工具同时启用用户级和项目级 JStack。可选 `gbrain` 记忆配置见 [`docs/agents/jstack-config.md`](docs/agents/jstack-config.md#接入-gbrain-项目记忆)。

## 从 CLI 查询运行和处理审查发现

在任务工作树中运行下列命令。`jstack` 指上面克隆的 CLI，可用它的绝对路径调用。

```bash
jstack call run.status          # 当前会话的阶段、门禁、已记录的 PR URL 和提交 SHA
jstack call run.list            # 没有会话 ID 时，从本工作树的活动运行中选择 run_id
jstack schema                   # 列出操作及其读写属性
jstack schema review.resolve    # 查看输入、输出的 JSON Schema 和调用示例
```

要查询指定运行，把 `run.list` 返回的 ID 传给 `jstack call run.status '{"run_id":"<run_id>"}'`。查询成功时读取 `data.gate` 和 `data.blockers` 判断还缺什么。`data.delivery` 是交付时的本地记录，远端 CI 状态单独标为 `unobserved`。

有未处置的审查发现时，`next_actions` 给出 `operation`、已填好的 `arguments` 和待填字段 `requires`。核实该发现后，在参数中补上 `outcome`（`fixed` 或 `dismissed`）和具体 `reason`，保存为 `resolution.json`，运行 `jstack call review.resolve - < resolution.json`。相同处置可安全重试，冲突返回 `RESOLUTION_CONFLICT`。按返回的 `run.status` 动作复查；修复改动了工作树时，还需重新审查并记录结论。

`schema` 和 `call` 在标准输出返回一个版本化 JSON 对象。退出码 0 表示调用成功（包括查到门禁被阻塞），1 表示运行状态或读写失败，2 表示调用参数或上下文不足。错误中的 `schema_argv` 指向参数说明。也可用 `jstack runs --format agent-v1` 或 `jstack run --run <run_id> status --format agent-v1` 取得相同结果。

## 工作流与五端支持

```text
你的任务 ─→ route 选择规模 ─┬─ Question（只读调查）─→ 证据检索与引用回答（不改代码）
                           └─ XS / S / M / L / XL ─→ [澄清/规划] ─→ 实现 ─→ 验证(tree receipt) ─→ [审查] ─→ PR-ready ─→ 归档
```

- **阶段定义与单跳协议**：真源表在 [`src/flow/skills/route/stages.md`](src/flow/skills/route/stages.md)；`./jstack build` 编译为 5 份自包含快路径协议 `plugins/flow/protocols/*.md`（每份 `≤ 900` Tokens），`Question`/`XS` 可单跳直通、`S`/`M`/`L` 优先独立验证，缺少委派工具时直接验收并注明方式，同时保留 `stages.md` 与 `tool-policy.json` 兼容 Keel（[`docs/managed.md`](docs/managed.md)）。
- **三插件分工**：**flow**（自研阶段控制、门禁、`execute`/`verify`/`review`/`land`/`archive`）、**spec**（`mattpocock/skills` 澄清/建模/拆票）、**pstack**（`poteto-mode` 复杂多任务编排）。
- **账本与续跑**：运行状态与回执落在用户状态目录，可用 `./jstack runs`、收尾重试 `./jstack report <run-id>` 及跨会话 `stage.sh resume`；工作区改动经单轨 `tree receipt` 绑定验证，可选安装 Git `pre-push` 检查。

| 工具 | 用户级安装 / 项目入口 | 任务调用 | 模型、权限与门禁边界 |
|---|---|---|---|
| **Claude Code** | `claude plugin` / `.claude/skills` + `.claude/settings.json` | `/flow:route`（项目 `/route`） | [五端能力矩阵](docs/harness.md) |
| **Pi** | `./jstack install-pi` / `.agents/skills` + `.pi/extensions/` | `/skill:route` | 支持 `--with-pi-recommended` |
| **OMP** | OMP marketplace / `.agents/skills` + `.omp/extensions/` | `/skill:route` | 尽力而为；需扩展文件生效 |
| **Cursor** | `./jstack install-cursor` / `.agents/skills` + `.cursor/hooks.json` | `/route` | 尽力而为；原生阶段提示 |
| **Codex** | `codex` marketplace / `.agents/skills` + `.codex/agents/*.toml` | `$flow:route` / `/skills` | 尽力而为；需信任 `.codex/hooks.json` |

## 开发、验收与文档导航

```bash
./jstack build                 # 从 upstream/ + patches/ + src/flow 构建 plugins/ 与 pstack-cursor
./jstack check                 # 离线 CI：构建产物、体积预算、全量单测与 eval --selftest
./jstack doctor --repo <dir>   # 核对项目 lock、CAS 水合、ADR 水位与本地可解析源提交（--updates 联网查新版）
./jstack check --smoke         # 真机 headless 验收（需模型与网络；要求 Claude Code 与 Pi 通过）
```

- **文档**：[现行架构](docs/architecture.md) · [Harness 手册（门禁/模型/权限/工具）](docs/harness.md) · [运维、CI、Smoke 与发布](docs/operations.md) · [配置字段表与 gbrain](docs/agents/jstack-config.md) · [Keel 托管协议](docs/managed.md) · [ADR 决策索引](docs/adr/) · [词表](GLOSSARY.md)
- **源码与致谢**：自有源码在 [`src/flow/`](src/flow/)；`pstack`（Lauren Tan，`plugins/pstack/LICENSE`）与 `spec`（Matt Pocock，`plugins/spec/LICENSE`）以上游锁定提交加本地补丁维护，部分补丁借鉴 [backnotprop/pstack](https://github.com/backnotprop/pstack)。
