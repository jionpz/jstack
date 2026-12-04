# 阶段门禁 hook 的共用读取部分，由同目录的 locate.sh 和插件的 hooks/*.sh source，不单独运行。
# 状态写操作与运行账本由同目录 run_ledger.py 维护；门禁评估由 gate.py 维护。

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

# 状态文件里键 $1 的第一个值。
jstack_get() { sed -n "s/^$1 //p" "$2" | head -1; }

# stages.md 的 Stages 表，每行"阶段<TAB>产出<TAB>门禁"。
jstack_stage_rows() {
	python3 -IB "${BASH_SOURCE[0]%/*}/stage_table.py" rows "$1"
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
	printf '%s\n' "${sid:-${JSTACK_SESSION_ID:-${PI_SESSION_ID:-${CLAUDE_CODE_SESSION_ID:-${CURSOR_CONVERSATION_ID:-${CODEX_SESSION_ID:-}}}}}}"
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

# 仓库级配置的路径；没有配置文件时返回 1。
jstack_repo_config() {
	local root
	root=$(jstack_repo_root) || return 1
	[ -f "$root/.jstack/config.json" ] || return 1
	printf '%s\n' "$root/.jstack/config.json"
}

# 用户级配置的路径；没有配置文件时返回 1。
jstack_user_config() {
	local f=${JSTACK_USER_CONFIG:-$HOME/.jstack/config.json}
	[ -f "$f" ] || return 1
	printf '%s\n' "$f"
}

# 是否显式开启了可选 gbrain 写回（默认 false；仓库级覆盖用户级）。
jstack_memory_gbrain_enabled() {
	local sink=${BASH_SOURCE[0]%/*}/../archive/gbrain_sink.py out
	[ -f "$sink" ] || return 1
	command -v python3 >/dev/null 2>&1 || return 1
	out=$(python3 -IB "$sink" status 2>/dev/null) || return 1
	[ "$out" = enabled ]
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
	local cfg ucfg sink err
	cfg=$(jstack_repo_config) || cfg=
	if [ -n "$cfg" ]; then
		if ! jstack_has_jq; then
			printf '仓库配置 %s 需要 jq，当前没有 jq，追加项未生效\n' "$cfg"
			return 0
		elif ! jq -e 'type == "object"' "$cfg" >/dev/null 2>&1; then
			printf '仓库配置 %s 不是合法的 JSON 对象，追加项未生效\n' "$cfg"
			return 0
		fi
	fi
	ucfg=$(jstack_user_config) || ucfg=
	sink=${BASH_SOURCE[0]%/*}/../archive/gbrain_sink.py
	if { [ -n "$cfg" ] || [ -n "$ucfg" ]; } && [ -f "$sink" ] && command -v python3 >/dev/null 2>&1; then
		if ! err=$(python3 -IB "$sink" status 2>&1 >/dev/null); then
			printf '%s\n' "$err" | head -1
		fi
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
	' || true
	if jstack_memory_gbrain_enabled 2>/dev/null; then
		printf 'gbrain=true\n'
	fi
}

# Return unmet, structured stage outputs (one diagnostic per line).
# Hook and CLI call the same function so Stop and end cannot disagree.
jstack_gate_missing() {
    local file=$1 mode=${2:-wait}
    [ -f "$file" ] || return 0
    if ! command -v python3 >/dev/null 2>&1; then
        echo "门禁检查需要 python3"
        return 0
    fi
    python3 -sEB "${BASH_SOURCE[0]%/*}/gate.py" check "$file" --mode "$mode" --repo "${JSTACK_REPO:-$PWD}"
}
