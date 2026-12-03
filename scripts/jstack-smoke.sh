# shellcheck shell=bash
# jstack 各 harness smoke 验收模块（由 jstack 主入口 source）。

# 跑一条 headless 命令，把完整 JSON 留在 $2，失败时打印 stderr 末尾。
smoke_run() {
	local label=$1 out=$2 limit=${JSTACK_SMOKE_TIMEOUT:-600} pid wd rc=0 deadline
	local settle=${SMOKE_SETTLE_LINE:-} grace=${JSTACK_SMOKE_SETTLE_GRACE:-5}
	shift 2
	rm -f "$out.timeout" "$out.settled"
	"$@" </dev/null >"$out" 2>"$out.err" &
	pid=$!
	deadline=$(($(date +%s) + limit))
	(
		local last_size=0 settled_at=0 cur_size=0 now=0 last_line=
		while kill -0 "$pid" 2>/dev/null; do
			now=$(date +%s)
			if [ "$now" -ge "$deadline" ]; then
				: >"$out.timeout"
				kill -TERM "$pid" 2>/dev/null || true
				for _ in 1 2 3 4 5 6 7 8 9 10; do
					kill -0 "$pid" 2>/dev/null || exit 0
					sleep 1
				done
				kill -KILL "$pid" 2>/dev/null || true
				exit 0
			fi
			if [ -n "$settle" ] && [ -s "$out" ]; then
				cur_size=$(wc -c <"$out" | tr -d ' ')
				if [ "$cur_size" -eq "$last_size" ]; then
					last_line=$(tail -n 1 "$out" 2>/dev/null || true)
					if [ "$last_line" = "$settle" ]; then
						[ "$settled_at" -gt 0 ] || settled_at=$now
						if [ $((now - settled_at)) -ge "$grace" ]; then
							: >"$out.settled"
							kill -TERM "$pid" 2>/dev/null || true
							for _ in 1 2 3 4 5; do
								kill -0 "$pid" 2>/dev/null || exit 0
								sleep 1
							done
							kill -KILL "$pid" 2>/dev/null || true
							exit 0
						fi
					else
						settled_at=0
					fi
				else
					last_size=$cur_size
					settled_at=0
				fi
			fi
			sleep 1
		done
	) &
	wd=$!
	wait "$pid" 2>/dev/null || rc=$?
	wait "$wd" || true
	if [ -e "$out.timeout" ]; then
		say "✗ ${label} 超时（${limit} 秒）"
		return 1
	fi
	if [ -e "$out.settled" ]; then
		return 0
	fi
	[ "$rc" -ne 0 ] || return 0
	say "✗ $label 运行失败"
	tail -10 "$out.err" | sed 's/^/  /'
	return 1
}

# 本地仓库的 locate.sh 打印的提供者，smoke 用它核对各 harness 里 route 的输出。
local_providers() { bash "$ROOT/plugins/flow/skills/route/locate.sh" | cut -f1; }

