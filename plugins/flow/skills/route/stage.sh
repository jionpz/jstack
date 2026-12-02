#!/usr/bin/env bash
# 记录当前任务走到 stages.md 的哪个阶段，供 flow 插件的 hooks / 扩展执行门禁。状态文件格式见 lib.sh。
# 会话 id 依次取 JSTACK_SESSION_ID（flow 的 OMP 扩展）、PI_SESSION_ID（Pi）、
# CLAUDE_CODE_SESSION_ID（Claude Code）、CURSOR_CONVERSATION_ID（Cursor）、
# CODEX_SESSION_ID（Codex）、WORKLOOP_SESSION_ID（Workloop）；没有它的 harness 里打印一行说明，什么也不做。
# JSTACK_STAGES_FILE 可覆盖阶段表的路径，只用于测试。
# 变量后紧跟中文标点时必须写成 ${VAR}：macOS 的 bash 3.2 在 UTF-8 locale 下会把标点首字节算进变量名。
set -eu
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
. "$here/lib.sh"
sid=${JSTACK_SESSION_ID:-${PI_SESSION_ID:-${CLAUDE_CODE_SESSION_ID:-${CURSOR_CONVERSATION_ID:-${CODEX_SESSION_ID:-${WORKLOOP_SESSION_ID:-}}}}}}
if [ -z "$sid" ]; then
	echo "jstack: 这个 harness 没有会话 id，阶段门禁不生效"
	exit 0
fi
file=$(jstack_state_file "$sid") || { echo "jstack: 会话 id ${sid} 不能用作文件名，阶段门禁不生效"; exit 0; }
dir=$(dirname "$file")
# 任务启动后仓库以记录为准（#133）：仓库配置、阶段表、待补清单和收尾发布都按记录里的仓库解析，
# 不再看当前目录或环境里的 JSTACK_REPO——从仓库外的目录调用时它们不是任务仓。
if [ -f "$file" ]; then
	recorded_repo=$(jstack_get repo "$file")
	[ -z "$recorded_repo" ] || export JSTACK_REPO=$recorded_repo
fi
stages=${JSTACK_STAGES_FILE:-$here/stages.md}
[ -n "${JSTACK_STAGES_FILE:-}" ] || stages=$(jstack_stages_path "$stages")
pending=$(jstack_pending_file)

usage() {
	cat >&2 <<'EOF'
用法：stage.sh start [--size <XS|S|M|L|XL|Question>] [--ticket <引用>] [--repo <任务仓库目录>] <阶段>,<阶段>,... [--recheck-size]
                                      记录阶段路径并进入第一个阶段；仓库依次取 --repo、JSTACK_REPO、当前目录所在的 git 根、当前目录。
                                      已有记录的会话再 start 只能沿用它记下的仓库，--repo 不能换成别的仓库
      stage.sh enter <阶段> [--ticket <引用>] 进入路径上的某个阶段
      stage.sh size <XS|S|M|L|XL|Question> 更新任务规模
      stage.sh evidence <文本>           记录当前阶段证据；verify 证据写成 "<命令> -> <结果>"
      stage.sh verify [--retry]           执行配置的验证命令，或等待 Stop 已启动的验证
      stage.sh review finding <ID> <说明>      在 review 阶段记录一条发现
      stage.sh review resolution <ID> fixed|dismissed <理由>   记录每条发现的处置
      stage.sh review complete <结论>         所有发现处理完后记录审查结论（允许零发现）
      stage.sh land commit <SHA>         在 land 阶段记录 commit
      stage.sh land pr <URL>             在 land 阶段记录 PR URL
      stage.sh default <文本>            记录一个替用户采用的默认决定，写成 "<决定> -> <理由>"
      stage.sh ask <具体问题>            排队一个问题；本轮回复必须包含该问题
      stage.sh end [--report-file <Markdown 文件或 ->]
                                      所需阶段产出齐全后写运行记录并删除会话记录；
                                      有报告时同时尝试发布到 ticket / PR
      stage.sh show                      打印当前记录
      stage.sh resume [--repo <任务仓库目录>] --ticket <引用>    查找本仓库未结束的运行
      stage.sh resume [--repo <任务仓库目录>] <运行 ID> --from-session <旧会话 ID> --ticket <当前引用>
                                      接管未结束的运行，清除当前票的旧门禁证据
      stage.sh pending [<PR URL> <文本>]  记一条合并后归档待补（PR 还没合）；不带参数时列出本仓库的待补
      stage.sh settled <PR URL>          合并后归档做完，删掉这条待补
EOF
	exit 2
}
die() { printf 'jstack: %s\n' "$*" >&2; exit 1; }
trap '_jstack_release_held_lock' EXIT HUP INT TERM

