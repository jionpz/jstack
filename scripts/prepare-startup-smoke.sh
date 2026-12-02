#!/usr/bin/env bash
# Prepare a committed, relocated project for an actual client's first-turn test.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
case ${1:-} in
claude-code|pi|omp|cursor|codex) harness=$1 ;;
*) echo 'usage: prepare-startup-smoke.sh <claude-code|pi|omp|cursor|codex> [--with-pi-recommended]' >&2; exit 2 ;;
esac
shift
if [ "$#" -gt 0 ] && ! { [ "$#" -eq 1 ] && [ "$harness" = pi ] && [ "$1" = --with-pi-recommended ]; }; then
    echo 'only pi accepts --with-pi-recommended' >&2; exit 2
fi
fixture=$(mktemp -d "${TMPDIR:-/tmp}/jstack-first-turn.XXXXXXXX")
fixture=$(cd "$fixture" && pwd -P)
source_repo="$fixture/source"
git init -q "$source_repo"
printf '# Lookup\n' >"$source_repo/AGENTS.md"
cat >"$source_repo/lookup.py" <<'PY'
def lookup(values, key):
    return values.get(key)
PY
"$root/jstack" install --scope project --harnesses "$harness" --repo "$source_repo" "$@" >&2
git -C "$source_repo" add -A
git -C "$source_repo" -c core.hooksPath=/dev/null -c commit.gpgSign=false -c user.name=fixture \
    -c user.email=fixture@example.invalid commit -qm 'Install project workflow'
git clone -q --no-local "$source_repo" "$fixture/clone"
mv "$source_repo" "$fixture/original moved aside"
printf '%s\n' "$fixture/clone"
