# CI、Smoke 验证与发布运维

## 离线 CI 与 `./jstack check` 排查

[`.github/workflows/check.yml`](../.github/workflows/check.yml) 在 `macos-15-intel`（保留 macOS 15、系统 `/bin/bash` 3.2 与 UTF-8 locale；Apple Silicon 另做本机 smoke）和 `ubuntu-24.04` 上运行 `./jstack check`，检验可离线重复的工程约束：

1. 构建一致性（`upstream/` + `patches/` vs `plugins/`、`pstack-cursor` 转换规则、双端 manifest、Pi package）。
2. Fast-path 单跳协议（5 份 `<= 900` Tokens）、`stages.md` 跨布局定位、单轨 `tree receipt` 与仓外契约锁、多端 Hook 协议、`managed-export` / `tool-policy`、CAS 水合与 CLI 安全、以及代码/文档体积门禁。
3. `claude plugin validate` 与 `./jstack eval --selftest`（验证 `evals/tasks` 初始必败、应用参考解必过；`m-route-concurrent-add` 仅在临时测试目录注入屏障验证竞态）。

**诊断顺序**：先确认 Actions 最新非 cancelled/queued 运行；定位第一条 `✗` 并用对应子测试单独复现；本地运行 `./jstack eval --selftest <任务>` 验证单题自检。

## AI 调用 CLI 的配对评测

`./jstack eval cli-usability --repo OWNER/REPO --pr 190 191 --samples 4 --provider PROVIDER --model MODEL` 需要已配置的 Pi 模型、可读取该仓库的 `gh` 及已合并的 PR 编号。每组用同一模型分别从两端的根帮助出发，最多调用五次，目标是在一个 JSON 中取得同一 PR 的 URL 和完整 head SHA。JStack 读取临时工作树中经 `land` 核实的交付记录，`gh` 读取 GitHub；评测前后核对这两个字段。该任务衡量发现和构参，不衡量网络延迟或远端 CI。

每次试验向标准输出写一行 JSON，可重定向到文件。比较 `pass`、`calls`、`invalid` 和逐轮 `tokens`；无效调用包括越界命令、非零退出和重复无进展。模型或网络故障另列 `infrastructure_error`。有一个基线为零时报告原始次数。

## Headless Smoke 与真机首轮验收

- **自动 smoke**：`./jstack smoke [all|claude-code|pi|omp|cursor|codex]`（或 `./jstack check --smoke`）。`all` 要求 `claude-code` 与 `pi` 通过（`JSTACK_SMOKE_TIMEOUT` 默认 600s，`SMOKE_SETTLE_LINE` 处理 Pi subagents 常驻句柄）；`omp`、`cursor`（调用内置 `plugins-loader.cjs`）、`codex` 为尽力而为。各端可用 `JSTACK_SMOKE_{CLAUDE,PI,OMP}_MODEL` 指定模型，宿主默认模型无效或额度耗尽时，失败应计为环境问题，不当作 JStack 缺陷。
- **Pi**：真实检查阶段续接、技能目录、隐藏入口与后台 Agent，另在同一临时项目直接执行 route 比对提供者。按委派 ID 核对结果或完成通知；仅正常结束且未调用任何工具时重试一次，已派发或出错不重发。
- **Codex 离线范围**：以隔离的空白 HOME 运行 `codex debug prompt-input` 检查项目 route 可见，执行已安装的 `locate.sh` 比对提供者，并检查 agent 定义。不会调用模型、写入信任或使用用户凭据。不支持该调试命令时报告未通过。需另验真实模型时，使用已授权的独立测试环境在临时克隆中手动运行 `codex exec --ephemeral -s read-only "Do not use tools. Reply only OK."`；此项只确认模型响应。Hook 与子代理须另行在宿主中核验。
- **干净克隆首轮手工验收**（需模型与登录态）：用 `./jstack install --scope project --harnesses <h> --repo <tmp>`（测 Pi 委派时加 `--with-pi-recommended`）生成临时仓并提交后克隆到新路径，隔离用户级 JStack 插件/扩展打开新会话，逐项核对：
  1. **只读调查**：发送「为什么 `lookup` 会返回 None？」，确认从克隆内读取 `route/SKILL.md`、`size=Question`、`path=investigate`、工作区干净。
  2. **普通问候**：新会话发「你好」，不应加载 `route` 或创建状态记录。
  3. **阶段提示**：执行 `stage.sh start execute,verify` 后结束回合，确认没有强制续跑。下一轮检查阶段提示和未完成状态。可用 Node 24 执行 `node evals/harness-ablation.mjs` 重放历史对照，需本地包含基线提交 7eaf646。
  4. **Pi 委派**：缺委派工具时直接验证并标注 `direct`。带 `--with-pi-recommended` 的项目通过 `Agent` 验证独立上下文。
  5. **Codex 交互验收**：在隔离的普通项目上，保留一个无关 Hook，从旧版安装开始，先预览再连续刷新两次。核对预览零写入、两次结果相同、用户 Hook 保留。用已登录的 Codex 打开项目，由用户在原生界面核准信任。在 `/hooks` 核对项目 `UserPromptSubmit` 已启用且 JStack 的 Stop 已清退。实际发送开发请求，检查阶段提示。暂停后在下一轮用 `./jstack runs --repo "$clone" --json` 核对同一运行 ID 和阶段。显式 `verify` 前检查命令调用次数应为零，完成后核对回执、提交和远端 CI。跳过信任或仅离线发现入口时保留待验状态。
  - Cursor IDE 排查：`./jstack install-cursor` 验证 `~/.cursor/plugins/local/{pstack,spec,flow}` 为普通目录（非符号链接）且包含 `is_background: true`。