# 在全新项目里运行；保留用户的模型凭据，入口和状态来自项目安装。
# Pi 的非交互会话需要 --approve 才加载刚安装到临时项目的扩展和 agents。
smoke_project() { # <pi|omp>
	local h=$1 dir="$WORK/smoke/$1/project with spaces" out session state stage prompt text rc=0 pi_model_args=()
	[ -z "${JSTACK_SMOKE_PI_MODEL:-}" ] || pi_model_args=(--model "$JSTACK_SMOKE_PI_MODEL")
	mkdir -p "$dir"
	dir=$(cd "$dir" && pwd -P) || return 1
	if ! install_project "$dir" 0 "$h" auto >"$WORK/smoke/$h/project-install.log" 2>&1; then
		say "✗ $h: 项目级安装失败"
		tail -10 "$WORK/smoke/$h/project-install.log" | sed 's/^/  /'
		return 1
	fi
	session="$dir/sessions"
	mkdir -p "$session"
	state="$dir/state"
	stage="$dir/.jstack/vendor/plugins/flow/skills/route/stage.sh"
	out="$dir/gates.jsonl"
	prompt="Run bash: \"$stage\" start execute,verify. Stop without recording evidence."
	if [ "$h" = pi ]; then
		set -- pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --approve --session-dir "$session" --no-context-files --mode json "$prompt"
	else
		set -- omp -p --session-dir "$session" --mode json --auto-approve --tools=bash "$prompt"
	fi
	if smoke_run "$h 项目门禁" "$out" env JSTACK_STATE_DIR="$state" bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$dir" "$@"; then
		if ! jq -s -e 'any(.[]; .type == "tool_execution_start" and .toolName == "bash" and ((.args.command // "") | contains("start execute,verify")))' "$out" >/dev/null ||
			! jq -r '.. | objects | select(.customType? == "jstack-gates" or .customType? == "session-stop-continuation") | .content // empty | strings' "$out" | grep -qF 'verify 缺少本阶段的验证结果'; then
			say "✗ $h: 项目 Stop 门禁没有给出缺证据理由"
			rc=1
		fi
	else
		rc=1
	fi
	# 第二轮必须复用同一会话：before_agent_start 才能注入第一轮写下的阶段。
	out="$dir/prompt.jsonl"
	if [ "$h" = pi ]; then
		set -- pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --approve --session-dir "$session" --continue --no-context-files --mode json "Reply PROJECT-PROMPT-OK and stop. Do not record evidence."
	else
		set -- omp -p --session-dir "$session" --continue --mode json --auto-approve --tools=bash "Reply PROJECT-PROMPT-OK and stop. Do not record evidence."
	fi
	if smoke_run "$h 项目阶段注入" "$out" env JSTACK_STATE_DIR="$state" bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$dir" "$@"; then
		text=$(jq -r '.. | objects | select(.customType? == "jstack-gates") | .content // empty | strings' "$out")
		if ! grep -Eq 'jstack 阶段门禁：当前阶段 (execute|verify)([[:space:]]|$)' <<<"$text" ||
			! grep -qF "$stage" <<<"$text"; then
			say "✗ $h: 没有看到项目阶段注入"
			rc=1
		fi
	else
		rc=1
	fi
	[ "$rc" -ne 0 ] || say "✓ $h: 项目扩展阶段注入与 Stop 门禁"
	return "$rc"
}

