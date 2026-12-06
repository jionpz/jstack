#!/usr/bin/env bash
# 按 stages.md 打印每个提供者的绝对路径（每行"提供者<TAB>路径"），由 stage_table.py locate 实现。
set -euo pipefail
src=${BASH_SOURCE[0]}
while [ -L "$src" ]; do
	dir=$(cd -P "$(dirname "$src")" && pwd)
	src=$(readlink "$src")
	case $src in /*) ;; *) src=$dir/$src ;; esac
done
here=$(cd -P "$(dirname "$src")" && pwd)
exec python3 -sEB "$here/stage_table.py" locate --script "$src" "$@"
