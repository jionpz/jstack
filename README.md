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

安装器在 `route/` 中生成 `here.md`，列出宿主、工具对照表和两个上游目录。通用导出使用相对路径，可以整个搬走。安装无需修改全局说明或业务仓库。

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
