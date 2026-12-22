# JStack 现行架构总览（v4）

JStack 是一套面向五端宿主（Claude Code、Pi、OMP、Cursor、Codex）的轻量化 AI 工程技能分发与薄工作流封装，核心原则见 [ADR-0019](adr/0019-thin-skill-first-flow.md)：**方法归还原生 `spec`/`pstack`，状态归还 Git / Issue / PR / CI，硬门禁只落在物理边界（可选 `pre-push`、远端 CI / 分支保护与宿主权限）**。

## 1. 三插件分工与目录所有权

| 插件 | 职责 | 维护位置 |
|---|---|---|
| `flow` | 薄路由 `route`（5 条红线）、独立盲测 `verify`、两段式归档 `archive`（含可选 `gbrain_sink.py`）与配置校验 `config.py` | `src/flow/` |
| `spec` | 需求澄清、领域建模、规格与任务单拆分、会话交接（锁定上游 10 个精选 skill） | `upstream/spec/` + `patches/spec/` |
| `pstack` | 排错、重构、功能开发、影响面分析、对抗审查剧本与 `poteto-agent`/`comment-sicko` | `upstream/pstack/` + `patches/pstack/` + `patches/pstack-cursor/` |

`./jstack build` 同步生成 `plugins/{pstack,spec,flow,pstack-cursor}`；`plugins/flow/` 除 manifest 构建版本戳 `+jstack.<tree-hash>` 外，与 `src/flow/` 逐字节一致，由 `./jstack check` 守卫。

## 2. 默认原生精选入口（零编译层、零每轮 Hook）

- 项目级安装默认采用 `--entry-mode full`，直接在 `.agents/skills/` 与 `.claude/skills/` 下软链 **18 个高信噪比核心技能**（`flow`: `route`/`verify`/`archive`；`pstack`: `poteto-mode`/`interrogate`/`tdd`/`blast-radius`/`why`/`how`/`figure-it-out`；`spec`: `grill-with-docs`/`grilling`/`domain-modeling`/`to-spec`/`to-tickets`/`wayfinder`/`handoff`/`setup-matt-pocock-skills`）。
- 宿主通过原生 skill 发现按需加载正文；`poteto-mode` 软链直指 `.jstack/vendor/plugins/pstack/skills/poteto-mode`，其内部相对路径（`playbooks/*.md`、`../principle-*/SKILL.md`、`../../docs/harness/agents.md`）全部自然解析。
- 仅在 `AGENTS.md`（受管标记块）与 `.claude/rules/jstack-route.md` 写入 4 行路由指引；**不安装任何每轮 prompt hook 或 Pi/OMP 扩展**。

## 3. 项目级 CAS 只读水合（`--vendor-mode cas|flow|committed`）

- 默认 `--vendor-mode cas` 仅提交 `.jstack/lock.json` 与最小入口链接，插件正文按内容树哈希缓存于 `~/.cache/jstack/cas/`，水合到 `.jstack/vendor/` 时优先以 `0444`/`0555` 只读硬链落盘，并写入 `<git-common-dir>/info/exclude` 排除 Git 跟踪（兼容 `git worktree`，[ADR-0012](adr/0012-cas-hydration-replaces-committed-vendor.md)）。
- 多人协作仓可选 `--vendor-mode flow`（[ADR-0020](adr/0020-team-repo-flow-and-constraint-loop.md)）：仅将极薄的可写 `plugins/flow/` 提交入库，保证未装 `jstack` 的协作者开箱直读 `route`/`verify`/`archive`，上游 `pstack`/`spec` 仍走 CAS 只读水合与排除跟踪；`hydrate` 在 CAS 未命中且主干已前进时可按 `lock.jstack.commit`/`tag` 通过 `git archive` 还原精确树。
- 支持受管自定义 `capabilities`（项目级 skill/agent/MCP/非敏感 settings）投影与 `./jstack doctor --structured` 离线宿主能力及仓库配置诊断。其中 `capabilities.mcp` 与 `capabilities.settings` 冻结为仅维护现有兼容，不继续扩张为通用 harness 配置管理器（项目 rules 亦由仓库自管）。

## 4. 轻量可选验证与 `pre-push` 防线

- `scripts/pre-push.py` 提供 `./jstack verify` 与 `./jstack pre-push install|uninstall|status`：以只读临时索引与隔离 `GIT_OBJECT_DIRECTORY` 计算工作树内容摘要，执行 `.jstack/config.json` 配置的 `verify.command`（或显式传入命令）后签发纯 JSON 本地回执。
- 安装后的 `pre-push` 钩子自动放行删分支与 tag 推送，与现有 POSIX 用户钩子无损共存，仅核对分支推送的 `<local_sha>^{tree}` 与最新回执匹配。
