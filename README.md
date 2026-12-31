# jstack

jstack 为多个宿主安装锁定版本的 [pstack 精选集](https://github.com/cursor/plugins/tree/main/pstack) 和 [Matt Pocock 技能选集](https://github.com/mattpocock/skills)。项目级安装把日常查询、排障、工程变更与受派任务交给项目约定直接执行并验证，仅在单独索要专项交付物或显式启用重型模式时读 [route](skills/route/SKILL.md) 选一个方法。个人安装不写全局说明，按宿主能力发现或显式调用技能。说“这次不用 jstack”可以跳过当前任务。

| 请求 | 处理方式 |
|---|---|
| 翻译一句话、单纯查定义、改文档错字 | 不改变程序行为的轻任务，直接处理并核对，无需读取 `route` 或上游技能 |
| 修 bug、重构、改一行权限判断或受派子任务 | 按项目约定直接在当前会话实施并做真实行为验证，零 `route` 读取、不强制委派子代理 |
| 追溯历史设计依据或分步带教子系统 | 经 `route` 定位 pstack 的 `why` 查历史依据，`how` 梳理机制分层，`teach` 结合两者带教 |
| 对照已有需求和项目规范独立审查分支 | 经 `route` 定位 Matt 的 `code-review`。缺规格时说明可核对的范围 |
| 润色技术说明或独立撰写架构 RFC | 经 `route` 定位 pstack 的 `unslop` 或 `technical-writing` |
| 分轮推敲业务方案，定好后按项目实现 | 先用 Matt 的 `grilling` 澄清决策，确认后直接按项目约定实施并验证，不补写冗余规格 |
| `/poteto-mode` 启动完整主代理编排与实验剧本 | 显式启用 pstack 的 `poteto-mode`，交付动作仍遵守仓库分支、提交与 PR 规则及当轮授权 |

日常工程从对话、已有工单或可复现问题开始，先查源码、测试和实际行为并按项目约定验证，不默认写 Spec、不建单、不追加独立复核。需要独立架构设计、历史追溯、对抗评审、性能数字核验、领域建模或正式写作时再经 `route` 借用专项方法；实施过程中的同类内部步骤不触发查表。

每轮按当前交付物、执行角色与操作授权判断。点名技能时直达对应入口。“直接说”“快点”只调整表达与耗时，“不用子代理”只限制执行方式。只读分析或草稿请求不自动扩大为改代码或外发建单；仓库自有分支、提交与 PR 门禁优先于上游剧本末尾交付步骤。

## 安装

在 jstack 仓库中运行以下命令。宿主名和导出目录按需替换。

```bash
./jstack install --harness agents
./jstack install --harness codex
./jstack install --harness generic --dest /path/to/skills
./jstack doctor
```

支持 `claude-code`、`codex`、`pi`、`omp`、`cursor`、`opencode`（2.x）、`agents`（在 `~/.agents/skills/` 下平铺软链全部技能供多宿主共享）和 `generic`。安装路径与实测情况见 [宿主说明](docs/harness.md)。

安装器在安装投影阶段直接将具体技能地址写入已装 `route/SKILL.md`（项目级为 `.claude/skills/<名>/SKILL.md`，个人宿主为真实绝对路径，通用导出为相对于 `route/SKILL.md` 的 Markdown 相对链接，可以整个搬走）；个人安装保留 4 行 `route/here.md` 供 `doctor` 诊断，运行时无需模型读取。个人安装不修改全局说明或业务仓库；项目级安装只写入目标仓库的受管路径，并在安装与 `doctor --project` 时通过 `git check-ignore` 拦截被 `.gitignore` 或全局规则忽略的受管文件与软链（见下节）。

## 项目级安装

需要让团队使用同一套技能、且成员不安装 jstack 也能克隆即用时，可把产物直接写入业务仓库并提交：

```bash
./jstack install --project /path/to/repo
./jstack install --project /path/to/repo --harnesses claude-code,codex
./jstack update --project /path/to/repo
./jstack doctor --project /path/to/repo
./jstack uninstall --project /path/to/repo
```

- **目录结构与按宿主裁剪**：共享技能与许可证以普通文件单份存放在 `.claude/` 下（`skills/`、`docs/harness/`、`LICENSE-*`、`jstack.lock.json`）。共 62 个裸名技能，含 47 个 pstack、14 个 Matt 和 route。可用 `--harnesses`（可选 `claude-code`、`codex`、`cursor`、`omp`、`opencode`、`pi` 或 `all`，首次默认 `all`，后续 `update` 自动继承锁中已选集合）只生成团队需要的宿主文件——启用 `claude-code` 时写 `.claude/agents/` 与 `.claude/rules/jstack.md`；启用 `codex` 时写 `.claude/docs/agents/`（已去除 Cursor 专属模型头）；启用 `cursor`、`omp`、`opencode` 时写各自 `.<宿主>/agents/`；启用 `pi` 时写 `.pi/agents/` 并在 `.pi/settings.json` 合并 `"../.claude/skills"`；启用任一非 `claude-code` 宿主时，在 `AGENTS.md` 维护受管块，并在 `.agents/skills/<name>` 与 `.agents/docs` 建立指向 `.claude/` 的相对软链，使 Codex、Pi、OMP、OpenCode、Cursor、Antigravity 等扫描 `.agents/skills/` 的宿主均可直接发现全部技能且不破坏用户自有的 `.agents/skills/` 条目。
- **体积、选集边界与更新**：受管文件与相对软链随仓库提交，具体清单以项目锁和实际安装为准，不登记到 `~/.config/jstack/config.json`。精选集剔除了上游 `docs/guide/` 图文教程、TLA+/Lean 形式化验证链（`statechart` / `create-formal-verification-skill`）及 Cursor 私有自动化技能。项目升级由维护者运行 `./jstack update --project` 并提 PR（从 v7.1–v7.3 或旧 `.agents/` 布局升级时会自动清理已剔除的旧文件、补齐 `.agents/` 软链并升级至 `schema: 2` 锁，建议统一使用 v7.4.0+ 客户端维护项目）。
- **成员首次打开**：在 Claude Code 中，信任对话框默认选中 `No, exit`，需按方向键选到 `Yes, I trust this folder`；在 Pi 中需确认项目信任。
- **与个人安装共存**：Claude Code 中个人安装使用 `pstack:`、`matt:`、`jstack:` 前缀，项目安装使用裸名，两者可并存；`doctor --project` 会检测当前项目已启用宿主的个人安装并给出警告。个人级 `--harness agents` 与 `pi`、`omp`、`opencode`、`cursor` 共存时宿主会自动按技能名去重，但与个人 `--harness codex` 同时启用时 Codex 会重复加载两处技能（`doctor` 会给出提示，卸载 `--harness codex` 即可由 `~/.agents/skills/` 单份提供）。Cursor 默认开启 `thirdPartyExtensibility`，会读取 `~/.claude` 下的插件，用 Cursor 时不要同时给 Claude 和 Cursor 装个人 jstack；Cursor 询问是否导入 Claude Code 代理（`importClaudeCodeAgents`）时选“不导入”。

[入口表](skills/route/SKILL.md)中标为“显式。”的 10 个入口（`poteto-mode`、`setup-pstack` 及 8 个 Matt 工单/写回/协作命令）仅在用户明确点名时触发。`setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化写入模型规则，其余宿主子代理默认继承当前会话模型。读取术语表或设计稿不授权写回，查 CI 不触发合并，建单后也不会自动实施。

安装不会初始化 Matt。使用 `triage`、`to-spec`、`to-tickets`、`wayfinder` 或 `code-review` 时会读取项目的工单系统（`triage` 还需标签映射）；未配置时 `code-review` 仅按仓库现有规范与用户提供的需求评审，其余工单技能先说明缺失配置而不擅自初始化。需要落盘配置时再显式调用 `setup-matt-pocock-skills`（它可能修改项目指引、Git 远端和平台标签，按授权范围执行）。

## 更新和卸载

```bash
./jstack update                  # 更新到最新 main，重装已登记的宿主
./jstack update <版本或提交>     # 切换到指定版本，重装已登记的宿主
./jstack uninstall --harness codex
```

本机的 `~/.config/jstack/config.json` 由安装器维护。`harnesses` 登记宿主，`harnesses.generic.dest` 记录导出目录。模型选择、验证和交付流程由上游技能、宿主、用户和项目规则决定。安装或使用索引本身不授权对外操作。

已有旧版 v7 项目升级时，由维护者在新版 jstack 目录运行 `./jstack update --project <仓库>`（可同时传 `--harnesses` 收敛宿主目录），检查变更并提 PR。更新后新开会话。不要手改受管块或受管文件，安装器会保护手改内容并中止更新。

从 v6 升级到 v7 时，运行 `./jstack update`（或指定已发布标签如 `v7.6.0`）。v7 移除了 `jstack stats`，停止写入模型规则，也不再使用自动合并名单和 matt 初始化默认值。请查看[职责边界与迁移说明](docs/scope.md)。从 v5 迁移前，先在旧版对每个用过的宿主运行 `./jstack uninstall --harness <名> --plugins flow,spec,pstack`，再安装新版。

## 维护索引与上游

[jstack.json](jstack.json) 的 `sources` 锁定来源、提交和收录路径。`workflow` 的每一行用 `when` 描述需求，`use` 列出一个上游 `SKILL.md`。修改后运行 `./jstack build` 生成索引和各宿主安装包，再运行 `./jstack check`。改安装或适配时再跑 `./jstack smoke`（具备宿主凭据时可手动运行 `./jstack smoke live` 做真实会话行为探针验收）。

调整 `pick` 后先用 `./jstack upgrade <pstack|matt> <当前锁定提交>` 同步上游目录。升级到上游最新版本用 `./jstack upgrade [pstack|matt]`。每周一的 `upgrade.yml` 只开升级 PR，留给维护者审阅。

## 来源和许可证

- [pstack](https://github.com/cursor/plugins/tree/main/pstack)，Lauren Tan，MIT
- [matt](https://github.com/mattpocock/skills)，Matt Pocock，MIT
- jstack 索引、对照表与脚本，MIT