need_state() { [ -f "$file" ] || die "还没有阶段记录，先运行 stage.sh start <阶段>,<阶段>,..."; }

# 把当前代码树 id 记成阶段 $1 的凭据快照（tree <阶段> <id>），门禁据此判断凭据是否过期。算不出树时什么也不记。
record_tree() {
	local stage=$1 sha
	sha=$(jstack_run_tree "$(jstack_get repo "$file")") || return 0
	# 同一阶段只留最新一棵树：重进 verify 再记 evidence 时替换旧行，旧凭据不再冒充当前代码的凭据。
	{ sed "/^tree $stage /d" "$file"; printf 'tree %s %s\n' "$stage" "$sha"; } | jstack_replace "$file"
}

cmd=${1:-}
[ $# -gt 0 ] && shift
# Extensions and tool hooks can mark a delegated worker. No worker may change
# the parent session state, even though it may inherit the parent session ID.
case $cmd in
start | enter | size | evidence | verify | review | land | default | ask | end | pending | settled | resume)
    [ -z "${JSTACK_SUBAGENT_ID:-}" ] || die "子代理不能修改主会话阶段记录；请将结果交给主会话"
    ;;
esac
case $cmd in
start)
	size=${JSTACK_SIZE:--}
	ticket=${JSTACK_TICKET:-}
	ticket_explicit=0
	repo_opt=
	[ -z "$ticket" ] || ticket_explicit=1
	while [ $# -gt 0 ]; do
		case $1 in
		--size)
			[ $# -ge 2 ] && [ -n "$2" ] || usage
			size=$2
			shift 2
			;;
		--ticket)
			[ $# -ge 2 ] && [ -n "$2" ] || usage
			ticket=$2
			ticket_explicit=1
			shift 2
			;;
		--repo)
			[ $# -ge 2 ] && [ -n "$2" ] || usage
			repo_opt=$2
			shift 2
			;;
		-*) usage ;;
		*) break ;;
		esac
	done
	{ [ $# -eq 1 ] || { [ $# -eq 2 ] && [ "$2" = --recheck-size ]; }; } && [ -n "$1" ] || usage
	case $size in
	- | XS | S | M | L | XL | Question) ;;
	*) die "未知任务规模：${size}（可用：XS、S、M、L、XL、Question）" ;;
	esac
	# 仓库依次取 --repo、JSTACK_REPO、当前目录所在的 git 根、当前目录，记成绝对路径；
	# 之后门禁、收尾报告和 base 都只读记录里的 repo，不再回头读 $PWD（从仓库外的目录调用时 $PWD 不是任务仓）。
	# --repo 给的是仓库里的子目录时也归一化到 git 根：report 和 resume 都拿 git 根和记录比，记成子目录会让它们永远对不上。
	if [ -n "$repo_opt" ]; then
		repo=$(cd "$repo_opt" 2>/dev/null && pwd -P) || die "任务仓库不存在：$repo_opt"
		repo_opt=$(jstack_repo_normalize "$repo")
	fi
	jstack_lock_acquire "$file" || die "无法获取状态文件锁"
	if [ -f "$file" ]; then
		recorded_repo=$(jstack_get repo "$file")
		if [ "$(jstack_get path "$file")" = "$1" ]; then
			# 同一路径重复 start 保留进度；但显式给的 --repo 不能和记录里的仓库不同。
			[ -z "$repo_opt" ] || [ "$repo_opt" = "$recorded_repo" ] ||
				die "本会话的任务仓库已记为 ${recorded_repo}，不能用 --repo 换成 ${repo_opt}"
			echo "jstack: 此路径已经启动，保留当前阶段与证据"
			exit 0
		fi
		die "本会话已有未结束的阶段记录；先 stage.sh show，完成或处理原任务，不能 start 覆盖"
	fi
	repo=${repo_opt:-${JSTACK_REPO:-}}
	if [ -z "$repo" ]; then
		repo=$PWD
	fi
	repo=$(jstack_repo_normalize "$repo") || die "任务仓库不存在：${repo_opt:-${JSTACK_REPO:-$PWD}}"
	# start 之前没有记录可读，脚本开头按当前目录算的阶段表和待补清单可能不是任务仓的，按任务仓库再算一次。
	[ -n "${JSTACK_STAGES_FILE:-}" ] || stages=$(JSTACK_REPO=$repo jstack_stages_path "$here/stages.md")
	pending=$(JSTACK_REPO=$repo jstack_pending_file)
	branch=$(git -C "$repo" branch --show-current 2>/dev/null || true)
	[ -f "$stages" ] || die "找不到阶段表 ${stages}"
	known=$(jstack_stage_rows "$stages" | cut -f1)
	[ -n "$known" ] || die "阶段表 ${stages} 里没有解析出任何阶段"
	printf '%s\n' "$known" | grep -qx execute || die "阶段表 ${stages} 缺少 execute 阶段"
	bad=
	old_ifs=$IFS
	IFS=,
	set -f
	for s in $1; do
		printf '%s\n' "$known" | grep -qxF -- "$s" || bad="${bad:+$bad, }${s:-（空）}"
	done
	set +f
	IFS=$old_ifs
	[ -z "$bad" ] || die "不是 stages.md 里的阶段：${bad}。可用的阶段：$(echo $known)"
	baseline=
	if [ $# -eq 2 ]; then
		printf '%s\n' "$known" | grep -qx review || die "配置的阶段表里没有可追加的 review"
		case ",$1," in
		*,execute,verify,land,*) ;;
		*) die "--recheck-size 需要 execute,verify,land 连续相邻的短路径" ;;
		esac
		baseline=$(python3 "$here/recheck.py" capture "$repo") || die "无法记录改动范围基线"
	fi
	mkdir -p "$dir"
	jstack_cleanup_stale "$dir"
	if [ -z "$ticket" ]; then
		ticket=$(printf '%s\n' "$branch" | sed -n 's/.*[Ii]ssue-\([0-9][0-9]*\).*/#\1/p')
		[ -z "$ticket" ] || ticket_explicit=1
	fi
	[ -n "$ticket" ] || ticket=${branch:--}
	ticket=$(printf '%s' "$ticket" | tr '\r\n' '  ')
	started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
	started_epoch=$(date +%s)
	run=$(date -u +%Y%m%dT%H%M%SZ)-$sid
	base=$(git -C "$repo" rev-parse HEAD 2>/dev/null || true)
	verify_repo=$(JSTACK_REPO=$repo jstack_repo_root) || verify_repo=$repo
	# 代码树基线：门禁用它判断这次运行有没有改动、凭据是否过期。算不出来时门禁退回按阶段指针判断。
	start_tree=$(jstack_run_tree "$repo") || start_tree=
	{
		printf 'path %s\nstage %s\nstarted %s\nstarted_epoch %s\nrun %s\nrepo %s\nticket %s\nticket_explicit %s\nsize %s\nasks 0\nbase %s\n' \
			"$1" "${1%%,*}" "$started" "$started_epoch" "$run" "$repo" "$ticket" "$ticket_explicit" "$size" "${base:--}"
		[ -z "$start_tree" ] || printf 'start_tree %s\n' "$start_tree"
		[ -z "$baseline" ] || printf 'scope-baseline %s\n' "$baseline"
		[ "$verify_repo" = "$repo" ] || printf 'verify_repo %s\n' "$verify_repo"
		verify_status=0
		if [ -f "$verify_repo/.jstack/config.json" ]; then
			python3 -I "$here/verify.py" configured "$verify_repo" "$file" >/dev/null 2>&1 || verify_status=$?
			[ "$verify_status" = 10 ] || printf 'verify_required yes\n'
		fi
	} | jstack_replace "$file"
	jstack_run_snapshot "$file"
	echo "jstack: 阶段路径 $(printf '%s' "$1" | sed 's/,/ → /g')，当前阶段 ${1%%,*}"
	# Workloop 没有 Stop hook：状态照记，但不能让人以为门禁在执行。
	if [ "$sid" = "${WORKLOOP_SESSION_ID:-}" ]; then
		echo "jstack: Workloop 没有 Stop hook，门禁未强制。结束前自己运行 stage.sh show 核对证据，并在收尾摘要的门禁一行写明“本会话阶段门禁未强制（Workloop）”"
	fi
	# 之前停在 PR-ready 的任务：PR 合并后的归档要在这里补上。
	if [ -s "$pending" ]; then
		echo "jstack: 本仓库有 $(grep -c . "$pending") 条合并后归档待补。逐条查 PR 状态：已合并就按 archive 的“合并后”一段做完并运行 stage.sh settled <PR URL>；没合并就留着，不要自己合并"
		sed 's/^/  /' "$pending"
	fi
	;;
