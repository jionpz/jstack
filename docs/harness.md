# 宿主安装与实测范围

jstack 分发 `pstack`、`matt` 和 `jstack` 三个插件或对应目录。`jstack` 只含 `route` 索引、`harness/<宿主>.md` 对照表和安装时生成的 `here.md`。

## 本次验证

下表记录在 Linux 临时用户目录中运行 `./jstack smoke` 的范围。测试覆盖安装、重复安装、诊断、更新、卸载、业务仓零改动，以及已装技能和文档与上游逐字节比对。另外从 v6.0.3 在七种安装方式下分别验证了迁移、重复更新和卸载。新会话中的模型行为和实际评审次数未验证。

| 宿主 | 安装位置 | 本次验证范围 |
|---|---|---|
| Claude Code | `CLAUDE_CONFIG_DIR` 用户级 `jstack` marketplace 缓存 | CLI 2.1.327，包含插件清单校验 |
| Codex | `CODEX_HOME/plugins/cache/jstack/<插件>/<版本>` | CLI 0.172.0-alpha.2，包含 `debug prompt-input` 目录检查 |
| Pi | `PI_CODING_AGENT_DIR/jstack/<插件>` 与 `agents/*.md` | CLI 1.12.0，包含包注册与用户设置保护 |
| OMP | `OMP_PLUGINS_DIR/cache/plugins/jstack___<插件>___<版本>` | CLI 19.8.14，包含本地 marketplace |
| Cursor | `CURSOR_PLUGINS_DIR/local/<插件>` | 本地目录、清单与回执。桌面端原生加载器未验证 |
| OpenCode 2 | `OPENCODE_CONFIG_DIR` 下的 `skills/route`、`jstack/{pstack,matt}` 与 `agents/*.md` | CLI 2.6.7，包含代理文件头与 `opencode.json` 保护。1.x 由安装器拒绝 |
| generic | `<目录>/route/` 内含 `upstream/{pstack,matt}` | 整目录搬移后运行 `doctor`，验证相对路径 |

## 项目级安装实测范围

项目级安装（`--project <仓库>`）以 `.agents/` 为主目录，并在 `.claude/skills/jstack-project/` 放置 Claude Code 项目插件副本，子代理定义分别写入 `.cursor/agents/`、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`，不使用符号链接。

| 宿主 | 读取位置 | 实测范围 |
|---|---|---|
| OMP | `.agents/skills/` 与 `.omp/agents/` | CLI 19.4.9，冷克隆下已实测发现全部技能且无重复 |
| Pi | `.agents/skills/` 与 `.pi/agents/` | CLI 1.8.0，冷克隆下已实测发现全部技能且无重复 |
| OpenCode 2 | `.agents/skills/` 与 `.opencode/agents/` | CLI 2.5.0，冷克隆下已实测发现全部技能且无重复，均来自 `.agents/skills/` |
| Claude Code | `.claude/skills/jstack-project/`（项目内插件）与 `.claude/rules/jstack.md` | CLI 2.1.347：经信任对话框（默认选中 `No, exit`，需选 `Yes, I trust this folder`）接受后，`plugin list` 与 `-p` 的 init 事件均加载全部 `jstack-project:` 技能与子代理（共 71 技能、2 子代理）；与个人安装的 `jstack@jstack` 可以共存 |
| Cursor | `.agents/skills/` 与 `.cursor/agents/` | 未验证 |

## 安装边界

- 上游 `skills/` 和 `docs/` 保持原样。安装器可添加宿主清单、转换 `agents/` 的文件头、生成 `route/here.md`。代理正文保持原样。
- `here.md` 记录宿主、对照表和两家上游路径。模型角色配置由上游和宿主管理。旧版全局规则的处理见[迁移说明](scope.md)。
- 每个插件在 `.jstack-receipts/` 记录文件摘要。Pi 与 OpenCode 2 使用 `jstack/.receipts/`。用户修改过的安装文件受回执保护。
- 个人安装不向业务仓写文件，不修改全局说明或 `opencode.json`。宿主 CLI 可能更新插件登记，安装器不改用户设置的模型、推理档位和权限。
- 项目级安装只写入目标仓库的 `.agents/`、`.claude/skills/jstack-project/`、`.claude/rules/jstack.md`、`.cursor/agents/`、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/` 与 `AGENTS.md` 受管块，并由 `.agents/jstack.lock.json` 记录摘要以保护手改文件；不登记到本机配置。
