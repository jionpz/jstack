#!/usr/bin/env bash
set -euo pipefail

root=$1
shift
host=github.com
repo=jionpz/jstack
gh_repo="${host}/${repo}"

die() {
	printf 'jstack release: %s\n' "$*" >&2
	exit 1
}

case "${1:-}" in
--check|--publish) [ "$#" -eq 1 ] || die "用法：./jstack release --check|--publish" ;;
*) die "用法：./jstack release --check|--publish" ;;
esac

cd "$root"
[ "$(git rev-parse --show-toplevel)" = "$root" ] || die "需要 JStack Git checkout"
require_clean() {
	[ -z "$(git status --porcelain)" ] || die "候选 checkout 必须干净"
}
require_clean
candidate=$(git rev-parse HEAD)
version=$(jq -er '.version | strings' package.json)
tag="v${version}"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || die "package.json 必须指定稳定 SemVer"

require_candidate() {
	local main ci
	main=$(gh api --hostname "$host" "repos/$repo/git/ref/heads/main" --jq .object.sha)
	[ "$candidate" = "$main" ] || die "候选 $candidate 与官方 main $main 不一致"
	ci=$(gh run list --repo "$gh_repo" --workflow check.yml --commit "$candidate" \
		--branch main --event push --limit 1 --json status,conclusion \
		--jq 'any(.[]; .status == "completed" and .conclusion == "success")')
	[ "$ci" = true ] || die "官方 main 的候选提交尚未通过 CI"
}

require_new_version() {
	local published
	published=$(gh api --hostname "$host" --paginate "repos/$repo/releases?per_page=100" \
		--jq '.[] | select(.draft == false and .prerelease == false) | .tag_name')
	printf '%s\n' "$published" | python3 -IB -c '
import re, sys
pattern = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
candidate = tuple(map(int, pattern.fullmatch(sys.argv[1]).groups()))
published = [tuple(map(int, match.groups())) for line in sys.stdin if (match := pattern.fullmatch(line.strip()))]
sys.exit(any(release >= candidate for release in published))
' "$tag" || die "${tag} 必须高于已发布的稳定版"
}

require_candidate
require_new_version
smoke_log=$(mktemp)
trap 'rm -f "$smoke_log"' EXIT
./jstack check --smoke | tee "$smoke_log"
require_clean
[ "$(git rev-parse HEAD)" = "$candidate" ] || die "验收期间 HEAD 已变动"
printf '已验证 %s（%s）\n' "$tag" "$candidate"
[ "$1" = --publish ] || exit 0

require_candidate
require_new_version
existing=$(git ls-remote "https://github.com/$repo.git" "refs/tags/$tag" "refs/tags/$tag^{}")
if [ -z "$existing" ]; then
	gh api --hostname "$host" --method POST "repos/$repo/git/refs" -f "ref=refs/tags/$tag" -f "sha=$candidate" >/dev/null
else
	commit=$(printf '%s\n' "$existing" | awk -v ref="refs/tags/$tag" '$2==ref {tag=$1} $2==ref"^{}" {peeled=$1} END {print (peeled ? peeled : tag)}')
	[ "$commit" = "$candidate" ] || die "$tag 已指向其他提交，请选择新版本"
fi

notes="验证提交：${candidate}。静态 CI、Claude Code 和 Pi smoke 已通过。"
for harness in omp cursor codex; do
	if [ "$harness" = codex ] && grep -qxF '✓ codex smoke 离线通过（模型、Hook、委派未验证）' "$smoke_log"; then
		result="离线通过（模型、Hook、委派未验证）"
	elif grep -q "^✓ ${harness} smoke 通过$" "$smoke_log"; then
		result="通过"
	elif grep -q "^! ${harness} smoke 未通过或未安装" "$smoke_log"; then
		result="未通过或未安装"
	else
		result="未运行"
	fi
	notes=$(printf '%s\n- %s smoke %s' "$notes" "$harness" "$result")
done
gh release create "$tag" --repo "$gh_repo" --verify-tag --latest --generate-notes --notes "$notes"
