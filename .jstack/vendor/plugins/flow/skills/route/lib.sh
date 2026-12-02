# 阶段门禁的共用部分，由同目录的 stage.sh 和插件的 hooks/*.sh source，不单独运行。
# 状态文件是 <状态目录>/<会话 id>，纯文本，每行一条：
#   path <逗号分隔的阶段>    stage <当前阶段>    evidence <文本>（可多行）
#   default <文本>（替用户采用的默认决定）    ask <问题>（存在即等人）
#   started / started_epoch / run / repo / ticket / ticket_explicit / size / asks / base（运行记录用的元数据）
#   start_tree <代码树 id>（start 时的工作树内容）    tree <阶段> <代码树 id>（verify 证据、review 结论记录时的代码树，之后代码一变即过期）
# 合并后归档的待补清单是 <状态目录的上一级>/pending/<仓库 key>，每行 "<PR URL> <还剩什么>"，按仓库存、跨会话。
# 运行记录在 <状态目录的上一级>/runs：完成的任务一行一条 JSON；未完成的任务留在 runs/active/<会话 id>.json。
# JSTACK_NO_JQ 非空时当作没有 jq，只用于测试 sed 退路。

jstack_state_dir() {
	printf '%s\n' "${JSTACK_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/jstack/sessions}"
}

# 会话 id 要当文件名用，只接受这些字符。
jstack_state_file() {
	case $1 in
	'' | . | .. | *[!A-Za-z0-9._-]*) return 1 ;;
	esac
	printf '%s/%s\n' "$(jstack_state_dir)" "$1"
}

# 合并后归档待补清单的路径。key 取 git 公共目录（同一仓库的各个 worktree 共用一份），不在 git 仓库里时取当前目录。
jstack_pending_file() {
	local d=${JSTACK_REPO:-$PWD} root
	root=$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || root=$d
	printf '%s/pending/%s\n' "$(dirname "$(jstack_state_dir)")" "$(printf '%s' "$root" | cksum | cut -d' ' -f1)"
}

# 状态文件里键 $1 的第一个值。
jstack_get() { sed -n "s/^$1 //p" "$2" | head -1; }

# 状态文件里键 $1 的最后一个值（ticket 历史里最后一条就是当前票）。
jstack_get_last() { sed -n "s/^$1 //p" "$2" | tail -1; }

# 用 stdin 替换文件 $1：先写同目录的临时文件再 mv，读的一方不会看到半截文件。
jstack_replace() {
	local tmp
	tmp=$(mktemp "$1.XXXXXX") || return 1
	if cat >"$tmp" && mv "$tmp" "$1"; then return 0; fi
	rm -f "$tmp"
	return 1
}

_JSTACK_HELD_LOCK=

_jstack_release_held_lock() {
	case ${_JSTACK_HELD_LOCK:-} in
	'') ;;
	fd:9)
		exec 9>&- || true
		_JSTACK_HELD_LOCK=
		;;
	*)
		if [ ! -f "${_JSTACK_HELD_LOCK}/pid" ] || [ "$(cat "${_JSTACK_HELD_LOCK}/pid" 2>/dev/null || true)" = "$$" ]; then
			rm -rf "$_JSTACK_HELD_LOCK" 2>/dev/null || true
		fi
		_JSTACK_HELD_LOCK=
		;;
	esac
}

# 跨进程互斥锁：优先走内核 flock（随进程退出自动释放，无竞态），无 python3 时回退到 mkdir 锁。
jstack_lock_acquire() {
	local target=$1 lock="${1}.lock.d" i=0 empty_ticks=0 pid
	mkdir -p "$(dirname "$target")" 2>/dev/null || return 1
	if command -v python3 >/dev/null 2>&1; then
		exec 9>"${target}.lock" || return 1
		if python3 -IB -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)'; then
			_JSTACK_HELD_LOCK=fd:9
			return 0
		fi
		exec 9>&- || true
		return 1
	fi
	while [ "$i" -lt 500 ]; do
		if mkdir "$lock" 2>/dev/null; then
			printf '%s\n' "$$" >"$lock/pid" 2>/dev/null || true
			_JSTACK_HELD_LOCK=$lock
			return 0
		fi
		if [ -f "$lock/pid" ]; then
			empty_ticks=0
			pid=$(cat "$lock/pid" 2>/dev/null || true)
			case $pid in
			'' | *[!0-9]*) ;;
			*)
				if ! kill -0 "$pid" 2>/dev/null; then
					rm -rf "$lock" 2>/dev/null || true
					continue
				fi
				;;
			esac
		else
			empty_ticks=$((empty_ticks + 1))
			if [ "$empty_ticks" -ge 50 ]; then
				rm -rf "$lock" 2>/dev/null || true
				empty_ticks=0
				continue
			fi
		fi
		i=$((i + 1))
		sleep 0.02
	done
	return 1
}