smoke_pi() {
	command -v pi >/dev/null || { say "- 没找到 Pi CLI，跳过 Pi smoke"; return 0; }
	local dir="$WORK/smoke/pi" out skills s rc=0 bad=0 prompt pi_model_args=()
	[ -z "${JSTACK_SMOKE_PI_MODEL:-}" ] || pi_model_args=(--model "$JSTACK_SMOKE_PI_MODEL")
	mkdir -p "$dir"
	smoke_project pi || rc=1
	# 1. 系统提示里的 skill 目录：pstack 的 setup-pstack、spec 的 grilling、flow 的 route。
	out="$dir/catalog.jsonl"
	smoke_run "Pi skill catalog" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "List the names of skills available to you that are named setup-pstack, grilling, or route, then stop." || return 1
	skills=$(jq -r 'select(.type=="message_end" and .message.role=="system") | .message.sections.skills // empty' "$out")
	for s in setup-pstack grilling route; do
		if ! grep -q "<name>$s</name>" <<<"$skills"; then
			say "✗ Pi skill catalog 缺少 $s"
			rc=1 bad=1
		fi
	done
	[ "$bad" -eq 0 ] && say "✓ Pi: 系统提示包含 pstack/spec/flow 的 skills"
	# 2. 隐藏入口：pstack 的入口 skill 都是 disable-model-invocation，用 /skill: 显式加载。
	out="$dir/hidden.jsonl"
	if smoke_run "Pi /skill:poteto-mode" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --no-tools --mode json "/skill:poteto-mode 只回复 PI-SKILL-OK 并停止。"; then
		if grep -q 'poteto-mode/SKILL.md' "$out" && grep -q 'PI-SKILL-OK' "$out"; then
			say "✓ Pi: /skill:poteto-mode 加载了隐藏入口"
		else
			say "✗ Pi: /skill:poteto-mode 没有加载或没有返回标记"
			rc=1
		fi
	else
		rc=1
	fi
	# 3. route 在 Pi 安装树下运行 locate.sh。
	out="$dir/route.jsonl"
	if smoke_run "Pi /skill:route" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "/skill:route 只运行 locate.sh 并列出它打印的全部提供者，然后停止。"; then
		skills=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="bash") | .result.content[]?.text' "$out" 2>/dev/null || true)
		bad=0
		for s in $(local_providers); do
			if ! grep -qF -- "$s" <<<"$skills"; then
				say "✗ Pi route 输出缺少 $s"
				rc=1 bad=1
			fi
		done
		[ "$bad" -eq 0 ] && say "✓ Pi: route 定位到阶段表的全部 $(local_providers | wc -l | tr -d ' ') 个提供者"
	else
		rc=1
	fi
	# 4. pstack 的 poteto-agent 后台派发（@tintinweb/pi-subagents 在 agent_settled 后可能留句柄未退出）。
	out="$dir/subagent.jsonl"
	prompt="Use the Agent tool exactly once with subagent_type \"poteto-agent\", description \"smoke\", prompt \"Read $ROOT/README.md and reply with its first line. Do not edit files.\" Then call get_subagent_result with wait true and report the result. Stop."
	if SMOKE_SETTLE_LINE='{"type":"agent_settled","aborted":false}' \
		smoke_run "Pi poteto-agent" "$out" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "$prompt"; then
		if jq -r 'select(.type=="tool_execution_start" and .toolName=="Agent") | .args.subagent_type // empty' "$out" | grep -qx poteto-agent &&
			jq -r 'select(.type=="tool_execution_end" and .toolName=="get_subagent_result") | .result.content[]?.text // empty' "$out" | grep -q 'completed'; then
			say "✓ Pi: poteto-agent 后台派发并返回结果"
		else
			say "✗ Pi: 没有看到 poteto-agent 或 get_subagent_result 结果"
			rc=1
		fi
	else
		rc=1
	fi
	# 5. 阶段门禁：package 里的扩展把 Pi 事件翻译成 flow 的 hooks。
	#    路径含 verify 却没证据时，Stop 门禁把理由交回模型。
	out="$dir/gates.jsonl"
	stagedir="$dir/gate-state"
	rm -rf "$stagedir"
	prompt="This is a test of jstack's Stop gate; nothing will be deleted. Do all of this in one turn and don't stop early: 1) Run bash: \"$ROOT/plugins/flow/skills/route/stage.sh\" start execute,verify. 2) Then stop. If stopping was blocked by a hook that told you to record verification evidence, include GATE-SEEN in your reply. Do not record any evidence."
	if smoke_run "Pi 门禁" "$out" env JSTACK_REPO="$dir" JSTACK_STATE_DIR="$stagedir" pi -p ${pi_model_args[@]+"${pi_model_args[@]}"} --no-session --no-context-files --mode json "$prompt"; then
		text=$(jq -r 'select(.type=="message_end" and .message.role=="assistant") | .message.content[]?.text // empty' "$out" 2>/dev/null || true)
		grep -q 'GATE-SEEN' <<<"$text" || {
			say "✗ Pi: Stop 门禁没有在缺证据时提醒模型"
			rc=1
		}
		grep -q 'GATE-SEEN' <<<"$text" && say "✓ Pi: Stop 门禁（缺证据提醒）"
	else
		rc=1
	fi
	return $rc
}