## 正式发布、升级与回滚

1. **发布（仅干净 `main`）**：`./jstack release --check` 跑通完整 `./jstack check --smoke` 后，运行 `./jstack release --publish` 发布 `vX.Y.Z` GitHub Release（`vX.Y.Z` tag 永不移动或覆盖）。
2. **检查可用更新**：`./jstack doctor --updates --repo <项目>` 只读比对项目 lock 的提交与远端最新稳定 Release（显式联网，`prompt` hook 不联网；限流时自动复用本机 `gh`）。
3. **升级项目**：从官方 tag 检出（`git checkout --detach vX.Y.Z`），在旧 checkout 或新版本中先运行 `./jstack refresh --dry-run --repo <项目>` 预览，再执行 `./jstack refresh --repo <项目>` 与 `./jstack doctor --repo <项目>` 并提交目标仓 diff。新接入团队项目先按 [ADR-0006](adr/0006-project-level-install.md) 与 CAS 模式初始化（用户级渠道另用原生插件市场更新）。
4. **本仓 dogfood**：本仓与用户默认路径一致使用 `--vendor-mode cas`，`.jstack/vendor` 不入库；克隆或新建 worktree 后先运行 `./jstack hydrate --repo .`（CI 在 `./jstack check` 前同样执行），缺失 vendor 时 check 直接失败而非跳过。
5. **回滚项目**：在目标仓库直接 `git revert <升级提交>` 并重跑 `./jstack doctor --repo <项目>`；需要修复 JStack 本身时在 `main` 提交修正并发布新 tag。演练只应在专用临时克隆中进行。

## 技能与编排的配对评测

- `./jstack eval --selftest` 仅在临时仓库验证样例。另有 `test_guidance.py` 将并发修复拆开，核对单测全绿时真实 CLI 丢写仍会失败。
- 经授权使用真实模型时，`./jstack eval --harness pi --provider "$PROVIDER" --model "$MODEL" --group all --samples 3 m-route-concurrent-add` 可在同一设置下跑三组。Claude Code 使用 `--harness claude`，省去 `--provider`。这会调用模型并产生费用。
- `control` 只用原生宿主，`skills` 增加同版 Matt 和 PStack，`workflow` 运行完整流程。前两组清除路由提示，保留普通项目约束。默认 `both` 仍只运行 workflow 与 control。各组独立工作目录，比较以实际行为、验收遗漏和人工开销为准；汇总表单列按需方法页读取次数，其用量已计入总 tokens。参见 [ADR-0018](adr/0018-skill-guided-flow.md)。