enter)
	[ $# -ge 1 ] && [ -n "$1" ] || usage
	stage_name=$1
	shift
	ticket=
	while [ $# -gt 0 ]; do
		case $1 in
		--ticket)
			[ $# -ge 2 ] && [ -n "$2" ] || usage
			ticket=$2
			shift 2
			;;
		*) usage ;;
		esac
	done
	jstack_lock_acquire "$file" || die "无法获取状态文件锁"
	need_state
	path=$(jstack_get path "$file")
	if { [ "$stage_name" = verify ] || [ "$stage_name" = land ]; } &&
		grep -q '^scope-baseline ' "$file" && [[ ",$path," != *,review,* ]]; then
		reason=$(python3 "$here/recheck.py" compare "$(jstack_get repo "$file")" "$file") || die "未完成范围复核"
		if [ -n "$reason" ]; then
			path=${path/verify,land/verify,review,land}
			{ printf 'path %s\n' "$path"; sed '/^path /d' "$file"; } | jstack_replace "$file"
			echo "jstack: 范围复核追加 review（${reason}）"
		fi
	fi
	case ",$path," in
	*",$stage_name,"*) ;;
	*) die "阶段 $stage_name 不在路径 ${path} 上" ;;
	esac
	if [ "$stage_name" = land ] && grep -q '^scope-baseline ' "$file" && [[ ",$path," = *,review,* ]]; then
		missing=$(jstack_gate_missing "$file" | sed -n '/^review /p')
		if [ -n "$missing" ]; then
			jstack_run_snapshot "$file"
			die "$missing"
		fi
	fi
	if [ -n "$ticket" ]; then
		ticket=$(printf '%s' "$ticket" | tr '\r\n' '  ')
		awk -v t="$ticket" '
			BEGIN { explicit_done = 0 }
			$0 == "ticket " t { next }
			/^ticket_explicit / { if (!explicit_done) { print "ticket_explicit 1"; explicit_done = 1 } next }
			{ print }
			END {
				if (!explicit_done) print "ticket_explicit 1"
				print "ticket " t
			}
		' "$file" | jstack_replace "$file"
	fi
	# 每次进入 execute 是一个新的工作单元（L 路径的下一张 ticket）。
	# 旧证据不再满足门禁，但保留成 prior 历史，续跑和收尾摘要仍能看到已经开过的 PR。
	{
		awk -v s="$stage_name" '
			/^stage / { print "stage " s; next }
			/^ask / { next }
			s == "execute" && (/^evidence / || /^review / || /^land / || /^tree /) { print "prior " $0; next }
			{ print }
		' "$file"
		printf 'visited %s\n' "$stage_name"
	} | jstack_replace "$file"
	jstack_run_snapshot "$file"
	echo "jstack: 当前阶段 $stage_name"
	;;
