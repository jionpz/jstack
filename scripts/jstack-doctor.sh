# shellcheck shell=bash
# jstack doctor 只读诊断模块（由 jstack 主入口 source）。

# doctor：只读列出每个 harness × 作用域装了什么，核对版本漂移与 <repo>/.jstack/lock.json。
doctor_repo_root() {
	local d=${JSTACK_REPO:-$PWD}
	[ -n "$d" ] && [ -d "$d" ] || return 1
	d=$(cd "$d" && pwd -P) || return 1
	while :; do
		[ -f "$d/.jstack/config.json" ] && { printf '%s\n' "$d"; return 0; }
		if [ -d "$d/.git" ] || [ -f "$d/.git" ]; then
			printf '%s\n' "$d"
			return 0
		fi
		[ "$d" = / ] && return 1
		d=$(dirname "$d")
	done
}

doctor_manifest_version() { # <插件目录>
	local f v
	for f in "$1/.claude-plugin/plugin.json" "$1/.cursor-plugin/plugin.json" "$1/.omp-plugin/plugin.json"; do
		[ -f "$f" ] || continue
		v=$(jq -r '.version // empty' "$f" 2>/dev/null) || v=
		if [ -n "$v" ]; then
			printf '%s\n' "$v"
			return 0
		fi
	done
	return 1
}

doctor_add() { # <文件> <harness> <scope> <plugin> <version> <path> <source> <in_repo> <stale>
	printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$2" "$3" "$4" "$5" "$6" "$7" "$8" "$9" >>"$1"
}

built_plugin_version() { # <harness> <plugin>
	local h=$1 p=$2 src
	src="$ROOT/plugins/$p"
	[ "$h" != cursor ] || [ "$p" != pstack ] || src="$ROOT/plugins/pstack-cursor"
	doctor_manifest_version "$src"
}

plugin_is_stale() { # <harness> <plugin> <installed version>
	local expected
	expected=$(built_plugin_version "$1" "$2") || return 1
	[ -n "$expected" ] && [ "$3" != "$expected" ]
}

# 扫描活跃 ADR 数量；超过阈值时提醒归档旧 ADR（不引入集中式 INDEX.md）。
doctor_check_adr_watermark() { # <repo>
	local repo=$1 msg
	[ -n "$repo" ] && [ -d "$repo" ] || return 0
	msg=$(python3 -IB - "$repo" "${JSTACK_ADR_MAX:-}" <<'PY' 2>/dev/null || true
import json
import sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
env_max = sys.argv[2].strip()
adr_rel = "docs/adr"
adr_max = 50
cfg_path = repo / ".jstack/config.json"
if cfg_path.is_file():
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(cfg, dict) and isinstance(cfg.get("domain_docs"), dict):
            dd = cfg["domain_docs"]
            if isinstance(dd.get("adr"), str) and dd["adr"].strip():
                adr_rel = dd["adr"].strip()
            if type(dd.get("adr_max")) is int and dd["adr_max"] > 0:
                adr_max = dd["adr_max"]
    except (OSError, ValueError):
        pass
if env_max.isdigit() and int(env_max) > 0:
    adr_max = int(env_max)
raw = Path(adr_rel)
if raw.is_absolute():
    raise SystemExit(0)
target = (repo / raw).resolve(strict=False)
try:
    target.relative_to(repo)
except ValueError:
    raise SystemExit(0)
if not target.is_dir():
    raise SystemExit(0)
skip = {"readme.md", "template.md", "index.md"}
active = [
    p for p in target.iterdir()
    if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".md" and p.name.lower() not in skip
]
if len(active) > adr_max:
    clean_rel = adr_rel.rstrip("/")
    print(
        f"! 活跃 ADR 水位提醒：{clean_rel} 下有 {len(active)} 篇活跃 ADR（阈值 {adr_max}），"
        f"建议将已取代或陈旧的早期 ADR 移入 {clean_rel}/archive/（保持免冲突文件名，无需维护集中式 INDEX.md）"
    )
PY
	)
	[ -z "$msg" ] || say "$msg" >&2
}

