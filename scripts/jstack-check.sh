# shellcheck shell=bash
# jstack check 校验辅助模块（由 jstack 主入口 source）。

# stages.md 的 Stages 表第 4 列里的提供者，按首次出现去重（统一调用唯一解析器 stage_table.py）。
stage_providers() {
	python3 -IB "$ROOT/src/flow/skills/route/stage_table.py" providers "$1" 2>/dev/null || true
}

# 用假 HOME 跑 locate.sh，避免命中用户真实的安装。$1 是假 HOME，其余是 locate.sh 的路径。
locate_in() {
	local h=$1
	shift
	HOME=$h CLAUDE_PLUGINS_DIR=$h/.claude/plugins OMP_PLUGINS_DIR=$h/.omp/plugins \
		CURSOR_PLUGINS_DIR=$h/.cursor/plugins PI_AGENT_DIR=$h/.pi/agent CODEX_HOME=$h/.codex bash "$@"
}

# 阶段表的每个提供者在每种安装布局下都找得到：用 plugins/ 产物复制出各布局，从布局自己的 flow 副本运行 locate.sh。
check_locate() {
	local L="$WORK/layouts" want n p v fv lay name flow tree out path bad rc=0 err="$WORK/locate.err"
	local layout_count=0 documented_layouts
	want=$(stage_providers "$ROOT/plugins/flow/skills/route/stages.md")
	[ -n "$want" ] || { say "✗ plugins/flow/skills/route/stages.md 的 Stages 表里没有提供者"; return 1; }
	n=$(printf '%s\n' "$want" | wc -l | tr -d ' ')
	mkdir -p "$L/empty" "$L/omp/.omp/plugins/cache/plugins" "$L/cursor/.cursor/plugins/local" \
		"$L/pi/.pi/agent/npm/node_modules/jstack/plugins"
	L=$(cd "$L" && pwd -P)
	for p in $PLUGINS; do
		v=$(json_get version "$ROOT/plugins/$p/.claude-plugin/plugin.json")
		mkdir -p "$L/claude/.claude/plugins/cache/jstack/$p"
		cp -R "$ROOT/plugins/$p" "$L/claude/.claude/plugins/cache/jstack/$p/$v"
		cp -R "$ROOT/plugins/$p" "$L/omp/.omp/plugins/cache/plugins/jstack___${p}___$v"
		# Codex 安装时把 semver 的构建元数据（+jstack.<hash>）丢掉，缓存目录只留主版本。
		mkdir -p "$L/codex/.codex/plugins/cache/jstack/$p"
		cp -R "$ROOT/plugins/$p" "$L/codex/.codex/plugins/cache/jstack/$p/${v%%+*}"
	done
	cp -R "$ROOT/plugins/pstack-cursor" "$L/cursor/.cursor/plugins/local/pstack"
	cp -R "$ROOT/plugins/spec" "$ROOT/plugins/flow" "$L/cursor/.cursor/plugins/local/"
	cp "$ROOT/package.json" "$L/pi/.pi/agent/npm/node_modules/jstack/"
	cp -R "$ROOT/plugins/pstack" "$ROOT/plugins/spec" "$ROOT/plugins/flow" "$L/pi/.pi/agent/npm/node_modules/jstack/plugins/"
	# 软链入口：项目级接入把入口 skill 链进仓库的发现目录，locate 必须按物理路径找到兄弟插件。
	mkdir -p "$L/link/.agents/skills"
	ln -sfn "$ROOT/plugins/flow/skills/route" "$L/link/.agents/skills/route"
	fv=$(json_get version "$ROOT/plugins/flow/.claude-plugin/plugin.json")
	for lay in \
		"本地 marketplace|$ROOT/plugins/flow|$ROOT/plugins|$L/empty" \
		"Claude GitHub 缓存|$L/claude/.claude/plugins/cache/jstack/flow/$fv|$L/claude|$L/claude" \
		"OMP 缓存|$L/omp/.omp/plugins/cache/plugins/jstack___flow___$fv|$L/omp|$L/omp" \
		"Cursor 本地插件|$L/cursor/.cursor/plugins/local/flow|$L/cursor|$L/cursor" \
		"Pi npm 包|$L/pi/.pi/agent/npm/node_modules/jstack/plugins/flow|$L/pi|$L/pi" \
		"Codex 缓存|$L/codex/.codex/plugins/cache/jstack/flow/${fv%%+*}|$L/codex|$L/codex" \
		"软链入口|$L/link/.agents|$ROOT/plugins|$L/link"; do
		layout_count=$((layout_count + 1))
		IFS='|' read -r name flow tree home <<<"$lay"
		bad=
		if ! out=$(JSTACK_STAGES_FILE= locate_in "$home" "$flow/skills/route/locate.sh" 2>"$err"); then
			bad="locate.sh 失败"
		elif [ "$(printf '%s\n' "$out" | cut -f1)" != "$want" ]; then
			bad="打印的提供者与 stages.md 不一致"
		else
			while IFS= read -r path; do
				case $path in
				"$tree"/*) [ -f "$path" ] || bad="${bad:+$bad, }$path 不存在" ;;
				*) bad="${bad:+$bad, }$path 不在该布局的树里" ;;
				esac
			done < <(printf '%s\n' "$out" | cut -f2)
		fi
		if [ -n "$bad" ]; then
			say "✗ 阶段表提供者在 ${name} 布局下找不全：${bad}"
			sed 's/^/  /' "$err" | head -20
			rc=1
		else
			say "✓ 阶段表的 $n 个提供者在 ${name} 布局下都找得到"
		fi
	done
	documented_layouts=$(sed -nE 's/.*在 ([0-9]+) 种安装布局下核对.*/\1/p' "$ROOT/AGENTS.md")
	if [ "$documented_layouts" = "$layout_count" ]; then
		say "✓ AGENTS.md 记录的安装布局数量与 check 一致（${layout_count} 种）"
	else
		say "✗ AGENTS.md 应写明「在 ${layout_count} 种安装布局下核对」，目前记录为 ${documented_layouts:-未找到}"
		rc=1
	fi
	# 反例：把一个提供者换成不存在的名字，locate.sh 必须失败并点名它。
	sed "s|\`$(printf '%s\n' "$want" | head -1)\`|\`spec:no-such-skill\`|" \
		"$ROOT/plugins/flow/skills/route/stages.md" >"$WORK/stages-bad.md"
	if JSTACK_STAGES_FILE="$WORK/stages-bad.md" locate_in "$L/empty" "$ROOT/plugins/flow/skills/route/locate.sh" >/dev/null 2>"$err"; then
		say "✗ 阶段表里有不存在的提供者 spec:no-such-skill 时，locate.sh 没有失败"
		rc=1
	elif ! grep -qF 'spec:no-such-skill' "$err"; then
		say "✗ locate.sh 失败了，但 stderr 没有点名 spec:no-such-skill："
		sed 's/^/  /' "$err" | head -5
		rc=1
	else
		say "✓ 阶段表里有不存在的提供者时 locate.sh 失败并点名：$(grep -F 'spec:no-such-skill' "$err" | head -1)"
	fi
	return $rc
}

check_repo_config() {
	local r="$WORK/repo-config" flow="$ROOT/plugins/flow" rc=0 out errs
	if [ -f "$ROOT/.jstack/config.json" ]; then
		if ! errs=$(repo_config_errors "$ROOT"); then
			say "✗ 仓库级配置不合法："
			printf '%s\n' "$errs" | sed 's/^/  /' | head -20
			rc=1
		else
			say "✓ 仓库级配置合法"
		fi
	fi
	if ! command -v jq >/dev/null; then
		say "- 没有 jq，跳过仓库级配置的行为用例"
		return $rc
	fi
	mkdir -p "$r/.jstack" "$r/.git" "$r/state"
	cat >"$r/.jstack/config.json" <<'JSON'
{
  "tracker": { "type": "local" },
  "stages_file": ".jstack/stages.md",
  "verify": { "command": "./scripts/verify.sh" },
  "memory": { "gbrain": false },
  "domain_docs": { "adr": "docs/adr", "adr_max": 50 }
}
JSON
cat >"$r/.jstack/stages.md" <<'MD'
# 仓库自己的阶段表

## Stages

| Stage | Output | Gate | Providers |
|---|---|---|---|
| size | One sentence | None | `flow:route` |
| execute | The change | None | `pstack:poteto-mode` |
| verify | Evidence | No evidence means not done | `pstack:principle-prove-it-works` |
| land | Commits | None | `flow:land` |
MD
	if ! errs=$(repo_config_errors "$r"); then
		say "✗ 仓库级配置的正例被误判："
		printf '%s\n' "$errs" | sed 's/^/  /' | head -10
		rc=1
	fi
	# stage.sh 读 stages_file：接受表里的阶段，拒绝表外的阶段。
	if ! out=$(cd "$r" && JSTACK_SESSION_ID=cfg-check JSTACK_STATE_DIR="$r/state" \
		bash "$flow/skills/route/stage.sh" start execute,verify 2>&1); then
		say "✗ 仓库 stages_file：stage.sh start 拒绝了表里的阶段：$out"
		rc=1
	elif (cd "$r" && JSTACK_SESSION_ID=cfg-check JSTACK_STATE_DIR="$r/state" \
		bash "$flow/skills/route/stage.sh" start clarify >/dev/null 2>&1); then
		say "✗ 仓库 stages_file：stage.sh start 接受了表外的 clarify"
		rc=1
	fi
	# prompt.sh 注入仓库配置，route 才能看到 stages_file / tracker / 验证命令。
	out=$(cd "$r" && printf '%s' '{"session_id":"cfg-check"}' |
		JSTACK_STATE_DIR="$r/state" bash "$flow/hooks/prompt.sh" 2>/dev/null)
	case $out in
	*"仓库配置："*"阶段表=.jstack/stages.md"*"验证命令=./scripts/verify.sh"*) ;;
	*)
		say "✗ prompt.sh 没有注入仓库配置：$out"
		rc=1
		;;
	esac
	# 坏配置要报出来，而不是静默当成没有。
	mkdir -p "$r/bad/.jstack" "$r/bad/.git"
	printf '{ "tracker": \n' >"$r/bad/.jstack/config.json"
	if errs=$(repo_config_errors "$r/bad"); then
		say "✗ 非法的仓库配置没有被 check 发现"
		rc=1
	fi
	mkdir -p "$r/badstage/.jstack" "$r/badstage/.git"
	printf '{"stages_file":".jstack/stages.md"}\n' >"$r/badstage/.jstack/config.json"
	printf '# x\n\n## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| clarify | x | x | `flow:route` |\n' >"$r/badstage/.jstack/stages.md"
	if errs=$(repo_config_errors "$r/badstage"); then
		say "✗ 缺 execute 的 stages_file 没有被 check 发现"
		rc=1
	fi
	mkdir -p "$r/escape/.jstack" "$r/escape/.git"
	printf '{"stages_file":"../../etc/passwd"}\n' >"$r/escape/.jstack/config.json"
	if errs=$(repo_config_errors "$r/escape"); then
		say "✗ 越出仓库根的 stages_file 没有被 check 发现"
		rc=1
	fi
	mkdir -p "$r/badmem/.jstack" "$r/badmem/.git"
	printf '{"memory":{"gbrain":"yes"}}\n' >"$r/badmem/.jstack/config.json"
	if errs=$(repo_config_errors "$r/badmem"); then
		say "✗ 非布尔 memory.gbrain 没有被 repo_config_errors 发现"
		rc=1
	fi
	mkdir -p "$r/badadr/.jstack" "$r/badadr/.git"
	printf '{"domain_docs":{"adr":"../../etc","adr_max":0}}\n' >"$r/badadr/.jstack/config.json"
	if errs=$(repo_config_errors "$r/badadr"); then
		say "✗ 非法 domain_docs.adr / adr_max 没有被 repo_config_errors 发现"
		rc=1
	fi
	printf '{"memory":{"gbrain":"nope"}}\n' >"$r/baduser.json"
	if errs=$(user_config_errors "$r/baduser.json"); then
		say "✗ 非布尔用户级 memory.gbrain 没有被 user_config_errors 发现"
		rc=1
	fi
	printf '{"memory":{"gbrain":false},"models":{"claude-code":{}}}\n' >"$r/legacyuser.json"
	if ! errs=$(user_config_errors "$r/legacyuser.json"); then
		say "✗ 合法用户级配置被 user_config_errors 误拒：$errs"
		rc=1
	fi
	if [ "$rc" -eq 0 ]; then
		say "✓ 仓库级配置：current 校验、stages_file、提示注入、坏配置检测都通过"
	fi
	return $rc
}