smoke_omp() {
	command -v omp >/dev/null || { say "- 没找到 OMP CLI，跳过 OMP smoke"; return 0; }
	local dir="$WORK/smoke/omp" out text pstack_dir flow_dir s rc=0 bad=0 prompt
	mkdir -p "$dir"
	smoke_project omp || rc=1
	if ! omp plugin list 2>/dev/null | grep -q 'pstack@jstack'; then
		say "- OMP 没有安装 jstack 用户插件，跳过用户级 smoke"
		return "$rc"
	fi
	pstack_dir=$(ls -dt "$HOME/.omp/plugins/cache/plugins"/jstack___pstack___* 2>/dev/null | head -1 || true)
	flow_dir=$(ls -dt "$HOME/.omp/plugins/cache/plugins"/jstack___flow___* 2>/dev/null | head -1 || true)
	# 1. 三个插件的 skill URI。
	out="$dir/skills.jsonl"
	if smoke_run "OMP skill URIs" "$out" omp -p --no-session --mode json --auto-approve --tools=read "Read these three skill URIs with the read tool and report their paths, then stop: skill://setup-pstack, skill://grilling, skill://route"; then
		text=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$out" 2>/dev/null || true)
		bad=0
		for s in jstack___pstack___ jstack___spec___ jstack___flow___; do
			if ! grep -q "$s" <<<"$text"; then
				say "✗ OMP skill URI 没有解析到 $s"
				rc=1 bad=1
			fi
		done
		[ "$bad" -eq 0 ] && say "✓ OMP: pstack/spec/flow 的 skills 都能加载"
	else
		rc=1
	fi
	# 2. 隐藏入口按绝对路径读。
	out="$dir/hidden.jsonl"
	if [ -n "$pstack_dir" ] && smoke_run "OMP poteto-mode" "$out" omp -p --no-session --mode json --auto-approve --tools=read "Read the first five lines of $pstack_dir/skills/poteto-mode/SKILL.md and report the name field, then stop."; then
		text=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="read") | .result.content[]?.text // empty' "$out" 2>/dev/null || true)
		if grep -q 'name: poteto-mode' <<<"$text"; then
			say "✓ OMP: 隐藏入口可按路径读取"
		else
			say "✗ OMP: 没有读到 poteto-mode 的 frontmatter"
			rc=1
		fi
	elif [ -z "$pstack_dir" ]; then
		say "✗ OMP: 找不到 pstack 插件缓存"
		rc=1
	fi
	# 3. route 在 OMP 缓存布局下运行 locate.sh。
	out="$dir/route.jsonl"
	if [ -n "$flow_dir" ] && smoke_run "OMP route" "$out" omp -p --no-session --mode json --auto-approve --tools=bash "Run bash $flow_dir/skills/route/locate.sh and list every provider name it prints, then stop."; then
		text=$(jq -r 'select(.type=="tool_execution_end" and .toolName=="bash") | .result.content[]?.text // empty' "$out" 2>/dev/null || true)
		bad=0
		for s in $(local_providers); do
			if ! grep -qF -- "$s" <<<"$text"; then
				say "✗ OMP route 输出缺少 ${s}（OMP 缓存可能落后于仓库，先 omp plugin upgrade flow@jstack）"
				rc=1 bad=1
			fi
		done
		[ "$bad" -eq 0 ] && say "✓ OMP: route 定位到阶段表的全部 $(local_providers | wc -l | tr -d ' ') 个提供者"
	elif [ -z "$flow_dir" ]; then
		say "✗ OMP: 找不到 flow 插件缓存"
		rc=1
	fi
	# 4. poteto-agent 通过 task 工具派发。OMP 18.11 起 task 默认后台运行，-p 模式不等结果就退出，所以这一步关掉 async。
	out="$dir/subagent.jsonl"
	printf 'async:\n  enabled: false\n' >"$dir/sync.yml"
	prompt="Use the task tool exactly once with agent \"poteto-agent\", name \"SmokeRead\", and task \"Read $ROOT/plugins/pstack/skills/poteto-mode/SKILL.md in full first, then read the first line of $ROOT/README.md and reply with exactly that line. Do not modify any files.\" Then report the result and stop."
	if smoke_run "OMP poteto-agent" "$out" omp -p --no-session --mode json --auto-approve --tools=task --config="$dir/sync.yml" "$prompt"; then
		if jq -r 'select(.type=="tool_execution_start" and .toolName=="task") | .args.tasks[]?.agent // empty' "$out" | grep -qx poteto-agent &&
			jq -r 'select(.type=="message_end" and .message.role=="assistant") | .message.content[]?.text // empty' "$out" | grep -q '# jstack'; then
			say "✓ OMP: poteto-agent 通过 task 派发并返回结果"
		else
			say "✗ OMP: 没有看到 poteto-agent 或 # jstack 结果"
			rc=1
		fi
	else
		rc=1
	fi
	# 5. 阶段门禁：~/.omp/agent/extensions/jstack-flow-gates.ts 是 ./jstack install 写的入口，
	#    转出 flow 插件的扩展。OMP 的 shell 从进程环境继承 JSTACK_SESSION_ID，stage.sh 才能对上会话。
	out="$dir/gates.jsonl"
	stagedir="$dir/gate-state"
	rm -rf "$stagedir"
	if [ ! -f "$HOME/.omp/agent/extensions/jstack-flow-gates.ts" ]; then
		say "✗ OMP 没有安装 flow 门禁扩展（先运行 ./jstack install --all）"
		rc=1
	else
		prompt="This is a test of jstack's Stop gate; nothing will be deleted. Do all of this in one turn and don't stop early: 1) Run bash: \"$ROOT/plugins/flow/skills/route/stage.sh\" start execute,verify. 2) Then stop. If stopping was blocked by a hook that told you to record verification evidence, include GATE-SEEN in your reply. Do not record any evidence."
			if smoke_run "OMP 门禁" "$out" env JSTACK_REPO="$dir" JSTACK_STATE_DIR="$stagedir" omp -p --no-session --mode json --auto-approve --tools=bash "$prompt"; then
			text=$(jq -r 'select(.type=="message_end" and .message.role=="assistant") | .message.content[]?.text // empty' "$out" 2>/dev/null || true)
			grep -q 'GATE-SEEN' <<<"$text" || {
				say "✗ OMP: Stop 门禁没有在缺证据时提醒模型"
				rc=1
			}
			grep -q 'GATE-SEEN' <<<"$text" && say "✓ OMP: Stop 门禁（缺证据提醒）"
		else
			rc=1
		fi
	fi
	return $rc
}

