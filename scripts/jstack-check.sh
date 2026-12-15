# shellcheck shell=bash
# jstack 静态一致性、预算与仓内体积门禁模块（由 jstack check 加载；行为测试见 tests/test_*.py）。

check_unittest() {
	local runner=(-m unittest) started=$SECONDS status=0
	[ "${JSTACK_CHECK_TIMING:-}" != 1 ] || runner=("$ROOT/scripts/check-unittest.py" "$WORK/unittest-times")
	python3 -I -B "${runner[@]}" discover -s "$ROOT/tests" -p 'test_*.py' >"$WORK/t" 2>&1 || status=$?
	if [ "${JSTACK_CHECK_TIMING:-}" = 1 ]; then
		[ ! -f "$WORK/unittest-times" ] || cat "$WORK/unittest-times" >&2 || :
		printf 'jstack-check-phase\tunittest\telapsed_s=%s\texit=%s\n' "$((SECONDS - started))" "$status" >&2 || :
	fi
	return "$status"
}

check_pstack_cursor() {
	local src="$WORK/check/pstack-cursor-src" out="$WORK/check/pstack-cursor"
	local rc=0 id kind scope from to n total=0 targets="$WORK/cursor-targets"
	local diffs skill_diffs agent_diffs want_skill want_agent unexpected manifest logo hits=
	: >"$targets"; use_plugin pstack; build_into "$src"; cursor_rules >"$WORK/cursor-rules-check"
	while IFS=$'\t' read -r id kind scope from to; do
		if ! cursor_rule_kind_ok "$kind"; then say "✗ Cursor 转换规则 ${id} 的 kind 不认识：${kind}"; rc=1; continue; fi
		[ "$from" = - ] && from=
		n=$(cursor_rule_targets "$src" "$kind" "$scope" "$from" | wc -l | tr -d ' ')
		[ "$n" -eq 0 ] && { say "✗ Cursor 转换规则 ${id} 在 pstack 构建结果里没有命中差异（同步规则表）"; rc=1; }
		total=$((total + 1)); cursor_rule_targets "$src" "$kind" "$scope" "$from" >>"$targets"
	done <"$WORK/cursor-rules-check"
	rm -rf "$out"; mkdir -p "$out"; rsync -a "$src/" "$out/"; convert_pstack_cursor "$out"
	if diff -rq -x node_modules "$out" "$PSTACK_CURSOR" >"$WORK/cursor-diff" 2>&1 &&
		diff <(cd "$out" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) \
			<(cd "$PSTACK_CURSOR" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) >/dev/null; then
		say "✓ plugins/pstack-cursor 与 plugins/pstack 的 Cursor 转换结果一致（$(json_get version "$PSTACK_CURSOR/.cursor-plugin/plugin.json")）"
	else
		say "✗ plugins/pstack-cursor 与转换结果不一致：可能被手改过，或改了规则后未运行 ./jstack build"
		sed 's/^/  /' "$WORK/cursor-diff" | head -20; rc=1
	fi
	diffs=$(diff -rq "$src" "$out" 2>&1 || true)
	skill_diffs=$(printf '%s\n' "$diffs" | grep -cE '/skills/.* differ$' || true)
	agent_diffs=$(printf '%s\n' "$diffs" | grep -cE '/agents/.* differ$' || true)
	want_skill=$(grep -F '/skills/' "$targets" | sort -u | wc -l | tr -d ' ')
	want_agent=$(grep -F '/agents/' "$targets" | sort -u | wc -l | tr -d ' ')
	unexpected=$(printf '%s\n' "$diffs" | grep -vE '/skills/.* differ$|/agents/.* differ$|Only in .*: \.claude-plugin$|Only in .*: \.cursor-plugin$|Only in .*: assets$' || true)
	if [ -z "$unexpected" ] && [ "$skill_diffs" -eq "$want_skill" ] && [ "$agent_diffs" -eq "$want_agent" ]; then
		say "✓ Cursor 转换只改动规则覆盖的文件：skills/ ${skill_diffs}、agents/ ${agent_diffs}（${total} 条规则）"
	else
		say "✗ Cursor 转换改动的文件与规则表不一致：skills/ ${skill_diffs}（规则 ${want_skill}）、agents/ ${agent_diffs}（规则 ${want_agent}）"
		[ -z "$unexpected" ] || printf '%s\n' "$unexpected" | sed "s|$WORK/check/||g; s/^/  /" | head -20; rc=1
	fi
	manifest="$PSTACK_CURSOR/.cursor-plugin/plugin.json"
	if [ ! -f "$manifest" ]; then
		say "✗ plugins/pstack-cursor 缺少 .cursor-plugin/plugin.json"; rc=1
	else
		[ "$(json_get name "$manifest")" = pstack ] || hits="${hits:+$hits, }name"
		[ "$(json_get skills "$manifest")" = ./skills/ ] || hits="${hits:+$hits, }skills"
		[ "$(json_get agents "$manifest")" = ./agents/ ] || hits="${hits:+$hits, }agents"
		[ -f "$PSTACK_CURSOR/skills/poteto-mode/SKILL.md" ] || hits="${hits:+$hits, }poteto-mode"
		[ -f "$PSTACK_CURSOR/agents/poteto-agent.md" ] || hits="${hits:+$hits, }poteto-agent"
		logo=$(json_get logo "$manifest"); [ -z "$logo" ] || [ -f "$PSTACK_CURSOR/$logo" ] || hits="${hits:+$hits, }logo"
		[ ! -d "$PSTACK_CURSOR/.claude-plugin" ] || hits="${hits:+$hits, }.claude-plugin 残留"
		[ -n "$hits" ] && { say "✗ plugins/pstack-cursor 不是完整的 Cursor pstack 产物：${hits}"; rc=1; } ||
			say "✓ plugins/pstack-cursor 是 Cursor 插件 pstack（$(json_get version "$manifest")），skills、agents 和 logo 齐全"
	fi
	grep -rqF 'If you are not in Cursor, read [the harness adapter]' "$PSTACK_CURSOR/skills" 2>/dev/null && { say "✗ pstack-cursor skill 仍有 adapter 提示"; rc=1; } || true
	grep -rqE '^background: true$' "$PSTACK_CURSOR/agents" 2>/dev/null && { say "✗ pstack-cursor agent 仍有 background 字段"; rc=1; } || true
	if ! grep -qF '~/.cursor/projects' "$PSTACK_CURSOR/skills/poteto-mode/scripts/worktree-audit.sh" || grep -qF '~/.claude/projects' "$PSTACK_CURSOR/skills/poteto-mode/scripts/worktree-audit.sh"; then
		say "✗ pstack-cursor 的 worktree-audit.sh 未换成 Cursor 路径"; rc=1
	fi
	if ! grep -qF '[Claude Code adapter](../../docs/harness/claude-code.md)' "$PSTACK_CURSOR/skills/poteto-help/SKILL.md" || grep -qF '[harness adapter](../../docs/harness/agents.md)' "$PSTACK_CURSOR/skills/poteto-help/SKILL.md"; then
		say "✗ pstack-cursor 的 poteto-help 未换回 Claude Code adapter 链接"; rc=1
	fi
	return "$rc"
}