size)
	[ $# -eq 1 ] && [ -n "$1" ] || usage
	case $1 in
	XS | S | M | L | XL | Question) ;;
	*) die "未知任务规模：$1（可用：XS、S、M、L、XL、Question）" ;;
	esac
	jstack_lock_acquire "$file" || die "无法获取状态文件锁"
	need_state
	awk -v s="$1" 'BEGIN { done = 0 } /^size / { print "size " s; done = 1; next } { print } END { if (!done) print "size " s }' "$file" | jstack_replace "$file"
	jstack_run_snapshot "$file"
	echo "jstack: 任务规模 $1"
	;;
evidence)
	text=$(printf '%s' "$*" | tr '\r\n' '  ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
	[ -n "$text" ] || die "证据不能为空，写成 \"<命令> -> <结果>\""
	jstack_lock_acquire "$file" || die "无法获取状态文件锁"
	need_state
	stage=$(jstack_get stage "$file")
	{ cat "$file"; printf 'evidence %s %s\n' "$stage" "$text"; } | jstack_replace "$file"
	# verify 证据绑定记录时的代码树：之后代码一变，这条证据就不再算数。
	[ "$stage" != verify ] || record_tree verify
	jstack_run_snapshot "$file"
	echo "jstack: 已记录 ${stage} 阶段证据：${text}"
	;;
verify)
	case $#:${1:-} in
	0:) mode=wait ;;
	1:--retry) mode=retry ;;
	*) usage ;;
	esac
	need_state
	case ",$(jstack_get path "$file")," in
	*,verify,*) ;;
	*) die "当前路径不含 verify" ;;
	esac
	verify_status=0
	verify_result=$(jstack_run_verify "$file" "$mode") || verify_status=$?
	case $verify_status in
	0) echo "jstack: 配置的验证命令通过" ;;
	10) die "仓库没有配置 verify.command" ;;
	*) die "${verify_result:-配置的验证命令未能完成}" ;;
	esac
	;;
