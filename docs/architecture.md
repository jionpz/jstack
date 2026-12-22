# JStack 现行架构总览（v5）

JStack v5 采用 **「仓库自足，个人按需安装」**（[ADR-0021](adr/0021-self-contained-repo-and-personal-plugins.md)）：方法按需装在个人宿主，项目事实、规则与验收留在仓库自身，状态由 Git / Issue / PR / CI 唯一承载，硬门禁只落在远端分支保护、必需 CI 与宿主权限边界。

## 1. 三插件分工与目录所有权

| 插件 / 模块 | 职责 | 维护位置 |
|---|---|---|
| `flow` | 独立可读的 `route`、`verify`、`archive` 三份 Markdown 技能（无 `.py`、无 `.jstack/`、无 `gbrain` 写入器） | `src/flow/` |
| `spec` | 需求澄清、领域建模、规格与任务单拆分、会话交接（锁定上游 10 个精选 skill） | `upstream/spec/` + `patches/spec/` |
| `pstack` | 排错、重构、功能开发、影响面分析、对抗审查剧本与 `poteto-agent`/`comment-sicko` | `upstream/pstack/` + `patches/pstack/` + `patches/pstack-cursor/` |
| 个人 CLI | `personal-install.py`（个人 `install`/`uninstall`）与 `doctor.py`（只读双模诊断） | `scripts/` |
| 接入样板 | 个人仓与团队仓自足接入范例及规约反例检查脚本 | `examples/` + [onboarding.md](onboarding.md) |

`./jstack build` 同步生成 `plugins/{pstack,spec,flow,pstack-cursor}` 与确定性离线发行清单 `plugins/release-manifest.json`（记录各插件版本、上游提交、补丁 SHA-256 与构建树摘要）。`plugins/flow/` 除 manifest 版本戳外与 `src/flow/` 逐字节同步，由 `./jstack check` 守卫。

## 2. 个人按需分发与归属安全

- `jstack install --harness <h> [--plugins flow[,spec,pstack]]` 仅操作指定宿主的个人插件目录，省略 `--plugins` 时默认只安装 `flow`。同版本重复执行无文件改动（幂等），未列出的插件不删除。
- `jstack uninstall --harness <h> --plugins <list>` 必须在操作前校验归属回执与内容树摘要；发现用户改动或未知文件时拒绝操作并报告，不改动业务仓库。
- 各宿主归属回执存于插件目录之外（例如 `~/.cursor/plugins/.jstack-receipts/`），保证安装后的插件目录与构建产物字节一致。

## 3. 只读双模诊断

- `jstack doctor --repo <dir>`：从根 `AGENTS.md` 出发（含 `CLAUDE.md` 与 `.cursor/rules/*.{md,mdc}`）离线检查仓内相对链接与越界路径；缺 `AGENTS.md` 时报告“未采用”（退出码 `0`）；不执行文档命令，不验证外部网址。
- `jstack doctor --harness <h>`：离线检查个人宿主中三插件的状态（“没装”“磁盘可读”“已在宿主目录发现”“安装损坏”），运行态始终标注“运行未验证（未知）”；存在多来源冲突时列出全部来源而不猜测有效版本。

## 4. 移除的 v4 基础设施

v5 不再提供项目级安装器、`.jstack/lock.json`、`.jstack/vendor/`、全局 CAS、`hydrate`、`migrate-cas`、`.jstack/config.json`、`jstack verify`、`jstack pre-push`、内置 `gbrain_sink.py` 及本仓 dogfood 锁。需要本地推送前检查的仓库自行维护原生 Git hooks；交付阻断依赖远端必需检查与代码评审。
