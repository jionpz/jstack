# Harness 门禁能力

flow 的 hook 只有两类：阶段提示和 Stop 证据检查，共用 `src/flow/hooks/` 与 `lib.sh`。命令权限不在 flow 里拦截，由 harness 的原生权限、沙箱和资源侧策略负责（ADR-0010，接线见[命令权限](permissions.md)）。

本文件记录每个 harness 能承载哪些门禁、怎么接、哪些地方降级。Codex 的两个门禁也已接：项目级安装把 hooks 写进 `.codex/hooks.json`；它的 hooks 默认要信任后才执行，非交互运行要加 `--dangerously-bypass-hook-trust`。Workloop 的会话 id 已接，但平台没有 Stop hook，门禁只能降级为 agent 自检。

## 能力矩阵

| 门禁 | Claude Code | Cursor | Pi | OMP | Codex |
|---|---|---|---|---|---|
| 发布支持 | 一等 | 尽力而为 | 一等 | 尽力而为 | 尽力而为 |
| 阶段提示（UserPromptSubmit） | 支持（原生 hooks） | 需适配（`beforeSubmitPrompt` → `additional_context`） | 需适配（`before_agent_start` → 隐藏消息） | 需适配（`before_agent_start` → 隐藏消息） | 需适配（原生 `UserPromptSubmit` → `hookSpecificOutput.additionalContext`） |
| 验证门禁（Stop） | 支持（原生 hooks，`stop_hook_active` 由 harness 维护） | 需适配（`stop` → `followup_message`，`loop_limit` 3） | 需适配（`agent_before_settle`，扩展自己限 3 次） | 需适配（`session_stop` → `decision: block`，`stop_hook_active` 由 harness 维护） | 需适配（原生 `Stop`，`stop_hook_active` 由 harness 维护） |
| 命令权限 | harness `permissions` / 沙箱 | 命令 allowlist / denylist | 无内置层，靠资源侧 | 无内置层，靠资源侧 | `approval_policy` / `sandbox_mode` |

“需适配”不是没实现：两个门禁在 Pi、OMP 和 Codex 上都已实现，只是需要各自的事件/协议翻译，并有下面的降级。

