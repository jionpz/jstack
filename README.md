# jstack

jstack 把锁定版本的 [pstack](upstream/pstack/README.md) 和 [Matt Pocock 技能选集](https://github.com/mattpocock/skills) 装到多个宿主。项目级安装后，每个新任务默认先经过 [route](skills/route/SKILL.md)。说“这次不用 jstack”可以跳过当前任务。个人安装不写全局说明，按宿主能力发现技能，也可以显式调用。

| 请求 | route 如何处理 |
|---|---|
| 翻译一句话、改错字 | 直接处理并核对，无需加载上游技能 |
| 把会议记录整理成周报 | 区分已定事项与建议，回查人名和时间，需要润色时用 pstack 的 `unslop` |
| 和我分轮推敲方案，确定后写成 RFC | 用 matt 的 `grilling` 讨论决策，再用 pstack 的 `technical-writing` 写文档 |
| 修 bug | 进入 pstack 的 `poteto-mode`，由它选择剧本 |

同一任务的追问沿用当前流程。点名技能时直接选中该入口。“直接回答”只调整表达，“本次会话不用 jstack”会在会话内跳过路由。

## 安装

在 jstack 仓库中运行以下命令。宿主名和导出目录按需替换。

```bash
./jstack install --harness codex
./jstack install --harness generic --dest /path/to/skills
./jstack doctor
```

支持 `claude-code`、`codex`、`pi`、`omp`、`cursor`、`opencode`（2.x）和 `generic`。安装路径与实测情况见 [宿主说明](docs/harness.md)。

安装器在 `route/` 中生成 `here.md`，列出宿主、工具对照表和两个上游目录。通用导出使用相对路径，可以整个搬走。个人安装不修改全局说明或业务仓库；项目级安装只写入目标仓库的受管路径（见下节）。

## 项目级安装

需要让团队使用同一套技能、且成员不安装 jstack 也能克隆即用时，可把产物直接写入业务仓库并提交：

```bash
./jstack install --project /path/to/repo
./jstack update --project /path/to/repo
./jstack doctor --project /path/to/repo
./jstack uninstall --project /path/to/repo
```

- **目录结构**：全部内容只放一份在 `.claude/` 下（`skills/`、`docs/`、`README.md`、`LICENSE-*`、`agents/`、`rules/jstack.md`、`jstack.lock.json`），所有宿主共享同一份裸名技能；Pi 不读 `.claude/skills/`，在 `.pi/settings.json` 中合并 `"../.claude/skills"`；子代理定义分别写入 `.claude/agents/`（Claude Code）、`.cursor/agents/`（Cursor）、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`；`AGENTS.md` 追加受管块。全程只写普通文件，不使用符号链接，兼容 Windows。
- **体积与更新**：共约 7.7M，随仓库提交，不登记到 `~/.config/jstack/config.json`。个人 `./jstack update` 不会修改项目；项目升级由维护者重跑 `./jstack update --project` 并提 PR。从旧版 `.agents/` 布局升级时，重跑 `./jstack update --project` 会自动迁移并清理空目录。
- **成员首次打开**：在 Claude Code 中，信任对话框默认选中 `No, exit`，需按方向键选到 `Yes, I trust this folder`；在 Pi 中需确认项目信任。
- **与个人安装共存**：Claude Code 中个人安装使用 `pstack:`、`matt:`、`jstack:` 前缀，项目安装使用裸名，两者可并存；`doctor --project` 会直接检测各宿主的个人安装并给出警告。Cursor 默认开启 `thirdPartyExtensibility`，会读取 `~/.claude` 下的插件，所以用 Cursor 时不要同时给 Claude 和 Cursor 装个人 jstack；Cursor 询问是否导入 Claude Code 代理（`importClaudeCodeAgents`）时选“不导入”，子代理就只从 `.cursor/agents/` 读一份。

## 更新和卸载

```bash
./jstack update                  # 更新到最新 main，重装已登记的宿主
./jstack update <版本或提交>     # 切换到指定版本，重装已登记的宿主
./jstack uninstall --harness codex
```

本机的 `~/.config/jstack/config.json` 由安装器维护。`harnesses` 登记宿主，`harnesses.generic.dest` 记录导出目录。模型选择、验证和交付流程由上游技能、宿主、用户和项目规则决定。安装或使用索引本身不授权对外操作。

已有 v7.1.0 项目启用默认路由时，由维护者在 v7.2.0 的 jstack 目录运行 `./jstack update --project <仓库>`，检查变更并提 PR。更新后新开会话。不要手改受管块或规则文件，安装器会保护手改内容并中止更新。

从 v6 升级到 v7 时，运行 `./jstack update v7.0.0`。v7 移除了 `jstack stats`，停止写入模型规则，也不再使用自动合并名单和 matt 初始化默认值。请查看[职责边界与迁移说明](docs/scope.md)。从 v5 迁移前，先在旧版对每个用过的宿主运行 `./jstack uninstall --harness <名> --plugins flow,spec,pstack`，再安装新版。

## 维护索引与上游

[jstack.json](jstack.json) 的 `sources` 锁定来源、提交和收录路径。`workflow` 的每一行用 `when` 描述需求，`use` 列出一个上游 `SKILL.md`。修改后运行 `./jstack build` 生成索引和各宿主安装包，再运行 `./jstack check`。改安装或适配时再跑 `./jstack smoke`。

调整 `pick` 后先用 `./jstack upgrade <pstack|matt> <当前锁定提交>` 同步上游目录。升级到上游最新版本用 `./jstack upgrade [pstack|matt]`。每周一的 `upgrade.yml` 只开升级 PR，留给维护者审阅。

## 来源和许可证

- [pstack](https://github.com/cursor/plugins/tree/main/pstack)，Lauren Tan，MIT
- [matt](https://github.com/mattpocock/skills)，Matt Pocock，MIT
- jstack 索引、对照表与脚本，MIT