check_fast_path_protocols() {
	local out
	if ! out=$(python3 -IB - "$ROOT" "$ROOT/plugins/flow/protocols" 2>&1 <<'PY'
import importlib.util, sys
from pathlib import Path
root, proto_dir = Path(sys.argv[1]), Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("compile_protocols", root / "scripts/compile-protocols.py")
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
if not proto_dir.is_dir(): print(f"✗ 缺少快路径协议目录：{proto_dir}"); sys.exit(1)
found, expected = sorted(p.name for p in proto_dir.glob("*.md")), sorted(f"{n}.md" for n in mod.PROTOCOL_NAMES)
if found != expected: print(f"✗ 快路径协议文件清单不匹配：发现 {found}，预期 {expected}"); sys.exit(1)
counts = {n: mod.check_protocol_text(n, (proto_dir / f"{n}.md").read_text(encoding="utf-8")) for n in mod.PROTOCOL_NAMES}
worst = max(counts, key=counts.get)
print(f"✓ 快路径协议：5 份自包含协议体积均 <= {mod.MAX_PROTOCOL_TOKENS} Tokens（最大 {worst}={counts[worst]}：" + ", ".join(f"{k}={counts[k]}" for k in mod.PROTOCOL_NAMES) + "）且无二次 SKILL.md 跳转")
PY
	); then say "✗ 快路径协议校验失败："; printf '%s\n' "$out" | sed 's/^/  /'; return 1; fi
	say "$out"
}

