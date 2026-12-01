# jstack config: 用户级与仓库级字段表

字段表来自 [ADR-0006](../adr/0006-project-level-install.md)。本页是实现依据：每个字段写明归属、类型、默认值和读取方。字段之外的键一律忽略（向前兼容）；`./jstack check` 对禁用键和类型错误报错。

两级文件：

| 层 | 路径 | 内容 |
|---|---|---|
| 用户级 | `~/.jstack/config.json` | 跨仓库不变项（目前只有通知预留；模型与预算自 #139 起删除） |
| 仓库级 | `<repo>/.jstack/config.json` | 随仓库变化项（tracker、文档位置、must-stop、阶段表、验证命令） |

> 实现状态：**仓库级**字段（`tracker`、`domain_docs`、`must_stop`、`stages_file`、`verify`）自 #23 起由 flow 的 `lib.sh` / `stage.sh` / `locate.sh` / `guard.sh` / `prompt.sh` 读取；**用户级**的 `models` / `budget` 自 #139 起删除，`jstack models` 不再存在。旧的 `~/.jstack/config.json` 里如果还留着这两段，jstack 忽略它们，不迁移也不删除。

## 解析规则

- 仓库根：从当前目录向上找第一个含 `.jstack/config.json` 的目录；找不到再找 `.git`，以它为仓库根。`JSTACK_REPO` 环境变量优先（测试与 CI 用）。
- 用户级路径：`$JSTACK_USER_CONFIG`，默认 `~/.jstack/config.json`。旧路径 `~/.config/jstack/models.json` 是已删除的 `jstack models` 遗留文件，jstack 不再读取、迁移或更新它。
- 合并：仓库级覆盖用户级；数组字段整体覆盖，不做拼接。缺省值见各表。
- 读取失败（JSON 非法、类型错误）：`./jstack check` 报错；flow hooks 在每轮提示里打一行醒目警告，guard 继续只按内置清单拦截。降级是显式的——用户每轮都能看到"仓库级 must-stop 追加项未生效"，修好后自动恢复。`./jstack doctor` 只核对安装矩阵与 lock，不读仓库级配置。

## 用户级 `~/.jstack/config.json`

模型与预算已交回 harness（ADR-0009）。jstack 不再读用户级的 `models` 或 `budget`；老文件里的这两段保留原样，不会被更新。

| 字段 | 类型 | 默认 | 读取方 | 说明 |
|---|---|---|---|---|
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
| `domain_docs.adr` | string | `docs/adr` | 同上 | ADR 目录 |
| `domain_docs.conventions` | string | `docs/agents/conventions` | `flow:archive`、poteto-mode 的委派 | 项目约定库；缺目录时归档阶段跳过并说明 |
| `must_stop_enabled` | boolean | `false` | 安装器、`route`、`prompt.sh`、`guard.sh` | 开启后应用内置清单和项目追加项。Claude Code、Cursor 和 Codex 修改此字段后运行项目级 `refresh` 更新接线 |
| `must_stop` | `{action, hook?, regex?, path_regex?, allow_path_regex?}[]` | `[]` | `route`、`prompt.sh`、`guard.sh` | `must_stop_enabled` 开启时追加的规则。`action` 是给人看的提示。`regex` 和 `path_regex` 分别匹配命令和编辑或补丁目标，使用 ERE。`allow_path_regex` 定义路径例外。`hook` 是日志中的稳定标识。无匹配字段的条目由 route 判断 |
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
| `src/flow/skills/route/stages.md`、`must-stop.md` | 插件内置的默认值；仓库级 `stages_file` 整表替换阶段表，`must_stop` 在读取时追加，都不改插件文件 |
| `.jstack/vendor/`、`.jstack/lock.json` | 项目级安装的产物，只能由 `./jstack install --all --scope project` 写入；`./jstack doctor` 核对版本、vendor 树哈希和入口链接。不要手改 |
| `.claude/settings.json`、`.cursor/hooks.json` | 项目级安装写入的 harness hooks：只追加 flow 的三类门禁（提示、guard、Stop），按 `.jstack/vendor/plugins/flow` 路径去重，文件里的其它 hooks 保留。guard 在 Claude/Codex 占 shell 与编辑工具两个 matcher，在 Cursor 占 `beforeShellExecution` 和 `preToolUse`；文件里其它 hooks 保留 |
| `.claude/rules/jstack-route.md`、根 `AGENTS.md` | 项目级安装为 Claude Code 生成独立规则，为 Pi、OMP、Cursor 和 Codex 写入 `AGENTS.md` 的 `jstack:route` 区块。`refresh` 只更新归属已核验的规则和区块。卸载移除对应规则或区块，保留区块外的文本。使用 `AGENTS.override.md` 的项目应在该覆盖文件里声明工作流 |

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
  "must_stop_enabled": true,
  "must_stop": [
    {
      "action": "运行 ./deploy.sh、kubectl apply 或 docker push",
      "hook": "deploy",
      "regex": "(^|[[:space:]/])(\\./deploy\\.sh|kubectl[[:space:]]+apply|docker[[:space:]]+push)([[:space:]]|$)"
    }
  ],
  "stages_file": ".jstack/stages.md",
  "verify": { "command": "./scripts/verify.sh", "timeout_s": 900 }
}
```

## 校验（`./jstack check`）

1. 两级配置 JSON 合法、字段类型正确。
2. 仓库级不含禁用键。
3. `stages_file` 存在、能解析出至少一个阶段、含 `execute`；表里每个 provider 都能被 `locate.sh` 找到。
4. `must_stop[]` 每条有非空 `action`；带 `regex` 的条目是合法 ERE（`grep -E` 能编译）。
5. 安装了项目级 vendor 时，`./jstack doctor` 核对 `lock.json` 与 vendor 树、插件版本一致（`check` 不读 vendor）。
