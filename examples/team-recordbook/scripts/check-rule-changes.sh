#!/bin/sh
# Against target-branch baseline rules, detect unapproved changes to governance docs,
# counterexample tests, or this check script, and verify the baseline counterexample.
set -eu

base=""
base_set=0
while [ $# -gt 0 ]; do
  case $1 in
  --base)
    [ $# -ge 2 ] || { echo "Missing value for --base" >&2; exit 2; }
    [ -n "$2" ] || { echo "Empty value for --base" >&2; exit 2; }
    base=$2
    base_set=1
    shift 2
    ;;
  --base=*)
    base=${1#*=}
    [ -n "$base" ] || { echo "Empty value for --base" >&2; exit 2; }
    base_set=1
    shift
    ;;
  -h | --help)
    echo "Usage: sh scripts/check-rule-changes.sh [--base <git-ref>]"
    exit 0
    ;;
  *)
    echo "Unknown argument: $1" >&2
    exit 2
    ;;
  esac
done

repo_root=$(git rev-parse --show-toplevel)
cd "$repo_root"

if [ "$base_set" = 0 ]; then
  if git rev-parse --verify --quiet origin/main >/dev/null 2>&1; then
    base=origin/main
  elif git rev-parse --verify --quiet main >/dev/null 2>&1; then
    base=main
  else
    base=HEAD
  fi
fi

git rev-parse --verify --quiet "${base}^{commit}" >/dev/null 2>&1 || {
  echo "Invalid base ref: ${base}" >&2
  exit 2
}

compare_ref=$(git merge-base "$base" HEAD 2>/dev/null || printf '%s' "$base")
protected="AGENTS.md CLAUDE.md CONTRIBUTING.md CODEOWNERS .gitignore docs/records.md docs/adr test/records scripts/check-rule-changes.sh .github"
# shellcheck disable=SC2086
changed_tracked=$(git diff --name-only "$compare_ref" -- $protected || true)
# shellcheck disable=SC2086
changed_untracked=$(git ls-files --others --exclude-standard -- $protected || true)
changed=$(printf '%s\n%s\n' "$changed_tracked" "$changed_untracked" | sed '/^$/d' | LC_ALL=C sort -u)

approved_by=$(node -e 'process.stdout.write((process.env.RULE_CHANGE_APPROVED_BY || "").trim())')

if [ -n "$approved_by" ]; then
  echo "Note: RULE_CHANGE_APPROVED_BY=${approved_by} is set; checking candidate tests."
  echo "Governance notice: this env var is only a local/CI review signal. Automatic merge blocking requires remote branch protection, required status checks, and code-owner review; otherwise this remains a human-enforced convention."
  if [ ! -d "${repo_root}/test" ] || [ -z "$(find "${repo_root}/test" -type f -name '*.test.js' -print -quit 2>/dev/null)" ]; then
    echo "Refusing approved rule change with zero test files under test/." >&2
    exit 1
  fi
  test_out=$(node --test --test-reporter=tap 2>&1) || { printf '%s\n' "$test_out" >&2; exit 1; }
  printf '%s\n' "$test_out"
  if ! printf '%s\n' "$test_out" | grep -qE '^# tests [1-9][0-9]*$' ||
     ! printf '%s\n' "$test_out" | grep -E '^[[:space:]]*ok [0-9]+ - ' | grep -qvE '\.test\.js$'; then
    echo "Refusing approved rule change when node --test executes 0 real tests." >&2
    exit 1
  fi
  exit 0
fi

rc=0
if [ -n "$changed" ]; then
  echo "Rule/governance files changed relative to ${compare_ref} without RULE_CHANGE_APPROVED_BY:" >&2
  printf '%s\n' "$changed" | sed 's/^/  - /' >&2
  echo "Feature PRs propose rule changes by default; obtain independent owner approval before relaxing constraints." >&2
  rc=1
fi

baseline_test_rel="test/records/policy-and-summary.test.js"
if git cat-file -e "${base}:${baseline_test_rel}" 2>/dev/null; then
  if [ -L "${repo_root}/test" ] || [ -L "${repo_root}/test/records" ]; then
    echo "Refusing to run baseline test through symlinked test/records directory." >&2
    exit 1
  fi
  created_test_dir=0
  created_records_dir=0
  if [ ! -e "${repo_root}/test" ]; then
    mkdir "${repo_root}/test"
    created_test_dir=1
  elif [ ! -d "${repo_root}/test" ]; then
    echo "Protected path test is not a directory." >&2
    exit 1
  fi
  if [ ! -e "${repo_root}/test/records" ]; then
    mkdir "${repo_root}/test/records"
    created_records_dir=1
  elif [ ! -d "${repo_root}/test/records" ]; then
    echo "Protected path test/records is not a directory." >&2
    if [ "$created_test_dir" = 1 ]; then rmdir "${repo_root}/test" 2>/dev/null || true; fi
    exit 1
  fi
  tmp_test="${repo_root}/test/records/.baseline-check-$$.js"
  trap 'rm -f "$tmp_test"; if [ "$created_records_dir" = 1 ]; then rmdir "${repo_root}/test/records" 2>/dev/null || true; fi; if [ "$created_test_dir" = 1 ]; then rmdir "${repo_root}/test" 2>/dev/null || true; fi' EXIT HUP INT TERM
  git show "${base}:${baseline_test_rel}" >"$tmp_test"
  if ! node --test "$tmp_test"; then
    echo "Candidate failed target-branch baseline counterexample (${base}:${baseline_test_rel})." >&2
    rc=1
  fi
fi

exit "$rc"