doctor_pi_tree() { # <文件> <已见文件> <包目录>
	local file=$1 seen=$2 pkg=${3%/} plugin v
	[ -d "$pkg" ] || return 0
	pkg=$(cd "$pkg" && pwd -P) || return 0
	[ -f "$pkg/package.json" ] || return 0
	[ "$(jq -r '.name // empty' "$pkg/package.json" 2>/dev/null)" = jstack ] || return 0
	if grep -Fxq "$pkg" "$seen" 2>/dev/null; then
		return 0
	fi
	printf '%s\n' "$pkg" >>"$seen"
	for plugin in pstack spec flow; do
		[ -d "$pkg/plugins/$plugin" ] || continue
		v=$(doctor_manifest_version "$pkg/plugins/$plugin") || v=
		[ -n "$v" ] || v=$(jq -r '.version // empty' "$pkg/package.json" 2>/dev/null) || v=
		[ -n "$v" ] || v=-
		local stale=0
		plugin_is_stale pi "$plugin" "$v" && stale=1
		doctor_add "$file" pi package "$plugin" "$v" "$pkg/plugins/$plugin" "path:$pkg" 0 "$stale"
	done
}

cmd_doctor() {
	local json=0 nofail=0 updates=0 repo= out file="$WORK/doctor-rows" seen="$WORK/doctor-seen" rc=0
	local h scope plugin version path source inrepo stale lock lockver lock_cell n drift=0 stale_n=0 tab
	local pi_agent omp_plugins cursor_plugins codex_plugins id fold proj proj_real
	while [ $# -gt 0 ]; do
		case $1 in
		--json) json=1; shift ;;
		--no-fail) nofail=1; shift ;;
		--updates) updates=1; shift ;;
		--repo)
			repo=${2:?--repo 后面要跟仓库路径}
			[ -d "$repo" ] || die "--repo 指向的目录不存在：${repo}"
			repo=$(cd "$repo" && pwd -P) || die "--repo 指向的目录无法进入：${repo}"
			shift 2
			;;
		*) die "未知参数：$1（用法：./jstack doctor [--json] [--no-fail] [--updates] [--repo <dir>]）" ;;
		esac
	done
	command -v jq >/dev/null || die "doctor 需要 jq"
	[ "$updates" -eq 0 ] || [ "$json" -eq 0 ] || die "--updates 和 --json 不能同时用"
	[ -n "$repo" ] || repo=$(doctor_repo_root) || repo=
	: >"$file"
	: >"$seen"

	# Claude Code：plugin list 跨 scope 返回同一插件的多条记录，全部保留。
	if command -v claude >/dev/null; then
		out=$(claude plugin list --json 2>/dev/null || true)
		if [ -n "$out" ]; then
			printf '%s\n' "$out" |
				jq -r '.[] | select((.id // "") | endswith("@jstack")) |
					[.id, (.scope // ""), (.version // ""), (.installPath // ""),
					 (.readFromFolder // ""), (.folderVersion // ""), (.projectPath // "")]
					| join("\u0001")' 2>/dev/null | tr '\001' '\t' |
				while IFS=$'\t' read -r id scope version path source fold proj; do
					[ -n "$id" ] || continue
					plugin=${id%@*}
					stale=0
					[ -z "$fold" ] || [ "$fold" = "$version" ] || stale=1
					inrepo=0
					if [ -n "$repo" ] && [ "$scope" = project ] && [ -n "$proj" ]; then
						proj_real=$(cd "$proj" 2>/dev/null && pwd -P) || proj_real=$proj
						[ "$proj_real" = "$repo" ] && inrepo=1
					fi
					[ -n "$source" ] || source=marketplace:jstack
					[ -z "$proj" ] || source="$source project:$proj"
					doctor_add "$file" claude-code "$scope" "$plugin" "$version" "$path" "$source" "$inrepo" "$stale"
				done
		fi
	fi

	# Pi package：settings 里的本地路径包，以及 npm node_modules 下的 jstack。
	pi_agent=${PI_AGENT_DIR:-$HOME/.pi/agent}
	doctor_pi_tree "$file" "$seen" "$pi_agent/npm/node_modules/jstack"
	if [ -f "$pi_agent/settings.json" ]; then
		out=$(jq -r '(.packages // [])[] | select(type == "string" and (startswith("npm:") | not))' \
			"$pi_agent/settings.json" 2>/dev/null || true)
		while IFS= read -r path; do
			[ -n "$path" ] || continue
			case $path in
			/*) ;;
			*) path="$pi_agent/$path" ;;
			esac
			doctor_pi_tree "$file" "$seen" "$path"
		done <<<"$out"
	fi

	# OMP：marketplace 缓存目录名里带版本。
	omp_plugins=${OMP_PLUGINS_DIR:-$HOME/.omp/plugins}
	for path in "$omp_plugins"/cache/plugins/jstack___*; do
		[ -d "$path" ] || continue
		h=${path##*/}
		plugin=${h#jstack___}
		plugin=${plugin%%___*}
		version=${h##*___}
		[ -n "$plugin" ] && [ "$version" != "$h" ] && [ -n "$version" ] || continue
		stale=0
		plugin_is_stale omp "$plugin" "$version" && stale=1
		# 用户扩展可能指向另一棵 checkout；与 flow 缓存版本分别核对。
		if [ "$plugin" = flow ] && [ -f "$HOME/.omp/agent/extensions/jstack-flow-gates.ts" ]; then
			source=$(jq -Rr 'select(startswith("export { default } from ")) |
				ltrimstr("export { default } from ") | rtrimstr(";") | fromjson? | strings' \
				"$HOME/.omp/agent/extensions/jstack-flow-gates.ts" | head -1) || source=
			case $source in
			/*) ;;
			*) source="$HOME/.omp/agent/extensions/$source" ;;
			esac
			fold=$(doctor_manifest_version "$(dirname "$(dirname "$source")")") || fold=
			if [ ! -f "$source" ] || [ -z "$fold" ] || [ "$fold" != "$version" ]; then
				stale=1
				source="omp-cache extension:${fold:-unknown}"
			else
				source=omp-cache
			fi
		else
			source=omp-cache
		fi
		doctor_add "$file" omp cache "$plugin" "$version" "$path" "$source" 0 "$stale"
	done

	# Cursor：本地插件目录。
	cursor_plugins=${CURSOR_PLUGINS_DIR:-$HOME/.cursor/plugins}
	for path in "$cursor_plugins"/local/*; do
		[ -d "$path" ] || continue
		plugin=${path##*/}
		version=$(doctor_manifest_version "$path") || continue
		stale=0
		plugin_is_stale cursor "$plugin" "$version" && stale=1
		doctor_add "$file" cursor local "$plugin" "$version" "$path" cursor-local 0 "$stale"
	done

	# Codex：marketplace 缓存是 <CODEX_HOME>/plugins/cache/<marketplace>/<插件>/<版本>。
	codex_plugins=${CODEX_HOME:-$HOME/.codex}/plugins
	for path in "$codex_plugins"/cache/jstack/*/*; do
		[ -d "$path" ] || continue
		plugin=$(dirname "$path")
		plugin=${plugin##*/}
		version=$(jq -r '.version // empty' "$path/.claude-plugin/plugin.json" 2>/dev/null) || version=
		[ -n "$version" ] || version=unknown
		stale=0
		plugin_is_stale codex "$plugin" "$version" && stale=1
		doctor_add "$file" codex cache "$plugin" "$version" "$path" codex-cache 0 "$stale"
	done

	# 仓库 vendor 树。
	if [ -n "$repo" ] && [ ! -L "$repo/.jstack" ] && [ ! -L "$repo/.jstack/vendor" ] &&
		[ ! -L "$repo/.jstack/vendor/plugins" ] && [ -d "$repo/.jstack/vendor/plugins" ]; then
		for path in "$repo/.jstack/vendor/plugins"/*; do
			[ ! -L "$path" ] && [ -d "$path" ] || continue
			plugin=${path##*/}
			version=$(doctor_manifest_version "$path") || continue
			doctor_add "$file" vendor project "$plugin" "$version" "$path" vendor 1 0
		done
	elif [ -n "$repo" ] && [ ! -L "$repo/.jstack" ] && [ ! -L "$repo/.jstack/lock.json" ] && [ -f "$repo/.jstack/lock.json" ]; then
		for plugin in $(jq -r '.plugins // {} | keys[]' "$repo/.jstack/lock.json" 2>/dev/null || true); do
			doctor_add "$file" vendor project "$plugin" "missing" "$repo/.jstack/vendor/plugins/$plugin" vendor 1 0
		done
	fi

	# 核对 lock 与漂移，生成七列。
	lock=
	if [ -n "$repo" ]; then
		project_install_tool doctor "$repo" "$ROOT" || rc=1
		if [ ! -L "$repo/.jstack" ] && [ ! -L "$repo/.jstack/lock.json" ] && [ -f "$repo/.jstack/lock.json" ]; then
			lock="$repo/.jstack/lock.json"
		fi
	fi
	: >"$WORK/doctor-final"
	sort -t "$(printf '\t')" -k1,1 -k2,2 -k3,3 "$file" |
		while IFS=$'\t' read -r h scope plugin version path source inrepo stale; do
			[ -n "$h" ] || continue
			if [ "$stale" = 1 ]; then
				lock_cell=stale
			elif [ "$inrepo" != 1 ]; then
				lock_cell=-
			elif [ -z "$lock" ]; then
				lock_cell=no-lock
			else
				lockver=$(jq -r --arg p "$plugin" \
					'.plugins[$p] | if type == "object" then (.version // empty) else (. // empty) end' \
					"$lock" 2>/dev/null || true)
				if [ -z "$lockver" ]; then
					lock_cell=missing
				elif [ "$lockver" != "$version" ]; then
					lock_cell="drift $version!=$lockver"
				else
					lock_cell=ok
				fi
			fi
			printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$h" "$scope" "$plugin" "$version" "$path" "$source" "$lock_cell" \
				>>"$WORK/doctor-final"
		done

	n=$(wc -l <"$WORK/doctor-final" | tr -d ' ')
	drift=$(awk -F'\t' '$7 ~ /^(drift|missing|stale)( |$)/ { n++ } END { print n + 0 }' "$WORK/doctor-final")
	stale_n=$(awk -F'\t' '$7 == "stale" { n++ } END { print n + 0 }' "$WORK/doctor-final")
	[ "$drift" -eq 0 ] || rc=1
	# jstack models 已删除：旧版生成的文件不再更新，提示用户可手动清理，不替用户删。
	if [ "$json" -eq 0 ]; then
		old_models=
		for f in "$HOME/.claude/rules/pstack-models.md" "$HOME/.cursor/rules/pstack-models.mdc" \
			"$HOME/.omp/agent/rules/pstack-models.md"; do
			[ -f "$f" ] && old_models="${old_models}${old_models:+, }$f"
		done
		for f in "$HOME/.omp/agent/config.yml" "$HOME/.pi/agent/AGENTS.md"; do
			[ -f "$f" ] && grep -q 'jstack:models' "$f" 2>/dev/null && old_models="${old_models}${old_models:+, }${f}（jstack:models 块）"
		done
		[ -z "$old_models" ] || say "! 这些文件由旧版 jstack models 生成，已不再更新，可手动清理：$old_models" >&2
		if [ -f "$repo/.jstack/config.json" ] &&
			python3 -I - "$repo/.jstack/config.json" <<'PY' >/dev/null 2>&1
import json, sys
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
raise SystemExit(0 if "must_stop" in cfg or "must_stop_enabled" in cfg else 1)
PY
		then
			say "! 仓库配置里的 must-stop 已停用（#138）：删掉 must_stop / must_stop_enabled，命令权限交给 harness 与资源侧；接线见 docs/harness/permissions.md" >&2
		fi
	fi
	[ -z "$repo" ] || doctor_check_adr_watermark "$repo"
	if [ "$json" -eq 1 ]; then
		python3 -I - "$WORK/doctor-final" <<'PY'
import json, sys
rows = []
with open(sys.argv[1], encoding="utf-8") as f:
	for line in f:
		line = line.rstrip("\n")
		if not line:
			continue
		parts = line.split("\t")
		if len(parts) < 7:
			continue
		rows.append(dict(zip(("harness", "scope", "plugin", "version", "path", "source", "lock"), parts)))
print(json.dumps(rows, ensure_ascii=False, indent=2))
PY
		[ "$stale_n" -eq 0 ] || say "! ${stale_n} 条安装的记录与构建版本或对应扩展不一致；Claude Desktop 从缓存加载" >&2
		[ "$drift" -eq 0 ] || say "! ${drift} 条安装有版本漂移或与 lock 不一致" >&2
	else
		if [ "$n" -eq 0 ]; then
			say "没有发现 jstack 安装。"
		else
			tab=$(printf '\t')
			if command -v column >/dev/null; then
				{
					printf 'HARNESS\tSCOPE\tPLUGIN\tVERSION\tPATH\tSOURCE\tLOCK\n'
					cat "$WORK/doctor-final"
				} | column -t -s "$tab"
			else
				printf 'HARNESS\tSCOPE\tPLUGIN\tVERSION\tPATH\tSOURCE\tLOCK\n'
				cat "$WORK/doctor-final"
			fi
			say ""
			say "共 ${n} 条安装：${drift} 条与源目录或 lock 不一致（其中 ${stale_n} 条记录版本落后于源目录）。"
		fi
	fi
	if [ "$rc" -ne 0 ] && [ "$nofail" -eq 1 ]; then
		say "! 有版本漂移或 lock 不一致；--no-fail 下不返回失败。" >&2
		rc=0
	fi
	if [ "$updates" -eq 1 ]; then
		[ -n "$repo" ] || die "--updates 需要在 Git 仓库里运行，或传 --repo"
		python3 -IB "$ROOT/scripts/updates.py" --repo "$repo" || rc=1
	fi
	return $rc
}