check_route_budget() {
	local route="$ROOT/src/flow/skills/route" hook="$ROOT/src/flow/hooks/prompt.sh"
	local skill="$route/SKILL.md" cmds="$route/commands.txt" stage="$route/stage.sh" bytes fm_bytes
	[ -f "$skill" ] || { say "✗ 缺少 $skill"; return 1; }
	bytes=$(wc -c <"$skill" | tr -d ' ')
	[ "$bytes" -le 8192 ] || { say "✗ route/SKILL.md 超出上下文预算：${bytes} > 8192 字节，把细节移到 reference.md"; return 1; }
	fm_bytes=$(awk 'BEGIN{in_fm=0} /^---$/{in_fm++; if(in_fm==2){print; exit}} in_fm>=1{print}' "$skill" | wc -c | tr -d ' ')
	[ "$fm_bytes" -le 400 ] || { say "✗ route/SKILL.md YAML frontmatter 超出常驻预算：${fm_bytes} > 400 字节"; return 1; }
	[ -f "$cmds" ] || { say "✗ 缺少子命令单一事实源：$cmds"; return 1; }
	grep -qF 'commands.txt' "$stage" && grep -qF 'commands.txt' "$hook" || { say "✗ stage.sh 或 prompt.sh 未引用 commands.txt 单一事实源"; return 1; }
	say "✓ route/SKILL.md 体积符合预算（正文 ${bytes} / 8192 字节，frontmatter ${fm_bytes} / 400 字节）且子命令单一来源完整"
}

check_dogfood_vendor() {
	local vendor="$ROOT/.jstack/vendor" p drifted="" built_hash vendor_hash
	if [ ! -d "$vendor/plugins" ]; then
		[ -f "$ROOT/.jstack/lock.json" ] || return 0
		say "✗ dogfood .jstack/vendor 未水合（lock 存在）；先运行 ./jstack hydrate --repo ."; return 1
	fi
	for p in $PLUGINS; do
		if [ ! -d "$ROOT/plugins/$p" ] || [ ! -d "$vendor/plugins/$p" ]; then drifted="${drifted}${drifted:+, }plugins/$p"; continue; fi
		built_hash=$(tree_hash "$ROOT/plugins/$p") || return 1
		vendor_hash=$(tree_hash "$vendor/plugins/$p") || return 1
		[ "$built_hash" = "$vendor_hash" ] || drifted="${drifted}${drifted:+, }plugins/$p"
	done
	if [ ! -f "$ROOT/.claude-plugin/marketplace.json" ] || [ ! -f "$vendor/.claude-plugin/marketplace.json" ] ||
		! cmp -s "$ROOT/.claude-plugin/marketplace.json" "$vendor/.claude-plugin/marketplace.json"; then
		drifted="${drifted}${drifted:+, }marketplace.json"
	fi
	[ -z "$drifted" ] || { say "✗ dogfood .jstack/vendor 与当前 plugins/ 构建树不一致（${drifted}）；运行 ./jstack refresh --repo . 刷新"; return 1; }
	say "✓ dogfood .jstack/vendor 与当前 plugins/ 构建树一致"
}

