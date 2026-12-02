#!/usr/bin/env bash
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT HUP INT TERM

REAL_GIT=$(command -v git)
BIN="$T/bin"
FIXTURE="$T/fixture"
LOG="$T/calls.log"
mkdir -p "$BIN" "$FIXTURE"
FIXTURE=$(cd "$FIXTURE" && pwd -P)
: >"$LOG"

failures=0

check() {
	local label=$1
	shift
	if "$@"; then
		printf '✓ %s\n' "$label"
	else
		printf '✗ %s\n' "$label"
		failures=$((failures + 1))
	fi
}

contains() {
	grep -Fq -- "$1" "$2"
}

no_writes() {
	! grep -Eq '^(gh-api-post|gh-release-create)[[:space:]]' "$LOG"
}

no_git_network_writes() {
	! grep -Eq '^git (push|clone|fetch)( |$)' "$LOG"
}

reset_calls() {
	: >"$LOG"
}

cat >"$BIN/git" <<'SH'
#!/usr/bin/env bash
set -eu
printf 'git' >>"$RELEASE_CALLS"
printf ' %s' "$@" >>"$RELEASE_CALLS"
printf '\n' >>"$RELEASE_CALLS"
case "${1:-}" in
ls-remote)
	printf '%s\n' ""
	;;
push|fetch|clone)
	printf 'blocked real git network/write command: %s\n' "$*" >&2
	exit 97
	;;
*)
	exec "$REAL_GIT" "$@"
	;;
esac
SH

cat >"$BIN/gh" <<'SH'
#!/usr/bin/env bash
set -eu
case "${1:-}" in
api)
	case " $* " in
	*" --method POST "*)
		printf 'gh-api-post %s\n' "$*" >>"$RELEASE_CALLS"
		printf '{}\n'
		;;
	*)
		printf 'gh-api-read %s\n' "$*" >>"$RELEASE_CALLS"
		case "$*" in
		*"git/ref/heads/main"*) printf '%s\n' "$RELEASE_MAIN_SHA" ;;
		*"releases?per_page=100"*) printf '%s\n' "${RELEASE_PUBLISHED_TAGS:-}" ;;
		*) printf 'unexpected gh api call: %s\n' "$*" >&2; exit 98 ;;
		esac
	esac
	;;
run)
	[ "${2:-}" = list ] || exit 98
	printf 'gh-run-list %s\n' "$*" >>"$RELEASE_CALLS"
	printf '%s\n' "$RELEASE_CI_RESULT"
	;;
release)
	printf 'gh-release-create %s\n' "$*" >>"$RELEASE_CALLS"
	;;
*)
	printf 'unexpected gh command: %s\n' "$*" >&2
	exit 98
	;;
esac
SH

cat >"$FIXTURE/jstack" <<'SH'
#!/usr/bin/env bash
set -eu
printf 'jstack %s\n' "$*" >>"$RELEASE_CALLS"
[ "$#" -eq 2 ] && [ "$1" = check ] && [ "$2" = --smoke ] || exit 99
if [ "${RELEASE_SMOKE_RESULT:-0}" -ne 0 ]; then
	printf 'stub smoke failure\n' >&2
	exit "$RELEASE_SMOKE_RESULT"
fi
printf '✓ omp smoke 通过\n'
printf '! cursor smoke 未通过或未安装（尽力而为）\n'
SH
chmod +x "$BIN/git" "$BIN/gh" "$FIXTURE/jstack"

"$REAL_GIT" init -q "$FIXTURE"
"$REAL_GIT" -C "$FIXTURE" config user.name "jstack release fixture"
"$REAL_GIT" -C "$FIXTURE" config user.email "jstack-release@example.invalid"
printf '{"version":"1.2.3"}\n' >"$FIXTURE/package.json"
"$REAL_GIT" -C "$FIXTURE" add package.json jstack
"$REAL_GIT" -C "$FIXTURE" commit -qm "release fixture"
SHA=$("$REAL_GIT" -C "$FIXTURE" rev-parse HEAD)

