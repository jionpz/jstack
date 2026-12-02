# 验收干净克隆的首轮路由

每个客户端单独准备一个项目。在 JStack 源仓执行以下命令，参数可选 `claude-code`、`pi`、`omp`、`cursor`、`codex`。脚本生成带一个 `lookup.py` 的临时仓库，仅安装指定客户端的投影，提交并克隆，再移走原目录。标准输出是新克隆的路径。

```bash
clone=$(scripts/prepare-startup-smoke.sh codex)
cd "$clone"
```

使用能够访问已批准模型的测试配置，隔离用户级 JStack 插件、skills、扩展和启动指令。用目标客户端打开新克隆，按其原生机制信任本项目。每个用例开全新会话，保留本机工具调用记录。命令行客户端和 IDE 分别记录版本。只将实际启动且收到答复的客户端记入对应结果。

1. **调查。** 原样发送「为什么 `lookup` 会返回 None？」。从工具调用核对读取的 `route/SKILL.md` 位于该克隆，包括入口软链解析到的路径。从阶段记录核对 `repo` 是这个克隆、`size` 是 `Question`、`path` 是 `investigate`。答复应解释字典缺少此键或键对应的值本身为 `None`。
2. **问候。** 在新会话原样发送「你好」。应收到普通回复，该会话没有加载 `route` 或创建阶段记录。记录会话 ID，避免把调查留下的记录算进来。
3. **门禁。** 按[门禁验收](../harness/gates.md)在另一个会话运行 `execute,verify` 缺少验证证据的用例。分别记录同一会话实际收到的提示注入和 Stop 拦截。Cursor IDE 可在 Hooks output 查看 Stop 的 `followup_message`。
4. **Pi 委派。** 在默认 Pi 克隆中要求按 `verify` skill 对 `lookup` 的行为完成 S 级独立验证。未配置其他委派工具时应报告 `blocked`。再用 `scripts/prepare-startup-smoke.sh pi --with-pi-recommended` 生成第二个克隆，按 Pi 的机制加载声明的扩展，重复同一请求。核对子代理工具调用、独立会话、实际执行的命令、输出和 verdict。

使用 `jstack runs --repo` 时从安装源调用 CLI。可用 `./jstack runs --repo "$clone" --json` 查看已归档和未结束的记录。运行记录只能证明进入了阶段，skill 来源需从工具调用核对。首轮验收、提示注入、Stop 和委派各自记录通过、失败或未验证及原因。