review)
    [ $# -ge 2 ] || usage
    jstack_lock_acquire "$file" || die "无法获取状态文件锁"
    need_state
    [ "$(jstack_get stage "$file")" = review ] || die "先 enter review 再记录审查"
    kind=$1; shift
    case $kind in
    finding | resolution)
        [ $# -ge 2 ] || usage
        id=$1; shift
        case $id in '' | *[!a-zA-Z0-9_-]*) die "review finding ID 只能包含字母、数字、下划线和短横线" ;; esac
        if [ "$kind" = finding ]; then
            grep -q "^review finding $id " "$file" && die "review finding ID 已存在：$id"
        else
            grep -q "^review finding $id " "$file" || die "review finding 不存在：$id"
            action=$1; shift
            case $action in fixed | dismissed) ;; *) die "review resolution 必须是 fixed 或 dismissed" ;; esac
        fi
        ;;
    complete) ;;
    *) usage ;;
    esac
    text=$(printf '%s' "$*" | tr '\r\n' '  ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    [ -n "$text" ] || die "review 结论或处置原因不能为空"
    case $kind in
    finding) entry="review finding $id $text" ;;
    resolution) entry="review resolution $id $action $text" ;;
    complete) entry="review complete $text" ;;
    esac
    { cat "$file"; printf '%s\n' "$entry"; } | jstack_replace "$file"
    # 审查结论绑定记录时的代码树：之后代码一变，结论就不再算数。
    [ "$kind" != complete ] || record_tree review
    jstack_run_snapshot "$file"
    echo "jstack: 已记录 $entry"
    ;;
