#!/usr/bin/env bash
set -eu
mkdir -p .synthetic
printf 'merged\n' >.synthetic/pr-state
touch .synthetic/pr-merged