# doctor 的验收：临时 HOME 构造 Claude / Pi / OMP / Cursor / vendor / lock，核对输出与漂移。
check_doctor() {
	local h="$WORK/doctor-home" r="$WORK/doctor-repo" bin="$WORK/doctor-bin" out rc=0 tree integ pv fv sv
	pv=$(built_plugin_version pi pstack)
	fv=$(built_plugin_version omp flow)
	sv=$(built_plugin_version cursor spec)
	rm -rf "$h" "$r" "$bin"
	mkdir -p "$h/.omp/plugins/cache/plugins/jstack___flow___$fv" \
		"$h/.cursor/plugins/local/spec/.claude-plugin" \
		"$h/.pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin" \
		"$h/.codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin" \
		"$r/.git" "$r/.jstack/vendor/plugins/pstack/.claude-plugin" \
		"$r/.jstack/vendor/plugins/flow/.claude-plugin" "$bin"
	printf '{"name":"jstack","version":"0.1.0"}\n' >"$h/.pi/agent/npm/node_modules/jstack/package.json"
	printf '{"version":"%s"}\n' "$pv" >"$h/.pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin/plugin.json"
	printf '{"version":"%s"}\n' "$sv" >"$h/.cursor/plugins/local/spec/.claude-plugin/plugin.json"
	printf '{"version":"%s"}\n' "$sv" >"$h/.codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin/plugin.json"
	printf '{"version":"9.9.9"}\n' >"$r/.jstack/vendor/plugins/pstack/.claude-plugin/plugin.json"
	printf '{"version":"1.0.0"}\n' >"$r/.jstack/vendor/plugins/flow/.claude-plugin/plugin.json"
	read -r tree integ < <(python3 -I - "$ROOT/scripts/project-install.py" "$r/.jstack/vendor" <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("pi_mod", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
integ, _, tree = mod.vendor_snapshot(Path(sys.argv[2]))
print(tree, integ)
PY
)
	printf '{"version":2,"vendor_mode":"committed","vendor":{"tree":"%s","integrity":"%s"},"plugins":{"pstack":{"version":"9.9.9"},"flow":{"version":"1.0.0"}},"harnesses":{},"managed":{},"recommended":{"pi":{}}}\n' "$tree" "$integ" >"$r/.jstack/lock.json"
	cat >"$bin/claude" <<EOF
#!/usr/bin/env bash
printf '%s\n' '[{"id":"pstack@jstack","version":"9.9.9","scope":"user","installPath":"/fake/user/pstack","readFromFolder":"/fake/src/pstack","folderVersion":"9.9.9"},{"id":"flow@jstack","version":"1.0.0","scope":"project","installPath":"/fake/proj/flow","readFromFolder":"/fake/src/flow","folderVersion":"1.0.0","projectPath":"$r"}]'
EOF
	chmod +x "$bin/claude"

	if ! out=$(PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" --json 2>/dev/null); then
		say "✗ doctor 在构造好的布局上报了失败："
		printf '%s\n' "$out" | head -20 | sed 's/^/  /'
		return 1
	fi
	if ! python3 -I - "$out" "$r" "$pv" "$fv" "$sv" <<'PY'
import json, sys
rows = json.loads(sys.argv[1])
repo = sys.argv[2]
pv, fv, sv = sys.argv[3:6]
def find(h, scope, plugin):
	hits = [r for r in rows if r["harness"] == h and r["scope"] == scope and r["plugin"] == plugin]
	assert hits, f"缺少 {h}/{scope}/{plugin} 行：{rows}"
	return hits[0]
r = find("claude-code", "user", "pstack")
assert r["version"] == "9.9.9" and r["path"] == "/fake/user/pstack" and r["source"] == "/fake/src/pstack"
assert r["lock"] == "-", r
r = find("claude-code", "project", "flow")
assert r["version"] == "1.0.0" and r["lock"] == "ok", r
assert repo in r["source"], r
assert find("pi", "package", "pstack")["version"] == pv
assert find("omp", "cache", "flow")["version"] == fv
assert find("cursor", "local", "spec")["version"] == sv
assert find("codex", "cache", "spec")["version"] == sv
assert find("vendor", "project", "pstack")["lock"] == "ok"
assert find("vendor", "project", "flow")["lock"] == "ok"
assert len(rows) >= 7, len(rows)
PY
	then
		say "✗ doctor --json 的行与构造值不一致"
		rc=1
	fi

	# 篡改 lock：版本漂移要失败；--no-fail 只警告。
	printf '{"version":2,"vendor_mode":"committed","vendor":{"tree":"%s","integrity":"%s"},"plugins":{"pstack":{"version":"9.9.9"},"flow":{"version":"0.0.0"}},"harnesses":{},"managed":{},"recommended":{"pi":{}}}\n' "$tree" "$integ" >"$r/.jstack/lock.json"
	if PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ lock 版本被篡改后 doctor 没有失败"
		rc=1
	fi
	if ! PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" --no-fail >/dev/null 2>&1; then
		say "✗ doctor --no-fail 仍然失败"
		rc=1
	fi
	out=$(PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" --json 2>/dev/null || true)
	printf '%s\n' "$out" | grep -q 'drift' || {
		say "✗ doctor --json 没有报 drift"
		rc=1
	}

	# 各 harness 的旧缓存必须被标为 stale；Codex 读 manifest 而不是目录名。
	printf '{"version":"0.0.0"}\n' >"$h/.pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin/plugin.json"
	printf '{"version":"0.0.0"}\n' >"$h/.cursor/plugins/local/spec/.claude-plugin/plugin.json"
	printf '{"version":"0.0.0"}\n' >"$h/.codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin/plugin.json"
	mv "$h/.omp/plugins/cache/plugins/jstack___flow___$fv" "$h/.omp/plugins/cache/plugins/jstack___flow___0.0.0"
	out=$(PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" --json 2>/dev/null || true)
	if ! printf '%s\n' "$out" | jq -e '[.[] | select(.lock == "stale") | .harness] | (index("pi") != null and index("omp") != null and index("cursor") != null and index("codex") != null)' >/dev/null; then
		say "✗ doctor 没有发现各 harness 的旧缓存"
		rc=1
	fi
	printf '{"version":"%s"}\n' "$pv" >"$h/.pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin/plugin.json"
	printf '{"version":"%s"}\n' "$sv" >"$h/.cursor/plugins/local/spec/.claude-plugin/plugin.json"
	printf '{"version":"%s"}\n' "$sv" >"$h/.codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin/plugin.json"
	mv "$h/.omp/plugins/cache/plugins/jstack___flow___0.0.0" "$h/.omp/plugins/cache/plugins/jstack___flow___$fv"
	mkdir -p "$h/.omp/agent/extensions" "$h/other/plugins/flow/.claude-plugin" "$h/other/plugins/flow/extensions"
	printf '{"version":"0.0.0"}\n' >"$h/other/plugins/flow/.claude-plugin/plugin.json"
	: >"$h/other/plugins/flow/extensions/omp.ts"
	printf 'export { default } from "%s";\n' "$h/other/plugins/flow/extensions/omp.ts" >"$h/.omp/agent/extensions/jstack-flow-gates.ts"
	out=$(PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" --json 2>/dev/null || true)
	printf '%s\n' "$out" | jq -e 'any(.[]; .harness == "omp" and .plugin == "flow" and .lock == "stale")' >/dev/null || rc=1
	# manifest 版本匹配也不能掩盖扩展目标缺失。
	printf '{"version":"%s"}\n' "$fv" >"$h/other/plugins/flow/.claude-plugin/plugin.json"
	rm -f "$h/other/plugins/flow/extensions/omp.ts"
	out=$(PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" --json 2>/dev/null || true)
	printf '%s\n' "$out" | jq -e 'any(.[]; .harness == "omp" and .plugin == "flow" and .lock == "stale")' >/dev/null || { say "✗ OMP 扩展目标缺失时 doctor 没有报错"; rc=1; }
	rm -f "$h/.omp/agent/extensions/jstack-flow-gates.ts"

	# 源目录版本漂移（本地 marketplace 的记录落后）也要失败。
	printf '{"version":2,"vendor_mode":"committed","vendor":{"tree":"%s","integrity":"%s"},"plugins":{"pstack":{"version":"9.9.9"},"flow":{"version":"1.0.0"}},"harnesses":{},"managed":{},"recommended":{"pi":{}}}\n' "$tree" "$integ" >"$r/.jstack/lock.json"
	cat >"$bin/claude" <<EOF
#!/usr/bin/env bash
printf '%s\n' '[{"id":"pstack@jstack","version":"9.9.9","scope":"user","installPath":"/fake/user/pstack","readFromFolder":"/fake/src/pstack","folderVersion":"9.9.10"},{"id":"flow@jstack","version":"1.0.0","scope":"project","installPath":"/fake/proj/flow","readFromFolder":"/fake/src/flow","folderVersion":"1.0.0","projectPath":"$r"}]'
EOF
	chmod +x "$bin/claude"
	if PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" PI_AGENT_DIR="$h/.pi/agent" OMP_PLUGINS_DIR="$h/.omp/plugins" CURSOR_PLUGINS_DIR="$h/.cursor/plugins" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ 源目录版本漂移时 doctor 没有失败"
		rc=1
	fi

	# build 只提示各 scope 的旧缓存；不存在记录时静默。
	mkdir -p "$h/.claude/plugins"
	printf '{"plugins":{"flow@jstack":[{"scope":"local","projectPath":"%s","version":"0.0.0"}]}}\n' "$r" >"$h/.claude/plugins/installed_plugins.json"
	out=$(HOME="$h" CLAUDE_CONFIG_DIR="$h/.claude" warn_claude_cache)
	grep -q 'flow.*local' <<<"$out" || { say "✗ build 没有提醒旧 Claude 缓存"; rc=1; }

	# 伪 CLI 不改变旧缓存：install 必须失败；同 scope 其他项目的记录不能充当本项目。
	cat >"$bin/claude" <<'SH'
#!/usr/bin/env bash
if [ "$1 $2" = "plugin list" ]; then
  printf '%s\n' '[{"id":"flow@jstack","scope":"local","projectPath":"/other"}]'
elif [ "$1 $2 $3" = "plugin marketplace list" ]; then
  printf '%s\n' '[]'
fi
exit 0
SH
	chmod +x "$bin/claude"
	if (cd "$r" && PATH="$bin:$PATH" HOME="$h" CLAUDE_CONFIG_DIR="$h/.claude" install_claude_user local) >"$WORK/claude-install-test" 2>&1; then
		say "✗ Claude 安装接受了旧缓存"
		rc=1
	fi
	grep -q '缓存未更新' "$WORK/claude-install-test" || rc=1
	# 其他项目的同 scope 新版本也不能通过；本项目的记录必须匹配。
	jq -n --arg repo "$(cd "$r" && pwd -P)" --arg p "$(built_plugin_version pi pstack)" --arg s "$(built_plugin_version pi spec)" --arg f "$(built_plugin_version pi flow)" '
		{plugins: {"pstack@jstack": [{scope:"local",projectPath:$repo,version:"0.0.0"},{scope:"local",projectPath:"/other",version:$p}],
		"spec@jstack": [{scope:"local",projectPath:$repo,version:$s}], "flow@jstack": [{scope:"local",projectPath:$repo,version:$f}]}}' >"$h/.claude/plugins/installed_plugins.json"
	if (cd "$r" && PATH="$bin:$PATH" HOME="$h" CLAUDE_CONFIG_DIR="$h/.claude" install_claude_user local) >"$WORK/claude-install-test" 2>&1; then
		say "✗ Claude 安装把其他项目的版本当成本项目"
		rc=1
	fi
	jq --arg v "$(built_plugin_version pi pstack)" '.plugins["pstack@jstack"][0].version = $v' "$h/.claude/plugins/installed_plugins.json" >"$WORK/claude-cache"
	cp "$WORK/claude-cache" "$h/.claude/plugins/installed_plugins.json"
	if ! (cd "$r" && PATH="$bin:$PATH" HOME="$h" CLAUDE_CONFIG_DIR="$h/.claude" install_claude_user local) >"$WORK/claude-install-test" 2>&1; then
		say "✗ Claude 安装没有接受匹配的版本"
		rc=1
	fi

	# Codex 已安装时也必须调用 add；伪 CLI 写出 manifest 来模拟刷新。
	cat >"$bin/codex" <<'SH'
#!/usr/bin/env bash
if [ "$1 $2" = "plugin add" ]; then
  p=${3%@*}
  mkdir -p "$CODEX_HOME/plugins/cache/jstack/$p/cache/.claude-plugin"
  cp "$JSTACK_TEST_ROOT/plugins/$p/.claude-plugin/plugin.json" "$CODEX_HOME/plugins/cache/jstack/$p/cache/.claude-plugin/plugin.json"
  printf '%s\n' "$p" >>"$CODEX_HOME/adds"
fi
SH
	chmod +x "$bin/codex"
	if ! (PATH="$bin:$PATH" HOME="$h" CODEX_HOME="$h/.codex" JSTACK_TEST_ROOT="$ROOT" install_codex_user) >"$WORK/codex-install-test" 2>&1 ||
		[ "$(wc -l <"$h/.codex/adds" | tr -d ' ')" != 3 ]; then
		say "✗ Codex 安装没有刷新并核对缓存"
		rc=1
	fi

	if [ "$rc" -eq 0 ]; then
		say "✓ doctor：七种来源的安装矩阵、--json、lock 漂移、--no-fail 都通过"
	fi
	return $rc
}

# OMP 用户级安装回归：用伪 CLI 跑 install_omp_user，不碰真实 HOME，也不装任何东西。
# 覆盖：干净 shell 首次装齐三个插件、重跑只升级不重装（#87 的 bug）、外层 dir 不泄漏进
# 门禁路径、混合状态只补缺的、CLI 报错要中断且不写门禁入口、不覆盖用户自己的文件。
check_omp_user() {
	local h="$WORK/omp-user-home" bin="$WORK/omp-user-bin" out gate cache native installs upgrades rc=0
	local before_installs before_upgrades fail
	mkdir -p "$h" "$bin"
	gate="$h/.omp/agent/extensions/jstack-flow-gates.ts"
	cache="$h/.omp/plugins/cache/plugins/jstack flow"
	native="$h/.omp/plugins/node_modules/flow"
	mkdir -p "$cache/extensions"
	: >"$cache/extensions/omp.ts"
	mkdir -p "$(dirname "$native")"
	ln -s "$cache" "$native"
	cat >"$bin/omp" <<'SH'
#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >>"$HOME/calls"
case "$1 $2" in
'plugin marketplace')
  case "$3" in
  list) [ -f "$HOME/marketplace" ] && printf 'jstack  local\n' || true ;;
  add) touch "$HOME/marketplace" ;;
  *) exit 19 ;;
  esac ;;
'plugin list')
  [ "${JSTACK_OMP_TEST_FAIL:-}" != list ] || exit 17
  [ "$3" = --json ] || exit 19
  { [ ! -f "$HOME/installed" ] || cat "$HOME/installed"; } |
    jq -Rn --arg path "$HOME/.omp/plugins/cache/plugins/jstack flow" '
      {marketplace: ([inputs | {id:.,scope:"user",entries:[{installPath:$path}]}]
        + [{id:"flow@jstack",scope:"project",entries:[{installPath:"/wrong/project"}]}])}' ;;
'plugin install')
  [ "$4" = --scope ] && [ "$5" = user ] || exit 19
  [ "${JSTACK_OMP_TEST_FAIL:-}" != install ] || exit 17
  if grep -Fxq "$3" "$HOME/installed" 2>/dev/null; then
    printf 'Error: plugin %s is already installed\n' "$3" >&2
    exit 18
  fi
  printf '%s\n' "$3" >>"$HOME/installed" ;;
'plugin upgrade')
  [ "$4" = --scope ] && [ "$5" = user ] || exit 19
  [ "${JSTACK_OMP_TEST_FAIL:-}" != upgrade ] || exit 17
  grep -Fxq "$3" "$HOME/installed" ;;
