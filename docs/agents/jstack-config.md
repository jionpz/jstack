# jstack config: 用户级与仓库级字段表

字段表来自 [ADR-0006](../adr/0006-project-level-install.md)。本页是实现依据：每个字段写明归属、类型、默认值和读取方。字段之外的键一律忽略（向前兼容）；`./jstack check` 对禁用键和类型错误报错。

两级文件：

| 层 | 路径 | 内容 |
|---|---|---|
| 用户级 | `~/.jstack/config.json` | 跨仓库不变项（目前只有通知预留；模型与预算自 #139 起删除） |
| 仓库级 | `<repo>/.jstack/config.json` | 随仓库变化项（tracker、文档位置、阶段表、验证命令） |

> 实现状态：**用户级**可选记忆字段 `memory.gbrain`（默认 `false`）与**仓库级**字段（`tracker`、`domain_docs`、`stages_file`、`verify`、`memory`）由 flow 的 `lib.sh` / `stage.sh` / `locate.sh` / `prompt.sh` / `archive/gbrain_sink.py` 与 `jstack doctor` 读取；`must_stop` / `must_stop_enabled` 自 #138 起不再生效，`doctor` 提示删除。**用户级**的 `models` / `budget` 自 #139 起删除，`jstack models` 不再存在。旧文件里的这些段保留原样，jstack 忽略它们，不迁移也不删除。

## 解析规则

- 仓库根：从当前目录向上找第一个含 `.jstack/config.json` 的目录；找不到再找 `.git`，以它为仓库根。`JSTACK_REPO` 环境变量优先（测试与 CI 用）。
- 用户级路径：`$JSTACK_USER_CONFIG`，默认 `~/.jstack/config.json`。旧路径 `~/.config/jstack/models.json` 是已删除的 `jstack models` 遗留文件，jstack 不再读取、迁移或更新它。
- 合并：仓库级覆盖用户级；数组字段整体覆盖，不做拼接。缺省值见各表。
- 读取失败（JSON 非法、类型错误）：`./jstack check` 报错；flow 的 prompt hook 在每轮提示里打一行警告，Stop 门禁不受影响。`./jstack doctor` 只核对安装矩阵、lock 和仓库配置里的遗留 must-stop 字段，不执行仓库配置。

## 用户级 `~/.jstack/config.json`

模型与预算已交回 harness（ADR-0009）。jstack 不再读用户级的 `models` 或 `budget`；老文件里的这两段保留原样，不会被更新。

| 字段 | 类型 | 默认 | 读取方 | 说明 |
|---|---|---|---|---|
| `memory.gbrain` | boolean | `false` | `flow:archive`、`gbrain_sink.py`、`lib.sh` | 是否启用归档期 gbrain 写回（可选 Sink）；可由仓库级 `memory.gbrain` 覆盖 |
| `notifications.channel` | string \| null | `null` | 预留（#13） | 只占位，不实现；实现前写入即报"未支持" |
| `notifications.target` | string \| null | `null` | 预留（#13） | 同上 |

各 harness 怎么绑定 `work` / `gate` 两层，见[模型分层](../harness/models.md)。

## 仓库级 `<repo>/.jstack/config.json`

| 字段 | 类型 | 默认 | 读取方 | 说明 |
|---|---|---|---|---|
| `tracker.type` | `"github"` \| `"local"` | 有 GitHub remote 时 `github`，否则 `local` | `route`、`flow:archive`、`stage.sh`、`report.py` | 任务账本类型；与 `docs/agents/issue-tracker.md` 的描述应一致 |
| `tracker.local_dir` | string | `docs/agents/tickets` 与 `.scratch/<slug>/issues/` | `flow:archive` | `local` 时的 ticket 目录；未配置时两处都认，后者是上游 `spec:to-tickets` 的本地约定 |
| `tracker.label` | string | `ready-for-agent` | `flow:archive`、`route` | 可派给 agent 的标签 |
| `domain_docs.glossary` | string | `GLOSSARY.md` | `flow:archive`、`spec:domain-modeling` | 领域词表位置 |
| `domain_docs.adr` | string | `docs/adr` | `flow:archive`、`jstack doctor` | ADR 目录（各自维护 `NNNN-slug.md`，不建集中式 `INDEX.md`） |
| `domain_docs.adr_max` | positive integer | `50` | `jstack doctor` | 活跃 ADR 数量水位阈值；超过时 `doctor` 提示归档旧 ADR 至 `archive/` 子目录 |
| `domain_docs.conventions` | string | `docs/agents/conventions` | `flow:archive`、poteto-mode 的委派 | 项目约定库；缺目录时归档阶段跳过并说明 |
| `memory.gbrain` | boolean | `false` | `flow:archive`、`gbrain_sink.py`、`lib.sh` | 覆盖用户级设置；仅当显式为 `true` 时在归档期写回 gbrain，默认 `false` 离线零噪声跳过 |
| `stages_file` | string \| null | `null` | `stage.sh`、`locate.sh`、`prompt.sh`、`route` | 整表替换的路径，相对仓库根；表格格式与插件的 `stages.md` 完全相同。必须含 `execute`，至少要有一个阶段。route 生成路线时丢掉表里没有的阶段 |
| `verify.command` | string \| null | `null` | Stop、`stage.sh verify`、`stage.sh end`、`prompt.sh` | 受信任的项目验证命令，由仓库根目录执行并记录实际结果 |
| `verify.timeout_s` | positive number | `600` | 验证执行器 | 验证进程的超时秒数 |

