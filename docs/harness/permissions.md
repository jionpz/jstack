# 命令权限：harness 接线，资源侧兜底，workflow 自判

jstack 不再拦截 shell 命令或文件写入。`must-stop` 守卫与 `src/flow/hooks/guard.sh` 已删除（#138）；flow 的 hook 只剩阶段提示（`UserPromptSubmit` / `beforeSubmitPrompt`）和 Stop 证据检查。

这样分三层：

1. **harness 权限**：各客户端自己的 allow / ask / deny、沙箱和审批。
2. **资源侧权限**：OS、容器、云账号、仓库分支保护、凭据作用域。这是唯一能保证“没被批准就不会发生”的一层。
3. **workflow 判断**：route / execute / land 在自然语言里要求破坏性、不可逆、安全敏感或跨边界的动作先取得用户确认；这是给模型的规则，不是执行门的替代。

## 各 harness 的接线

| Harness | 配置点 | 说明 |
|---|---|---|
| Claude Code | `.claude/settings.json` 的 `permissions.allow` / `ask` / `deny` | `Bash(...)` 支持命令前缀匹配；`deny` 优先于 `ask`。项目级设置与用户级设置合并。 |
| Cursor | Cursor Settings → Agents → Command allowlist / denylist | 只对命令生效；编辑工具没有等价的 ask，需要 deny 时用 hooks 或沙箱。 |
| Codex | `approval_policy`、`sandbox_mode`，以及 `AGENTS.md` 的规则 | 非交互 `codex exec` 默认不做交互确认；需要硬限制时用只读沙箱或 `--sandbox`。 |
| Pi | 无内置权限层 | 非交互 `-p` 没有确认框；靠外层容器、工作目录权限和“不把高风险动作交给子代理”的规则。 |
| OMP | 无内置权限层 | 同 Pi；`--auto-approve` 会跳过所有确认。 |

示例（Claude Code，项目 `.claude/settings.json`）：

```json
{
  "permissions": {
    "ask": ["Bash(git push --force:*)", "Bash(gh pr merge:*)"],
    "deny": ["Bash(rm -rf /*)", "Read(./.env)", "Read(./secrets/**)"]
  }
}
```

示例（Codex，`~/.codex/config.toml`）：

```toml
approval_policy = "on-request"
sandbox_mode = "workspace-write"
```

规则要按项目写，不要把 jstack 的“高风险动作”清单复制成一套跨项目 hook。工作流层面的判断写在 route 的 High-risk actions 段；平台层面的拦截写进对应 harness 的配置，并随项目一起提交。

## 迁移

旧项目如果还留着：

- `.jstack/config.json` 的 `must_stop` / `must_stop_enabled`
- `.claude/settings.json`、`.cursor/hooks.json`、`.codex/hooks.json` 里指向 `guard.sh` 的条目

运行一次项目级 `./jstack install --all --scope project`（或 `./jstack refresh --repo <dir>`）会移除 jstack 写过的 guard 接线，保留用户自己的 hooks。`doctor` 会提示仓库配置里的 must-stop 字段，但不会替用户删。之后把真正的限制写进上面的 harness 权限配置和资源侧策略。
