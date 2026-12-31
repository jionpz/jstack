# jstack v7 的职责边界与 v6 迁移

## 为什么复核会叠加

核对基线为 jstack v6.0.3（`f046bce`），锁定 pstack 0.15.51 和 matt 1.3.2。

[旧版 route 第 4 节](https://github.com/jionpz/jstack/blob/v6.0.3/skills/route/SKILL.md#L84-L129) 在项目未指定规则时，要求一般改动由一个新会话复核，特定高风险改动由两个独立会话复核。即使上游已完成验证，jstack 还会在交付前另派复核会话。修复复核发现的问题后，它又要求新会话重新验证。

[pstack 的 poteto-mode](../upstream/pstack/skills/poteto-mode/SKILL.md) 自己有执行代理、重试和验证规则。[interrogate](../upstream/pstack/skills/interrogate/SKILL.md) 也可以派多名评审。执行任务的代理、上游评审和旧版 jstack 强加的复核是三种不同来源。本次只消除第三种。仅靠规则无法推算每个 PR 的调用次数或节省比例。

## 除复核外，哪些地方改变了上游行为

| v6.0.3 的位置 | 原来的影响 | v7.0.0 的清理结果 |
|---|---|---|
| [route 第 2 节](https://github.com/jionpz/jstack/blob/v6.0.3/skills/route/SKILL.md#L18-L61) | 定义阶段和完成条件，直接选剧本，冲突时要求本地规则优先，还改写了原则汇报、注释处理和 matt 初始化流程 | 路由只从当前需求定位到上游技能，不自动进入下一阶段 |
| [安装器](https://github.com/jionpz/jstack/blob/v6.0.3/scripts/personal-install.py#L257-L387) | 将 9 个角色映射到本地档位，未填也会生成默认值，改变上游模型和评审面板人数 | 新安装不写全局模型规则，`here.md` 只记录宿主和路径 |
| [OpenCode 对照表](https://github.com/jionpz/jstack/blob/v6.0.3/skills/route/harness/opencode.md#L35-L49) | 将生成的配置文字视作用户指定模型，重定向上游配置步骤 | 移除代替用户作出的选择，保留工具支持的参数格式 |
| [route 第 3 节](https://github.com/jionpz/jstack/blob/v6.0.3/skills/route/SKILL.md#L63-L83) 和[第 5、6 节](https://github.com/jionpz/jstack/blob/v6.0.3/skills/route/SKILL.md#L130-L159) | 强制提问模板、打标签和归档，定义合并名单、关单及工作树清理 | 索引不发起这些操作，不给予合并权限 |
| [stats](https://github.com/jionpz/jstack/blob/v6.0.3/scripts/stats.py) | 统计业务仓返工、PR 复核和工单响应，部分指标依赖旧模板 | 移除独立统计命令与对应的维护要求 |

## 谁决定什么

| 环节 | jstack 的工作 | 决策归属 |
|---|---|---|
| 分发 | 锁定版本和选集，构建、个人安装或项目级安装（`--project [--harnesses ...]`）、诊断、更新、回滚、卸载 | 上游维护技能正文，用户选择宿主，团队选择提交到项目仓的宿主集合 |
| 入口 | 项目入口区分轻任务、日常项目执行与专项方法：轻任务直接处理；日常查询、排障、工程变更与既定分工的受派任务按项目约定执行并验证；独立专项交付物与显式重型模式经 route 选一个上游入口 | 用户选择交付物与是否启用重型编排，项目定日常开发与交付门禁，所选技能提供对应方法 |
| 模型 | 适配宿主支持的参数和代理文件头 | [setup-pstack](../upstream/pstack/skills/setup-pstack/SKILL.md)、用户和宿主决定模型与预算。面板人数随上游设置变化 |
| 项目初始化 | 提供 [matt setup](../upstream/matt/skills/engineering/setup-matt-pocock-skills/SKILL.md) 入口 | matt 按项目现状和用户选择配置任务系统、术语和文档位置 |
| 验证与交付 | 提供相关技能入口，不增加评审轮次或 PR 字段 | 上游提供方法，项目和 CI 定门禁，用户与宿主决定权限 |

团队需要的验收或交付流程应在项目内维护。例如，只需本地修改时，可以在任务中明确这一范围。上游的[开 PR 剧本](../upstream/pstack/skills/poteto-mode/playbooks/opening-a-pr.md) 包含对外操作，索引本身不授权这些动作。

## 哪些知识值得保留

实现从源码、类型、测试和实际运行获取，历史动机从提交和评审记录核对。现有行为与业务口径冲突时指出证据和未决问题。能让类型、测试或自动检查保证的约束，优先在工程中表达。

只在任务范围内更新权威资料，例如财务口径及例外、难以逆转且需要背景才能理解的架构取舍、UI 交互理由和公共契约。计划、原型和交接按用途保留。使用 Matt 澄清需求后，对话本身即可交给 pstack，无需补写规格、工单或实施说明。

## v7.6.0 日常工程按项目执行、安装期具体寻址与忽略规则门禁

1. **区分“启动重型工作模式”与“定位专项方法”**：日常查询、代码走读、排障、工程修改（含重构与一行权限判断，保留真实行为验证要求）、PR 操作及父代理已定分工的受派任务默认按业务项目约定执行（`project`），不再强制进入 `poteto-mode` 或强制委派子代理；`poteto-mode` 与 `setup-pstack`（连同 8 个带 `disable-model-invocation: true` 的 Matt 技能，共 10 个）标为“显式。”入口，19 个专项方法仅在用户单独索要对应交付物时经 `route` 选入，实施中的内部步骤不触发查表；实时探针 `smoke_live.py` 同步改为按可观察行为验收。
2. **安装期路径投影与按需对照表加载**：安装器直接将具体技能路径投影进已装 `route/SKILL.md`（项目级为 `.claude/skills/<名>/SKILL.md` 并移除项目级 `here.md`，个人宿主为安装后的绝对路径，通用导出为相对于 `route/SKILL.md` 目录的 Markdown 链接），消除运行时 `here.md` 间接跳板，宿主对照表改为涉及子代理或特殊工具映射时按需读取。
3. **方法与操作授权分离、代理头部清洗与 Git 忽略硬门禁**：明确仓库分支/提交/PR 规则和当轮授权优先于上游剧本末尾交付步骤（派发子代理时通过 kickoff 传递操作边界）；清洗 Claude Code 代理头部残留的 Cursor `model` 与 `is_background` 字段，明确 `setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化并为各宿主补齐缺失工具的非阻塞降级动作；在项目安装、更新与 `doctor --project` 中通过 `git check-ignore --stdin -z -v` 阻断被忽略的未跟踪受管文件与软链。

## v7.5.0 工程主线与 Matt 协作选集扩展（历史说明）

1. **选集扩展至 62 个技能与显式入口约束**：在锁定上游版本（pstack `0.15.51`、matt `1.3.2`）不变的前提下，通过 `./jstack upgrade` 增补 pstack `teach` 与 Matt `code-review`、`triage`、`writing-for-agents`、`retro`（共 47 个 pstack + 14 个 Matt + `route`）；8 个带 `disable-model-invocation: true` 的 Matt 技能标为“显式”，仅由用户点名触发。
2. **按当前交付物单入口选路与离线场景矩阵**：日常工程调查、实施和验证统一走 pstack，领域术语、多轮需求澄清与工单协作按需衔接 Matt，默认不补写 Spec、不建单、不叠加独立复核；新增 `tests/fixtures/routing.jsonl` 与 `tests/test_routing.py` 离线校验全部 `workflow` 入口覆盖及显式调用约束。

## v7.4.0 个人与项目级 `.agents` 技能软链

1. **个人级 `--harness agents`**：在 `AGENTS_HOME`（默认 `~/.agents`）下集中存放受管实体 `jstack/{pstack,matt,route}` 与 `.receipts/`，并在 `~/.agents/skills/<名>` 下平铺软链选集中的全部技能（未占用 `~/.agents/docs` 时同步建立词法相对路径桥接），供 Antigravity、Amp、Codex、Pi、OMP、OpenCode 2 等扫描 `~/.agents/skills/` 的宿主共享读取，保护用户自有技能并在 `doctor` 中提示与个人 `codex` 插件的重叠。
2. **项目级 `.agents/skills/` 与 `.agents/docs` 相对软链**：保持 `.claude/` 为唯一普通文件主目录，启用任一非 `claude-code` 宿主时同步在 `.agents/skills/<名>` 与 `.agents/docs` 建立指向 `.claude/` 的相对软链并写入 `jstack.lock.json` 的 `symlinks` 回执，使 Codex、Pi、OMP、OpenCode 2、Cursor、Antigravity 等可直接发现项目技能且不与用户自有 `.agents/skills/` 条目冲突。

## v7.3.0 选集瘦身、按宿主裁剪与按需路由

1. **pstack 50 项显式 `pick` 瘦身**：在锁定提交不变的前提下，移除上游 `docs/guide/` 图文配图、TLA+/Lean 形式化验证孤岛（`statechart` / `create-formal-verification-skill` / `maintain-formal-verification-skill`）、`poteto-help` 及 Cursor 私有 webhook/转写类技能，保留完整 `poteto-mode` 剧本与原则闭环（46 个 pstack 技能 + 10 个 matt 技能 + `route`，共 57 个技能），项目接入体积从约 7.7M 降至约 0.5M。
2. **项目按宿主裁剪（`--harnesses`）与回执加固**：`--project` 支持按团队实际宿主裁剪代理与规则文件（启用 `codex` 时将清洗过头部的代理定义投影至 `.claude/docs/agents/`），升级 `jstack.lock.json` 至 `schema: 2`，精确记录 `.pi/settings.json` 条目归属、`AGENTS.md` 分隔符、可执行脚本权限与中断恢复事务。
3. **按行为风险按需分流**：取消对简答、单纯定位、短译、修文档错字等不改变程序行为轻任务的强制 `route` 读取；移除 `route` 内自建的周报/邮件日常写作 SOP，同时保留“即使只改一行权限或边界判断也走工程流程”与“只读/草稿不自动扩大为改代码或外部建单”的边界。

## v7.2.0 项目默认路由（历史说明）

项目安装器通过同一段规则生成 `AGENTS.md` 受管块与 `.claude/rules/jstack.md`。新任务先按目标和风险分流，用户明确要求跳过时按指定范围退出。追问沿用已有流程。技能发现与规则执行取决于宿主，不保证每个会话都会触发。个人安装不改全局说明。

route 可以处理简答和日常工作，也可以根据用户要求把一个产物交给下一个技能。只有交付物需要时才组合技能。它不规定统一阶段、不额外派评审、不授予对外操作权限。项目入口通过项目更新或卸载维护。

## v7.1.0 项目级安装补充

v5 的 ADR-0021（可用 `git show 80f3354:docs/adr/0021-self-contained-repo-and-personal-plugins.md` 查看）曾为避免冷克隆下 CAS 断链和个人/项目诊断混淆，移除了项目级安装，并明确放弃“团队自动获得完全一致的技能目录”这一保证。

v7.1.0 通过 `./jstack install --project <仓库>` 恢复了这一能力：产物全部以普通文件提交进业务仓库（无符号链接、无需本机 CAS 或安装 jstack），单份放在 `.claude/` 下供各宿主共享裸名技能，Pi 经 `.pi/settings.json` 读取 `../.claude/skills`，子代理定义分别在 `.claude/agents/`（Claude Code）、`.cursor/agents/`（Cursor）、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`。它只用于需要团队一致且不侵入其他项目的仓库；个人安装仍然可用，且与项目级安装互不登记。

## 已安装用户迁移

1. 在 v6 的 jstack 仓库中运行 `./jstack update v7.0.0` 更新已登记的宿主。用 `./jstack doctor` 检查安装。需要回退时运行 `./jstack update v6.0.3`。旧 `config.json` 中的 `self_merge`、`matt` 和模型档位会保留，但不再参与安装、诊断或授权。回退到旧版会恢复旧版对这些字段的解释。
2. 更新或卸载时，只有安装回执、管理标记和 SHA-256 均匹配的旧版 Claude Code、Cursor 模型规则才会被清理。用户自建、手改、符号链接和无法确认归属的文件会保留。需要指定模型时，使用上游和宿主支持的配置方式。没有自定义规则时，上游可能采用不同的模型和面板人数。
3. 如果手动添加过“按 route 第 4 节复核”等 v6 指令，请移除过期引用，将需要保留的团队规定写回项目。个人安装不编辑这些文件，项目更新会同步受管块。新开会话以免继续使用已加载的旧指令。
4. 如有调用 `jstack stats` 的脚本，需要同步调整。历史 PR、工单和标签不受影响。

## 如何核对

在 jstack 根目录执行以下命令。它使用临时配置和导出目录，不会登记到个人配置。

```bash
(
set -e
dest=$(mktemp -d)
export JSTACK_CONFIG="$dest/config.json"
./jstack install --harness generic --dest "$dest/export"
./jstack doctor --harness generic
cat "$dest/export/route/here.md"
cat "$dest/export/route/SKILL.md"
./jstack uninstall --harness generic
)
```

`here.md` 保留为 4 行诊断元数据，`export/route/SKILL.md` 中的追溯设计动机入口应已投影为 `[why](upstream/pstack/skills/why/SKILL.md)`，`poteto-mode` 标为显式入口。如果需要核对安装和迁移的实测范围，见[宿主说明](harness.md)。
