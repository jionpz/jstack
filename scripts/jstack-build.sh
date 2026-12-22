# shellcheck shell=bash
# jstack 构建与同步模块（由 jstack 主入口 source）。

# 列出文件 frontmatter 里不在名单 $1 中的顶层键，每行"文件: 键"。不存在的文件跳过。
fm_unknown_keys() {
	local allow=$1 f
	shift
	for f in "$@"; do
		[ -f "$f" ] || continue
		awk 'NR==1 && $0!="---"{exit} NR>1 && /^---$/{exit} NR>1 && /^[A-Za-z_][A-Za-z0-9_-]*:/{sub(/:.*/,""); print}' "$f" |
			grep -vxE "$allow" | sed "s|^|${f#"$ROOT"/}: |" || true
	done
}

# 列出 frontmatter 里未加引号、值中又含「冒号+空格」的行，每行"文件: 行内容"。
# YAML 的 plain scalar 不允许 ": "，Cursor 的加载器遇到这种 frontmatter 会静默丢掉整个 skill。
fm_plain_colon() {
	local f
	for f in "$@"; do
		[ -f "$f" ] || continue
		awk 'NR==1 && $0!="---"{exit} NR>1 && /^---$/{exit}
			NR>1 && /^[A-Za-z_][A-Za-z0-9_-]*:[ \t]/ {
				v = $0; sub(/^[^:]*:[ \t]*/, "", v)
				if (v ~ /^["'"'"'|>\[]/) next
				if (v ~ /: /) print FILENAME ": " $0
			}' "$f"
	done
}

# 把 $1 manifest 里的 version 改成 $2。manifest 可以是 Claude 或 Cursor 方言。
set_manifest_version() {
	local manifest=$1 version=$2
	sed "s/^\([[:space:]]*\"version\":[[:space:]]*\"\)[^\"]*\"/\1$version\"/" "$manifest" >"$manifest.tmp"
	mv "$manifest.tmp" "$manifest"
}

# 把 upstream/ 加补丁构建到 $1。版本号写成 <上游版本>+jstack.<内容哈希>：
# 内容一变版本就变，从 GitHub 安装的机器才收得到更新。上游版本取自锁文件，
# 因为 spec 不收上游的 plugin.json，它的 manifest 由补丁新建。
build_into() {
	local dest=$1 vendor_dir=${2:-$VENDOR} lock_file=${3:-$LOCK} patch manifest version hash
	version=$(json_get version "$lock_file" 2>/dev/null || true)
	[ -d "$vendor_dir" ] && [ -n "$version" ] || die "缺少 ${vendor_dir#"$ROOT"/} 或它的版本号$([ -n "$OWN" ] || echo "，先运行 ./jstack sync $PLUGIN")"
	mkdir -p "$dest"
	rsync -a --delete --exclude node_modules --exclude __pycache__ --exclude '*.pyc' "$vendor_dir/" "$dest/"
	for patch in "$PATCHES"/*.patch; do
		[ -e "$patch" ] || continue
		(cd "$dest" && git apply --check "$patch" 2>/dev/null && git apply "$patch") ||
			die "补丁 $(basename "$patch") 打不上，说明上游改了这段。对照 upstream/$PLUGIN 重做这个补丁；如果上游已经修好，就删掉它。"
	done
	manifest="$dest/$MANIFEST"
	[ -f "$manifest" ] || die "upstream/$PLUGIN 里没有 ${MANIFEST}，patches/$PLUGIN 也没有新建它"
	# 两个 manifest 都排除在哈希外，否则版本号会自我递归。spec/flow 同时带 Claude 和 Cursor 清单。
	hash=$(tree_hash "$dest" ! -path "./.claude-plugin/plugin.json" ! -path "./.cursor-plugin/plugin.json" | cut -c1-7)
	set_manifest_version "$manifest" "$version+jstack.$hash"
	if [ "$MANIFEST" != .cursor-plugin/plugin.json ] && [ -f "$dest/.cursor-plugin/plugin.json" ]; then
		set_manifest_version "$dest/.cursor-plugin/plugin.json" "$version+jstack.$hash"
	fi
	[ "$(json_get version "$manifest")" = "$version+jstack.$hash" ] || die "$PLUGIN 的 plugin.json 里没有 version"
}

build_plugin() {
	local patches
	build_into "$WORK/build/$PLUGIN"
	mkdir -p "$OUT"
	# 插件从这里原地加载，只改动内容变了的文件；node_modules 是 bun 在运行时装的，保留。
	rsync -rlpc --delete --exclude node_modules "$WORK/build/$PLUGIN/" "$OUT/"
	patches=("$PATCHES"/*.patch)
	[ -e "${patches[0]}" ] || patches=()
	say "✓ 已构建 plugins/${PLUGIN}，版本 $(json_get version "$OUT/$MANIFEST")，打了 ${#patches[@]} 个补丁"
}

# Cursor 转换规则表：patches/pstack-cursor/rules.tsv。跳过注释和空行。
cursor_rules() {
	[ -f "$PSTACK_CURSOR_PATCHES/rules.tsv" ] || die "缺少 patches/pstack-cursor/rules.tsv"
	awk -F '\t' '!/^#/ && NF >= 3 { print }' "$PSTACK_CURSOR_PATCHES/rules.tsv"
}

cursor_rule_kind_ok() {
	case $1 in
	drop-paragraph | replace | replace-line | copy-file | manifest) return 0 ;;
	esac
	return 1
}

# 规则在已构建的 Claude 树 $1 里命中的文件；copy-file / manifest 的目标总是算一处。
cursor_rule_targets() { # <dir> <kind> <scope> <from>
	local dir=$1 kind=$2 scope=$3 from=$4 f
	if [ "$from" = - ]; then from=; fi
	case $kind in
	copy-file | manifest)
		printf '%s\n' "$dir/$scope"
		return 0
		;;
	esac
	for f in "$dir"/$scope; do
		[ -f "$f" ] || continue
		case $kind in
		drop-paragraph | replace) grep -qF -- "$from" "$f" && printf '%s\n' "$f" ;;
		replace-line) grep -qxF -- "$from" "$f" && printf '%s\n' "$f" ;;
		esac
	done
}

# 把已构建的 Claude pstack 树 $1 原地转换成 Cursor 产物：按规则改 skill/agent、删 .claude-plugin、
# 用 manifest.json 合并出 .cursor-plugin/plugin.json，最后按转换后的内容写版本号。
convert_pstack_cursor() {
	local dest=$1 id kind scope from to f version hash claude_manifest
	claude_manifest=$dest/.claude-plugin/plugin.json
	[ -f "$claude_manifest" ] || die "${dest#"$ROOT"/} 里没有 .claude-plugin/plugin.json"
	version=$(json_get version "$claude_manifest")
	version=${version%%+jstack.*}
	cp "$claude_manifest" "$WORK/pstack-cursor-claude-manifest.json"
	rm -rf "$dest/.claude-plugin"
	cursor_rules >"$WORK/pstack-cursor-rules"
	while IFS=$'\t' read -r id kind scope from to; do
		cursor_rule_kind_ok "$kind" || die "Cursor 转换规则 ${id} 的 kind 不认识：${kind}"
		if [ "$from" = - ]; then from=; fi
		if [ "$to" = - ]; then to=; fi
		case $kind in
		drop-paragraph | replace | replace-line)
			for f in "$dest"/$scope; do
				[ -f "$f" ] || continue
				case $kind in
				drop-paragraph)
					grep -qF -- "$from" "$f" || continue
					awk -v from="$from" 'skip && $0 == "" { skip = 0; next } { skip = 0 } $0 == from { skip = 1; next } { print }' "$f" >"$f.tmp"
					;;
				replace)
					grep -qF -- "$from" "$f" || continue
					awk -v from="$from" -v to="$to" '{ i = index($0, from); if (i) $0 = substr($0, 1, i - 1) to substr($0, i + length(from)); print }' "$f" >"$f.tmp"
					;;
				replace-line)
					grep -qxF -- "$from" "$f" || continue
					awk -v from="$from" -v to="$to" '$0 == from { $0 = to } { print }' "$f" >"$f.tmp"
					;;
				esac
				mv "$f.tmp" "$f"
			done
			;;
		copy-file)
			[ -f "$PSTACK_CURSOR_PATCHES/$to" ] || die "Cursor 转换规则 ${id} 缺少 patches/pstack-cursor/${to}"
			mkdir -p "$(dirname "$dest/$scope")"
			cp "$PSTACK_CURSOR_PATCHES/$to" "$dest/$scope"
			case $scope in *.sh) chmod 755 "$dest/$scope" ;; esac
			;;
		manifest)
			[ -f "$PSTACK_CURSOR_PATCHES/$to" ] || die "Cursor 转换规则 ${id} 缺少 patches/pstack-cursor/${to}"
			mkdir -p "$(dirname "$dest/$scope")"
			jq -s '.[0] + .[1] | del(."$schema")' "$WORK/pstack-cursor-claude-manifest.json" \
				"$PSTACK_CURSOR_PATCHES/$to" >"$dest/$scope" || die "生成 Cursor manifest 失败"
			;;
		esac
	done <"$WORK/pstack-cursor-rules"
	hash=$(tree_hash "$dest" ! -path "./.cursor-plugin/plugin.json" | cut -c1-7)
	set_manifest_version "$dest/.cursor-plugin/plugin.json" "$version+jstack.$hash"
	[ "$(json_get version "$dest/.cursor-plugin/plugin.json")" = "$version+jstack.$hash" ] ||
		die "Cursor manifest 里没有 version"
}

# 从 upstream/pstack 加补丁构建出 Claude 树，再转换成 Cursor 树到 $1。
build_pstack_cursor() {
	local dest=$1 src="$WORK/pstack-cursor-src"
	rm -rf "$src" "$dest"
	use_plugin pstack
	build_into "$src"
	mkdir -p "$dest"
	rsync -a "$src/" "$dest/"
	convert_pstack_cursor "$dest"
}

build_cursor_plugin() {
	build_pstack_cursor "$WORK/build/pstack-cursor"
	mkdir -p "$PSTACK_CURSOR"
	rsync -rlpc --delete --exclude node_modules "$WORK/build/pstack-cursor/" "$PSTACK_CURSOR/"
	say "✓ 已生成 plugins/pstack-cursor，版本 $(json_get version "$PSTACK_CURSOR/.cursor-plugin/plugin.json")，$(cursor_rules | wc -l | tr -d ' ') 条转换规则"
}

write_release_manifest() {
	local dest=${1:-$ROOT/plugins/release-manifest.json}
	local flow_src_hash flow_out_hash spec_out_hash pstack_out_hash pstack_cursor_hash
	flow_src_hash=$(tree_hash "$ROOT/src/flow") || return 1
	flow_out_hash=$(tree_hash "$ROOT/plugins/flow") || return 1
	spec_out_hash=$(tree_hash "$ROOT/plugins/spec") || return 1
	pstack_out_hash=$(tree_hash "$ROOT/plugins/pstack") || return 1
	pstack_cursor_hash=$(tree_hash "$PSTACK_CURSOR") || return 1
	mkdir -p "$(dirname "$dest")"
	python3 -IB - "$ROOT" "$dest" "$flow_src_hash" "$flow_out_hash" "$spec_out_hash" "$pstack_out_hash" "$pstack_cursor_hash" <<'PY'
import hashlib, json, sys
from pathlib import Path

root = Path(sys.argv[1])
dest = Path(sys.argv[2])
flow_src_h, flow_out_h, spec_out_h, pstack_out_h, pstack_cursor_h = sys.argv[3:]

def read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))

def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

def patch_list(plugin: str) -> list[dict[str, str]]:
    pdir = root / "patches" / plugin
    if not pdir.is_dir():
        return []
    return [
        {"file": p.relative_to(root).as_posix(), "sha256": sha256_file(p)}
        for p in sorted(pdir.glob("*.patch"))
    ]

def upstream_source(plugin: str) -> dict[str, str]:
    lk = read_json(root / "upstream" / f"{plugin}.lock.json")
    return {
        "kind": "upstream",
        "repo": lk["repo"],
        "path": lk["path"],
        "ref": lk["ref"],
        "commit": lk["sha"],
        "upstream_version": lk["version"],
        "tree_sha256": lk["tree"],
    }

pkg_ver = read_json(root / "package.json")["version"]
flow_ver = read_json(root / "plugins/flow/.claude-plugin/plugin.json")["version"]
spec_ver = read_json(root / "plugins/spec/.claude-plugin/plugin.json")["version"]
pstack_ver = read_json(root / "plugins/pstack/.claude-plugin/plugin.json")["version"]
pstack_cursor_ver = read_json(root / "plugins/pstack-cursor/.cursor-plugin/plugin.json")["version"]
cursor_rules_path = root / "patches/pstack-cursor/rules.tsv"

manifest = {
    "schema_version": "1.0",
    "package_version": pkg_ver,
    "plugins": {
        "flow": {
            "name": "flow",
            "version": flow_ver,
            "source": {
                "kind": "in-repo",
                "path": "src/flow",
                "tree_sha256": flow_src_h,
            },
            "patches": [],
            "artifacts": {
                "default": {
                    "path": "plugins/flow",
                    "manifest": ".claude-plugin/plugin.json",
                    "cursor_manifest": ".cursor-plugin/plugin.json",
                    "tree_sha256": flow_out_h,
                }
            },
        },
        "spec": {
            "name": "spec",
            "version": spec_ver,
            "source": upstream_source("spec"),
            "patches": patch_list("spec"),
            "artifacts": {
                "default": {
                    "path": "plugins/spec",
                    "manifest": ".claude-plugin/plugin.json",
                    "cursor_manifest": ".cursor-plugin/plugin.json",
                    "tree_sha256": spec_out_h,
                }
            },
        },
        "pstack": {
            "name": "pstack",
            "version": pstack_ver,
            "source": upstream_source("pstack"),
            "patches": patch_list("pstack"),
            "cursor_rules": {
                "file": cursor_rules_path.relative_to(root).as_posix(),
                "sha256": sha256_file(cursor_rules_path),
            },
            "artifacts": {
                "default": {
                    "path": "plugins/pstack",
                    "manifest": ".claude-plugin/plugin.json",
                    "tree_sha256": pstack_out_h,
                },
                "cursor": {
                    "path": "plugins/pstack-cursor",
                    "manifest": ".cursor-plugin/plugin.json",
                    "version": pstack_cursor_ver,
                    "tree_sha256": pstack_cursor_h,
                },
            },
        },
    },
}

tmp = dest.with_suffix(dest.suffix + ".tmp")
tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
tmp.replace(dest)
PY
}

cmd_build() {
	local p
	for p in $PLUGINS; do
		use_plugin "$p"
		build_plugin
	done
	build_cursor_plugin
	write_release_manifest "$ROOT/plugins/release-manifest.json"
	say "✓ 已生成 plugins/release-manifest.json"
	warn_claude_cache
}

# Claude Desktop 读取 installed_plugins.json 的缓存，不一定和 CLI 的源目录相同。
warn_claude_cache() {
	local file="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json" p version stale
	command -v jq >/dev/null 2>&1 && [ -f "$file" ] || return 0
	for p in $PLUGINS; do
		version=$(json_get version "$ROOT/plugins/$p/.claude-plugin/plugin.json")
		stale=$(jq -r --arg id "$p@$MARKETPLACE" --arg v "$version" '.plugins[$id][]? | select((.version // "") != $v) | "\(.scope // "unknown"): \(.version // "unknown")"' "$file" 2>/dev/null || true)
		[ -z "$stale" ] || say "! Claude $p 缓存版本落后于构建版本 ${version}（${stale}）；运行 ./jstack install --harness claude-code --plugins $p 更新。"
	done
}

sync_plugin() {
	local ref=$1 src="$WORK/upstream-$PLUGIN" stage="$WORK/pick-$PLUGIN" sha version changed path
	local cand_lock="$WORK/lock-$PLUGIN.json" cand_build="$WORK/sync-build/$PLUGIN" cand_cursor="$WORK/sync-build/pstack-cursor" patches
	rm -rf "$src" "$stage" "$cand_build" "$cand_cursor" "$cand_lock"
	say "拉取 $UPSTREAM_REPO @ $ref ..."
	git init -q "$src"
	git -C "$src" remote add origin "$UPSTREAM_REPO"
	[ "$UPSTREAM_PATH" = . ] || git -C "$src" sparse-checkout set "$UPSTREAM_PATH"
	git -C "$src" fetch -q --depth 1 --filter=blob:none origin "$ref"
	git -C "$src" -c advice.detachedHead=false checkout -q FETCH_HEAD
	sha=$(git -C "$src" rev-parse HEAD)
	src="$src/$UPSTREAM_PATH"
	[ -f "$src/$MANIFEST" ] ||
		die "上游 ${sha:0:7} 里没有 $UPSTREAM_PATH/${MANIFEST}，可能上游改了目录结构"
	version=$(json_get version "$src/$MANIFEST")
	if [ -n "$PICK" ]; then
		# 只取 PICK 列出的文件和目录，保留它们在上游的相对路径。
		for path in $PICK; do
			[ -e "$src/$path" ] || die "上游 ${sha:0:7} 里没有 ${path}，可能被改名或删掉了"
			mkdir -p "$stage/$(dirname "$path")"
			cp -R "$src/$path" "$stage/$(dirname "$path")/"
		done
		src=$stage
	fi
	cat >"$cand_lock" <<EOF
{
  "repo": "$UPSTREAM_REPO",
  "path": "$UPSTREAM_PATH",
  "ref": "$ref",
  "sha": "$sha",
  "version": "$version",
  "tree": "$(tree_hash "$src")",
  "synced": "$(date -u +%Y-%m-%d)"
}
EOF
	# 先在临时目录完成补丁、构建与 Cursor 转换；全部通过再原子落盘，失败时工作树保持干净可重跑。
	build_into "$cand_build" "$src" "$cand_lock"
	if [ "$PLUGIN" = pstack ]; then
		mkdir -p "$cand_cursor"
		rsync -a "$cand_build/" "$cand_cursor/"
		convert_pstack_cursor "$cand_cursor"
	fi
	mkdir -p "$VENDOR"
	# 按内容比对（-c），不同步 mtime：新 clone 的文件时间都是当前时间，按时间比会把每个文件都算成变化。
	# macOS 自带的 openrsync 仍会把每个文件列成 ".f..T...."（只是时间不同），计数时要排除这种行。
	changed=$(rsync -rlpci --delete "$src/" "$VENDOR/" | grep -cvE '^\.[^ ]\.\.[tT]\.* ' || true)
	cp "$cand_lock" "$LOCK.tmp.$$"
	mv "$LOCK.tmp.$$" "$LOCK"
	if [ "$changed" = 0 ]; then
		say "上游 $PLUGIN 没有变化（$version @ ${sha:0:7}）"
	else
		say "上游 $PLUGIN 有 $changed 处文件变化（$version @ ${sha:0:7}），已更新 upstream/${PLUGIN}.lock.json"
	fi
	mkdir -p "$OUT"
	rsync -rlpc --delete --exclude node_modules "$cand_build/" "$OUT/"
	patches=("$PATCHES"/*.patch)
	[ -e "${patches[0]}" ] || patches=()
	say "✓ 已构建 plugins/${PLUGIN}，版本 $(json_get version "$OUT/$MANIFEST")，打了 ${#patches[@]} 个补丁"
	if [ "$PLUGIN" = pstack ]; then
		mkdir -p "$PSTACK_CURSOR"
		rsync -rlpc --delete --exclude node_modules "$cand_cursor/" "$PSTACK_CURSOR/"
		say "✓ 已生成 plugins/pstack-cursor，版本 $(json_get version "$PSTACK_CURSOR/.cursor-plugin/plugin.json")，$(cursor_rules | wc -l | tr -d ' ') 条转换规则"
	fi
}

cmd_sync() {
	local p synced=0
	[ $# -le 2 ] || die "用法：./jstack sync [插件 [ref]]"
	for p in ${1:-$PLUGINS}; do
		use_plugin "$p"
		[ -z "$OWN" ] || { [ -z "${1:-}" ] || die "$p 没有上游，直接改 src/$p"; continue; }
		sync_plugin "${2:-main}"
		synced=1
	done
	if [ "$synced" -eq 1 ]; then
		write_release_manifest "$ROOT/plugins/release-manifest.json"
		say "✓ 已更新 plugins/release-manifest.json"
	fi
}
