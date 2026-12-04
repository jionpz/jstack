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

# <状态文件> <阶段> <证据数>：计算稳态续轮的紧凑待补提示。
steady_owed_hint() {
	local file=$1 stage=$2 n=$3 unresolved=
	case $stage in
	verify)
		if [ "$n" -eq 0 ] && ! grep -q '"exit_code":[[:space:]]*0' "${file}.verify.json" 2>/dev/null; then
			printf 'verify 证据'
		fi
		;;
	review)
		unresolved=$(awk '
			/^review finding [^ ]+ / { f[$3] = 1; o[$3] = 1 }
			/^review resolution [^ ]+ / { delete f[$3] }
			END { c = 0; for (k in f) c++; print c }
		' "$file")
		if [ "${unresolved:-0}" -gt 0 ]; then
			printf '未处置 finding %s 条' "$unresolved"
		elif ! grep -q '^review complete ' "$file"; then
			printf 'review complete'
		fi
		;;
	land)
		if ! grep -q '^land commit ' "$file"; then
			printf 'land commit'
		elif ! grep -q '^land pr ' "$file" && [ -n "$(git -C "${JSTACK_REPO:-.}" remote 2>/dev/null)" ]; then
			printf 'land pr'
		fi
		;;
	archive)
		if [ "$n" -eq 0 ]; then
			printf 'archive 证据'
		fi
		;;
	esac
}

main() {
	local input evt proto=claude file run path stage row next arrow n d st cfg cfg_one warn stages text sid repo receipt=
	local cmds_sig sig pstate owe d_note next_hint line3
	input=$(cat)
	evt=$(jstack_json_str hook_event_name "$input")
	jstack_cursor_defer "$0" beforeSubmitPrompt && return 0
	if [ "$evt" = beforeSubmitPrompt ]; then
		proto=cursor
	elif jstack_is_codex "$input"; then
		proto=codex
	fi
	sid=$(jstack_hook_sid "$input")
	file=$(jstack_state_file "$sid") && receipt="jstack 提示门禁注入：session=${sid}（仅证明提示 hook 已运行，Stop 未由此验证）"
	# 有任务记录时仓库以记录为准（#133）：从仓库外的目录被调用，仓库配置和阶段表仍按任务仓找。
	# 显式的 JSTACK_REPO 环境变量优先，留作手工覆盖。
	if [ -n "$file" ] && [ -f "$file" ] && [ -z "${JSTACK_REPO:-}" ]; then
		repo=$(jstack_get repo "$file")
		[ -z "$repo" ] || JSTACK_REPO=$repo
	fi
	warn=$(jstack_config_warning)
	[ -n "$receipt" ] && [ -f "$file" ] || {
		[ -z "$file" ] || rm -f "${file}.prompt" 2>/dev/null || true
		text=$(printf '%s\n' "$receipt" "$warn" | sed '/^$/d')
		if [ -n "$receipt" ]; then
			text=$(printf '%s\n%s' "$text" "jstack: 修改、审查、排错和仓库代码问题先加载本仓库的 route，按其阶段表执行。若技能列表里没有它，读取 $route/SKILL.md。普通对话直接回复；用户已明确调用其他入口时直接沿用。")
		fi
		[ -z "$text" ] || emit "$text" "$proto"
		return 0
	}
	if grep -q '^ask [^ ]' "$file"; then
		python3 -sEB "$route/run_ledger.py" --session "$sid" _clear-ask >/dev/null 2>&1 || true
	fi
	run=$(jstack_get run "$file")
	path=$(jstack_get path "$file")
	stage=$(jstack_get stage "$file")
	[ -n "$path" ] && [ -n "$stage" ] || return 0
	next=$(printf '%s\n' "$path" | tr ',' '\n' | awk -v s="$stage" 'f { print; exit } $0 == s { f = 1 }')
	n=$(grep -c "^evidence ${stage} " "$file")
	d=$(grep -c '^default ' "$file")
	st="\"$route/stage.sh\""
	cmds_sig=
	[ ! -f "$route/commands.txt" ] || cmds_sig=$(cksum <"$route/commands.txt" 2>/dev/null | tr '\n' ' ')
	cfg=$(jstack_cfg_summary 2>/dev/null) || cfg=
	cfg_one=$(printf '%s' "$cfg" | tr '\n' ' ' | sed 's/ $//')
	sig="${run}|${stage}|${path}|${cmds_sig}|${cfg_one}|${warn}"
	pstate="${file}.prompt"
	if [ ! -f "$pstate" ] || [ "$(cat "$pstate" 2>/dev/null)" != "$sig" ]; then
		printf '%s\n' "$sig" >"$pstate" 2>/dev/null || true
		stages=$(jstack_stages_path "$route/stages.md")
		row=$(jstack_stage_rows "$stages" | awk -F'\t' -v s="$stage" '$1 == s { print; exit }')
		arrow=$(printf '%s\n' "$path" | tr ',' '\n' |
			awk -v s="$stage" '{ printf "%s%s", (NR > 1 ? " → " : ""), ($0 == s ? "[" $0 "]" : $0) }')
		text=$(
			printf '%s\n' "$receipt"
			printf '%s\n' "jstack 阶段门禁：当前阶段 ${stage}" \
				"路径：${arrow}" \
				"本阶段产出：$(printf '%s' "$row" | cut -f2)" \
				"本阶段门禁：$(printf '%s' "$row" | cut -f3)" \
				"本阶段已记录证据：${n} 条" \
				"下一阶段：${next:-无，这是路径上的最后一个阶段}"
			[ "$d" -eq 0 ] || echo "已采用的默认决定：${d} 条（收尾摘要里逐条列出，让用户能改）"
			printf '阶段脚本：%s。下列子命令均通过这个脚本运行（完整列表见 --help）。\n' "$st"
			[ -z "$next" ] || echo "门禁满足后运行 enter ${next}"
			if [ -f "$route/commands.txt" ]; then
				while IFS='	' read -r scope syntax summary; do
					[ "$scope" = core ] && printf '%s：%s\n' "$syntax" "$summary"
				done <"$route/commands.txt"
			fi
			[ -z "$cfg_one" ] || printf '%s\n' "仓库配置：${cfg_one}"
			[ -z "$warn" ] || printf '%s\n' "$warn"
		)
	else
		owe=$(steady_owed_hint "$file" "$stage" "$n")
		d_note=
		[ "$d" -eq 0 ] || d_note=" | 已采用的默认决定：${d} 条"
		next_hint="end"
		[ -z "$next" ] || next_hint="enter ${next}"
		line3=
		if [ -n "$cfg_one" ] && [ -n "$warn" ]; then
			line3="仓库配置：${cfg_one} | ${warn}"
		elif [ -n "$cfg_one" ]; then
			line3="仓库配置：${cfg_one}"
		elif [ -n "$warn" ]; then
			line3="$warn"
		fi
		text=$(
			printf '%s\n' "$receipt"
			printf 'jstack 阶段门禁：当前阶段 %s | 证据 %s 条%s%s | 下一步：%s | %s\n' \
				"$stage" "$n" "${owe:+ | 待补：${owe}}" "$d_note" "$next_hint" "$st"
			[ -z "$line3" ] || printf '%s\n' "$line3"
		)
	fi
	emit "$text" "$proto"
}

main
exit 0
