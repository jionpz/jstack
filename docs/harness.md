# Harness 能力、模型、权限与五端映射（v5）

模型选择、权限审批、沙箱边界与回合结束均由各宿主原生承担（[ADR-0009](adr/0009-model-choice-belongs-to-the-harness.md)、[ADR-0010](adr/0010-command-permissions-belong-to-the-harness.md)、[ADR-0016](adr/0016-harness-boundary.md)）。v5 移除全部项目级受管投影与每轮运行期 Hook（[ADR-0021](adr/0021-self-contained-repo-and-personal-plugins.md)）。

## 宿主能力对照矩阵

| 维度 | Claude Code | Pi | OMP | Cursor | Codex | OpenCode 2 |
|---|---|---|---|---|---|---|
| **发布分级** | 一等 | 一等 | 尽力而为 | 尽力而为（含团队冷克隆验收） | 原生发现 | 仅通用仓库入口 |
| **个人插件安装** | `marketplace` (`CLAUDE_CONFIG_DIR`) | 按插件本地 package (`PI_CODING_AGENT_DIR/jstack/<p>`) | `omp plugin` (`OMP_PLUGINS_DIR`) | 本地目录副本 (`CURSOR_PLUGINS_DIR/local/<p>`) | `codex plugin` (`CODEX_HOME`) | 不支持（直接读根 `AGENTS.md`） |
| **调用前缀** | `/flow:route` | `/skill:route` | `/skill:route` | `/route` | `$flow:route` | 按仓库说明直接工作 |
| **委派能力** | 原生子代理 | 需用户自装 `@tintinweb/pi-subagents`，否则 `direct` | 宿主子代理（尽力而为） | 原生子代理 | 目录发现已离线验证，模型/委派运行未验证 | 宿主自身能力 |
| **归属回执位置** | `<CLAUDE_CONFIG_DIR>/plugins/.jstack-receipts/` | `<PI_AGENT_DIR>/jstack/.receipts/` | `<OMP_PLUGINS_DIR>/.jstack-receipts/` | `<CURSOR_PLUGINS_DIR>/.jstack-receipts/` | `<CODEX_HOME>/plugins/.jstack-receipts/` | 无 |
| **命令权限边界** | `.claude/settings.json` + 沙箱 | 容器/OS 与子代理边界 | 容器/OS（`--auto-approve`） | Allowlist / Denylist + 沙箱 | `approval_policy` / `sandbox_mode` | 宿主自身权限 |

## 宿主注意事项

1. **Cursor**：`pstack` 经 `patches/pstack-cursor/rules.tsv` 转换为 Cursor 原生树（`plugins/pstack-cursor`，`is_background: true`、去除非 Cursor adapter 提示），manifest `name` 保持 `pstack`。本地安装使用普通目录复制以兼容 Cursor 加载器；外部符号链接会被 `doctor --harness cursor` 标记为损坏。
2. **Pi**：每个插件独立构建临时本地 package（`jstack-flow`、`jstack-spec`、`jstack-pstack`），因此 `--plugins flow` 不会连带安装 `spec` 或 `pstack`。仅安装 `pstack` 时写入 `agents/{poteto-agent,comment-sicko}.md`，不自动安装第三方子代理包；保留 `settings.json` 原有权限位与其他键。
3. **Codex**：`CODEX_HOME` 不存在时安装器会先创建目录。`spec` 中 6 个带 `allow_implicit_invocation: false` 的技能不会出现在自动目录中，但磁盘仍可读，`doctor --harness codex` 会如实区分目录可见与显式调用数量。
4. **OMP**：`install`/`uninstall` 通过 `omp plugin` 管理用户级插件，归属校验忽略 `node_modules` 与 `.DS_Store`。
5. **OpenCode 2**：明确取消 v4 项目级专用投影；`jstack install|uninstall|doctor --harness opencode` 会显式报不支持并保持项目零改动。
6. **独立验收降级**：在缺少委派能力或未观测到实际运行调用时，`doctor --harness` 标注“运行未验证（未知）”；`flow:verify` 在无法委派时降级为 `direct` 并披露缺口（项目明确要求独立复核时不得用 `direct` 声明 `PR-ready`）。
