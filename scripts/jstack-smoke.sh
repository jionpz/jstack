# shellcheck shell=bash
# jstack v7 各宿主在临时 HOME 中的安装、幂等、更新、不侵入校验与卸载 smoke。

harness_present() {
	case $1 in
	claude-code) command -v claude >/dev/null 2>&1 ;;
	codex) command -v codex >/dev/null 2>&1 ;;
	pi) command -v pi >/dev/null 2>&1 ;;
	omp) command -v omp >/dev/null 2>&1 ;;
	cursor) command -v cursor >/dev/null 2>&1 || [ -d "${CURSOR_HOME:-${HOME}/.cursor}" ] || [ -d /Applications/Cursor.app ] ;;
	opencode) command -v opencode >/dev/null 2>&1 ;;
	agents | generic) return 0 ;;
	*) return 1 ;;
	esac
}

_smoke_make_clean_repo() {
	local dir=$1
	mkdir -p "${dir}"
	git -C "${dir}" -c init.defaultBranch=main init -q || return 1
	git -C "${dir}" config user.name Smoke
	git -C "${dir}" config user.email smoke@example.com
	git -C "${dir}" config commit.gpgsign false
	git -C "${dir}" config gc.auto 0
	git -C "${dir}" config maintenance.auto false
	printf '# demo\n' >"${dir}/README.md"
	git -C "${dir}" add README.md
	git -C "${dir}" commit -qm init
}

_smoke_check_clean_repo() {
	local label=$1
	local repo=$2
	local st
	st=$(git -C "${repo}" status --porcelain --untracked-files=all) || {
		say "✗ ${label}: git status 执行失败（${repo}）"
		return 1
	}
	if [ -n "${st}" ]; then
		say "✗ ${label}: 业务仓库被改动"
		return 1
	fi
	say "✓ ${label}: 业务仓库零改动"
}

_smoke_verify_uninstalled() {
	local label=$1
	local harness=$2
	local log=$3
	shift 3
	local extra_args=("$@")
	"${ROOT}/jstack" doctor --harness "${harness}" ${extra_args[@]+"${extra_args[@]}"} --json >"${log}" 2>&1 || {
		say "✗ ${label}: 卸载后 doctor 仍报错"
		sed 's/^/  /' "${log}"
		return 1
	}
	jq -e '.ok == true and .status == "not_installed"' "${log}" >/dev/null || {
		say "✗ ${label}: 卸载后 doctor 状态非 not_installed"
		sed 's/^/  /' "${log}"
		return 1
	}
	say "✓ ${label}: 卸载后 doctor 确认为未安装"
}

_smoke_verify_upstream_zero_diff() {
	local label=$1
	local doctor_json=$2
	local pstack_p
	local matt_p
	pstack_p=$(jq -r '.here.entries.pstack.path // empty' "${doctor_json}")
	matt_p=$(jq -r '.here.entries.matt.path // empty' "${doctor_json}")
	[ -n "${pstack_p}" ] && [ -d "${pstack_p}" ] || { say "✗ ${label}: here.md 中 pstack 路径无效"; return 1; }
	[ -n "${matt_p}" ] && [ -d "${matt_p}" ] || { say "✗ ${label}: here.md 中 matt 路径无效"; return 1; }
	if [ -d "${ROOT}/dist/claude-code/pstack/skills" ]; then
		diff -rq -x .DS_Store "${ROOT}/dist/claude-code/pstack/skills" "${pstack_p}/skills" >/dev/null || { say "✗ ${label}: 已装 pstack/skills 与构建源有差异"; return 1; }
	fi
	if [ -d "${ROOT}/dist/claude-code/pstack/docs" ]; then
		[ -d "${pstack_p}/docs" ] && diff -rq -x .DS_Store "${ROOT}/dist/claude-code/pstack/docs" "${pstack_p}/docs" >/dev/null || { say "✗ ${label}: 已装 pstack/docs 与构建源有差异"; return 1; }
	fi
	if [ -d "${ROOT}/dist/claude-code/matt/skills" ]; then
		diff -rq -x .DS_Store "${ROOT}/dist/claude-code/matt/skills" "${matt_p}/skills" >/dev/null || { say "✗ ${label}: 已装 matt/skills 与构建源有差异"; return 1; }
	fi
	say "✓ ${label}: 已装 skills/ 与 docs/ 同 upstream/ 逐字节零差异"
}

