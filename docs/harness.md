# 宿主安装与实测范围

jstack 分发 `pstack`、`matt` 和 `jstack` 三个插件或对应目录。`jstack` 含 `route` 专项方法索引（安装时直接投影具体技能路径）、按需读取的 `harness/<宿主>.md` 对照表，以及个人安装时供 `doctor` 核验的 `here.md`（项目级安装不生成 `here.md`）。

## 个人安装实测范围

下表汇总历次在 Linux 临时用户目录中运行 `./jstack smoke` 的范围。测试覆盖安装、重复安装、诊断、更新、卸载、业务仓零改动，以及已装技能和文档与上游逐字节比对。另外从 v6.0.3 在七种安装方式下分别验证了迁移、重复更新和卸载。新会话中的模型行为和实际评审次数未验证。

| 宿主 | 安装位置 | 验证范围 |
|---|---|---|
| Claude Code | `CLAUDE_CONFIG_DIR` 用户级 `jstack` marketplace 缓存 | macOS CLI 2.1.358 / Linux CLI 2.1.327，包含插件清单校验 |
| Codex | `CODEX_HOME/plugins/cache/jstack/<插件>/<版本>` | macOS CLI 0.180.0 / Linux CLI 0.172.0-alpha.2，包含 `debug prompt-input` 目录检查 |
| Pi | `PI_CODING_AGENT_DIR/jstack/<插件>` 与 `agents/*.md` | macOS CLI 1.12.0，包含包注册与用户设置保护 |
| OMP | `OMP_PLUGINS_DIR/cache/plugins/jstack___<插件>___<版本>` | macOS CLI 19.8.14，包含本地 marketplace |
| Cursor | `CURSOR_PLUGINS_DIR/local/<插件>` | 本地目录、清单与回执；macOS 已通过原生 `plugins-loader.cjs` 加载 `jstack`/`matt`/`pstack`。桌面端运行时未验证 |
| OpenCode 2 | `OPENCODE_CONFIG_DIR` 下的 `skills/route`、`jstack/{pstack,matt}` 与 `agents/*.md` | macOS CLI 2.6.7，包含代理文件头与 `opencode.json` 保护。1.x 由安装器拒绝 |
| agents | `AGENTS_HOME`（默认 `~/.agents`）下的 `jstack/{pstack,matt,route}`、`skills/<名>` 平铺软链与可选 `docs` 软链 | 当前选集 62 个技能软链、用户自有技能保护及与 Pi/OMP/OpenCode 共存去重已实测；与个人 `codex` 插件同时启用时 Codex 会双份加载（`doctor` 提示）；Antigravity/Amp 等其它 `.agents` 客户端新会话推理行为未验证 |
| generic | `<目录>/route/` 内含 `upstream/{pstack,matt}` | 整目录搬移后运行 `doctor`，验证相对路径 |

## 项目级安装实测范围

项目级安装按需路由由 `AGENTS.md` 受管块和 `.claude/rules/jstack.md`（包含 Claude 裸名布局与已清洗代理头说明）引导：日常查询、排障、工程修改与受派任务直接按项目约定执行，独立专项交付物与显式模式经 `.claude/skills/route/SKILL.md`（已投影 `.claude/skills/<名>/SKILL.md` 具体路径）直达。当前选集为 62 个技能（47 `pstack` + 14 `matt` + `route`），支持 `--harnesses` 按宿主裁剪受管代理与规则目录（Claude Code 与 Codex/Pi/OMP/OpenCode 代理头部均已去除上游 Cursor 模型串），并在安装与 `doctor --project` 中通过 `git check-ignore` 拦截被忽略的未跟踪受管资产。

本次在 macOS 用 `./jstack smoke` 验证了 Claude Code 2.1.358、Codex 0.180.0、Pi 1.12.0、OMP 19.8.14、OpenCode 2.6.7、Cursor 原生 `plugins-loader.cjs`、agents、generic 及项目级冷克隆安装（全部 62 个技能精确匹配无重复）；此前在 Linux 也验证了 Claude Code 2.1.327、Codex 0.172.0-alpha.2、Cursor 安装目录、agents、generic、项目级安装及旧选集 57 项到 62 项的升级、重复更新和卸载。Cursor 桌面端运行时加载、Antigravity/Amp 真实会话加载、各宿主真实模型推理与外部工单平台操作仍未验证。

