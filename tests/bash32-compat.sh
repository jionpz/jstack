#!/usr/bin/env bash
# macOS 系统 /bin/bash (Bash 3.2) 兼容性回归：覆盖 jstack v7 入口、安装/更新/卸载 与 doctor。
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "${T}"' EXIT
export HOME="${T}/home"
export XDG_CONFIG_HOME="${HOME}/.config"
export XDG_CACHE_HOME="${T}/cache"
export JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
export CLAUDE_CONFIG_DIR="${HOME}/.claude"
export CODEX_HOME="${HOME}/.codex"
export PI_CODING_AGENT_DIR="${HOME}/.pi/agent"
export PI_AGENT_DIR="${PI_CODING_AGENT_DIR}"
export OMP_PLUGINS_DIR="${HOME}/.omp/plugins"
export CURSOR_HOME="${HOME}/.cursor"
export CURSOR_PLUGINS_DIR="${CURSOR_HOME}/plugins"
export OPENCODE_CONFIG_DIR="${XDG_CONFIG_HOME}/opencode"
export AGENTS_HOME="${HOME}/.agents"
export JSTACK_NO_PULL=1
mkdir -p "${HOME}" "${T}/bin"

cat >"${T}/bin/opencode" <<'SH'
#!/bin/sh
if [ "${1:-}" = "--version" ] || [ "${1:-}" = "-v" ]; then
  echo "2.6.7"
  exit 0
fi
if [ "${1:-}" = "debug" ] && [ "${2:-}" = "paths" ]; then
  echo "config     ${OPENCODE_CONFIG_DIR}"
  exit 0
fi
exit 0
SH
chmod +x "${T}/bin/opencode"
export PATH="${T}/bin:${PATH}"

"${ROOT}/jstack" --help >/dev/null
"${ROOT}/jstack" doctor | grep -q 'cursor.*未安装'
"${ROOT}/jstack" install --harness cursor >/dev/null
"${ROOT}/jstack" install --harness cursor | grep -q '无变化'
"${ROOT}/jstack" doctor --harness cursor | grep -q 'here.md 路径齐全'
"${ROOT}/jstack" install --harness opencode >/dev/null
"${ROOT}/jstack" install --harness agents >/dev/null
"${ROOT}/jstack" doctor --harness agents | grep -q 'here.md 路径齐全'
"${ROOT}/jstack" install --harness generic --dest "${T}/exported" >/dev/null
"${ROOT}/jstack" update >/dev/null
"${ROOT}/jstack" doctor >/dev/null
"${ROOT}/jstack" uninstall --harness cursor >/dev/null
"${ROOT}/jstack" uninstall --harness opencode >/dev/null
"${ROOT}/jstack" uninstall --harness agents >/dev/null
"${ROOT}/jstack" uninstall --harness generic >/dev/null
"${ROOT}/jstack" doctor --harness cursor | grep -q '未安装'
printf '✓ bash32-compat: jstack v7 CLI, doctor, update, and cursor/opencode/generic lifecycle pass on %s\n' "${BASH_VERSION:-bash}"
