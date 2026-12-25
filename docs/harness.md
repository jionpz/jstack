# 各宿主安装方式与实测状态（v6）

`jstack` 对外装入三个插件（或对应宿主目录）：`pstack`、`matt`、`jstack`（里面只有 `route`、宿主对照表 `harness/<宿主>.md` 与安装器生成的 `here.md`）。上游 `skills/` 与 `docs/` 逐字节保持原样，不打补丁。

## 宿主支持矩阵

| 宿主 | 安装位置 | 模型文件同步 | 对照表 | 安装/更新/卸载实测 | 新会话读文件实测 |
|---|---|---|---|---|---|
| `claude-code` | `CLAUDE_CONFIG_DIR` 用户级 `jstack` marketplace 缓存 | `here.md` + `~/.claude/rules/pstack-models.md` | `harness/claude-code.md` + 上游 `claude-code.md` | 已验证（Claude Code `2.1.327`） | 已验证（新会话准确答出 `playbooks/bug-fix.md` 路径与首段） |
| `codex` | `CODEX_HOME/plugins/cache/jstack/<插件>/<版本>` | `here.md` | `harness/codex.md` | 已验证（`codex` CLI + `debug prompt-input` 目录校验） | 已验证（新会话准确答出 `playbooks/bug-fix.md` 路径与首段） |
| `pi` | `PI_CODING_AGENT_DIR/jstack/<插件>` + `agents/*.md` | `here.md` | `harness/pi.md` | 已验证（`pi` package 注册与卸载回执校验） | 已验证（新会话准确答出 `playbooks/bug-fix.md` 路径与首段） |
| `omp` | `OMP_PLUGINS_DIR/cache/plugins/jstack___<插件>___<版本>` | `here.md` | `harness/omp.md` | 已验证（`omp plugin` 安装与卸载校验） | 已验证（新会话准确答出 `playbooks/bug-fix.md` 路径与首段） |
| `cursor` | `CURSOR_PLUGINS_DIR/local/<插件>`（含 `.cursor-plugin/plugin.json`） | `here.md` + `~/.cursor/rules/pstack-models.mdc` | `harness/cursor.md` | 已验证（含 Cursor 原生 `plugins-loader.cjs` 加载校验） | 未验证（本机无 Cursor 命令行会话入口） |
| `opencode`（仅 2.x） | `~/.config/opencode/skills/route` + `jstack/{pstack,matt}` + `agents/*.md` | `here.md` | `harness/opencode.md` | 已验证（OpenCode `2.5.0`；1.x 拦截零写入、`debug agents` 双子代理、技能目录仅增 `route`） | 已验证（`opencode run --standalone` 准确答出 `playbooks/bug-fix.md` 路径与首段） |
| `generic` | `<目录>/route/`（含 `upstream/{pstack,matt}` 与相对路径 `here.md`） | `here.md` | `harness/generic.md` | 已验证（含整目录搬移后 `doctor` 相对路径校验） | 未验证（通用目录导出，随接入的自建平台或宿主而定） |

> 注：本机 OpenCode `2.5.0` 上实验性端点 `opencode api --standalone GET /api/skill` 在装前与装后均返回空数组 `data: []`，通过真实会话 `skill` 工具目录核对装前为 `["OpenCode", "Report"]`、装后为 `["OpenCode", "Report", "route"]`（严格只多一个 `route`）。

## 归属保护与安全边界

1. **只允许三种安装期加工**：新增宿主清单文件、`agents/` 按宿主换文件头（正文逐字节不变）、在已装好的 `route/` 内生成 `here.md`。
2. **用户改动保护**：每个插件在 `.jstack-receipts/`（Pi 与 OpenCode 2 为 `jstack/.receipts/`）记录文件 SHA-256 回执；发现用户手改过已装文件时拒绝覆盖或删除。`pstack-models.md` 与 `pstack-models.mdc` 若已存在且非 `jstack` 独占写入，不覆盖并打印差异。
3. **零业务仓侵入**：安装、更新、卸载不往业务仓写任何文件，不改用户的全局说明文件与 `opencode.json`；除宿主 CLI 登记或移除本插件条目外，不改动宿主 `settings.json` 中的模型、思考档位、权限等用户自有设置；OpenCode 1.x 在写入任何文件前直接拒绝并提示升级。
