# jstack v2.0 架构演进与落地指导书（定稿版）
> **基于第一性原理（First Principles）、奥卡姆剃刀原则与 `jstack v0.1.1` 现仓 Python 3 内核的渐进式确定性 AI 研发工作流规范**

- **文档状态**：已定稿（2026-12-03）
- **关联决策**：`ADR-0001`–`ADR-0010`（既有基线）、`ADR-0011`（编译快路径与入口瘦身）、`ADR-0012`（CAS 水合替代入库 vendor）、`ADR-0013`（仓外契约锁、树回执门禁与可选 gbrain）
- **关联跟踪**：Parent Spec [#164](https://github.com/jionpz/jstack/issues/164) · 子切片 [#165](https://github.com/jionpz/jstack/issues/165) / [#166](https://github.com/jionpz/jstack/issues/166) / [#167](https://github.com/jionpz/jstack/issues/167) / [#168](https://github.com/jionpz/jstack/issues/168) / [#169](https://github.com/jionpz/jstack/issues/169)
- **核心目标**：在完全兼容现有 Keel `managed package` 导出契约（`ADR-0008`）与 S/M/L 独立证伪验证护城河的前提下，将每轮常驻上下文税压至 **≤ 350 Tokens/轮**、单跳协议读取压至 **≤ 900 Tokens**，以零新增运行时依赖的 Python 3 内核补齐跨客户端 `pre-push` 树哈希物理门禁与仓外 `contract lock` 越界阻断，并将业务仓库 `vendor tree` 升级噪音降至零。

---

## 目录

1. [演进公理与 v1 → v2 架构对照](#1-演进公理与-v1--v2-架构对照)
2. [支柱一：编译期单跳快路径协议与常驻底座瘦身](#2-支柱一编译期单跳快路径协议与常驻底座瘦身)
3. [支柱二：跨客户端物理验证门禁（仓外契约锁 + 纯树哈希 `pre-push`）](#3-支柱二跨客户端物理验证门禁仓外契约锁--纯树哈希-pre-push)
4. [支柱三：规划—执行解耦契约（`gate model` / `work model` 协同）](#4-支柱三规划执行解耦契约gate-model--work-model-协同)
5. [支柱四：CAS 全局缓存与业务仓瘦锁水合（Zero-Vendor Commit）](#5-支柱四cas-全局缓存与业务仓瘦锁水合zero-vendor-commit)
6. [支柱五：Git 原生 ADR 水位治理与可选 `gbrain` Sink](#6-支柱五git-原生-adr-水位治理与可选-gbrain-sink)
7. [Python 3 标准库参考内核与现仓集成设计](#7-python-3-标准库参考内核与现仓集成设计)
8. [渐进式实施路线图与 GitHub Issue 拓扑](#8-渐进式实施路线图与-github-issue-拓扑)
9. [验收标准与定量考核指标](#9-验收标准与定量考核指标)

---

## 1. 演进公理与 v1 → v2 架构对照

### 1.1 三条工程公理
1. **物理证据公理（Ground Truth Axiom）**：大语言模型的自然语言自述不能作为阶段完成凭据。唯一合法的交付放行凭据，是绑定待推送提交树内容摘要（`treeSha`）的必检命令真实退出码（`Exit Code = 0`），并在非平凡变更（S/M/L）中叠加独立新上下文证伪检查（`flow:verify`）。
2. **单跳注意力公理（Single-Hop Attention Axiom）**：跨文件 `SKILL.md` 跳转每增加一跳，执行模型（尤其是轻量 `work model`）的指令遵循率就会衰减。交互式运行态协议读取深度在常见路径下应锁死为 $D_{\max} \le 1$（极简引导 + 1 份编译内联的 `fast-path protocol`）。
3. **实体最小化公理（Occam's Entity Minimization）**：现仓已在 `src/flow/skills/route/` 与 `scripts/` 中沉淀出零第三方依赖的 Python 3 标准库内核（`verify.py`、`gate.py`、`run_ledger.py`、`project-install.py`、`managed-export.py`）。严禁为重写而引入 Bun/Node.js 等额外运行时依赖，严禁将数十个 `vendor tree` 文件强行提交进业务仓库 Git 历史，严禁默认强绑定外部数据库型 MCP（如 `gbrain`）。

### 1.2 v0.1.x 与 v2.0 架构对照表

| 架构维度 | jstack v0.1.x（现仓基线） | jstack v2.0（定稿方案） | 本质改进 |
| :--- | :--- | :--- | :--- |
| **协议组织与 Keel 兼容** | 运行态由 `route` 跨 `flow`/`pstack`/`spec` 动态多跳读取；Keel 依赖 `stages.md` + `tool-policy.json` | 源码态完整保留三插件与 `stages.md` 兼容 Keel `managed-export`；`./jstack build` 编译 4+1 份单跳 `fast-path protocol` | **不破下游托管导出**，同时把交互短路径读取深度压至 ≤ 1 跳 |
| **每轮常驻底座税** | 9 个入口 skill 暴露于发现目录；`prompt.sh` 每轮注入全量核心命令表 | 默认仅链接 `route`（`--entry-mode minimal`，保留 `--entry-mode full`）；稳态轮次 `prompt.sh` ≤ 3 行指针 | 每轮非缓存底座输入压至 **≤ 350 Tokens** |
| **验证与质量护城河** | `verify.py` 快照混入 `HEAD`（`commit` 后即失效）；`S/M/L` 走独立验证但缺 `pre-push` 提交树校验 | 纯 `git write-tree` 生成跨 `commit` 不变的 `tree receipt`；`pre-push` 校验 `<local_sha>^{tree} == receipt.treeSha`；`S/M/L` 保留独立 `flow:verify` | 修复 `verify → commit → push` 摩擦，同时 100% 物理阻断“改完未测/推旧提交” |
| **契约边界与防绕过** | 只有 `--recheck-size` 事后提示，无强制范围锁与必检命令锁 | 仓外 `~/.local/state/jstack/` 持久化 `contract lock`，三路 `-z` 并集校范围，强制执行配置与锁定命令 | 彻底封堵 `verify -- true` 空指令绕过、工作区篡改契约及已提交越界文件 |
| **业务仓库接入形态** | `.jstack/vendor/` 全量文件提交进业务仓 Git 历史 | 默认 `--vendor-mode cas`：只提交 `.jstack/lock.json`，由 `~/.cache/jstack/cas/` 只读（`0444`）硬链水合至受排 `.jstack/vendor/` | 业务仓升级 diff 仅剩几行锁文件，且兼容 Cursor 与 Git worktree |
| **决策记忆与归档** | `flow:archive` 默认要求写回 `gbrain`，无 MCP 时打印整页失败信息 | `memory.gbrain = false` 默认跳过；延续 Git 原生 `GLOSSARY.md` + `docs/adr/`，由 `doctor` 查水位 | 零外部数据库运维成本，无集中式 `INDEX.md` 多分支冲突 |

---

## 2. 支柱一：编译期单跳快路径协议与常驻底座瘦身

### 2.1 保留源码与 Keel SSOT，编译期执行静态内联
开发态源码继续维护在 `upstream/`、`patches/` 与 `src/flow/`，且 `src/flow/skills/route/stages.md` 与 `tool-policy.json` 继续作为 `./jstack managed-export` 的唯一事实源（保障 Keel `JT-01`、`JT-02C`、`JT-04` 导出包协议与 `content_digest` 零破坏）。

在此之上，扩展 `./jstack build` 增加 **Prompt Bundler（提示词静态内联编译器）**：自动剔除重复客套与冗余跳转，在构建产物中输出 5 份自包含 `fast-path protocol`：

```text
[源码态 SSOT] upstream(pstack + spec) + patches + src/flow (stages.md / tool-policy.json)
       │
       ├──▶ ./jstack managed-export ──▶ Keel 1.0 托管包 (JT-01 / JT-02C / JT-04 完全兼容)
       │
       └──▶ ./jstack build (静态消融 + 去重 + 内联)
              ├── 引导块（≤ 25 行，AGENTS.md / .claude/rules/jstack-route.md）
              └── plugins/flow/protocols/ (每份 ≤ 900 Tokens，严禁二次 SKILL.md 跳转)
                    ├── investigate.md   (Question：只读取证，零工作区变更)
                    ├── patch.md         (XS/明确小修：复现失败 → 最小修改 → tree receipt)
                    ├── feature.md       (S/M clear or ambiguous：契约锁定 → 实现 → 物理回执 + 独立 verify)
                    ├── refactor.md      (行为等价重构：基线 tree receipt → 变换 → 等价证明 + 独立 verify)
                    └── epic.md          (L/XL 规模泄压阀：spec/ticket DAG 拆解，逐张签发 contract lock)
```

### 2.2 统一极简引导块与每轮稳态压缩
1. **默认入口收敛（9 → 1）**：`./jstack install --scope project` 默认仅把 `route` 软链入 `.claude/skills/` 与 `.agents/skills/`（`--entry-mode minimal`），消除其余 8 个很少直接触发的入口 skill frontmatter 对每轮对话的系统词表占用；保留 `--entry-mode full` 供显式需要全部 9 个入口的仓库选用。
2. **`prompt.sh` 稳态瘦身**：仅在会话无活跃运行记录或刚刚通过 `stage.sh enter` 切换阶段时，输出完整阶段指引与命令速查；在同一阶段的后续稳态对话轮次中，仅注入 ≤ 3 行的紧凑状态指针：
   ```text
   jstack 提示门禁注入：session=<sid>（提示 hook 已运行，Stop 未由此验证）
   阶段=[execute]（路径：clarify → plan → [execute] → verify → review → land → archive）| 欠项：无
   ```
3. **S/M/L 独立验证护城河不退让**：`Question`（`investigate.md`）与 `XS` 明确小改（`patch.md`）允许单跳协议 + 锁定命令物理回执直通；所有 `S`/`M`/`L` 变更（`feature.md` / `refactor.md` / `epic.md`）必须保留“独立新上下文证伪（`flow:verify`）”步骤，可与轻量自审合并为一次独立核查调用，防止作者会话写弱断言自我放行。

---

## 3. 支柱二：跨客户端物理验证门禁（仓外契约锁 + 纯树哈希 `pre-push`）

### 3.1 现仓 `verify.py` 的继承与 6 项关键缺陷修复
`src/flow/skills/route/verify.py` 中的 `tree(repo)` 已经非常成熟——它通过临时 `GIT_INDEX_FILE` 重建文件级索引，正确处理了**空仓库无 `HEAD`**、**稀疏检出（`core.sparseCheckout` 锥形目录）**、**FIFO/Socket 非常规文件阻塞**以及 **`assume-unchanged`/`skip-worktree` 掩盖改动**等大量真实边缘问题。

v2.0 直接继承 `verify.tree(repo)`，并修复原型设计中发现的 **6 个工程与安全漏洞**：

1. **封堵命令绕过（禁用 `verify -- true` 替代基准校验）**：`verify` 必须强制执行 `.jstack/config.json` 中配置的 `verify.command` 与当前任务 `contract lock` 锁定的 `requiredChecks`；CLI 附加传入的命令只能作为**追加补充检查**，绝不允许覆盖或跳过锁定基准命令。
2. **契约锁与回执秘钥移至工作区外部**：所有 `contract lock` 快照、HMAC 秘钥与 `tree receipt` 必须保存在工作区外的 `~/.local/state/jstack/`（沿用现仓 `JSTACK_STATE_DIR` 隔离模式），同时记录工作区契约源文件的 SHA-256 摘要 `contractDigest`。一旦执行期会话试图修改工作区内的契约文件删减 `forbiddenGlobs`，门禁立即报错 `CONTRACT_TAMPERED` 并拒绝签发回执。
3. **三路 `-z` 并集范围校验（捕获已提交越界修改）**：不能仅查 `git status --porcelain`。必须基于契约冻结时记录的 `baseCommit`，以零字节分隔（`-z`）合并三类变更路径集合：
   $$\Delta_{\text{scope}} = \text{diff}(\texttt{baseCommit}) \cup \text{diff}(\texttt{--cached}) \cup \text{untracked}$$
   这能 100% 捕获“先 `git commit` 越界改动、再跑 `verify`”的逃逸路径，同时免受重命名 `R a -> b`、中文/引号路径及未跟踪目录折叠解析错误的影响。
4. **纯 `treeSha` 绑定 + `pre-push` 校验 `<local_sha>^{tree}`**：现仓 `verify.py:snapshot()` 将 `HEAD` 纳入哈希，导致模型跑完测试后再 `git commit` 会使回执立即失效。v2.0 将回执拆分为两层：配置/命令行校验绑定，以及**纯内容树摘要 `treeSha = verify.tree(repo)`（不含 `HEAD`）**。
   * 只要文件内容不变，`verify → git commit → git push` 全程无需重跑测试；
   * 若模型 `commit` 后在工作区又偷偷改动 1 字节，或本地测过却未 `git add` 就直接 `git push` 旧提交，`pre-push` 从 stdin 读取每条推送 ref 的 `<local_sha>`，立即发现 `git rev-parse <local_sha>^{tree} != receipt.treeSha`（或当前工作树与 `receipt.treeSha` 失配）并物理拦截；
   * 对远端删分支（`<local_sha>` 为全零 `0000...`）与纯 tag 推送自动放行。
5. **废除 2 小时硬过期窗口**：既然 `treeSha` 与 `commandsDigest` 已做密码学绑定，代码与检查配置未变就不应因周末或跨夜流逝而作废。移除 2 小时硬过期拦截（超过 24 小时仅打印一行非阻断提示）。
6. **兼容 Git Worktree 的共享仓库路径**：通过 `git rev-parse --git-common-dir` 定位共享的 `hooks/pre-push` 与 `info/exclude`，避免在 Worktree 中把 `.git` 当作目录写入而崩溃。

### 3.2 物理门禁充要判定公式

对于 `git push` 正在推送的本地提交 $C_{\text{push}}$，物理门禁放行当且仅当：

$$
\text{Valid}(\text{Receipt}, C_{\text{push}}) \iff
\begin{cases}
\text{HMAC\_Verify}(\text{Receipt}) = \text{True} \\
\text{Tree}(C_{\text{push}}) = \text{Receipt.treeSha} \\
\text{Receipt.passedCmds} \supseteq \big(\text{Config.verifyCmd} \cup \text{LockedContract.requiredChecks}\big) \\
\Delta_{\text{scope}}(\text{LockedContract.baseCommit}) \subseteq \text{AllowedGlobs} \setminus \text{ForbiddenGlobs}
\end{cases}
$$

### 3.3 回执数据结构（存储于 `~/.local/state/jstack/receipts/<repo-id>/<run-id>.json`）

```json
{
  "schemaVersion": 2,
  "timestamp": "2026-12-03T13:30:00Z",
  "repoRoot": "/Users/jionpz/mycode/example",
  "treeSha": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
  "configVerifyDigest": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "contractLockId": "lock-20261203-01",
  "commands": [
    {
      "cmd": "python3 -m unittest discover -s tests",
      "exitCode": 0,
      "durationMs": 842,
      "outputTail": "Ran 18 tests in 0.841s\nOK"
    }
  ],
  "hmac": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
}
```

---

## 4. 支柱三：规划—执行解耦契约（`gate model` / `work model` 协同）

依据 `ADR-0003` 与 `ADR-0009` 确立的“判断 / 体力”两层模型分工，复杂任务（`feature` / `refactor` / `epic`）通过契约单将 **高推理 `gate model` 的边界判断** 固化为 **轻量 `work model` 不可逾越的物理围栏**：

### 4.1 契约生命周期：起草 → 仓外锁定 → 跨会话执行
1. **起草（工作区临时草稿）**：规划会话生成 `.jstack/scratch/task-contract.md`（≤ 60 行）：
   ```markdown
   ---
   contract_version: 2
   mode: feature
   allowed_globs:
     - "src/billing/**"
     - "tests/billing/**"
   forbidden_globs:
     - "src/core/auth/**"
     - "migrations/**"
   required_checks:
     - "python3 -m unittest tests/test_billing.py"
   ---

   # Task Contract: Idempotent Webhook Retry Handler
   - Expose `handle_stripe_event(raw_body: bytes, signature: str) -> WebhookResult`.
   - Reuse `IdempotencyStore`; do not introduce external cache clients.
   ```
2. **仓外锁定（`jstack contract lock`）**：确认边界无误后执行锁定命令，CLI 读取当前 `HEAD` 作为 `baseCommit`，将解析后的范围白名单、黑名单、必检命令及契约全文 SHA-256 写入 `~/.local/state/jstack/contracts/<repo-id>/<run-id>.json`。
3. **跨客户端/跨模型接力**：用户可把高推理模型产出的契约无缝交由任意 `harness` 的高速执行模型闭环交付；只要执行模型越界修改受保护目录、删改契约文件或漏跑必检命令，门禁在本地即物理阻断。

---

## 5. 支柱四：CAS 全局缓存与业务仓瘦锁水合（Zero-Vendor Commit）

### 5.1 修订 `ADR-0006`：从入库全量 Vendor 转向 CAS 瘦锁水合
彻底解决业务仓库每次升级 `jstack` 产生数十个 Markdown 评审 diff 的问题，同时规避“纯外部软链被 Cursor 本地插件加载器或受限沙箱拒绝”（`ADR-0006` F5）以及“云端冷克隆悬空软链瘫痪”两大真机坑：

1. **业务仓库提交物极简化（`--vendor-mode cas`，默认）**：
   * 仅提交 `.jstack/lock.json`（含 `version: 3`、`vendor_mode: "cas"`、`entry_mode: "minimal"|"full"`、`vendor.tree` 哈希）与各 `harness` 入口配置（`AGENTS.md` 受管块、hooks 配置、指向 `.jstack/vendor/...` 的入口软链）。
   * `.jstack/vendor/` **不再进入业务仓 Git 历史**。
2. **用户级 `CAS store` 与只读 `hydration`**：
   * 不可变构建产物按树哈希存储在 `~/.cache/jstack/cas/<tree-sha256>/`。
   * `jstack hydrate` 从 `CAS store` 读取匹配 `lock.json` 的版本（若本地缓存缺失则从当前 `jstack` 安装源构建校验写入），在业务仓 `.jstack/vendor/` 下优先通过**硬链接**（同一文件系统下零磁盘拷贝开销，且对 Cursor / 沙箱表现为真实常规文件）、跨文件系统时退化为**只读拷贝**（文件权限锁死为 `0444`，目录 `0555` 并在更新前解除写保护清理），彻底杜绝 Agent 在执行期篡改工作流文件。
   * 忽略规则通过 `git rev-parse --git-common-dir` 写入共享 `info/exclude`，天然兼容主仓库与所有 Git worktree，且不污染业务仓库自身的 `.gitignore`。
3. **冷克隆自愈与离线兜底**：
   * `AGENTS.md` 与 `.claude/rules/jstack-route.md` 的极简受管块末尾嵌入 1 行自愈提示：若 `.jstack/vendor/` 不存在，先运行 `jstack hydrate`；若所在云端沙箱未预装 `jstack`，则退回最小内联安全底线（先定位/复现测试 → 最小修改 → 跑通测试并停在 `PR-ready`）。
   * 针对完全断网且禁止缓存的气隙仓库，保留 `--vendor-mode committed`；现有仓库可通过 `jstack migrate-cas` 一键无损迁移。

---

## 6. 支柱五：Git 原生 ADR 水位治理与可选 `gbrain` Sink

### 6.1 取消默认 `gbrain` 阻塞噪声，延续免冲突 Git 原生记忆
1. **`memory.gbrain` 默认关闭**：在用户级 `~/.jstack/config.json` 与仓库级 `.jstack/config.json` 中引入 `memory.gbrain`（布尔值，默认 `false`）。仅当用户显式开启时，`flow:archive` 才执行 `gbrain` 写回；默认情况下断网、无 MCP 会话干净跳过，不再把缺失 `gbrain` 打印成失败降级噪音。
2. **不建集中式 `INDEX.md`，沿用 `NNNN-slug.md` 与水位巡检**：集中式人工维护 `INDEX.md` 会在多 worktree 并行分支上高频制造合并冲突。v2.0 保持与 `spec:domain-modeling` 完全一致的 `GLOSSARY.md` + `docs/adr/NNNN-slug.md` 规范，仅在满足“难以逆转 + 缺少上下文会困惑 + 存在真实权衡”三条标准时沉淀 ADR；并由 `jstack doctor` 动态扫描 `docs/adr/` 统计活跃 ADR 数量，超出阈值（如 > 50 篇）时提示归档陈旧条目至 `docs/adr/archive/`。

---

## 7. Python 3 标准库参考内核与现仓集成设计

以下参考实现展示如何直接复用现仓 `src/flow/skills/route/verify.py` 的 `tree(repo)`，用零第三方依赖的 Python 3 标准库补齐**仓外 `contract lock` 校验**、**纯 `treeSha` 回执签发**与 **`pre-push` 门禁验证**：

```python
#!/usr/bin/env python3
"""jstack v2.0 reference gate kernel (Python 3 stdlib only).

Integrates directly with `src/flow/skills/route/verify.py:tree(repo)` to provide:
1. Out-of-tree contract locking (`contract lock`) in XDG state dir.
2. Three-way NUL-delimited scope enforcement (`baseCommit` diff ∪ staged ∪ untracked).
3. Forced execution of repo `verify.command` + locked `requiredChecks`.
4. Commit-invariant pure `treeSha` receipts verified against `<local_sha>^{tree}` in `pre-push`.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable

# Reuse existing battle-tested `verify.tree(repo)` from src/flow/skills/route/verify.py
import verify  # noqa: E402

ZERO_OID = "0" * 40
ZERO_OID_SHA256 = "0" * 64


def _state_root() -> Path:
    base = os.environ.get("JSTACK_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state")),
        "jstack",
    )
    return Path(base)


def _git_bytes(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=repo,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return proc.stdout


def _git_text(repo: Path, *args: str) -> str:
    return _git_bytes(repo, *args).decode("utf-8", errors="replace").strip()


def _repo_id(repo: Path) -> str:
    common_dir = Path(_git_text(repo, "rev-parse", "--git-common-dir"))
    if not common_dir.is_absolute():
        common_dir = (repo / common_dir).resolve()
    return hashlib.sha256(str(common_dir).encode("utf-8")).hexdigest()[:16]


def _hmac_key_path() -> Path:
    root = _state_root()
    root.mkdir(parents=True, exist_ok=True)
    key_path = root / ".hmac-key"
    if not key_path.is_file():
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(secrets.token_hex(32))
    return key_path


def _sign(payload: dict) -> str:
    secret = _hmac_key_path().read_text(encoding="utf-8").strip().encode("ascii")
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


def _changed_files_union(repo: Path, base_commit: str) -> set[str]:
    """Collect committed-since-base ∪ staged ∪ untracked paths using -z NUL delimiters."""
    paths: set[str] = set()
    cmds = (
        ("diff", "--name-only", "-z", base_commit),
        ("diff", "--name-only", "--cached", "-z"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    )
    for args in cmds:
        raw = _git_bytes(repo, *args)
        for entry in raw.split(b"\0"):
            if entry:
                paths.add(os.fsdecode(entry))
    return paths


def _matches_any(rel_path: str, globs: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(rel_path, pat) for pat in globs)


def enforce_contract_lock(repo: Path, lock_path: Path) -> dict:
    """Verify workspace contract integrity and enforce allowed/forbidden globs."""
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    source_rel = lock_data.get("contractSourceRel")
    expected_digest = lock_data.get("contractDigest")
    if source_rel and expected_digest:
        source_file = repo / source_rel
        if not source_file.is_file():
            raise RuntimeError(f"CONTRACT_TAMPERED: missing {source_rel}")
        actual_digest = hashlib.sha256(source_file.read_bytes()).hexdigest()
        if actual_digest != expected_digest:
            raise RuntimeError(f"CONTRACT_TAMPERED: {source_rel} modified after lock")

    changed = _changed_files_union(repo, lock_data["baseCommit"])
    allowed = lock_data.get("allowedGlobs") or []
    forbidden = lock_data.get("forbiddenGlobs") or []

    for rel in sorted(changed):
        if rel.startswith(".jstack/"):
            continue
        if _matches_any(rel, forbidden):
            raise RuntimeError(f"SCOPE_VIOLATION: {rel} matches forbiddenGlobs")
        if allowed and not _matches_any(rel, allowed):
            raise RuntimeError(f"SCOPE_VIOLATION: {rel} is outside allowedGlobs")
    return lock_data


def verify_and_issue_receipt(
    repo: Path,
    run_id: str,
    *,
    lock_path: Path | None = None,
    extra_commands: list[str] | None = None,
) -> Path:
    """Run repo verify.command + locked requiredChecks, then bind pure treeSha."""
    cmds_to_run: list[str] = []
    req = verify.settings(repo)
    if req is not None:
        cmds_to_run.append(req[0])

    lock_id = None
    if lock_path and lock_path.is_file():
        lock_data = enforce_contract_lock(repo, lock_path)
        lock_id = lock_data.get("lockId")
        for cmd in lock_data.get("requiredChecks") or []:
            if cmd not in cmds_to_run:
                cmds_to_run.append(cmd)

    for cmd in extra_commands or []:
        if cmd not in cmds_to_run:
            cmds_to_run.append(cmd)

    if not cmds_to_run:
        raise RuntimeError("No verification command configured in .jstack/config.json, contract lock, or CLI.")

    records = []
    for cmd in cmds_to_run:
        t0 = time.monotonic()
        proc = subprocess.run(["bash", "-c", cmd], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        dt_ms = int((time.monotonic() - t0) * 1000)
        if proc.returncode != 0:
            raise RuntimeError(f"Verification failed ({proc.returncode}): {cmd}\n{proc.stdout}")
        tail = "\n".join(proc.stdout.splitlines()[-15:])
        records.append({"cmd": cmd, "exitCode": 0, "durationMs": dt_ms, "outputTail": tail})

    # Re-check contract scope AFTER tests run (catches tests mutating forbidden files)
    if lock_path and lock_path.is_file():
        enforce_contract_lock(repo, lock_path)

    # Pure working-tree Merkle hash (invariant across `git commit`)
    tree_sha = verify.tree(repo, warn_non_regular=False)
    payload = {
        "schemaVersion": 2,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repoRoot": str(repo.resolve()),
        "treeSha": tree_sha,
        "contractLockId": lock_id,
        "commands": records,
    }
    payload["hmac"] = _sign({k: v for k, v in payload.items() if k != "hmac"})

    receipt_dir = _state_root() / "receipts" / _repo_id(repo)
    receipt_dir.mkdir(parents=True, exist_ok=True)
    out = receipt_dir / f"{run_id}.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out


def check_pre_push(repo: Path, receipt_path: Path, lock_path: Path | None, stdin_lines: Iterable[str]) -> int:
    """Pre-push gate: verify `<local_sha>^{tree} == receipt.treeSha` for branch pushes."""
    if not receipt_path.is_file():
        print("[jstack GATE BLOCKED] Missing verification receipt.", file=sys.stderr)
        return 1

    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    expected_hmac = _sign({k: v for k, v in receipt.items() if k != "hmac"})
    if not hmac.compare_digest(receipt.get("hmac", ""), expected_hmac):
        print("[jstack GATE BLOCKED] Receipt HMAC verification failed.", file=sys.stderr)
        return 1

    if lock_path and lock_path.is_file():
        try:
            lock_data = enforce_contract_lock(repo, lock_path)
        except RuntimeError as exc:
            print(f"[jstack GATE BLOCKED] {exc}", file=sys.stderr)
            return 1
        passed_cmds = {item["cmd"] for item in receipt.get("commands", []) if item.get("exitCode") == 0}
        required = set(lock_data.get("requiredChecks") or [])
        cfg = verify.settings(repo)
        if cfg is not None:
            required.add(cfg[0])
        missing_cmds = sorted(required - passed_cmds)
        if missing_cmds:
            print(f"[jstack GATE BLOCKED] Missing required checks in receipt: {missing_cmds}", file=sys.stderr)
            return 1

    for raw_line in stdin_lines:
        parts = raw_line.strip().split()
        if len(parts) != 4:
            continue
        _local_ref, local_sha, remote_ref, _remote_sha = parts
        if local_sha in (ZERO_OID, ZERO_OID_SHA256) or remote_ref.startswith("refs/tags/"):
            continue
        pushed_tree = _git_text(repo, "rev-parse", f"{local_sha}^{{tree}}")
        if pushed_tree != receipt["treeSha"]:
            print(
                f"[jstack GATE BLOCKED] Pushed tree {pushed_tree[:12]} != verified tree {receipt['treeSha'][:12]}",
                file=sys.stderr,
            )
            return 1
    return 0
```

---

## 8. 渐进式实施路线图与 GitHub Issue 拓扑

所有演进工作已拆分为 **5 张可独立闭环的垂直切片 Ticket**（隶属父 Spec [#164](https://github.com/jionpz/jstack/issues/164)），当前可直接并行启动前沿（`#165`、`#166`、`#167`）：

```mermaid
flowchart LR
    T1["#165 仓外契约锁与树回执 pre-push 门禁"] --> T3["#168 编译期单跳快路径协议"]
    T2["#166 prompt 注入压缩与入口收敛 (9→1)"] --> T3
    T2 --> T4["#169 CAS 全局缓存与瘦锁水合"]
    T5["#167 可选 gbrain Sink 与 ADR 水位检查"]
```

| 切片 | GitHub Ticket | 依赖状态 | 核心交付与验证接缝 |
| :--- | :--- | :--- | :--- |
| **T1** | [#165](https://github.com/jionpz/jstack/issues/165) | 无阻塞（前沿） | Python 3 仓外 `contract lock`、三路 `-z` 范围检查、纯 `treeSha` 回执与 `<git-common-dir>` `pre-push` 门禁 |
| **T2** | [#166](https://github.com/jionpz/jstack/issues/166) | 无阻塞（前沿） | `prompt.sh` 稳态 ≤ 3 行压缩、`--entry-mode minimal/full` 收敛及 5 端测试更新 |
| **T3** | [#168](https://github.com/jionpz/jstack/issues/168) | 依赖 `#165`、`#166` | `./jstack build` 编译 4+1 单跳快路径协议、保持 Keel `managed-export` 全兼容及 `./jstack eval` 对比 |
| **T4** | [#169](https://github.com/jionpz/jstack/issues/169) | 依赖 `#166` | `~/.cache/jstack/cas/` 只读水合（`0444` 硬链）、worktree `info/exclude`、`jstack migrate-cas` 与冷克隆自愈 |
| **T5** | [#167](https://github.com/jionpz/jstack/issues/167) | 无阻塞（前沿） | `memory.gbrain = false` 默认开关及 `jstack doctor` 活跃 ADR 水位巡检 |

---

## 9. 验收标准与定量考核指标

全部 5 张子切片合入后，须通过以下 **7 项定量工程验收指标** 方可发布 `jstack v2.0.0`：

| 编号 | 考核维度 | v0.1.x 基线参考 | v2.0 刚性验收阈值 | 验证方法 |
| :--- | :--- | :--- | :--- | :--- |
| **KPI-1a** | **每轮常驻底座 Token 税** | 9 个入口 skill + 全量命令注入 | **≤ 350 Tokens/轮**（引导块 + 稳态 prompt + 单入口） | `./jstack check` 静态字符/Token 预算统计与 `./jstack eval` |
| **KPI-1b** | **按需单跳协议 Token 税** | 多跳累计 4,500–9,000 Tokens | **≤ 900 Tokens/协议** | `./jstack check` 对编译产物执行体积守卫 |
| **KPI-2** | **短路径协议跳转深度** | 2–4 次跨文件读取 | **`Question` / `XS` 严格 ≤ 1 次协议读取** | 检查 `./jstack eval` 会话轨迹的 `Read` 次数 |
| **KPI-3** | **推前篡改/推旧提交拦截率** | 无 `pre-push` `<local_sha>^{tree}` 物理校 | **100% 物理阻断**（同时保证 `verify → commit → push` 零失效） | `tests/` 模拟改 1 字节/推旧提交/删分支/推 tag |
| **KPI-4** | **契约越界与空指令绕过拦截率** | 仅事后 `--recheck-size` 提示 | **100% 物理阻断**（含已提交越界与篡改工作区契约） | `tests/` 模拟提交越界文件与 `verify -- true` 绕过 |
| **KPI-5** | **业务仓库安装提交体积** | `.jstack/vendor/` 数十文件入库 | **仅 `.jstack/lock.json` + 最小入口配置**（零 vendor diff） | 检查 `--vendor-mode cas` 仓库 `git diff --stat` |
| **KPI-6** | **核心外部服务依赖 & Keel 兼容** | 归档默认尝试 `gbrain` 写回 | **0 外部服务依赖**，且 `tests/managed-export.py` **100% 通过** | 断网无 MCP 跑通全流程 + `./jstack check` 全绿 |
