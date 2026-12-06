#!/usr/bin/env bash
# Stop / stop 薄入口：单进程 hooks.py 调 gate.py 核对门禁，内部出错静默放行。
exec 2>/dev/null
here=$(cd "$(dirname "$0")" && pwd -P)
command -v python3 >/dev/null 2>&1 || exit 0
exec python3 -sEB "$here/hooks.py" stop --script "$0"