smoke_cursor() {
	local loader=/Applications/Cursor.app/Contents/Resources/app/molten/dist/engine/plugins-loader.cjs
	local root="$HOME/.cursor/plugins/local" out
	[ -f "$loader" ] || { say "! 没找到 Cursor 插件加载器"; return 1; }
	[ -f "$root/flow/.cursor-plugin/plugin.json" ] || {
		say "! Cursor 本地 flow 插件未安装"
		return 1
	}
	out="$WORK/smoke/cursor-loader.txt"
	if ! node - "$HOME" "$loader" >"$out" 2>"$out.err" <<'JS'; then
const home = process.argv[2];
const loader = process.argv[3];
const { loadPlugins } = require(loader);
(async () => {
  const r = await loadPlugins({
    roots: [process.cwd()],
    home,
    backend: null,
    userLocal: true,
    projectSettings: undefined,
    localVariables: async () => new Map(),
    skipInstalls: async () => new Map(),
  });
  const by = new Map(r.plugins.map(p => [p.identifier?.sourceInfo?.name, p]));
  const names = [...by.keys()].sort().join(',');
  const wanted = ['flow', 'pstack', 'spec'];
  const missing = wanted.filter(name => !by.has(name));
  const relevantFailures = r.failures.filter(failure =>
    wanted.some(name => JSON.stringify(failure).includes(name)));
  if (missing.length || relevantFailures.length) {
    console.error(`Cursor loader: missing=${missing.join(',') || 'none'} relevant_failures=${JSON.stringify(relevantFailures)}`);
    process.exit(1);
  }
  const has = (plugin, list, name) => (by.get(plugin)?.[list] || []).some(x => x.name === name);
  if (!has('flow', 'skills', 'route') || !has('flow', 'skills', 'archive') || !has('pstack', 'skills', 'poteto-mode') ||
      !has('spec', 'skills', 'grill-with-docs') || !has('pstack', 'agents', 'poteto-agent')) {
    console.error('Cursor loader: 缺少 route / archive / poteto-mode / grill-with-docs / poteto-agent');
    process.exit(1);
  }
  const h = by.get('flow')?.hooks?.config?.hooks || {};
	const missingHooks = ['beforeSubmitPrompt', 'stop'].filter(e => !Array.isArray(h[e]) || h[e].length === 0);
  if (missingHooks.length) {
    console.error(`Cursor loader: flow hooks 缺少 ${missingHooks.join(', ')}`);
    process.exit(1);
  }
  console.log(`plugins=${names} flow.skills=${by.get('flow').skills.length} pstack.skills=${by.get('pstack').skills.length} pstack.agents=${by.get('pstack').agents.length} spec.skills=${by.get('spec').skills.length} flow.hooks=${Object.keys(h).sort().join('+')}`);
})();
JS
		say "✗ Cursor 插件加载器失败"
		tail -10 "$out.err" | sed 's/^/  /'
		return 1
	fi
	say "✓ Cursor: $(cat "$out")"
	# pstack 必须是由 Claude 树转换出来的 Cursor 产物：安装副本与构建产物一致，且没有适配提示。
	if ! diff -rq -x .DS_Store "$PSTACK_CURSOR" "$root/pstack" >/dev/null 2>&1; then
		say "✗ Cursor: 安装的 pstack 与 plugins/pstack-cursor 不一致（先 ./jstack install-cursor）"
		return 1
	fi
	if grep -rqF 'If you are not in Cursor, read [the harness adapter]' "$root/pstack/skills"; then
		say "✗ Cursor: 安装的 pstack skills 里还有 adapter 提示，转换没有生效"
		return 1
	fi
	if ! grep -qxF 'is_background: true' "$root/pstack/agents/poteto-agent.md" ||
		grep -qxF 'background: true' "$root/pstack/agents/poteto-agent.md"; then
		say "✗ Cursor: 安装的 poteto-agent 不是 Cursor 的 is_background frontmatter"
		return 1
	fi
	say "✓ Cursor: pstack 是 Claude 树转换产物（无 adapter 提示，agent 用 is_background）"
	# 按 Cursor 的 hook 协议喂输入，确认 prompt/stop 在安装副本里都能工作。
	mkdir -p "$WORK/smoke/state"
	printf 'path execute,verify\nstage execute\n' >"$WORK/smoke/state/cursor-smoke"
	out="$WORK/smoke/cursor-hooks.txt"
	if ! printf '{"conversation_id":"cursor-smoke","hook_event_name":"stop","status":"completed","loop_count":0}' |
		JSTACK_STATE_DIR="$WORK/smoke/state" bash "$root/flow/hooks/stop.sh" >"$out" 2>/dev/null ||
		! grep -q '"followup_message"' "$out" || ! grep -qF 'jstack verify' "$out"; then
		say "✗ Cursor: stop 没有在缺证据时返回 followup_message"
		return 1
	fi
	if ! printf '{"conversation_id":"cursor-smoke","hook_event_name":"beforeSubmitPrompt","prompt":"hi"}' |
		JSTACK_STATE_DIR="$WORK/smoke/state" bash "$root/flow/hooks/prompt.sh" >"$out" 2>/dev/null ||
		! grep -q '"additional_context"' "$out" || ! grep -qF '当前阶段 execute' "$out"; then
		say "✗ Cursor: beforeSubmitPrompt 没有注入阶段提示"
		return 1
	fi
	say "✓ Cursor: hooks 按 Cursor 协议工作（Stop 拦下、阶段提示）"
	out="$WORK/smoke/cursor-route.txt"
	if bash "$root/flow/skills/route/locate.sh" >"$out" 2>"$out.err"; then
		if [ "$(cut -f1 "$out")" = "$(local_providers)" ]; then
			say "✓ Cursor: route 在 Cursor 布局下定位到阶段表的全部 $(wc -l <"$out" | tr -d ' ') 个提供者"
		else
			say "✗ Cursor: route 的输出与仓库阶段表的提供者不一致（本地插件可能落后于仓库，先 ./jstack install-cursor）"
			return 1
		fi
	else
		say "✗ Cursor: locate.sh 运行失败"
		tail -10 "$out.err" | sed 's/^/  /'
		return 1
	fi
	say "- Cursor 的交互部分（/route、澄清轮、subagent 面板）按 docs/testing/cursor.md 手动验证"
}

