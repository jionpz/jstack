#!/usr/bin/env bash
# UserPromptSubmit hook（Claude Code / Codex）/ beforeSubmitPrompt（Cursor）：用户回话时，
# 把当前阶段、它的产出和门禁、stage.sh 的用法注入上下文，并清掉 ask。
# 没有任务状态时输出会话注入标记和工程任务的 route 入口提示。
# 内部出错一律无输出地放行，hook 不能卡住用户。
exec 2>/dev/null
route=${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd -P)}/skills/route
. "$route/lib.sh" || exit 0

# <文本> <协议>：Claude Code 直接输出文本，Cursor 放进 additional_context，
# Codex 放进 hookSpecificOutput.additionalContext。
emit() {
	if [ "$2" = cursor ]; then
		if jstack_has_jq; then
			printf '%s' "$1" | jq -Rs '{continue: true, additional_context: .}'
		else
			printf '{"continue":true,"additional_context":"%s"}\n' \
				"$(jstack_json_escape "$(printf '%s' "$1" | tr '\n' ' ')")"
		fi
	elif [ "$2" = codex ]; then
		if jstack_has_jq; then
			printf '%s' "$1" | jq -Rs '{hookSpecificOutput: {hookEventName: "UserPromptSubmit", additionalContext: .}}'
		else
			printf '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"%s"}}\n' \
				"$(jstack_json_escape "$(printf '%s' "$1" | tr '\n' ' ')")"
		fi
	else
		printf '%s\n' "$1"
	fi
}

main() {
	local input evt proto=claude file path stage row next arrow n d st cfg warn stages text sid repo receipt= update=
	input=$(cat)
	evt=$(jstack_json_str hook_event_name "$input")
	jstack_cursor_defer "$0" beforeSubmitPrompt && return 0
	if [ "$evt" = beforeSubmitPrompt ]; then
		proto=cursor
	elif jstack_is_codex "$input"; then
		proto=codex
	fi
	sid=$(jstack_hook_sid "$input")
	file=$(jstack_state_file "$sid") && receipt="jstack 提示门禁注入：session=${sid}（仅证明提示 hook 已运行，Stop/guard 未由此验证）"
	# 有任务记录时仓库以记录为准（#133）：从仓库外的目录被调用，仓库配置和阶段表仍按任务仓找。
	# 显式的 JSTACK_REPO 环境变量优先，留作手工覆盖。
	if [ -n "$file" ] && [ -f "$file" ] && [ -z "${JSTACK_REPO:-}" ]; then
		repo=$(jstack_get repo "$file")
		[ -z "$repo" ] || JSTACK_REPO=$repo
	fi
	warn=$(jstack_config_warning)
	if [ -n "$file" ] && repo=$(jstack_repo_root) && [ -f "$repo/.jstack/lock.json" ]; then
		update=$(python3 -IB "${route}/../../hooks/updates.py" notice "$repo" "$file") || update=
	fi
	[ -n "$receipt" ] && [ -f "$file" ] || {
		text=$(printf '%s\n' "$receipt" "$warn" "$update" | sed '/^$/d')
		if [ -n "$receipt" ]; then
			text=$(printf '%s\n%s' "$text" 'jstack: 工程任务先用 route。小改动走短路径，仓库行为的只读问题走 investigate，普通对话直接回复。')
		fi
		[ -z "$text" ] || emit "$text" "$proto"
		return 0
	}
	if grep -q '^ask [^ ]' "$file"; then
		grep -v '^ask ' "$file" | jstack_replace "$file" || return 0
		jstack_run_snapshot "$file"
	fi
	path=$(jstack_get path "$file")
	stage=$(jstack_get stage "$file")
	[ -n "$path" ] && [ -n "$stage" ] || return 0
	stages=$(jstack_stages_path "$route/stages.md")
	row=$(jstack_stage_rows "$stages" | awk -F'\t' -v s="$stage" '$1 == s { print; exit }')
	next=$(printf '%s\n' "$path" | tr ',' '\n' | awk -v s="$stage" 'f { print; exit } $0 == s { f = 1 }')
	arrow=$(printf '%s\n' "$path" | tr ',' '\n' |
		awk -v s="$stage" '{ printf "%s%s", (NR > 1 ? " → " : ""), ($0 == s ? "[" $0 "]" : $0) }')
	n=$(grep -c "^evidence ${stage} " "$file")
	d=$(grep -c '^default ' "$file")
	st="\"$route/stage.sh\""
	text=$(
		printf '%s\n' "$receipt"
		printf '%s\n' "jstack 阶段门禁：当前阶段 ${stage}" \
			"路径：${arrow}" \
			"本阶段产出：$(printf '%s' "$row" | cut -f2)" \
			"本阶段门禁：$(printf '%s' "$row" | cut -f3)" \
			"本阶段已记录证据：${n} 条" \
			"下一阶段：${next:-无，这是路径上的最后一个阶段}"
		[ "$d" -eq 0 ] || echo "已采用的默认决定：${d} 条（收尾摘要里逐条列出，让用户能改）"
		printf '阶段脚本：%s。下列子命令均通过这个脚本运行。\n' "$st"
		[ -z "$next" ] || echo "门禁满足后运行 enter ${next}"
		printf '%s\n' "进入 verify 后运行 evidence \"<命令> -> <结果>\"；执行阶段的证据不会替代 verify" \
			"进入 review 后对每条发现运行 review finding F1 \"<发现>\"，再 review resolution F1 fixed|dismissed \"<原因>\"" \
			"审查结束运行 review complete \"<结论，含零发现>\"" \
			"进入 land 后运行 land commit <SHA>；有 remote 时再记录 land pr <PR URL>" \
			"进入 archive 后运行 evidence \"<做了什么、跳过了什么>\"；PR 还没合并时再 pending \"<PR URL> <还剩什么>\"" \
			"有待决问题时运行 ask \"<具体问题？>\"，并在本轮回复中完整提出同一问题" \
			"所有所需阶段完成后运行 end"
		cfg=$(jstack_cfg_summary 2>/dev/null) || cfg=
		[ -z "$cfg" ] || printf '%s\n' "仓库配置：$(printf '%s' "$cfg" | tr '\n' ' ' | sed 's/ $//')"
		[ -z "$warn" ] || printf '%s\n' "$warn"
		[ -z "$update" ] || printf '%s\n' "$update"
	)
	emit "$text" "$proto"
}

main
exit 0