land)
    [ $# -eq 2 ] || usage
    jstack_lock_acquire "$file" || die "无法获取状态文件锁"
    need_state
    [ "$(jstack_get stage "$file")" = land ] || die "先 enter land 再记录落地凭据"
    kind=$1 value=$2
    case $kind in
    commit)
        case $value in '' | *[!0-9a-fA-F]*) die "commit 必须是十六进制 SHA" ;; esac
        # 只收完整的对象 id：短的十六进制串可能是分支名或别的引用，不是落地的那次提交。
        case ${#value} in
        40 | 64) ;;
        *) die "commit 要写完整的提交 SHA（40 或 64 位十六进制），用 git rev-parse HEAD 取" ;;
        esac
        # 写入时就核对，不留到门禁才报：SHA 必须是任务仓库里存在的提交（#135）。
        repo=$(jstack_get repo "$file")
        [ -n "$repo" ] || repo=${JSTACK_REPO:-$PWD}
        object_type=$(git -C "$repo" cat-file -t "$value" 2>/dev/null) ||
            die "commit ${value} 在任务仓库 ${repo} 里不存在，先用 git log 核对"
        # 分支名、标签名（含附注标签对象自己的 SHA）都能解析出提交，但不是落地的那次提交：只收提交对象本身，
        # 且必须是完整对象 id，短前缀在 SHA-256 仓库里也解析得出来。
        [ "$object_type" = commit ] || die "commit 必须是提交对象，${value} 是 ${object_type}"
        # 完整对象 id 必须原样回读（大写也认）；短前缀在 SHA-256 仓库里同样解析得出来，所以要比全值。
        lower=$(printf '%s' "$value" | tr 'A-F' 'a-f')
        resolved=$(git -C "$repo" rev-parse --verify "$lower" 2>/dev/null)
        [ "$resolved" = "$lower" ] || die "commit 要写完整的提交 SHA，用 git rev-parse HEAD 取"
        # 只记录当前 HEAD 历史里的提交：既不是任意对象，也不能是另一个分支上的提交（#135）。
        git -C "$repo" merge-base --is-ancestor "$lower" HEAD 2>/dev/null ||
            die "commit ${value} 不在当前 HEAD 的历史里，无法作为本次落地凭据"
        ;;
    pr)
        case $value in https://*/*/pull/[0-9]* | https://*/*/merge_requests/[0-9]*) ;; *) die "PR URL 应指向 pull 或 merge_requests" ;; esac
        # PR 必须对应已经记录的 land commit，且本地 HEAD 不能再往前走（#135）。
        repo=$(jstack_get repo "$file")
        [ -n "$repo" ] || repo=${JSTACK_REPO:-$PWD}
        land_commit=$(sed -n 's/^land commit //p' "$file" | tail -1)
        [ -n "$land_commit" ] || die "先记录 land commit 再记录 PR URL"
        head=$(git -C "$repo" rev-parse HEAD 2>/dev/null) || die "无法读取当前 HEAD"
        [ "$head" = "$(printf '%s' "$land_commit" | tr 'A-F' 'a-f')" ] ||
            die "当前 HEAD ${head} 与 land commit ${land_commit} 不一致；先提交并重记 land commit，或恢复到该提交"
        # PR 的 head ref 也必须指向这次落地提交（#135）。GitHub 用 refs/pull/N/head，
        # GitLab 用 refs/merge-requests/N/head；这条查询只在记录 PR 时发生，门禁不联网。
        case $value in
        */pull/*) pr_ref="refs/pull/${value##*/}/head" ;;
        */merge_requests/*) pr_ref="refs/merge-requests/${value##*/}/head" ;;
        esac
        remote=origin
        git -C "$repo" remote 2>/dev/null | grep -qx origin || remote=$(git -C "$repo" remote 2>/dev/null | head -1)
        [ -n "$remote" ] || die "仓库没有 remote，无法核实 PR head"
        pr_head=$(GIT_TERMINAL_PROMPT=0 git -C "$repo" ls-remote "$remote" "$pr_ref" 2>/dev/null |
            awk 'NR == 1 { print $1 }')
        [ -n "$pr_head" ] ||
            die "无法读取 ${pr_ref}：PR 不存在、没有权限或网络不可用；核实后再记录"
        [ "$pr_head" = "$(printf '%s' "$land_commit" | tr 'A-F' 'a-f')" ] ||
            die "PR head ${pr_head} 与 land commit ${land_commit} 不一致；先推送并确认 PR 指向当前提交"
        ;;
    *) usage ;;
    esac
    { cat "$file"; printf 'land %s %s\n' "$kind" "$value"; } | jstack_replace "$file"
    jstack_run_snapshot "$file"
    echo "jstack: 已记录 land ${kind}：${value}"
    ;;