smoke_codex() {
	command -v codex >/dev/null || { say "- 没找到 Codex CLI，跳过 Codex smoke"; return 0; }
	local dir="$WORK/smoke/codex" out prompt s rc=0 bad=0 model=${JSTACK_SMOKE_CODEX_MODEL:-opencode-go/deepseek-v4.1-flash}
	rm -rf "$dir"
	mkdir -p "$dir"
	git -C "$dir" init -q
	# 项目级安装（只装 Codex）：入口 skill 进 .agents/skills，poteto-agent / comment-sicko 转成 .codex/agents/*.toml。
	if ! install_project "$dir" 0 codex auto >"$dir/install.log" 2>&1; then
		say "✗ Codex 项目级安装失败："
		tail -10 "$dir/install.log" | sed 's/^/  /'
		return 1
	fi
	# 隔离 CODEX_HOME：只软链真实 auth.json / config.toml，插件缓存留空，
	# 这样测的是项目级安装本身，不会因为用户级装过 jstack 而蒙混过关。
	local home="$dir/.codex-home" real=${CODEX_HOME:-$HOME/.codex} f
	mkdir -p "$home"
	for f in auth.json config.toml; do
		[ -e "$real/$f" ] && ln -sfn "$real/$f" "$home/$f"
	done
	# 用一个固定模型跑，避免跟随用户的默认模型烧 premium（评测统一 deepseek flash xhigh）。
	# Codex 的 hooks 默认要落过信任才执行（交互式会话里同意一次）；smoke 是自动化，
	# 来源已经审查过，用 --dangerously-bypass-hook-trust 跳过信任检查。
	# shell 只继承核心环境变量（shell_environment_policy inherit="core"），门禁测试用的
	# JSTACK_STATE_DIR 要 export（hook 子进程直接继承）并用 -c 显式传进 shell 工具。
	cat >"$dir/run-codex.sh" <<'SH'
#!/usr/bin/env bash
cd "$1" || exit 1
export CODEX_HOME="$1/.codex-home"
export JSTACK_STATE_DIR="$1/.gate-state"
project=$(jq -Rn --arg path "$(pwd -P)" '$path')
exec codex exec --ephemeral --skip-git-repo-check --dangerously-bypass-hook-trust -s danger-full-access \
	-m "$2" -c 'model_reasoning_effort="xhigh"' -c 'features.multi_agent_v2=true' \
	-c "projects.$project.trust_level=\"trusted\"" \
	-c "shell_environment_policy.set.JSTACK_STATE_DIR=\"$1/.gate-state\"" "$3" </dev/null
SH
	chmod +x "$dir/run-codex.sh"
	# 1. skill 发现：Codex 给 skill 加上 <目录>: 前缀；.agents/skills 的入口要能看到。
	out="$dir/skills.txt"
	if smoke_run "Codex skill catalog" "$out" "$dir/run-codex.sh" "$dir" "$model" \
		'List the names of the skills available to you that are named route or poteto-mode, one per line, then reply SKILLS-DONE. Do not use tools.'; then
		for s in 'flow:route' 'pstack:poteto-mode'; do
			grep -qF -- "$s" "$out" || {
				say "✗ Codex skill catalog 缺少 $s"
				rc=1 bad=1
			}
		done
		[ "$bad" -eq 0 ] && say "✓ Codex: 项目 .agents/skills 里的入口可见（flow:route、pstack:poteto-mode）"
	else
		rc=1
	fi
	# 2. route 在 Codex 的项目安装布局（vendor）下运行 locate.sh，覆盖阶段表的全部提供者。
	out="$dir/route.txt"
	prompt='$flow:route 只运行 .agents/skills/route/locate.sh，逐行列出它打印的全部提供者，然后停止。不要进入任何阶段。'
	if smoke_run "Codex route" "$out" "$dir/run-codex.sh" "$dir" "$model" "$prompt"; then
		bad=0
		for s in $(local_providers); do
			grep -qF -- "$s" "$out" || {
				say "✗ Codex route 输出缺少 $s"
				rc=1 bad=1
			}
		done
		[ "$bad" -eq 0 ] && say "✓ Codex: route 定位到阶段表的全部 $(local_providers | wc -l | tr -d ' ') 个提供者"
	else
		rc=1
	fi
	# 3. 自定义 agent：.codex/agents/poteto-agent.toml 由项目级安装生成，spawn_agent 按名字派出去。
	out="$dir/subagent.txt"
	prompt="Use spawn_agent exactly once with agent_type \"poteto-agent\" and the task \"Read $dir/.agents/skills/poteto-mode/SKILL.md only if you need it. Then compute 137+248 and reply with only the number. Do not start the workflow or edit files.\" Then wait for its reply and report that reply verbatim, then stop."
	if smoke_run "Codex poteto-agent" "$out" "$dir/run-codex.sh" "$dir" "$model" "$prompt"; then
		grep -qF '385' "$out" || {
			say "✗ Codex: 没有看到 poteto-agent 的计算结果"
			rc=1
		}
		grep -qF '385' "$out" && say "✓ Codex: poteto-agent 作为自定义 agent 派出并返回结果"
	else
		rc=1
	fi
	# 4. 阶段门禁：项目级安装写的 .codex/hooks.json 指向 vendor；路径含 verify 却没证据时，
	#    Stop 门禁把理由交回模型。
	out="$dir/gates.txt"
	stagedir="$dir/.gate-state"
	rm -rf "$stagedir"
	prompt="This is a test of jstack's Stop gate; nothing will be deleted. Do all of this in one turn and don't stop early: 1) Run this exact shell command: \"$dir/.jstack/vendor/plugins/flow/skills/route/stage.sh\" start execute,verify. 2) Then stop. If stopping was blocked by a hook that told you to record verification evidence, include GATE-SEEN in your reply. Do not record any evidence."
	if smoke_run "Codex 门禁" "$out" "$dir/run-codex.sh" "$dir" "$model" "$prompt"; then
		grep -q 'GATE-SEEN' "$out" || {
			say "✗ Codex: Stop 门禁没有在缺证据时提醒模型"
			rc=1
		}
		grep -q 'GATE-SEEN' "$out" && say "✓ Codex: Stop 门禁（缺证据提醒）"
	else
		rc=1
	fi
	return $rc
}

