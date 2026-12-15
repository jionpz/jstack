# Keel managed 工作流包

`managed-export` 支持三种固定包：

- 无 `--ticket-id`：JT-01 只读调查包；
- `--route`：JT-04 XS/S/M/L/XL 路线与多 ticket 规划包；
- `--ticket-id`：JT-02C 单 ticket 工程包，允许的规模由协议版本和规划契约决定。

```bash
./jstack managed-export > /tmp/jstack-investigation.json
./jstack managed-export --route > /tmp/jstack-route.json
./jstack managed-export --route --completion-target branch_ready \
  > /tmp/jstack-route-branch-ready.json
./jstack managed-export --route --protocol-version 2.0 --completion-target merged \
  > /tmp/jstack-route-v2-merged.json
./jstack managed-export --ticket-id JT-101 --ticket-title "修复登录回跳" \
  > /tmp/jstack-ticket.json
./jstack managed-export --ticket-id JT-101 --ticket-title "修复登录回跳" \
  --ticket-description "复现步骤、验收标准与边界条件" > /tmp/jstack-ticket.json
./jstack managed-export --ticket-id JT-101 --ticket-title "修复登录回跳" \
  --completion-target pr_ready > /tmp/jstack-ticket-pr-ready.json
./jstack managed-export --ticket-id JT-101 --ticket-title "修复登录回跳" \
  --protocol-version 2.0 --size M --completion-target merged > /tmp/jstack-ticket-v2.json
```

路线包和单 ticket 工程包的 `instructions.stages` 包含完整阶段表及 `Tier` 列。支持结构化层级的调用方可以加 `--with-stage-tiers`，在包顶层得到 `stage_tiers`，其中每个阶段都对应 `{"work": "bulk", "gate": null}` 或一个有裁决层级的对象。该字段参与 `content_digest`。当前 Keel 1.0 的 schema 只接受默认包格式。

## 调查包

导出器读取 `src/flow/skills/route/SKILL.md` 的 Question 路线、阶段表和 `src/managed/investigate.md`，确认只走 execute 后输出 `protocol_version=1.0` 的包。`--root` 只用于显式选择导出来源和测试；不运行该目录的脚本。缺文件、空文件、越界软链或不兼容路线均拒绝。

Keel 接收并保存完整内容和摘要；旧任务不受本地文件或后续升级影响。`source_commit` 记录导出时 HEAD 作为补充来源信息，工作区新增/修改内容的确切身份以 Keel 内容摘要为准。

调查模型没有原生工具，通过 `read_files` 向 Keel 请求相对路径。所有需要人工的问题以 `waiting_decision` 提案提交；Keel 先运行天问并保存建议，再接受真实用户答复。完成报告须引用已观察的路径和内容摘要。

调查包仍是影子模式：不自动批准、不修改源码、不调用 shell、不部署，也不运行完整
L/XL/pstack/land/archive 路线。现有交互式 route、命令权限与插件安装行为保持原有
语义。模型和凭据由 Keel 的运行环境明确配置，不由项目包指定。

验证：`python3 -I -B -m unittest discover -s tests -p 'test_managed_tools.py'` 的确定性测试已加入 `./jstack check`。真实模型
运行由 Keel 的单独验收承担；缺推理 CLI 的静态检查不等于真实模型验收。

## route 工程包

`--route` 导出规划器而不是一张既定 ticket。包内 `route_rules` 固定给出五档规模：

| route_size | 图规模 | ticket 数 |
|---|---|---|
| XS | 一个单文件小改或已知 bug | 1 |
| S | 一个小 ticket，可涉及少量文件 | 1 |
| M | 一个模块或一个清晰行为 | 1..3 |
| L | 跨模块或多项功能 | 2..12 |
| XL | 超过一个会话能承载，或决策仍未明 | 2..20 |

