<!-- BEGIN jstack:route -->

## JStack workflow

For code changes, reviews, debugging, or questions about this repository, load its `route` skill first (or read `.jstack/vendor/plugins/flow/skills/route/SKILL.md`). If `.jstack/vendor/` is missing, run `jstack hydrate`; without `jstack`, reproduce/inspect tests, make the minimal change, verify checks, and stop at PR-ready.

Skip routing for ordinary conversation or an explicit other workflow entry.

<!-- END jstack:route -->

# jstack 维护规则

jstack 是用户长期维护的整条 AI 开发工作流。flow 定义工作流的阶段和门禁，上游 skill 只是当前绑定在某个阶段上的提供者，可以被改写或替换（ADR-0002）。模型分两层（ADR-0003），人工介入按风险自判（ADR-0004），任务只记在 tracker（ADR-0005），安装以项目级为一等公民、配置分用户级和仓库级（ADR-0006）。改动工作流前先读这几份 ADR。Claude Code 是主力 harness，同时支持 Pi、OMP、Codex、Cursor。

当前以插件 marketplace 的形式发布三个插件：

- `pstack`：原版 pstack（Lauren Tan）的 Claude Code 版，源码 vendor 自 cursor/plugins 的 `harness/pstack/claude-code`。Cursor 版由 `./jstack build` 从这棵树转换生成，规则在 `patches/pstack-cursor/`。
- `spec`：Matt Pocock skills 里负责需求澄清和任务拆解的几个，vendor 自 mattpocock/skills。产出交给 execute 阶段的提供者（默认 `flow:execute`，多 ticket 或多天工作时是 `pstack:poteto-mode`）。
- `flow`：jstack 自己写的衔接层，有 `route`、`execute`、`verify`、`review`、`land` 和 `archive` 六个 skill：`route` 按 `src/flow/skills/route/stages.md` 的阶段表驱动任务走完全部阶段，把每个阶段交给表里的提供者；`execute` 是 execute 阶段的默认提供者（精简执行入口，不派子代理），`pstack:poteto-mode` 保留为多 ticket / 多天工作的替代提供者；`verify` 是 verify 阶段的默认提供者（新上下文验证），`review` 是 review 阶段的默认提供者（主会话内重读 diff、修掉或驳回发现），`land` 负责推送、PR 和停在 PR-ready，`pstack:interrogate` / `pstack:swarm` 只在设计有争议、碰必须停清单或用户要求时运行；`archive` 收尾。没有上游，源码在 `src/flow/`，直接改源码再 `./jstack build`。

- `upstream/<插件>/` 是上游原样副本，只能由 `./jstack sync <插件>` 写入。`pstack`（Claude Code 版）是整棵树；spec 只取 `jstack` 脚本里 `PICK` 列出的文件和目录。Cursor 版 pstack 没有独立上游。
- `plugins/<插件>/` 是构建产物，只能由 `./jstack build` 写入。`plugins/pstack-cursor/` 是 `plugins/pstack` 的 Cursor 转换产物，不进 Claude marketplace；转换规则和替换文件在 `patches/pstack-cursor/`，`check` 会核对每条规则都命中差异、转换只改动规则覆盖的文件。`./jstack install-cursor` 把 pstack、spec、flow 三个产物整棵复制到 Cursor 的本地插件目录。Cursor 的本地插件加载器拒绝指向 `~/.cursor/plugins/local` 之外的符号链接，所以这里只复制。
- `./jstack install --all --scope project` 生成 vendor、lock 和各 harness 的原生入口。项目级默认使用 `--entry-mode minimal`（仅链接 `route`，ADR-0011；`--entry-mode full` 挂载全部 9 个入口）与 `--vendor-mode cas`（默认仅提交 `.jstack/lock.json` 与入口配置，从 `~/.cache/jstack/cas/` 以 `0444`/`0555` 硬链或拷贝只读水合至 `.jstack/vendor/`，通过 `<git-common-dir>/info/exclude` 兼容 worktree 且不污染 `.gitignore`；冷克隆运行 `jstack hydrate`，离线仓可传 `--vendor-mode committed`，旧仓可用 `jstack migrate-cas` 迁移，ADR-0012）。`doctor` 核对版本、CAS 完整性、只读权限、`info/exclude`、vendor 树哈希、`entry_mode` 及入口所有权，`uninstall --scope project` 按 lock 清退全量或指定 harness 的接线。不要手改 vendor 或 lock。Pi / OMP 的项目门禁入口分别放在 `.pi/extensions/`、`.omp/extensions/`，相对转出 vendor 中的扩展。项目 agents 放在 `.agents/agents/`（Pi）、`.omp/agents/`、`.cursor/agents/`（取 Cursor 转换产物）。这些路径都记入 lock。`install` 和 `doctor` 用 Git 忽略规则核对产物能否随仓库提交。完整 9 个入口 skill 清单写在 `jstack` 的 `entry_skills()`（flow 的 route/archive、pstack 的 poteto-mode、spec 的五个入口 + setup），改清单要同步 README 和 ADR-0006。
- flow 的门禁有两份配置：`src/flow/hooks/hooks.json`（Claude Code 格式）和 `src/flow/hooks/hooks.cursor.json`（Cursor 原生事件，`.cursor-plugin/plugin.json` 的 `hooks` 指向它）。两边只注册阶段提示和 Stop 检查：Cursor 的 `stop` 用 `followup_message`，`beforeSubmitPrompt` 用 `additional_context`。命令权限由 harness 自己的权限设置负责（ADR-0010）。改 hook 时 `tests/flow-hooks.sh` 会喂两种协议的输入。
- Pi 和 OMP 的门禁扩展在 `src/flow/extensions/`：`common.ts` 只做协议翻译和调用 hook，判定逻辑仍然只在 `hooks/*.sh`；`pi.ts` 接 Pi 的 `before_agent_start` / `agent_before_settle`，`omp.ts` 接 `session_start` / `before_agent_start` / `session_stop`。`./jstack build` 把它们复制到 `plugins/flow/extensions/`。根 `package.json` 的 `pi.extensions` 指向 Pi 扩展；`./jstack install`（用户级）在 `~/.omp/agent/extensions/jstack-flow-gates.ts` 写 OMP 入口，转出插件里的 `omp.ts`。改扩展后跑 `./jstack smoke pi` / `./jstack smoke omp`；能力矩阵和降级写在 `docs/harness/gates.md`。
- spec 和 flow 同时带 `.claude-plugin/plugin.json`（Claude Code）和 `.cursor-plugin/plugin.json`（Cursor）。两个 manifest 的 `name` 必须等于插件名，`version` 由 `build` 同步重写；`jstack check` 会核对。spec 的 Cursor manifest 由 `patches/spec/0003-cursor-manifest.patch` 新建，flow 的直接放在 `src/flow/.cursor-plugin/`。
- 要修改某个插件，就在 `patches/<插件>/` 下加补丁，格式见 README 的"维护"一节。不要直接改上面两个目录。`patches/pstack-cursor/` 不是 git 补丁目录：`rules.tsv` 是 Claude→Cursor 的转换表，其余是替换文件；改 pstack 的 skill 正文只改上游树或 `patches/pstack/`，不要为 Cursor 复制第二份。`check` 会核对规则命中和覆盖范围。
- 补丁只修上游管不到、或不能原样收的部分：
  - pstack：脚本、frontmatter（两者都不经过模型），以及 adapter 本身写错的地方。能靠 `docs/harness/agents.md` 在运行时映射的 Cursor 名称，不要打补丁。`docs/harness/agents.md` 是唯一 adapter，`docs/harness/claude-code.md` 只保留指向它的兼容指针。Cursor 差异不要重复维护：能用 `patches/pstack-cursor/rules.tsv` 转换的就写规则，不要在两棵树里各改一遍。
  - spec：manifest，以及 harness 没有 `Skill` 工具时按名字加载 skill 的 fallback 说明。上游的 `plugin.json` 叫 `mattpocock-skills` 并列全 27 个 skill，不能原样收；由 `patches/spec/0001` 新建一个只列 10 个 skill 的清单。fallback 只补调用方式，不改 skill 的业务内容。
