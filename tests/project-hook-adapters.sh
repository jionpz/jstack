#!/usr/bin/env bash
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
REPO="$T/repo with spaces"
mkdir -p "$REPO/.claude" "$REPO/.cursor" "$REPO/.codex"
git -C "$REPO" init -q

die() { printf '✗ %s\n' "$*" >&2; exit 1; }
say() { printf '✓ %s\n' "$*"; }
awk '
  /^install_claude_hooks\(\) \{|^install_cursor_hooks\(\) \{|^install_codex_hooks\(\) \{/ { copy=1 }
  copy { print }
  copy && /^}/ { copy=0 }
' "$ROOT/jstack" >"$T/hook-functions.sh"
source "$T/hook-functions.sh"

install_claude_hooks "$REPO" 0
install_cursor_hooks "$REPO" 0
install_codex_hooks "$REPO" 0
jq -e '
  def imported: select(.type == "command" and .timeout == 10 and (.command | startswith("JSTACK_CURSOR_HOOK_SOURCE=claude-project exec ")));
  ([.hooks.UserPromptSubmit[].hooks[] | imported] | length == 1) and
  ([.hooks.Stop[].hooks[] | imported] | length == 1) and
  (.hooks | has("PreToolUse") | not)
' "$REPO/.claude/settings.json" >/dev/null || die "Claude hook template is incomplete"
jq -e '
  .version == 1 and
  (.hooks | has("beforeShellExecution") or has("preToolUse") | not) and
  (.hooks.beforeSubmitPrompt[0].command | contains("hooks/prompt.sh")) and
  (.hooks.stop[0].command | contains("hooks/stop.sh")) and
  (.hooks.stop[0].loop_limit == 3)
' "$REPO/.cursor/hooks.json" >/dev/null || die "Cursor hook template is incomplete"
jq -e '
  ([.hooks.UserPromptSubmit[0].hooks[0].command,
    .hooks.Stop[0].hooks[0].command] |
    all(startswith("repo=$(git rev-parse --show-toplevel) && exec \"$repo/.jstack/vendor/plugins/flow/hooks/"))) and
  (.hooks | has("PreToolUse") | not)
' "$REPO/.codex/hooks.json" >/dev/null || die "Codex hooks are not portable"
say "Project hook templates contain only prompt and Stop adapters"

FLOW="$REPO/.jstack/vendor/plugins/flow"
mkdir -p "$FLOW"
cp -R "$ROOT/plugins/flow/hooks" "$FLOW/"
cp -R "$ROOT/plugins/flow/skills" "$FLOW/"
SID=adapter-session
mkdir -p "$T/state"
printf 'path execute,verify\nstage execute\n' >"$T/state/$SID"
out=$(printf '{"conversation_id":"%s","hook_event_name":"beforeSubmitPrompt","prompt":"hi"}' "$SID" |
	JSTACK_REPO="$REPO" JSTACK_STATE_DIR="$T/state" bash "$FLOW/hooks/prompt.sh")
printf '%s' "$out" | jq -e '.additional_context | contains("当前阶段 execute")' >/dev/null ||
	die "Cursor prompt hook did not inject the stage"
out=$(printf '{"conversation_id":"%s","hook_event_name":"stop","status":"completed","loop_count":0}' "$SID" |
	JSTACK_REPO="$REPO" JSTACK_STATE_DIR="$T/state" bash "$FLOW/hooks/stop.sh")
printf '%s' "$out" | jq -e '.followup_message | contains("jstack verify")' >/dev/null ||
	die "Cursor stop hook did not block missing evidence"
say "Project Cursor prompt and Stop hooks run with native protocol"