_smoke_lifecycle() {
	local label=$1
	local harness=$2
	local log=$3
	shift 3
	local extra_args=("$@")
	local cfg_file="${XDG_CONFIG_HOME}/jstack/config.json"

	"${ROOT}/jstack" install --harness "${harness}" ${extra_args[@]+"${extra_args[@]}"} >"${log}.install" 2>&1 || {
		say "✗ ${label}: 安装失败"
		tail -15 "${log}.install" | sed 's/^/  /'
		return 1
	}
	"${ROOT}/jstack" install --harness "${harness}" ${extra_args[@]+"${extra_args[@]}"} >"${log}.reinstall" 2>&1 || {
		say "✗ ${label}: 重复安装失败"
		tail -15 "${log}.reinstall" | sed 's/^/  /'
		return 1
	}
	if [ "$(grep -c '无变化' "${log}.reinstall" || true)" -lt 3 ]; then
		say "✗ ${label}: 重复安装未对全部三个插件保持无变化"
		sed 's/^/  /' "${log}.reinstall"
		return 1
	fi
	"${ROOT}/jstack" doctor --harness "${harness}" ${extra_args[@]+"${extra_args[@]}"} --json >"${log}.doctor" 2>&1 || {
		say "✗ ${label}: doctor 检查失败"
		sed 's/^/  /' "${log}.doctor"
		return 1
	}
	jq -e '.ok == true and .here.ok == true and .plugins.pstack.state == "discovered" and .plugins.matt.state == "discovered" and .plugins.jstack.state == "discovered"' "${log}.doctor" >/dev/null || {
		say "✗ ${label}: doctor 状态异常"
		sed 's/^/  /' "${log}.doctor"
		return 1
	}
	_smoke_verify_upstream_zero_diff "${label}" "${log}.doctor" || return 1

	# Simulate an existing user config. Retired settings must not leak into the index.
	local here_p
	here_p=$(jq -r '.here.path' "${log}.doctor")
	[ "$(wc -l <"${here_p}")" -eq 4 ] || { say "✗ ${label}: here.md 应只含宿主与路径"; return 1; }
	local route_sk_p
	route_sk_p="$(dirname "${here_p}")/SKILL.md"
	if grep -qE '<(pstack|matt)>/' "${route_sk_p}"; then
		say "✗ ${label}: 已装 route/SKILL.md 仍包含未投影的 <pstack>/<matt> 占位符"
		return 1
	fi
	cp "${here_p}" "${log}.here" || return 1
	jq --arg h "${harness}" '.harnesses[$h].main = "smoke-model high" | .self_merge = ["org/repo"]' "${cfg_file}" >"${cfg_file}.tmp" && mv "${cfg_file}.tmp" "${cfg_file}" || return 1
	JSTACK_NO_PULL=1 "${ROOT}/jstack" update >"${log}.update" 2>&1 || {
		say "✗ ${label}: update 失败"
		sed 's/^/  /' "${log}.update"
		return 1
	}
	diff -q "${log}.here" "${here_p}" >/dev/null || { say "✗ ${label}: 旧配置改变了 here.md"; return 1; }
	"${ROOT}/jstack" doctor --harness "${harness}" ${extra_args[@]+"${extra_args[@]}"} --json >"${log}.post_update_doctor" 2>&1 || {
		say "✗ ${label}: update 后 doctor 检查失败"
		sed 's/^/  /' "${log}.post_update_doctor"
		return 1
	}
	jq -e '.ok == true and .here.ok == true and .plugins.pstack.state == "discovered" and .plugins.matt.state == "discovered" and .plugins.jstack.state == "discovered"' "${log}.post_update_doctor" >/dev/null || {
		say "✗ ${label}: update 后 doctor 状态异常"
		sed 's/^/  /' "${log}.post_update_doctor"
		return 1
	}
	_smoke_verify_upstream_zero_diff "${label} (post-update)" "${log}.post_update_doctor" || return 1
	say "✓ ${label}: 安装、幂等重装、doctor、update 和旧配置隔离均通过"
}

smoke_claude_code() {
	command -v claude >/dev/null 2>&1 || { say "- 未找到 claude CLI，跳过"; return 1; }
	local dir="${WORK}/smoke/claude-code"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local -x CLAUDE_CONFIG_DIR="${HOME}/.claude"
	mkdir -p "${dir}" "${CLAUDE_CONFIG_DIR}"
	printf '{"model":"sonnet"}\n' >"${CLAUDE_CONFIG_DIR}/settings.json"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "Claude Code" claude-code "${dir}/cc") || return 1
	local cc_pstack_ip
	cc_pstack_ip=$(jq -r '.here.entries.pstack.path // empty' "${dir}/cc.doctor")
	if [ -f "${cc_pstack_ip}/agents/poteto-agent.md" ] && grep -qE '^(model|is_background):' "${cc_pstack_ip}/agents/poteto-agent.md"; then
		say "✗ Claude Code: 已装 poteto-agent.md 仍残留 Cursor model/is_background 字段"
		return 1
	fi
	for cc_plug in pstack matt jstack; do
		local cc_ip
		cc_ip=$(jq -r ".plugins.${cc_plug}.sources[0].path // empty" "${dir}/cc.doctor")
		if [ -n "${cc_ip}" ] && ! claude plugin validate "${cc_ip}" >"${dir}/validate-${cc_plug}.log" 2>&1; then
			say "✗ Claude Code: 个人插件 ${cc_plug} plugin validate 失败"
			sed 's/^/  /' "${dir}/validate-${cc_plug}.log"
			return 1
		fi
	done
	[ ! -e "${CLAUDE_CONFIG_DIR}/rules/pstack-models.md" ] || { say "✗ Claude Code: 不应生成 pstack-models.md"; return 1; }
	"${ROOT}/jstack" uninstall --harness claude-code >"${dir}/uninstall.log" 2>&1 || { say "✗ Claude Code: 卸载失败"; return 1; }
	[ ! -e "${CLAUDE_CONFIG_DIR}/plugins/cache/jstack" ] && [ ! -e "${CLAUDE_CONFIG_DIR}/plugins/.jstack-marketplace" ] || { say "✗ Claude Code: 卸载残留缓存或 marketplace"; return 1; }
	_smoke_verify_uninstalled "Claude Code" claude-code "${dir}/post-uninstall.doctor" || return 1
	jq -e '.model == "sonnet"' "${CLAUDE_CONFIG_DIR}/settings.json" >/dev/null || { say "✗ Claude Code: 用户 settings.json 被破坏"; return 1; }
	_smoke_check_clean_repo "Claude Code" "${repo}" || return 1
}