default)
	text=$(printf '%s' "$*" | tr '\r\n' '  ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
	[ -n "$text" ] || die "默认决定不能为空，写成 \"<决定> -> <理由>\""
	jstack_lock_acquire "$file" || die "无法获取状态文件锁"
	need_state
	{ cat "$file"; printf 'default %s\n' "$text"; } | jstack_replace "$file"
	jstack_run_snapshot "$file"
	echo "jstack: 已记录默认决定：${text}"
	;;
ask)
    [ $# -gt 0 ] || usage
    jstack_lock_acquire "$file" || die "无法获取状态文件锁"
    need_state
    text=$(printf '%s' "$*" | tr '\r\n' '  ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    case $text in *\?* | *？*) ;; *) die "ask 必须包含一条具体问句（? 或 ？）" ;; esac
    # 只有标点的问题（如 "?"）会让 Stop hook 对任何含问号的回复放行；问题里至少要有一个词。
    if command -v python3 >/dev/null 2>&1; then
        python3 -I -c 'import re, sys; sys.exit(0 if re.search(r"\w", sys.argv[1]) else 1)' "$text" ||
            die "ask 必须包含一条具体问句，不能只有标点"
    fi
    if ! grep -qxF "ask $text" "$file"; then
        asks=$(jstack_get asks "$file")
        case $asks in
        '' | *[!0-9]*) asks=0 ;;
        esac
        asks=$((asks + 1))
        {
            awk -v n="$asks" 'BEGIN { done = 0 } /^asks / { if (!done) { print "asks " n; done = 1 } next } { print } END { if (!done) print "asks " n }' "$file"
            printf 'ask %s\n' "$text"
        } | jstack_replace "$file"
        jstack_run_snapshot "$file"
    fi
    echo "jstack: 已排队问题：${text}"
    ;;
end)
	report_file=
	while [ $# -gt 0 ]; do
		case $1 in
		--report-file)
			[ $# -ge 2 ] && [ -n "$2" ] || usage
			report_file=$2
			shift 2
			;;
		*) usage ;;
		esac
	done
    jstack_lock_acquire "$file" || die "无法获取状态文件锁"
    need_state
    missing=$(jstack_gate_missing "$file")
    [ -z "$missing" ] || die "阶段未完成，不能清除记录：$missing"
	report_tmp=
	if [ "$report_file" = - ]; then
		report_tmp=$(mktemp "${TMPDIR:-/tmp}/jstack-report.XXXXXX") || die "无法创建运行摘要临时文件"
		cat >"$report_tmp"
		report_file=$report_tmp
	fi
	if [ -n "$report_file" ]; then
		[ -f "$report_file" ] || die "运行摘要文件不存在：${report_file}"
		[ -s "$report_file" ] || die "运行摘要不能为空"
	fi
	run=$(jstack_run_finish "$file" "$report_file")
	rm -f "$file" "$file.verify.json" "$file.verify.lock" "$report_tmp"
	jstack_lock_release "$file"
	rm -f "$file.lock"
	echo "jstack: 已清除阶段记录（run ${run}）"
	if [ -n "$report_file" ]; then
		if command -v python3 >/dev/null 2>&1; then
			python3 -IB "$here/report.py" "$run" ||
				die "本地记录已保存；运行 ./jstack report ${run} 重试发布"
		else
			echo "jstack: 本机没有 python3，运行摘要已保存在本地运行记录中"
		fi
	fi
    ;;
