---
name: route
description: jstack 专项方法索引。用于追溯设计依据、系统带教、独立架构设计、影响与基准核验、独立评审、领域建模、正式写作与显式工作模式寻址。日常查询、走读、排障、工程修改与受派执行直接遵循项目约定。
---

# 按独立交付物选方法

每轮按用户当前要求的交付物、执行角色与授权范围判断。未指定范围的“跳过 jstack”仅限本任务，引文无效。只问路径或用法时不执行。同一交付物的追问复用已读内容；交付物、风险或操作授权变化时重新判断。“直接说”“快点”只调整表达与耗时，“不用子代理”只限制执行方式。默认直接交付结果，按需说明证据与缺口。

- **轻任务直接完成**：单纯定位、短译、格式整理、修正文档错字以及主题回顾、问卷、周报和团队邮件草稿，直接完成并核对。只用可访问且获准的上下文，不推测缺失历史；用户自行操作的步骤不代为执行，不收集密钥。
- **日常工程按项目约定执行**：普通查询、代码走读、日常排障与方案对比、功能开发与 bug 修复（含一行权限判断和行为不变的重构）、常规 PR/CI 操作，以及父代理或编排器已给定步骤与范围的受派任务，直接在当前会话按项目约定完成并做真实行为验证，无需进入 `poteto-mode` 或强制委派子代理。开发不默认写规格、建单或追加复核。
- **独立专项交付物查表直达**：仅当用户单独索要下表中的专项交付物时，每次选一个入口读取执行；实施过程中的同类内部步骤不触发查表，仅在用户还要下一项交付物时衔接。先自行查清源码、测试、提交历史和已有资料；实现与业务口径冲突时并列证据，仅缺一项影响结果的业务决策时直接问，需分轮推敲再用 Matt 的 `grilling`。只要求讨论、计划或草稿时交付即停。
- **显式模式与命令由用户点名**：表中标为“显式。”的 10 个入口（含重型主代理编排 `poteto-mode`、模型规则写入 `setup-pstack` 及 Matt 的 8 个工单/写回/协作命令）仅在用户明确点名或要求启用该模式时调用，可向用户提示入口，不能由 route 自行串起。

## 何时写下知识

实现细节从代码获取，可执行的约束优先放入类型、测试或自动检查。计划和交接仅按工作需要保留。对话中解释清楚即可时不建文件。避免给每个功能另配 Spec、调用链或目录说明。

用户或项目要求持久记录时，优先更新已有权威来源中受影响的部分。保留业务定义与依据、UI 目标与交互理由、公共契约和操作说明。架构决策难以逆转、缺少背景就难以理解且确有取舍时，才建议写 ADR。阅读术语表、ADR 或设计稿不授权写回；超出范围只提示风险，不自动建文档或清理旧文档。

## 调用边界与交付优先级

多数上游技能含 `disable-model-invocation: true`，不会出现在宿主自动技能列表或 `Skill` 工具中；直接用文件读取工具按表内地址打开目标 `SKILL.md`（通用导出表内链接相对于当前加载的 `route/SKILL.md` 所在目录拼接绝对路径，勿按当前工作目录解析）。所选方法涉及派发子代理、模型参数或 Cursor 专属工具时，按需读取同目录 `harness/<宿主>.md`。只借鉴思路时不声称执行过技能。

上游技能只提供分析、写作与验证方法，不授予任何操作权限。首次切换分支或建 worktree、提交、推送、开 PR、合并、发布或删除前，核对用户当轮授权与仓库自有 `AGENTS.md`、`CLAUDE.md`、PR 模板及门禁；冲突时项目约定与当轮授权覆盖上游剧本末尾的交付步骤，未获准提交或开 PR 时在本地验证通过后即停并说明跳过的步骤。派发 `poteto-agent` 等子代理时，在任务说明开头显式写明允许的修改范围与禁止的分支、提交、开 PR 动作。缺跟踪系统、标签或宿主能力时，不代为初始化，在获准范围内交付可完成部分并如实说明差异与未验证项。选集不含 TLA+/Lean 形式化验证及 `docs/guide/`；安装异常用 `jstack doctor` 排查。