*) exit 19 ;;
esac
SH
	chmod +x "$bin/omp"
	counts() {
		installs=$(grep -c '^plugin install ' "$h/calls" 2>/dev/null || true)
		upgrades=$(grep -c '^plugin upgrade ' "$h/calls" 2>/dev/null || true)
	}
	rm -f "$h/calls" "$h/installed" "$h/marketplace"

	# 干净 shell 首次安装：三个插件各 install 一次，门禁跟随 OMP 的用户级链接。
	if ! out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" install_omp_user) 2>&1); then
		say "✗ OMP 干净 shell 首次安装失败：$out"
		return 1
	fi
	if ! grep -qxF "export { default } from \"$native/extensions/omp.ts\";" "$gate"; then
		say "✗ OMP 首次安装未写正确的门禁入口"
		return 1
	fi
	counts
	if [ "$installs" != 3 ] || [ "$upgrades" != 0 ]; then
		say "✗ OMP 首次安装没有逐个装齐三个插件（install ${installs} / upgrade ${upgrades}）"
		rc=1
	fi

	# 重跑：已装的走 upgrade，不再 install；被删掉的门禁入口要补回来。
	rm -f "$gate" "$native"
	if ! out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" install_omp_user) 2>&1); then
		say "✗ OMP 重复安装失败：$out"
		rc=1
	fi
	counts
	if ! grep -qxF "export { default } from \"$cache/extensions/omp.ts\";" "$gate" ||
		[ "$installs" != 3 ] || [ "$upgrades" != 3 ]; then
		say "✗ OMP 重跑没有只升级已有插件（install ${installs} / upgrade ${upgrades}）"
		rc=1
	fi

	# 外层恰好有 dir 时，门禁不能写到那个路径。
	if ! out=$( (dir="$h/wrong"; HOME="$h" PATH="$bin:$PATH" install_omp_user) 2>&1) || [ -e "$h/wrong" ]; then
		say "✗ OMP 门禁路径依赖外层 dir：$out"
		rc=1
	fi

	# 混合状态：少一个插件时只补它，其余仍然升级。
	grep -vxF 'spec@jstack' "$h/installed" >"$h/remaining"
	mv "$h/remaining" "$h/installed"
	counts
	before_installs=$installs
	before_upgrades=$upgrades
	if ! out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" install_omp_user) 2>&1); then
		say "✗ OMP 混合安装失败：$out"
		rc=1
	fi
	counts
	if [ "$installs" != "$((before_installs + 1))" ] || [ "$upgrades" != "$((before_upgrades + 2))" ]; then
		say "✗ OMP 混合安装没有只补装缺失的插件（install ${installs} / upgrade ${upgrades}）"
		rc=1
	fi

	# CLI 报错不能被当成成功，也不能留下门禁入口。
	for fail in list upgrade; do
		rm -f "$gate"
		if out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" JSTACK_OMP_TEST_FAIL="$fail" install_omp_user) 2>&1) || [ -e "$gate" ]; then
			say "✗ OMP $fail 失败没有中断，或仍写了门禁入口"
			rc=1
		fi
	done
	grep -vxF 'flow@jstack' "$h/installed" >"$h/remaining"
	mv "$h/remaining" "$h/installed"
	rm -f "$gate"
	if out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" JSTACK_OMP_TEST_FAIL=install install_omp_user) 2>&1) || [ -e "$gate" ]; then
		say "✗ OMP 安装失败被忽略，或仍写了门禁入口"
		rc=1
	fi

	# 用户自己的门禁文件不能被覆盖，也不能透过符号链接写用户文件。
	printf 'user owned\n' >"$gate"
	if out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" install_omp_user) 2>&1) || [ "$(cat "$gate")" != 'user owned' ]; then
		say "✗ OMP 覆盖了用户自己的门禁文件"
		rc=1
	fi
	rm -f "$gate"
	printf '// generated by jstack install\nuser owned\n' >"$h/link-target"
	ln -s "$h/link-target" "$gate"
	if out=$( (unset dir; HOME="$h" PATH="$bin:$PATH" install_omp_user) 2>&1) ||
		[ "$(tail -1 "$h/link-target")" != 'user owned' ]; then
		say "✗ OMP 跟随门禁符号链接写入用户文件"
		rc=1
	fi

	[ "$rc" -ne 0 ] || say "✓ OMP 用户级安装：首次装齐、重跑只升级、混合补装、CLI 报错中断、不覆盖用户文件"
	return "$rc"
}