check_patch_sequence() {
	local dir=$1 plugin=$2 i=0 base exp bad= f
	[ -d "$dir" ] || return 0
	for f in "$dir"/*.patch; do
		[ -e "$f" ] || continue
		i=$((i + 1)); base=$(basename "$f"); exp=$(printf '%04d-' "$i")
		case $base in "$exp"*.patch) ;; *) bad="${bad}${bad:+, }${base}" ;; esac
	done
	[ "$i" -eq 0 ] || { [ -z "$bad" ] && say "✓ patches/${plugin} 补丁序号连续（0001..$(printf '%04d' "$i")）" || { say "✗ patches/${plugin} 补丁序号不连续或命名不规范：${bad}"; return 1; }; }
}

check_static_artifacts() {
	local rc=0 p hits bad_yaml hooks_rel rel
	for p in $PLUGINS; do
		use_plugin "$p"; check_patch_sequence "$PATCHES" "$PLUGIN" || rc=1; build_into "$WORK/check/$p"
		if diff -rq -x node_modules "$WORK/check/$p" "$OUT" >"$WORK/diff" 2>&1 &&
			diff <(cd "$WORK/check/$p" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) \
				<(cd "$OUT" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) >/dev/null; then
			say "✓ plugins/${PLUGIN} 与 upstream/ 加 patches/ 的构建结果一致（$(json_get version "$OUT/$MANIFEST")）"
		else
			say "✗ plugins/${PLUGIN} 与构建结果不一致：可能被手改过，或改了补丁后没有运行 ./jstack build"
			sed 's/^/  /' "$WORK/diff" | head -20; rc=1
		fi
		if [ -n "$OWN" ]; then say "- ${PLUGIN} 没有上游，跳过锁文件校验"
		elif [ "$(json_get tree "$LOCK")" = "$(tree_hash "$VENDOR")" ]; then
			say "✓ upstream/${PLUGIN} 与锁文件一致（$(json_get version "$LOCK") @ $(json_get sha "$LOCK" | cut -c1-7)）"
		else say "✗ upstream/${PLUGIN} 与 upstream/${PLUGIN}.lock.json 记录的内容对不上：副本只能由 ./jstack sync 写入"; rc=1; fi
		if [ -z "$OWN" ] && hits=$(grep -rnIE '(\$HOME|~)/\.cursor/|agent-transcripts' --exclude='*.md' --exclude-dir=node_modules "$OUT"); then
			say "✗ plugins/${PLUGIN} 的脚本里还有写死的 Cursor 路径，需要补丁："; printf '%s\n' "$hits" | sed "s|$ROOT/||; s/^/  /" | head -20; rc=1
		elif [ -z "$OWN" ]; then say "✓ plugins/${PLUGIN} 的脚本里没有写死的 Cursor 路径"; fi
		hits=$(fm_unknown_keys 'name|description|when_to_use|argument-hint|arguments|disable-model-invocation|user-invocable|allowed-tools|disallowed-tools|model|effort|context|agent|background|hooks|paths|shell|metadata|license|compatibility|icon|color' "$OUT"/skills/*/SKILL.md "$OUT"/skills/*/*/SKILL.md
			fm_unknown_keys 'name|description|tools|disallowedTools|model|maxTurns|autoCompactWindow|skills|memory|background|effort|isolation|color|omitClaudeMd|experimental' "$OUT"/agents/*.md)
		bad_yaml=$(fm_plain_colon "$OUT"/skills/*/SKILL.md "$OUT"/skills/*/*/SKILL.md)
		[ -z "$bad_yaml" ] || { say "✗ plugins/${PLUGIN} frontmatter 有未加引号的「: 」值："; printf '%s\n' "$bad_yaml" | sed 's/^/  /' | head -10; rc=1; }
		[ -z "$hits" ] && say "✓ plugins/${PLUGIN} 的 skill 和 agent frontmatter 都是 Claude Code 认识的键" || { say "✗ plugins/${PLUGIN} frontmatter 有未知键："; printf '%s\n' "$hits" | sed 's/^/  /' | head -20; rc=1; }
		hits=$(grep -rhoE 'Skill tool[^.]*' --include='*.md' "$OUT" | grep -oE '"[a-z0-9-]+"' | tr -d '"' | sort -u |
			while read -r s; do [ -f "$OUT/skills/$s/SKILL.md" ] || grep -qE "\"\./skills/([^\"]*/)?$s\"" "$OUT/.claude-plugin/plugin.json" || echo "$s"; done || true)
		[ -z "$hits" ] && say "✓ plugins/${PLUGIN} 里的 skill 调用的 skill 都已收录" || { say "✗ plugins/${PLUGIN} 引用了未收录 skill：$(echo $hits)"; rc=1; }
		if [ "$MANIFEST" != .cursor-plugin/plugin.json ] && [ -f "$OUT/.cursor-plugin/plugin.json" ]; then
			hits=
			[ "$(json_get name "$OUT/.cursor-plugin/plugin.json")" = "$PLUGIN" ] || hits="name"
			[ "$(json_get version "$OUT/.cursor-plugin/plugin.json")" = "$(json_get version "$OUT/$MANIFEST")" ] || hits="${hits:+$hits, }version"
			grep -q '"skills"[[:space:]]*:' "$OUT/.cursor-plugin/plugin.json" || hits="${hits:+$hits, }skills"
			if grep -q '"hooks"[[:space:]]*:' "$OUT/.cursor-plugin/plugin.json"; then
				hooks_rel=$(json_get hooks "$OUT/.cursor-plugin/plugin.json")
				if [ ! -f "$OUT/$hooks_rel" ]; then hits="${hits:+$hits, }hooks 文件不存在"
				elif ! jq -e '(.version == 1) and (.hooks | keys == ["beforeSubmitPrompt"]) and (.hooks.beforeSubmitPrompt | length == 1)' "$OUT/$hooks_rel" >/dev/null 2>&1; then
					hits="${hits:+$hits, }hooks 事件不完整"
				fi
			fi
			if grep -q '"skills"[[:space:]]*:' "$OUT/$MANIFEST"; then
				diff <(grep -o '"\./skills/[^"]*"' "$OUT/$MANIFEST" | sort) <(grep -o '"\./skills/[^"]*"' "$OUT/.cursor-plugin/plugin.json" | sort) >/dev/null || hits="${hits:+$hits, }skills 列表不一致"
			fi
			[ -z "$hits" ] && say "✓ plugins/${PLUGIN} 的 Cursor manifest 与 Claude manifest 一致（$(json_get version "$OUT/.cursor-plugin/plugin.json")）" || { say "✗ plugins/${PLUGIN} Cursor manifest 不完整：${hits}"; rc=1; }
		fi
	done
	check_pstack_cursor || rc=1
	hits=
	if [ ! -f "$ROOT/package.json" ]; then hits="package.json"
	else
		for rel in plugins/pstack/skills plugins/spec/skills plugins/flow/skills; do
			grep -qF "\"./$rel\"" "$ROOT/package.json" || hits="${hits:+$hits, }$rel 未列出"
			[ -d "$ROOT/$rel" ] || hits="${hits:+$hits, }$rel 不存在"
		done
		grep -qF '"./plugins/flow/extensions/pi.ts"' "$ROOT/package.json" || hits="${hits:+$hits, }plugins/flow/extensions/pi.ts 未列出"
		for rel in pi.ts omp.ts common.ts; do [ -f "$ROOT/plugins/flow/extensions/$rel" ] || hits="${hits:+$hits, }extensions/$rel 不存在"; done
	fi
	[ -z "$hits" ] && say "✓ Pi package manifest 暴露了三个插件的 skills 和 flow 的提示扩展" || { say "✗ Pi package manifest 不完整：${hits}"; rc=1; }
	check_flow_tree_sync "$ROOT" || rc=1
	return "$rc"
}

