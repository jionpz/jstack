#!/usr/bin/env bash
# macOS 系统 /bin/bash (Bash 3.2) 兼容性回归：覆盖 jstack 主入口与轻量 verify/pre-push。
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
export HOME="$T/home" JSTACK_STATE_DIR="$T/state" JSTACK_USER_CONFIG="$T/missing-user.json"
mkdir -p "$HOME" "$T/repo/.jstack"

git -C "$T/repo" init -q
git -C "$T/repo" config user.name Tester
git -C "$T/repo" config user.email tester@example.com
printf 'init\n' >"$T/repo/README.md"
git -C "$T/repo" add README.md
git -C "$T/repo" commit -qm init

"$ROOT/jstack" --help >/dev/null
"$ROOT/jstack" verify --repo "$T/repo" -- true >/dev/null
"$ROOT/jstack" pre-push install --repo "$T/repo" >/dev/null
"$ROOT/jstack" pre-push status --repo "$T/repo" | grep -q '^installed'
"$ROOT/jstack" pre-push check --repo "$T/repo" </dev/null >/dev/null
"$ROOT/jstack" pre-push uninstall --repo "$T/repo" >/dev/null
"$ROOT/jstack" pre-push status --repo "$T/repo" | grep -q '^not installed'
printf '✓ bash32-compat: jstack CLI and pre-push pass on %s\n' "${BASH_VERSION:-bash}"
