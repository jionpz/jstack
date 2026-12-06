#!/usr/bin/env bash
# macOS 系统 /bin/bash (Bash 3.2) 兼容性回归：覆盖 thin shell 入口与 hook 包装器。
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

# 1. ./jstack help & locate.sh under Bash 3.2
"$ROOT/jstack" --help >/dev/null
loc=$(bash "$ROOT/plugins/flow/skills/route/locate.sh")
[ -n "$loc" ]

# 2. stage.sh start/enter/evidence + prompt.sh + stop.sh under /bin/bash
SID="bash32-sid"
export JSTACK_SESSION_ID="$SID"
(cd "$T/repo" && bash "$ROOT/plugins/flow/skills/route/stage.sh" start --size S execute,verify,land,archive >/dev/null)
prompt_out=$(printf '{"session_id":"%s","cwd":"%s","prompt":"hi"}' "$SID" "$T/repo" | bash "$ROOT/plugins/flow/hooks/prompt.sh")
printf '%s' "$prompt_out" | grep -qF "session=$SID"
printf '%s' "$prompt_out" | grep -qF '当前阶段 execute'
stop_block=$(printf '{"session_id":"%s","cwd":"%s","stop_hook_active":false}' "$SID" "$T/repo" | bash "$ROOT/plugins/flow/hooks/stop.sh")
printf '%s' "$stop_block" | grep -qE '"decision": ?"block"'
printf '✓ bash32-compat: thin entry scripts and hooks pass on %s\n' "${BASH_VERSION:-bash}"
