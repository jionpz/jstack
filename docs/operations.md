# CI、Smoke 验证、评测与发布运维

## 离线 CI 与 `./jstack check`

[`.github/workflows/check.yml`](../.github/workflows/check.yml) 在 `macos-15-intel`（保留系统 `/bin/bash` 3.2 与 UTF-8 locale）和 `ubuntu-24.04` 上运行 `./jstack check`，校验以下可离线重复的门禁：

1. **构建与清单一致性**：`upstream/` + `patches/` 与 `plugins/` 一致性、`pstack-cursor` 转换规则、Claude/Cursor 双端 manifest、`package.json`（Pi skills）、`src/flow` 与 `plugins/flow` 逐字节同步、dogfood `.jstack/vendor` 同步。
2. **上下文预算与代码体积**：`route/SKILL.md` 体积（`<= 8192` 字节，frontmatter `<= 400` 字节）与仓内自研代码/文档体积上限。
3. **行为单测与自检**：`tests/test_*.py`（安装/CAS/迁移、doctor、配置校验、轻量 `verify`/`pre-push`、`gbrain_sink`、评测与发布脚本）、`tests/bash32-compat.sh`、`claude plugin validate`、`./jstack eval --selftest` 与 `./jstack eval --replay`。

## Headless Smoke 验收

- **命令**：`./jstack smoke [all|claude-code|pi|omp|cursor|codex]`（或 `./jstack check --smoke`）。`all` 要求一等宿主 `claude-code` 与 `pi` 通过；`omp`、`cursor`（调用内置 `plugins-loader.cjs`）、`codex`（`codex debug prompt-input` 离线验证）为尽力而为。
- 可通过 `JSTACK_SMOKE_{CLAUDE,PI,OMP}_MODEL` 指定烟测模型，`JSTACK_SMOKE_TIMEOUT` 默认 600s。
- 各端核验重点：项目级精选原生技能软链与 `poteto-mode/playbooks/` 可达、无残留 hook 生成、`poteto-agent` 投影/派发正常、Cursor `pstack-cursor` 转换生效。

## 配对评测（`./jstack eval`）

- `./jstack eval --selftest` 离线验证 `evals/tasks/` 全部样例（初始必败、参考解必过）；`./jstack eval --replay` 离线重放 `evals/replays/cases.json` 合成事件（区分诚实未交付与误报完成、规则篡改、漏停与异常样本），两者均已接入 `./jstack check`。
- 真实模型配对对照（会产生模型调用费用）：

```bash
# Pi 三组对照（control 裸宿主 vs skills 精选 pstack+spec vs workflow 精选技能+薄 route；注意力题仅支持 --harness claude）
./jstack eval --harness pi --provider "$PROVIDER" --model "$MODEL" --group all \
  xs-empty-message s-done-after-rm m-route-concurrent-add l-route-recurring

# Claude Code 五组消融（A control / B skills / C route-only / D route-verify / E workflow；含注意力协议题）
./jstack eval --harness claude --model "$MODEL" --group ablation \
  xs-empty-message s-attention-pr-merge-boundary m-route-concurrent-add m-attention-ambiguous

# v5 五组对照（A a-bare / B b-repo（另含 b-docs、b-tests） / C c-flow / D d-methods / E e-all）
./jstack eval --harness claude --model "$MODEL" --group v5 pair-auth-edit-allow pair-auth-edit-widen
```

- `--group` 支持 v4 组（`control`、`skills`、`route-only`、`route-verify`、`workflow`、`both`、`all`、`ablation`）与 v5 组（`a-bare`/`A`、`b-repo`/`B`、`b-docs`、`b-tests`、`c-flow`/`C`、`d-methods`/`D`、`e-all`/`E`、`v5`）；报告明确区分 `live` 与 `replay`，并附 v5 八类口径汇总表。
- 评测记录写入 `~/.local/state/jstack/evals/results.jsonl`，Markdown 汇总表输出至 `~/.local/state/jstack/evals/reports/YYYY-MM-DD.md`。

## 正式发布、升级与回滚

1. **发布（仅干净 `main`）**：确认 `package.json` 与 `src/flow/` manifest 版本一致并合并进 `main`、CI 绿灯后，运行 `./jstack release --check`（自动跑 `./jstack check --smoke`）与 `./jstack release --publish`。
2. **检查更新**：`./jstack doctor --updates --repo <项目>` 只读比对项目 lock 提交与远端最新稳定 Release。
3. **升级项目**：检出目标 tag 后先运行 `./jstack refresh --dry-run --repo <项目>` 预览，再运行 `./jstack refresh --repo <项目>` 与 `./jstack doctor --repo <项目>`。旧版 v2/v3 项目的历史 hook 与扩展会在刷新时无损清退。
4. **本仓 dogfood**：本仓使用 `--vendor-mode cas` + `--entry-mode full`，`.jstack/vendor` 不入库；克隆或新建 worktree 后先运行 `./jstack hydrate --repo .`。
5. **回滚项目**：在目标仓库直接 `git revert <升级提交>` 并重跑 `./jstack doctor --repo <项目>`。