smoke_codex() {
	command -v codex >/dev/null 2>&1 || { say "- 未找到 codex CLI，跳过"; return 1; }
	local dir="${WORK}/smoke/codex"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local -x CODEX_HOME="${HOME}/.codex"
	mkdir -p "${dir}" "${CODEX_HOME}"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "Codex" codex "${dir}/codex") || return 1
	env -i PATH="${PATH}" HOME="${HOME}" CODEX_HOME="${CODEX_HOME}" bash -c 'cd "$1" && exec codex debug prompt-input' _ "${repo}" >"${dir}/catalog.json" 2>"${dir}/catalog.err" || {
		say "✗ Codex: codex debug prompt-input 执行失败"
		tail -15 "${dir}/catalog.err" | sed 's/^/  /'
		return 1
	}
	jq -e 'any(.[] | select(.role=="developer") | .content[]?.text // empty; contains("jstack:route"))' \
		"${dir}/catalog.json" >/dev/null || {
		say "✗ Codex: 未在目录中发现 jstack:route"
		return 1
	}
	[ -d "${CODEX_HOME}/plugins/.jstack-marketplace" ] || { say "✗ Codex: 未暂存持久 marketplace 目录"; return 1; }
	"${ROOT}/jstack" uninstall --harness codex >"${dir}/uninstall.log" 2>&1 || { say "✗ Codex: 卸载失败"; return 1; }
	[ ! -e "${CODEX_HOME}/plugins/.jstack-marketplace" ] && [ ! -e "${CODEX_HOME}/plugins/cache/jstack" ] || { say "✗ Codex: 卸载残留缓存或 marketplace"; return 1; }
	_smoke_verify_uninstalled "Codex" codex "${dir}/post-uninstall.doctor" || return 1
	_smoke_check_clean_repo "Codex" "${repo}" || return 1
}

smoke_pi() {
	command -v pi >/dev/null 2>&1 || { say "- 未找到 pi CLI，跳过"; return 1; }
	local dir="${WORK}/smoke/pi"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local -x PI_CODING_AGENT_DIR="${HOME}/.pi/agent"
	local -x PI_AGENT_DIR="${PI_CODING_AGENT_DIR}"
	mkdir -p "${dir}" "${PI_CODING_AGENT_DIR}"
	printf '{"defaultThinkingLevel":"high"}\n' >"${PI_CODING_AGENT_DIR}/settings.json"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "Pi" pi "${dir}/pi") || return 1
	local af
	for af in "${ROOT}/dist/pi/pstack/agents/"*.md; do
		[ -f "${af}" ] || continue
		[ -f "${PI_CODING_AGENT_DIR}/agents/$(basename "${af}")" ] || { say "✗ Pi: 未生成 $(basename "${af}")"; return 1; }
	done
	"${ROOT}/jstack" uninstall --harness pi >"${dir}/uninstall.log" 2>&1 || { say "✗ Pi: 卸载失败"; return 1; }
	_smoke_verify_uninstalled "Pi" pi "${dir}/post-uninstall.doctor" || return 1
	jq -e '.defaultThinkingLevel == "high"' "${PI_CODING_AGENT_DIR}/settings.json" >/dev/null || { say "✗ Pi: 用户 settings.json 被破坏"; return 1; }
	_smoke_check_clean_repo "Pi" "${repo}" || return 1
}

smoke_omp() {
	command -v omp >/dev/null 2>&1 || { say "- 未找到 omp CLI，跳过"; return 1; }
	local dir="${WORK}/smoke/omp"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local -x OMP_PLUGINS_DIR="${HOME}/.omp/plugins"
	mkdir -p "${dir}" "${OMP_PLUGINS_DIR}"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "OMP" omp "${dir}/omp") || return 1
	[ -d "${OMP_PLUGINS_DIR}/.jstack-marketplace" ] || { say "✗ OMP: 未暂存持久 marketplace 目录"; return 1; }
	"${ROOT}/jstack" uninstall --harness omp >"${dir}/uninstall.log" 2>&1 || { say "✗ OMP: 卸载失败"; return 1; }
	[ ! -e "${OMP_PLUGINS_DIR}/.jstack-marketplace" ] || { say "✗ OMP: 卸载残留 .jstack-marketplace"; return 1; }
	_smoke_verify_uninstalled "OMP" omp "${dir}/post-uninstall.doctor" || return 1
	_smoke_check_clean_repo "OMP" "${repo}" || return 1
}