jstack_lock_release() {
	local lock="${1}.lock.d"
	if [ "${_JSTACK_HELD_LOCK:-}" = fd:9 ]; then
		exec 9>&- || true
		_JSTACK_HELD_LOCK=
		return 0
	fi
	if [ ! -f "$lock/pid" ] || [ "$(cat "$lock/pid" 2>/dev/null || true)" = "$$" ]; then
		rm -rf "$lock" 2>/dev/null || true
	fi
	[ "${_JSTACK_HELD_LOCK:-}" != "$lock" ] || _JSTACK_HELD_LOCK=
}

# 清理超过 7 天的会话文件及对应的 runs/active 孤儿记录，并清理无会话文件的 active 孤儿。
jstack_cleanup_stale() {
	local dir=$1 active_dir cleaned=0 f base active
	active_dir="$(jstack_run_root)/active"
	while IFS= read -r f; do
		[ -n "$f" ] || continue
		base=$(basename "$f")
		case $base in
		*.verify.json | *.verify.lock | *.lock)
			rm -f "$f" 2>/dev/null || true
			continue
			;;
		esac
		rm -f "$f" "${f}.verify.json" "${f}.verify.lock" "${f}.lock" 2>/dev/null || true
		if active=$(jstack_run_active "$base" 2>/dev/null) && [ -f "$active" ]; then
			rm -f "$active" 2>/dev/null || true
		fi
		cleaned=$((cleaned + 1))
	done < <(find "$dir" -maxdepth 1 -type f -mmin +10080 2>/dev/null || true)

	while IFS= read -r f; do
		[ -n "$f" ] || continue
		rm -rf "$f" 2>/dev/null || true
	done < <(find "$dir" -maxdepth 1 -type d -name '*.lock.d' -mmin +10080 2>/dev/null || true)

	if [ -d "$active_dir" ]; then
		for active in "$active_dir"/*.json; do
			[ -e "$active" ] || continue
			base=$(basename "$active" .json)
			if [ ! -f "$dir/$base" ] || [ -n "$(find "$active" -maxdepth 0 -mmin +10080 2>/dev/null || true)" ]; then
				rm -f "$active" "$dir/$base" "$dir/$base.verify.json" "$dir/$base.verify.lock" "$dir/$base.lock" 2>/dev/null || true
				cleaned=$((cleaned + 1))
			fi
		done
	fi

	[ "$cleaned" -eq 0 ] || echo "jstack: 已清理 ${cleaned} 条过期或孤儿运行记录"
}

# 运行记录根目录。和状态目录放在同一级，不跟随仓库提交。
jstack_run_root() {
	printf '%s/runs\n' "$(dirname "$(jstack_state_dir)")"
}

jstack_run_log() {
	printf '%s/runs.jsonl\n' "$(dirname "$(jstack_state_dir)")"
}

jstack_run_active() {
	case $1 in
	'' | . | .. | *[!A-Za-z0-9._-]*) return 1 ;;
	esac
	printf '%s/active/%s.json\n' "$(jstack_run_root)" "$1"
}

# JSON 字符串转义；状态里的证据和默认决定已折叠成单行，这里再兜底去掉换行、制表符与其余控制字符。
jstack_run_escape() {
	local s=$1 clean
	if command -v python3 >/dev/null 2>&1; then
		clean=$(LC_ALL=C printf '%s' "$s" | tr -d '\000-\010\013\014\016-\037\177')
		if [ "$clean" != "$s" ]; then
			python3 -IB -c 'import json, re, sys; print(json.dumps(re.sub(r"[\r\n\t]", " ", sys.argv[1]), ensure_ascii=False)[1:-1])' "$s"
			return
		fi
	fi
	printf '%s' "$s" | tr '\r\n\t' '   ' | sed 's/\\/\\\\/g; s/"/\\"/g'
}

# 状态文件里所有 "<key> <文本>" 行，输出成 JSON 字符串数组。
jstack_run_json_list() {
	local key=$1 file=$2 line first=1
	printf '['
	while IFS= read -r line; do
		[ -n "$line" ] || continue
		[ "$first" -eq 1 ] || printf ','
		first=0
		printf '"%s"' "$(jstack_run_escape "${line#"$key "}")"
	done < <(grep "^$key " "$file" 2>/dev/null || true)
	printf ']'
}

# 把 Markdown 报告编码成 JSON 字符串；控制字符按 \uXXXX 转义，保证运行记录仍是一行一个合法对象。
jstack_run_report_json() {
	local file=$1
	[ -f "$file" ] || { printf 'null'; return 0; }
	if command -v python3 >/dev/null 2>&1; then
		python3 -IB - "$file" <<'PY'
import json
import sys
from pathlib import Path

print(json.dumps(Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace"), ensure_ascii=False))
PY
		return
	fi
	awk 'BEGIN { printf "\"" } {
		gsub(/\\/, "\\\\")
		gsub(/"/, "\\\"")
		gsub(/\t/, "\\t")
		gsub(/\r/, "\\r")
		printf "%s\\n", $0
	} END { printf "\"" }' "$file"
}

# 把状态文件序列化成一行 JSON。$2 是 completed 或 unfinished；$3 是结束时间，未完成时为空；
# $4 是可选 Markdown 报告文件，只在 completed 时读取。
jstack_run_json() {
	local file=$1 status=$2 ended=$3 report_file=${4:-}
	local run started started_epoch duration=null repo ticket ticket_explicit=false size asks needs=false
	local evidence defaults prs report=null base head premium=null now tickets session worktree
	run=$(jstack_get run "$file")
	started=$(jstack_get started "$file")
	started_epoch=$(jstack_get started_epoch "$file")
	repo=$(jstack_get repo "$file")
	ticket=$(jstack_get_last ticket "$file")
	case $(jstack_get ticket_explicit "$file") in 1 | true) ticket_explicit=true ;; esac
	size=$(jstack_get size "$file")
	asks=$(jstack_get asks "$file")
	base=$(jstack_get base "$file")
	session=$(basename "$file")
	worktree=$repo
	case $asks in
	'' | *[!0-9]*) asks=0 ;;
	esac
	if [ "$asks" -gt 0 ] || grep -q '^ask ' "$file"; then needs=true; fi
	case $started_epoch in
	'' | *[!0-9]*) ;;
	*)
		now=$(date +%s)
		duration=$((now - started_epoch))
		;;
	esac
	if [ -n "$repo" ] && [ "$repo" != - ]; then
		head=$(git -C "$repo" rev-parse HEAD 2>/dev/null || true)
	else
		head=
	fi
	case ${JSTACK_PREMIUM_TOKENS:-} in
	'' | *[!0-9]*) ;;
	*) premium=$JSTACK_PREMIUM_TOKENS ;;
	esac
	evidence=$(jstack_run_json_list evidence "$file")
	defaults=$(jstack_run_json_list default "$file")
	prs=$(jstack_run_json_list 'land pr' "$file")
	tickets=$(jstack_run_json_list ticket "$file")
	if [ "$status" = completed ] && [ -n "$report_file" ]; then
		report=$(jstack_run_report_json "$report_file")
	fi
	printf '{"run_id":"%s","status":"%s","started_at":"%s","ended_at":"%s","duration_s":%s,"repo":"%s","ticket":"%s","ticket_explicit":%s,"current_ticket":"%s","tickets":%s,"session":"%s","worktree":"%s","size":"%s","path":"%s","stage":"%s","asks":%s,"needs_human":%s,"evidence":%s,"defaults":%s,"prs":%s,"report":%s,"base":"%s","head":"%s","premium_tokens":%s}\n' \
		"$(jstack_run_escape "${run:--}")" "$status" \
		"$(jstack_run_escape "${started:--}")" "$(jstack_run_escape "$ended")" "$duration" \
		"$(jstack_run_escape "${repo:--}")" "$(jstack_run_escape "${ticket:--}")" "$ticket_explicit" \
		"$(jstack_run_escape "${ticket:--}")" "$tickets" \
		"$(jstack_run_escape "$session")" "$(jstack_run_escape "${worktree:--}")" \
		"$(jstack_run_escape "${size:--}")" \
		"$(jstack_run_escape "$(jstack_get path "$file")")" \
		"$(jstack_run_escape "$(jstack_get stage "$file")")" \
		"$asks" "$needs" "$evidence" "$defaults" "$prs" "$report" \
		"$(jstack_run_escape "${base:--}")" "$(jstack_run_escape "${head:--}")" "$premium"
}

# 更新未完成任务的快照；写不进去不影响门禁。
jstack_run_snapshot() {
	local file=$1 active
	active=$(jstack_run_active "$(basename "$file")") || return 0
	mkdir -p "$(dirname "$active")" 2>/dev/null || return 0
	jstack_run_json "$file" unfinished "" | jstack_replace "$active" || true
}

# 任务收尾：追加完成记录，再删掉活动快照，最后打印运行 ID。
jstack_run_finish() {
	local file=$1 report_file=${2:-} log active run
	log=$(jstack_run_log)
	run=$(jstack_get run "$file")
	mkdir -p "$(dirname "$log")" 2>/dev/null || return 1
	jstack_run_json "$file" completed "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$report_file" >>"$log" || return 1
	active=$(jstack_run_active "$(basename "$file")") && rm -f "$active"
	printf '%s\n' "${run:--}"
}

# stages.md 的 Stages 表，每行"阶段<TAB>产出<TAB>门禁"。
jstack_stage_rows() {
	awk -F'|' '
		/^## / { sec = ($0 ~ /^## Stages[ \t]*$/); next }
		!sec { next }
		/^\|/ { rows++ }
		rows && !/^\|/ { exit }
		!/^\|/ || rows == 1 || /^\|[-:| \t]+$/ { next }
		{
			for (i = 2; i <= 4; i++) gsub(/^[ \t]+|[ \t]+$/, "", $i)
			print $2 "\t" $3 "\t" $4
		}
	' "$1"
}

jstack_has_jq() { [ -z "${JSTACK_NO_JQ:-}" ] && command -v jq >/dev/null 2>&1; }

# 无 jq 时把 JSON 字符串里的转义还原成实际字符；支持 JSON 的常用单字符转义。
jstack_json_unescape() {
	awk '
		{
			s = $0
			out = ""
			for (i = 1; i <= length(s); i++) {
				c = substr(s, i, 1)
				if (c != "\\") {
					out = out c
					continue
				}
				i++
				if (i > length(s)) {
					out = out "\\"
					break
				}
				c = substr(s, i, 1)
				if (c == "n") out = out "\n"
				else if (c == "r") out = out "\r"
				else if (c == "t") out = out "\t"
				else if (c == "b") out = out "\b"
				else if (c == "f") out = out "\f"
				else out = out c
			}
			printf "%s", out
		}'
}

# hook 输入 $2 里顶层字符串字段 $1 的值。
jstack_json_str() {
	if jstack_has_jq; then
		printf '%s' "$2" | jq -r --arg k "$1" '.[$k] // empty | strings'
	else
		printf '%s' "$2" | tr '\n' ' ' |
			sed -nE 's/.*"'"$1"'"[[:space:]]*:[[:space:]]*"((\\.|[^"\\])*)".*/\1/p' |
			head -1 | jstack_json_unescape
	fi
}

