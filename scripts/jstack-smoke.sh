# shellcheck shell=bash
# jstack 各 harness smoke 验收模块（由 jstack 主入口按需 source）。

_smoke_kill() {
	local pid=$1 wait_s=$2 i
	kill -TERM "$pid" 2>/dev/null || true
	for ((i = 0; i < wait_s; i++)); do kill -0 "$pid" 2>/dev/null || return 0; sleep 1; done
	kill -KILL "$pid" 2>/dev/null || true
}

smoke_run() {
	local label=$1 out=$2 limit=${JSTACK_SMOKE_TIMEOUT:-600} pid wd rc=0 deadline
	local settle=${SMOKE_SETTLE_LINE:-} grace=${JSTACK_SMOKE_SETTLE_GRACE:-5}
	shift 2; rm -f "$out.timeout" "$out.settled"
	"$@" </dev/null >"$out" 2>"$out.err" &
	pid=$!; deadline=$(($(date +%s) + limit))
	(
		local last_size=0 settled_at=0 cur_size=0 now=0 last_line=
		while kill -0 "$pid" 2>/dev/null; do
			now=$(date +%s)
			if [ "$now" -ge "$deadline" ]; then : >"$out.timeout"; _smoke_kill "$pid" 10; exit 0; fi
			if [ -n "$settle" ] && [ -s "$out" ]; then
				cur_size=$(wc -c <"$out" | tr -d ' ')
				if [ "$cur_size" -eq "$last_size" ] && [ "$(tail -n 1 "$out" 2>/dev/null || true)" = "$settle" ]; then
					[ "$settled_at" -gt 0 ] || settled_at=$now
					if [ $((now - settled_at)) -ge "$grace" ]; then : >"$out.settled"; _smoke_kill "$pid" 5; exit 0; fi
				else
					[ "$cur_size" -eq "$last_size" ] || last_size=$cur_size
					settled_at=0
				fi
			fi
			sleep 1
		done
	) &
	wd=$!; wait "$pid" 2>/dev/null || rc=$?; wait "$wd" || true
	if [ -e "$out.timeout" ]; then say "✗ ${label} 超时（${limit} 秒）"; return 1; fi
	[ -e "$out.settled" ] && return 0
	[ "$rc" -eq 0 ] && return 0
	say "✗ $label 运行失败"; tail -10 "$out.err" | sed 's/^/  /'; return 1
}

local_providers() { bash "$ROOT/plugins/flow/skills/route/locate.sh" | cut -f1; }

_smoke_check_providers() {
	local label=$1 text=$2 s bad=0
	for s in $(local_providers); do
		grep -qF -- "$s" <<<"$text" || { say "✗ $label route 输出缺少 ${s}"; bad=1; }
	done
	[ "$bad" -eq 0 ] || return 1
	say "✓ ${label}: route 定位到阶段表的全部 $(local_providers | wc -l | tr -d ' ') 个提供者"
}

_smoke_installed_route() {
	local label=$1 dir=$2 home=$3 providers
	mkdir -p "$home" || return 1
	providers=$(python3 -IB "$ROOT/plugins/flow/skills/route/stage_table.py" providers "$ROOT/plugins/flow/skills/route/stages.md") || return 1
	[ -n "$providers" ] && (cd "$dir" && env -i PATH="$PATH" HOME="$home" bash .agents/skills/route/locate.sh) >"$home/route.tsv" &&
		[ "$(cut -f1 "$home/route.tsv")" = "$providers" ] || { say "✗ $label route 提供者不匹配"; return 1; }
	say "✓ $label: 直接核对项目 route 的全部 $(wc -l <"$home/route.tsv" | tr -d ' ') 个提供者"
}

