#!/usr/bin/env bash
# macOS 系统 /bin/bash (Bash 3.2) 兼容性回归：覆盖 jstack v5 入口、双模 doctor 与个人 cursor 安装/卸载。
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
export HOME="$T/home" CURSOR_HOME="$T/home/.cursor" CURSOR_PLUGINS_DIR="$T/home/.cursor/plugins"
mkdir -p "$HOME" "$T/plain-repo" "$T/adopted-repo"

git -C "$T/plain-repo" init -q
git -C "$T/adopted-repo" init -q
printf '# guide\n' >"$T/adopted-repo/guide.md"
printf 'See [guide](guide.md)\n' >"$T/adopted-repo/AGENTS.md"

"$ROOT/jstack" --help >/dev/null
"$ROOT/jstack" doctor --repo "$T/plain-repo" | grep -q '未采用'
"$ROOT/jstack" doctor --repo "$T/adopted-repo" >/dev/null
printf 'See [missing](missing.md)\n' >>"$T/adopted-repo/AGENTS.md"
if "$ROOT/jstack" doctor --repo "$T/adopted-repo" >/dev/null 2>&1; then
	echo "expected broken link to fail" >&2
	exit 1
fi

"$ROOT/jstack" doctor --harness cursor | grep -q '没装'
"$ROOT/jstack" install --harness cursor >/dev/null
"$ROOT/jstack" install --harness cursor | grep -q '无变化'
"$ROOT/jstack" doctor --harness cursor | grep -q '已在宿主目录发现'
"$ROOT/jstack" uninstall --harness cursor --plugins flow >/dev/null
"$ROOT/jstack" doctor --harness cursor | grep -q '没装'
printf '✓ bash32-compat: jstack v5 CLI, dual doctor, and cursor lifecycle pass on %s\n' "${BASH_VERSION:-bash}"
