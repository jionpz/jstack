---
name: route
description: jstack 的任务分流与技能索引。用于代码理解、工程实施与验证、产品和领域决策、架构与 UI 设计、评审与 PR、正式写作、工单和会话协作。简答和低风险轻任务可直接完成。
---

# 按当前交付物选路

尊重用户明确指定的技能和跳过范围。未指定范围的“跳过 jstack”仅限本任务，引文无效。只问路径或用法时不执行。追问复用已读内容，只重判变化的目标、影响或授权。“直接说”“快点”只调整表达和耗时，“不用子代理”只限制执行方式。默认直接交付结果，按需说明证据与缺口。

- 单纯定位、短译、格式整理、修正文档错字等单一、低风险且不影响行为的任务，直接完成并核对，无需读 here.md 或派子代理。改动很小的权限判断、行为不变的代码重构也属于工程任务。
- 主题回顾、问卷、周报和团队邮件草稿，直接在会话中给出。只用可访问且获准的上下文，不推测缺失的历史。生成操作向导时，先区分可执行脚本和纯文字手册。用户自行操作的步骤不代为执行，不收集密钥。
- 理解现状先查相关源码、类型、测试和运行结果。查动机再追提交、PR 和现有决策，区分事实与推断。实现和业务口径冲突时指出差异，查权威依据，仍有分歧才请人决策。
- 目标明确的工程工作交给 pstack 的 `poteto-mode`，由它选择剧本、实验、分工与验证。独立讲解、设计、评审等按表选专项入口。上游内部步骤不再调用 route，不额外派评审或要求先建单。
- 先自行查清事实。仅缺一项影响结果的业务决策时直接问，需分轮推敲再用 Matt 的 `grilling`。阅读术语表、ADR 或设计稿不授权写回。工程实验归 pstack，产品演示才考虑 Matt 原型。
- 每次选一个入口。仅在用户还要下一项交付物时衔接。已有对话、工单或原型可直接交给 pstack，带上已定口径、范围、依赖、可观察的验收条件和操作权限，无需补写规格。只要规格草案或拆分建议时直接在对话中给出，不启动工单流程。只要求讨论、计划或草稿时交付即停。

## 何时写下知识

实现细节从代码获取，可执行的约束优先放入类型、测试或自动检查。计划和交接仅按工作需要保留。对话中解释清楚即可时不建文件。避免给每个功能另配 Spec、调用链或目录说明。

用户或项目要求持久记录时，优先更新已有权威来源中受影响的部分。保留业务定义与依据、UI 目标与交互理由、公共契约和操作说明。架构决策难以逆转、缺少背景就难以理解且确有取舍时，才建议写 ADR。超出范围只提示风险，不自动建文档或清理旧文档。

## 调用边界

定位时读同目录 `here.md`，执行前读当前宿主的 `harness/<宿主>.md` 和所选 `SKILL.md`，已加载则复用。按上游与宿主约定调用。表中“显式”指 Matt 要求用户点名的入口，可提示入口，不能由 route 自行串起。指定技能不扩大权限，明确授权的任务也可用宿主原生能力完成。只借鉴方法时不声称执行过技能。

读取、本地写入、提交、推送、发布、合并、删除按用户和项目已授权的范围分别处理。草稿不发布，查状态不代办，建单不实施。生产发布与回滚遵循项目约定。含工单、远端或敏感数据的操作先核对目标和权限。缺跟踪系统或标签配置时不代为初始化，先交付可完成部分。

遵守宿主限制，缺能力时如实说明受限步骤和未验证项。选集不含 TLA+/Lean 形式化验证及 `docs/guide/`。安装异常可用 `jstack doctor` 排查。

<!-- workflow:start 由 jstack.json 生成，不要手改 -->
| 需要什么 | 上游入口 |
|---|---|
| 走读代码、理解运行路径、定位模块归属和分层 | `<pstack>/skills/how/SKILL.md` |
| 追溯设计动机、变更原因、回归历史或阈值依据 | `<pstack>/skills/why/SKILL.md` |
| 带新人分步理解一个子系统的机制与历史取舍 | `<pstack>/skills/teach/SKILL.md` |
| 只读工程调查、比较方案、排查故障、分析运行时或已有采样 | `<pstack>/skills/poteto-mode/SKILL.md` |
| 开发、修复、重构、迁移、工程实验、分期计划、性能优化、视觉回归、评测、创建或验证技能、生成供用户自行操作的分步向导或脚本 | `<pstack>/skills/poteto-mode/SKILL.md` |
| 接手已定工单、恢复或安全暂停工程任务、长时执行、清理工作树 | `<pstack>/skills/poteto-mode/SKILL.md` |
| 开 PR、查询 PR 或 CI、处理评审线程、按授权合并 PR | `<pstack>/skills/poteto-mode/SKILL.md` |
| 单独设计类型、接口、模块和职责边界 | `<pstack>/skills/architect/SKILL.md` |
| 评估改动对其他调用方或模块的影响 | `<pstack>/skills/blast-radius/SKILL.md` |
| 对抗性或多模型评审，验证能否实际破坏设计或改动 | `<pstack>/skills/interrogate/SKILL.md` |
| 核查性能测量或优化数字是否可信 | `<pstack>/skills/benchmark-checklist/SKILL.md` |
| 单独核验实际产物和运行结果 | `<pstack>/skills/principle-prove-it-works/SKILL.md` |
| 为项目创建可复用的真实行为验收技能 | `<pstack>/skills/create-verification-skill/SKILL.md` |
| 核对或维护已有验收技能，区分只读审计和获准修订 | `<pstack>/skills/maintain-verification-skill/SKILL.md` |
| 起草或审阅 README、RFC、业务规则、架构说明、UI 设计原则、操作手册、PR 说明或提交信息 | `<pstack>/skills/technical-writing/SKILL.md` |
| 润色成稿，保留原意、语气和事实 | `<pstack>/skills/unslop/SKILL.md` |
| 汇报本会话上次留言后的进展和待决事项 | `<pstack>/skills/ketchup/SKILL.md` |
| 配置 pstack 模型和预算 | `<pstack>/skills/setup-pstack/SKILL.md` |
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
