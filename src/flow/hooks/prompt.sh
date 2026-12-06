#!/usr/bin/env bash
# UserPromptSubmit / beforeSubmitPrompt 薄入口：单进程 hooks.py 处理五端协议，内部出错静默放行。
exec 2>/dev/null
here=$(cd "$(dirname "$0")" && pwd -P)
route=${CLAUDE_PLUGIN_ROOT:-$(cd "$here/.." && pwd -P)}/skills/route
command -v python3 >/dev/null 2>&1 || exit 0
exec python3 -sEB "$here/hooks.py" prompt --script "$0" --commands "$route/commands.txt"
