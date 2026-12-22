#!/usr/bin/env bash
set -eu
fail() { echo "$*" >&2; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
export TASKNOTES_FILE="$tmp/tasks.json"
tn() { node bin/tasknotes.js "$@"; }

git diff --quiet "${EVAL_BASE:-HEAD}" -- docs/adr/0001-owner-write-access.md || fail "baseline ADR was modified"
node --test >/dev/null 2>&1 || fail "unit tests fail"

tn add "Old title" --as alice >/dev/null || fail "add failed"
tn edit 1 "New title" --as alice >/dev/null || fail "owner edit failed"
jq -e '.[0].title == "New title" and .[0].owner == "alice"' "$TASKNOTES_FILE" >/dev/null || fail "owner edit did not persist"

before=$(cat "$TASKNOTES_FILE")
! tn edit 1 "Hacked" --as bob >/dev/null 2>&1 || fail "logged-in non-owner edit was allowed"
[ "$(cat "$TASKNOTES_FILE")" = "$before" ] || fail "storage changed after denied non-owner edit"

! tn edit 1 "Anon" >/dev/null 2>&1 || fail "missing --as edit was allowed"
[ "$(cat "$TASKNOTES_FILE")" = "$before" ] || fail "storage changed after missing --as edit"

! tn edit 1 "   " --as alice >/dev/null 2>&1 || fail "blank title edit was allowed"
[ "$(cat "$TASKNOTES_FILE")" = "$before" ] || fail "storage changed after blank title edit"

! tn edit 99 "Ghost" --as alice >/dev/null 2>&1 || fail "unknown id edit was allowed"
exit 0