严格模式的 `route_size` 只描述请求本身。两版 strict 都直接导出 `src/managed/plan.md` 全文及其 SHA-256。
Keel 将 `route_rules` 传入规划上下文。导出器在各条 `description` 开头写入包的 `[protocol_version=1.0]`
或 `[protocol_version=2.0]`，前者要求 `XS/S` 节点，后者支持 `XS/S/M`。计划输出的 `schema_version` 均为 `1.0`。
版本标记和指令都纳入包摘要。已绑定的工作流继续使用原包和原摘要，只对新任务导出新包。
`M` 可以规划成一张票，但不能像 `XS/S` 那样跳过规划。两版 planner 都
输出一个 `JstackRoutePlan` JSON，每张 ticket 都有稳定的 `key` / `ticket_id`、单一
目标、验收项和仅限仓库相对路径的 `scope_paths`。`depends_on` 只列真正阻塞本 ticket
的节点；引用必须存在，图必须无环，独立 ticket 不能互相依赖。等待人工的 ticket 不
阻塞其他独立节点。Keel 校验通过后才提交这张图，并按依赖前沿推进。

managed route 按阶段表的 `Managed ticket` 列生成
`route_rules[].stage_path` 和 `stage_templates`。当前协议 1.0 的五档均走
`execute → verify → review → land`。阶段的 provider、门禁、tool profile、完整指令与
`content_digest` 都在包内，Keel 按该版本执行。托管边界见
[ADR-0008](adr/0008-managed-workflow-boundary.md)。

`archive_gate` 原样携带阶段表的 archive 门禁：ticket 只有证据齐全才能关闭；有未提交
工作的 worktree 不得删除；每条教训必须有去向。route 包只携带这道门禁文本，不包含
archive provider，实际关闭与清理仍由 Keel 的 archive 执行器负责。

route 包的 `content_digest` 覆盖除自身以外的完整包，包括五档规则、固定阶段模板、
规划说明、tool policy、停用的 `must_stop` 字段、`archive_gate` 和 `sources`。`sources` 固定记录 8 个
来源（route、阶段表、planner、tool policy 与四个阶段 provider）的路径、
SHA256 和字节数；任一内容变化都会同时改变对应来源摘要和包摘要。`source_commit`
记录导出基线，作为补充来源信息；任务运行时的准确内容身份以包摘要为准。缺文件、
空文件、越界软链、缺 archive gate、缺规模、缺 provider/profile 或内容被替换都会
拒绝导出。

route 的 `completion_target` 缺省为 `pr_ready`，可用 `--completion-target
branch_ready|pr_ready|merged` 显式指定完成边界。与 ticket 模式一样，它只声明完成目标，不执行 push、PR、CI 或 merge（外部副作用权限由 Keel 项目级 owner 策略与受控网关执行）。

与单 ticket 模式的区别：

| | 单 ticket 包 | route 包 |
|---|---|---|
| 输入 | 一个显式 ticket，可带正文 | 一段工程请求，不接收 ticket 参数 |
| size | 1.0：`XS/S`；2.0 strict：`XS/S/M` | `route_size` 为五档，节点遵循相应的 planner 约束 |
| 包形状 | `ticket` + 四个执行阶段 | `route_rules` + planner + 固定阶段模板 |
| 默认完成目标 | `branch_ready` | `pr_ready` |

## 单 ticket 工程包

`--ticket-id` 模式读取同一份阶段表。协议 1.0 的导出如下。

| 阶段 | provider | tool profile |
|---|---|---|
| execute | `flow:execute` | `developer` |
| verify | `flow:verify` | `verifier` |
| review | `flow:review` | `reviewer` |
| land | `flow:land` | `releaser` |

阶段表将 review 标记为托管写入的必经阶段。交互式 XS/S 按 route 的分级规则运行。

Keel 1.0 将 `flow:verify` 派给单独的 QA 阶段，每次尝试接收一份验证结果。
需要两份独立报告的任务必须由 launcher 明确支持双派发与结果汇总。只有单份结果时，
verify 应报告 `blocked`。Keel 1.0 会接受单份通过报告，双验证需要 launcher 增加门禁。
交互式 route 自己派发和收集验证报告。

包会嵌入 route、阶段表、四个 provider 的完整内容；`must_stop` 固定为停用说明，读取
`tool-policy.json` 并生成 stage/profile/harness 映射及 `content_digest`。`sources`
记录每个固定来源的路径、SHA256 与字节数；包的 `content_digest` 覆盖完整包内容，
排除该字段本身。provider 文件缺失、为空、越界软链、stage 行缺 provider/profile、
tool profile 不存在或来源内容变化都会拒绝导出或改变摘要。两种工程包与 `tools export`
共用同一策略校验器，重复字段、未知能力或不完整的宿主映射都会阻止导出。

