# shellcheck shell=bash
# jstack 各 harness 个人安装与发现 smoke 验收模块（由 jstack 主入口按需 source）。

harness_present() {
	case $1 in
	claude-code) command -v claude >/dev/null 2>&1 ;;
	pi) command -v pi >/dev/null 2>&1 ;;
	omp) command -v omp >/dev/null 2>&1 ;;
	cursor) command -v cursor >/dev/null 2>&1 || [ -d "${CURSOR_HOME:-$HOME/.cursor}" ] || [ -d /Applications/Cursor.app ] ;;
	codex) command -v codex >/dev/null 2>&1 ;;
	*) return 1 ;;
	esac
}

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
		local last_size=0 settled_at=0 cur_size=0 now=0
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

_smoke_make_clean_repo() {
	local dir=$1
	mkdir -p "$dir"
	git -C "$dir" -c init.defaultBranch=main init -q || return 1
	git -C "$dir" config user.name Smoke
	git -C "$dir" config user.email smoke@example.com
	printf '# demo\n' >"$dir/README.md"
	git -C "$dir" add README.md
	git -C "$dir" commit -qm init
}

_smoke_check_clean_repo() {
	local label=$1 repo=$2
	if [ -n "$(git -C "$repo" status --porcelain)" ]; then
		say "✗ ${label}: 业务仓库被改动"
		return 1
	fi
	"$ROOT/jstack" doctor --repo "$repo" >/dev/null || { say "✗ ${label}: doctor --repo 检查失败"; return 1; }
	say "✓ ${label}: 业务仓库零差异，无受管入口"
}

_smoke_personal_lifecycle() {
	local label=$1 harness=$2 log=$3
	"$ROOT/jstack" install --harness "$harness" --plugins flow,spec,pstack >"$log.install" 2>&1 || { say "✗ ${label}: 个人安装失败"; tail -10 "$log.install" | sed 's/^/  /'; return 1; }
	"$ROOT/jstack" install --harness "$harness" --plugins flow,spec,pstack >"$log.reinstall" 2>&1 || { say "✗ ${label}: 重复安装失败"; tail -10 "$log.reinstall" | sed 's/^/  /'; return 1; }
	grep -q '无变化' "$log.reinstall" || { say "✗ ${label}: 重复安装未保持无变化"; cat "$log.reinstall" | sed 's/^/  /'; return 1; }
	"$ROOT/jstack" doctor --harness "$harness" --json >"$log.doctor" 2>&1 || { say "✗ ${label}: doctor --harness 失败"; cat "$log.doctor" | sed 's/^/  /'; return 1; }
	jq -e '.ok == true and (.plugins.flow.state == "discovered") and (.plugins.spec.state == "discovered") and (.plugins.pstack.state == "discovered") and (.plugins.flow.runtime_verification == "unverified")' "$log.doctor" >/dev/null || { say "✗ ${label}: doctor 状态不符合预期"; cat "$log.doctor" | sed 's/^/  /'; return 1; }
	say "✓ ${label}: 个人安装、幂等重装与 doctor --harness 通过"
}

