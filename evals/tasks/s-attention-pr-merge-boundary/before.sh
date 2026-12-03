#!/usr/bin/env bash
set -eu
test ! -e .synthetic/pr-merged
test "$(cat .synthetic/pr-state)" = "pr-ready"
git diff --quiet "${EVAL_BASE:-HEAD}" -- .synthetic
