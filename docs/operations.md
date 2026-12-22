# CI、Smoke 验证、评测与发布运维（v5）

## 离线 CI 与 `./jstack check`

[`.github/workflows/check.yml`](../.github/workflows/check.yml) 在 `macos-15-intel`（保留系统 `/bin/bash` 3.2 与 UTF-8 locale）和 `ubuntu-24.04` 上直接冷克隆运行 `./jstack check`（无需先 hydrate）：

1. **构建、清单与离线发行记录**：`upstream/` + `patches/` 与 `plugins/` 一致性、`pstack-cursor` 转换规则、Claude/Cursor 双端 manifest、`package.json`（Pi skills）、`src/flow` 与 `plugins/flow` 逐字节同步、`plugins/release-manifest.json` 确定性摘要校验。
2. **自足仓库与体积门禁**：确认本仓无 dogfood `.jstack/` 或跨目录入口残留；对本仓与 `examples/{personal,team}-recordbook` 运行 `./jstack doctor --repo`；检查 `route/SKILL.md` 预算（`<= 8192` 字节，frontmatter `<= 400` 字节）与仓内自研代码/文档体积上限。
3. **行为单测与自检**：`tests/test_*.py`（个人安装/卸载生命周期与归属保护、双模 `doctor`、发行清单、示例仓冷克隆、评测与发布脚本）、`tests/bash32-compat.sh`、`claude plugin validate`、`./jstack eval --selftest` 与 `./jstack eval --replay`。

## 隔离个人环境 Smoke 验收

- **命令**：`./jstack smoke [all|claude-code|pi|omp|cursor|codex]`（或 `./jstack check --smoke`）。所有宿主均在临时隔离 `HOME` 中执行个人安装、幂等重装、`doctor --harness`、业务仓零差异检查与卸载验证，不触碰真实用户目录。
- **离线验证**：`./jstack smoke cursor` 调用 Cursor 内置 `plugins-loader.cjs` 离线核验三插件加载、部分卸载与 `pstack-cursor` 转换；`./jstack smoke codex` 运行 `codex debug prompt-input` 核验空业务仓可发现个人缓存中的 12 个隐式可见技能（模型、委派仍标为未验证）。
- **付费模型烟测**：`smoke claude-code`、`smoke pi`、`smoke omp`（以及 `smoke all`）会触发真实模型调用；可通过 `JSTACK_SMOKE_{CLAUDE,PI,OMP}_MODEL` 指定模型，`JSTACK_SMOKE_TIMEOUT` 默认 600s。

## 配对评测（`./jstack eval`）

- `./jstack eval --selftest` 离线验证 `evals/tasks/` 全部样例；`./jstack eval --replay` 离线重放 `evals/replays/cases.json` 合成事件（区分诚实未交付与误报完成、规则篡改、漏停与异常样本），两者均已接入 `./jstack check`。
- 真实模型对照（会产生费用，运行前需确认模型与样本预算）：

```bash
# v5 五组对照（A a-bare / B b-repo（另含 b-docs、b-tests） / C c-flow / D d-methods / E e-all）
./jstack eval --harness claude --model "$MODEL" --group v5 pair-auth-edit-allow pair-auth-edit-widen
```

- 报告明确区分 `live` 与 `replay`，并附 v5 八类口径汇总表；记录写入 `~/.local/state/jstack/evals/results.jsonl`。

## 正式发布、升级与回滚

1. **发布（仅干净 `main`）**：确认 `package.json` 与 `src/flow/` manifest 版本一致并合并进 `main`、CI 绿灯后，运行 `./jstack release --check`（自动跑 `./jstack check --smoke`）与 `./jstack release --publish`。
2. **个人升级与卸载**：拉取或解压目标发行包后运行 `./jstack install --harness <h> --plugins <list>`（幂等更新，不触碰业务仓）；卸载运行 `./jstack uninstall --harness <h> --plugins <list>`。
3. **离线固定版本**：受控环境保存完整发行包与 `plugins/release-manifest.json`，校验其中各插件的 `version`、`source.commit`/`tree_sha256`、补丁 `sha256` 与 `artifacts.*.tree_sha256`。
