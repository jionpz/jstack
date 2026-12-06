# jstack config: 用户级与仓库级字段表与 gbrain 接入

字段表出自 [ADR-0006](../adr/0006-project-level-install.md)。字段之外的键向前兼容；`./jstack check` 拒绝禁用键与类型错误。

| 层 | 路径 | 内容 |
|---|---|---|
| 用户级 | `~/.jstack/config.json`（可用 `JSTACK_USER_CONFIG` 覆盖） | 跨仓库不变项（`memory.gbrain`、通知预留）；模型与预算已交回 harness（[ADR-0009](../adr/0009-model-choice-belongs-to-the-harness.md)） |
| 仓库级 | `<repo>/.jstack/config.json`（可用 `JSTACK_REPO` 覆盖定位） | 随仓库变化项：`tracker`、`domain_docs`、`stages_file`、`verify`、`memory` |

## 解析与配置字段

- 仓库级覆盖用户级；数组整体覆盖。JSON 非法或类型错误时 `prompt` 注入警告且 `./jstack check` 失败；`must_stop` / `must_stop_enabled` 已停用（[ADR-0010](../adr/0010-command-permissions-belong-to-the-harness.md)），`./jstack doctor` 提示清理，各端模型绑定与权限见 [Harness 手册](../harness.md)。

| 作用域 | 字段 | 类型 / 默认值 | 读取方与说明 |
|---|---|---|---|
| 用户级 | `memory.gbrain` | boolean (`false`) | 归档期可选 gbrain 写回；仓库级可覆盖 |
| 用户级 | `notifications.{channel,target}` | string \| null (`null`) | 预留（#13），写入报"未支持" |
| 仓库级 | `tracker.type` | `"github"` \| `"local"`（有 GitHub remote 则 `github`） | `route`、`flow:archive`、`stage.sh`、`report.py`（见 `docs/agents/issue-tracker.md`） |
| 仓库级 | `tracker.local_dir` / `label` | `docs/agents/tickets` + `.scratch/<slug>/issues/`；`ready-for-agent` | 本地 ticket 目录与可派发标签 |
| 仓库级 | `domain_docs.glossary` / `conventions` | `GLOSSARY.md` / `docs/agents/conventions` | `flow:archive`、`spec:domain-modeling` |
| 仓库级 | `domain_docs.adr` / `adr_max` | `docs/adr` /正整数 (`50`) | `flow:archive`、`jstack doctor` 活跃 ADR 水位检查 |
| 仓库级 | `stages_file` | string \| null (`null`) | 相对仓库根的整表替换路径；必须含 `execute` |
| 仓库级 | `verify.command` / `timeout_s` | string \| null / 正数 (`600`) | 受信任项目验证命令，配合单轨 `tree receipt` 执行 |
| 仓库级 | `memory.gbrain` | boolean (`false`) | 覆盖用户级；显式为 `true` 时在归档期写回 gbrain |

禁用键（出现即 `./jstack check` 报错）：`models`、`provider`、`api_key`、`install`、`scope`。旧版 `jstack models` 遗留的规则/配置块不再读取或更新，可由用户按 `doctor` 提示手动清理。

## 接入 gbrain 项目记忆

`memory.gbrain` 默认 `false`：未开启时 `flow:archive` 零噪声跳过 gbrain 写回，仅维护 `GLOSSARY.md` 与免冲突 ADR。确认需跨会话持久化状态、决策与教训时，在 `~/.jstack/config.json` 或 `<repo>/.jstack/config.json` 中启用 `"memory": { "gbrain": true }`（归档约定见 [`src/flow/skills/archive/SKILL.md`](../../src/flow/skills/archive/SKILL.md)）：

- **已有远程 gbrain**：先通过 MCP 读取一张已知页面确认连通，凭据放环境变量或密钥管理器（见 [远程接入指南](https://github.com/garrytan/gbrain/blob/stable/docs/guides/hosted-harness-access.md)）。
- **首次使用本地 gbrain**：从 [gbrain 官方发行源](https://github.com/garrytan/gbrain) 安装 CLI，预览并运行 starter 初始化（本地 PGLite 库，多工具共享需托管于同一 MCP 进程；已维护统一规则文件时可加 `--no-instructions`，详见 [gbrain setup 指南](https://github.com/garrytan/gbrain/blob/stable/docs/guides/setup.md)）：

```bash
gbrain setup claude-code --surface starter --no-providers --no-capture --dry-run
# Codex 将 claude-code 替换为 codex；确认无误后去掉 --dry-run
```

- **验证接线与读写**：运行 `gbrain doctor --only harness_wiring` 检查本地 MCP 接线（`jstack doctor` 检查 JStack 插件与项目入口），再在不同会话分别测试 `put_page` 与 `get_page` 验证读写权限。

## 校验（`./jstack check`）

1. 两级配置 JSON 合法、字段类型正确，仓库级不含禁用键。
2. `stages_file` 存在、可解析且包含 `execute`，表内所有 provider 在 7 种布局下可被 `locate.sh` 找到。
