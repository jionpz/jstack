# ADR-0013：仓外契约锁、纯树哈希回执门禁与可选 gbrain 归档

> 本文记录当时的决定。停止回合时的验证规则已由 [ADR-0016](0016-harness-boundary.md) 取代。

状态：已采纳（2026-12-03，关联 Spec #164、Tickets #165、#167）

## 背景

v0.1.x 的 `verify.py` 与 `gate.py` 已实现基于临时 `GIT_INDEX_FILE` 的无损工作树哈希和阶段账本，但仍存在三项工程短板：

1. **快照混入 `HEAD` 且缺少 `pre-push` 树绑定**：`verify.py` 的 `snapshot()` 将 `HEAD` 纳入摘要，导致模型跑通验证后执行 `git commit` 即令回执失效；同时跨客户端在 `git push` 阶段缺乏针对待推送提交树 `<local_sha>^{tree}` 的物理级核验。
2. **缺少防篡改的契约范围边界**：规划阶段尚无结构化的文件范围白名单与必检命令锁；若把契约或回执密钥留在工作区（如 `.jstack/run/`），执行期会话仍可在同 OS 用户权限下自行改写规则或绕过检查（如 `verify -- true`）。
3. **默认强依赖 `gbrain` 写回与集中式索引风险**：无外网或未配置 `gbrain` MCP 时，`flow:archive` 仍要求将 write-back 失败视作降级并打印整页内容，产生无谓噪声；而若改用集中式手动 `INDEX.md` 索引决策，则会在多 worktree 并行分支上高频制造合并冲突。

## 决定

1. **保持 Python 3 标准库内核（拒绝引入 Bun/TypeScript）**：门禁与契约校验继续在现仓零第三方依赖的 Python 3 内核（`verify.py`、`gate.py`、`run_ledger.py`）上演进，不向业务开发机、CI 或沙箱强加额外运行时依赖。
2. **仓外契约锁（`contract lock`）与三路 `-z` 范围校验**：复杂任务进入执行前，规划态通过 `contract lock` 将 `baseCommit`、`allowedGlobs`、`forbiddenGlobs`、`requiredChecks` 及工作区契约摘要写入仓库外状态目录（`~/.local/state/jstack/`）。门禁校验时同时核对工作区契约未被篡改，并以 `-z` 零字节分隔收集 `git diff --name-only -z <baseCommit>`、`git diff --name-only --cached -z` 与 `git ls-files -o --exclude-standard -z` 的并集，覆盖已提交的越界修改、重命名路径与特殊字符文件名。
3. **锁定必检命令与跨提交不变的纯 `tree receipt`**：`verify` 强制执行仓库 `verify.command` 与契约锁 `requiredChecks`，不接受调用方以空操作命令替代。`tree receipt` 绑定纯 `git write-tree` 内容摘要（不含 `HEAD`），在 `verify -> git commit -> git push` 流程中天然保持有效；取消 2 小时硬过期限制。受管 `.git/hooks/pre-push`（定位 `<git-common-dir>` 以兼容 worktree）读取推送 ref 列表，自动放行删分支（全零 SHA）与 tag 推送，对分支提交强制比对 `<local_sha>^{tree} == receipt.treeSha`。
4. **可选 `gbrain` Sink 与免冲突 ADR**：配置 schema 增加 `memory.gbrain`（默认 `false`）。默认关闭时 `flow:archive` 跳过 `gbrain` 写回且不报错；保留 Git 原生 `GLOSSARY.md` 与 `docs/adr/NNNN-slug.md` 演进路径（不新增手动 `INDEX.md`），由 `jstack doctor` 检查活跃 ADR 水位并提示归档。

## 后果

- 无论用户使用 Claude Code、Pi、OMP、Cursor 还是 Codex，所有未能与待推送提交树摘要匹配的未验证代码或越界改动均在 `git push` 物理层被 100% 阻断。
- 修复了 `verify` 后提交导致回执失效的摩擦，且不增加任何外部二进制或数据库运维依赖。
- 仍需显式留意：仓外状态目录对同一 OS 用户属于防呆与防误改隔离而非安全沙箱；真正的不可信执行隔离仍按 `ADR-0010` 由 harness 沙箱与资源侧权限承担。