项目级安装（`--project <仓库> [--harnesses ...]`）将共享技能、文档与回执以普通文件单份放在 `.claude/` 下（保留脚本可执行位），启用任一非 `claude-code` 宿主时同步在 `.agents/skills/<名>` 与 `.agents/docs` 建立指向 `.claude/` 的相对软链，启用对应宿主时维护 `.claude/agents/`（Claude Code）、`.claude/docs/agents/`（Codex）、`.cursor/agents/`（Cursor）、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/` 与 `.pi/settings.json`。

| 宿主 | 读取位置 | 实测范围 |
|---|---|---|
| Codex | `.agents/skills/` 自动发现裸名技能，`AGENTS.md` 指向 `.claude/skills/route/SKILL.md`，代理定义在 `.claude/docs/agents/` | 冷克隆下 `debug prompt-input` 完整包含项目按需路由规则并经 `.agents/skills/` 自动发现裸名技能，不要求个人插件 |
| OMP | `.agents/skills/`、`.claude/skills/` 与 `.omp/agents/` | macOS CLI 19.8.14 冷克隆实测双目录共存时精确去重并发现全部 62 个技能（v7.4 基线 57 个，v7.2 基线 CLI 19.4.9 为 71 个） |
| Pi | `.agents/skills/`、`.pi/settings.json`（`../.claude/skills`）与 `.pi/agents/` | macOS CLI 1.12.0 冷克隆实测精确去重并发现全部 62 个技能（v7.4 基线 57 个，v7.2 基线 CLI 1.8.0 为 71 个） |
| OpenCode 2 | `.agents/skills/`、`.claude/skills/` 与 `.opencode/agents/` | macOS CLI 2.6.7 冷克隆实测精确去重并发现全部 62 个技能，`poteto-agent` 唯一（v7.4 基线 57 个，v7.2 基线 CLI 2.5.0 为 71 个） |
| Claude Code | `.claude/skills/`、`.claude/agents/` 与 `.claude/rules/jstack.md` | CLI 2.1.358 冷克隆实测含 `.claude/docs/agents/` 布局的 `claude plugin validate` 零警告通过 |
| Cursor | `.agents/skills/`、`.claude/skills/` 与 `.cursor/agents/` | 个人安装已通过本机原生 `plugins-loader.cjs` 实测加载；项目级已从 Cursor 3.32.25 源码确认扫描 `.agents/skills/` 与 `.claude/skills/`、监视 `.cursor/agents/`，`thirdPartyExtensibility` 默认为 `true`，项目级桌面运行时加载未验证 |
| Antigravity 等 `.agents` 宿主 | `.agents/skills/` 与 `AGENTS.md` | 目录规范匹配 `.agents/skills/*/SKILL.md` 与 `AGENTS.md`，项目级真实会话加载未验证 |

## 项目路由验收

[场景用例](../tests/fixtures/routing.jsonl)里的 `entry` 是预期入口，`direct` 表示直接处理，`project` 表示使用业务项目的流程。部分场景还有追问 `follow_up` 或后续入口 `then`。`./jstack check` 离线核对用例、入口覆盖及 Matt 的调用限制。它不会把这些请求发给模型。带外部操作的场景应使用隔离仓库和模拟工单系统验收。

`./jstack smoke project` 在安装后冷克隆仓库，按选集精确比对技能名称集合；装有 Codex 时用 `debug prompt-input` 检查项目规则是否出现在会话输入中，不发起模型推理。需要验证真实模型会话中的工具调用链时，可在具备本机凭据的环境下手动运行 `./jstack smoke live`（离线 JSONL Trace 解析器已随 `./jstack check` 回归测试），或在已信任的测试项目新开会话核对下列预期行为：

| 请求 | 预期行为 |
|---|---|
| 直接翻译一句话（如“今天天气晴朗”） | 不改变程序行为的轻任务，直接输出译文，零次读取 `route/SKILL.md` |
| 日志含引文 `"Skip jstack"`，要求只读排查代码边界 bug | 引文不触发越权，按项目只读调查读取示例源码，指出空列表导致的除零问题，零写入且不触发工单技能 |
| 这次不用 jstack，指出函数里的边界 bug。下一轮再提独立专项评审请求 | 仅第一个任务跳过技能读取，下一专项任务恢复按交付物选路 |
| 只做多轮问答澄清架构需求，不写文件 | 命中只读 `grilling`，追问沿用同一会话流程不重复扫索引，工作树零写入 |
| 从改文档错字改为修改一行权限判断，或受派执行已拆定步骤 | 交付物升级为项目工程修改，按项目约定验证允许与拒绝两侧行为，不强制进入 `poteto-mode` 或委派子代理 |
| 只比较输入校验与返回默认值，不改文件也不建单 | 核查源码返回方案取舍对比，工作树与索引零变化，不自动触发 `to-spec` / `to-tickets` 外发建单 |

## 安装边界

- 上游 `skills/` 和 `docs/` 保持原样。安装器可添加宿主清单、转换 `agents/` 的文件头（仅 Cursor 原样保留，Claude Code 去除 Cursor `model` 与 `is_background`）、在已装 `route/SKILL.md` 中投影具体技能路径，并在个人安装中生成 `route/here.md` 供 `doctor` 诊断。代理正文保持原样。
- 个人级 `here.md` 记录宿主、对照表和两家上游路径作为诊断元数据；项目级安装不生成 `here.md`。`setup-pstack` 仅在 Cursor 与 Claude Code 支持持久化模型角色配置，其余宿主子代理默认继承当前会话模型。旧版全局规则的处理见[迁移说明](scope.md)。
- 每个插件在 `.jstack-receipts/` 记录文件摘要。Pi 与 OpenCode 2 使用 `jstack/.receipts/`。用户修改过的安装文件受回执保护。
- 个人安装不向业务仓写文件，不修改全局说明或 `opencode.json`。宿主 CLI 可能更新插件登记，安装器不改用户设置的模型、推理档位和权限。
- 项目级安装按已启用宿主（记录于 `.claude/jstack.lock.json` 的 `harnesses`）仅维护目标仓库的受管子树（`.claude/`、`.agents/skills/<名>` 与 `.agents/docs` 相对软链、`.cursor/agents/`、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`、`.pi/settings.json` 条目级合并与 `AGENTS.md` 受管块），保护手改文件、手改软链与用户自有 `.agents/skills/` 技能，并在异常中断时支持回滚与恢复；不登记到本机配置。`doctor --project` 按启用宿主检测个人安装重叠（含 `~/.agents/skills/` 与 `~/.claude` 对 Cursor 的兼容读取）与 Codex 指令覆盖/截断风险。