check_flow_tree_sync() {
	local root=${1:-$ROOT} out
	if [ -n "$(find "$root/src/flow" "$root/plugins/flow" "$root/scripts" \( -name __pycache__ -o -name '*.py[cod]' \) -print -quit 2>/dev/null)" ]; then
		say "✗ 工作区存在 __pycache__/字节码残留"; return 1
	fi
	if git -C "$root" rev-parse --is-inside-work-tree >/dev/null 2>&1 &&
		git -C "$root" ls-files 2>/dev/null | grep -qE '(^|/)__pycache__/|\.py[cod]$'; then
		say "✗ Git 索引存在 __pycache__/字节码残留"; return 1
	fi
	if ! out=$(python3 -IB - "$root/src/flow" "$root/plugins/flow" 2>&1 <<'PY'
import json, re, stat, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
walk = lambda r: {p.relative_to(r).as_posix(): p for p in sorted(r.rglob("*")) if p.is_file() or p.is_symlink()}
sf, df = walk(src), walk(dst)
errs = [f"protocols 下存在非 .md 文件: {k}" for k in sorted(df) if k.startswith("protocols/") and not k.endswith(".md")]
dk = {k for k in df if not k.startswith("protocols/")}
errs.extend(f"plugins/flow 缺失: {k}" for k in sorted(set(sf) - dk))
errs.extend(f"plugins/flow 多出: {k}" for k in sorted(dk - set(sf)))
for k in sorted(set(sf) & dk):
    a, b = sf[k], df[k]
    if k in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json"):
        ja, jb = json.loads(a.read_text(encoding="utf-8")), json.loads(b.read_text(encoding="utf-8"))
        va, vb = ja.pop("version", ""), jb.pop("version", "")
        if ja != jb or not re.fullmatch(re.escape(str(va)) + r"\+jstack\.[0-9a-f]{7}", str(vb)):
            errs.append(f"manifest 除 version 外不一致或版本格式错误: {k}")
    elif a.read_bytes() != b.read_bytes() or bool(a.lstat().st_mode & stat.S_IXUSR) != bool(b.lstat().st_mode & stat.S_IXUSR):
        errs.append(f"内容或可执行位不一致: {k}")
if errs: print("\n".join(errs[:20])); sys.exit(1)
PY
	); then say "✗ src/flow 与 plugins/flow 未同步："; printf '%s\n' "$out" | sed 's/^/  /'; return 1; fi
	say "✓ src/flow 与 plugins/flow 除构建版本戳和 protocols/ 外完全同步，且无 __pycache__"
}

