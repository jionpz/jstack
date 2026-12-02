#!/usr/bin/env bash
# stage.sh 薄入口：阶段账本与门禁逻辑由同目录 run_ledger.py 实现（#144 Phase 2）。
# 完整用法与子命令清单见 commands.txt。
set -eu
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
commands_file="$here/commands.txt"
command -v python3 >/dev/null 2>&1 || {
	printf 'jstack: stage.sh 需要 Python 3.9 或更新版本\n' >&2
	exit 1
}
exec python3 -sEB "$here/run_ledger.py" --commands "$commands_file" "$@"