smoke_cursor() {
	local dir="${WORK}/smoke/cursor"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local -x CURSOR_HOME="${HOME}/.cursor"
	local -x CURSOR_PLUGINS_DIR="${CURSOR_HOME}/plugins"
	local loader=/Applications/Cursor.app/Contents/Resources/app/molten/dist/engine/plugins-loader.cjs
	mkdir -p "${dir}"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "Cursor" cursor "${dir}/cursor") || return 1
	[ ! -e "${CURSOR_HOME}/rules/pstack-models.mdc" ] || { say "✗ Cursor: 不应生成 pstack-models.mdc"; return 1; }
	if [ -f "${loader}" ]; then
		if command -v node >/dev/null 2>&1; then
			node - "${HOME}" "${loader}" "${repo}" >"${dir}/loader.out" 2>"${dir}/loader.err" <<'JS' || { say "✗ Cursor 加载器校验失败"; cat "${dir}/loader.err"; return 1; }
const { loadPlugins } = require(process.argv[3]);
(async () => {
  const r = await loadPlugins({ roots: [process.argv[4]], home: process.argv[2], backend: null, userLocal: true, localVariables: async () => new Map(), skipInstalls: async () => new Map() });
  const by = new Map(r.plugins.map(p => [p.identifier?.sourceInfo?.name, p]));
  const wanted = ['jstack', 'matt', 'pstack'];
  const fails = r.failures.filter(f => wanted.some(n => JSON.stringify(f).includes(n)));
  if (wanted.some(n => !by.has(n)) || fails.length) { console.error(JSON.stringify(fails)); process.exit(1); }
  const has = (p, l, n) => (by.get(p)?.[l] || []).some(x => x.name === n);
  const nonEmpty = (p, l) => (by.get(p)?.[l] || []).length > 0;
  if (!has('jstack','skills','route') || !nonEmpty('pstack','skills') || !nonEmpty('matt','skills')) process.exit(1);
})();
JS
			say "✓ Cursor: 原生 plugins-loader 加载 jstack/matt/pstack 通过"
		else
			say "- Cursor: 未找到 node，跳过原生 plugins-loader 加载校验"
		fi
	fi
	"${ROOT}/jstack" uninstall --harness cursor >"${dir}/uninstall.log" 2>&1 || { say "✗ Cursor: 卸载失败"; return 1; }
	_smoke_verify_uninstalled "Cursor" cursor "${dir}/post-uninstall.doctor" || return 1
	_smoke_check_clean_repo "Cursor" "${repo}" || return 1
}

smoke_opencode() {
	command -v opencode >/dev/null 2>&1 || { say "- 未找到 opencode CLI，跳过"; return 1; }
	local dir="${WORK}/smoke/opencode"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local oc_dir="${XDG_CONFIG_HOME}/opencode"
	local -x OPENCODE_CONFIG_DIR="${oc_dir}"
	local skills_dir="${oc_dir}/skills"
	mkdir -p "${dir}" "${skills_dir}/user-own-skill"
	printf '# user skill\n' >"${skills_dir}/user-own-skill/SKILL.md"
	printf '{"user_setting":true}\n' >"${oc_dir}/opencode.json"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "OpenCode" opencode "${dir}/oc") || return 1
	[ -d "${oc_dir}/jstack/pstack" ] && [ -d "${oc_dir}/jstack/matt" ] || { say "✗ OpenCode: jstack/pstack 或 jstack/matt 未安装"; return 1; }
	[ ! -e "${skills_dir}/pstack" ] && [ ! -e "${skills_dir}/matt" ] || { say "✗ OpenCode: pstack/matt 不应写入 skills/"; return 1; }
	local af
	local bname
	for af in "${ROOT}/dist/opencode/pstack/agents/"*.md; do
		[ -f "${af}" ] || continue
		bname=$(basename "${af}")
		[ -f "${oc_dir}/agents/${bname}" ] || { say "✗ OpenCode: 未生成 ${bname}"; return 1; }
		grep -q '^mode: subagent$' "${oc_dir}/agents/${bname}" || { say "✗ OpenCode: ${bname} 缺少 mode: subagent"; return 1; }
		! grep -q '^model:' "${oc_dir}/agents/${bname}" || { say "✗ OpenCode: ${bname} 不应含 model 字段"; return 1; }
	done
	jq -e '.user_setting == true' "${oc_dir}/opencode.json" >/dev/null || { say "✗ OpenCode: opencode.json 被修改"; return 1; }
	"${ROOT}/jstack" uninstall --harness opencode >"${dir}/uninstall.log" 2>&1 || { say "✗ OpenCode: 卸载失败"; return 1; }
	_smoke_verify_uninstalled "OpenCode" opencode "${dir}/post-uninstall.doctor" || return 1
	[ -f "${skills_dir}/user-own-skill/SKILL.md" ] || { say "✗ OpenCode: 用户自有技能被误删"; return 1; }
	jq -e '.user_setting == true' "${oc_dir}/opencode.json" >/dev/null || { say "✗ OpenCode: 卸载后 opencode.json 被破坏"; return 1; }
	[ ! -e "${skills_dir}/route" ] && [ ! -e "${oc_dir}/jstack" ] && [ ! -e "${oc_dir}/agents" ] || { say "✗ OpenCode: 卸载残留文件"; return 1; }
	_smoke_check_clean_repo "OpenCode" "${repo}" || return 1
}

