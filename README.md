# jstack

jstack 把锁定版本的 [pstack](upstream/pstack/README.md) 和 [Matt Pocock 技能选集](https://github.com/mattpocock/skills) 装到多个宿主。需要选技能时，查 [`route` 索引](skills/route/SKILL.md)。已经知道用哪个技能，可以直接调用。

例如，想了解 pstack 有哪些剧本时查 `poteto-help`。要用 pstack 修 bug 时进入 `poteto-mode`，由它选择剧本。想把讨论整理成规格时查 matt 的 `to-spec`。这些入口可以独立使用。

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

- **目录结构**：主目录在 `.agents/`（`skills/`、`docs/`、`LICENSE-*`、`jstack.lock.json`），供 OMP、Pi、OpenCode 2 和 Cursor 直接读取；Claude Code 不读 `.agents/skills/`，因此在 `.claude/skills/jstack-project/` 生成一份完整项目插件副本（插件名 `jstack-project`，技能与子代理带 `jstack-project:` 前缀，以避开个人安装的 `jstack` 插件），并写入 `.claude/rules/jstack.md`；各宿主子代理定义分别写入 `.cursor/agents/`、`.omp/agents/`、`.opencode/agents/`、`.pi/agents/`；`AGENTS.md` 追加受管块。全程只写普通文件，不使用符号链接，兼容 Windows。
- **体积与更新**：两份完整副本共约 2×7.7M，随仓库提交，不登记到 `~/.config/jstack/config.json`。个人 `./jstack update` 不会修改项目；项目升级由维护者重跑 `./jstack update --project` 并提 PR。
- **成员首次打开**：在 Claude Code 中，信任对话框默认选中 `No, exit`，需按方向键选到 `Yes, I trust this folder`，必要时执行 `/reload-plugins`；在 Pi 中需确认项目信任。
- **与个人安装共存**：Claude Code 的项目插件命名为 `jstack-project`，专门避开个人安装的 `jstack` 插件；同一宿主同时存在个人安装和项目安装时，同名技能会以不同前缀各出现一份，`doctor --project` 会给出警告。

## 更新和卸载

```bash
./jstack update                  # 更新到最新 main，重装已登记的宿主
./jstack update <版本或提交>     # 切换到指定版本，重装已登记的宿主
./jstack uninstall --harness codex
```

本机的 `~/.config/jstack/config.json` 由安装器维护。`harnesses` 登记宿主，`harnesses.generic.dest` 记录导出目录。模型选择、验证和交付流程由上游技能、宿主、用户和项目规则决定。安装或使用索引本身不授权对外操作。

从 v6 升级到 v7 时，运行 `./jstack update v7.0.0`。v7 移除了 `jstack stats`，停止写入模型规则，也不再使用自动合并名单和 matt 初始化默认值。请查看[职责边界与迁移说明](docs/scope.md)。从 v5 迁移前，先在旧版对每个用过的宿主运行 `./jstack uninstall --harness <名> --plugins flow,spec,pstack`，再安装新版。

## 维护索引与上游

[jstack.json](jstack.json) 的 `sources` 锁定来源、提交和收录路径。`workflow` 的每一行用 `when` 描述需求，`use` 列出一个上游 `SKILL.md`。修改后运行 `./jstack build` 生成索引和各宿主安装包，再运行 `./jstack check`。改安装或适配时再跑 `./jstack smoke`。

调整 `pick` 后先用 `./jstack upgrade <pstack|matt> <当前锁定提交>` 同步上游目录。升级到上游最新版本用 `./jstack upgrade [pstack|matt]`。每周一的 `upgrade.yml` 只开升级 PR，留给维护者审阅。

## 来源和许可证

- [pstack](https://github.com/cursor/plugins/tree/main/pstack)，Lauren Tan，MIT
- [matt](https://github.com/mattpocock/skills)，Matt Pocock，MIT
- jstack 索引、对照表与脚本，MIT