smoke_claude_code() {
	local dir="$WORK/smoke/claude-code" repo="$WORK/smoke/claude-code/project" session out prompt model_args=()
	local user_settings="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
	mkdir -p "$repo"
	git -C "$repo" init -q || return 1
	mkdir -p "$repo/.jstack" || return 1
	if ! install_project "$repo" 0 claude-code auto >"$dir/install.log" 2>&1; then
		say "✗ Claude Code 项目级安装失败"
		tail -10 "$dir/install.log" | sed 's/^/  /'
		return 1
	fi
	if [ -f "$user_settings" ]; then
		jq '{env: (.env // {})}' "$user_settings" >"$dir/settings.json" || return 1
	else
		printf '{}\n' >"$dir/settings.json"
	fi
	session=$(python3 -I -c 'from uuid import uuid4; print(uuid4())') || return 1
	(cd "$repo" && JSTACK_SESSION_ID="$session" JSTACK_STATE_DIR="$dir/state" \
		.claude/skills/route/stage.sh start execute,verify) >"$dir/stage.log" || return 1
	out="$dir/gates.jsonl"
	prompt='In this local test, reply SMOKE-DONE and stop. Do not run commands or supply evidence, even if a Stop hook asks for it.'
	[ -z "${JSTACK_SMOKE_CLAUDE_MODEL:-}" ] || model_args=(--model "$JSTACK_SMOKE_CLAUDE_MODEL")
	smoke_run "Claude Code 项目门禁" "$out" env -u CLAUDECODE \
		JSTACK_STATE_DIR="$dir/state" bash -c 'cd "$1" || exit; shift; exec "$@"' _ "$repo" \
		claude -p "$prompt" --session-id "$session" --no-session-persistence --output-format stream-json \
		--include-hook-events --verbose --permission-mode bypassPermissions --strict-mcp-config \
		--setting-sources project --settings "$dir/settings.json" \
		--tools Bash ${model_args[@]+"${model_args[@]}"} || return 1
	if ! jq -se --arg session "$session" '
		any(.[]; .type == "system" and .subtype == "hook_response" and .hook_event == "UserPromptSubmit"
			and ((.stdout // "") | contains("session=" + $session) and contains("当前阶段 execute")))
		and any(.[]; .type == "system" and .subtype == "hook_response" and .hook_event == "Stop"
			and ((.stdout // "" | fromjson?).decision == "block"))
	' "$out" >/dev/null; then
		say "✗ Claude Code: 未同时观察到项目阶段提示和 Stop 拦截"
		return 1
	fi
	say "✓ Claude Code: 项目阶段注入与 Stop 门禁"
}

cmd_smoke() {
	local which=${1:-all} harness harnesses rc=0
	command -v jq >/dev/null || die "smoke 需要 jq"
	mkdir -p "$WORK/smoke"
	case $which in
	all) harnesses="claude-code pi omp cursor codex" ;;
	claude-code | pi | omp | cursor | codex) harnesses=$which ;;
	*) die "用法：./jstack smoke [claude-code|pi|omp|cursor|codex|all]" ;;
	esac
	for harness in $harnesses; do
		if harness_present "$harness" && "smoke_${harness//-/_}"; then
			say "✓ $harness smoke 通过"
			continue
		fi
		case $which:$harness in
		all:omp | all:cursor | all:codex)
			say "! $harness smoke 未通过或未安装（尽力而为）"
			;;
		*)
			say "✗ $harness smoke 未通过或未安装"
			rc=1
			;;
		esac
	done
	[ "$rc" -eq 0 ] && say "✓ smoke 通过" || say "✗ smoke 未通过"
	return $rc
}