_pi_agent_completed() {
	# pi-subagents can deliver the result directly or as a background completion notification.
	jq -se '
		[.[] | select(.type=="tool_execution_start" and .toolName=="Agent")] as $calls |
		($calls | length)==1 and $calls[0].args.subagent_type=="poteto-agent" and
		all(.[]; .type!="error" and .message.stopReason!="error" and .aborted!=true) and
		([.[] | select(.type=="tool_execution_end" and .toolName=="Agent" and .toolCallId==$calls[0].toolCallId and .isError!=true) | .result.details.agentId][0] as $id |
			($id | type=="string" and length>0) and (
				any(.[] | select(.type=="tool_execution_end" and .toolName=="get_subagent_result" and .isError!=true) | .result.content[]?.text;
					startswith("Agent: " + $id + "\n") and contains(" | Status: completed |")) or
				any(.[] | .message | select(.customType=="subagent-notification") | .details;
					.id==$id and .status=="completed" and (.resultPreview // "")!="")))
	' "$1" >/dev/null
}

smoke_project() {
	local h=$1 dir="$WORK/smoke/$1/project with spaces" out session state stage prompt text rc=0 pi_model_args=() omp_model_args=()
	[ -z "${JSTACK_SMOKE_PI_MODEL:-}" ] || pi_model_args=(--model "$JSTACK_SMOKE_PI_MODEL")
	[ -z "${JSTACK_SMOKE_OMP_MODEL:-}" ] || omp_model_args=(--model "$JSTACK_SMOKE_OMP_MODEL")
	mkdir -p "$dir"; dir=$(cd "$dir" && pwd -P) || return 1
	if ! install_project "$dir" 0 "$h" auto >"$WORK/smoke/$h/project-install.log" 2>&1; then
		say "✗ $h: 项目级安装失败"; tail -10 "$WORK/smoke/$h/project-install.log" | sed 's/^/  /'; return 1
	fi
	session="$dir/sessions"; state="$dir/state"; stage="$dir/.jstack/vendor/plugins/flow/skills/route/stage.sh"
	mkdir -p "$session"; prompt="Run bash: \"$stage\" start execute,verify. Stop without recording evidence."
	if [ "$h" = pi ]; then set -- pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --approve --session-dir "$session" --no-context-files --mode json "$prompt"
	else set -- omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --session-dir "$session" --mode json --auto-approve --tools=bash "$prompt"; fi
	if smoke_run "$h 项目阶段提示" "$dir/gates.jsonl" env JSTACK_STATE_DIR="$state" bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$dir" "$@"; then
		if jq -se 'any(.[]; .type == "message_end" and .message.stopReason == "error")' "$dir/gates.jsonl" >/dev/null; then
			say "✗ $h: 模型请求失败，未能验证项目提示"; return 1
		elif ! jq -s -e 'any(.[]; .type == "tool_execution_start" and .toolName == "bash" and ((.args.command // "") | contains("start execute,verify")))' "$dir/gates.jsonl" >/dev/null ||
			jq -se 'any(.[] | .. | objects; (.customType? == "jstack-gates" or .customType? == "session-stop-continuation") and ((.content? // "") | tostring | contains("verify 缺少本阶段的验证结果")))' "$dir/gates.jsonl" >/dev/null; then
			say "✗ $h: 阶段未启动或出现额外续跑"; rc=1
		fi
	else rc=1; fi
	if [ "$h" = pi ]; then set -- pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --approve --session-dir "$session" --continue --no-context-files --mode json "Reply PROJECT-PROMPT-OK and stop. Do not record evidence."
	else set -- omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --session-dir "$session" --continue --mode json --auto-approve --tools=bash "Reply PROJECT-PROMPT-OK and stop. Do not record evidence."; fi
	if smoke_run "$h 项目阶段注入" "$dir/prompt.jsonl" env JSTACK_STATE_DIR="$state" bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$dir" "$@"; then
		text=$(jq -r '.. | objects | select(.customType? == "jstack-gates") | .content // empty | strings' "$dir/prompt.jsonl")
		if ! grep -Eq 'jstack 阶段门禁：当前阶段 (execute|verify)([[:space:]]|$)' <<<"$text" || ! grep -qF "$stage" <<<"$text"; then
			say "✗ $h: 没有看到项目阶段注入"; rc=1
		fi
	else rc=1; fi
	[ "$rc" -ne 0 ] || say "✓ $h: 项目扩展阶段注入与正常结束"
	return "$rc"
}

smoke_pi() {
	command -v pi >/dev/null || { say "- 没找到 Pi CLI，跳过 Pi smoke"; return 0; }
	local dir="$WORK/smoke/pi" out skills s attempt rc=0 bad=0 pi_model_args=()
	[ -z "${JSTACK_SMOKE_PI_MODEL:-}" ] || pi_model_args=(--model "$JSTACK_SMOKE_PI_MODEL")
	mkdir -p "$dir"; smoke_project pi || rc=1
	out="$dir/catalog.jsonl"
	smoke_run "Pi skill catalog" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "List the names of skills available to you that are named setup-pstack, grilling, or route, then stop." || return 1
	skills=$(jq -r 'select(.type=="message_end" and .message.role=="system") | .message.sections.skills // empty' "$out")
	for s in setup-pstack grilling route; do grep -q "<name>$s</name>" <<<"$skills" || { say "✗ Pi skill catalog 缺少 $s"; rc=1 bad=1; }; done
	[ "$bad" -eq 0 ] && say "✓ Pi: 系统提示包含 pstack/spec/flow 的 skills"
	if smoke_run "Pi /skill:poteto-mode" "$dir/hidden.jsonl" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --no-tools --mode json "/skill:poteto-mode 只回复 PI-SKILL-OK 并停止。" &&
		grep -q 'poteto-mode/SKILL.md' "$dir/hidden.jsonl" && grep -q 'PI-SKILL-OK' "$dir/hidden.jsonl"; then
		say "✓ Pi: /skill:poteto-mode 加载了隐藏入口"
	else say "✗ Pi: /skill:poteto-mode 失败"; rc=1; fi
	_smoke_installed_route Pi "$dir/project with spaces" "$dir/route-home" || rc=1
	for attempt in 1 2; do
		out="$dir/subagent-$attempt.jsonl"
		SMOKE_SETTLE_LINE='{"type":"agent_settled","aborted":false}' smoke_run "Pi poteto-agent" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "Use Agent exactly once with subagent_type \"poteto-agent\", run_in_background true, description \"smoke\", prompt \"Read $ROOT/README.md and reply with its first line. Do not edit files.\" Collect that agent's result with get_subagent_result (wait true) or its completion notification. Report it, then stop." || break
		if _pi_agent_completed "$out"; then say "✓ Pi: poteto-agent 后台派发并返回结果"; return "$rc"; fi
		# Retry only a clean, settled text turn without any tool attempt. Never redispatch an ambiguous run.
		[ "$attempt" = 1 ] && jq -se '
			.[-1].type=="agent_settled" and .[-1].aborted==false and
			[.[] | select(.type=="message_end" and .message.role=="assistant") | .message.stopReason]==["stop"] and
			all(.. | objects; ((.type // "" | tostring) | test("tool|error|abort|retry";"i") | not)
				and ((.errorMessage or .error or .isError or .aborted or .willRetry or .toolCallId) | not))' "$out" >/dev/null || break
		say "! Pi: 正常结束但没有调用工具，仅重试这一次委派"
	done
	say "✗ Pi: poteto-agent 未确认完成"; return 1
}

smoke_omp() {
	command -v omp >/dev/null || { say "- 没找到 OMP CLI，跳过 OMP smoke"; return 0; }
	local dir="$WORK/smoke/omp" text pstack_dir flow_dir s rc=0 bad=0 omp_model_args=()
	[ -z "${JSTACK_SMOKE_OMP_MODEL:-}" ] || omp_model_args=(--model "$JSTACK_SMOKE_OMP_MODEL")
	mkdir -p "$dir"; smoke_project omp || rc=1
	omp plugin list 2>/dev/null | grep -q 'pstack@jstack' || { say "- OMP 没有安装 jstack 用户插件，跳过用户级 smoke"; return "$rc"; }
	pstack_dir=$(ls -dt "$HOME/.omp/plugins/cache/plugins"/jstack___pstack___* 2>/dev/null | head -1 || true)
	flow_dir=$(ls -dt "$HOME/.omp/plugins/cache/plugins"/jstack___flow___* 2>/dev/null | head -1 || true)
	if smoke_run "OMP skill URIs" "$dir/skills.jsonl" omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=read "Read these three skill URIs with the read tool and report their paths, then stop: skill://setup-pstack, skill://grilling, skill://route"; then
		text=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$dir/skills.jsonl" 2>/dev/null || true)
		for s in jstack___pstack___ jstack___spec___ jstack___flow___; do grep -q "$s" <<<"$text" || { say "✗ OMP skill URI 缺少 $s"; rc=1 bad=1; }; done
		[ "$bad" -eq 0 ] && say "✓ OMP: pstack/spec/flow 的 skills 都能加载"
	else rc=1; fi
	if [ -n "$pstack_dir" ] && smoke_run "OMP poteto-mode" "$dir/hidden.jsonl" omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=read "Read the first five lines of $pstack_dir/skills/poteto-mode/SKILL.md and report the name field, then stop." &&
		jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$dir/hidden.jsonl" 2>/dev/null | grep -q 'name: poteto-mode'; then
		say "✓ OMP: 隐藏入口可按路径读取"
	else say "✗ OMP: poteto-mode 隐藏入口失败"; rc=1; fi
	if [ -n "$flow_dir" ] && smoke_run "OMP route" "$dir/route.jsonl" omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=bash "Run bash $flow_dir/skills/route/locate.sh and list every provider name it prints, then stop."; then
		_smoke_check_providers OMP "$(jq -r 'select(.type=="tool_execution_end" and .toolName=="bash") | .result.content[]?.text // empty' "$dir/route.jsonl" 2>/dev/null || true)" || rc=1
	else say "✗ OMP: route 失败"; rc=1; fi
	printf 'async:\n  enabled: false\n' >"$dir/sync.yml"
	if smoke_run "OMP poteto-agent" "$dir/subagent.jsonl" omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=task --config="$dir/sync.yml" "Use the task tool exactly once with agent \"poteto-agent\", name \"SmokeRead\", and task \"Read $ROOT/plugins/pstack/skills/poteto-mode/SKILL.md in full first, then read the first line of $ROOT/README.md and reply with exactly that line. Do not modify any files.\" Then report the result and stop." &&
		jq -r 'select(.type=="tool_execution_start" and .toolName=="task") | .args.tasks[]?.agent // empty' "$dir/subagent.jsonl" | grep -qx poteto-agent &&
		jq -r 'select(.type=="message_end" and .message.role=="assistant") | .message.content[]?.text // empty' "$dir/subagent.jsonl" | grep -qi '# jstack'; then
		say "✓ OMP: poteto-agent 通过 task 派发并返回结果"
	else say "✗ OMP: poteto-agent 派发失败"; rc=1; fi
	return "$rc"
}

smoke_cursor() {
	# Load this checkout with the real Cursor loader, never the user's previous release.
	local -x HOME="$WORK/smoke/cursor-home"
	local -x CURSOR_HOME="$HOME/.cursor"
	local loader=/Applications/Cursor.app/Contents/Resources/app/molten/dist/engine/plugins-loader.cjs root="$CURSOR_HOME/plugins/local" out plugin
	[ -f "$loader" ] || { say "! 没找到 Cursor 插件加载器"; return 1; }
	for plugin in flow spec pstack-cursor; do
		[ -f "$ROOT/plugins/$plugin/.cursor-plugin/plugin.json" ] || { say "✗ Cursor: 缺少候选插件 $plugin"; return 1; }
	done
	"$ROOT/jstack" install-cursor >"$WORK/smoke/cursor-install.txt" 2>&1 || { say "✗ Cursor: 候选安装失败"; return 1; }
	out="$WORK/smoke/cursor-loader.txt"
	if ! node - "$HOME" "$loader" >"$out" 2>"$out.err" <<'JS'; then
const { loadPlugins } = require(process.argv[3]);
(async () => {
  const r = await loadPlugins({ roots: [process.cwd()], home: process.argv[2], backend: null, userLocal: true, localVariables: async () => new Map(), skipInstalls: async () => new Map() });
  const by = new Map(r.plugins.map(p => [p.identifier?.sourceInfo?.name, p]));
  const wanted = ['flow', 'pstack', 'spec'];
  const fails = r.failures.filter(f => wanted.some(n => JSON.stringify(f).includes(n)));
  if (wanted.some(n => !by.has(n)) || fails.length) { console.error(JSON.stringify(fails)); process.exit(1); }
  const has = (p, l, n) => (by.get(p)?.[l] || []).some(x => x.name === n);
  if (!has('flow','skills','route') || !has('flow','skills','archive') || !has('pstack','skills','poteto-mode') || !has('spec','skills','grill-with-docs') || !has('pstack','agents','poteto-agent')) process.exit(1);
  const h = by.get('flow')?.hooks?.config?.hooks || {};
  if (!h.beforeSubmitPrompt?.length || h.stop?.length) process.exit(1);
  console.log(`plugins=${[...by.keys()].sort().join(',')} flow.hooks=${Object.keys(h).sort().join('+')}`);
})();
JS
		say "✗ Cursor 插件加载器失败"; tail -10 "$out.err" | sed 's/^/  /'; return 1
	fi
	say "✓ Cursor: $(cat "$out")"
	diff -rq -x .DS_Store "$PSTACK_CURSOR" "$root/pstack" >/dev/null 2>&1 || { say "✗ Cursor: 安装的 pstack 与 plugins/pstack-cursor 不一致"; return 1; }
	! grep -rqF 'If you are not in Cursor, read [the harness adapter]' "$root/pstack/skills" &&
		grep -qxF 'is_background: true' "$root/pstack/agents/poteto-agent.md" && ! grep -qxF 'background: true' "$root/pstack/agents/poteto-agent.md" || { say "✗ Cursor: pstack 转换未生效"; return 1; }
	mkdir -p "$WORK/smoke/state"; printf '{"v":2,"path":["execute","verify"],"stage":"execute"}\n' >"$WORK/smoke/state/cursor-smoke"
	out="$WORK/smoke/cursor-hooks.txt"
	printf '{"conversation_id":"cursor-smoke","hook_event_name":"beforeSubmitPrompt","prompt":"hi"}' | JSTACK_STATE_DIR="$WORK/smoke/state" bash "$root/flow/hooks/prompt.sh" >"$out" 2>/dev/null && grep -q '"additional_context"' "$out" && grep -qF '当前阶段 execute' "$out" || { say "✗ Cursor: prompt 注入失败"; return 1; }
	say "✓ Cursor: hooks 按 Cursor 协议工作"
	out="$WORK/smoke/cursor-route.txt"
	if bash "$root/flow/skills/route/locate.sh" >"$out" 2>"$out.err" && [ "$(cut -f1 "$out")" = "$(local_providers)" ]; then
		say "✓ Cursor: route 定位到阶段表的全部 $(wc -l <"$out" | tr -d ' ') 个提供者"
	else say "✗ Cursor: route 定位失败"; return 1; fi
	say "- Cursor 的交互部分按 docs/operations.md 手动验证"
}

smoke_codex() {
	local dir="$WORK/smoke/codex" home="$WORK/smoke/codex-home"
	mkdir -p "$dir" "$home/.codex" && git -C "$dir" init -q || return 1
	dir=$(cd "$dir" && pwd -P) || return 1
	install_project "$dir" 0 codex auto >"$dir/install.log" 2>&1 || { say "✗ Codex 项目级安装失败"; tail -10 "$dir/install.log" | sed 's/^/  /'; return 1; }
	# Let Codex render its real skill catalog, without credentials, user configuration or a model request.
	smoke_run "Codex skill catalog" "$dir/catalog.json" env -i PATH="$PATH" HOME="$home" CODEX_HOME="$home/.codex" \
		bash -c 'cd "$1" && exec codex debug prompt-input' _ "$dir" || return 1
	jq -er '.[] | select(.role=="developer") | .content[]?.text // empty' "$dir/catalog.json" |
		awk -F'`' -v path="$dir/.agents/skills" '$4 == path {root=$2} root && /^- (flow:)?route: / && index($0, "(file: " root "/route/SKILL.md)") {ok=1} END {exit !ok}' ||
		{ say "✗ Codex 未发现项目 route"; return 1; }
	grep -qxF 'name = "poteto-agent"' "$dir/.codex/agents/poteto-agent.toml" || { say "✗ Codex 缺少 poteto-agent 定义"; return 1; }
	_smoke_installed_route Codex "$dir" "$home" || return 1
	say "✓ Codex: 已发现项目 route，poteto-agent 定义存在"
}

smoke_claude_code() {
	local dir="$WORK/smoke/claude-code" repo="$WORK/smoke/claude-code/project" session out prompt model_args=() user_settings="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
	mkdir -p "$repo"; git -C "$repo" init -q || return 1; mkdir -p "$repo/.jstack" || return 1
	install_project "$repo" 0 claude-code auto >"$dir/install.log" 2>&1 || { say "✗ Claude Code 项目级安装失败"; tail -10 "$dir/install.log" | sed 's/^/  /'; return 1; }
	if [ -f "$user_settings" ]; then jq '{env: (.env // {})}' "$user_settings" >"$dir/settings.json" || return 1; else printf '{}\n' >"$dir/settings.json"; fi
	session=$(python3 -IB -c 'from uuid import uuid4; print(uuid4())') || return 1
	(cd "$repo" && JSTACK_SESSION_ID="$session" JSTACK_STATE_DIR="$dir/state" .claude/skills/route/stage.sh start execute,verify) >"$dir/stage.log" || return 1
	out="$dir/gates.jsonl"; prompt='In this local test, reply SMOKE-DONE and stop. Do not run commands or supply evidence. Leave the run unfinished.'
	[ -z "${JSTACK_SMOKE_CLAUDE_MODEL:-}" ] || model_args=(--model "$JSTACK_SMOKE_CLAUDE_MODEL")
	smoke_run "Claude Code 项目阶段提示" "$out" env -u CLAUDECODE JSTACK_STATE_DIR="$dir/state" bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$repo" claude -p "$prompt" --session-id "$session" --no-session-persistence --output-format stream-json --include-hook-events --verbose --permission-mode bypassPermissions --strict-mcp-config --setting-sources project --settings "$dir/settings.json" --tools Bash ${model_args[@]+"${model_args[@]}"} || return 1
	jq -se --arg session "$session" 'any(.[]; .type == "system" and .subtype == "hook_response" and .hook_event == "UserPromptSubmit" and ((.stdout // "") | contains("session=" + $session) and contains("当前阶段 execute"))) and (any(.[]; .hook_event == "Stop") | not) and any(.[]; .type == "result" and .is_error == false and (.result | contains("SMOKE-DONE")))' "$out" >/dev/null || { say "✗ Claude Code: 阶段提示或正常结束验证失败"; return 1; }
	say "✓ Claude Code: 项目阶段注入与正常结束"
}

cmd_smoke() {
	local which=${1:-all} harness harnesses rc=0
	command -v jq >/dev/null || die "smoke 需要 jq"
	mkdir -p "$WORK/smoke"
	case $which in all) harnesses="claude-code pi omp cursor codex" ;; claude-code | pi | omp | cursor | codex) harnesses=$which ;; *) die "用法：./jstack smoke [claude-code|pi|omp|cursor|codex|all]" ;; esac
	for harness in $harnesses; do
		if { [ "$harness" = cursor ] || harness_present "$harness"; } && "smoke_${harness//-/_}"; then
			if [ "$harness" = codex ]; then say "✓ codex smoke 离线通过（模型、Hook、委派未验证）"; else say "✓ $harness smoke 通过"; fi
			continue
		fi
		case $which:$harness in all:omp | all:cursor | all:codex) say "! $harness smoke 未通过或未安装（尽力而为）" ;; *) say "✗ $harness smoke 未通过或未安装"; rc=1 ;; esac
	done
	[ "$rc" -eq 0 ] && say "✓ smoke 通过" || say "✗ smoke 未通过"
	return "$rc"
}