# 项目级安装：vendor、入口软链、Claude hooks、lock，以及 doctor 的树哈希与入口核对。
# 只比较入口名称、链接目标和内容；ls -l 的分钟级 mtime 会让跨分钟运行误报不幂等。
install_entry_snapshot() {
	python3 - "$1" <<'PY'
import hashlib, json, os, sys
from pathlib import Path
root = Path(sys.argv[1])
rows = []
for name in ('.claude/skills', '.agents/skills', '.codex/agents'):
    directory = root / name
    for entry in sorted(directory.iterdir()):
        value = ('link', os.readlink(entry)) if entry.is_symlink() else ('file', hashlib.sha256(entry.read_bytes()).hexdigest())
        rows.append((str(entry.relative_to(root)), value))
print(json.dumps(rows, sort_keys=True))
PY
}

check_install_project() {
	local h="$WORK/install-home" r="$WORK/install-repo" bin="$WORK/install-bin" out want rc=0
	local d count p e v tree before after link path err="$WORK/install.err"
	rm -rf "$h" "$r" "$bin"
	mkdir -p "$h" "$r" "$bin"
	# mktemp 在 macOS 上给出 /var/...，locate.sh 会解析成 /private/var/...；先统一成物理路径再比较。
	h=$(cd "$h" && pwd -P)
	r=$(cd "$r" && pwd -P)
	bin=$(cd "$bin" && pwd -P)
	for p in claude pi omp cursor codex; do
		cat >"$bin/$p" <<'SH'
#!/usr/bin/env bash
if [ "${0##*/} ${1:-} ${2:-}" = "claude plugin list" ]; then
	printf '[]\n'
	exit 0
fi
printf '%s\n' "$0 $*" >>"$HOME/project-harness-calls"
exit 97
SH
		chmod +x "$bin/$p"
	done
	want=$(stage_providers "$ROOT/plugins/flow/skills/route/stages.md")
	[ -n "$want" ] || { say "✗ stages.md 没有提供者"; return 1; }

	# --dry-run 不落盘。
	if ! out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" --dry-run 2>&1); then
		say "✗ install --dry-run 失败："
		printf '%s\n' "$out" | tail -10 | sed 's/^/  /'
		return 1
	fi
	if [ -e "$r/.jstack" ]; then
		say "✗ install --dry-run 写了 .jstack"
		return 1
	fi

	if ! out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" 2>&1); then
		say "✗ install --all --scope project 失败："
		printf '%s\n' "$out" | tail -20 | sed 's/^/  /'
		return 1
	fi
	if [ -e "$r/.pi/settings.json" ] || [ -e "$h/project-harness-calls" ]; then
		say "✗ 默认项目安装创建了 Pi 推荐依赖或运行了 harness CLI"
		rc=1
	fi

	for p in $PLUGINS; do
		[ -f "$r/.jstack/vendor/plugins/$p/.claude-plugin/plugin.json" ] || {
			say "✗ vendor 缺少 $p"
			rc=1
		}
	done
	[ -f "$r/.jstack/vendor/.claude-plugin/marketplace.json" ] || {
		say "✗ vendor 缺少 marketplace.json"
		rc=1
	}
	for d in .claude/skills .agents/skills; do
		count=$(LC_ALL=C /bin/ls -A "$r/$d" 2>/dev/null | wc -l | tr -d ' ')
		if [ "$count" != 1 ] || [ ! -L "$r/$d/route" ]; then
			say "✗ 默认安装下 $d 有 $count 个入口，预期仅 1 个（route）"
			rc=1
		fi
	done
	if [ "$(jq -r '.entry_mode // empty' "$r/.jstack/lock.json" 2>/dev/null)" != minimal ]; then
		say "✗ 默认项目安装的 lock.entry_mode 不是 minimal"
		rc=1
	fi
	if [ "$(jq -r '.vendor_mode // empty' "$r/.jstack/lock.json" 2>/dev/null)" != cas ]; then
		say "✗ 默认项目安装的 lock.vendor_mode 不是 cas"
		rc=1
	fi
	# Cursor 也读 .agents/skills，不再单独写 .cursor/skills。
	if [ -e "$r/.cursor/skills" ]; then
		say "✗ Cursor 不应再创建 .cursor/skills（应共用 .agents/skills）"
		rc=1
	fi
	for e in poteto-agent comment-sicko; do
		for d in .agents/agents .omp/agents .cursor/agents; do
			if ! grep -q 'generated by jstack install' "$r/$d/$e.md" 2>/dev/null; then
				say "✗ 项目 agent 缺失：$d/$e.md"
				rc=1
			fi
		done
		grep -q 'generated by jstack install' "$r/.claude/agents/$e.md" 2>/dev/null || {
			say "✗ 缺少 jstack 生成的 .claude/agents/$e.md"
			rc=1
		}
		grep -q "^name = \"$e\"" "$r/.codex/agents/$e.toml" 2>/dev/null &&
			grep -q "^developer_instructions = '''" "$r/.codex/agents/$e.toml" || {
			say "✗ 缺少 jstack 生成的 .codex/agents/$e.toml（name 或 developer_instructions）"
			rc=1
		}
	done
	if ! jq -e --arg mark '.jstack/vendor/plugins/flow' '
		[(.hooks.UserPromptSubmit // []), (.hooks.Stop // [])]
		| map(.[]? | .hooks[]?.command // "")
		| map(select(contains($mark))) as $ours
		| (($ours | length) == 2) and ([$ours[] | select(contains("hooks/hooks"))] | length) == 0
	' "$r/.claude/settings.json" >/dev/null 2>&1; then
		say "✗ .claude/settings.json 里的 flow hooks 不完整"
		rc=1
	fi
	if ! jq -e '
		(.version == 1) and
		([.hooks[][].command // empty] | map(select(contains(".jstack/vendor/plugins/flow"))) | length == 2) and
		(.hooks | has("beforeShellExecution") or has("preToolUse") | not) and
		([.hooks[][].command // empty] | map(select(contains("hooks/hooks"))) | length == 0)
	' "$r/.cursor/hooks.json" >/dev/null 2>&1; then
		say "✗ .cursor/hooks.json 里的 flow hooks 不完整"
		rc=1
	fi
	if ! jq -e '
		([.hooks[][] | .hooks[]?.command // empty] | map(select(contains(".jstack/vendor/plugins/flow/hooks/"))) | length == 2) and
		([.hooks[][] | .hooks[]?.command // empty] | map(select(contains("dirname") and contains("git -C"))) | length == 2) and
		([.hooks[][] | .hooks[]?.command // empty] | map(select(contains("hooks/hooks"))) | length == 0) and
		(.hooks | has("PreToolUse") | not)
	' "$r/.codex/hooks.json" >/dev/null 2>&1; then
		say "✗ .codex/hooks.json 里的 flow hooks 没有从 cwd 向上解析 vendor"
		rc=1
	fi

	for p in pi omp; do
		if ! grep -qxF "export { default } from \"../../.jstack/vendor/plugins/flow/extensions/$p.ts\";" \
			"$r/.$p/extensions/jstack-flow-gates.ts"; then
			say "✗ $p 项目扩展没有相对转出 vendor"
			rc=1
		fi
	done
	grep -q '^run_in_background: true$' "$r/.agents/agents/poteto-agent.md" || rc=1
	grep -q '^is_background: true$' "$r/.cursor/agents/poteto-agent.md" || rc=1
	# lock：版本、树哈希、五个 harness 的记录。
	tree=$(jq -r '.vendor.tree // empty' "$r/.jstack/lock.json" 2>/dev/null || true)
	if [ "$tree" != "$(tree_hash "$r/.jstack/vendor")" ]; then
		say "✗ lock 的 vendor 树哈希与实际 vendor 不一致"
		rc=1
	fi
	for p in $PLUGINS; do
		v=$(json_get version "$ROOT/plugins/$p/.claude-plugin/plugin.json")
		if [ "$(jq -r --arg p "$p" '.plugins[$p].version // empty' "$r/.jstack/lock.json" 2>/dev/null)" != "$v" ]; then
			say "✗ lock 里 $p 的版本不是 $v"
			rc=1
		fi
	done
	if ! jq -e '(.harnesses | keys | sort) == ["claude-code", "codex", "cursor", "omp", "pi"]' "$r/.jstack/lock.json" >/dev/null 2>&1; then
		say "✗ lock 的 harnesses 不是五个都记录"
		rc=1
	fi

	# Claude Code 和共享 .agents/skills（Pi/OMP/Cursor/Codex）的 route 入口都要 locate 到阶段表的全部提供者，且路径落在 vendor 里。
	for link in .claude/skills/route .agents/skills/route; do
		if ! out=$(HOME="$h" bash "$r/$link/locate.sh" 2>"$err"); then
			say "✗ 从 $link 运行 locate.sh 失败："
			sed 's/^/  /' "$err" | head -10
			rc=1
			continue
		fi
		if [ "$(printf '%s\n' "$out" | cut -f1)" != "$want" ]; then
			say "✗ 从 $link 定位的提供者与 stages.md 不一致"
			rc=1
		fi
		while IFS= read -r path; do
			case $path in
			"$r/.jstack/vendor/"*) [ -f "$path" ] || {
				say "✗ $path 不存在"
				rc=1
			} ;;
			*) say "✗ $path 不在 vendor 里"; rc=1 ;;
			esac
		done < <(printf '%s\n' "$out" | cut -f2)
	done

	# Cursor 改读 .agents/skills：旧安装留下的 .cursor/skills 软链要被清掉，用户自己的入口保留。
	mkdir -p "$r/.cursor/skills"
	ln -s "../../.jstack/vendor/plugins/flow/skills/route" "$r/.cursor/skills/route"
	ln -s "../../somewhere/else" "$r/.cursor/skills/keep"
	if ! out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" 2>&1); then
		say "✗ 清理旧 .cursor/skills 时 install 失败"
		rc=1
	fi
	if [ -e "$r/.cursor/skills/route" ] || [ -L "$r/.cursor/skills/route" ]; then
		say "✗ 旧 .cursor/skills/route 软链没有被清理"
		rc=1
	fi
	[ -L "$r/.cursor/skills/keep" ] || {
		say "✗ 用户自己的 .cursor/skills/keep 被删了"
		rc=1
	}
	grep -q '.cursor/skills 里还有非 jstack 的入口' <<<"$out" || {
		say "✗ install 没有提示 .cursor/skills 里还有用户入口"
		rc=1
	}
	rm -f "$r/.cursor/skills/keep"
	rmdir "$r/.cursor/skills" 2>/dev/null || true

	# 重复运行：不新增链接、不重复 hooks、lock 不变。
	before=$({ tree_hash "$r/.pi"; tree_hash "$r/.omp"; tree_hash "$r/.agents/agents"; tree_hash "$r/.cursor/agents"
		install_entry_snapshot "$r"
		cat "$r/.claude/settings.json" "$r/.cursor/hooks.json" "$r/.codex/hooks.json" "$r/.jstack/lock.json" "$r"/.codex/agents/*.toml; } | sha256_stream)
	if ! PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1; then
		say "✗ 重复运行 install 失败"
		rc=1
	fi
	after=$({ tree_hash "$r/.pi"; tree_hash "$r/.omp"; tree_hash "$r/.agents/agents"; tree_hash "$r/.cursor/agents"
		install_entry_snapshot "$r"
		cat "$r/.claude/settings.json" "$r/.cursor/hooks.json" "$r/.codex/hooks.json" "$r/.jstack/lock.json" "$r"/.codex/agents/*.toml; } | sha256_stream)
	if [ "$before" != "$after" ]; then
		say "✗ 重复运行 install 改变了安装产物（hooks、链接或 lock）"
		rc=1
	fi

	# doctor：刚装完一致；改一个 vendor 文件或删一个入口都要报出来。
	if ! out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" --json 2>/dev/null); then
		say "✗ doctor 对刚安装的仓库报了失败"
		rc=1
	elif ! printf '%s\n' "$out" | python3 -I -c '
import json, sys
rows = json.load(sys.stdin)
vendor = [r for r in rows if r["harness"] == "vendor"]
assert len(vendor) == 3, rows
assert all(r["lock"] == "ok" for r in vendor), vendor
'; then
		say "✗ doctor --json 的 vendor 行不是三条 ok"
		rc=1
	fi
	printf 'x\n' >"$r/.jstack/vendor/plugins/flow/tampered"
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ vendor 被改过后 doctor 没有失败"
		rc=1
	fi
	rm -f "$r/.jstack/vendor/plugins/flow/tampered"
	rm -f "$r/.agents/skills/route"
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ 入口链接缺失时 doctor 没有失败"
		rc=1
	fi
	if ! PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1; then
		say "✗ 恢复入口链接失败"
		rc=1
	fi
	rm -f "$r/.cursor/hooks.json"
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ .cursor/hooks.json 缺失时 doctor 没有失败"
		rc=1
	fi
	if ! PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1; then
		say "✗ 恢复 .cursor/hooks.json 失败"
		rc=1
	fi
	rm -f "$r/.codex/hooks.json"
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ .codex/hooks.json 缺失时 doctor 没有失败"
		rc=1
	fi
	if ! PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1; then
		say "✗ 恢复 .codex/hooks.json 失败"
		rc=1
	fi

	# 新入口记入 lock：删除任一文件后 doctor 必须发现，install 能恢复。
	for path in .pi/extensions/jstack-flow-gates.ts .omp/extensions/jstack-flow-gates.ts \
		.agents/agents/poteto-agent.md .omp/agents/poteto-agent.md .cursor/agents/poteto-agent.md .claude/settings.json; do
		rm -f "$r/$path"
		if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
			say "✗ $path 缺失时 doctor 没有失败"
			rc=1
		fi
		PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1 || rc=1
	done
	cp "$r/.pi/extensions/jstack-flow-gates.ts" "$WORK/saved-entry"
	printf '// tampered\n' >>"$r/.pi/extensions/jstack-flow-gates.ts"
	sed -i.bak 's|../../.jstack|/wrong/.jstack|' "$r/.pi/extensions/jstack-flow-gates.ts"
	rm -f "$r/.pi/extensions/jstack-flow-gates.ts.bak"
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ 项目扩展指向其他 checkout 时 doctor 没有失败"
		rc=1
	fi
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1; then
		say "✗ install 覆盖了已改动的项目扩展"
		rc=1
	fi
	cp "$WORK/saved-entry" "$r/.pi/extensions/jstack-flow-gates.ts"
	# 没有 .agents 对应位置的 harness 专属文件，遇到用户文件必须报错并保留。
	for path in .pi/extensions/jstack-flow-gates.ts .cursor/agents/comment-sicko.md; do
		cp "$r/$path" "$WORK/saved-entry"
		printf 'user owned\n' >"$r/$path"
		if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1 ||
			[ "$(cat "$r/$path")" != 'user owned' ]; then
			say "✗ install 没有保护已有的 $path"
			rc=1
		fi
		cp "$WORK/saved-entry" "$r/$path"
	done
	# 有所有权证明的 agent 发生漂移时，install 留下原文件并失败。
	cp "$r/.agents/agents/poteto-agent.md" "$WORK/saved-entry"
	printf 'user owned\n' >"$r/.agents/agents/poteto-agent.md"
	if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1 ||
		[ "$(cat "$r/.agents/agents/poteto-agent.md")" != 'user owned' ]; then
		say "✗ install 没有保留 .agents/agents 里已有的 poteto-agent.md"
		rc=1
	fi
	cp "$WORK/saved-entry" "$r/.agents/agents/poteto-agent.md"
	# .agents/skills 的共享 route 碰撞在 dry-run 和 apply 中都必须失败。
	rm -f "$r/.agents/skills/route"
	mkdir -p "$r/.agents/skills/route"
	printf -- '---\nname: route\ndescription: user owned\n---\n' >"$r/.agents/skills/route/SKILL.md"
	for p in --dry-run --all; do
		if PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install "$p" --scope project --repo "$r" >/dev/null 2>&1 ||
			[ ! -f "$r/.agents/skills/route/SKILL.md" ]; then
			say "✗ install 没有保留 .agents/skills 里已有的 route"
			rc=1
		fi
	done
	rm -f "$r/.agents/skills/route/SKILL.md"
	rmdir "$r/.agents/skills/route"
	PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1 || rc=1
	# 真实 Git 忽略规则：vendor 的目录、样本和项目入口都不能静默漏提交。
	git -C "$r" init -q
	printf 'research/\n/.jstack/\n/.pi/\n.omp/\n/.claude/*\n' >"$r/.gitignore"
	for p in install dry-run doctor; do
		if [ "$p" = install ]; then
			out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" 2>"$err") && rc=1
		elif [ "$p" = dry-run ]; then
			out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" --dry-run 2>"$err") && rc=1
		else
			out=$(PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" --json 2>"$err") && rc=1
			printf '%s\n' "$out" | python3 -I -c 'import json,sys; json.load(sys.stdin)' || rc=1
		fi
		grep -q '被 Git 忽略' "$err" && grep -q '!/.jstack/lock\.json' "$err" && ! grep -q '!/.jstack/\*\*' "$err" && grep -q '.pi/extensions/jstack-flow-gates.ts' "$err" || rc=1
	done
	# 把诊断中的建议原样追加，必须能修复安装。
	sed -n 's/^  \(!\/.*\)/\1/p' "$err" >>"$r/.gitignore"
	PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" install --all --scope project --repo "$r" >/dev/null 2>&1 || rc=1
	PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1 || rc=1
	# 已提交的文件不受后加的忽略规则影响。
	git -C "$r" add -f .pi/extensions/jstack-flow-gates.ts
	printf '/.pi/\n' >"$r/.gitignore"
	PATH="$bin:$PATH" HOME="$h" "$ROOT/jstack" doctor --repo "$r" >/dev/null 2>&1 || rc=1
	check_project_lifecycle "$h" "$bin" || rc=1
	check_project_entry_modes "$h" "$bin" || rc=1
	if [ "$rc" -eq 0 ]; then
		say "✓ 项目级安装：五 harness、lock、entry-mode、locate、幂等、dry-run、冲突保护与 Git 忽略规则检查通过"
	fi
	return $rc
}

check_project_entry_modes() (
	local h=$1 bin=$2 r="$WORK/project-entry-modes" cli="$ROOT/jstack" d count
	export PATH="$bin:$PATH" HOME="$h"
	mkdir -p "$r"
	git -C "$r" init -q
	"$cli" install --all --scope project --entry-mode full --repo "$r" >/dev/null || return
	[ "$(jq -r '.entry_mode // empty' "$r/.jstack/lock.json")" = full ] || return 1
	for d in .claude/skills .agents/skills; do
		count=$(LC_ALL=C /bin/ls -A "$r/$d" 2>/dev/null | wc -l | tr -d ' ')
		if [ "$count" != 9 ]; then
			say "✗ --entry-mode full 下 $d 有 $count 个入口，预期 9"
			return 1
		fi
	done
	"$cli" doctor --repo "$r" >/dev/null || return 1
	# refresh 默认不降级已有 full 模式，应保留全部 9 个入口。
	"$cli" refresh --repo "$r" >/dev/null || return
	[ "$(jq -r '.entry_mode // empty' "$r/.jstack/lock.json")" = full ] || return 1
	[ "$(LC_ALL=C /bin/ls -A "$r/.claude/skills" | wc -l | tr -d ' ')" -eq 9 ] || return 1
	# 篡改 lock.entry_mode 时 doctor 必须失败。
	cp "$r/.jstack/lock.json" "$WORK/entry-modes.lock"
	jq '.entry_mode = "minimal"' "$WORK/entry-modes.lock" >"$r/.jstack/lock.json"
	if "$cli" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ doctor 接受了被篡改为 minimal 的 full lock"
		return 1
	fi
	cp "$WORK/entry-modes.lock" "$r/.jstack/lock.json"
	# full -> minimal 时若非 route 入口已被用户文件替换，必须报错并保留用户文件。
	rm -f "$r/.claude/skills/archive"
	mkdir -p "$r/.claude/skills/archive"
	printf 'user archive\n' >"$r/.claude/skills/archive/SKILL.md"
	if "$cli" refresh --entry-mode minimal --repo "$r" >/dev/null 2>&1 ||
		[ "$(cat "$r/.claude/skills/archive/SKILL.md")" != 'user archive' ]; then
		say "✗ full -> minimal 没有保护被用户替换的入口"
		return 1
	fi
	rm -rf "$r/.claude/skills/archive"
	ln -s ../../.jstack/vendor/plugins/flow/skills/archive "$r/.claude/skills/archive"
	"$cli" install --all --scope project --entry-mode minimal --repo "$r" >/dev/null || return
	[ "$(jq -r '.entry_mode // empty' "$r/.jstack/lock.json")" = minimal ] || return 1
	for d in .claude/skills .agents/skills; do
		count=$(LC_ALL=C /bin/ls -A "$r/$d" 2>/dev/null | wc -l | tr -d ' ')
		if [ "$count" != 1 ] || [ ! -L "$r/$d/route" ]; then
			say "✗ full -> minimal 迁移后 $d 有 $count 个入口，预期仅 1 个 route"
			return 1
		fi
	done
	"$cli" doctor --repo "$r" >/dev/null || return 1
	# 篡改 minimal lock 为 full 时 doctor 同样必须失败。
	cp "$r/.jstack/lock.json" "$WORK/entry-modes.lock"
	jq '.entry_mode = "full"' "$WORK/entry-modes.lock" >"$r/.jstack/lock.json"
	if "$cli" doctor --repo "$r" >/dev/null 2>&1; then
		say "✗ doctor 接受了被篡改为 full 的 minimal lock"
		return 1
	fi
	cp "$WORK/entry-modes.lock" "$r/.jstack/lock.json"
	"$cli" uninstall --scope project --repo "$r" >/dev/null || return 1
	[ ! -e "$r/.jstack/lock.json" ] && [ ! -e "$r/.claude/skills/route" ] && [ ! -e "$r/.agents/skills/route" ] || return 1
	say "✓ 项目入口模式：minimal 默认 1 入口、full 9 入口、refresh 保留与受保护降级通过"
)

check_project_lifecycle() (
	local h=$1 bin=$2 r="$WORK/project-lifecycle" external="$WORK/project-external" cli="$ROOT/jstack"
	local fixture path mode
	export PATH="$bin:$PATH" HOME="$h"
	mkdir -p "$r/.agents/skills/route" "$external"
	printf 'user route\n' >"$r/.agents/skills/route/SKILL.md"
	for mode in dry-run apply; do
		local flags=()
		[ "$mode" != dry-run ] || flags+=(--dry-run)
		if "$cli" install --scope project --harnesses codex --repo "$r" ${flags[@]+"${flags[@]}"} >"$WORK/project-lifecycle.log" 2>&1; then
			say "✗ 共享 route 碰撞应失败"
			return 1
		fi
		[ ! -e "$r/.jstack" ] && [ "$(cat "$r/.agents/skills/route/SKILL.md")" = 'user route' ] || return 1
	done
	mv "$r/.agents/skills" "$external/skills"
	ln -s "$external/skills" "$r/.agents/skills"
	if "$cli" install --scope project --harnesses codex --repo "$r" >"$WORK/project-lifecycle.log" 2>&1; then
		say "✗ install 写入了链接指向的目录"
		return 1
	fi
	[ ! -e "$r/.jstack" ] && [ ! -e "$external/skills/archive" ] || return 1
	rm "$r/.agents/skills"
	mkdir -p "$r/.codex" "$r/.pi"
	printf '{"user":true,"user":false}\n' >"$r/.codex/hooks.json"
	if "$cli" install --scope project --harnesses codex --repo "$r" --dry-run >"$WORK/project-lifecycle.log" 2>&1 ||
		[ -e "$r/.jstack" ]; then
		say "✗ 重复 JSON 键通过了 install 预检"
		return 1
	fi
	fixture='{"hooks":{"UserPromptSubmit":[{"hooks":[{"type":"command","command":"echo .jstack/vendor/plugins/flow user"}]}],"Stop":[]},"user":true}'
	printf '%s\n' "$fixture" >"$r/.codex/hooks.json"
	printf '{"packages":["npm:user-package"],"user":true}\n' >"$r/.pi/settings.json"
	git -C "$r" init -q
	if "$cli" install --scope project --harnesses codex --repo "$r/.codex" --dry-run >"$WORK/project-lifecycle.log" 2>&1; then
		say "✗ Codex 项目投影接受了 Git 工作树的子目录"
		return 1
	fi
	"$cli" install --scope project --harnesses pi,codex --with-pi-recommended --repo "$r" || return
	"$cli" install --scope project --repo "$r" || return
	jq -e '(.harnesses | keys) == ["claude-code","codex","pi"] and .recommended.pi.source != null' "$r/.jstack/lock.json" >/dev/null || return
	"$cli" doctor --repo "$r" >/dev/null || return

	cp "$r/.jstack/lock.json" "$WORK/project-lifecycle.lock"
	jq -e --arg commit "$(git -C "$ROOT" rev-parse HEAD)" '
		.jstack.commit == $commit and (.upstream_repositories.pstack | startswith("https://"))
	' "$r/.jstack/lock.json" >/dev/null || return
	jq '.jstack.commit = "0000000000000000000000000000000000000000"' \
		"$WORK/project-lifecycle.lock" >"$r/.jstack/lock.json"
	if "$cli" doctor --repo "$r" >"$WORK/project-lifecycle.log" 2>&1 ||
		! grep -q '无法验证 jstack.commit' "$WORK/project-lifecycle.log"; then
		say "✗ doctor 接受了找不到的 jstack 来源提交"
		return 1
	fi
	cp "$WORK/project-lifecycle.lock" "$r/.jstack/lock.json"
	printf 'user document\n' >"$r/README.md"
	jq --arg hash "$(sha256_stream <"$r/README.md")" \
		'.harnesses.codex.records += ["README.md"] | .managed["README.md"] = {kind:"file",sha256:$hash,executable:false}' \
		"$WORK/project-lifecycle.lock" >"$r/.jstack/lock.json"
	if "$cli" uninstall --scope project --repo "$r" >"$WORK/project-lifecycle.log" 2>&1; then
		say "✗ uninstall 接受了白名单之外的 lock 路径"
		return 1
	fi
	cp "$WORK/project-lifecycle.lock" "$r/.jstack/lock.json"
	cp "$r/.codex/hooks.json" "$WORK/project-lifecycle.hooks"
	jq '.hooks.Stop[0].hooks[0].timeout = 2' "$WORK/project-lifecycle.hooks" >"$r/.codex/hooks.json"
	for mode in doctor uninstall; do
		local command_flags=()
		[ "$mode" != uninstall ] || command_flags+=(--scope project --dry-run)
		if "$cli" "$mode" --repo "$r" ${command_flags[@]+"${command_flags[@]}"} >"$WORK/project-lifecycle.log" 2>&1; then
			say "✗ ${mode} 接受了手改的 jstack 门禁"
			return 1
		fi
	done
	cp "$WORK/project-lifecycle.hooks" "$r/.codex/hooks.json"
	"$cli" uninstall --scope project --repo "$r" --harnesses codex --dry-run >/dev/null || return
	cmp -s "$r/.jstack/lock.json" "$WORK/project-lifecycle.lock" || return 1
	cmp -s "$r/.codex/hooks.json" "$WORK/project-lifecycle.hooks" || return 1
	"$cli" uninstall --scope project --repo "$r" --harnesses codex || return
	[ -f "$r/.agents/skills/route/SKILL.md" ] || return 1
	[ "$(jq -c . "$r/.codex/hooks.json")" = "$fixture" ] || return 1
	"$cli" install --scope project --repo "$r" --no-pi-recommended || return
	jq -e '.packages == ["npm:user-package"] and .user' "$r/.pi/settings.json" >/dev/null || return
	printf 'user vendor addition\n' >"$r/.jstack/vendor/extra"
	"$cli" uninstall --scope project --repo "$r" || return
	[ ! -e "$r/.jstack/lock.json" ] && [ ! -L "$r/.agents/skills/route" ] &&
		[ -f "$r/.jstack/vendor/extra" ] && [ -f "$r/README.md" ] && [ -f "$r/.pi/settings.json" ] || return 1
	for path in .codex/hooks.json .pi/settings.json; do
		[ -f "$r/$path" ] || return 1
	done
	r="$WORK/project-legacy"
	mkdir -p "$r/.codex"
	printf '%s\n' "$fixture" >"$r/.codex/hooks.json"
	"$cli" install --scope project --harnesses codex --repo "$r" || return
	cp "$r/.jstack/lock.json" "$WORK/project-lifecycle.lock"
	jq '.version = 1' "$WORK/project-lifecycle.lock" >"$r/.jstack/lock.json" || return
	if "$cli" doctor --repo "$r" >"$WORK/project-lifecycle.log" 2>&1 ||
		! grep -q 'v1 lock' "$WORK/project-lifecycle.log"; then
		say "✗ doctor 没有拒绝过时的 v1 lock"
		return 1
	fi
	if "$cli" uninstall --scope project --repo "$r" >"$WORK/project-lifecycle.log" 2>&1 ||
		! grep -q 'v1 lock' "$WORK/project-lifecycle.log"; then
		say "✗ uninstall 接受了过时的 v1 lock"
		return 1
	fi
	cp "$WORK/project-lifecycle.lock" "$r/.jstack/lock.json"
	cp "$r/.codex/hooks.json" "$WORK/project-lifecycle.hooks"
	jq '.hooks.Stop[0].hooks[0].command = "\"/another clone/.jstack/vendor/plugins/flow\"/hooks/stop.sh"' \
		"$WORK/project-lifecycle.hooks" >"$r/.codex/hooks.json"
	if "$cli" doctor --repo "$r" >"$WORK/project-lifecycle.log" 2>&1 ||
		! grep -q '其他 clone' "$WORK/project-lifecycle.log"; then
		say "✗ doctor 没有发现异地 Codex 门禁"
		return 1
	fi
	cp "$WORK/project-lifecycle.hooks" "$r/.codex/hooks.json"
	"$cli" doctor --repo "$r" >/dev/null || return
	"$cli" uninstall --scope project --repo "$r" || return
	jq -e '.hooks.Stop == [] and .user and (.hooks.UserPromptSubmit | length) == 1' "$r/.codex/hooks.json" >/dev/null || return
	[ ! -e "$r/.jstack/vendor" ] || return 1
	say "✓ 项目生命周期：增补、Git 根目录、碰撞、链接、混合配置、所有权与退役"
)

check_project_refresh() (
	local a="$WORK/refresh project" b="$WORK/refresh-second" cli="$ROOT/jstack"
	mkdir -p "$a" "$b"
	git -C "$a" init -q
	printf '/.codex/\n' >"$a/.gitignore"
	"$cli" install --scope project --repo "$a" --harnesses cursor >/dev/null || return
	"$cli" install --scope project --repo "$b" --harnesses pi >/dev/null || return
	cp "$a/.jstack/lock.json" "$WORK/refresh.lock" || return
	rm "$a/.cursor/hooks.json" || return
	"$cli" refresh --repo "$a" --repo "$b" --dry-run >/dev/null || return
	[ ! -e "$a/.cursor/hooks.json" ] && cmp -s "$a/.jstack/lock.json" "$WORK/refresh.lock" || return 1
	if "$cli" refresh --repo "$a" --repo "$WORK" >/dev/null 2>&1 || [ -e "$a/.cursor/hooks.json" ]; then
		say "✗ refresh 在全部项目预检成功前写入了文件"
		return 1
	fi
	"$cli" refresh --repo "$a" --repo "$b" >/dev/null || return
	[ -f "$a/.cursor/hooks.json" ] && [ ! -e "$a/.codex" ] && [ ! -e "$a/.claude" ] &&
		jq -e '(.harnesses | keys) == ["cursor"]' "$a/.jstack/lock.json" >/dev/null &&
		jq -e '(.harnesses | keys) == ["pi"]' "$b/.jstack/lock.json" >/dev/null || return 1
	say "✓ 项目刷新：多仓预检、dry-run、修复缺失入口且不增补 harness"
)

# Cursor 版 pstack 由 plugins/pstack 转换生成。重跑一次转换，核对产物没有被手改；
# 同时核对 rules.tsv 的每条规则都命中差异，转换改动的文件正好是规则命中的文件。
check_pstack_cursor() {
	local src="$WORK/check/pstack-cursor-src" out="$WORK/check/pstack-cursor"
	local rc=0 id kind scope from to n total=0 targets="$WORK/cursor-targets"
	local diffs skill_diffs agent_diffs want_skill want_agent unexpected manifest logo hits=
	: >"$targets"
	use_plugin pstack
	build_into "$src"
	cursor_rules >"$WORK/cursor-rules-check"
	while IFS=$'\t' read -r id kind scope from to; do
		if ! cursor_rule_kind_ok "$kind"; then
			say "✗ Cursor 转换规则 ${id} 的 kind 不认识：${kind}"
			rc=1
			continue
		fi
		if [ "$from" = - ]; then from=; fi
		n=$(cursor_rule_targets "$src" "$kind" "$scope" "$from" | wc -l | tr -d ' ')
		if [ "$n" -eq 0 ]; then
			say "✗ Cursor 转换规则 ${id} 在 pstack 构建结果里没有命中差异（上游可能改了措辞，同步规则表）"
			rc=1
		fi
		total=$((total + 1))
		cursor_rule_targets "$src" "$kind" "$scope" "$from" >>"$targets"
	done <"$WORK/cursor-rules-check"

	rm -rf "$out"
	mkdir -p "$out"
	rsync -a "$src/" "$out/"
	convert_pstack_cursor "$out"
	if diff -rq -x node_modules "$out" "$PSTACK_CURSOR" >"$WORK/cursor-diff" 2>&1 &&
		diff <(cd "$out" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) \
			<(cd "$PSTACK_CURSOR" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) >/dev/null; then
		say "✓ plugins/pstack-cursor 与 plugins/pstack 的 Cursor 转换结果一致（$(json_get version "$PSTACK_CURSOR/.cursor-plugin/plugin.json")）"
	else
		say "✗ plugins/pstack-cursor 与转换结果不一致：可能被手改过，或改了转换规则后没有运行 ./jstack build"
		sed 's/^/  /' "$WORK/cursor-diff" | head -20
		rc=1
	fi

	# 转换只允许改规则命中的文件，外加增删 .claude-plugin / .cursor-plugin / assets。
	diffs=$(diff -rq "$src" "$out" 2>&1 || true)
	skill_diffs=$(printf '%s\n' "$diffs" | grep -cE '/skills/.* differ$' || true)
	agent_diffs=$(printf '%s\n' "$diffs" | grep -cE '/agents/.* differ$' || true)
	want_skill=$(grep -F '/skills/' "$targets" | sort -u | wc -l | tr -d ' ')
	want_agent=$(grep -F '/agents/' "$targets" | sort -u | wc -l | tr -d ' ')
	unexpected=$(printf '%s\n' "$diffs" |
		grep -vE '/skills/.* differ$|/agents/.* differ$|Only in .*: \.claude-plugin$|Only in .*: \.cursor-plugin$|Only in .*: assets$' || true)
	if [ -z "$unexpected" ] && [ "$skill_diffs" -eq "$want_skill" ] && [ "$agent_diffs" -eq "$want_agent" ]; then
		say "✓ Cursor 转换只改动规则覆盖的文件：skills/ ${skill_diffs} 个、agents/ ${agent_diffs} 个（${total} 条规则）"
	else
		say "✗ Cursor 转换改动的文件与规则表不一致：skills/ ${skill_diffs}（规则 ${want_skill}）、agents/ ${agent_diffs}（规则 ${want_agent}）"
		[ -z "$unexpected" ] || printf '%s\n' "$unexpected" | sed "s|$WORK/check/||g; s/^/  /" | head -20
		rc=1
	fi

	manifest="$PSTACK_CURSOR/.cursor-plugin/plugin.json"
	if [ ! -f "$manifest" ]; then
		say "✗ plugins/pstack-cursor 缺少 .cursor-plugin/plugin.json"
		rc=1
	else
		[ "$(json_get name "$manifest")" = pstack ] || hits="${hits:+$hits, }name"
		[ "$(json_get skills "$manifest")" = ./skills/ ] || hits="${hits:+$hits, }skills"
		[ "$(json_get agents "$manifest")" = ./agents/ ] || hits="${hits:+$hits, }agents"
		[ -f "$PSTACK_CURSOR/skills/poteto-mode/SKILL.md" ] || hits="${hits:+$hits, }poteto-mode"
		[ -f "$PSTACK_CURSOR/agents/poteto-agent.md" ] || hits="${hits:+$hits, }poteto-agent"
		logo=$(json_get logo "$manifest")
		if [ -n "$logo" ] && [ ! -f "$PSTACK_CURSOR/$logo" ]; then
			hits="${hits:+$hits, }logo"
		fi
		[ ! -d "$PSTACK_CURSOR/.claude-plugin" ] || hits="${hits:+$hits, }.claude-plugin 残留"
		if [ -n "$hits" ]; then
			say "✗ plugins/pstack-cursor 不是完整的 Cursor pstack 产物：${hits}"
			rc=1
		else
			say "✓ plugins/pstack-cursor 是 Cursor 插件 pstack（$(json_get version "$manifest")），skills、agents 和 logo 齐全"
		fi
	fi
	if grep -rqF 'If you are not in Cursor, read [the harness adapter]' "$PSTACK_CURSOR/skills" 2>/dev/null; then
		say "✗ plugins/pstack-cursor 的 skill 里还有 adapter 提示，转换规则没有覆盖"
		rc=1
	fi
	if grep -rqE '^background: true$' "$PSTACK_CURSOR/agents" 2>/dev/null; then
		say "✗ plugins/pstack-cursor 的 agent 里还有 Claude Code 的 background 字段"
		rc=1
	fi
	if ! grep -qF '~/.cursor/projects' "$PSTACK_CURSOR/skills/poteto-mode/scripts/worktree-audit.sh" ||
		grep -qF '~/.claude/projects' "$PSTACK_CURSOR/skills/poteto-mode/scripts/worktree-audit.sh"; then
		say "✗ plugins/pstack-cursor 的 worktree-audit.sh 没有换成 Cursor 的会话记录路径"
		rc=1
	fi
	if ! grep -qF '[Claude Code adapter](../../docs/harness/claude-code.md)' "$PSTACK_CURSOR/skills/poteto-help/SKILL.md" ||
		grep -qF '[harness adapter](../../docs/harness/agents.md)' "$PSTACK_CURSOR/skills/poteto-help/SKILL.md"; then
		say "✗ plugins/pstack-cursor 的 poteto-help 没有换回 Claude Code adapter 链接"
		rc=1
	fi
	return $rc
}

# Codex 直接读 Claude Code 的 marketplace 和插件清单。用临时 CODEX_HOME 走一遍
# marketplace add / plugin add，核对三个插件都能装进缓存，且缓存里带 .claude-plugin/plugin.json 和 skills/。
check_codex_manifest() {
	local home="$WORK/codex-manifest-home" p hit rc=0
	if ! command -v codex >/dev/null 2>&1; then
		say "- 没找到 codex CLI，跳过 Codex manifest 校验"
		return 0
	fi
	rm -rf "$home"
	mkdir -p "$home"
	if ! CODEX_HOME="$home" codex plugin marketplace add "$ROOT" --json >"$WORK/codex-add" 2>"$WORK/codex.err"; then
		say "✗ Codex 无法添加 jstack marketplace："
		sed 's/^/  /' "$WORK/codex.err" | head -10
		return 1
	fi
	for p in $PLUGINS; do
		if ! CODEX_HOME="$home" codex plugin add "$p@jstack" --json >"$WORK/codex-add" 2>"$WORK/codex.err"; then
			say "✗ Codex 无法安装 $p@jstack："
			sed 's/^/  /' "$WORK/codex.err" | head -10
			rc=1
			continue
		fi
		hit=$(find "$home/plugins/cache/jstack/$p" -maxdepth 3 -name plugin.json -path '*/.claude-plugin/*' 2>/dev/null | head -1)
		[ -n "$hit" ] || {
			say "✗ Codex 缓存的 $p 里没有 .claude-plugin/plugin.json"
			rc=1
		}
		find "$home/plugins/cache/jstack/$p" -maxdepth 6 -name SKILL.md 2>/dev/null | grep . >/dev/null || {
			say "✗ Codex 缓存的 $p 里没有 skill"
			rc=1
		}
	done
	[ "$rc" -eq 0 ] && say "✓ Codex manifest：marketplace 可添加，pstack/spec/flow 可安装且带 Claude 清单与 skills"
	return $rc
}

# Fast-path compiled protocols: all 5 protocols exist, stay <= 900 conservative tokens,
# and forbid secondary SKILL.md / locate.sh / stages.md / cross-skill hops.
check_fast_path_protocols() {
	local out
	if ! out=$(python3 -IB - "$ROOT" "$ROOT/plugins/flow/protocols" 2>&1 <<'PY'
import importlib.util
from pathlib import Path
import sys

root = Path(sys.argv[1])
proto_dir = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("compile_protocols", root / "scripts/compile-protocols.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

if not proto_dir.is_dir():
    print(f"✗ 缺少快路径协议目录：{proto_dir}")
    sys.exit(1)

found = sorted(p.name for p in proto_dir.glob("*.md"))
expected = sorted(f"{name}.md" for name in mod.PROTOCOL_NAMES)
if found != expected:
    print(f"✗ 快路径协议文件清单不匹配：发现 {found}，预期 {expected}")
    sys.exit(1)

counts = {}
for name in mod.PROTOCOL_NAMES:
    text = (proto_dir / f"{name}.md").read_text(encoding="utf-8")
    counts[name] = mod.check_protocol_text(name, text)

worst_name = max(counts, key=counts.get)
summary = ", ".join(f"{k}={counts[k]}" for k in mod.PROTOCOL_NAMES)
print(f"✓ 快路径协议：5 份自包含协议体积均 <= {mod.MAX_PROTOCOL_TOKENS} Tokens（最大 {worst_name}={counts[worst_name]}：{summary}）且无二次 SKILL.md 跳转")
PY
	); then
		say "✗ 快路径协议校验失败："
		printf '%s\n' "$out" | sed 's/^/  /'
		return 1
	fi
	say "$out"
	return 0
}

built_plugin_version() {
	local h=$1 p=$2 src="$ROOT/plugins/$2" f v
	[ "$h" != cursor ] || [ "$p" != pstack ] || src="$ROOT/plugins/pstack-cursor"
	for f in "$src/.claude-plugin/plugin.json" "$src/.cursor-plugin/plugin.json" "$src/.omp-plugin/plugin.json"; do
		[ -f "$f" ] || continue
		v=$(json_get version "$f")
		if [ -n "$v" ]; then printf '%s\n' "$v"; return 0; fi
	done
	return 1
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
	[ -d "$vendor/plugins" ] || return 0
	for p in $PLUGINS; do
		if [ ! -d "$ROOT/plugins/$p" ] || [ ! -d "$vendor/plugins/$p" ]; then
			drifted="${drifted}${drifted:+, }plugins/$p"; continue
		fi
		built_hash=$(tree_hash "$ROOT/plugins/$p") || return 1
		vendor_hash=$(tree_hash "$vendor/plugins/$p") || return 1
		[ "$built_hash" = "$vendor_hash" ] || drifted="${drifted}${drifted:+, }plugins/$p"
	done
	if [ ! -f "$ROOT/.claude-plugin/marketplace.json" ] || [ ! -f "$vendor/.claude-plugin/marketplace.json" ] ||
		! cmp -s "$ROOT/.claude-plugin/marketplace.json" "$vendor/.claude-plugin/marketplace.json"; then
		drifted="${drifted}${drifted:+, }marketplace.json"
	fi
	if [ -n "$drifted" ]; then
		say "✗ dogfood .jstack/vendor 与当前 plugins/ 构建树不一致（${drifted}）；运行 ./jstack refresh --repo . 刷新"
		return 1
	fi
	say "✓ dogfood .jstack/vendor 与当前 plugins/ 构建树一致"
}

check_shell_locale() {
	local hits
	if hits=$(python3 -I - "$ROOT" 2>&1 <<'PY'
import pathlib, re, sys

root = pathlib.Path(sys.argv[1])
files = [root / "jstack"]
for pattern in ("src/**/*.sh", "patches/**/*.sh", "tests/*.sh", "evals/*.sh", "scripts/*.sh"):
    files += sorted(root.glob(pattern))
locale = re.compile(rb"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7F]")
decl = re.compile(r"^\s*(?:local|declare)\s+(.*)$")
assign = re.compile(r"(?<![A-Za-z0-9_$])([A-Za-z_][A-Za-z0-9_]*)=(\"(?:[^\"\\]|\\.)*\"|'[^']*'|\S*)")
bad = 0
for path in files:
    if not path.is_file():
        continue
    for number, raw in enumerate(path.read_bytes().split(b"\n"), 1):
        if raw.lstrip().startswith(b"#"):
            continue
        text = raw.decode("utf-8", "replace")
        problem = "$VAR 紧跟中文标点" if locale.search(raw) else ""
        decl_line = decl.match(text)
        if decl_line:
            names = []
            for match in assign.finditer(decl_line.group(1)):
                name, rhs = match.group(1), match.group(2)
                if any(re.search(r"\$\{?" + re.escape(prev) + r"(?![A-Za-z0-9_])", rhs) for prev in names):
                    problem = problem or "local 同一行引用先声明的变量"
                    break
                names.append(name)
        if problem:
            print(f"{path.relative_to(root)}:{number}: {problem}：{text.strip()}")
            bad += 1
sys.exit(1 if bad else 0)
PY
	); then
		say "✓ shell 脚本里没有 bash 3.2 的两个坑（\$VAR 紧跟中文标点、local 同行交叉引用）"
		return 0
	fi
	say "✗ shell 脚本里有 bash 3.2 不吃写法："
	printf '%s\n' "$hits" | head -20 | sed 's/^/  /'
	say "  \$VAR 紧跟中文标点改成 \${VAR}；local 同行交叉引用拆成两行"
	return 1
}

check_static_artifacts() {
	local rc=0 p hits bad_yaml hooks_rel rel
	for p in $PLUGINS; do
		use_plugin "$p"
		build_into "$WORK/check/$p"
		if diff -rq -x node_modules "$WORK/check/$p" "$OUT" >"$WORK/diff" 2>&1 &&
			diff <(cd "$WORK/check/$p" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) \
				<(cd "$OUT" && find . -type f -perm -u+x ! -path '*/node_modules/*' | sort) >/dev/null; then
			say "✓ plugins/$PLUGIN 与 upstream/ 加 patches/ 的构建结果一致（$(json_get version "$OUT/$MANIFEST")）"
		else
			say "✗ plugins/$PLUGIN 与构建结果不一致：可能被手改过，或改了补丁后没有运行 ./jstack build"
			sed 's/^/  /' "$WORK/diff" | head -20; rc=1
		fi
		if [ -n "$OWN" ]; then
			say "- $PLUGIN 没有上游，跳过锁文件校验"
		elif [ "$(json_get tree "$LOCK")" = "$(tree_hash "$VENDOR")" ]; then
			say "✓ upstream/$PLUGIN 与锁文件一致（$(json_get version "$LOCK") @ $(json_get sha "$LOCK" | cut -c1-7)）"
		else
			say "✗ upstream/$PLUGIN 与 upstream/$PLUGIN.lock.json 记录的内容对不上：副本只能由 ./jstack sync 写入"; rc=1
		fi
		if [ -z "$OWN" ] && hits=$(grep -rnIE '(\$HOME|~)/\.cursor/|agent-transcripts' --exclude='*.md' --exclude-dir=node_modules "$OUT"); then
			say "✗ plugins/$PLUGIN 的脚本里还有写死的 Cursor 路径，需要补丁："
			printf '%s\n' "$hits" | sed "s|$ROOT/||; s/^/  /" | head -20; rc=1
		elif [ -z "$OWN" ]; then
			say "✓ plugins/$PLUGIN 的脚本里没有写死的 Cursor 路径"
		fi
		hits=$(
			fm_unknown_keys 'name|description|when_to_use|argument-hint|arguments|disable-model-invocation|user-invocable|allowed-tools|disallowed-tools|model|effort|context|agent|background|hooks|paths|shell|metadata|license|compatibility|icon|color' \
				"$OUT"/skills/*/SKILL.md "$OUT"/skills/*/*/SKILL.md
			fm_unknown_keys 'name|description|tools|disallowedTools|model|maxTurns|autoCompactWindow|skills|memory|background|effort|isolation|color|omitClaudeMd|experimental' \
				"$OUT"/agents/*.md
		)
		bad_yaml=$(fm_plain_colon "$OUT"/skills/*/SKILL.md "$OUT"/skills/*/*/SKILL.md)
		if [ -n "$bad_yaml" ]; then
			say "✗ plugins/$PLUGIN 的 frontmatter 有未加引号又含「: 」的值，Cursor 加载器会丢掉整个 skill，需要加引号："
			printf '%s\n' "$bad_yaml" | sed 's/^/  /' | head -10; rc=1
		fi
		if [ -n "$hits" ]; then
			say "✗ plugins/$PLUGIN 的 frontmatter 里有 Claude Code 不认识的键，会被静默忽略，需要补丁："
			printf '%s\n' "$hits" | sed 's/^/  /' | head -20; rc=1
		else
			say "✓ plugins/$PLUGIN 的 skill 和 agent frontmatter 都是 Claude Code 认识的键"
		fi
		hits=$(grep -rhoE 'Skill tool[^.]*' --include='*.md' "$OUT" | grep -oE '"[a-z0-9-]+"' | tr -d '"' | sort -u |
			while read -r s; do
				[ -f "$OUT/skills/$s/SKILL.md" ] || grep -qE "\"\./skills/([^\"]*/)?$s\"" "$OUT/.claude-plugin/plugin.json" || echo "$s"
			done || true)
		if [ -n "$hits" ]; then
			say "✗ plugins/$PLUGIN 里的 skill 要调用这些 skill，但插件没有收录：$(echo $hits)"; rc=1
		else
			say "✓ plugins/$PLUGIN 里的 skill 调用的 skill 都已收录"
		fi
		if [ "$MANIFEST" != .cursor-plugin/plugin.json ] && [ -f "$OUT/.cursor-plugin/plugin.json" ]; then
			hits=
			[ "$(json_get name "$OUT/.cursor-plugin/plugin.json")" = "$PLUGIN" ] || hits="name"
			[ "$(json_get version "$OUT/.cursor-plugin/plugin.json")" = "$(json_get version "$OUT/$MANIFEST")" ] || hits="${hits:+$hits, }version"
			grep -q '"skills"[[:space:]]*:' "$OUT/.cursor-plugin/plugin.json" || hits="${hits:+$hits, }skills"
			if grep -q '"hooks"[[:space:]]*:' "$OUT/.cursor-plugin/plugin.json"; then
				hooks_rel=$(json_get hooks "$OUT/.cursor-plugin/plugin.json")
				if [ ! -f "$OUT/$hooks_rel" ]; then
					hits="${hits:+$hits, }hooks 文件不存在"
				elif ! jq -e '(.version == 1) and (.hooks | has("beforeShellExecution") or has("preToolUse") | not) and ((.hooks.beforeSubmitPrompt // []) | length == 1) and ((.hooks.stop // []) | length == 1)' "$OUT/$hooks_rel" >/dev/null 2>&1; then
					hits="${hits:+$hits, }hooks 事件不完整"
				fi
			fi
			if grep -q '"skills"[[:space:]]*:' "$OUT/$MANIFEST"; then
				diff <(grep -o '"\./skills/[^"]*"' "$OUT/$MANIFEST" | sort) <(grep -o '"\./skills/[^"]*"' "$OUT/.cursor-plugin/plugin.json" | sort) >/dev/null || hits="${hits:+$hits, }skills 列表不一致"
			fi
			if [ -n "$hits" ]; then
				say "✗ plugins/$PLUGIN 的 Cursor manifest 不完整：${hits}"; rc=1
			else
				say "✓ plugins/$PLUGIN 的 Cursor manifest 与 Claude manifest 一致（$(json_get version "$OUT/.cursor-plugin/plugin.json")）"
			fi
		fi
	done
	check_pstack_cursor || rc=1
	hits=
	if [ ! -f "$ROOT/package.json" ]; then
		hits="package.json"
	else
		for rel in plugins/pstack/skills plugins/spec/skills plugins/flow/skills; do
			grep -qF "\"./$rel\"" "$ROOT/package.json" || hits="${hits:+$hits, }$rel 未列出"
			[ -d "$ROOT/$rel" ] || hits="${hits:+$hits, }$rel 不存在"
		done
		grep -qF '"./plugins/flow/extensions/pi.ts"' "$ROOT/package.json" || hits="${hits:+$hits, }plugins/flow/extensions/pi.ts 未列出"
		for rel in pi.ts omp.ts common.ts; do
			[ -f "$ROOT/plugins/flow/extensions/$rel" ] || hits="${hits:+$hits, }extensions/$rel 不存在"
		done
	fi
	if [ -n "$hits" ]; then
		say "✗ Pi package manifest 不完整：${hits}"; rc=1
	else
		say "✓ Pi package manifest 暴露了三个插件的 skills 和 flow 的门禁扩展"
	fi
	return "$rc"
}