smoke_agents() {
	local dir="${WORK}/smoke/agents"
	local repo="${dir}/repo"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	local -x AGENTS_HOME="${HOME}/.agents"
	local skills_dir="${AGENTS_HOME}/skills"
	mkdir -p "${dir}" "${skills_dir}/user-own-skill"
	printf '# user skill\n' >"${skills_dir}/user-own-skill/SKILL.md"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "Agents" agents "${dir}/ag") || return 1
	python3 - "${ROOT}" "${AGENTS_HOME}" <<'PY' || { say "✗ Agents: ~/.agents/skills 软链集合校验失败"; return 1; }
import os, pathlib, sys
root = pathlib.Path(sys.argv[1])
ag_home = pathlib.Path(sys.argv[2])
sys.path.insert(0, str(root / "scripts"))
import jstack_core as core
cfg = core.load_jstack_json(root)
want = {"route"}
for src in ("pstack", "matt"):
    picks = core.parse_source_picks(cfg, src)
    up = root / "upstream" / src
    for sm in (up / "skills").rglob("SKILL.md"):
        rel = sm.relative_to(up).as_posix()
        if picks == ["*"] or any(rel == p or rel.startswith(p + "/") for p in picks):
            want.add(sm.parent.name)
sk_dir = ag_home / "skills"
for name in sorted(want):
    lp = sk_dir / name
    if not lp.is_symlink() or not (lp / "SKILL.md").is_file():
        print(f"missing or broken agents symlink: {lp}")
        sys.exit(1)
PY
	"${ROOT}/jstack" uninstall --harness agents >"${dir}/uninstall.log" 2>&1 || { say "✗ Agents: 卸载失败"; return 1; }
	_smoke_verify_uninstalled "Agents" agents "${dir}/post-uninstall.doctor" || return 1
	[ -f "${skills_dir}/user-own-skill/SKILL.md" ] || { say "✗ Agents: 用户自有技能被误删"; return 1; }
	[ ! -e "${AGENTS_HOME}/jstack" ] && [ ! -L "${skills_dir}/route" ] && [ ! -L "${skills_dir}/poteto-mode" ] || { say "✗ Agents: 卸载残留文件或软链"; return 1; }
	_smoke_check_clean_repo "Agents" "${repo}" || return 1
}

smoke_generic() {
	local dir="${WORK}/smoke/generic"
	local repo="${dir}/repo"
	local export_dir="${dir}/exported-skills"
	local moved_dir="${dir}/relocated-skills"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	mkdir -p "${dir}" "${export_dir}/custom-skill" "${moved_dir}"
	printf '# custom\n' >"${export_dir}/custom-skill/SKILL.md"
	_smoke_make_clean_repo "${repo}" || return 1
	(cd "${repo}" && _smoke_lifecycle "Generic" generic "${dir}/gen" --dest "${export_dir}") || return 1
	grep -q '`<pstack>`：upstream/pstack' "${export_dir}/route/here.md" || { say "✗ Generic: here.md 未使用相对路径"; return 1; }
	grep -q '\[why\](upstream/pstack/skills/why/SKILL.md)' "${export_dir}/route/SKILL.md" || { say "✗ Generic: route/SKILL.md 未使用相对 Markdown 链接"; return 1; }
	cp -R "${export_dir}/route" "${moved_dir}/route"
	"${ROOT}/jstack" doctor --harness generic --dest "${moved_dir}" --json >"${dir}/moved.doctor" 2>&1 || {
		say "✗ Generic: 搬移目录后 doctor 失败"
		sed 's/^/  /' "${dir}/moved.doctor"
		return 1
	}
	jq -e '.ok == true and .here.ok == true' "${dir}/moved.doctor" >/dev/null || { say "✗ Generic: 搬移后 here.md 相对路径失效"; return 1; }
	"${ROOT}/jstack" uninstall --harness generic >"${dir}/uninstall.log" 2>&1 || { say "✗ Generic: 卸载失败"; return 1; }
	[ ! -e "${export_dir}/route" ] || { say "✗ Generic: route 目录未卸载"; return 1; }
	_smoke_verify_uninstalled "Generic" generic "${dir}/post-uninstall.doctor" --dest "${export_dir}" || return 1
	[ -f "${export_dir}/custom-skill/SKILL.md" ] || { say "✗ Generic: 导出目录内用户自有技能被误删"; return 1; }
	_smoke_check_clean_repo "Generic" "${repo}" || return 1
}