# hook 输入 $2 里顶层数字字段 $1 的值（转成字符串）。
jstack_json_num() {
	if jstack_has_jq; then
		printf '%s' "$2" | jq -r --arg k "$1" '.[$k] // empty | tostring'
	else
		printf '%s' "$2" | tr '\n' ' ' | sed -nE "s/.*\"$1\"[[:space:]]*:[[:space:]]*([0-9]+).*/\\1/p" | head -1
	fi
}

# hook 输入 $2 里顶层字段 $1 是否为 true。
jstack_json_true() {
	if jstack_has_jq; then
		printf '%s' "$2" | jq -e --arg k "$1" '.[$k] == true' >/dev/null
	else
		printf '%s' "$2" | tr '\n' ' ' | grep -qE "\"$1\"[[:space:]]*:[[:space:]]*true"
	fi
}

# hook 的会话 id：Claude Code 是 session_id，Cursor 是 conversation_id；
# 输入里没有时依次看 shell 环境：JSTACK_SESSION_ID（flow 的 OMP 扩展写入进程环境）、
# PI_SESSION_ID（Pi 的 bash 工具注入）、CLAUDE_CODE_SESSION_ID、CURSOR_CONVERSATION_ID。
# Cursor 的会话 id 是 UUID，它的 shell 环境变量只做 URI 编码，UUID 原样保留，两边值一致。
jstack_hook_sid() {
	local sid
	sid=$(jstack_json_str session_id "$1")
	[ -n "$sid" ] || sid=$(jstack_json_str conversation_id "$1")
	printf '%s\n' "${sid:-${JSTACK_SESSION_ID:-${PI_SESSION_ID:-${CLAUDE_CODE_SESSION_ID:-${CURSOR_CONVERSATION_ID:-${CODEX_SESSION_ID:-${WORKLOOP_SESSION_ID:-}}}}}}}"
}