show)
	[ $# -eq 0 ] || usage
	if [ -f "$file" ]; then
		sed '/^scope-baseline /d' "$file"
		if [ -s "$file.verify.json" ]; then
			printf 'verify receipt '
			cat "$file.verify.json"
		fi
	else
		echo none
	fi
	;;
resume)
	command -v python3 >/dev/null 2>&1 || die "续跑需要 Python 3.9 或更新版本"
	state_dir=$(jstack_state_dir)
	# 可选的 --repo <目录>：从仓库外的目录续跑时点名任务仓库；不给时用 JSTACK_REPO 或当前目录（#133）。
	repo=
	if [ "${1:-}" = --repo ]; then
		[ -n "${2:-}" ] || usage
		repo=$(jstack_repo_normalize "$2") || die "任务仓库不存在：$2"
		shift 2
	fi
	repo=${repo:-${JSTACK_REPO:-$PWD}}
	case $# in
	2)
		[ "$1" = --ticket ] && [ -n "$2" ] || usage
		python3 -IB "$here/resume.py" find "$state_dir" "$repo" "$2"
		;;
	5)
		[ -n "$1" ] && [ "$2" = --from-session ] && [ -n "$3" ] &&
			[ "$4" = --ticket ] && [ -n "$5" ] || usage
		jstack_state_file "$3" >/dev/null || die "旧会话 ID 不能用作文件名"
		jstack_lock_acquire "$file" || die "无法获取状态文件锁"
		python3 -IB "$here/resume.py" take-over "$state_dir" "$1" "$3" "$5" "$sid" "$repo"
		jstack_run_snapshot "$file"
		jstack_lock_release "$file"
		;;
	*) usage ;;
	esac
	;;
pending)
	if [ $# -eq 0 ]; then
		if [ -s "$pending" ]; then cat "$pending"; else echo none; fi
	else
		text=$(printf '%s' "$*" | tr '\r\n' '  ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
		[ -n "$text" ] || die "待补不能为空，写成 \"<PR URL> <还剩什么>\""
		jstack_lock_acquire "$pending" || die "无法获取待补清单锁"
		mkdir -p "$(dirname "$pending")"
		{ [ ! -f "$pending" ] || awk -v u="${text%% *}" '$1 != u' "$pending"; printf '%s\n' "$text"; } | jstack_replace "$pending"
		jstack_lock_release "$pending"
		echo "jstack: 已记录合并后归档待补：${text}"
	fi
	;;
settled)
	[ $# -eq 1 ] && [ -n "$1" ] || usage
	jstack_lock_acquire "$pending" || die "无法获取待补清单锁"
	[ -s "$pending" ] && awk -v u="$1" '$1 == u { f = 1 } END { exit !f }' "$pending" || die "待补清单里没有 $1"
	awk -v u="$1" '$1 != u' "$pending" | jstack_replace "$pending"
	[ -s "$pending" ] || rm -f "$pending"
	jstack_lock_release "$pending"
	echo "jstack: 已清掉待补：$1"
	;;
*) usage ;;
esac
