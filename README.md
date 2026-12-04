# JStack

> **让 AI 不止于写代码，而是把工程任务推进到有证据、可审查的交付状态。**

[![CI](https://github.com/jionpz/jstack/actions/workflows/check.yml/badge.svg)](https://github.com/jionpz/jstack/actions/workflows/check.yml)

JStack 是一套面向 AI 编程工具的软件工程工作流。你只需要说明要解决的问题，它就会根据任务规模和风险，组织必要的澄清、规划、实现、验证、审查与收尾步骤。

JStack 要减少的不只是重复操作，还有开发过程中反复确认「做完了吗？验证过了吗？」所消耗的注意力。**日常决定尽量由工作流处理，关键决定仍由你掌握；每项完成结论都应有可以检查的依据。**

JStack 支持 Claude Code、Pi、OMP、Cursor 和 Codex。不同运行环境的接入方式、门禁能力和信任机制有所区别，详见[兼容性说明](#支持的运行环境)。

## JStack 解决什么问题？

- **不知道该走哪套流程？** 用 `route` 作为统一入口。小修复直接进入执行与验证，复杂任务先澄清、拆解，再按依赖逐步推进。
- **AI 说完成了，却看不到验证依据？** 工作流要求记录真实的验证命令和结果；在门禁已正确加载并生效的环境中，还能阻止缺少验证证据的任务直接结束。
- **想减少打断，又不想失去控制？** 有证据支持、风险可控的决定优先采用合理默认值；涉及高风险、难以撤销或需要你授权的操作，仍交由你决定。

JStack 不把「自动合并所有代码」当作目标。对于有远程仓库的项目，它通常推进到 **PR-ready**：PR 已创建，相关验证与审查通过，且 CI 在经过验证的提交上通过。**是否合并，由你明确决定。**

## 快速开始

需要跨会话保留项目决策和教训时，安装 JStack 后再完成一次 [gbrain 记忆接入](#接入-gbrain-项目记忆)。

### 方式一：安装到 Claude Code

如果你已经安装 Claude Code，可以直接添加 JStack 的插件市场并安装三个插件：

```bash
claude plugin marketplace add jionpz/jstack
claude plugin install pstack@jstack
claude plugin install spec@jstack
claude plugin install flow@jstack
```

通过 Claude Code 插件市场安装的插件从本地缓存加载，桌面端也使用这份缓存。用以下命令刷新来自 GitHub 插件市场的副本。

```bash
claude plugin marketplace update jstack
claude plugin update pstack@jstack
claude plugin update spec@jstack
claude plugin update flow@jstack
```

如果市场指向本地 JStack checkout，修改构建输入后，运行 `./jstack build` 和 `./jstack install` 刷新缓存。

重新打开 Claude Code 会话，或执行 `/reload-plugins`。然后进入你想修改的代码仓库，试着提交一个任务：

```text
/flow:route 修复登录失败时提示信息不清晰的问题，并运行相关测试
```

也可以只要求调查，不修改任何代码：

```text
/flow:route 调查最近的 CI 为什么失败，给出证据和建议，不要修改代码
```

`route` 会先判断这是调查还是工程修改，再选择后续步骤。**第一次使用建议显式调用 `/flow:route`**，不必依赖模型自动选中对应的 skill。

如果需要用 `spec` 生成正式需求说明或任务单（ticket），请先在目标仓库运行一次 `/spec:setup-matt-pocock-skills`，配置任务跟踪方式和领域文档位置。

### 方式二：安装到项目（推荐团队使用）

项目级安装会把所需插件与入口文件放进目标仓库，便于团队共享和检查具体版本。先获取 JStack，再指定你的项目目录：

```bash
git clone https://github.com/jionpz/jstack.git
cd jstack
./jstack install --all --scope project --repo /absolute/path/to/your-project
./jstack doctor --repo /absolute/path/to/your-project
```

项目级 `--all` 会生成 Claude Code、Pi、OMP、Cursor 和 Codex 的原生入口，无需在维护者的机器上装齐五种工具。用 `--harnesses pi,cursor` 可只接入指定工具，也可在现有项目上追加接入。

默认采用 `--vendor-mode cas`（ADR-0012）：仅将 `.jstack/lock.json` 和最小项目入口提交入库；`.jstack/vendor/` 通过 `<git-common-dir>/info/exclude` 排除跟踪（兼容 Git worktree 且不污染 `.gitignore`），由全局 `~/.cache/jstack/cas/` 以只读权限（`0444`/`0555`）硬链或拷贝水合，消除每次升级 `jstack` 的全量 vendor diff 噪音。协作者 `git clone` 后运行 `./jstack hydrate`（离线/气隙仓库可传入 `--vendor-mode committed` 保留完整入库；已入库旧仓库可用 `./jstack migrate-cas` 一键迁移）。

在 Claude Code 的项目级安装中，可以从目标仓库使用 `/route` 入口。其他工具的调用方式见下方[兼容性说明](#支持的运行环境)。为降低每轮常驻上下文开销，项目级默认采用 `--entry-mode minimal` 仅链接 `route`（其余阶段提供者由 `locate.sh` 按物理路径读取）；如确需一次性直接斜杠调用 `archive`、`poteto-mode` 和 `spec` 全部 9 个入口 skill，可传入 `--entry-mode full`。

按所选工具，安装器为 Claude Code 写入 `.claude/rules/jstack-route.md`，为其他四种工具写入根 `AGENTS.md` 的 `jstack:route` 区块。两处启动说明都指向 `.jstack/vendor/plugins/flow/skills/route/SKILL.md`。这段说明只要求工程任务先走 `route`；普通对话或已经明确进入其他工作流时跳过。提交这些文件后，协作者 clone 仓库即可读取。

首次插入会保留 BOM 和 frontmatter，正文第一行非空内容是 一级 `#` 标题时把区块放在标题之后。刷新沿用已有受管块的位置，卸载只移除受管内容，并按原字节还原文件，包括 CRLF。若项目已有有效的非空 `AGENTS.override.md`，Codex 会优先读取它；`install` 和 `doctor` 会提示这一点，并打印可复制的 `.jstack/vendor/plugins/flow/skills/route/SKILL.md` 回退路径。未选择 Codex 时不提示。

安装前可加 `--dry-run` 查看计划。**同一种工具不要同时启用用户级和项目级的 JStack**，以免插件或门禁重复加载。安装后用 `doctor` 核对版本、入口归属及 Git 忽略规则。

升级已有项目时，用 `./jstack refresh --repo /path/to/project-a --repo /path/to/project-b`。每个项目保留 lock 中已有的 harness。加 `--dry-run` 预览，加 `--user` 同时对本机检测到的 harness 执行用户级安装或更新。项目改动仍由各仓库单独提交。

用 `./jstack doctor --updates --repo /path/to/project` 显式检查是否有官方稳定版可用（会联网；prompt hook 不再联网）。按发布 tag 检出安装源，再运行 `refresh`。参见[发布、升级和回滚](docs/releasing.md)。

Pi 的项目接线默认没有委派依赖，不声明 `npm:@tintinweb/pi-subagents`。需要子 agent 时，用 `--with-pi-recommended` 显式添加声明。在干净克隆中用 `pi list` 检查项目级包。如果本机尚未安装该包，在验证会话之外从项目根执行 `npm_config_ignore_scripts=true pi install -l "$(jq -r .recommended.pi.source .jstack/lock.json)"`，再打开新会话并信任项目扩展。`Agent` 工具可用后即可进行独立验证。用 `--no-pi-recommended` 可移除归属已记录在 lock 的声明。

清退项目接线前，先预览：

```bash
./jstack uninstall --scope project --repo /absolute/path/to/your-project --dry-run
```

核对预览后去掉 `--dry-run`。加 `--harnesses cursor,pi` 可只清退指定工具。卸载按 lock 移除已有归属证明的接线，并保留仍在使用的共享入口。第一版 lock 可先用 `refresh --dry-run` 预览升级。安装器会用校验过的旧 vendor 核对旧版 Claude Code agent 副本。若预览报告内容冲突，先备份并移走报出的入口，再运行 `refresh`，将所需的自定义内容迁到自有入口。详见[项目级安装设计](docs/adr/0006-project-level-install.md)。

> 环境要求：Git、Bash，以及相应的 AI 编程工具。部分安装或运行功能还需要 `jq`、`rg`、`gh`、`bun` 等依赖。当前仓库的静态 CI 覆盖 macOS 和 Linux；其他平台应先自行验证。

### 接入 gbrain 项目记忆

`memory.gbrain` 默认为 `false`：未配置或显式关闭时，`flow:archive` 跳过 gbrain 写回并在离线/无 MCP 环境下零噪声结束（延续 Git 原生的 `GLOSSARY.md` 与免冲突 `docs/adr/NNNN-slug.md`，由 `./jstack doctor` 检查活跃 ADR 水位）。仅当在 `~/.jstack/config.json` 或仓库 `.jstack/config.json` 中显式设置 `"memory": { "gbrain": true }` 时，`flow:archive` 才把项目状态、决策和教训写回 gbrain，写入失败时在报告中打印待保存的完整页面。[归档约定](src/flow/skills/archive/SKILL.md)

**已有 gbrain** 的用户先在目标 AI 工具里通过 MCP 读取一张已知页面，确认连到了预期的记忆库。已有远程库的用户沿用管理员提供的端点和授权，只为需要归档的项目申请页面写权限。凭据放在用户的密钥管理或环境变量中。[远程接入指南](https://github.com/garrytan/gbrain/blob/stable/docs/guides/hosted-harness-access.md)

**首次使用本地 gbrain** 的用户从 [gbrain 官方发行源](https://github.com/garrytan/gbrain) 安装 CLI。以下示例适用于 Claude Code 和 Codex，可用 `gbrain setup --help` 核对本机版本的选项。先预览将使用的库、source、配置文件和 hooks：

```bash
gbrain setup claude-code --surface starter --no-providers --no-capture --dry-run
# Codex 用户将 claude-code 替换为 codex
```

`starter` 让会话能直接发现归档所需的 `get_page` 和 `put_page`。首次创建的本地库使用 PGLite，延后配置 embeddings，自动采集会话记录保持关闭。已有统一 `AGENTS.md` 或 `CLAUDE.md` 的用户可在预览时加 `--no-instructions`，由自己的规则负责记忆提示。核对预览后，去掉 `--dry-run` 执行同一条命令。多款工具需要同时访问同一个 PGLite 库时，应共用一个由单一进程托管的 MCP 服务。[gbrain setup 指南](https://github.com/garrytan/gbrain/blob/stable/docs/guides/setup.md)

**验证归档**。本地 Claude Code 或 Codex 接入后，运行 `gbrain doctor --only harness_wiring` 检查 MCP 接线。`jstack doctor` 检查的是 JStack 插件和项目入口。Cursor、Pi 或 OMP 用户应先通过实际宿主支持的 MCP 客户端或适配器接入同一记忆库。然后对任一宿主做一次端到端检查：

1. 新开会话，在获准写入的测试项目内，让助手用 `put_page` 在一个新的 `project/<测试项目>/lessons/<唯一标记>` 页面保存一行自选短语。
2. 另开会话，只提供页面路径，让助手用 `get_page` 读回，对照原短语。能读取旧页但无法创建新页时，检查该 source 和路径的写权限。确认写入前，以归档报告中的待保存内容为准。

### 命令权限

jstack 不拦截 shell 命令或文件写入。命令权限由两层负责：各 harness 自己的 allow / ask / deny 或沙箱，以及 OS、容器、云账号、仓库分支保护等资源侧策略。workflow 只保留一条自然语言规则：破坏性、不可逆、安全敏感或跨边界的动作先取得用户确认。

flow 的 hook 只剩阶段提示和 Stop 证据检查。更新已有项目时，`refresh` 会移除 JStack 之前安装的 guard 接线，保留你自己的 hooks；仓库配置里残留的 `must_stop` 字段不会再生效，`doctor` 会提示删除。

各 harness 的配置位置和示例见[命令权限](docs/harness/permissions.md)。

## 一项任务如何推进？

JStack 把「应该做什么」和「由哪个 skill 完成」分开管理。`route` 先识别任务规模，再按照阶段定义安排执行者。

```text
                           ┌─ 调查类任务 ─→ 阅读证据 ─→ 给出回答（不改代码）
你的任务 ─→ route 选择路线 ┤
                           └─ 工程任务 ─→ [澄清 / 规划] ─→ 实现 ─→ 验证 ─→ [审查]
                                                                        │
                                                                        ▼
                                                           提交分支 / 准备 PR
                                                                        │
                                                                        ▼
                                                            合并前归档与交付报告
```

方括号里的步骤并非每次都需要；具体选择由任务复杂度、歧义和风险决定。对有远程仓库的项目，工作流在验证、审查及对应提交的 CI 都通过后报告 **PR-ready**，等待你决定是否合并；合并后的关票和 worktree 清理由后续归档完成。没有远程仓库时，则以分支提交及相应归档为目标。

| 任务类型 | 处理方式 |
|---|---|
| **调查与提问** | 阅读仓库和相关证据，给出有出处的结论；不进入修改流程 |
| **XS / S：小修复** | 直接执行、验证、落地与归档 |
| **M：单模块改动** | 执行、验证、审查；存在关键歧义时先澄清 |
| **L：跨模块任务** | 先澄清和拆分任务单，再按依赖推进每项工作 |
| **XL：跨会话工程** | 先规划工作范围与依赖，再分阶段执行，必要时交接会话 |

完整的阶段、产出要求和执行者定义，以 [`stages.md`](src/flow/skills/route/stages.md) 为准。`./jstack build` 在构建 `flow` 时还会将其编译去重为 `plugins/flow/protocols/{investigate,patch,feature,refactor,epic}.md` 五份自包含单跳快路径协议（每份 `≤ 900` Tokens，`Question`/`XS` 允许单跳 + `tree receipt` 直通，`S`/`M`/`L` 仍强制独立 `flow:verify`），同时保留 `stages.md` 与 `tool-policy.json` 兼容 Keel `managed-export`。

任务收尾时，`stage.sh` 会在用户级状态目录留下一条运行记录：仓库、分支/ticket、规模、阶段路径、证据、默认决定、打断次数、耗时，以及运行器提供时的 premium token。没有正常收尾的任务会保留为“未完成”。用 `./jstack runs` 查看最近的记录，`--repo <dir>` 按仓库筛，`--show <run-id>` 看证据和默认决定明细。记录不写提示词或代码 diff。

带摘要收尾时，`stage.sh end --report-file -` 先把摘要存进本地运行记录，再发布到显式登记的 GitHub issue、PR 正文的定界段落，或仓库配置的本地 Markdown ticket。Issue 评论按 run ID 去重，PR 和本地 ticket 保留摘要段落之外的正文；没有登记目标时只留本地记录。发布失败不会丢摘要，可按运行记录里的仓库用 `./jstack report <run-id>` 重试。

同一台机器换会话时，`route` 用 `stage.sh resume --ticket <引用>` 查找本仓库未结束的运行，再用 `stage.sh resume <run-id> --from-session <旧会话> --ticket <当前引用>` 接管。只有确认旧会话已经退出或收到明确交接后才能接管；命令会核对仓库和原 Git 工作树，保留 run ID、ticket 历史和已有 PR 凭据，把当前票的旧门禁证据标成历史，并从 verify 重新开始。接管后还要重新核对 Git 状态、tracker 和已有 PR，不能重复开 PR 或重复关票。

### 为什么分成三个插件？

JStack 的核心是 **flow**，不是把第三方 skills 简单放在一起。流程由 JStack 定义，各阶段再使用合适的执行者：

| 插件 | 承担的工作 |
|---|---|
| **flow** | JStack 自己维护的流程控制、任务分级、默认执行、默认审查、默认落地与归档 |
| **spec** | 需求澄清、领域建模、需求说明、任务拆分和会话交接；来源于 [Matt Pocock 的 skills](https://github.com/mattpocock/skills) |
| **pstack** | 适合多个独立任务单或跨天工程的深度执行与编排；来源于 [Lauren Tan 的 pstack](https://github.com/cursor/plugins/tree/main/pstack) |

普通任务默认使用 `flow:execute`；`flow:review` 和 `flow:land` 负责默认审查与 PR-ready 落地。较复杂的多任务工作可切换到 `pstack:poteto-mode`。同一任务只保留一个主要执行者，避免不同编排器重复安排实现、测试、审查与落地。第三方实现被视为可维护、可替换的阶段提供者，而不是 JStack 的流程定义本身。[设计决策：ADR-0002](docs/adr/0002-flow-is-the-product.md)

## 人工决策与安全边界

**减少人工介入，不等于放弃人工控制。** JStack 按以下边界推进任务：

- **完成必须有证据。** 验证应记录真实命令及观察到的结果。检查未执行或未通过时，不能用「已验证」代替事实。
- **PR-ready 不等于已合并。** 有远程仓库时，CI 未完成或未通过的 PR 不能报告为 PR-ready。合并必须由用户明确指定；合并后的清理和关票另行完成。[ADR-0007](docs/adr/0007-flow-ends-at-pr-ready.md)
- **高风险操作需要授权。** 必须暂停的事项遵循项目的规则和可见操作的门禁；不同工具可能弹出确认、拒绝执行，或仅依靠工作流规则约束。
- **门禁不能靠安装文件来证明生效。** 只有在对应 hooks 或扩展已加载、受到信任且实际运行时，才能声称相关检查已被强制执行；无法确认时，应明确说明未验证的部分。[门禁能力与限制](docs/harness/gates.md)

## 支持的运行环境

| 工具 | 安装方式 | 任务入口 |
|---|---|---|
| **Claude Code** | 插件市场或项目级安装 | 插件：`/flow:route`；项目级：`/route` |
| **Pi** | `./jstack install-pi` 或项目级安装 | `/skill:route` |
| **OMP** | OMP 插件市场或项目级安装 | `/skill:route` |
| **Cursor** | `./jstack build` 后执行 `./jstack install-cursor`，或项目级安装 | `/route` |
| **Codex** | 项目级安装 | 在 `/skills` 中选择 `route`，或使用对应 skill 调用方式 |

这些工具可以共享 JStack 的阶段定义，但并非拥有完全相同的工具权限、事件回调和阻断能力。使用前请查看[门禁能力矩阵](docs/harness/gates.md)，并在实际环境中核对安装与信任状态。

`./jstack doctor --json` 的 `cursor / local` 行显示用户级副本的版本，与当前构建版本不一致时标为 `stale`。该结果描述磁盘上的副本。

## 模型：由 harness 决定

jstack 只保留两层语义：`work` 用于执行、探索和验证，`gate` 用于澄清、拆解和审查结论。具体用哪个模型由 harness 和用户选择，jstack 不再写 `~/.claude/rules/pstack-models.md` 这类用户级模型规则，也不管理 token 预算或降级。

怎么在 Claude Code、Pi、OMP、Cursor、Codex 里绑定两层，见[模型分层](docs/harness/models.md)。旧版 `jstack models` 生成的文件不会被删除或更新，`./jstack doctor` 会提示可以手动清理。背景见 [ADR-0009](docs/adr/0009-model-choice-belongs-to-the-harness.md)。

## 开发、检查与文档

```bash
./jstack check                 # 静态检查与不依赖模型的测试
./jstack doctor --repo <dir>   # 检查项目安装、版本、锁文件和本地可解析的来源提交；--updates 显式检查官方稳定版
./jstack runs --decision "关键词" # 搜索运行记录里的默认决定
./jstack check --smoke         # 发布检查，要求 Claude Code 和 Pi 的真实 smoke 通过
./jstack smoke claude-code      # 单独验收项目安装后的 Claude Code 门禁
```

用真实客户端检查新克隆中的自然语言首轮、问候和 Pi 委派，见[首轮路由验收](docs/testing/project-startup.md)。

真实 smoke 需要模型和网络。全量 smoke 会报告 OMP、Cursor 和 Codex 的结果，这三者缺失或未通过时仍可通过发布检查。

项目源码与构建产物分开管理：`src/flow/` 是 JStack 自有工作流的源码；`upstream/` 保留第三方上游副本，`patches/` 保存本地补丁，`plugins/` 是生成后的插件目录。修改功能时请改源码或补丁，不要直接编辑构建产物。

- **架构与配置**：[阶段定义](src/flow/skills/route/stages.md) · [工具能力映射](docs/harness/tools.md) · [配置字段](docs/agents/jstack-config.md) · [设计决策](docs/adr/)
- **运行与集成**：[门禁能力](docs/harness/gates.md) · [Keel 托管工作流接口](docs/managed.md)
- **维护**：[CI](.github/workflows/check.yml) · [测试](tests/) · [上游同步记录](SYNC-LOG.md) · [旧版详细维护说明（存档）](docs/archive/README-2026-11-18.md)

## 从 Trellis 迁移

一次性迁移脚本 `scripts/retire-trellis.py` 与 `./jstack retire trellis` 已按 `#140` 从主干退役归档（仍保留在历史提交与 [Trellis 项目清退指南](docs/trellis-retirement.md) 说明中；如需在老仓库补做历史迁移，可检出退役前的提交执行）。

## 来源与致谢

JStack 自有工作流位于 [`src/flow/`](src/flow/)。`pstack` 由 Lauren Tan 创建，`spec` 采用 Matt Pocock skills 的选定子集；两个上游均以固定提交及本地补丁维护，相关版权与许可证保留在 [`plugins/pstack/LICENSE`](plugins/pstack/LICENSE) 和 [`plugins/spec/LICENSE`](plugins/spec/LICENSE) 中。部分 pstack 补丁还借鉴了 [backnotprop/pstack](https://github.com/backnotprop/pstack) 的实现。
