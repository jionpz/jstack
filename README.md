# jstack

jstack 把选定的 `pstack` 和 `matt`（`mattpocock/skills`）技能串成一套工作流：明确什么时候调用哪个技能、做到什么程度进下一步，上游文件一个字不改，只在两个配置文件里统一管理并装到多个宿主。

## 安装

```bash
./jstack install --harness <claude-code|codex|pi|omp|cursor|opencode>
./jstack install --harness generic --dest /path/to/skills   # 自包含导出到任意目录
./jstack doctor                                              # 查看各宿主状态、版本与 here.md 路径
```

安装器只打印提示，不修改业务仓与用户的全局说明文件。请在宿主的全局说明里手动加一句：
> 改代码、写需求、评审、开 PR 之前，先读 `route` 技能。

从 v5 升级前，先在旧版对每个用过的宿主运行 `./jstack uninstall --harness <名> --plugins flow,spec,pstack`，再拉 v6 安装。

## 更新和退回

```bash
./jstack update                 # 更新到最新 main，并按 config.json 重装已列出的宿主
./jstack update <版本或提交>    # 退回到指定版本并重装宿主
./jstack uninstall --harness <宿主名>
```

## 工作流一览

小改动直接从「4 动手」开始；其余从符合情况的阶段进入，详见 [skills/route/SKILL.md](skills/route/SKILL.md)：

| 阶段 | 主要用谁 | 做完的标志 |
|---|---|---|
| 1 想清楚 → 2 写下来 | `matt`（`grill-with-docs`、`grilling`、`wayfinder`、`to-spec`、`to-tickets`） | 会改做法的问题有答案，术语、决定、规格与拆单落定 |
| 3 定方案 → 4 动手 | `matt`（`prototype`）+ `pstack`（`architect`、`blast-radius`、`interrogate`、`poteto-mode` 剧本） | 方案选定，真实入口能用，复现步骤不再出错 |
| 5 验证、交付 → 6 收尾 | `route` 复核、交付边界与业务知识归档规则 + `pstack` 开 PR 剧本 | 代码答不出的业务知识入库（代码逻辑一律不写），默认止步于 `PR-ready` |

## 怎么配置（两个文件）

1. **仓库里的 [jstack.json](jstack.json)**：`sources` 锁定两家上游提交与收录技能；`workflow` 生成 `route` 的阶段表；`pstack_roles` 规定每个角色用哪档模型。
2. **机器上的 `~/.config/jstack/config.json`**：首次安装生成，不填也能用（默认 `inherit-parent`）。`harnesses` 列了谁就只装谁，每宿主可填 `deep`、`main`、`light`、`other` 四档；`matt` 填新仓默认答案；`self_merge` 填允许低风险自动合并的 `<owner>/<repo>`（默认空）。改完跑 `./jstack update` 生效。

## 支持的宿主和实测情况

支持 Claude Code、Codex、Pi、OMP、Cursor、OpenCode 2 与 `generic` 通用导出。各宿主安装位置与实测结果见 [docs/harness.md](docs/harness.md)。

## 怎么加减技能

先明确“什么时候用它、和已有的重不重、做完的标志是什么”，写进 `jstack.json` 的 `pick` 和 `workflow`，若改动了 `pick` 范围先跑 `./jstack upgrade <pstack|matt> <当前锁定提交>` 同步 `upstream/`，再跑 `./jstack build` 与 `./jstack check`。维护者升级上游最新提交用 `./jstack upgrade [pstack|matt]`，每周一由 `upgrade.yml` 自动检查并开 PR（只开 PR，不自动合并）。

## 怎么看效果

在业务仓库里跑 `./jstack stats [--weeks N]`（只读现算，默认 8 周）：按周统计合入数、7 天内返工率（按 PR 有无 `复核` 行分组对照）、一次过比例、平均复核轮数与 `needs-human` 问人次数及中位耗时；未装或未登录 `gh` 时输出前两列。

## 团队仓库要自己写的五条

jstack 装在个人机器上，不往业务仓写文件。要所有人（含未装 jstack 的人和工具）都守的规则必须写进业务仓的 `AGENTS.md`，能用 CI 拦的就用 CI 拦：

1. **哪几类改动要先问人**：写明权限、口径、持久化结构、对外接口等未决时必须停手提问的边界。
2. **合并前谁来验**：写明哪些改动必须由未参与编写的独立会话或双路盲审复核，不能只靠作者自测。
3. **怎样算不过**：区分必拦错误（用户可见缺陷、检查不过、文档规则冲突）与不挡交付的建议。
4. **验完又改了，重验多少；连着不过怎么办**：按改动范围定重验粒度；连续两轮不过先停手验证共同假设。
5. **谁能合，什么时候能合**：写明合并权限、必过 CI 与核对 `验证版本` / `复核` 行的门禁。

## 来源和许可证

- `pstack`：来自 [cursor/plugins](https://github.com/cursor/plugins/tree/main/pstack)（Lauren Tan），MIT。
- `matt`：来自 [mattpocock/skills](https://github.com/mattpocock/skills)（Matt Pocock），MIT。
- `jstack`（`route`、对照表与脚本）：MIT。
