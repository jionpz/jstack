# Harness 能力、模型、权限与五端映射

JStack 不再安装任何每轮运行期 Hook 或 Pi/OMP 扩展（[ADR-0019](adr/0019-thin-skill-first-flow.md)）。模型选择、权限审批、沙箱边界与回合结束均由各宿主原生承担（[ADR-0009](adr/0009-model-choice-belongs-to-the-harness.md)、[ADR-0010](adr/0010-command-permissions-belong-to-the-harness.md)、[ADR-0016](adr/0016-harness-boundary.md)）。

## 宿主能力对照矩阵

| 维度 | Claude Code | Pi | OMP | Cursor | Codex | OpenCode 2 |
|---|---|---|---|---|---|---|
| **发布分级** | 一等 | 一等 | 尽力而为 | 尽力而为 | 尽力而为 | 项目级技能入口 |
| **用户级入口** | marketplace (`/flow:route`) | package (`install-pi`, `/skill:route`) | plugin (`omp`, `/skill:route`) | 本地副本 (`install-cursor`, `/route`) | plugin cache (`$flow:route`) | 无，使用项目安装 |
| **项目级技能目录** | `.claude/skills/` | `.agents/skills/` | `.agents/skills/` | `.agents/skills/` | `.agents/skills/` | `.agents/skills/` |
| **项目级指令入口** | `.claude/rules/jstack-route.md` | `AGENTS.md` | `AGENTS.md` | `AGENTS.md` | `AGENTS.md` | `AGENTS.md` |
| **项目级子代理** | `.claude/agents/*.md` | `.agents/agents/*.md` | `.omp/agents/*.md` | `.cursor/agents/*.md` | `.codex/agents/*.toml` | 不支持 |
| **受管 MCP 投影** | `.mcp.json` | 不支持 | 不支持 | `.cursor/mcp.json` | 不支持 | 不支持 |
| **受管 Settings 投影** | `.claude/settings.json` | `.pi/settings.json` | 不支持 | 不支持 | 不支持 | 不支持 |
| **命令权限边界** | `.claude/settings.json` (`allow`/`ask`/`deny`) + 沙箱 | 容器/OS 与子代理边界 | 容器/OS（`--auto-approve`） | Allowlist / Denylist + 沙箱 | `approval_policy` / `sandbox_mode` | OpenCode 本身执行权限；JStack 不放宽 |

## 入口模式与旧版接线清理

- **默认精选模式（`--entry-mode full`）**：在各宿主项目级技能目录中直接链接 **18 个精选技能**（`flow`: `route`/`verify`/`archive`；`pstack`: `poteto-mode`/`interrogate`/`tdd`/`blast-radius`/`why`/`how`/`figure-it-out`；`spec`: `grill-with-docs`/`grilling`/`domain-modeling`/`to-spec`/`to-tickets`/`wayfinder`/`handoff`/`setup-matt-pocock-skills`）。仅链接 `route` 时传 `--entry-mode minimal`。
- **Pi 推荐子代理包**：`./jstack install --scope project` 默认不声明第三方包；传 `--with-pi-recommended` 后按 `npm_config_ignore_scripts=true` 登记 `@tintinweb/pi-subagents@0.23.2`（`--no-pi-recommended` 移除）。
- **旧项目自动清退**：对 `v2`/`v3` 已安装项目运行 `./jstack refresh --repo <dir>` 时，安装器按 `.jstack/lock.json` 所有权证明无损移除历史 `prompt.sh` / `stop.sh` / `guard.sh` hook 片段与 `.pi`/`.omp` 的 `jstack-flow-gates.ts`，同时完整保留用户自建的 hook 与配置。用户级 OMP 扩展在重新运行 `./jstack install --all --scope user` 时同步清理。

## 五端注意事项

1. **Cursor**：`pstack` 经 `patches/pstack-cursor/rules.tsv` 转换为 Cursor 原生树（`plugins/pstack-cursor`，`is_background: true`、去除非 Cursor adapter 提示）；`./jstack install-cursor` 采用普通目录复制以兼容 Cursor 本地加载器。Cursor 原生加载根 `AGENTS.md`；项目专有的 `.cursor/rules/*.mdc` 与 `.claude/rules/*.md`（如按路径 `globs` 触发的局部规则）由业务仓库直接提交维护，`capabilities` 不托管 rules。
2. **Codex**：若仓库存在 `AGENTS.override.md`，Codex 会优先读取它；安装器和 `doctor` 会提示人工核对入口指令。`spec` 中 6 个带 `allow_implicit_invocation: false` 的技能（`grill-with-docs`、`to-spec`、`to-tickets`、`wayfinder`、`handoff`、`setup-matt-pocock-skills`）不会出现在 Codex 自动目录中，但软链和正文仍位于 `.agents/skills/` 与 `.jstack/vendor/`，由 `route` 指引按路径直接读取。
3. **OMP**：发布分级为尽力而为（未通过完整模型烟测），保留插件安装、项目投影与 `doctor` 检查。
4. **OpenCode 2**：仅提供项目级技能与 `AGENTS.md` 入口，不改动 `opencode.json`，也不自动注册子代理或放宽权限。
5. **独立验收降级**：在缺少原生子代理委派能力（或未装 Pi subagents）的环境中，`flow:verify` 允许直接执行真实表面验收并标注 `direct`（绝不计作独立验证）。