- spec 只收需求澄清和任务拆解。不要收 `implement`、`implement-spec`、`ask-matt` 这类实现编排，它们会和 `poteto-mode` 抢主编排。增删 skill 时，`jstack` 的 `PICK` 和 `patches/spec/0001` 的 `skills` 清单要一起改；漏掉被调用的 skill 时 `./jstack check` 会报。
- 提交前必须让 `./jstack check` 全部通过。改了 adapter、安装方式、manifest 或 Pi package 时，再跑 `./jstack check --smoke`（或 `./jstack smoke all`）：它会启动本机已装的 Pi、OMP、Cursor 做 headless 验收，没装的 harness 自动跳过。smoke 会消耗 token，不是每次提交的硬性门禁，但发布前必须跑过。
- `./jstack check` 验证 `evals/tasks` 在初始状态失败、应用参考解后通过。发现评测问题时，单独开 GitHub issue 并附复现步骤。
- 模型由 harness 和用户决定，jstack 不写用户级模型配置：`jstack models` 已删除，ADR-0003 的 `work` / `gate` 两层语义保留，各 harness 的绑定点写在 `docs/harness/models.md`（ADR-0009）。不要在任何 skill 或规则文件里写死具体模型；`flow:verify` 缺独立模型映射不算 blocked，报告里写明实际使用的模型。
- 根目录 `package.json` 是 Pi package manifest，`pi.skills` 必须覆盖 `plugins/pstack/skills`、`plugins/spec/skills`、`plugins/flow/skills`，`pi.extensions` 必须指向 `./plugins/flow/extensions/pi.ts`；`./jstack check` 会核对。
- 同步上游后，用 `git diff -- upstream/` 看上游改了什么。如果上游已经修好某个补丁对应的问题，就删掉那个补丁。
- route 的阶段和每个阶段的提供者只写在 `src/flow/skills/route/stages.md`，`locate.sh` 从那张表读提供者，不写死 skill 名；`./jstack build` 还会调用 `scripts/compile-protocols.py` 从三插件 SSOT 与阶段表编译出 `plugins/flow/protocols/{investigate,patch,feature,refactor,epic}.md` 五份单跳快路径协议（每份 ≤ 900 Tokens，严禁二次跳转），`Question`/`XS` 可单跳直通、`S`/`M`/`L` 继续强制独立 `flow:verify`，同时保留 `stages.md` 与 `tool-policy.json` 兼容 Keel `managed-export`（ADR-0011）。上游改了 skill 名，或要换掉某个阶段的提供者，只改表里那一格；只有安装目录布局变了才改 locate.sh。`./jstack check` 会在 7 种安装布局下核对表里每个提供者都找得到。
- 插件名必须保持 `pstack`、`spec`、`flow`：Claude Code 的 skill 以插件名为命令前缀（`/pstack:<name>`、`/spec:<name>`），adapter 还把 agent 映射成 `pstack:poteto-agent`；Pi/OMP 用 `/skill:<name>`，Cursor 用 `/<name>`。改名会让这些引用全部失效。`pstack-cursor` 只是构建目录的 key，`plugins/pstack` 和 `plugins/pstack-cursor` 两个产物的 manifest 名字都必须是 `pstack`。
