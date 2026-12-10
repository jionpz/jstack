# JStack 现行架构总览

JStack 是一套面向多宿主（Claude Code、Pi、OMP、Cursor、Codex）的软件工程工作流，核心原则是「**流程由 `flow` 定义，上游 skill 只是可替换的阶段提供者**」。

## 1. 三插件布局与阶段单一事实源（SSOT）

| 插件 | 来源与职责 | 维护位置 |
|---|---|---|
| `flow` | 流程路由、门禁 Hooks、账本、验证回执、默认审查/落地/归档 | `src/flow/` |
| `spec` | 需求澄清、领域建模、规格与任务单拆分、会话交接 | `upstream/spec/` + `patches/spec/` |
| `pstack` | 多 ticket / 跨天深度编排与子代理执行 | `upstream/pstack/` + `patches/pstack/` |

- **阶段表 SSOT**：所有阶段、门禁与默认提供者均定义在 `src/flow/skills/route/stages.md`，工具能力映射定义在 `src/flow/skills/route/tool-policy.json`。
- **Keel 托管集成**：`./jstack managed-export` 与 `./jstack tools` 直接消费上述 SSOT 导出稳定 JSON 协议（`ADR-0008`），确保外部调度与交互式 CLI 行为同源。

## 2. 编译期单跳快路径（Fast-Path Protocols）

`./jstack build` 在构建 `flow` 时由 `scripts/compile-protocols.py` 从三插件源码与 `stages.md` 静态内联并去重，输出 5 份自包含快路径协议至 `plugins/flow/protocols/`：

- `investigate.md`（`Question`）：只读调查与引用答复。
- `patch.md`（`XS`）：极小改动，允许单跳 + `tree receipt` 直通。
- `feature.md`（`S`/`M` 功能与修复）与 `refactor.md`（`S`/`M` 重构）：强制独立新上下文 `flow:verify`。
- `epic.md`（`L`/`XL` 规模泄压阀）：澄清、拆分 DAG 后按 frontier 推进。

每份快路径协议受 `./jstack check` 预算守卫约束（`≤ 900` Tokens，禁止二次跨文件跳转），日常对话稳态注入压缩至 `≤ 3` 行、常驻上下文 `≤ 350` Tokens（`ADR-0011`）。

`plugins/flow/` 由 `./jstack build` 从 `src/flow/` 生成，两棵树仅保留两处有意构建差异：① `.claude-plugin/plugin.json` 与 `.cursor-plugin/plugin.json` 的 `version` 注入 `+jstack.<tree-hash>` 构建指纹；② 编译生成的 `plugins/flow/protocols/*.md`；其余文件与可执行位必须逐字节一致且不得残留 `__pycache__`，由 `./jstack check` 守卫。

## 3. 仓外契约锁与单轨 `tree receipt` 门禁

- **仓外契约锁**：`stage.sh contract lock` 冻结允许/禁止修改的路径 glob（`allowed_globs` / `forbidden_globs`）、基线提交与必检命令，以 HMAC 签名保存在用户状态目录 `~/.local/state/jstack/contracts/`，校验采用 `git -z` 三路变更并集，防止模型越权修改或篡改契约。
- **纯内容树回执（`tree receipt`）**：验证时基于临时索引（`read-tree HEAD` + `core.sparseCheckout` 保护 + `add -A --sparse`）计算工作树 `treeSha`，执行 `verify.command` 与 `requiredChecks` 后签发 HMAC 回执至 `~/.local/state/jstack/receipts/`。
- **物理门禁闭合**：`Stop` hook、`stage.sh end` 与 Git `pre-push` hook 均核验当前工作树（及待推送提交 `^{tree}`）与已签发 `treeSha` 一致，确保 `verify → commit → push` 免重跑且不可绕过（`ADR-0013`）。

## 4. 项目级 CAS 只读水合（`--vendor-mode cas`）

- **瘦锁入库**：`./jstack install --all --scope project` 默认仅将 `.jstack/lock.json` 与最小宿主入口（`--entry-mode minimal` 仅链接 `route`）提交至业务仓库，彻底消除升级带来的全量 vendor diff 噪音（`ADR-0012`）。
- **只读 CAS 缓存**：构建产物按内容树哈希缓存于 `~/.cache/jstack/cas/`，水合到 `.jstack/vendor/` 时优先以 `0444`/`0555` 只读硬链（跨卷回退拷贝）落盘，并通过 `<git-common-dir>/info/exclude` 排除 Git 跟踪，天然兼容 `git worktree`。
- **协作者冷克隆**：拉取仓库后执行 `./jstack hydrate` 即刻恢复完整本地插件与门禁运行环境；已有全量入库仓库可通过 `./jstack migrate-cas` 无损迁移。

## 5. 五端门禁与状态收敛

- 五种宿主通过薄入口脚本（`prompt.sh` / `stop.sh`）或轻量 TS 扩展（`src/flow/extensions/{pi,omp}.ts`）接入同一内核。
- 运行账本与状态保存在 `${JSTACK_STATE_DIR:-~/.local/state/jstack/sessions}`，支持跨会话 `resume` 接管、收尾报告发布（`report`）与可选 `gbrain` 归档（`memory.gbrain=true`）。
