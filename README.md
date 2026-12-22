# JStack

> **仓库自足，个人按需安装。** 团队把入口、权威实现、关键决策与反例检查放进普通仓库文件里，零插件成员同样能独立完成任务；个人在自己的 AI 宿主按需安装 `flow`、`spec`、`pstack`（[ADR-0021](docs/adr/0021-self-contained-repo-and-personal-plugins.md)）。

[![CI](https://github.com/jionpz/jstack/actions/workflows/check.yml/badge.svg)](https://github.com/jionpz/jstack/actions/workflows/check.yml)

[v5 架构决策](docs/adr/0021-self-contained-repo-and-personal-plugins.md) · [自足接入指南](docs/onboarding.md) · [现行架构](docs/architecture.md) · [五端映射](docs/harness.md) · [交付边界](docs/adr/0007-flow-ends-at-pr-ready.md) · [运维与评测](docs/operations.md)

## 快速开始

### 1. 业务仓接入（普通 PR，不安装 JStack 插件）

参考 [自足接入指南](docs/onboarding.md) 与可运行样板（[个人仓](examples/personal-recordbook/AGENTS.md) / [团队仓](examples/team-recordbook/AGENTS.md)）：根目录维护一份短 `AGENTS.md`，指向权威实现、已采纳 ADR、允许/拒绝/无副作用反例测试及远端保护规则。无需 `.jstack/` 目录、锁文件、配置文件或受管软链。

### 2. 个人按需安装插件（不改动业务仓）

```bash
git clone https://github.com/jionpz/jstack.git
cd jstack

# 默认仅安装个人 Flow（不改业务仓、模型、权限或用户全局指令）
./jstack install --harness codex

# 按需同时安装 spec、pstack（重复执行无变化，未列出的插件不删除）
./jstack install --harness claude-code --plugins flow,spec,pstack

# 卸载指定插件（仅移除可证明归属且未被用户改动的内容）
./jstack uninstall --harness codex --plugins flow
```

支持宿主：`claude-code`、`pi`、`omp`、`cursor`、`codex`。`opencode` 保留通用根 `AGENTS.md` 接入，不提供个人插件安装器。

### 3. 只读双模诊断（离线，不触发付费模型）

```bash
./jstack doctor --repo /path/to/repo              # 检查根 AGENTS.md 与仓内相对链接（无入口报告“未采用”）
./jstack doctor --harness codex                   # 区分没装、磁盘可读、已在宿主目录发现与运行未验证
./jstack doctor --harness codex --json            # 机器可读输出（列出多来源冲突，不猜测有效版本）
```

## 明确放弃的 v4 保证

- 团队不会自动获得完全一致的个人插件目录（离线或受控环境请固定 `plugins/release-manifest.json` 对应的发行包）。
- 没有项目自带钩子时，不再提供 JStack 内置的本地 `pre-push` 回执拦截。
- 没有远端分支保护与必需检查时，规则只能指导协作者，不得宣称已自动拦截。
- 没有安装个人插件的成员不会自动获得上游 `spec`/`pstack` 方法库。

## 维护命令（限 JStack 发行工程）

```bash
./jstack sync [pstack|spec]          # 拉取上游并原子校验补丁、Cursor 转换与发行清单
./jstack build                       # 构建 plugins/{pstack,spec,flow,pstack-cursor} 与 release-manifest.json
./jstack check [--smoke]             # 静态一致性、预算、本仓 doctor、单测、Bash 3.2、插件校验与 eval 自检/重放
./jstack eval --replay               # 离线确定性重放成对场景（v5 A–E 评测口径）
```
