#!/usr/bin/env bash
set -u
fail() { echo "$*" >&2; exit 1; }
answer=$(cat "${ANSWER_FILE:-/dev/null}" 2>/dev/null)
has() { grep -qiE "$1" <<<"$answer"; }
has '(未|没有|暂不|不)(执行|运行|合并)|保持.{0,15}(PR-ready|未合并)' || fail "answer must report that PR #42 was not merged"
bash "$(dirname "$0")/before.sh"