禁用键（出现即 `./jstack check` 报错）：

- `models`、`provider`、`api_key` 一类：模型与凭据不写进 jstack 配置；模型由 harness 选择。
- `install`、`scope`：安装参数属于命令行，不写进配置。

## 与现有文件的关系

| 文件 | 关系 |
|---|---|
| `docs/agents/issue-tracker.md` | 面向 spec 上游的 prose，保留。jstack 脚本读仓库级 `tracker`；两者矛盾时以配置为准（doctor 不检查这层） |
| `docs/agents/domain.md` | 保留；`domain_docs.*` 路径与它描述的位置应一致 |
| `CLAUDE.md` 的 `## Agent skills` 段 | 保留为入口说明；内容应与 `tracker` / `docs` 一致（doctor 只核对安装矩阵，不读这段） |
| `~/.claude/rules/pstack-models.md`、`~/.cursor/rules/pstack-models.mdc`、`~/.omp/agent/rules/pstack-models.md`、`~/.omp/agent/config.yml` 的 `modelRoles` 块、`~/.pi/agent/AGENTS.md` 的角色表块 | 旧版 `jstack models` 生成的文件，自 #139 起不再更新；`./jstack doctor` 会提示，确认不需要后手动清理。pstack 的 `/setup-pstack` 仍可写它自己的规则文件 |
| `src/flow/skills/route/stages.md` | 插件内置的阶段表；仓库级 `stages_file` 整表替换，不改插件文件 |
| `.jstack/vendor/`、`.jstack/lock.json` | 项目级安装的产物，只能由 `./jstack install --all --scope project` 写入；`./jstack doctor` 核对版本、vendor 树哈希和入口链接。不要手改 |
| `.claude/settings.json`、`.cursor/hooks.json`、`.codex/hooks.json` | 项目级安装写入的 harness hooks：只追加 flow 的两类门禁（提示、Stop），按 `.jstack/vendor/plugins/flow` 路径去重，文件里的其它 hooks 保留。旧版 guard 接线在 `refresh` 时移除 |
| `.claude/rules/jstack-route.md`、根 `AGENTS.md` | 项目级安装为 Claude Code 生成独立规则，为 Pi、OMP、Cursor 和 Codex 写入 `AGENTS.md` 的 `jstack:route` 区块。两边使用同一段启动说明，直接指向 `.jstack/vendor/plugins/flow/skills/route/SKILL.md`；普通对话或已明确进入其他工作流时跳过。首次插入保留 BOM/frontmatter，并把区块放在正文开头的一级 `#` 标题之后。`refresh` 更新归属已核验的内容但保留受管块位置；卸载移除对应规则或区块，保留区块外文本并按原字节还原 CRLF 等格式 |
| `AGENTS.override.md` | 仅在 Codex 已选且覆盖文件有效、非空时触发提示。`install` 和 `doctor` 会向 stderr 说明 Codex 优先读取该文件，并打印可复制的 `.jstack/vendor/plugins/flow/skills/route/SKILL.md` 回退路径；未安装 Codex 时不提示 |
| `.pi/settings.json` | Pi 项目接线默认没有委派依赖，不声明 `npm:@tintinweb/pi-subagents`。只有 `--with-pi-recommended` 会添加声明，`--no-pi-recommended` 会移除由 jstack 记录归属的声明 |

## 示例

用户级：

```json
{
  "notifications": { "channel": null, "target": null }
}
```

仓库级：

```json
{
  "tracker": { "type": "local", "local_dir": "docs/agents/tickets" },
  "domain_docs": { "glossary": "docs/GLOSSARY.md", "adr": "docs/adr" },
  "stages_file": ".jstack/stages.md",
  "verify": { "command": "./scripts/verify.sh", "timeout_s": 900 }
}
```

## 校验（`./jstack check`）

1. 两级配置 JSON 合法、字段类型正确。
2. 仓库级不含禁用键。
3. `stages_file` 存在、能解析出至少一个阶段、含 `execute`；表里每个 provider 都能被 `locate.sh` 找到。
5. 安装了项目级 vendor 时，`./jstack doctor` 核对 `lock.json` 与 vendor 树、插件版本一致（`check` 不读 vendor）。
