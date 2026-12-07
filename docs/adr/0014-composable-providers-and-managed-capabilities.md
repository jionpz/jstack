# ADR-0014：可组合阶段提供者、统一受管能力投影与只读诊断

状态：已采纳（2026-12-08，关联 Epic #177、Issues #178 / #179 / #180 / #181）

## 背景

`v2.1.0`（`881448d`）完成了快路径协议、仓外运行账本、`tree receipt` 与 CAS 锁，但在真实项目集成与运维中仍暴露四类缺口：

1. **回执绑定与 Git 门禁健壮性（#181）**：回执缺少 `repoRoot` / `contractLockId` / `requiredChecks` 完整绑定与最近失败回执比对，`_compute_tree()` 直接向主 `.git/objects` 写对象，且 `pre-push` 无法与仓级 `core.hooksPath` 或原有用户钩子无损共存。
2. **只读状态投影与恢复建议（#180）**：`status`、`gate` 与评审前检查共用会执行验证或改动状态的门禁逻辑，且树哈希异常会被折叠为空串，导致多 worktree 并发状态与可执行恢复动作不透明。
3. **阶段提供者替换尚未打通（#178）**：`compile-protocols.py` 存在 `upstream/` 硬编码读取，无法从单一事实源 `stages.md` 直接解析 `+` 组合、`\|` 回退或仓内 `local:` 提供者并按能力策略核对后编译进单跳协议。
4. **跨 Harness 受管能力与离线诊断缺失（#179）**：安装器尚未统一管理项目级自定义 Skill/Agent 与 opt-in MCP/Settings 投影、`--dry-run` 变更预览、冲突拒覆与原子回滚；`doctor` 也缺少结构化只读诊断与按需 MCP 握手探测。

## 决定

1. **完整回执绑定、临时对象隔离与无损 Hook 共存（#181）**：`contract.inspect_receipt()` 统一校验 `schemaVersion`、`repoRoot`、`contractLockId`、`requiredChecks`、`treeSha`、HMAC 与 `last-fail.json` 新旧关系；`_compute_tree()` 通过 `GIT_OBJECT_DIRECTORY` 与 `GIT_ALTERNATE_OBJECT_DIRECTORIES` 隔离临时 git 对象；受管 `pre-push` 识别仓库局部 `core.hooksPath`（拒绝篡改全局/系统配置）并用 POSIX sh marker 与用户原有钩子无损组合。
2. **严格只读的状态投影（#180）**：`gate(..., mode="readonly")`、`status` 与评审前检查共用只读证据核验，永不触发验证命令、写回执或篡改索引；暴露 `projection_version: "1.0"`、`reason_codes`、`legal_next`、`recovery` 与共享 `--git-common-dir` 的 `other_runs`（不自动接管）。
3. **单一事实源驱动的可组合提供者（#178）**：`stage_table.py` 解析 `+`、`\|` 与 `local:` 提供者（拒绝符号链接逃逸 `PROVIDER_ESCAPE` 并检测冲突 `PROVIDER_CONFLICT`），结合 `tool-policy.json` 检验能力（`PROVIDER_CAPABILITY_MISSING`）；`compile-protocols.py` 移除 `upstream/` 硬编码，将洗净后的简报与来源信息确定性地编入 5 份 `<= 900` Tokens 的单跳协议。
4. **受管能力安全投影与结构化 `doctor`（#179）**：复用 v2 `lock.json` 与原安装器扩展按宿主原生地矩阵投影（Claude Code `.mcp.json` / `.claude/settings.json`、Cursor `.cursor/mcp.json`、Pi `.pi/settings.json`；OMP/Codex 显式报告不支持）；MCP 默认关闭并限制为 `stdio + env_refs`，Settings 禁用权限/沙箱/密钥覆盖；保留旧版 `doctor --json` 数组格式，新增离线只读 `doctor --structured`（`schema_version: "2.0"`，区分 `configured` 与 `runtime_verified`）与 opt-in `--probe-mcp <id>`。
5. **保持不可破坏的边界**：不引入第二套工作流规范或通用 DSL，不接管模型选择、权限与无人值守队列（`managed-export` v1.0 交由 Keel），合并与 CI 判断继续遵循 `ADR-0007`。

## 后果

- 替换或组合工作流阶段仅需修改 `stages.md` 单一单元格即可从构建、安装贯穿至单跳执行与门禁；安装与清理具备预览、共存、冲突保护与原子回滚。
- 诊断默认离线快速执行且可区分静态配置与真实探测；所有 CLI / JSON 默认输出与 `v2.1.0` 旧锁保持向后兼容。