check_repo_size_budget() {
	python3 -IB - "$ROOT" <<'PY'
from pathlib import Path
import subprocess, sys

root = Path(sys.argv[1])
excl = ("upstream/", "patches/", "plugins/", ".jstack/", ".agents/", ".claude/", ".codex/", ".cursor/", ".omp/", ".pi/")
raw = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z"]).decode("utf-8", errors="surrogateescape")
code = docs = tests = evals = other = code_bytes = 0
for rel in raw.split("\0"):
    if not rel or rel.startswith(excl):
        continue
    p = root / rel
    if not p.is_file():
        continue
    data = p.read_bytes()
    n = len(data.splitlines())
    if rel == "jstack" or rel.startswith(("src/", "scripts/")):
        code += n
        code_bytes += len(b''.join(data.split()))
    elif rel.startswith("docs/") or ("/" not in rel and p.suffix == ".md"):
        docs += n
    elif rel.startswith("tests/"):
        tests += n
    elif rel.startswith("evals/"):
        evals += n
    else:
        other += n
total = code + docs + tests + evals + other
errs = []
for label, val, cap in (("自研代码 (jstack+src+scripts)", code, 7800), ("自研文档 (*.md+docs)", docs, 1400), ("自有总行数", total, 16500)):
    if val > cap:
        errs.append(f"{label} {val} > {cap}")
print(f"{'✗' if errs else '✓'} 仓内自研体积门禁：代码 {code}/7800，文档 {docs}/1400，测试 {tests}，评测 {evals}，其他 {other}，自有总计 {total}/16500；代码非空白字节 {code_bytes}（仅诊断）")
if errs:
    print("  超限：" + "；".join(errs), file=sys.stderr)
    sys.exit(1)
PY
}