# Codex 的 hook 输入带 turn_id（Claude Code / Cursor 都没有），UserPromptSubmit 要输出 hookSpecificOutput。
jstack_is_codex() { [ -n "$(jstack_json_str turn_id "$1")" ]; }

jstack_json_escape() {
	local s=$1 clean
	if command -v python3 >/dev/null 2>&1; then
		clean=$(LC_ALL=C printf '%s' "$s" | tr -d '\000-\037\177')
		if [ "$clean" != "$s" ]; then
			python3 -IB -c 'import json, sys; print(json.dumps(sys.argv[1], ensure_ascii=False)[1:-1])' "$s"
			return
		fi
	fi
	printf '%s' "$s" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

# Cursor 配置文件 $1 的事件 $2 是否注册了命令 $3。
jstack_cursor_config_has() {
	local file=$1 event=$2 command=$3
	[ -f "$file" ] || return 1
	if jstack_has_jq; then
		jq -e --arg event "$event" --arg command "$command" \
			'(.hooks[$event] // []) | any(.command == $command)' "$file" >/dev/null 2>&1
		return
	fi
	command -v python3 >/dev/null 2>&1 || return 1
	python3 -I - "$file" "$event" "$command" <<'PY'
import json
import sys

path, event, command = sys.argv[1:]
try:
    with open(path, encoding="utf-8") as config:
        entries = json.load(config).get("hooks", {}).get(event, [])
except (OSError, ValueError, AttributeError):
    sys.exit(1)
sys.exit(not (isinstance(entries, list) and any(
    isinstance(entry, dict) and entry.get("command") == command for entry in entries
)))
PY
}

# Cursor 里同一个 prompt / stop 可能同时由项目原生 hooks、本地 Cursor 插件和
# Claude 兼容导入加载。项目投影存在时，让非项目副本退出，只执行项目 vendor 那一份。
# 只在 Cursor 会话、项目事件确实注册了同一脚本时生效；无法解析配置就继续执行。
jstack_cursor_defer() {
	local script=$1 event=$2 source=${JSTACK_CURSOR_HOOK_SOURCE:-} name self claude_plugins local_hook project target command
	[ -n "${CURSOR_VERSION:-}" ] || return 1
	name=$(basename "$script")
	self=$(cd "$(dirname "$script")" 2>/dev/null && pwd -P)/$name || return 1
	if [ -z "$source" ] && claude_plugins=$(cd "$HOME/.claude/plugins" 2>/dev/null && pwd -P); then
		case $self in "$claude_plugins"/*) source=claude-plugin ;; esac
	fi
	local_hook="$HOME/.cursor/plugins/local/flow/hooks/$name"
	if [ -n "$source" ] && [ -x "$local_hook" ] && jstack_cursor_config_has \
		"$(dirname "$local_hook")/hooks.cursor.json" "$event" "\"\${CURSOR_PLUGIN_ROOT}\"/hooks/$name"; then
		return 0
	fi
	project=${CURSOR_PROJECT_DIR:-}
	if [ "$source" = claude-project ]; then
		project=${project:-${CLAUDE_PROJECT_DIR:-}}
	fi
	[ -n "$project" ] || return 1
	project=$(cd "$project" 2>/dev/null && pwd -P) || return 1
	target="$project/.jstack/vendor/plugins/flow/hooks/$name"
	[ -x "$target" ] || return 1
	target=$(cd "$(dirname "$target")" && pwd -P)/$name || return 1
	[ "$self" != "$target" ] || [ "$source" = claude-project ] || return 1
	command="\"\${CURSOR_PROJECT_DIR}/.jstack/vendor/plugins/flow\"/hooks/$name"
	jstack_cursor_config_has "$project/.cursor/hooks.json" "$event" "$command"
}

# 仓库根：JSTACK_REPO 优先；否则从当前目录向上，遇到 .jstack/config.json 或 .git 停。
jstack_repo_root() {
	local d=${JSTACK_REPO:-$PWD}
	[ -n "$d" ] || return 1
	while :; do
		[ -f "$d/.jstack/config.json" ] && { printf '%s\n' "$d"; return 0; }
		[ -e "$d/.git" ] && { printf '%s\n' "$d"; return 0; }
		[ "$d" = / ] && return 1
		d=$(dirname "$d")
	done
}

# 目录 $1 的任务仓库：在 git 工作树里就是 git 根（物理路径），否则是目录本身。目录不存在时返回 1。
# start / resume 记录和比对的都是这个值：report.py 和 resume.py 拿 git 根和记录比，记成子目录会对不上。
jstack_repo_normalize() {
	local dir root
	dir=$(cd "$1" 2>/dev/null && pwd -P) || return 1
	if root=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) && root=$(cd "$root" && pwd -P); then
		printf '%s\n' "$root"
	else
		printf '%s\n' "$dir"
	fi
}

# 仓库级配置的路径；没有配置文件时返回 1。
jstack_repo_config() {
	local root
	root=$(jstack_repo_root) || return 1
	[ -f "$root/.jstack/config.json" ] || return 1
	printf '%s\n' "$root/.jstack/config.json"
}

# 用 jq 表达式读仓库级配置；没有 jq 或没有配置时返回 1。
jstack_cfg() {
	local cfg
	jstack_has_jq || return 1
	cfg=$(jstack_repo_config) || return 1
	jq -r "$1" "$cfg" 2>/dev/null
}

# 配置读不了时给提示注入用的一行警告；正常时不输出。
jstack_config_warning() {
	local cfg
	cfg=$(jstack_repo_config) || return 0
	if ! jstack_has_jq; then
		printf '仓库配置 %s 需要 jq，当前没有 jq，追加项未生效\n' "$cfg"
	elif ! jq -e 'type == "object"' "$cfg" >/dev/null 2>&1; then
		printf '仓库配置 %s 不是合法的 JSON 对象，追加项未生效\n' "$cfg"
	fi
}

# 阶段表路径：仓库配置里的 stages_file 优先，否则用 $1。相对路径按仓库根解析。
jstack_stages_path() {
	local root f
	root=$(jstack_repo_root) || { printf '%s\n' "$1"; return 0; }
	f=$(jstack_cfg '.stages_file // empty') || { printf '%s\n' "$1"; return 0; }
	[ -n "$f" ] || { printf '%s\n' "$1"; return 0; }
	case $f in
	/*) printf '%s\n' "$f" ;;
	*) printf '%s\n' "$root/$f" ;;
	esac
}

# 仓库级配置里要注入提示的项，每行 "键=值"；没有配置或都取默认值时无输出。
jstack_cfg_summary() {
	jstack_cfg '
		(if (.stages_file // "") != "" then "阶段表=" + .stages_file else empty end),
		(if (.tracker.type // "") != "" then "tracker=" + .tracker.type else empty end),
		(if (.verify.command // "") != "" then "验证命令=" + .verify.command else empty end)
	'
}

# 当前工作树的代码快照 id：含未提交改动，与 HEAD 和 index 的暂存状态无关（临时 index 上 git add -A 再 write-tree）。
# 同一份内容提交前后 id 不变，内容一变 id 就变。不是 git 仓库或没有 python3 时返回 1。
jstack_run_tree() {
	local repo=$1
	[ -n "$repo" ] && [ -d "$repo" ] && command -v python3 >/dev/null 2>&1 || return 1
	git -C "$repo" rev-parse --is-inside-work-tree >/dev/null 2>&1 || return 1
	python3 -I "${BASH_SOURCE[0]%/*}/verify.py" tree "$repo" 2>/dev/null
}

# hook 输入 $1 所属会话的任务仓库（start 记下的绝对路径）；没有记录或没记 repo 时返回 1。
# hook 从仓库外的目录被调用时 $PWD 不是任务仓，配置和门禁都要按这个仓库找（#133）。
jstack_session_repo() {
	local sid file repo
	sid=$(jstack_hook_sid "$1") && [ -n "$sid" ] || return 1
	file=$(jstack_state_file "$sid") && [ -f "$file" ] || return 1
	repo=$(jstack_get repo "$file")
	[ -n "$repo" ] && [ -d "$repo" ] || return 1
	printf '%s\n' "$repo"
}

# 相对 start 时的代码树有没有改动。以 start 记下的 start_tree 为准，而不是以 base 和工作树脏不脏为准：
# 任务开始前就存在的未提交改动不算这次运行的改动。没记 start_tree 或算不出当前树时返回 1。
# 当前树 id 可由调用方算好后经 $2 传入，一次门禁只算一次树。
jstack_run_changed() {
	local file=$1 tree=${2:-} repo recorded
	recorded=$(jstack_get start_tree "$file")
	[ -n "$recorded" ] || return 1
	[ -n "$tree" ] || { repo=$(jstack_get repo "$file"); tree=$(jstack_run_tree "$repo") || return 1; }
	[ "$recorded" != "$tree" ]
}

# 阶段 $2 的凭据（verify 证据、review 结论）记在哪棵代码树上；树变了返回 0。没记树或算不出当前树时不判过期。
jstack_receipt_stale() {
	local file=$1 stage=$2 tree=${3:-} repo recorded
	recorded=$(sed -n "s/^tree $stage //p" "$file" | tail -1)
	[ -n "$recorded" ] || return 1
	[ -n "$tree" ] || { repo=$(jstack_get repo "$file"); tree=$(jstack_run_tree "$repo") || return 1; }
	[ "$recorded" != "$tree" ]
}

jstack_run_verify() {
    local cfg repo
    repo=$(jstack_get verify_repo "$1")
    [ -n "$repo" ] || repo=$(jstack_get repo "$1")
    if [ -n "$repo" ]; then
        if [ ! -d "$repo" ]; then
            echo "无法找到任务启动时的验证仓库：$repo"
            return 1
        fi
        cfg="$repo/.jstack/config.json"
    else
        cfg=$(jstack_repo_config) || return 10
    fi
    if [ ! -f "$cfg" ] && ! grep -qx 'verify_required yes' "$1" && [ ! -f "$1.verify.json" ]; then
        return 10
    fi
    if ! command -v python3 >/dev/null; then
        if ! grep -qx 'verify_required yes' "$1" && [ ! -f "$1.verify.json" ]; then
            if jstack_has_jq && jq -e 'type == "object" and ((.verify.command // "") == "")' "$cfg" >/dev/null; then
                return 10
            fi
        fi
        echo "验证命令需要 python3"
        return 1
    fi
    python3 -I "${BASH_SOURCE[0]%/*}/verify.py" "$2" "${cfg%/.jstack/config.json}" "$1"
}

# Return unmet, structured stage outputs (one diagnostic per line).
# An unscoped evidence line from an older session is intentionally insufficient.
# Hook and CLI call the same function so Stop and end cannot disagree.
jstack_gate_missing() {
    local file=$1 mode=${2:-wait} path stage repo tree verify_result verify_status land_commit
    [ -f "$file" ] || return 0
    path=$(jstack_get path "$file")
    stage=$(jstack_get stage "$file")
    [ -n "$path" ] && [ -n "$stage" ] || { echo "阶段状态缺少 path/stage"; return 0; }
    # 仓库只读记录里的值：从仓库外的目录调用时，$PWD 不是任务仓（#133）。
    repo=$(jstack_get repo "$file")
    [ -n "$repo" ] || repo=${JSTACK_REPO:-$PWD}
    # 当前代码树只算一次，下面三处判断共用；状态里没有任何树记录（旧记录、非 git 仓库）时不算。
    tree=
    if grep -qE '^(start_tree|tree (verify|review)) ' "$file"; then
        tree=$(jstack_run_tree "$repo") || tree=
    fi
    # 义务由改动决定，不由当前指针决定（#135）：相对 start 有代码改动时，路径上 execute 之后的阶段
    # 全部要有凭据，enter 回 clarify、不 enter execute 直接 end、--recheck-size 越级都不消除义务。
    # 没有改动时仍按指针位置判断：clarify 和 investigate 可以先结束一轮。
    if ! jstack_run_changed "$file" "$tree"; then
        printf '%s\n' "$path" | tr ',' '\n' | awk -v s="$stage" '
            !($0 in i) { i[$0] = NR }
            END { exit !(("execute" in i) && (s in i) && i[s] >= i["execute"]) }
        ' || return 0
    fi
    case ",$path," in
    *,verify,*)
        verify_status=0
        verify_result=$(jstack_run_verify "$file" "$mode") || verify_status=$?
        case $verify_status in
        0) ;;
        10)
            # 配置了验证命令时回执按快照（含未跟踪文件）自动失效重跑，本身就是对当前内容的核验；
            # 没有命令、只靠文本证据时，证据必须记在当前代码树上（#135）：记完又改码就要重记。
            if jstack_receipt_stale "$file" verify "$tree"; then
                echo "verify 证据已过期：记录验证后代码有改动，重新 enter verify 并记录 evidence"
            fi
            grep -q '^evidence verify [^ ]' "$file" ||
                echo "verify 缺少本阶段的验证结果：先 enter verify，再 evidence \"<命令> -> <结果>\""
            ;;
        *) printf '%s\n' "${verify_result:-配置的验证命令未能完成}" ;;
        esac
        ;;
    esac
    case ",$path," in
    *,review,*)
        if jstack_receipt_stale "$file" review "$tree"; then
            echo "review 结论已过期：审查后代码有改动，重新 enter review 并记录 review complete"
        fi
        grep -q '^review complete [^ ]' "$file" ||
            echo "review 缺少审查结论：先 enter review，再 review complete \"<结论>\""
        awk '
            /^review finding / { finding[$3] = 1 }
            /^review resolution / { resolved[$3] = 1 }
            END { for (id in finding) if (!(id in resolved))
                print "review 发现 " id " 尚未用 review resolution 记录 fixed/dismissed 及原因"
            }
        ' "$file"
        ;;
    esac
    case ",$path," in
    *,land,*)
        land_commit=$(sed -n 's/^land commit //p' "$file" | tail -1)
        if ! printf '%s' "$land_commit" | grep -Eq '^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$'; then
            echo "land 缺少完整 commit SHA（40 或 64 位十六进制）：先 enter land，再 land commit <SHA>"
        elif [ "$(git -C "$repo" cat-file -t "$land_commit" 2>/dev/null)" != commit ]; then
            echo "land commit ${land_commit} 在任务仓库 ${repo} 里不是提交对象，先用 git log 核对"
        elif [ "$(printf '%s' "$land_commit" | tr 'A-F' 'a-f')" != "$(git -C "$repo" rev-parse --verify "$land_commit" 2>/dev/null)" ]; then
            # 旧记录里 7 位十六进制串可能被同名分支解析出来；只认完整对象 id 本身。
            echo "land commit ${land_commit} 不是完整对象 id（可能是分支名或短前缀），先在 land 阶段重记"
        elif ! git -C "$repo" merge-base --is-ancestor "$land_commit" HEAD 2>/dev/null; then
            echo "land commit ${land_commit} 不在当前 HEAD 的历史里，不能作为本次落地凭据"
        fi
        if git -C "$repo" remote 2>/dev/null | grep -q .; then
            grep -Eq '^land pr https://[^ ]+' "$file" ||
                echo "land 缺少 PR URL：仓库有 remote，须在 land 阶段记录 land pr <URL>"
            if printf '%s' "$land_commit" | grep -Eq '^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$' &&
                [ "$(git -C "$repo" rev-parse HEAD 2>/dev/null)" != "$(printf '%s' "$land_commit" | tr 'A-F' 'a-f')" ]; then
                echo "land commit ${land_commit} 与当前 HEAD 不一致：PR 记录后又有提交，重新 land"
            fi
        fi
        ;;
    esac
    case ",$path," in
    *,archive,*)
        grep -q '^evidence archive [^ ]' "$file" ||
            echo "archive 缺少归档记录：先 enter archive，按 flow:archive 做完后 evidence \"<做了什么>\""
        ;;
    esac
}