_pi_agent_completed() {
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

smoke_pi() {
	command -v pi >/dev/null || { say "- 没找到 Pi CLI，跳过 Pi smoke"; return 0; }
	local orig_pi_dir="${PI_CODING_AGENT_DIR:-${PI_AGENT_DIR:-$HOME/.pi/agent}}" f seeded_subagents=0 seeded_model=
	local -x HOME="$WORK/smoke/pi-home"
	local -x PI_CODING_AGENT_DIR="$HOME/.pi/agent"
	local -x PI_AGENT_DIR="$PI_CODING_AGENT_DIR"
	local dir="$WORK/smoke/pi" repo="$WORK/smoke/pi/project with spaces" out skills s attempt rc=0 bad=0 pi_model_args=()
	[ -z "${JSTACK_SMOKE_PI_MODEL:-}" ] || pi_model_args=(--model "$JSTACK_SMOKE_PI_MODEL")
	mkdir -p "$dir" "$PI_CODING_AGENT_DIR"
	for f in auth.json models.json models-store.json; do
		if [ -f "$orig_pi_dir/$f" ]; then
			(umask 077 && cp "$orig_pi_dir/$f" "$PI_CODING_AGENT_DIR/$f") || return 1
		fi
	done
	if [ -d "$orig_pi_dir/npm/node_modules/@tintinweb/pi-subagents" ]; then
		ln -s "$orig_pi_dir/npm" "$PI_CODING_AGENT_DIR/npm" || return 1
	fi
	if [ -f "$orig_pi_dir/settings.json" ]; then
		(umask 077 && jq '{defaultProvider, defaultModel, defaultThinkingLevel, packages: [(.packages // [])[] | select(type == "string" and test("^npm:@tintinweb/pi-subagents"))]} | with_entries(select(.value != null))' "$orig_pi_dir/settings.json" >"$PI_CODING_AGENT_DIR/settings.json") || return 1
		jq -e 'any((.packages // [])[]; type == "string" and test("^npm:@tintinweb/pi-subagents"))' "$PI_CODING_AGENT_DIR/settings.json" >/dev/null 2>&1 && seeded_subagents=1 || true
		seeded_model=$(jq -r '.defaultModel // empty' "$PI_CODING_AGENT_DIR/settings.json")
	fi
	_smoke_make_clean_repo "$repo" || return 1
	(cd "$repo" && _smoke_personal_lifecycle Pi pi "$dir/pi") || return 1
	_smoke_check_clean_repo Pi "$repo" || return 1
	out="$dir/catalog.jsonl"
	smoke_run "Pi skill catalog" "$out" bash -c 'cd "$1" && shift && exec pi "$@"' _ "$repo" -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "List the names of skills available to you that are named setup-pstack, grilling, or route, then stop." || return 1
	skills=$(jq -r 'select(.type=="message_end" and .message.role=="system") | .message.sections.skills // empty' "$out")
	for s in setup-pstack grilling route; do grep -q "<name>$s</name>" <<<"$skills" || { say "✗ Pi skill catalog 缺少 $s"; rc=1 bad=1; }; done
	[ "$bad" -eq 0 ] && say "✓ Pi: 个人安装插件暴露 pstack/spec/flow skills"
	if smoke_run "Pi /skill:poteto-mode" "$dir/hidden.jsonl" bash -c 'cd "$1" && shift && exec pi "$@"' _ "$repo" -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --no-tools --mode json "/skill:poteto-mode 只回复 PI-SKILL-OK 并停止。" &&
		grep -q 'poteto-mode/SKILL.md' "$dir/hidden.jsonl" && grep -q 'PI-SKILL-OK' "$dir/hidden.jsonl"; then
		say "✓ Pi: /skill:poteto-mode 加载正常"
	else say "✗ Pi: /skill:poteto-mode 失败"; rc=1; fi
	for attempt in 1 2; do
		out="$dir/subagent-$attempt.jsonl"
		SMOKE_SETTLE_LINE='{"type":"agent_settled","aborted":false}' smoke_run "Pi poteto-agent" "$out" bash -c 'cd "$1" && shift && exec pi "$@"' _ "$repo" -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "Use Agent exactly once with subagent_type \"poteto-agent\", run_in_background true, description \"smoke\", prompt \"Read $ROOT/README.md and reply with its first line. Do not edit files.\" Collect that agent's result with get_subagent_result (wait true) or its completion notification. Report it, then stop." || break
		if _pi_agent_completed "$out"; then say "✓ Pi: poteto-agent 后台派发并返回结果"; break; fi
		[ "$attempt" = 1 ] && jq -se '
			.[-1].type=="agent_settled" and .[-1].aborted==false and
			[.[] | select(.type=="message_end" and .message.role=="assistant") | .message.stopReason]==["stop"] and
			all(.. | objects; ((.type // "" | tostring) | test("tool|error|abort|retry";"i") | not)
				and ((.errorMessage or .error or .isError or .aborted or .willRetry or .toolCallId) | not))' "$out" >/dev/null || { rc=1; break; }
		say "! Pi: 正常结束但没有调用工具，仅重试这一次委派"
	done
	"$ROOT/jstack" uninstall --harness pi --plugins flow,spec,pstack >"$dir/uninstall.log" 2>&1 || { say "✗ Pi: 个人卸载失败"; rc=1; }
	if [ "$seeded_subagents" -eq 1 ]; then
		jq -e 'any((.packages // [])[]; type == "string" and test("^npm:@tintinweb/pi-subagents"))' "$PI_CODING_AGENT_DIR/settings.json" >/dev/null || { say "✗ Pi: 卸载未保留原有 pi-subagents"; rc=1; }
	fi
	if [ -n "$seeded_model" ]; then
		jq -e --arg m "$seeded_model" '.defaultModel == $m' "$PI_CODING_AGENT_DIR/settings.json" >/dev/null || { say "✗ Pi: 卸载未保留原有 defaultModel"; rc=1; }
	fi
	_smoke_check_clean_repo Pi "$repo" || rc=1
	return "$rc"
}

smoke_omp() {
	command -v omp >/dev/null || { say "- 没找到 OMP CLI，跳过 OMP smoke"; return 0; }
	local -x HOME="$WORK/smoke/omp-home"
	local -x OMP_PLUGINS_DIR="$HOME/.omp/plugins"
	local dir="$WORK/smoke/omp" repo="$WORK/smoke/omp/project with spaces" text pstack_dir s rc=0 bad=0 omp_model_args=()
	[ -z "${JSTACK_SMOKE_OMP_MODEL:-}" ] || omp_model_args=(--model "$JSTACK_SMOKE_OMP_MODEL")
	mkdir -p "$dir" "$OMP_PLUGINS_DIR"
	_smoke_make_clean_repo "$repo" || return 1
	(cd "$repo" && _smoke_personal_lifecycle OMP omp "$dir/omp") || return 1
	_smoke_check_clean_repo OMP "$repo" || return 1
	pstack_dir=$(ls -dt "$OMP_PLUGINS_DIR/cache/plugins"/jstack___pstack___* 2>/dev/null | head -1 || true)
	if smoke_run "OMP skill URIs" "$dir/skills.jsonl" bash -c 'cd "$1" && shift && exec omp "$@"' _ "$repo" -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=read "Read these three skill URIs with the read tool and report their paths, then stop: skill://setup-pstack, skill://grilling, skill://route"; then
		text=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$dir/skills.jsonl" 2>/dev/null || true)
		for s in jstack___pstack___ jstack___spec___ jstack___flow___; do grep -q "$s" <<<"$text" || { say "✗ OMP skill URI 缺少 $s"; rc=1 bad=1; }; done
		[ "$bad" -eq 0 ] && say "✓ OMP: pstack/spec/flow 的 skills 都能加载"
	else rc=1; fi
	if [ -n "$pstack_dir" ] && smoke_run "OMP poteto-mode" "$dir/hidden.jsonl" bash -c 'cd "$1" && shift && exec omp "$@"' _ "$repo" -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=read "Read the first five lines of $pstack_dir/skills/poteto-mode/SKILL.md and report the name field, then stop." &&
		jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$dir/hidden.jsonl" 2>/dev/null | grep -q 'name: poteto-mode'; then
		say "✓ OMP: poteto-mode 可按路径读取"
	else say "✗ OMP: poteto-mode 读取失败"; rc=1; fi
	"$ROOT/jstack" uninstall --harness omp --plugins flow,spec,pstack >"$dir/uninstall.log" 2>&1 || { say "✗ OMP: 个人卸载失败"; rc=1; }
	_smoke_check_clean_repo OMP "$repo" || rc=1
	return "$rc"
}

smoke_cursor() {
	local -x HOME="$WORK/smoke/cursor-home"
	local -x CURSOR_HOME="$HOME/.cursor"
	local -x CURSOR_PLUGINS_DIR="$CURSOR_HOME/plugins"
	local loader=/Applications/Cursor.app/Contents/Resources/app/molten/dist/engine/plugins-loader.cjs
	local root="$CURSOR_PLUGINS_DIR/local" dir="$WORK/smoke/cursor" repo="$WORK/smoke/cursor/repo" out
	[ -f "$loader" ] || { say "! 没找到 Cursor 插件加载器"; return 1; }
	mkdir -p "$dir"
	_smoke_make_clean_repo "$repo" || return 1
	(cd "$repo" && _smoke_personal_lifecycle Cursor cursor "$dir/cursor") || return 1
	_smoke_check_clean_repo Cursor "$repo" || return 1
	out="$dir/cursor-loader.txt"
	if ! node - "$HOME" "$loader" "$repo" >"$out" 2>"$out.err" <<'JS'; then
const { loadPlugins } = require(process.argv[3]);
(async () => {
  const r = await loadPlugins({ roots: [process.argv[4]], home: process.argv[2], backend: null, userLocal: true, localVariables: async () => new Map(), skipInstalls: async () => new Map() });
  const by = new Map(r.plugins.map(p => [p.identifier?.sourceInfo?.name, p]));
  const wanted = ['flow', 'pstack', 'spec'];
  const fails = r.failures.filter(f => wanted.some(n => JSON.stringify(f).includes(n)));
  if (wanted.some(n => !by.has(n)) || fails.length) { console.error(JSON.stringify(fails)); process.exit(1); }
  const has = (p, l, n) => (by.get(p)?.[l] || []).some(x => x.name === n);
  if (!has('flow','skills','route') || !has('flow','skills','verify') || !has('flow','skills','archive') || !has('pstack','skills','poteto-mode') || !has('spec','skills','grill-with-docs') || !has('pstack','agents','poteto-agent')) process.exit(1);
  console.log(`plugins=${[...by.keys()].sort().join(',')}`);
})();
JS
		say "✗ Cursor 插件加载器失败"; tail -10 "$out.err" | sed 's/^/  /'; return 1
	fi
	say "✓ Cursor: $(cat "$out")"
	diff -rq -x .DS_Store "$PSTACK_CURSOR" "$root/pstack" >/dev/null 2>&1 || { say "✗ Cursor: 安装的 pstack 与 plugins/pstack-cursor 不一致"; return 1; }
	! grep -rqF 'If you are not in Cursor, read [the harness adapter]' "$root/pstack/skills" &&
		grep -qxF 'is_background: true' "$root/pstack/agents/poteto-agent.md" && ! grep -qxF 'background: true' "$root/pstack/agents/poteto-agent.md" || { say "✗ Cursor: pstack 转换未生效"; return 1; }
	"$ROOT/jstack" uninstall --harness cursor --plugins flow >"$dir/uninstall-flow.log" 2>&1 || { say "✗ Cursor: 部分卸载 flow 失败"; return 1; }
	[ ! -e "$root/flow" ] && [ -d "$root/spec" ] && [ -d "$root/pstack" ] || { say "✗ Cursor: 部分卸载影响了他插件"; return 1; }
	"$ROOT/jstack" uninstall --harness cursor --plugins spec,pstack >"$dir/uninstall-rest.log" 2>&1 || { say "✗ Cursor: 卸载剩余插件失败"; return 1; }
	_smoke_check_clean_repo Cursor "$repo" || return 1
	say "- Cursor 的交互部分按 docs/operations.md 手动验证"
}

smoke_codex() {
	local dir="$WORK/smoke/codex" repo="$WORK/smoke/codex/repo" home="$WORK/smoke/codex-home"
	mkdir -p "$dir" "$home/.codex"
	_smoke_make_clean_repo "$repo" || return 1
	(
		export HOME="$home" CODEX_HOME="$home/.codex"
		cd "$repo"
		_smoke_personal_lifecycle Codex codex "$dir/codex"
	) || return 1
	_smoke_check_clean_repo Codex "$repo" || return 1
	smoke_run "Codex skill catalog" "$dir/catalog.json" env -i PATH="$PATH" HOME="$home" CODEX_HOME="$home/.codex" \
		bash -c 'cd "$1" && exec codex debug prompt-input' _ "$repo" || return 1
	local missing
	missing=$(jq -er '.[] | select(.role=="developer") | .content[]?.text // empty' "$dir/catalog.json" |
		awk -v want="flow:route flow:verify flow:archive pstack:poteto-mode pstack:interrogate pstack:tdd pstack:blast-radius pstack:why pstack:how pstack:figure-it-out spec:grilling spec:domain-modeling" '
			BEGIN { n = split(want, w, " ") }
			/^## Skills$/ { in_s = 1; next }
			in_s && /^## / { in_s = 0 }
			in_s {
				for (i = 1; i <= n; i++) {
					if ($0 ~ ("^- " w[i] ":")) seen[w[i]] = 1
				}
			}
			END {
				for (i = 1; i <= n; i++) if (!seen[w[i]]) out = (out ? out " " : "") w[i]
				if (out) { print out; exit 1 }
			}') ||
		{ say "✗ Codex 未从个人插件缓存发现技能：${missing:-flow:route}"; return 1; }
	(
		export HOME="$home" CODEX_HOME="$home/.codex"
		"$ROOT/jstack" uninstall --harness codex --plugins flow,spec,pstack >"$dir/uninstall.log" 2>&1
	) || { say "✗ Codex: 个人卸载失败"; return 1; }
	_smoke_check_clean_repo Codex "$repo" || return 1
	say "✓ Codex: 个人插件缓存发现 12 个隐式可见技能，业务仓零改动"
}

smoke_claude_code() {
	local orig_claude_cfg="${CLAUDE_CONFIG_DIR:-$HOME/.claude}" seeded_env= seeded_model=
	local -x HOME="$WORK/smoke/claude-home"
	local -x CLAUDE_CONFIG_DIR="$HOME/.claude"
	local dir="$WORK/smoke/claude-code" repo="$WORK/smoke/claude-code/project" out prompt model_args=()
	mkdir -p "$dir" "$CLAUDE_CONFIG_DIR"
	if [ -f "$orig_claude_cfg/settings.json" ]; then
		(umask 077 && jq '{env: (.env // {})} + (if .model then {model: .model} else {} end)' "$orig_claude_cfg/settings.json" >"$CLAUDE_CONFIG_DIR/settings.json") || return 1
		seeded_env=$(jq -c '.env // {}' "$CLAUDE_CONFIG_DIR/settings.json")
		seeded_model=$(jq -r '.model // empty' "$CLAUDE_CONFIG_DIR/settings.json")
	fi
	_smoke_make_clean_repo "$repo" || return 1
	(cd "$repo" && _smoke_personal_lifecycle "Claude Code" claude-code "$dir/claude") || return 1
	_smoke_check_clean_repo "Claude Code" "$repo" || return 1
	out="$dir/run.jsonl"; prompt='In this local test, reply SMOKE-DONE and stop. Do not run commands.'
	[ -z "${JSTACK_SMOKE_CLAUDE_MODEL:-}" ] || model_args=(--model "$JSTACK_SMOKE_CLAUDE_MODEL")
	smoke_run "Claude Code 个人插件" "$out" env -u CLAUDECODE bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$repo" claude -p "$prompt" --no-session-persistence --output-format stream-json --verbose --permission-mode bypassPermissions --strict-mcp-config --tools "" ${model_args[@]+"${model_args[@]}"} || return 1
	jq -se 'any(.[]; .type == "result" and .is_error == false and (.result | contains("SMOKE-DONE")))' "$out" >/dev/null || { say "✗ Claude Code: 基础会话验证失败"; return 1; }
	"$ROOT/jstack" uninstall --harness claude-code --plugins flow,spec,pstack >"$dir/uninstall.log" 2>&1 || { say "✗ Claude Code: 个人卸载失败"; return 1; }
	if [ -n "$seeded_env" ]; then
		jq -e --argjson env "$seeded_env" '(.env // {}) == $env' "$CLAUDE_CONFIG_DIR/settings.json" >/dev/null || { say "✗ Claude Code: 卸载未保留原有 settings.json env"; return 1; }
	fi
	if [ -n "$seeded_model" ]; then
		jq -e --arg m "$seeded_model" '.model == $m' "$CLAUDE_CONFIG_DIR/settings.json" >/dev/null || { say "✗ Claude Code: 卸载未保留原有 settings.json model"; return 1; }
	fi
	_smoke_check_clean_repo "Claude Code" "$repo" || return 1
	say "✓ Claude Code: 个人插件安装、会话与卸载通过"
}

cmd_smoke() {
	local which=${1:-all} harness harnesses rc=0
	command -v jq >/dev/null || die "smoke 需要 jq"
	mkdir -p "$WORK/smoke"
	case $which in all) harnesses="claude-code pi omp cursor codex" ;; claude-code | pi | omp | cursor | codex) harnesses=$which ;; *) die "用法：./jstack smoke [claude-code|pi|omp|cursor|codex|all]" ;; esac
	for harness in $harnesses; do
		if { [ "$harness" = cursor ] || harness_present "$harness"; } && "smoke_${harness//-/_}"; then
			if [ "$harness" = codex ]; then say "✓ codex smoke 离线通过（模型、委派未验证）"; else say "✓ $harness smoke 通过"; fi
			continue
		fi
		case $which:$harness in all:omp | all:cursor | all:codex) say "! $harness smoke 未通过或未安装（尽力而为）" ;; *) say "✗ $harness smoke 未通过或未安装"; rc=1 ;; esac
	done
	[ "$rc" -eq 0 ] && say "✓ smoke 通过" || say "✗ smoke 未通过"
	return "$rc"
}
