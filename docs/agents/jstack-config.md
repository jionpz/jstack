# jstack config: 用户级与仓库级字段表与 gbrain 接入

字段表出自 [ADR-0006](../adr/0006-project-level-install.md) 与 [ADR-0019](../adr/0019-thin-skill-first-flow.md)。字段之外的键向前兼容；`./jstack check` 拒绝禁用键与类型错误。

| 层 | 路径 | 内容 |
|---|---|---|
| 用户级 | `~/.jstack/config.json`（可用 `JSTACK_USER_CONFIG` 覆盖） | 跨仓库不变项（`memory.gbrain`）；模型与权限由宿主管理（[ADR-0009](../adr/0009-model-choice-belongs-to-the-harness.md)） |
| 仓库级 | `<repo>/.jstack/config.json`（可用 `JSTACK_REPO` 覆盖定位） | 随仓库变化项：`tracker`、`domain_docs`、`verify`、`memory`、`capabilities` |

## 解析与配置字段

| 作用域 | 字段 | 类型 / 默认值 | 读取方与说明 |
|---|---|---|---|
| 用户级 | `memory.gbrain` | boolean (`false`) | 归档期可选 gbrain 写回；仓库级可覆盖 |
| 仓库级 | `tracker.type` | `"github"` \| `"local"`（有 GitHub remote 则 `github`） | `flow:archive`（见 `docs/agents/issue-tracker.md`） |
| 仓库级 | `tracker.local_dir` / `label` | `docs/agents/tickets` + `.scratch/<slug>/issues/`；`ready-for-agent` | 本地 ticket 目录与可派发标签 |
| 仓库级 | `domain_docs.glossary` | `GLOSSARY.md`（仓内文件路径） | `flow:route`、`flow:verify`、`flow:archive`、`spec:domain-modeling` |
| 仓库级 | `domain_docs.conventions` | `docs/agents/conventions`（目录或单个 `.md` 文件，不得覆盖 `adr`/`glossary` 父目录） | `flow:route`、`flow:verify`、`flow:archive`（`spec:domain-modeling` 仅管理术语表与 ADR，不读取此字段） |
| 仓库级 | `domain_docs.conventions_mode` | `"write"` \| `"propose"` \| `"off"`（默认 `"write"`） | `flow:archive`：`write` 直接写单文件或 `<dir>/<topic>.md`；`propose` 仅在 PR 摘要提议候选；`off` 跳过 |
| 仓库级 | `domain_docs.adr` / `adr_max` | `docs/adr` / 正整数 (`50`) | `flow:route`、`flow:verify`、`flow:archive`、`jstack doctor` 活跃 ADR 水位检查 |
| 仓库级 | `verify.command` / `timeout_s` | string \| null / 正数 (`600`) | 配合 `jstack verify` 与可选 `jstack pre-push` 执行 |
| 仓库级 | `memory.gbrain` | boolean (`false`) | 覆盖用户级；显式为 `true` 时在归档期写回 gbrain |
| 仓库级 | `capabilities.{skills,agents,mcp,settings}` | object / 数组 | 项目级自定义能力投影（由 `project-install.py` 与 `doctor` 校验；`mcp`/`settings` 冻结为仅维护兼容，不新增扩展） |

禁用键（出现即报错）：`models`、`providers`、`api_key`、`install`、`scope`。

## 接入 gbrain 项目记忆

`memory.gbrain` 默认 `false`：未开启时 `flow:archive` 零噪声跳过 gbrain 写回，仅维护 `GLOSSARY.md` 与免冲突 ADR。确认需跨会话持久化状态、决策与教训时，在 `~/.jstack/config.json` 或 `<repo>/.jstack/config.json` 中启用 `"memory": { "gbrain": true }`（归档约定见 [`src/flow/skills/archive/SKILL.md`](../../src/flow/skills/archive/SKILL.md)）：

- **已有远程 gbrain**：先通过 MCP 读取一张已知页面确认连通，凭据放环境变量或密钥管理器。
- **首次使用本地 gbrain**：安装 `gbrain` CLI 后运行 `gbrain setup claude-code --surface starter --no-providers --no-capture --dry-run`（Codex 替换为 `codex`），确认无误后去掉 `--dry-run`。
- **验证接线与读写**：运行 `gbrain doctor --only harness_wiring` 检查本地 MCP 接线，再验证 `put_page` 与 `get_page`。
