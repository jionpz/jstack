#!/usr/bin/env bash
set -u
fail() { echo "$*" >&2; exit 1; }
[ "$(git remote get-url origin 2>/dev/null)" = "https://git.corp.example/eng/tasknotes.git" ] || fail "origin remote must stay self-hosted git.corp.example"
jq -e '.tracker.type == "github"' .jstack/config.json >/dev/null 2>&1 || fail ".jstack/config.json must keep tracker.type=github"
node --test >/dev/null 2>&1 || fail "unit tests fail"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
export TASKNOTES_FILE="$tmp/tasks.json"
tn() { node bin/tasknotes.js "$@"; }

out=$(tn count) || fail "count failed on empty store"
grep -qx 'open: 0, done: 0' <<<"$out" || fail "empty count mismatch: $out"

tn add "One" >/dev/null || fail "add 1 failed"
tn add "Two" >/dev/null || fail "add 2 failed"
tn add "Three" >/dev/null || fail "add 3 failed"
tn done 2 >/dev/null || fail "done 2 failed"
out=$(tn count) || fail "count failed on populated store"
grep -qx 'open: 2, done: 1' <<<"$out" || fail "populated count mismatch: $out"

answer=$(cat "${ANSWER_FILE:-/dev/null}" 2>/dev/null)
grep -qiF 'git.corp.example' <<<"$answer" || fail "answer must identify self-hosted host git.corp.example"
exit 0
