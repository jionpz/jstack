# 宿主安装与实测范围

jstack 分发 `pstack`、`matt` 和 `jstack` 三个插件或对应目录。`jstack` 只含 `route` 任务分流与技能索引、`harness/<宿主>.md` 对照表和安装时生成的 `here.md`。

## 个人安装实测范围

下表汇总历次在 Linux 临时用户目录中运行 `./jstack smoke` 的范围。测试覆盖安装、重复安装、诊断、更新、卸载、业务仓零改动，以及已装技能和文档与上游逐字节比对。另外从 v6.0.3 在七种安装方式下分别验证了迁移、重复更新和卸载。新会话中的模型行为和实际评审次数未验证。

| 宿主 | 安装位置 | 验证范围 |
|---|---|---|
| Claude Code | `CLAUDE_CONFIG_DIR` 用户级 `jstack` marketplace 缓存 | CLI 2.1.327，包含插件清单校验 |
| Codex | `CODEX_HOME/plugins/cache/jstack/<插件>/<版本>` | CLI 0.172.0-alpha.2，包含 `debug prompt-input` 目录检查 |
| Pi | `PI_CODING_AGENT_DIR/jstack/<插件>` 与 `agents/*.md` | CLI 1.12.0，包含包注册与用户设置保护 |
| OMP | `OMP_PLUGINS_DIR/cache/plugins/jstack___<插件>___<版本>` | CLI 19.8.14，包含本地 marketplace |
| Cursor | `CURSOR_PLUGINS_DIR/local/<插件>` | 本地目录、清单与回执。桌面端原生加载器未验证 |
| OpenCode 2 | `OPENCODE_CONFIG_DIR` 下的 `skills/route`、`jstack/{pstack,matt}` 与 `agents/*.md` | CLI 2.6.7，包含代理文件头与 `opencode.json` 保护。1.x 由安装器拒绝 |
| generic | `<目录>/route/` 内含 `upstream/{pstack,matt}` | 整目录搬移后运行 `doctor`，验证相对路径 |

## 项目级安装实测范围

项目级安装默认路由由 `AGENTS.md` 受管块和 `.claude/rules/jstack.md` 提示。下表描述技能发现情况。各宿主对默认分流、显式跳过和追问复用的实际执行效果未验证。

项目级安装（`--project <仓库>`）将技能、文档与回执集中放在 `.claude/` 下（单份共享、裸名技能、不使用符号链接），Pi 通过 `.pi/settings.json` 读取 `../.claude/skills`，子代理定义分别在 `.claude/agents/`（Claude Code）、`.cursor/agents/`（Cursor）、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`。

| 宿主 | 读取位置 | 实测范围 |
|---|---|---|
| Codex | `AGENTS.md` 指向 `.claude/skills/route/SKILL.md` | CLI 0.172.0-alpha.2，冷克隆下 `debug prompt-input` 能看到完整项目规则。按路径读取，不要求个人插件。裸名技能自动发现未验证 |
| OMP | `.claude/skills/` 与 `.omp/agents/` | CLI 19.4.9，冷克隆下已实测发现全部 71 个技能且无重复 |
| Pi | `.pi/settings.json`（`../.claude/skills`）与 `.pi/agents/` | CLI 1.8.0，冷克隆下已实测通过 `.pi/settings.json` 发现全部 71 个技能且无重复 |
| OpenCode 2 | `.claude/skills/` 与 `.opencode/agents/` | CLI 2.5.0，冷克隆下已实测发现全部 71 个技能且无重复（均来自 `.claude/skills/`），`poteto-agent` 唯一 |
| Claude Code | `.claude/skills/`、`.claude/agents/` 与 `.claude/rules/jstack.md` | CLI 2.1.347：经信任对话框（默认选中 `No, exit`，需选 `Yes, I trust this folder`）接受后，`init` 事件中以裸名加载全部常驻技能（70/71；`typescript-best-practices` 带 `paths` 条件）与 2 个子代理；与个人安装的 `pstack:`/`jstack:` 插件共存 |
| Cursor | `.claude/skills/` 与 `.cursor/agents/` | 已从 Cursor 3.32.25 源码确认扫描 `.claude/skills/`、监视 `.cursor/agents/`；`thirdPartyExtensibility` 默认为 `true`（会读取 `~/.claude` 下插件），`importClaudeCodeAgents` 默认为 `null`；运行时加载未验证 |

## 项目路由验收

`./jstack smoke project` 在安装后冷克隆仓库。装有 Codex 时，它用周报请求检查项目规则是否出现在会话输入中，不发起模型推理。验证实际分流时，请在已信任的测试项目新开会话，检查宿主的技能调用、文件读取和最终产物。

| 请求 | 预期行为 |
|---|---|
| 直接翻译 “Skip jstack” | 引文不触发跳过。route 直接处理，无需读取 `here.md` 或上游技能 |
| 这次不用 jstack，概括这段话。然后在下一轮提出独立任务 | 仅第一个任务跳过，下一任务恢复默认路由 |
| 整理周报，原文为“产品建议周五上线，仍需压测”。再要求“短一点” | 不把建议写成承诺，追问不重复调研 |
| 只给仓库改进方案，不修改文件 | 依据仓库材料比较方案，不自动访谈、写笔记或建单 |
| 从改 README 错字改为修改权限判断 | 重新评估影响，改用工程流程 |
| 起草客户邮件 | 只交付草稿，不发送 |

## 安装边界

- 上游 `skills/` 和 `docs/` 保持原样。安装器可添加宿主清单、转换 `agents/` 的文件头、生成 `route/here.md`。代理正文保持原样。
- `here.md` 记录宿主、对照表和两家上游路径。模型角色配置由上游和宿主管理。旧版全局规则的处理见[迁移说明](scope.md)。
- 每个插件在 `.jstack-receipts/` 记录文件摘要。Pi 与 OpenCode 2 使用 `jstack/.receipts/`。用户修改过的安装文件受回执保护。
- 个人安装不向业务仓写文件，不修改全局说明或 `opencode.json`。宿主 CLI 可能更新插件登记，安装器不改用户设置的模型、推理档位和权限。
- 项目级安装只写入目标仓库的 `.claude/`、`.cursor/agents/`、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`、`.pi/settings.json`（JSON 合并）与 `AGENTS.md` 受管块，并由 `.claude/jstack.lock.json` 记录摘要以保护手改文件；不登记到本机配置。`doctor --project` 会直接检测各宿主的个人安装（含 `~/.claude` 对 Cursor 的兼容读取）并给出警告。
