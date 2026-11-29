# JStack 发布、升级与回滚

本文说明正式版的发布边界，以及项目如何检查、升级和回滚 JStack。JStack 的工作流定义属于项目本身；上游 skill 和插件只是可替换的阶段提供者，见 [ADR-0002](adr/0002-flow-is-the-product.md)。安装以项目级为一等公民，安装锁和 `doctor` 用于核对项目实际接入的版本，见 [ADR-0006](adr/0006-project-level-install.md)。

## 正式发布

正式版由 GitHub Release 的 `vX.Y.Z` tag 标定。tag 指向的提交是该版本唯一的来源；消费者应从该官方 tag 获取内容，不要从浮动的 `main` 或未发布的 checkout 升级。

发布前，在主仓库的干净 `main` checkout 上运行：

```bash
./jstack release --check
```

该命令执行完整 `./jstack check --smoke`，作为发布前门禁。通过后再运行：

```bash
./jstack release --publish
```

发布命令会重新验证状态，并要求当前 checkout 对应 GitHub 上最新的 `main`，且对应 CI 已通过；检查不满足时不得发布。成功发布后，GitHub Release 使用 `vX.Y.Z` 命名。不要把预发布 checkout 或本地构建产物当作正式版本。

## 检查可用更新

在需要检查更新的项目中运行：

```bash
./jstack updates --repo /path/to/project
```

输出机器可读结果时加 `--json`：

```bash
./jstack updates --repo /path/to/project --json
```

`updates` 是项目层面的只读检查：报告该项目当前安装版本与正式发布版本的关系，不安装、不刷新项目接线，也不更改用户级插件。route 后续只消费本机已验证的更新缓存；它不自行查询远端，也不把尚未验证的远端数据作为升级依据。重新检查成功后，route 才能使用更新后的本地缓存结果。

检查使用安装源的本地 Git 历史。安装源缺少目标提交时，先更新 JStack checkout 再检查。GitHub 匿名请求受限时，检查会用本机已登录的 `gh` 重试。成功识别可升级版本后，24 小时内再次打开该项目时，已加载提示 hook 的会话可以提醒一次。检查状态与 `doctor` 的安装完整性检查相互独立。

## 升级项目

先检查目标项目并确认官方版本，再从该正式 tag 创建 checkout。以下以 `vX.Y.Z` 和项目路径为例：

```bash
git clone https://github.com/jionpz/jstack.git /path/to/jstack-vX.Y.Z
git -C /path/to/jstack-vX.Y.Z checkout --detach vX.Y.Z
```

在 tag checkout 中，使用现有项目安装命令升级目标仓库：

```bash
cd /path/to/jstack-vX.Y.Z
./jstack refresh --dry-run --repo /path/to/project
./jstack refresh --repo /path/to/project
./jstack doctor --repo /path/to/project
```

`refresh` 沿用目标项目 lock 中已有的 harness；`doctor` 检查项目安装版本、vendor、lock 与接线。确认 `doctor` 无错误后，再在目标项目中按其日常方式运行 route 和验证任务。升级改动属于目标项目，应由该项目自己的版本控制记录与审查。

如果项目还没有 JStack 项目级安装，先按 [ADR-0006](adr/0006-project-level-install.md) 使用该 tag 中的 `install --all --scope project`，然后运行 `doctor`。不要为升级另建安装器，也不要手改 vendor 或 lock。

## 回滚项目

项目级升级产生的仓库改动通过目标项目自己的 Git 历史回滚。先检查升级提交及其影响，再用 `git revert` 生成反向提交：

```bash
cd /path/to/project
git log --oneline
git revert <升级提交>
/path/to/jstack-vX.Y.Z/jstack doctor --repo /path/to/project
```

如果升级由多个提交组成，按目标项目审查后的顺序逐个 revert，并在回滚后运行 `doctor` 与项目验证。保留升级提交和反向提交的审计历史。已发布的 `vX.Y.Z` tag 不移动、不覆盖；需要修复时，在 `main` 上提交修正并发布新的版本。

用户级 marketplace 安装是独立渠道：Claude Code 用户仍可用 `claude plugin marketplace update jstack` 和 `claude plugin update pstack@jstack`、`spec@jstack`、`flow@jstack` 更新本机插件。`updates --repo` 只描述指定项目的版本状态，不代表用户级缓存已更新；项目级 `refresh` 也不替代这些 marketplace 更新命令。

## 升级与回滚演练

在专用临时 clone 中演练，不在主仓库、真实业务项目或正式发布渠道上操作。用本地模拟 tag 代表旧版和候选新版，不创建 GitHub Release，也不执行 `release --publish`：

1. 创建临时 JStack clone 和临时目标项目，基于模拟旧版运行项目级 `install`，记录 `doctor` 结果及目标项目初始 Git 状态。
2. 在临时 clone 中准备模拟候选版本并打本地 tag。运行 `updates --repo <临时目标项目>`，确认只检查项目状态；再运行 `--json`，确认输出可被脚本解析。此演练不要求模拟 tag 出现在 GitHub。
3. 从模拟候选 tag checkout，运行 `refresh --repo <临时目标项目>` 和 `doctor --repo <临时目标项目>`。确认 lock、vendor 和接线对应候选版本，并检查目标项目 diff。
4. 在临时目标项目中 `git revert` 本次升级产生的提交，重新运行 `doctor` 和项目验证，确认项目回到旧版本状态且历史中保留升级与反向提交。
5. 删除整个临时演练目录。演练不调用真实发布命令，不修改正式 tag，不更新用户级 marketplace 缓存。