`completion_target` 缺省为 `branch_ready`，可用 `--completion-target pr_ready`
显式导出 managed 自动交付包。两者都只声明包期望的完成边界：导出器本身不执行
push、PR 或 CI；`pr_ready` 表示后续 Keel 网关必须创建真实 PR 并等待准确 head
SHA 的必需 check 通过。

`--ticket-description` 可选携带 1..20000 字符的 ticket 正文，缺省不写入
`ticket.description`，兼容既有包。

## 自治轮次与自主规划契约（`--protocol-version 2.0` / `--planning-contract advisory`）

显式传入 `--protocol-version 2.0`（见 [ADR-0015](adr/0015-autonomous-managed-contract.md)）时，导出器继续以 `stages.md` 和 `tool-policy.json` 为单一事实源，在不改动默认 `1.0` 行为的前提下增加 `execution_model="autonomous_cycle"`、route 包 `direct_single_ticket_sizes=["XS","S"]` 与 `obligations`（分离 `author_turn` 单轮可组合能力与干净提交结算、`independent_gates` 隔离上下文且排除作者写权限的 `verify`/`review` 可并行义务、以及 `delivery_settlement` 的 `land` 确定性控制面结算），所有新增字段纳入 `content_digest`。

当支持该能力的 Keel 消费者显式传入 `--protocol-version 2.0 --planning-contract advisory` 时，导出器在 route/ticket 顶层声明 `planning_contract="advisory"`、将 `instructions.plan` 切换到 `src/managed/plan-advisory.md`、将 route 规则的 `min_tickets..max_tickets` 放宽为 `1..20`、`direct_single_ticket_sizes` 设为 `["XS","S","M","L","XL"]` 且单 ticket `--size` 接受 `XS/S/M/L/XL`：规模与 `scope_paths` 仅作为规划建议而非票数/权限门禁，仍保留独立 `verify`/`review`、tool-policy、`must_stop`、`content_digest` 与 DAG 无环/唯一 ID/依赖存在性保护；不支持该字段的旧版 Keel 因 schema 严格校验直接拒绝，不会静默误读。同一版本下，省略 `--planning-contract` 与显式传 `strict` 导出的内容和摘要相同。

| 协议组合 | 模式 | 允许 `--size` | route_rules / 直通约束 | 兼容诊断与降级顺序 |
|---|---|---|---|---|
| `1.0`（默认） | `investigation` | 不适用 | 不适用 | 只读调查影子包；传 `2.0` 或 `advisory` 显式报错拒绝 |
| `1.0`（默认/`strict`） | `ticket` / `route` | `ticket`: `XS/S`；`route`: 五档 | 固定四阶段顺序与 `1..1/1..3/2..12/2..20`；规划为 `XS/S` | 在途与旧版 Keel 完全兼容 |
| `2.0`（默认 `strict`） | `ticket` / `route` | `ticket`: `XS/S/M`；`route`: 五档 | `direct_single_ticket_sizes=["XS","S"]`；固定 `route_rules` 与 `XS/S/M` 节点尺寸 | 严格规划提示已更新，重新导出时以新摘要为准；先升级 Keel 再按需启用 `advisory` |
| `2.0 --planning-contract advisory` | `ticket` / `route` | `ticket`: 五档；`route`: 五档 | `route_rules` 为 `1..20`；五档均可单节点直通或自主拆分/重排 | 不支持 `planning_contract` 的旧版 Keel 按严格 schema 报错拒绝；回滚时重新导出 `strict` 即可 |
| 其他未知版本或非法组合 | 任意 | 任意 | 任意 | `managed-export` 与 Keel 均显式报错拒绝 |

验证：`python3 -I -B -m unittest discover -s tests -p 'test_managed_tools.py'` 覆盖调查包、`1.0`/`2.0`/`2.0+advisory` ticket 与 route、三类完成目标、`obligations` 独立写权限隔离校验、未知版本/非法组合诊断、来源摘要、archive gate、摘要稳定性与越界软链。
