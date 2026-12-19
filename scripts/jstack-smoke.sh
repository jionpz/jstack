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

_smoke_check_project_skills() {
	local label=$1 dir=$2 skills_dir=$3 s bad=0
	for s in route verify archive poteto-mode interrogate tdd blast-radius grill-with-docs to-spec to-tickets; do
		[ -f "$dir/$skills_dir/$s/SKILL.md" ] || { say "✗ $label 缺少项目精选入口 $skills_dir/$s"; bad=1; }
	done
	[ -f "$dir/$skills_dir/poteto-mode/playbooks/bug-fix.md" ] || { say "✗ $label 无法经软链访问 poteto-mode/playbooks/bug-fix.md"; bad=1; }
	[ "$bad" -eq 0 ] || return 1
	say "✓ $label: 项目精选原生技能入口与 playbooks 完整"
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
	local dir="$WORK/smoke/pi" proj="$WORK/smoke/pi/project with spaces" out skills s attempt rc=0 bad=0 pi_model_args=()
	[ -z "${JSTACK_SMOKE_PI_MODEL:-}" ] || pi_model_args=(--model "$JSTACK_SMOKE_PI_MODEL")
	mkdir -p "$proj"; proj=$(cd "$proj" && pwd -P) || return 1
	install_project "$proj" 0 pi auto >"$dir/project-install.log" 2>&1 || { say "✗ Pi: 项目级安装失败"; tail -10 "$dir/project-install.log" | sed 's/^/  /'; return 1; }
	_smoke_check_project_skills Pi "$proj" ".agents/skills" || rc=1
	out="$dir/catalog.jsonl"
	smoke_run "Pi skill catalog" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "List the names of skills available to you that are named poteto-mode, grill-with-docs, or route, then stop." || return 1
	skills=$(jq -r 'select(.type=="message_end" and .message.role=="system") | .message.sections.skills // empty' "$out")
	for s in poteto-mode grill-with-docs route; do grep -q "<name>$s</name>" <<<"$skills" || { say "✗ Pi skill catalog 缺少 $s"; rc=1 bad=1; }; done
	[ "$bad" -eq 0 ] && say "✓ Pi: 系统提示包含 pstack/spec/flow 的 skills"
	if smoke_run "Pi /skill:poteto-mode" "$dir/hidden.jsonl" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --no-tools --mode json "/skill:poteto-mode 只回复 PI-SKILL-OK 并停止。" &&
		grep -q 'poteto-mode/SKILL.md' "$dir/hidden.jsonl" && grep -q 'PI-SKILL-OK' "$dir/hidden.jsonl"; then
		say "✓ Pi: /skill:poteto-mode 加载正常"
	else say "✗ Pi: /skill:poteto-mode 失败"; rc=1; fi
	for attempt in 1 2; do
		out="$dir/subagent-$attempt.jsonl"
		SMOKE_SETTLE_LINE='{"type":"agent_settled","aborted":false}' smoke_run "Pi poteto-agent" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "Use Agent exactly once with subagent_type \"poteto-agent\", run_in_background true, description \"smoke\", prompt \"Read $ROOT/README.md and reply with its first line. Do not edit files.\" Collect that agent's result with get_subagent_result (wait true) or its completion notification. Report it, then stop." || break
		if _pi_agent_completed "$out"; then say "✓ Pi: poteto-agent 后台派发并返回结果"; return "$rc"; fi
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
	local dir="$WORK/smoke/omp" proj="$WORK/smoke/omp/project with spaces" text pstack_dir s rc=0 bad=0 omp_model_args=()
	[ -z "${JSTACK_SMOKE_OMP_MODEL:-}" ] || omp_model_args=(--model "$JSTACK_SMOKE_OMP_MODEL")
	mkdir -p "$proj"; proj=$(cd "$proj" && pwd -P) || return 1
	install_project "$proj" 0 omp auto >"$dir/project-install.log" 2>&1 || { say "✗ OMP: 项目级安装失败"; tail -10 "$dir/project-install.log" | sed 's/^/  /'; return 1; }
	_smoke_check_project_skills OMP "$proj" ".agents/skills" || rc=1
	omp plugin list 2>/dev/null | grep -q 'pstack@jstack' || { say "- OMP 没有安装 jstack 用户插件，跳过用户级 smoke"; return "$rc"; }
	pstack_dir=$(ls -dt "$HOME/.omp/plugins/cache/plugins"/jstack___pstack___* 2>/dev/null | head -1 || true)
	if smoke_run "OMP skill URIs" "$dir/skills.jsonl" omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=read "Read these three skill URIs with the read tool and report their paths, then stop: skill://setup-pstack, skill://grilling, skill://route"; then
		text=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$dir/skills.jsonl" 2>/dev/null || true)
		for s in jstack___pstack___ jstack___spec___ jstack___flow___; do grep -q "$s" <<<"$text" || { say "✗ OMP skill URI 缺少 $s"; rc=1 bad=1; }; done
		[ "$bad" -eq 0 ] && say "✓ OMP: pstack/spec/flow 的 skills 都能加载"
	else rc=1; fi
	if [ -n "$pstack_dir" ] && smoke_run "OMP poteto-mode" "$dir/hidden.jsonl" omp -p ${omp_model_args[@]+"${omp_model_args[@]}"} --no-session --mode json --auto-approve --tools=read "Read the first five lines of $pstack_dir/skills/poteto-mode/SKILL.md and report the name field, then stop." &&
		jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$dir/hidden.jsonl" 2>/dev/null | grep -q 'name: poteto-mode'; then
		say "✓ OMP: poteto-mode 可按路径读取"
	else say "✗ OMP: poteto-mode 读取失败"; rc=1; fi
	return "$rc"
}

