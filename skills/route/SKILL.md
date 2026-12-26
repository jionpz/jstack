---
name: route
description: 需要在 pstack 和 matt 之间选技能或查找已安装的入口时使用。
---

# 技能索引

读同目录的 `here.md`，取得 `<pstack>`、`<matt>` 和宿主对照表的路径。相对路径从本目录算起。

用户已指定技能时直接定位该技能。否则按当前请求查下表。只问用法或路径时只回答问题。执行任务时读宿主对照表和对应的上游 `SKILL.md`。对照表解释工具、字段和路径，具体步骤由上游技能决定。

表中各行相互独立。已进入上游流程时沿用当前入口。缺文件时说明缺失路径，可用 `jstack doctor` 排查。

技能索引不授予额外权限。操作范围遵守用户授权、宿主限制和项目规则。

<!-- workflow:start 由 jstack.json 生成，不要手改 -->
| 需要什么 | 上游入口 |
|---|---|
| 了解 pstack 的用法或查找剧本 | `<pstack>/skills/poteto-help/SKILL.md` |
| 配置 pstack 模型和预算 | `<pstack>/skills/setup-pstack/SKILL.md` |
| 用 pstack 排查问题、修 bug、开发、重构、优化性能、接手任务或开 PR | `<pstack>/skills/poteto-mode/SKILL.md` |
| 单独设计类型、接口或模块结构 | `<pstack>/skills/architect/SKILL.md` |
| 分析改动的影响范围 | `<pstack>/skills/blast-radius/SKILL.md` |
| 请求对抗性评审或多模型评审 | `<pstack>/skills/interrogate/SKILL.md` |
| 初始化项目的 matt 工程技能配置 | `<matt>/skills/engineering/setup-matt-pocock-skills/SKILL.md` |
| 通过问答梳理想法 | `<matt>/skills/productivity/grilling/SKILL.md` |
| 结合仓库文档澄清需求和设计 | `<matt>/skills/engineering/grill-with-docs/SKILL.md` |
| 梳理领域术语或记录架构决策 | `<matt>/skills/engineering/domain-modeling/SKILL.md` |
| 查阅一手资料并整理研究笔记 | `<matt>/skills/engineering/research/SKILL.md` |
| 规划跨会话的大型任务和待决问题 | `<matt>/skills/engineering/wayfinder/SKILL.md` |
| 制作原型验证设计 | `<matt>/skills/engineering/prototype/SKILL.md` |
| 将讨论整理成规格并发布到任务系统 | `<matt>/skills/engineering/to-spec/SKILL.md` |
| 将方案拆成任务单 | `<matt>/skills/engineering/to-tickets/SKILL.md` |
| 准备会话交接 | `<matt>/skills/productivity/handoff/SKILL.md` |
<!-- workflow:end -->