`./jstack check --smoke` 与 `./jstack smoke all` 要求 Claude Code 和 Pi 的 smoke 通过。OMP、Cursor、Codex 缺失或失败会在输出里报告。单独运行 `./jstack smoke <harness>` 时，被指定的 harness 必须可用并通过。发布支持分级见 [ADR-0002](../adr/0002-flow-is-the-product.md#发布支持分级)。

## 接入方式

- **Claude Code**：`src/flow/hooks/hooks.json`，插件清单的 `hooks` 字段；项目级写 `.claude/settings.json` 的 `UserPromptSubmit` 与 `Stop`。
- **Cursor**：`src/flow/hooks/hooks.cursor.json`，由 `.cursor-plugin/plugin.json` 的 `hooks` 字段指向；项目级写 `.cursor/hooks.json` 的 `beforeSubmitPrompt` 与 `stop`。所有权优先级是项目 vendor > 用户级 Cursor 本地插件 > Claude 兼容导入；脚本发现更高优先级的同名原生 hook 时自己退出。用户级副本用 jq 或 Python 3 核对项目配置中的事件和命令，无法解析时继续执行。
- **Pi**：根 `package.json` 的 `pi.extensions` → `plugins/flow/extensions/pi.ts`，`./jstack install-pi`（或 `install --all`）安装 package 后自动加载。项目级安装在 `.pi/extensions/jstack-flow-gates.ts` 写相对路径入口，转出 `.jstack/vendor/plugins/flow/extensions/pi.ts`。Pi 的项目扩展需要信任；项目 smoke 对临时安装使用 `--approve`。
- **OMP**：OMP 的插件清单只收 skills / agents。用户级 JStack 安装让 `~/.omp/agent/extensions/jstack-flow-gates.ts` 转出 OMP 安装副本里的 `extensions/omp.ts`；项目级写 `.omp/extensions/jstack-flow-gates.ts`。
- **Codex**：项目级安装写 `.codex/hooks.json`。命令从会话目录解析 Git 根并执行该 checkout 的 vendor 脚本。交互式会话在审查并信任 hooks 后执行。

验证门禁可执行仓库配置的验证命令并写入回执。状态文件的路径和格式见 `lib.sh`。任务正常收尾时 `stage.sh` 在同一级的 `runs.jsonl` 追加一行运行记录；没有收尾的任务留在 `runs/active/`，`./jstack runs` 将其标为未完成。

提示 hook 每轮输出 `jstack 提示门禁注入：session=<id>`，尚未执行 `stage.sh start` 时也输出，供 agent 核对本会话确实收到过 harness 注入。看到源码中的字符串、配置存在或手动运行 hook 都不算收到注入；这个标记只证明提示 hook 运行，不能代替 Stop 的实际拦截证据。

## 会话 id

`stage.sh` 和 hooks 必须拿到同一个会话 id，才读写同一份状态。相同的 id 不是主代理身份的证明。`lib.sh` 的 `jstack_hook_sid` 按以下顺序取：

1. hook / session 输入里的 `session_id`（Claude Code）或 `conversation_id`（Cursor）
2. `JSTACK_SESSION_ID`
3. `PI_SESSION_ID`
4. `CLAUDE_CODE_SESSION_ID`
5. `CURSOR_CONVERSATION_ID`
6. `CODEX_SESSION_ID`
7. `WORKLOOP_SESSION_ID`

- Claude Code 在 shell 里导出 `CLAUDE_CODE_SESSION_ID`，hook 输入里也带 `session_id`。
- Cursor 导出 `CURSOR_CONVERSATION_ID`，hook 输入里是 `conversation_id`。
- Pi 给 bash 工具注入 `PI_SESSION_ID`；扩展用 `ctx.sessionManager.getSessionId()` 调 hook。
- OMP 不向 shell 注入会话 id。`extensions/omp.ts` 在 `session_start` / `session_switch` 把根会话 id 写进进程环境 `JSTACK_SESSION_ID`，子 shell 继承。子 agent 会话不写，继承根会话的 id。
- Codex 给 `shell` 工具的环境导出 `CODEX_SESSION_ID`，hook 输入里也带同值 `session_id`。
- Workloop 沙箱的 shell 环境里有 `WORKLOOP_SESSION_ID`；`stage.sh` 能记阶段和证据。

## 阶段证据与完成条件

阶段状态是每个 session 一份纯文本，结果必须由明确的阶段命令写入。进入 `verify` 后用 `stage.sh evidence "<命令> -> <实际结果>"`；进入 `review` 后记录 `review finding` / `review resolution` / `review complete`；进入 `land` 后记录 `land commit`，远端仓库还需 `land pr`；进入 `archive` 后记录 `evidence archive`。Stop hook 和 `stage.sh end` 共用 `lib.sh` 的验证条件，旧格式自由文本不会自动视为阶段完成。

义务跟代码走，不跟阶段指针走（#133 #135）。`start` 记录任务仓库绝对路径和当时的代码树 id（`start_tree`，在临时 index 副本上从 HEAD 重建文件级索引，再按忽略规则和稀疏检出规则对工作树做 `git add -A --sparse` 后 `write-tree`）。快照只描述工作树内容：暂存改动又还原的不算；受跟踪文件、未忽略的未跟踪文件都按磁盘内容计入；稀疏检出没检出的路径不算删除；`assume-unchanged` / `skip-worktree` 掩盖的改动会清标记重算。`--repo` 给子目录时归一化到 git 根。之后门禁、收尾报告、待补清单都只读记录里的仓库；从仓库外调用 `stage.sh`、hook 或 `./jstack report` 也落在任务仓（续跑用 `stage.sh resume --repo <目录>` 点名）。代码树相对 `start_tree` 有改动时，execute 之后的阶段一律要凭据。没有 `verify.command` 时，`evidence` 和 `review complete` 各自记下代码树，代码一变就过期；有 `verify.command` 时回执按快照失效重跑。`land commit` 记录时核对 SHA 是任务仓里的提交、在当前 HEAD 历史里，只收完整对象 id；`land pr` 记录时读取 PR 的 head ref，核对它与 land commit 一致，门禁本身不联网。

收尾报告按远端认 tracker（#134）：主机名来自 origin，不比 `github.com` 字面量；配了 `tracker.type` 就按配置；没配且远端主机不是 GitHub 时明确报错。origin 是本地文件路径时写本地 ticket。

待决问题必须通过 `stage.sh ask "<具体问题？>"` 排队。Claude Code、Pi/OMP、Codex 的 Stop 输入包含最后回复时，必须出现同一条完整问题才暂停；Cursor 无法取得最后回复内容，只能检查是否有排队问题。

## 降级

配置 `verify.command` 的仓库需要 Python 3。Stop 启动验证并最多等待 4 秒，长命令继续执行至仓库配置的 `verify.timeout_s`。用 `stage.sh verify` 等待同一次验证，或用 `--retry` 重试瞬时失败。`stage.sh end` 同样检查结果。回执包含提交、Git 工作区是否有改动、退出码和耗时。提交、暂存区、受 Git 跟踪的工作区内容、非忽略的未跟踪文件或验证配置变化时，重新执行验证。

Stop 超出宿主的续跑次数后可能放行对话，`stage.sh end` 仍要求当前验证通过。Workloop 可显式执行 `stage.sh verify`。

1. **Pi 的 Stop 门禁每条用户消息最多拦 3 次**：Pi 没有 harness 维护的 `stop_hook_active`，扩展自己计数；模型硬顶着不记证据时第 4 次放行，用户发新消息或门禁满足时清零。
2. **Cursor 的 Stop 门禁拿不到最后一条回复**：只能检查是否有排队问题；`loop_limit` 3 兜底。
3. **OMP 扩展缺失时门禁不生效**：用户级检查 `~/.omp/agent/extensions/jstack-flow-gates.ts`，项目级检查 `.omp/extensions/jstack-flow-gates.ts`。入口缺失或未加载时，`stage.sh` 打印“这个 harness 没有会话 id”。
4. **子 agent 只共享阶段记录，不共享执行权**：Pi / OMP 的扩展跳过 `parentSession` 非空会话的提示和 Stop 门禁；`stage.sh` 收到 `JSTACK_SUBAGENT_ID` 也直接拒绝写入。子代理 shell 可能继承根会话 id，经过 wrapper 或间接脚本仍可能改动状态；主会话必须亲自读取子代理结果、重新验证并记录阶段凭据。真正的隔离要靠文件访问权限或独立容器。
5. **Codex 的 hooks 要先信任**：交互式会话首次会要求同意；`codex exec` 不加 `--dangerously-bypass-hook-trust` 就静默跳过未信任的 hooks。
6. **Workloop 两个门禁都不强制**：Workloop 没有 Stop hook，也没有已知的扩展点。`stage.sh start` 会打印未强制提示；agent 结束前自己运行 `stage.sh show` 核对证据，收尾摘要写明未强制。这是自检，不是门禁。

## 收尾报告

route 的收尾摘要始终包含“门禁”一行：提示注入按是否收到本会话标记写“已观测/未观测”；Stop 只有 harness 实际执行过才写“已观测”，否则写“未验证”。没有会话 id、入口缺失、hooks 未信任、Workloop 都按实际状态写，不靠配置文件推断。

## 验证

- `bash tests/flow-hooks.sh`：两个 hook 的协议、会话 id 回退、仓库配置；不依赖 harness。
- `./jstack check` 依次执行 `tests/` 下每一个 `.sh` / `.py`（含子目录）。`check_tests_wired` 是静态守卫，确认每个测试都在 `cmd_check` 里被解释器直接引用。
- `./jstack smoke pi` / `./jstack smoke omp` / `./jstack smoke codex`：在真机上跑非交互会话，只断言 `stage.sh start execute,verify` 后停止被 Stop 门禁拦回（`GATE-SEEN`）。没装对应 harness 自动跳过。
- `stage.sh show` 看状态落在 `~/.local/state/jstack/sessions/<id>`。

## 短路径的改动范围复核

在 Git 工作树中，route 给含 `execute,verify,land` 的 XS/S 路径加上 `--recheck-size`，前提是有效阶段表提供 `review` 且可使用 Python 3.9 及以上。它在编辑前记录 Git 基线和已有编辑的内容摘要。进入 verify 时比较实际改动，直接进入 land 时也会复核。已有编辑如果内容未变，不计入本次工作范围。

跨目录模块、超过三个变动路径，或触及 `api`、`schemas`、`hooks` 等边界路径时，路径扩展为 `execute → verify → review → land`。目录规则用 `src/<模块>`、`packages/<包>` 等目录作为模块近似值，测试和文档仍计入文件数。路径一旦扩展，本任务保留 review，审查结论和发现处置齐全后才进入 land。