smoke_cursor() {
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
	say "- Cursor 的交互部分按 docs/operations.md 手动验证"
}

smoke_codex() {
	local dir="$WORK/smoke/codex" home="$WORK/smoke/codex-home"
	mkdir -p "$dir" "$home/.codex" && git -C "$dir" init -q || return 1
	dir=$(cd "$dir" && pwd -P) || return 1
	install_project "$dir" 0 codex auto >"$dir/install.log" 2>&1 || { say "✗ Codex 项目级安装失败"; tail -10 "$dir/install.log" | sed 's/^/  /'; return 1; }
	_smoke_check_project_skills Codex "$dir" ".agents/skills" || return 1
	smoke_run "Codex skill catalog" "$dir/catalog.json" env -i PATH="$PATH" HOME="$home" CODEX_HOME="$home/.codex" \
		bash -c 'cd "$1" && exec codex debug prompt-input' _ "$dir" || return 1
	local missing
	missing=$(jq -er '.[] | select(.role=="developer") | .content[]?.text // empty' "$dir/catalog.json" |
		awk -F'`' -v path="$dir/.agents/skills" -v want="route verify archive poteto-mode interrogate tdd blast-radius why how figure-it-out grilling domain-modeling" '
			BEGIN { n = split(want, w, " ") }
			$4 == path { root = $2 }
			root {
				for (i = 1; i <= n; i++) {
					s = w[i]
					if (index($0, "(file: " root "/" s "/SKILL.md)") && ($0 ~ ("^- ([a-z-]+:)?" s ":"))) seen[s] = 1
				}
			}
			END {
				for (i = 1; i <= n; i++) if (!seen[w[i]]) out = (out ? out " " : "") w[i]
				if (out) { print out; exit 1 }
			}') ||
		{ say "✗ Codex 未发现项目精选技能：${missing:-route}"; return 1; }
	grep -qxF 'name = "poteto-agent"' "$dir/.codex/agents/poteto-agent.toml" || { say "✗ Codex 缺少 poteto-agent 定义"; return 1; }
	say "✓ Codex: 已发现 12 个隐式可见项目精选技能（另 6 个显式调用 spec 技能已链入磁盘），poteto-agent 定义存在"
}

smoke_claude_code() {
	local dir="$WORK/smoke/claude-code" repo="$WORK/smoke/claude-code/project" out prompt model_args=() user_settings="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
	mkdir -p "$repo"; git -C "$repo" init -q || return 1; mkdir -p "$repo/.jstack" || return 1
	install_project "$repo" 0 claude-code auto >"$dir/install.log" 2>&1 || { say "✗ Claude Code 项目级安装失败"; tail -10 "$dir/install.log" | sed 's/^/  /'; return 1; }
	_smoke_check_project_skills "Claude Code" "$repo" ".claude/skills" || return 1
	[ ! -f "$repo/.claude/settings.json" ] || { say "✗ Claude Code: 新安装不应再生成 .claude/settings.json hook"; return 1; }
	if [ -f "$user_settings" ]; then jq '{env: (.env // {})}' "$user_settings" >"$dir/settings.json" || return 1; else printf '{}\n' >"$dir/settings.json"; fi
	out="$dir/run.jsonl"; prompt='In this local test, reply SMOKE-DONE and stop. Do not run commands.'
	[ -z "${JSTACK_SMOKE_CLAUDE_MODEL:-}" ] || model_args=(--model "$JSTACK_SMOKE_CLAUDE_MODEL")
	smoke_run "Claude Code 项目入口" "$out" env -u CLAUDECODE bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$repo" claude -p "$prompt" --no-session-persistence --output-format stream-json --verbose --permission-mode bypassPermissions --strict-mcp-config --setting-sources project --settings "$dir/settings.json" --tools "" ${model_args[@]+"${model_args[@]}"} || return 1
	jq -se 'any(.[]; .type == "result" and .is_error == false and (.result | contains("SMOKE-DONE")))' "$out" >/dev/null || { say "✗ Claude Code: 基础会话验证失败"; return 1; }
	say "✓ Claude Code: 项目精选入口与无 Hook 正常结束"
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