export REAL_GIT RELEASE_CALLS="$LOG" RELEASE_MAIN_SHA="$SHA"
export RELEASE_CI_RESULT=true RELEASE_SMOKE_RESULT=0
export PATH="$BIN:$PATH"

run_release() {
	(
		cd "$FIXTURE"
		LC_ALL=C bash "$ROOT/scripts/release.sh" "$FIXTURE" "$1"
	)
}

reset_calls
if run_release --check >"$T/check.out" 2>"$T/check.err"; then
	check "--check 展示版本和完整候选 SHA" \
		contains "已验证 v1.2.3（${SHA}）" "$T/check.out"
else
	check "--check 正常通过" false
	cat "$T/check.err" >&2
fi
check "--check 仅运行只读验收" no_writes

reset_calls
RELEASE_CI_RESULT=false
export RELEASE_CI_RESULT
if run_release --publish >"$T/ci.out" 2>"$T/ci.err"; then
	check "CI 失败时拒绝发布" false
else
	check "CI 失败信息面向用户可读" \
		contains "官方 main 的候选提交尚未通过 CI" "$T/ci.err"
fi
check "CI 失败不会调用任何写端点" no_writes

reset_calls
RELEASE_CI_RESULT=true
RELEASE_PUBLISHED_TAGS=v1.3.0
export RELEASE_CI_RESULT RELEASE_PUBLISHED_TAGS
if run_release --publish >"$T/version.out" 2>"$T/version.err"; then
	check "版本倒退时拒绝发布" false
else
	check "版本倒退错误包含该版本" contains "v1.2.3 必须高于已发布的稳定版" "$T/version.err"
fi
check "版本倒退不会调用任何写端点" no_writes
unset RELEASE_PUBLISHED_TAGS

reset_calls
RELEASE_CI_RESULT=true
RELEASE_SMOKE_RESULT=23
export RELEASE_CI_RESULT RELEASE_SMOKE_RESULT
if run_release --publish >"$T/smoke.out" 2>"$T/smoke.err"; then
	check "真实 smoke 失败时拒绝发布" false
else
	check "真实 smoke 失败向用户显示失败原因" \
		contains "stub smoke failure" "$T/smoke.err"
fi
check "真实 smoke 失败不会调用任何写端点" no_writes

reset_calls
RELEASE_SMOKE_RESULT=0
export RELEASE_SMOKE_RESULT
if run_release --publish >"$T/publish.out" 2>"$T/publish.err"; then
	check "正常 --publish 成功信息包含版本和完整 SHA" \
		contains "已验证 v1.2.3（${SHA}）" "$T/publish.out"
else
	check "正常 --publish 完成" false
	cat "$T/publish.err" >&2
fi
check "tag 写请求绑定完整候选 SHA" \
	contains "gh-api-post api --hostname github.com --method POST repos/jionpz/jstack/git/refs -f ref=refs/tags/v1.2.3 -f sha=$SHA" "$LOG"
check "release 只到达 gh stub 模拟端点" \
	contains "gh-release-create release create v1.2.3 --repo github.com/jionpz/jstack --verify-tag --latest --generate-notes" "$LOG"
check "Git 远程查询由本地 stub 接管" \
	contains "git ls-remote https://github.com/jionpz/jstack.git refs/tags/v1.2.3 refs/tags/v1.2.3^{}" "$LOG"
check "没有真实 git 推送、clone 或 fetch" no_git_network_writes
check "发布说明记录通过的宿主" contains "omp smoke 通过" "$LOG"
check "发布说明记录未通过或未安装的宿主" contains "cursor smoke 未通过或未安装" "$LOG"
check "发布说明将缺少记录的宿主记为未运行" contains "codex smoke 未运行" "$LOG"

if [ "$failures" -gt 0 ]; then
	printf '%s 个 release 测试断言失败\n' "$failures" >&2
	exit 1
fi
printf 'release 测试全部通过\n'