smoke_project() {
	local dir="${WORK}/smoke/project"
	local src="${dir}/src"
	local clone="${dir}/clone"
	local -x HOME="${dir}/home"
	local -x XDG_CONFIG_HOME="${HOME}/.config"
	local -x JSTACK_CONFIG="${XDG_CONFIG_HOME}/jstack/config.json"
	mkdir -p "${dir}" "${HOME}"

	_smoke_make_clean_repo "${src}" || return 1
	"${ROOT}/jstack" install --project "${src}" >"${dir}/install.log" 2>&1 || {
		say "✗ Project: 安装失败"
		sed 's/^/  /' "${dir}/install.log"
		return 1
	}
	git -C "${src}" add -A || return 1
	git -C "${src}" commit -qm "add jstack project" || return 1
	git clone -q --no-local "${src}" "${clone}" || { say "✗ Project: 冷克隆失败"; return 1; }

	local non_agents_symlinks
	non_agents_symlinks=$(find "${clone}" \( -path "${clone}/.git" -o -path "${clone}/.agents" \) -prune -o -type l -print)
	if [ -n "${non_agents_symlinks}" ]; then
		say "✗ Project: 冷克隆在 .agents/ 之外包含符号链接：${non_agents_symlinks}"
		return 1
	fi
	"${ROOT}/jstack" doctor --project "${clone}" >"${dir}/doctor.log" 2>&1 || {
		say "✗ Project: 冷克隆 doctor 失败"
		sed 's/^/  /' "${dir}/doctor.log"
		return 1
	}
	[ ! -e "${clone}/.claude/skills/route/here.md" ] || { say "✗ Project: 不应再生成项目级 here.md"; return 1; }
	if grep -qE '<(pstack|matt)>/' "${clone}/.claude/skills/route/SKILL.md" || ! grep -q '`\.claude/skills/why/SKILL.md`' "${clone}/.claude/skills/route/SKILL.md"; then
		say "✗ Project: .claude/skills/route/SKILL.md 未投影为具体仓库相对路径"
		return 1
	fi

	local expected_skills_file="${dir}/expected-skills.json"
	python3 - "${ROOT}" "${clone}" "${expected_skills_file}" <<'PY' || { say "✗ Project: 技能集合校验失败"; return 1; }
import json, os, pathlib, sys
root = pathlib.Path(sys.argv[1])
clone = pathlib.Path(sys.argv[2])
out_p = pathlib.Path(sys.argv[3])
sys.path.insert(0, str(root / "scripts"))
import jstack_core as core
cfg = core.load_jstack_json(root)
want = {"route"}
for src in ("pstack", "matt"):
    picks = core.parse_source_picks(cfg, src)
    up = root / "upstream" / src
    for sm in (up / "skills").rglob("SKILL.md"):
        rel = sm.relative_to(up).as_posix()
        if picks == ["*"] or any(rel == p or rel.startswith(p + "/") for p in picks):
            want.add(sm.parent.name)
got = {d.name for d in (clone / ".claude/skills").iterdir() if d.is_dir() and not d.is_symlink() and (d / "SKILL.md").is_file()}
if got != want or not want:
    print(f".claude/skills set mismatch: missing={sorted(want - got)} unexpected={sorted(got - want)}")
    sys.exit(1)
got_ag = {d.name for d in (clone / ".agents/skills").iterdir() if d.is_symlink() and os.readlink(d).replace("\\", "/") == f"../../.claude/skills/{d.name}" and (d / "SKILL.md").is_file()}
if got_ag != want:
    print(f".agents/skills symlink mismatch: missing={sorted(want - got_ag)} unexpected={sorted(got_ag - want)}")
    sys.exit(1)
docs_lnk = clone / ".agents/docs"
if not docs_lnk.is_symlink() or os.readlink(docs_lnk).replace("\\", "/") != "../.claude/docs" or not (docs_lnk / "harness/claude-code.md").is_file():
    print(".agents/docs symlink invalid")
    sys.exit(1)
out_p.write_text(json.dumps(sorted(want), ensure_ascii=False) + "\n", encoding="utf-8")
PY
	local expected_n
	expected_n=$(jq 'length' "${expected_skills_file}")
	[ "${expected_n}" -gt 0 ] || { say "✗ Project: 技能数为 0"; return 1; }

	# Codex reads the project rule through AGENTS.md, without any personal plugins.
	if command -v codex >/dev/null 2>&1; then
		local h_codex="${dir}/home-codex"
		local expected_rule_file="${dir}/expected-rule.txt"
		python3 - "${clone}/AGENTS.md" "${expected_rule_file}" <<'PY' || { say "✗ Project/Codex: 无法提取 AGENTS.md 受管块"; return 1; }
import pathlib, re, sys
txt = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
m = re.search(r"<!-- jstack:start -->\n(.*?)\n<!-- jstack:end -->", txt, re.S)
if not m or not m.group(1).strip():
    sys.exit(1)
pathlib.Path(sys.argv[2]).write_text(m.group(1).strip(), encoding="utf-8")
PY
		mkdir -p "${h_codex}/.codex"
		(cd "${clone}" && env -i PATH="${PATH}" HOME="${h_codex}" CODEX_HOME="${h_codex}/.codex" \
			codex debug prompt-input "整理一份周报") >"${dir}/project-input.json" 2>"${dir}/project-input.err" || {
			say "✗ Project/Codex: 无法读取 prompt-input"
			tail -15 "${dir}/project-input.err"
			return 1
		}
		jq -e --rawfile rule "${expected_rule_file}" \
			'any(.[] | .content[]?.text // empty; contains($rule | rtrimstr("\n")))' "${dir}/project-input.json" >/dev/null || {
			say "✗ Project/Codex: 会话输入中缺少项目路由规则"
			return 1
		}
		jq -e 'any(.[] | select(.role=="developer") | .content[]?.text // empty; contains("poteto-mode"))' \
			"${dir}/project-input.json" >/dev/null || {
			say "✗ Project/Codex: 未通过 .agents/skills 自动发现裸名技能 poteto-mode"
			return 1
		}
		say "✓ Project/Codex: 会话输入包含项目路由规则并经 .agents/skills 自动发现裸名技能"
	else
		say "- Project/Codex: 未安装 codex，跳过"
	fi

	# OMP probe
	if command -v omp >/dev/null 2>&1; then
		local h_omp="${dir}/home-omp"
		mkdir -p "${h_omp}"
		(cd "${clone}" && (printf '{"type":"get_available_commands","id":"1"}\n'; sleep 9) | HOME="${h_omp}" ANTHROPIC_API_KEY=dummy omp --mode rpc >"${dir}/omp-rpc.txt" 2>&1)
		python3 - "${dir}/omp-rpc.txt" "${expected_skills_file}" <<'PY' || { say "✗ Project: OMP 技能探测失败"; return 1; }
import json, pathlib, sys, collections
want = set(json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")))
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    try:
        o = json.loads(line)
    except Exception:
        continue
    if o.get("type") == "response" and o.get("id") == "1":
        if not o.get("success"):
            print("OMP error:", o.get("error"))
            sys.exit(1)
        d = o["data"]
        cmds = d.get("commands", d) if isinstance(d, dict) else d
        sk = [str(x["name"]).removeprefix("skill:") for x in cmds if x.get("source") == "skill"]
        dups = [k for k, v in collections.Counter(sk).items() if v > 1]
        got = set(sk)
        if got != want or dups:
            print(f"OMP mismatch: missing={sorted(want - got)} unexpected={sorted(got - want)} dups={dups}")
            sys.exit(1)
        print(f"✓ Project/OMP: {len(sk)} 个技能精确匹配，无重复")
        sys.exit(0)
print("OMP: no RPC response")
sys.exit(1)
PY
	else
		say "- Project/OMP: 未安装 omp，跳过"
	fi

	# Pi probe
	if command -v pi >/dev/null 2>&1; then
		local h_pi="${dir}/home-pi/agent"
		mkdir -p "${h_pi}"
		(cd "${clone}" && (printf '{"type":"get_commands","id":"1"}\n'; sleep 8) | PI_CODING_AGENT_DIR="${h_pi}" pi --mode rpc --approve --no-session >"${dir}/pi-rpc.txt" 2>&1)
		python3 - "${dir}/pi-rpc.txt" "${clone}" "${expected_skills_file}" <<'PY' || { say "✗ Project: Pi 技能探测失败"; return 1; }
import json, pathlib, sys, collections
clone_path = sys.argv[2]
want = set(json.loads(pathlib.Path(sys.argv[3]).read_text(encoding="utf-8")))
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    try:
        o = json.loads(line)
    except Exception:
        continue
    if o.get("type") == "response" and o.get("id") == "1":
        cmds = (o.get("data") or {}).get("commands") or []
        sk = [c for c in cmds if c.get("source") == "skill" and clone_path in json.dumps(c, ensure_ascii=False)]
        names = [str(c["name"]).removeprefix("skill:") for c in sk]
        dups = [k for k, v in collections.Counter(names).items() if v > 1]
        got = set(names)
        if got != want or dups:
            print(f"Pi mismatch: missing={sorted(want - got)} unexpected={sorted(got - want)} dups={dups}")
            sys.exit(1)
        print(f"✓ Project/Pi: {len(names)} 个技能精确匹配，无重复")
        sys.exit(0)
print("Pi: no RPC response")
sys.exit(1)
PY
	else
		say "- Project/Pi: 未安装 pi，跳过"
	fi

	# OpenCode probe (isolated HOME + XDG, ephemeral free port, kill only own PID)
	if command -v opencode >/dev/null 2>&1; then
		local h_oc="${dir}/home-oc"
		local oc_port
		local pw=""
		local i
		mkdir -p "${h_oc}"
		oc_port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
		(
			oc_pid=""
			trap '[ -n "${oc_pid}" ] && kill "${oc_pid}" 2>/dev/null || true; [ -n "${oc_pid}" ] && wait "${oc_pid}" 2>/dev/null || true' EXIT
			cd "${clone}"
			HOME="${h_oc}" XDG_CONFIG_HOME="${h_oc}/.config" XDG_DATA_HOME="${h_oc}/.local/share" XDG_STATE_HOME="${h_oc}/.local/state" XDG_CACHE_HOME="${h_oc}/.cache" \
				opencode serve --hostname 127.0.0.1 --port "${oc_port}" >"${dir}/oc-serve.log" 2>&1 &
			oc_pid=$!
			for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
				if [ -f "${dir}/oc-serve.log" ]; then
					pw=$(grep 'server password' "${dir}/oc-serve.log" | awk '{print $3}' | head -1 || true)
					[ -n "${pw}" ] && break
				fi
				sleep 0.5
			done
			[ -n "${pw}" ] || { echo "OpenCode server failed to start"; exit 1; }
			for i in 1 2 3 4 5 6 7 8 9 10; do
				curl -s -u "opencode:${pw}" -G "http://127.0.0.1:${oc_port}/api/skill" --data-urlencode "location[directory]=${clone}" -o "${dir}/oc-skills.json" || true
				if python3 -c 'import json,sys; d=json.load(open(sys.argv[1])).get("data",[]); sys.exit(0 if len(d)>0 else 1)' "${dir}/oc-skills.json" 2>/dev/null; then
					break
				fi
				sleep 1
			done
			curl -s -u "opencode:${pw}" -G "http://127.0.0.1:${oc_port}/api/agent" --data-urlencode "location[directory]=${clone}" -o "${dir}/oc-agents.json" || true
			python3 - "${dir}/oc-skills.json" "${dir}/oc-agents.json" "${clone}" "${expected_skills_file}" <<'PY'
import json, pathlib, sys, collections
clone_path = sys.argv[3]
want = set(json.loads(pathlib.Path(sys.argv[4]).read_text(encoding="utf-8")))
d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or []
mine = [x for x in d if clone_path in json.dumps(x, ensure_ascii=False)]
names = [x.get("name") for x in mine]
dups = [k for k, v in collections.Counter(names).items() if v > 1]
bad_dirs = [x.get("path") for x in mine if "/.claude/skills/" not in str(x.get("path", "")) and "/.agents/skills/" not in str(x.get("path", ""))]
got = set(names)
if got != want or dups or bad_dirs:
    print(f"OpenCode mismatch: missing={sorted(want - got)} unexpected={sorted(got - want)} dups={dups} bad_dirs={bad_dirs[:5]}")
    sys.exit(1)
agents_raw = json.load(open(sys.argv[2], encoding="utf-8"))
agents = agents_raw.get("data") if isinstance(agents_raw, dict) else agents_raw
agents = agents or []
pa_hits = [a for a in agents if isinstance(a, dict) and (a.get("name") == "poteto-agent" or a.get("id") == "poteto-agent")]
if len(pa_hits) != 1:
    print(f"OpenCode poteto-agent count={len(pa_hits)} (expected 1): {pa_hits}")
    sys.exit(1)
print(f"✓ Project/OpenCode: {len(names)} 个技能精确匹配，无重复；poteto-agent 唯一")
PY
		) || { say "✗ Project: OpenCode 技能探测失败"; return 1; }
	else
		say "- Project/OpenCode: 未安装 opencode，跳过"
	fi

	# Claude plugin validate & sanitized agent header check
	if [ -f "${clone}/.claude/agents/poteto-agent.md" ] && grep -qE '^(model|is_background):' "${clone}/.claude/agents/poteto-agent.md"; then
		say "✗ Project/Claude: .claude/agents/poteto-agent.md 仍残留 Cursor model/is_background 字段"
		return 1
	fi
	if command -v claude >/dev/null 2>&1; then
		local h_claude="${dir}/home-claude"
		mkdir -p "${h_claude}"
		if (cd "${clone}" && CLAUDE_CONFIG_DIR="${h_claude}" claude plugin validate .claude >"${dir}/claude-validate.log" 2>&1); then
			say "✓ Project/Claude: plugin validate 通过"
		else
			say "✗ Project/Claude: plugin validate 失败"
			sed 's/^/  /' "${dir}/claude-validate.log"
			return 1
		fi
	else
		say "- Project/Claude: 未安装 claude，跳过"
	fi

	# Uninstall and verify restored to pre-install commit tree
	"${ROOT}/jstack" uninstall --project "${clone}" >"${dir}/uninstall.log" 2>&1 || {
		say "✗ Project: 卸载失败"
		sed 's/^/  /' "${dir}/uninstall.log"
		return 1
	}
	if [ -n "$(git -C "${clone}" ls-files --others --exclude-standard)" ]; then
		say "✗ Project: 卸载后仍有未跟踪残留文件"
		return 1
	fi
	if [ -n "$(git -C "${clone}" diff --name-only HEAD~1)" ]; then
		say "✗ Project: 卸载后未恢复到安装前提交状态"
		return 1
	fi
	say "✓ Project: 卸载后恢复干净"
}

cmd_smoke() {
	local which=${1:-all}
	if [ "${which}" = "live" ]; then
		shift || true
		python3 -sEB "${ROOT}/scripts/smoke_live.py" "$@"
		return $?
	fi
	local harness
	local harnesses
	local rc=0
	command -v jq >/dev/null 2>&1 || die "smoke 需要 jq"
	mkdir -p "${WORK}/smoke"
	case ${which} in
	all) harnesses="claude-code codex pi omp cursor opencode agents generic project" ;;
	claude-code | codex | pi | omp | cursor | opencode | agents | generic | project) harnesses=${which} ;;
	*) die "用法：./jstack smoke [claude-code|codex|pi|omp|cursor|opencode|agents|generic|project|all|live]" ;;
	esac
	for harness in ${harnesses}; do
		if [ "${harness}" != cursor ] && [ "${harness}" != agents ] && [ "${harness}" != generic ] && [ "${harness}" != project ] && ! harness_present "${harness}"; then
			case ${which}:${harness} in
			all:omp | all:codex | all:opencode | all:pi)
				say "- ${harness} 未安装，跳过 smoke"
				continue
				;;
			*)
				say "✗ ${harness} 未安装，无法执行 smoke"
				rc=1
				continue
				;;
			esac
		fi
		if "smoke_${harness//-/_}"; then
			say "✓ ${harness} smoke 通过"
		else
			say "✗ ${harness} smoke 失败"
			rc=1
		fi
	done
	[ "${rc}" -eq 0 ] && say "✓ smoke 通过" || say "✗ smoke 未通过"
	return "${rc}"
}
