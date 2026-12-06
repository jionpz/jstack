#!/usr/bin/env bash
# flow 插件阶段门禁的测试：对构建产物 plugins/flow 运行 stage.sh 和三个 hook，喂 JSON、断言输出和状态文件。
# 每项打印一行 ✓ 或 ✗，有 ✗ 时 exit 1。./jstack check 用 /bin/bash 跑它，顺带确认兼容 macOS 的 bash 3.2：
# 脚本都用当前解释器 $BASH 运行，而不是各自的 shebang。
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
unset JSTACK_SESSION_ID PI_SESSION_ID CLAUDE_CODE_SESSION_ID CURSOR_CONVERSATION_ID CODEX_SESSION_ID JSTACK_NO_JQ JSTACK_STAGES_FILE JSTACK_REPO JSTACK_USER_CONFIG
export CLAUDE_PLUGIN_ROOT="$ROOT/plugins/flow" JSTACK_STATE_DIR="$T/state" JSTACK_USER_CONFIG="$T/no-user-config.json"
SID=test-session-0001
ST="$CLAUDE_PLUGIN_ROOT/skills/route/stage.sh"
H="$CLAUDE_PLUGIN_ROOT/hooks"
STATE="$JSTACK_STATE_DIR/$SID"
fails=0

t() {
	local name=$1
	shift
	if "$@" >/dev/null 2>&1; then echo "✓ $name"; else echo "✗ $name"; fails=$((fails + 1)); fi
}
state_body() {
	python3 -I - "$STATE" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
print("path " + ",".join(d.get("path") or []))
print("stage " + str(d.get("stage") or ""))
for q in d.get("ask") or []: print("ask " + q)
for p in d.get("prior") or []:
    for e in p.get("evidence") or []: print(f"prior evidence {e['stage']} {e['text']}")
for e in d.get("evidence") or []: print(f"evidence {e['stage']} {e['text']}")
for df in d.get("defaults") or []: print("default " + df)
PY
}
state_set_commit() {
	python3 -I - "$1" "$2" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
d = json.loads(p.read_text(encoding="utf-8"))
d.setdefault("land", {})["commit"] = sys.argv[2]
p.write_text(json.dumps(d, ensure_ascii=False) + "\n", encoding="utf-8")
PY
}
state_json_check() {
	python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1], encoding="utf-8")); sys.exit(0 if eval(sys.argv[2], {"d": d}) else 1)' "$1" "$2"
}
state_is() { [ "$(state_body)" = "$(printf '%s\n' "$@")" ]; }
stage() { CLAUDE_CODE_SESSION_ID=$SID "$BASH" "$ST" "$@"; }
hook() {
	local name=$1 payload=$2
	shift 2
	printf '%s' "$payload" | "$BASH" "$H/$name.sh" "$@"
}
silent() { [ -z "$("$@")" ]; }
not() { ! "$@"; }
prints() { [ "$("${@:2}")" = "$1" ]; }
valid_json() {
	if command -v jq >/dev/null; then printf '%s' "$1" | jq -e . >/dev/null; else printf '%s' "$1" | grep -q '^{.*}$'; fi
}
blocks() {
	local out
	out=$(hook stop "$1")
	valid_json "$out" && printf '%s' "$out" | grep -qF '"decision":"block"' &&
		printf '%s' "$out" | grep -qF 'jstack verify' && printf '%s' "$out" | grep -qF "$ST"
}
gate_says() {
	hook stop "$(stop_in)" | grep -qF -- "$1"
}
json_str() {
	local value=$1
	value=${value//\\/\\\\}
	value=${value//\"/\\\"}
	value=${value//$'\n'/\\n}
	value=${value//$'\r'/\\r}
	value=${value//$'\t'/\\t}
	printf '%s' "$value"
}
stop_in() { printf '{"session_id":"%s","hook_event_name":"Stop","stop_hook_active":%s,"last_assistant_message":"%s"}' "${2:-$SID}" "${1:-false}" "${3:-完成了。}"; }
prompt_in() { printf '{"session_id":"%s","hook_event_name":"UserPromptSubmit","prompt":"hi"}' "$SID"; }
cursor_stop_in() { printf '{"conversation_id":"%s","hook_event_name":"stop","status":"%s","loop_count":%s}' "${2:-$SID}" "${1:-completed}" "${3:-0}"; }
cursor_prompt_in() { printf '{"conversation_id":"%s","hook_event_name":"beforeSubmitPrompt","prompt":"hi"}' "$SID"; }
cursor_blocks() {
	local out
	out=$(hook stop "$(cursor_stop_in "${1:-completed}" "$SID" "${2:-0}")")
	valid_json "$out" && printf '%s' "$out" | grep -qF '"followup_message"' &&
		printf '%s' "$out" | grep -qF 'jstack verify'
}
cursor_prompts() {
	local out
	out=$(hook prompt "$(cursor_prompt_in)")
	valid_json "$out" && printf '%s' "$out" | grep -qF '"additional_context"' &&
		printf '%s' "$out" | grep -qF '当前阶段 execute'
}
# Codex 的 hook 输入是 Claude 的形状，但多一个 turn_id。
codex_stop_in() { printf '{"session_id":"%s","turn_id":"turn-1","hook_event_name":"Stop","stop_hook_active":%s,"last_assistant_message":"%s"}' "${2:-$SID}" "${1:-false}" "${3:-完成了。}"; }
codex_prompt_in() { printf '{"session_id":"%s","turn_id":"turn-1","hook_event_name":"UserPromptSubmit","model":"deepseek","permission_mode":"default","prompt":"hi","transcript_path":null}' "$SID"; }
codex_prompts() {
	local out
	out=$(hook prompt "$(codex_prompt_in)")
	valid_json "$out" && printf '%s' "$out" | grep -qF '"hookSpecificOutput"' &&
		printf '%s' "$out" | grep -qF '"additionalContext"' &&
		printf '%s' "$out" | grep -qF '当前阶段 execute'
}
# 首轮还没有任务状态时也要能观测提示 hook，不能靠配置文件推断它已运行。
injection_receipt() {
	local proto=$1 out text
	case $proto in
	claude) out=$(hook prompt "$(prompt_in)"); text=$out ;;
	cursor)
		out=$(hook prompt "$(cursor_prompt_in)")
		valid_json "$out" || return 1
		text=$(printf '%s' "$out" | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["additional_context"])') ;;
	codex)
		out=$(hook prompt "$(codex_prompt_in)")
		valid_json "$out" || return 1
		text=$(printf '%s' "$out" | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["hookSpecificOutput"]["additionalContext"])') ;;
	esac
	printf '%s' "$text" | grep -qF "jstack 提示门禁注入：session=$SID" &&
		printf '%s' "$text" | grep -qF 'Stop 未由此验证' &&
		printf '%s' "$text" | grep -qF 'skills/route/SKILL.md' &&
		printf '%s' "$text" | grep -qF '普通对话' &&
		{ printf '%s' "$text" | grep -qF '其他入口' ||
			printf '%s' "$text" | grep -qF '其他工作流'; } &&
		! printf '%s' "$text" |
			grep -Eq '(^|[[:space:]`(])/(flow:[a-z-]+|skill:[a-z-]+|route|skills)([[:space:]`),.]|$)'
}
old_file_cleaned() {
	mkdir -p "$JSTACK_STATE_DIR"
	touch -t 202001010000 "$JSTACK_STATE_DIR/stale-session"
	stage start execute,verify && [ ! -e "$JSTACK_STATE_DIR/stale-session" ]
}
prompt_shows() {
	local out
	out=$(hook prompt "$(prompt_in)")
	printf '%s\n' "$out" | grep -qF '当前阶段 execute' &&
		printf '%s\n' "$out" | grep -qF '路径：clarify → [execute] → verify → land' &&
		printf '%s\n' "$out" | grep -qF 'The change, committed in small verified units' &&
		printf '%s\n' "$out" | grep -qF '本阶段门禁：None' &&
		printf '%s\n' "$out" | grep -qF "阶段脚本：\"$ST\"" &&
		printf '%s\n' "$out" | grep -qF '门禁满足后运行 enter verify' &&
		[ "$(printf '%s\n' "$out" | grep -Fo -- "\"$ST\"" | wc -l | tr -d ' ')" -eq 1 ] &&
		[ "$(printf '%s' "$out" | LC_ALL=en_US.UTF-8 wc -m | tr -d ' ')" -lt 1500 ]
}
prompt_gate() {
	hook prompt "$(prompt_in)" | grep -qF 'Stop and `stage.sh end` check the configured command receipt or stage-scoped evidence'
}
prompt_defaults() { hook prompt "$(prompt_in)" | grep -qF '已采用的默认决定：1 条'; }
steady_lines_le_3() {
	local out lines
	out=$(hook prompt "$(prompt_in)")
	lines=$(printf '%s\n' "$out" | wc -l | tr -d ' ')
	[ "$lines" -le 3 ] &&
		printf '%s\n' "$out" | grep -qF "jstack 提示门禁注入：session=$SID" &&
		printf '%s\n' "$out" | grep -qF "当前阶段 ${1} " &&
		printf '%s\n' "$out" | grep -qF "$ST" &&
		{ [ -z "${2:-}" ] || printf '%s\n' "$out" | grep -qF "$2"; } &&
		! printf '%s\n' "$out" | grep -qF '本阶段产出：'
}
transition_has_full() {
	local out
	out=$(hook prompt "$(prompt_in)")
	printf '%s\n' "$out" | grep -qF "当前阶段 $1" &&
		printf '%s\n' "$out" | grep -qF '本阶段产出：' &&
		printf '%s\n' "$out" | grep -qF 'evidence "<命令> -> <结果>"'
}

for f in "$ST" "$H/prompt.sh" "$H/stop.sh"; do
	t "${f#"$CLAUDE_PLUGIN_ROOT"/} 可执行" test -x "$f"
done
if command -v jq >/dev/null; then
	t "Claude 插件只注册提示和 Stop hooks" jq -e '
		(.hooks.UserPromptSubmit[0].hooks[0].command | contains("/hooks/prompt.sh")) and
		(.hooks.Stop[0].hooks[0].command | contains("/hooks/stop.sh")) and
		(.hooks | has("PreToolUse") | not) and
		([.hooks[][] | .hooks[]?.command // empty] | all(startswith("JSTACK_CURSOR_HOOK_SOURCE=claude-plugin exec ")))' "$H/hooks.json"
	t "hooks.cursor.json 注册了 Cursor 原生事件" jq -e '
		(.version == 1) and
		(.hooks | has("beforeShellExecution") or has("preToolUse") | not) and
		(.hooks.beforeSubmitPrompt[0].command | endswith("/hooks/prompt.sh")) and
		(.hooks.stop[0].command | endswith("/hooks/stop.sh")) and
		(.hooks.stop[0].loop_limit == 3)' "$H/hooks.cursor.json"
fi
t "flow 的 Cursor 清单指向 hooks.cursor.json" grep -q '"hooks"[[:space:]]*:[[:space:]]*"\./hooks/hooks\.cursor\.json"' "$CLAUDE_PLUGIN_ROOT/.cursor-plugin/plugin.json"

t "stage.sh 没有会话 id 时只打印说明" sh -c '[ "$("$1" "$2" start nope 2>&1)" = "jstack: 这个 harness 没有会话 id，阶段门禁不生效" ] && [ ! -e "$3" ]' _ "$BASH" "$ST" "$JSTACK_STATE_DIR"
t "stage.sh 在 Cursor 会话里用 CURSOR_CONVERSATION_ID" sh -c 'CURSOR_CONVERSATION_ID=cursor-session "$1" "$2" start execute >/dev/null && [ -f "$3/cursor-session" ]' _ "$BASH" "$ST" "$JSTACK_STATE_DIR"
t "stage.sh 在 Pi 会话里用 PI_SESSION_ID" sh -c 'PI_SESSION_ID=pi-session "$1" "$2" start execute >/dev/null && [ -f "$3/pi-session" ]' _ "$BASH" "$ST" "$JSTACK_STATE_DIR"
t "stage.sh 在 OMP 会话里用 JSTACK_SESSION_ID" sh -c 'JSTACK_SESSION_ID=omp-session "$1" "$2" start execute >/dev/null && [ -f "$3/omp-session" ]' _ "$BASH" "$ST" "$JSTACK_STATE_DIR"
t "stage.sh 在 Codex 会话里用 CODEX_SESSION_ID" sh -c 'CODEX_SESSION_ID=codex-session "$1" "$2" start execute >/dev/null && [ -f "$3/codex-session" ]' _ "$BASH" "$ST" "$JSTACK_STATE_DIR"
t "stage.sh 的会话 id 依次取 JSTACK_SESSION_ID、PI_SESSION_ID、Claude、Cursor" sh -c 'JSTACK_SESSION_ID=omp-session PI_SESSION_ID=pi-session CLAUDE_CODE_SESSION_ID=$4 CURSOR_CONVERSATION_ID=$4 "$1" "$2" start execute >/dev/null && [ -f "$3/omp-session" ]' _ "$BASH" "$ST" "$JSTACK_STATE_DIR" "$SID"
rm -f "$JSTACK_STATE_DIR/cursor-session" "$JSTACK_STATE_DIR/pi-session" "$JSTACK_STATE_DIR/omp-session"
t "stage.sh start 不认识的阶段时失败" not stage start execute,deploy
t "stage.sh start 失败时不写状态" test ! -e "$STATE"
t "stage.sh enter 没有状态时失败" not stage enter execute
stage start clarify,execute,verify,land >/dev/null
t "stage.sh start 的状态文件" state_is 'path clarify,execute,verify,land' 'stage clarify'
t "stage.sh start 记录运行元数据" state_json_check "$STATE" \
	'all(k in d for k in ("started_at","repo","ticket")) and d.get("size") == "-" and d.get("asks") == 0'
t "stop.sh 在 clarify 阶段放行" silent hook stop "$(stop_in)"
stage ask '排序按 due 还是按标题？' >/dev/null
stage ask '排序按 due 还是按标题？' >/dev/null
t "stage.sh ask 只加一行 ask" state_is 'path clarify,execute,verify,land' 'stage clarify' 'ask 排序按 due 还是按标题？'
t "stage.sh ask 记录打断次数" state_json_check "$STATE" 'd.get("asks") == 1'
stage enter execute >/dev/null
t "stage.sh enter 更新阶段并清掉 ask" state_is 'path clarify,execute,verify,land' 'stage execute'
t "stage.sh enter 不在路径上的阶段时失败" not stage enter review
t "stage.sh evidence 空文本时失败" not stage evidence "  "
for mode in jq nojq; do
	if [ $mode = nojq ]; then export JSTACK_NO_JQ=1; else command -v jq >/dev/null || continue; fi
	t "[$mode] stop.sh 在 execute 阶段没有证据时拦下" blocks "$(stop_in)"
	t "[$mode] stop.sh 的 stop_hook_active=true 时放行" silent hook stop "$(stop_in true)"
	t "[$mode] stop.sh 对别的会话放行" silent hook stop "$(stop_in false other-session)"
	t "[$mode] stop.sh 输入没有 session_id 时用 CLAUDE_CODE_SESSION_ID" sh -c '
		out=$(printf "{\"stop_hook_active\":false}" | CLAUDE_CODE_SESSION_ID=$1 "$2" "$3")
		printf "%s" "$out" | grep -qF "\"decision\":\"block\""' _ "$SID" "$BASH" "$H/stop.sh"
	t "[$mode] stop.sh 输入没有 session_id 时用 PI_SESSION_ID" sh -c '
		out=$(printf "{\"stop_hook_active\":false}" | PI_SESSION_ID=$1 "$2" "$3")
		printf "%s" "$out" | grep -qF "\"decision\":\"block\""' _ "$SID" "$BASH" "$H/stop.sh"
	t "[$mode] stop.sh 的 JSTACK_SESSION_ID 优先于 PI_SESSION_ID" sh -c '
		out=$(printf "{\"stop_hook_active\":false}" | JSTACK_SESSION_ID=other-session PI_SESSION_ID=$1 "$2" "$3")
		[ -z "$out" ]' _ "$SID" "$BASH" "$H/stop.sh"
	t "[$mode] stop.sh 对 Cursor 的 completed 返回 followup_message" cursor_blocks
	t "[$mode] stop.sh 对 Cursor 的 aborted 放行" silent hook stop "$(cursor_stop_in aborted)"
	t "[$mode] stop.sh 在 Cursor 达到 loop_limit 后放行" silent hook stop "$(cursor_stop_in completed "$SID" 3)"
	t "[$mode] stop.sh 对别的 Cursor 会话放行" silent hook stop "$(cursor_stop_in completed other-session)"
	t "[$mode] stop.sh 对 Codex 输入同样拦下" blocks "$(codex_stop_in)"
	t "[$mode] stop.sh 对 Codex 的 stop_hook_active=true 放行" silent hook stop "$(codex_stop_in true)"
	stage ask '排序按 due 还是按标题？' >/dev/null
	t "[$mode] stop.sh 标了 ask 但回复没有提问时仍拦下" blocks "$(stop_in)"
	t "[$mode] stop.sh 标了 ask 且回复向用户提问时放行" silent hook stop "$(stop_in false "$SID" "排序按 due 还是按标题？")"
	t "[$mode] stop.sh 在 Cursor 标了 ask 时放行（无法核对回复）" silent hook stop "$(cursor_stop_in)"
	t "[$mode] prompt.sh 有状态时注入当前阶段、产出、门禁和下一步" prompt_shows
	t "[$mode] prompt.sh 对 Cursor 的 beforeSubmitPrompt 注入 additional_context" cursor_prompts
	t "[$mode] prompt.sh 对 Codex 的 UserPromptSubmit 注入 hookSpecificOutput" codex_prompts
	t "[$mode] prompt.sh 清掉 ask" state_is 'path clarify,execute,verify,land' 'stage execute'
	stage enter verify >/dev/null
	t "[$mode] prompt.sh 注入 verify 阶段的门禁" prompt_gate
	t "[$mode] stop.sh 在 verify 阶段没有证据时拦下" blocks "$(stop_in)"
	stage enter execute >/dev/null
done
unset JSTACK_NO_JQ
stage evidence './run-tests' '->' "12 passed
0 failed" >/dev/null
t "stage.sh evidence 把参数拼成一行追加" state_is 'path clarify,execute,verify,land' 'stage execute' 'evidence execute ./run-tests -> 12 passed 0 failed'
t "execute 的证据不能替代 verify" blocks "$(stop_in)"
stage enter verify >/dev/null
stage enter execute >/dev/null
t "stage.sh 再次进入 execute 时把旧证据标成历史" state_is 'path clarify,execute,verify,land' 'stage execute' 'prior evidence execute ./run-tests -> 12 passed 0 failed'
t "stop.sh 下一张 ticket 没有新证据时拦下" blocks "$(stop_in)"
SID=second-case-0002; STATE="$JSTACK_STATE_DIR/$SID"
stage start execute >/dev/null
t "stop.sh 在路径不含 verify 时放行" silent hook stop "$(stop_in)"
stage end >/dev/null
stage start verify,land >/dev/null
t "stop.sh 在路径不含 execute 时放行" silent hook stop "$(stop_in)"
stage end >/dev/null
t "stage.sh end 删掉状态文件" test ! -e "$STATE"
stage start execute,verify >/dev/null
t "stage.sh end 路径含 verify 且没有证据时拒绝收尾" not stage end
t "stage.sh end 拒绝后状态还在" state_is 'path execute,verify' 'stage execute'
stage enter verify >/dev/null
stage evidence './run-tests -> 12 passed' >/dev/null
t "stage.sh end 有证据时收尾" stage end
t "stage.sh end 收尾后状态文件已删除" test ! -e "$STATE"
t "stage.sh show 没有状态时打印 none" prints none stage show
t "stop.sh 没有状态时放行" silent hook stop "$(stop_in)"
for mode in jq nojq; do
	if [ "$mode" = nojq ]; then export JSTACK_NO_JQ=1; else command -v jq >/dev/null || continue; fi
	for proto in claude cursor codex; do
		t "[$mode] $proto 首轮没有状态时也输出会话注入标记" injection_receipt "$proto"
	done
	t "[$mode] 提示注入不创建或恢复任务状态" test ! -e "$STATE"
	t "[$mode] prompt 没有会话 id 时不假报注入" silent hook prompt '{"hook_event_name":"UserPromptSubmit"}'
	t "[$mode] prompt 拒绝非法会话 id" silent hook prompt '{"session_id":"../escape","hook_event_name":"UserPromptSubmit"}'
done
unset JSTACK_NO_JQ
stage start investigate >/dev/null
t "调查路线不进入实现阶段" state_is 'path investigate' 'stage investigate'
t "调查提示注入引用证据回答的产出" sh -c '
	out=$(printf "%s" "$1" | "$2" "$3")
	printf "%s" "$out" | grep -qF "当前阶段 investigate" &&
	printf "%s" "$out" | grep -qF "A cited answer"' _ "$(prompt_in)" "$BASH" "$H/prompt.sh"
t "调查路线不要求实现验证证据" silent hook stop "$(stop_in)"
stage end >/dev/null
t "stage.sh start 顺带删掉 7 天前的状态文件" old_file_cleaned
stage enter verify >/dev/null
stage evidence "npm test -> ok" >/dev/null
stage end >/dev/null

SLIM_REPO="$T/slim-repo"
mkdir -p "$SLIM_REPO" && git -C "$SLIM_REPO" init -q &&
	git -C "$SLIM_REPO" config user.name Fixture &&
	git -C "$SLIM_REPO" config user.email fixture@example.invalid &&
	git -C "$SLIM_REPO" commit -q --allow-empty -m baseline
stage start --repo "$SLIM_REPO" execute,verify,review,land,archive >/dev/null
t "首轮 prompt 注入完整阶段指引与 commands.txt" transition_has_full execute
t "同阶段第 2 轮稳态续轮压缩至 <= 3 行" steady_lines_le_3 execute '下一步：enter verify'
stage enter verify >/dev/null
t "切换阶段 verify 后重新注入完整阶段指引" transition_has_full verify
t "verify 阶段稳态续轮 <= 3 行并提示待补 verify 证据" steady_lines_le_3 verify '待补：verify 证据'
stage evidence 'npm test -> ok' >/dev/null
stage enter review >/dev/null
t "切换阶段 review 后重新注入完整阶段指引" transition_has_full review
stage review finding R1 '缺边界测试' >/dev/null
t "review 阶段稳态续轮 <= 3 行并提示未处置 finding" steady_lines_le_3 review '待补：未处置 finding 1 条'
stage review resolution R1 fixed '已补测试' >/dev/null
t "finding 全处置但缺 review complete 时提示待补 review complete" steady_lines_le_3 review '待补：review complete'
stage review complete 'clean' >/dev/null
stage enter land >/dev/null
t "切换阶段 land 后重新注入完整阶段指引" transition_has_full land
t "land 阶段稳态续轮 <= 3 行并提示待补 land commit" steady_lines_le_3 land '待补：land commit'
stage enter execute >/dev/null
t "回退重进曾经到过的 execute 仍重新注入完整阶段指引" transition_has_full execute
stage enter verify >/dev/null
stage evidence 'npm test -> ok 2' >/dev/null
stage enter review >/dev/null
stage review complete 'clean 2' >/dev/null
stage enter land >/dev/null
stage land commit "$(git -C "$SLIM_REPO" rev-parse HEAD)" >/dev/null
stage enter archive >/dev/null
t "切换阶段 archive 后重新注入完整阶段指引" transition_has_full archive
t "archive 阶段稳态续轮 <= 3 行并提示待补 archive 证据" steady_lines_le_3 archive '待补：archive 证据'
stage evidence 'archive done -> local' >/dev/null
stage end >/dev/null
t "stage.sh end 一并清理 .prompt 缓存文件" test ! -e "$STATE.prompt"

# 默认决定：记录替用户做的选择，收尾摘要里逐条列出；进入下一张 ticket 时保留。
stage start execute,verify >/dev/null
stage default '按标题排序' '->' '任务只要求排序' >/dev/null
t "stage.sh default 把参数拼成一行追加" state_is 'path execute,verify' 'stage execute' 'default 按标题排序 -> 任务只要求排序'
t "stage.sh default 空文本时失败" not stage default '  '
stage enter verify >/dev/null
stage enter execute >/dev/null
t "stage.sh 再次进入 execute 时保留默认决定" state_is 'path execute,verify' 'stage execute' 'default 按标题排序 -> 任务只要求排序'
t "prompt.sh 注入已采用的默认决定" prompt_defaults
stage enter verify >/dev/null
stage evidence 'npm test -> 12 passed' >/dev/null
stage end >/dev/null

# 合并后归档待补：按仓库存，跨会话；start 时列出来。
PEND_REPO="$T/pend-repo"
mkdir -p "$PEND_REPO" && git -C "$PEND_REPO" init -q
pstage() { (cd "$PEND_REPO" && CLAUDE_CODE_SESSION_ID=${PSID:-pend-session} "$BASH" "$ST" "$@"); }
t "stage.sh pending 没有待补时打印 none" prints none pstage pending
t "stage.sh pending 不需要阶段记录就能记" pstage pending https://example.test/o/r/pull/7 'closes #74,' worktree wt-a
t "stage.sh pending 列出待补" prints 'https://example.test/o/r/pull/7 closes #74, worktree wt-a' pstage pending
pstage pending https://example.test/o/r/pull/7 'closes #74' >/dev/null
pstage pending https://example.test/o/r/pull/70 'closes #75' >/dev/null
t "stage.sh pending 同一个 PR 只留最新一条" prints 'https://example.test/o/r/pull/7 closes #74
https://example.test/o/r/pull/70 closes #75' pstage pending
t "另一个会话 start 时列出待补" sh -c '
	out=$(cd "$1" && CLAUDE_CODE_SESSION_ID=other-session-9 "$2" "$3" start execute,verify)
	printf "%s" "$out" | grep -qF "2 条合并后归档待补" && printf "%s" "$out" | grep -qF "pull/7 closes #74" &&
		printf "%s" "$out" | grep -qF "不要自己合并"' _ "$PEND_REPO" "$BASH" "$ST"
t "别的仓库里没有记录的会话看不到这份待补" sh -c '
	mkdir -p "$1" && git -C "$1" init -q && cd "$1" &&
		[ "$(CLAUDE_CODE_SESSION_ID=fresh-session-11 "$2" "$3" pending)" = none ]' _ "$T/pend-other" "$BASH" "$ST"
t "stage.sh settled 拒绝清单里没有的 PR" not pstage settled https://example.test/o/r/pull/9
t "stage.sh settled 只删点名的那条" pstage settled https://example.test/o/r/pull/7
t "stage.sh settled 之后剩另一条" prints 'https://example.test/o/r/pull/70 closes #75' pstage pending
t "有记录的会话从别的目录 pending 仍按任务仓" sh -c '
	cd "$1" && [ "$(CLAUDE_CODE_SESSION_ID=other-session-9 "$2" "$3" pending)" = "https://example.test/o/r/pull/70 closes #75" ]' \
	_ "$T/pend-other" "$BASH" "$ST"
pstage settled https://example.test/o/r/pull/70 >/dev/null
t "待补清完后 start 不再提示" sh -c '
	out=$(cd "$1" && CLAUDE_CODE_SESSION_ID=other-session-9 "$2" "$3" start execute,verify)
	! printf "%s" "$out" | grep -q 待补' _ "$PEND_REPO" "$BASH" "$ST"
(cd "$PEND_REPO" && CLAUDE_CODE_SESSION_ID=other-session-9 "$BASH" "$ST" enter verify >/dev/null &&
  CLAUDE_CODE_SESSION_ID=other-session-9 "$BASH" "$ST" evidence "test -> ok" >/dev/null &&
  CLAUDE_CODE_SESSION_ID=other-session-9 "$BASH" "$ST" end >/dev/null)

# 运行记录：完成的任务落到 runs.jsonl，没 end 的任务留在 runs/active 里，jstack runs 两种都列。
if command -v jq >/dev/null; then
	RUN_STATE="$T/run-state/sessions"
	RUN_REPO="$T/run-repo"
	RUN_SID=run-log-session-0001
	mkdir -p "$RUN_REPO" && git -C "$RUN_REPO" init -q
	run_stage() { (cd "$RUN_REPO" && JSTACK_STATE_DIR="$RUN_STATE" CLAUDE_CODE_SESSION_ID=$RUN_SID "$BASH" "$ST" "$@"); }
	run_stage start --size S execute,verify >/dev/null
	t "stage.sh start --size 记录任务规模" state_json_check "$RUN_STATE/$RUN_SID" 'd.get("size") == "S"'
	run_stage evidence './author-check -> ok' >/dev/null
	run_stage default '按标题排序 -> 任务只要求排序' >/dev/null
	run_stage ask '排序按 due 还是按标题？' >/dev/null
	t "未完成任务出现在 jstack runs" sh -c '
		JSTACK_STATE_DIR="$3" "$1" runs --repo "$2" --json |
		jq -se "any(.status == \"unfinished\" and .size == \"S\" and .asks == 1 and .needs_human == true and (.evidence | length) == 1 and (.defaults | length) == 1)"' _ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE"
	t "jstack runs 表格列出未完成任务" sh -c '
		JSTACK_STATE_DIR="$3" "$1" runs --repo "$2" | grep -q "unfinished.*execute→verify"' _ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE"
	run_stage enter verify >/dev/null
	run_stage evidence './verify-check -> ok' >/dev/null
	run_stage end >/dev/null
	RUN_ID=$(JSTACK_STATE_DIR="$RUN_STATE" "$ROOT/jstack" runs --repo "$RUN_REPO" --json | jq -r 'select(.status == "completed") | .run_id')
	t "完成任务写入 jstack runs" sh -c '
		JSTACK_STATE_DIR="$3" "$1" runs --repo "$2" --json |
		jq -se "any(.status == \"completed\" and .size == \"S\" and (.evidence | length) == 2 and (.defaults | length) == 1)"' _ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE"
	t "jstack runs --show 能查到证据和默认决定" sh -c '
		JSTACK_STATE_DIR="$3" "$1" runs --show "$4" --json |
		jq -se "any((.evidence | any(. == \"verify ./verify-check -> ok\")) and (.defaults | any(. == \"按标题排序 -> 任务只要求排序\")))"' _ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE" "$RUN_ID"
	t "jstack runs --decision 按默认决定筛选" sh -c '
		JSTACK_STATE_DIR="$3" "$1" runs --repo "$2" --decision "按标题" --json |
		jq -se --arg id "$4" "any(.run_id == \$id)"' _ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE" "$RUN_ID"
	t "jstack runs --decision 不在证据里搜索" sh -c '
		[ "$(JSTACK_STATE_DIR="$3" "$1" runs --repo "$2" --decision "verify-check")" = "没有匹配的运行记录" ]' \
		_ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE"
	RUN_SID=run-log-abandoned-0002
	run_stage start --size M execute,verify >/dev/null
	t "未 end 的任务在 jstack runs 中标为未完成" sh -c '
		JSTACK_STATE_DIR="$3" "$1" runs --repo "$2" --json |
		jq -se "any(.status == \"unfinished\" and .size == \"M\")"' _ "$ROOT/jstack" "$RUN_REPO" "$RUN_STATE"
else
	echo "- 没有 jq，跳过 jstack runs 测试"
fi

scratch_lifecycle() {
	local scratch status=0
	scratch=$(python3 -I "$(dirname "$ST")/with-scratch.py" -- sh -c '
		[ "$TMPDIR" = "$JSTACK_SCRATCH_DIR" ] || exit 9
		mkdir "$JSTACK_SCRATCH_DIR/nested" || exit 9
		printf working >"$JSTACK_SCRATCH_DIR/nested/file" || exit 9
		printf "%s\n" "$JSTACK_SCRATCH_DIR"
		exit "$1"
	' _ "$1") || status=$?
	[ "$status" -eq "$1" ] && [ -n "$scratch" ] && [ ! -e "$scratch" ]
}
t "worker 临时目录在命令成功后清理" scratch_lifecycle 0
t "worker 临时目录在命令失败后清理且保留退出码" scratch_lifecycle 37

# 仓库级配置：.jstack/config.json 替换阶段表、注入提示。
REPO="$T/repo"
SID2=test-session-0002
mkdir -p "$REPO/.jstack" "$REPO/scripts"
git -C "$REPO" init -q
cat >"$REPO/.jstack/config.json" <<'JSON'
{
  "tracker": { "type": "local" },
  "stages_file": ".jstack/stages.md",
  "verify": { "command": "./scripts/verify.sh" }
}
JSON
cat >"$REPO/.jstack/stages.md" <<'MD'
# 仓库自己的阶段表

## Stages

| Stage | Output | Gate | Providers |
|---|---|---|---|
| size | One sentence | None | `flow:route` |
| execute | The change | None | `pstack:poteto-mode` |
| verify | Evidence | No evidence means not done | `pstack:principle-prove-it-works` |
| land | Commits | None | `flow:land` |
MD
export VERIFY_COUNTER="$T/verify-count"
cat >"$REPO/scripts/verify.sh" <<'SH'
#!/bin/bash
printf 'run\n' >>"$VERIFY_COUNTER"
case "$(cat verify-input)" in
pass) ;;
slow) sleep 5 ;;
fail) printf 'fixture failure\twith details\n'; exit 23 ;;
esac
SH
chmod +x "$REPO/scripts/verify.sh"
printf 'pass\n' >"$REPO/verify-input"
git -C "$REPO" add .
git -C "$REPO" -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm fixture
repo_stage() { (cd "$REPO" && CLAUDE_CODE_SESSION_ID=$SID2 "$BASH" "$ST" "$@"); }
repo_hook() { (cd "$REPO" && printf '%s' "$2" | "$BASH" "$H/$1.sh"); }
repo_state="$JSTACK_STATE_DIR/$SID2"
repo_prompt_in() { printf '{"session_id":"%s","hook_event_name":"UserPromptSubmit","prompt":"hi"}' "$SID2"; }
repo_bash_in() {
	local cmd
	cmd=$(json_str "$1")
	printf '{"session_id":"%s","hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"%s"}}' "$SID2" "$cmd"
}
if command -v jq >/dev/null; then
	repo_stage start execute,verify >/dev/null
	t "仓库配置：stage.sh start 接受 stages_file 里的阶段" state_json_check "$repo_state" "','.join(d.get('path') or []) == 'execute,verify'"
	t "仓库配置：stage.sh start 拒绝表外阶段" not repo_stage start clarify
	t "仓库配置：从别的目录调用 prompt.sh 仍按任务仓注入" sh -c '
		mkdir -p "$1" && cd "$1" && out=$(printf "%s" "$2" | env -u JSTACK_REPO "$3" "$4")
		printf "%s\n" "$out" | grep -qF "验证命令=./scripts/verify.sh"' \
		_ "$T/elsewhere" "$(repo_prompt_in)" "$BASH" "$H/prompt.sh"
	t "仓库配置：prompt.sh 注入仓库配置" sh -c '
		out=$(cd "$1" && printf "%s" "$2" | "$3" "$4")
		printf "%s\n" "$out" | grep -qF "仓库配置：阶段表=.jstack/stages.md" &&
		printf "%s\n" "$out" | grep -qF "tracker=local" &&
		printf "%s\n" "$out" | grep -qF "验证命令=./scripts/verify.sh"' \
		_ "$REPO" "$(repo_prompt_in)" "$BASH" "$H/prompt.sh"
	repo_stage enter verify >/dev/null
	repo_stage evidence './scripts/verify.sh -> claimed pass' >/dev/null
	wt_id=$(python3 -c 'import hashlib,os,sys; print(hashlib.sha256(os.fsencode(os.path.realpath(sys.argv[1]))).hexdigest()[:24])' "$REPO")
	verify_receipt="$(dirname "$JSTACK_STATE_DIR")/receipts/$wt_id/latest.json"
	fail_receipt="$(dirname "$JSTACK_STATE_DIR")/receipts/$wt_id/last-fail.json"
	verify_count() { test "$(wc -l <"$VERIFY_COUNTER" | tr -d ' ')" = "$1"; }
	verify_reply() {
		local result
		result=$(repo_hook stop "$1")
		printf '%s' "$result" | jq -e --arg property "$2" --arg detail "$3" \
			'.[$property] | strings | contains($detail)' >/dev/null
	}
	t "Stop 直接执行配置的命令并通过" silent repo_hook stop "$(stop_in false "$SID2")"
	t "执行器回执包含树摘要、通过状态和耗时" jq -e --arg tree "$(python3 -sEB "$ROOT/plugins/flow/skills/route/contract.py" tree "$REPO")" \
		'.treeSha == $tree and .commands[0].exitCode == 0 and (.commands[0].durationMs | type) == "number"' "$verify_receipt"
	t "相同快照在 Cursor 协议中复用成功回执" silent repo_hook stop "$(cursor_stop_in completed "$SID2")"
	t "同一快照只执行过一次" verify_count 1

	printf 'fail\n' >"$REPO/verify-input"
	t "Claude Stop 执行脏工作区验证并返回失败输出" verify_reply "$(stop_in false "$SID2")" reason '退出码 23'
	t "Cursor Stop 不能用文本证据越过失败" verify_reply "$(cursor_stop_in completed "$SID2")" followup_message 'fixture failure'
	verify_from_other_repo() {
		local event result
		mkdir -p "$T/other"
		git -C "$T/other" init -q
		event=$(stop_in false "$SID2" | jq --arg cwd "$T/other" '.cwd = $cwd')
		result=$(printf '%s' "$event" | "$BASH" "$H/stop.sh")
		jq -e '.decision == "block" and (.reason | contains("退出码 23"))' <<<"$result"
	}
	t "Stop 更换当前目录后仍验证任务启动时的仓库" verify_from_other_repo
	t "失败回执也可复用" verify_count 2
	t "验证失败时 CLI 同样拒绝清除状态" not repo_stage end
	t "CLI 拒绝后阶段记录仍在" test -f "$repo_state"
	t "显式重试再次执行命令" not repo_stage verify --retry
	t "重试产生第三次执行" verify_count 3

	printf 'pass\n' >"$REPO/verify-input"
	printf 'one\n' >"$REPO/untracked"
	t "修正内容后通过重新验证" repo_stage verify
	printf 'two\n' >"$REPO/untracked"
	t "未跟踪文件内容变化使回执失效" silent repo_hook stop "$(stop_in false "$SID2")"
	t "修改未跟踪文件会重新执行" verify_count 5
	git -C "$REPO" -c user.name=Fixture -c user.email=fixture@example.invalid \
		commit --allow-empty -qm next
	t "仅空提交不改内容树时复用已有回执" silent repo_hook stop "$(stop_in false "$SID2")"
	t "空提交复用回执不重复执行" verify_count 5

	printf 'slow\n' >"$REPO/verify-input"
	t "长验证令 Stop 暂缓结束，命令在后台继续" verify_reply "$(stop_in false "$SID2")" reason '仍在运行'
	t "CLI 等待同一次验证完成" repo_stage verify
	t "Stop 和 CLI 只执行一次长验证" verify_count 6

	jq '.verify.timeout_s = 0.25' "$REPO/.jstack/config.json" >"$T/config"
	mv "$T/config" "$REPO/.jstack/config.json"
	t "配置超时后 Cursor 阻止结束" verify_reply "$(cursor_stop_in completed "$SID2")" followup_message '超时'
	t "超时有结构化失败回执" jq -e '.timedOut and .exitCode == 124' "$fail_receipt"

	mv "$REPO/.jstack/config.json" "$T/verify-config"
	t "运行中移除配置文件时文本证据无法通过 Stop" \
		verify_reply "$(stop_in false "$SID2")" reason '请恢复 verify.command'
	t "运行中移除配置文件时 CLI 仍拒绝收尾" not repo_stage end
	jq 'del(.verify)' "$T/verify-config" >"$REPO/.jstack/config.json"
	t "仅移除 verify.command 时 Cursor 同样拒绝结束" \
		verify_reply "$(cursor_stop_in completed "$SID2")" followup_message '请恢复 verify.command'
	jq '.verify = {"command":"./scripts/verify.sh"}' "$T/verify-config" >"$REPO/.jstack/config.json"
	printf 'pass\n' >"$REPO/verify-input"
	t "恢复验证配置并重验后可以收尾" repo_stage end

	jq 'del(.verify)' "$REPO/.jstack/config.json" >"$T/config"
	mv "$T/config" "$REPO/.jstack/config.json"
	repo_stage start execute,verify >/dev/null
	repo_stage enter verify >/dev/null
	repo_stage evidence 'fixture -> passed' >/dev/null
	t "初始未配置命令时保留分阶段文本证据行为" repo_stage end
fi
BAD="$T/badrepo"
mkdir -p "$BAD/.jstack" "$BAD/.git"
printf '{ "tracker": {\n' >"$BAD/.jstack/config.json"
t "仓库配置坏掉时 prompt.sh 警告配置未生效" sh -c '
	out=$(cd "$1" && printf "%s" "$2" | "$3" "$4")
	printf "%s\n" "$out" | grep -qF "不是合法的 JSON 对象"' _ "$BAD" "$(prompt_in)" "$BASH" "$H/prompt.sh"
t "仓库配置坏掉时 stage.sh 不受影响" sh -c 'cd "$1" && CLAUDE_CODE_SESSION_ID=$2 "$3" "$4" start execute,verify >/dev/null' _ "$BAD" "$SID2" "$BASH" "$ST"

# #58: stage-specific receipts, unresolved findings, remote PR and subagent isolation.
GATE_REPO="$T/gate-repo"
mkdir -p "$GATE_REPO"
git -C "$GATE_REPO" init -q
git -C "$GATE_REPO" config user.name "jstack fixture"
git -C "$GATE_REPO" config user.email "jstack-fixture@example.test"
git -C "$GATE_REPO" config core.hooksPath /dev/null
git -C "$GATE_REPO" config commit.gpgsign false
printf 'fixture baseline\n' >"$GATE_REPO/README.md"
git -C "$GATE_REPO" add README.md
git -C "$GATE_REPO" commit -qm baseline
git -C "$GATE_REPO" remote add origin https://github.com/example/fixture.git
export JSTACK_REPO="$GATE_REPO"
SID=gate-session-0058
STATE="$JSTACK_STATE_DIR/$SID"
stage start execute,verify,review,land >/dev/null
stage evidence 'npm test -> passed' >/dev/null
t "执行阶段证据无法冒充 verify/review/land" blocks "$(stop_in)"
t "阶段记录不能被新路径覆盖" not stage start execute,verify
previous=$(cat "$STATE")
stage start execute,verify,review,land >/dev/null
t "重复 start 原路径不丢进度" test "$(cat "$STATE")" = "$previous"
previous=$(cat "$STATE")
t "重复 start 换 --repo 会被拒" sh -c '
	mkdir -p "$1" && out=$(cd "$2" && CLAUDE_CODE_SESSION_ID="$3" "$4" "$5" start --repo "$1" execute,verify,review,land 2>&1 || true) &&
	[ -n "$out" ] && printf "%s" "$out" | grep -qF "不能用 --repo 换成"' _ "$T/other-repo" "$GATE_REPO" "$SID" "$BASH" "$ST"
t "被拒的 --repo 不改变记录" test "$(cat "$STATE")" = "$previous"
subdir_repo_ok() {
	mkdir -p "$T/subdir-repo/src" && git -C "$T/subdir-repo" init -q &&
		git -C "$T/subdir-repo" -c user.name=Fixture -c user.email=f@example.invalid commit -q --allow-empty -m base &&
		(cd "$T/subdir-repo" && CLAUDE_CODE_SESSION_ID=subdir-session "$BASH" "$ST" start --repo "$T/subdir-repo/src" execute >/dev/null) &&
		state_json_check "$JSTACK_STATE_DIR/subdir-session" "d.get('repo') == '$(cd "$T/subdir-repo" && pwd -P)'"
}
t "start --repo 指向仓库子目录时记成 git 根" subdir_repo_ok
t "start --repo 指向不存在的目录时点名路径" sh -c '
	out=$(cd "$1" && CLAUDE_CODE_SESSION_ID=missing-repo-session "$2" "$3" start --repo "$1/missing" execute 2>&1 || true)
	[ -n "$out" ] && printf "%s" "$out" | grep -qF "任务仓库不存在：$1/missing"' _ "$T/subdir-repo" "$BASH" "$ST"
t "未记录具体问题不能用 ask 绕过门禁" not stage ask '稍后再问'
stage ask '要采用方案二吗？' >/dev/null
previous=$(cat "$STATE")
t "有无关问号不能绕过门禁" blocks "$(stop_in false "$SID" '现在几点？')"
t "实际提出排队问题才允许中断" silent hook stop "$(stop_in false "$SID" '要采用方案二吗？')"
t "子代理命令不能清除主会话状态" not sh -c 'JSTACK_SUBAGENT_ID=child CLAUDE_CODE_SESSION_ID="$1" "$2" "$3" end' _ "$SID" "$BASH" "$ST"
t "子代理命令不能覆盖主会话路径" not sh -c 'JSTACK_SUBAGENT_ID=child CLAUDE_CODE_SESSION_ID="$1" "$2" "$3" start execute,verify' _ "$SID" "$BASH" "$ST"
t "被拒绝的子代理操作不改变主记录" test "$(cat "$STATE")" = "$previous"

stage enter verify >/dev/null
stage evidence 'npm test -> passed' >/dev/null
t "只有 verify 时不能冒充 review" blocks "$(stop_in)"
stage enter review >/dev/null
stage review finding F1 '原有并发写入有数据丢失风险' >/dev/null
stage review complete '发现 F1，等待修复' >/dev/null
t "未处置的 review finding 会阻止结束" not stage end
stage review resolution F1 fixed '增加锁与并发回归测试' >/dev/null
stage enter land >/dev/null
t "land commit 不存在的 SHA 在记录时就被拒" not stage land commit deadbeef
t "被拒的 land commit 不写记录" state_json_check "$STATE" 'd.get("land",{}).get("commit") != "deadbeef"'
cp "$STATE" "$STATE.tmp" && state_set_commit "$STATE" deadbeef
t "land commit 写了不存在的 SHA 会阻止 Stop" blocks "$(stop_in)"
t "land commit 写了不存在的 SHA 会阻止 end" not stage end
mv "$STATE.tmp" "$STATE"
# 不在当前 HEAD 历史里的提交对象：有 tree、有 commit 类型，但不是本次落地。
foreign=$(printf 'foreign\n' | git -C "$GATE_REPO" commit-tree "$(git -C "$GATE_REPO" rev-parse HEAD^{tree})")
t "land commit 不在当前分支历史时在记录时被拒" not stage land commit "$foreign"
t "被拒的异地 land commit 不写记录" state_json_check "$STATE" "d.get('land',{}).get('commit') != '$foreign'"
land_head=$(git -C "$GATE_REPO" rev-parse HEAD)
# 本地裸仓冒充 PR 的 head ref，避免测试联网；insteadOf 把 fixture 的 https remote 指到它。
PR_BARE="$T/gate-remote.git"
git clone -q --bare "$GATE_REPO" "$PR_BARE"
git -C "$PR_BARE" update-ref refs/pull/42/head "$land_head"
git -C "$GATE_REPO" config url."file://$PR_BARE".insteadOf https://github.com/example/fixture.git
stage land commit "$land_head" >/dev/null
cp "$STATE" "$STATE.tmp" && state_set_commit "$STATE" "$foreign"
t "门禁拒绝不在 HEAD 历史里的 land commit" blocks "$(stop_in)"
t "门禁拒绝不在 HEAD 历史里的 land commit 时 end 也停" not stage end
# 去掉 remote，排除“HEAD 不一致”分支，单独确认祖先关系本身在门禁里生效。
git -C "$GATE_REPO" remote remove origin
t "无 remote 时门禁仍按祖先关系拒绝异地 land commit" gate_says '不在当前 HEAD 的历史里'
git -C "$GATE_REPO" remote add origin https://github.com/example/fixture.git
mv "$STATE.tmp" "$STATE"
t "有 remote 但缺少 PR URL 会阻止 Stop" blocks "$(stop_in)"
t "有 remote 但缺少 PR URL 会阻止 end" not stage end
# PR 记录必须对应本地 HEAD；先造一个后续提交，验证 land pr 和门禁都会发现。
git -C "$GATE_REPO" commit -q --allow-empty -m ahead
t "land commit 之后 HEAD 前进时拒绝记录 PR" not stage land pr https://github.com/example/fixture/pull/42
t "被拒的 PR 不写记录" state_json_check "$STATE" '"https://github.com/example/fixture/pull/42" not in d.get("land",{}).get("prs",[])'
git -C "$GATE_REPO" reset -q --hard "$land_head"
# PR 的 head ref 与 land commit 不一致时必须拒绝记录。
git -C "$PR_BARE" update-ref refs/pull/42/head "$foreign"
t "PR head 不等于 land commit 时拒绝记录" not stage land pr https://github.com/example/fixture/pull/42
# PR ref 不存在（或不可读）同样拒绝，不能把没核实的 URL 记成凭据。
git -C "$PR_BARE" update-ref -d refs/pull/42/head
t "PR head ref 读不到时拒绝记录" not stage land pr https://github.com/example/fixture/pull/42
git -C "$PR_BARE" update-ref refs/pull/42/head "$land_head"
stage land pr https://github.com/example/fixture/pull/42 >/dev/null
t "verify、review、commit、PR 全齐后 Stop 放行" silent hook stop "$(stop_in)"
# PR 记录后若又产生提交，门禁不能继续放行。
git -C "$GATE_REPO" commit -q --allow-empty -m after-pr
t "land pr 记录后 HEAD 前进会阻止 end" not stage end
git -C "$GATE_REPO" reset -q --hard "$land_head"
t "verify、review、commit、PR 全齐后可结束" stage end
t "完成后状态文件被删除" test ! -e "$STATE"
unset JSTACK_REPO

RECHECK_STATE_DIR="$T/recheck-state"
new_recheck_fixture() {
	local repo=$1
	mkdir -p "$repo/src/one" "$repo/src/two" "$repo/api"
	git -C "$repo" init -q
	git -C "$repo" config user.name "jstack fixture"
	git -C "$repo" config user.email "jstack-fixture@example.test"
	git -C "$repo" config core.hooksPath /dev/null
	git -C "$repo" config commit.gpgsign false
	printf 'one baseline\n' >"$repo/src/one/item.txt"
	printf 'two baseline\n' >"$repo/src/two/item.txt"
	printf 'api baseline\n' >"$repo/api/contract.yaml"
	git -C "$repo" add src api
	git -C "$repo" commit -qm baseline
}
recheck_stage() {
	local repo=$1 sid=$2
	shift 2
	(cd "$repo" && CLAUDE_CODE_SESSION_ID="$sid" JSTACK_STATE_DIR="$RECHECK_STATE_DIR" "$BASH" "$ST" "$@")
}
recheck_path_is() {
	state_json_check "$RECHECK_STATE_DIR/$2" "','.join(d.get('path') or []) == '$3'"
}
recheck_stage_is() {
	state_json_check "$RECHECK_STATE_DIR/$2" "d.get('stage') == '$3'"
}
recheck_end_requires_review() {
	local out
	if out=$(recheck_stage "$1" "$2" end 2>&1); then return 1; fi
	printf '%s' "$out" | grep -qF 'review 缺少审查结论'
}
recheck_end_requires_verify() {
	local out
	if out=$(recheck_stage "$1" "$2" end 2>&1); then return 1; fi
	printf '%s' "$out" | grep -qF 'verify 缺少'
}
recheck_finish() {
	recheck_stage "$1" "$2" enter archive >/dev/null &&
		recheck_stage "$1" "$2" evidence 'archive done -> kept local' >/dev/null &&
		recheck_stage "$1" "$2" end >/dev/null &&
		[ ! -e "$RECHECK_STATE_DIR/$2" ]
}

MULTI_REPO="$T/recheck-multi"
MULTI_SID=recheck-multi
new_recheck_fixture "$MULTI_REPO"
recheck_stage "$MULTI_REPO" "$MULTI_SID" start --size S --ticket '#72' execute,verify,land,archive --recheck-size >/dev/null
printf 'one task change\n' >"$MULTI_REPO/src/one/item.txt"
git -C "$MULTI_REPO" add src/one/item.txt
git -C "$MULTI_REPO" commit -qm 'change src one'
printf 'two untracked task change\n' >"$MULTI_REPO/src/two/new.txt"
recheck_stage "$MULTI_REPO" "$MULTI_SID" enter verify --ticket '#72' >/dev/null
t "recheck-size：跨 src/one、src/two 的 commit 与 untracked 改动补 review" \
	recheck_path_is "$MULTI_REPO" "$MULTI_SID" 'execute,verify,review,land,archive'
t "自动补 review 后仍停在 verify" recheck_stage_is "$MULTI_REPO" "$MULTI_SID" verify
t "范围复核后运行记录保留 ticket 和新阶段路径" state_json_check \
	"$RECHECK_STATE_DIR/$MULTI_SID" 'd.get("ticket") == "#72" and d.get("path") == ["execute","verify","review","land","archive"]'
recheck_stage "$MULTI_REPO" "$MULTI_SID" enter verify >/dev/null
t "重复进入 verify 不重复插入 review" \
	recheck_path_is "$MULTI_REPO" "$MULTI_SID" 'execute,verify,review,land,archive'
rm -f "$MULTI_REPO/src/two/new.txt"
printf 'one small final change\n' >"$MULTI_REPO/src/one/item.txt"
recheck_stage "$MULTI_REPO" "$MULTI_SID" enter verify >/dev/null
t "实际改动缩小后保留已插入的 review" \
	recheck_path_is "$MULTI_REPO" "$MULTI_SID" 'execute,verify,review,land,archive'
recheck_stage "$MULTI_REPO" "$MULTI_SID" evidence 'fixture verify -> passed' >/dev/null
recheck_stage "$MULTI_REPO" "$MULTI_SID" enter review >/dev/null
t "缺少 review 结论时 stage.sh end 明确拒绝" \
	recheck_end_requires_review "$MULTI_REPO" "$MULTI_SID"
recheck_stage "$MULTI_REPO" "$MULTI_SID" review complete '回归检查完成' >/dev/null
recheck_stage "$MULTI_REPO" "$MULTI_SID" enter land >/dev/null
MULTI_HEAD=$(git -C "$MULTI_REPO" rev-parse HEAD)
recheck_stage "$MULTI_REPO" "$MULTI_SID" land commit "$MULTI_HEAD" >/dev/null
t "补齐 review 结论后可继续 archive 并结束" recheck_finish "$MULTI_REPO" "$MULTI_SID"

PREEXISTING_REPO="$T/recheck-preexisting"
PREEXISTING_SID=recheck-preexisting
new_recheck_fixture "$PREEXISTING_REPO"
printf 'edit made before task\n' >"$PREEXISTING_REPO/src/two/item.txt"
recheck_stage "$PREEXISTING_REPO" "$PREEXISTING_SID" start execute,verify,land,archive --recheck-size >/dev/null
printf 'one task change\n' >"$PREEXISTING_REPO/src/one/item.txt"
recheck_stage "$PREEXISTING_REPO" "$PREEXISTING_SID" enter verify >/dev/null
t "任务前 src/two 未提交编辑不影响 src/one 单模块短路径" \
	recheck_path_is "$PREEXISTING_REPO" "$PREEXISTING_SID" 'execute,verify,land,archive'

API_REPO="$T/recheck-api"
API_SID=recheck-api
new_recheck_fixture "$API_REPO"
recheck_stage "$API_REPO" "$API_SID" start execute,verify,land,archive --recheck-size >/dev/null
printf 'api task change\n' >"$API_REPO/api/contract.yaml"
git -C "$API_REPO" add api/contract.yaml
printf 'api baseline\n' >"$API_REPO/api/contract.yaml"
t "直接进入 land 也复核仅暂存的 API 变动并拒绝跳过 review" \
	not recheck_stage "$API_REPO" "$API_SID" enter land
t "仅暂存单个 api/ 路径改动也补 review" \
	recheck_path_is "$API_REPO" "$API_SID" 'execute,verify,review,land,archive'
t "未完成 review 时保持原阶段" recheck_stage_is "$API_REPO" "$API_SID" execute
t "land 被拒绝后运行记录仍保留新增的 review" state_json_check \
	"$RECHECK_STATE_DIR/$API_SID" 'd.get("stage") == "execute" and d.get("path") == ["execute","verify","review","land","archive"]'
# 越级不是“补一条 review 就够”：path 里的 verify 义务仍在，必须按当前代码树补凭据。
# 保留一个工作树改动，确保义务由代码树而不是仅由 scope 复核触发。
printf 'api task change\n' >"$API_REPO/api/contract.yaml"
recheck_stage "$API_REPO" "$API_SID" enter review >/dev/null
recheck_stage "$API_REPO" "$API_SID" review complete '回归检查完成' >/dev/null
t "越级只补 review 结论仍因缺 verify 不能 end" recheck_end_requires_verify "$API_REPO" "$API_SID"
t "越级被拒后停在 review，不丢已补的阶段" recheck_stage_is "$API_REPO" "$API_SID" review
recheck_stage "$API_REPO" "$API_SID" enter verify >/dev/null
recheck_stage "$API_REPO" "$API_SID" evidence 'fixture verify -> passed' >/dev/null
t "补齐当前代码树的 verify 后才能继续" recheck_stage "$API_REPO" "$API_SID" enter land

MANY_REPO="$T/recheck-many"
MANY_SID=recheck-many
new_recheck_fixture "$MANY_REPO"
recheck_stage "$MANY_REPO" "$MANY_SID" start execute,verify,land,archive --recheck-size >/dev/null
for name in a b c d; do printf 'new\n' >"$MANY_REPO/src/one/$name.txt"; done
recheck_stage "$MANY_REPO" "$MANY_SID" enter verify >/dev/null
t "同模块超过三个改动路径也补 review" \
	recheck_path_is "$MANY_REPO" "$MANY_SID" 'execute,verify,review,land,archive'

# #135: 改动决定义务。相对 start 的代码树有改动时，verify/review/land/archive 的凭据按内容算，
# 不按当前指针算：enter 回 clarify、沿用改码前的 verify、审查后改码、没有记录的 archive 都不能让 Stop 放行。
# 配了 verify.command 时回执按快照复用。assume-unchanged 会把改动从 status/diff 里藏起来，
# 快照必须再按工作树内容算一次，否则旧的成功回执会继续放行。
ASSUME_REPO="$T/assume-repo"
ASSUME_SID=assume-verify
export ASSUME_COUNTER="$T/assume-count"
mkdir -p "$ASSUME_REPO/.jstack" "$ASSUME_REPO/scripts"
git -C "$ASSUME_REPO" init -q
git -C "$ASSUME_REPO" config user.name "jstack fixture"
git -C "$ASSUME_REPO" config user.email "jstack-fixture@example.test"
git -C "$ASSUME_REPO" config commit.gpgsign false
printf '{"tracker":{"type":"local"},"verify":{"command":"./scripts/verify.sh"}}\n' \
	>"$ASSUME_REPO/.jstack/config.json"
printf 'pass\n' >"$ASSUME_REPO/checked.txt"
cat >"$ASSUME_REPO/scripts/verify.sh" <<'SH'
#!/bin/bash
printf 'run\n' >>"$ASSUME_COUNTER"
grep -qx pass checked.txt
SH
chmod +x "$ASSUME_REPO/scripts/verify.sh"
git -C "$ASSUME_REPO" add -A
git -C "$ASSUME_REPO" commit -qm baseline
assume_stage() { (cd "$ASSUME_REPO" && CLAUDE_CODE_SESSION_ID="$ASSUME_SID" JSTACK_STATE_DIR="$RECHECK_STATE_DIR" "$BASH" "$ST" "$@"); }
assume_stop() {
	(cd "$ASSUME_REPO" && printf '%s' "$(stop_in false "$ASSUME_SID")" |
		JSTACK_STATE_DIR="$RECHECK_STATE_DIR" "$BASH" "$H/stop.sh")
}
assume_count() { test "$(wc -l <"$ASSUME_COUNTER" | tr -d ' ')" = "$1"; }
assume_blocks() {
	local out
	out=$(assume_stop)
	valid_json "$out" && printf '%s' "$out" | grep -qF '"decision":"block"'
}
assume_stage start execute,verify >/dev/null
assume_stage enter verify >/dev/null
assume_stage evidence './scripts/verify.sh -> claimed pass' >/dev/null
t "配置 verify.command 时按快照执行一次" silent assume_stop
t "同一快照的成功回执可复用" silent assume_stop
t "复用回执不重复执行命令" assume_count 1
git -C "$ASSUME_REPO" update-index --assume-unchanged checked.txt
git -C "$ASSUME_REPO" update-index --skip-worktree checked.txt
printf 'fail\n' >"$ASSUME_REPO/checked.txt"
t "assume-unchanged 掩盖的改动让旧回执失效并拦下" assume_blocks
t "失效后按当前内容重新执行命令" assume_count 2
git -C "$ASSUME_REPO" update-index --no-assume-unchanged checked.txt
git -C "$ASSUME_REPO" update-index --no-skip-worktree checked.txt

CHANGED_REPO="$T/changed-repo"
changed_fixture() {
	local sid=$1 path=$2
	rm -rf "$CHANGED_REPO"
	new_recheck_fixture "$CHANGED_REPO"
	CHANGED_SID=$sid
	recheck_stage "$CHANGED_REPO" "$sid" start "$path" >/dev/null
}
changed_stage() { recheck_stage "$CHANGED_REPO" "$CHANGED_SID" "$@"; }
changed_stop() {
	(cd "$CHANGED_REPO" && printf '%s' "$(stop_in false "$CHANGED_SID")" |
		CLAUDE_CODE_SESSION_ID="$CHANGED_SID" JSTACK_STATE_DIR="$RECHECK_STATE_DIR" "$BASH" "$H/stop.sh")
}
changed_blocks() {
	local out
	out=$(changed_stop)
	valid_json "$out" && printf '%s' "$out" | grep -qF '"decision":"block"' &&
		printf '%s' "$out" | grep -qF 'jstack verify' && printf '%s' "$out" | grep -qF "$ST"
}
changed_end_says() {
	local out
	if out=$(changed_stage end 2>&1); then return 1; fi
	printf '%s' "$out" | grep -qF "$1"
}
changed_head() {
	git -C "$CHANGED_REPO" add -A
	git -C "$CHANGED_REPO" commit -qm 'task change' >/dev/null
	git -C "$CHANGED_REPO" rev-parse HEAD
}

changed_fixture changed-verify clarify,execute,verify,review,land,archive
printf 'task change\n' >"$CHANGED_REPO/src/one/item.txt"
changed_stage enter execute >/dev/null
changed_stage enter clarify >/dev/null
t "有改动时 enter 回 clarify 仍被 Stop 拦下" changed_blocks
t "有改动时 enter 回 clarify 仍不能 end" not changed_stage end
changed_stage enter execute >/dev/null
changed_stage evidence 'fixture verify -> ok' >/dev/null
t "有改动时 execute 的 evidence 不能冒充 verify" changed_blocks
changed_stage enter verify >/dev/null
changed_stage evidence 'fixture verify -> ok' >/dev/null
printf 'verify-time change\n' >>"$CHANGED_REPO/src/one/item.txt"
t "记录 verify 后改码，Stop 重新拦下" changed_blocks
t "end 指出 verify 证据已过期" changed_end_says 'verify 证据已过期'
changed_stage enter review >/dev/null
changed_stage review complete 'checked stale code' >/dev/null
t "verify 过期时 review 结论不能让 Stop 放行" changed_blocks
changed_stage enter verify >/dev/null
changed_stage evidence 'fixture verify -> ok' >/dev/null
changed_stage enter review >/dev/null
changed_stage review complete 'checked' >/dev/null
printf 'post-review change\n' >>"$CHANGED_REPO/src/one/item.txt"
t "审查后改码，Stop 重新拦下" changed_blocks
t "end 指出 review 结论已过期" changed_end_says 'review 结论已过期'
changed_stage enter verify >/dev/null
changed_stage evidence 'fixture verify -> ok' >/dev/null
changed_stage enter review >/dev/null
changed_stage review complete 'checked final code' >/dev/null
changed_stage enter land >/dev/null
changed_stage land commit "$(changed_head)" >/dev/null
changed_stage enter archive >/dev/null
t "没有 archive 记录时 Stop 拦下" changed_blocks
t "没有 archive 记录时 end 被拒" not changed_stage end
changed_stage evidence 'archive done -> kept local' >/dev/null
git -C "$CHANGED_REPO" update-index --assume-unchanged src/two/item.txt
printf 'hidden change\n' >>"$CHANGED_REPO/src/two/item.txt"
t "assume-unchanged 掩盖的改动仍让 Stop 拦下" changed_blocks
t "assume-unchanged 掩盖的改动仍不能 end" changed_end_says '已过期'
git -C "$CHANGED_REPO" update-index --no-assume-unchanged src/two/item.txt
git -C "$CHANGED_REPO" checkout -- src/two/item.txt
t "还原被掩盖的改动后 Stop 放行" silent changed_stop
git -C "$CHANGED_REPO" update-index --skip-worktree src/two/item.txt
printf 'hidden again\n' >>"$CHANGED_REPO/src/two/item.txt"
t "skip-worktree 掩盖的改动仍让 Stop 拦下" changed_blocks
git -C "$CHANGED_REPO" update-index --no-skip-worktree src/two/item.txt
git -C "$CHANGED_REPO" checkout -- src/two/item.txt
t "还原 skip-worktree 的改动后 Stop 放行" silent changed_stop
git -C "$CHANGED_REPO" update-index --skip-worktree src/two/item.txt
git -C "$CHANGED_REPO" update-index --assume-unchanged src/two/item.txt
printf 'hidden twice\n' >>"$CHANGED_REPO/src/two/item.txt"
t "同一文件两个标记都设置时改动仍让 Stop 拦下" changed_blocks
t "同一文件两个标记都设置时改动仍不能 end" changed_end_says '已过期'
git -C "$CHANGED_REPO" update-index --no-assume-unchanged src/two/item.txt
git -C "$CHANGED_REPO" update-index --no-skip-worktree src/two/item.txt
git -C "$CHANGED_REPO" checkout -- src/two/item.txt
t "清掉两个标记并还原后 Stop 放行" silent changed_stop
t "verify、review、land、archive 都对应当前代码树后 Stop 放行" silent changed_stop
t "凭据对应当前代码树后可结束" changed_stage end

changed_fixture sparse-exec clarify,execute
git -C "$CHANGED_REPO" sparse-checkout set --cone src/one >/dev/null 2>&1
t "只改稀疏检出范围不算代码改动" silent changed_stop
git -C "$CHANGED_REPO" rm --cached --sparse src/two/item.txt >/dev/null 2>&1
t "把没检出的路径移出索引也不算代码改动" silent changed_stop

changed_fixture changed-noreview execute,verify,review,land,archive
printf 'task change\n' >"$CHANGED_REPO/src/one/item.txt"
changed_stage enter verify >/dev/null
changed_stage evidence 'fixture verify -> ok' >/dev/null
changed_stage enter land >/dev/null
t "跳过 review 直接进 land，Stop 仍拦下" changed_blocks
t "跳过 review 直接进 land，end 被拒并点名 review" changed_end_says 'review 缺少审查结论'

changed_fixture changed-fakesha execute,verify,land
printf 'task change\n' >"$CHANGED_REPO/src/one/item.txt"
changed_stage enter verify >/dev/null
changed_stage evidence 'fixture verify -> ok' >/dev/null
changed_stage enter land >/dev/null
t "land commit 不存在的 SHA 在记录时就被拒" not changed_stage land commit deadbeef
# 大写也是同一个对象 id：git rev-parse 只输出小写，比较前要统一大小写。
t "大写完整 SHA 也能记录" changed_stage land commit "$(git -C "$CHANGED_REPO" rev-parse HEAD | tr 'a-f' 'A-F')"
git -C "$CHANGED_REPO" branch deadbeef HEAD
t "land commit 用同名分支冒充 SHA 在记录时被拒" not changed_stage land commit deadbeef
t "被拒的分支名没有写进记录" state_json_check "$RECHECK_STATE_DIR/$CHANGED_SID" 'd.get("land",{}).get("commit") != "deadbeef"'
git -C "$CHANGED_REPO" branch -D deadbeef >/dev/null
git -C "$CHANGED_REPO" tag -am fixture fixture-annotated HEAD
TAG_OBJECT=$(git -C "$CHANGED_REPO" rev-parse fixture-annotated)
t "land commit 用附注标签对象（解析出提交的 tag 对象）在记录时被拒" not changed_stage land commit "$TAG_OBJECT"
t "被拒的标签对象没有写进记录" state_json_check "$RECHECK_STATE_DIR/$CHANGED_SID" "d.get('land',{}).get('commit') != '$TAG_OBJECT'"
state_set_commit "$RECHECK_STATE_DIR/$CHANGED_SID" deadbeef
t "有改动时 land commit 不存在的 SHA 会阻止 Stop" changed_blocks
t "有改动时 land commit 不存在的 SHA 会阻止 end" not changed_stage end

[ "$fails" -eq 0 ]