<!-- workflow:start 由 jstack.json 生成，不要手改 -->
| 需要什么 | 上游入口 |
|---|---|
| 独立梳理子系统机制、模块分层与调用路径 | `<pstack>/skills/how/SKILL.md` |
| 追溯设计取舍、变更原因、回归历史或阈值依据 | `<pstack>/skills/why/SKILL.md` |
| 带新人分步理解一个子系统的机制与历史取舍 | `<pstack>/skills/teach/SKILL.md` |
| 显式。选择 poteto 的完整主代理编排、子代理分工与实验剧本模式 | `<pstack>/skills/poteto-mode/SKILL.md` |
| 单独设计类型、接口、模块和职责边界 | `<pstack>/skills/architect/SKILL.md` |
| 单独评估改动对其他调用方或模块的影响面 | `<pstack>/skills/blast-radius/SKILL.md` |
| 明确要求对抗性或多模型评审，验证能否实际破坏设计或改动 | `<pstack>/skills/interrogate/SKILL.md` |
| 独立核查性能测量或优化数字是否可信 | `<pstack>/skills/benchmark-checklist/SKILL.md` |
| 单独核验实际交付产物与运行结果 | `<pstack>/skills/principle-prove-it-works/SKILL.md` |
| 为项目创建可复用的真实行为验收技能 | `<pstack>/skills/create-verification-skill/SKILL.md` |
| 核对或维护已有验收技能，区分只读审计和获准修订 | `<pstack>/skills/maintain-verification-skill/SKILL.md` |
| 独立起草或审阅 README、RFC、业务规则、架构说明、UI 设计原则、操作手册、PR 说明或提交信息 | `<pstack>/skills/technical-writing/SKILL.md` |
| 润色成稿、去除 AI 套话，保留原意、语气和事实 | `<pstack>/skills/unslop/SKILL.md` |
| 汇报本会话上次留言后的进展和待决事项 | `<pstack>/skills/ketchup/SKILL.md` |
| 显式。配置 Cursor 或 Claude Code 的 pstack 角色模型与推理预算 | `<pstack>/skills/setup-pstack/SKILL.md` |
| 分轮澄清业务、产品、UI 或设计决策，可参考已有资料，默认不写文件 | `<matt>/skills/productivity/grilling/SKILL.md` |
| 明确要求维护领域术语或记录符合条件的架构决策 | `<matt>/skills/engineering/domain-modeling/SKILL.md` |
| 显式。分轮讨论并同步更新术语表或 ADR | `<matt>/skills/engineering/grill-with-docs/SKILL.md` |
| 明确需要后台查一手资料，并在仓库保存带出处的研究笔记 | `<matt>/skills/engineering/research/SKILL.md` |
| 交付可交互的产品演示或状态模型，核实保存位置及后续分支和工单权限 | `<matt>/skills/engineering/prototype/SKILL.md` |
| 显式。为跨会话且方向未定的工作建立并维护决策地图 | `<matt>/skills/engineering/wayfinder/SKILL.md` |
| 显式。整理外部反馈、查询待处理队列或对指定工单分诊 | `<matt>/skills/engineering/triage/SKILL.md` |
| 显式。将已讨论的决定整理为规格并发布到指定跟踪系统 | `<matt>/skills/engineering/to-spec/SKILL.md` |
| 显式。将对话、计划或规格拆成带依赖的工单并写入已配置的系统 | `<matt>/skills/engineering/to-tickets/SKILL.md` |
| 独立评审分支、PR 或工作区改动，核对团队规范及已有需求，缺工单配置或规格时说明并按现有材料评审 | `<matt>/skills/engineering/code-review/SKILL.md` |
| 显式。为另一会话或协作者写临时交接材料 | `<matt>/skills/productivity/handoff/SKILL.md` |
| 编写或精简 AGENTS.md、CLAUDE.md 和代理阅读的指引 | `<matt>/skills/productivity/writing-for-agents/SKILL.md` |
| 显式。复盘会话，提出导航、工具或自动检查方面的改进建议 | `<matt>/skills/engineering/retro/SKILL.md` |
| 显式。初始化项目的 Matt 配置、跟踪系统、标签和领域文档位置 | `<matt>/skills/engineering/setup-matt-pocock-skills/SKILL.md` |
<!-- workflow:end -->
