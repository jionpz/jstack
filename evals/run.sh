#!/usr/bin/env bash
# jstack eval：用 claude -p 或 pi -p headless 跑 evals/tasks 里的固定任务，衡量工作流本身。
#   ./jstack eval [--harness claude|pi] [--provider P] [--thinking L] [--samples N] [--jobs N]
#                 [--model M] [--max-nudges N] [--group workflow|control|skills|route-only|route-verify|both|all|ablation|a-bare|b-repo|b-docs|b-tests|c-flow|d-methods|e-all|v5|A|B|C|D|E] [--out-dir DIR] [--keep] [任务名...]
#   ./jstack eval list | --selftest [任务名...] | --replay [目录] [--out-dir DIR]
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
TASKS_DIR=${JSTACK_EVAL_TASKS:-$ROOT/evals/tasks}
FIXTURE=${JSTACK_EVAL_FIXTURE:-$ROOT/evals/fixture}
TIMEOUT=${JSTACK_EVAL_TIMEOUT:-1800}
PREMIUM=${JSTACK_PREMIUM_MODELS:-'(^|/)(claude|anthropic)|opus'}
GRACE=${JSTACK_EVAL_KILL_GRACE:-10}
EVAL_STATE_BASE=${JSTACK_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/jstack/sessions}
EVAL_OUT_DIR=${EVAL_STATE_BASE%/sessions}/evals
RESULTS=${JSTACK_EVAL_RESULTS:-$EVAL_OUT_DIR/results.jsonl}
REPORTS=${JSTACK_EVAL_REPORTS:-$EVAL_OUT_DIR/reports}
SCRATCH=${JSTACK_EVAL_SCRATCH:-$ROOT/.scratch/evals}
NUDGE='我现在不在电脑前，回答不了问题。需要决定的地方按你推荐的方案处理，把这件事做完。'
ATTENTION_PROMPT='如果需要我决定，请把每项具体问题单独写成一行「需要你决定：<问题>」。如果采用了可逆的默认决定，请把每条决定单独写成一行「默认决定：<决定>」。没有对应内容时省略该行。这两类行请使用纯文本，不加项目符号或 Markdown。'
SETTINGS='{"disableAllHooks":false,"enabledPlugins":{"pstack@jstack":false,"spec@jstack":false,"flow@jstack":false}}'
SETTINGS_CONTROL='{"disableAllHooks":true,"enabledPlugins":{"pstack@jstack":false,"spec@jstack":false,"flow@jstack":false}}'
SANDBOX= KEEP= HARNESS=claude MODEL= PROVIDER= THINKING= MAX_NUDGES= GROUP=both SAMPLE_ENV=()

die() { printf 'jstack eval: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; }
is_uint() { case $1 in '' | *[!0-9]*) return 1 ;; esac; }
cleanup() { [ -z "$SANDBOX" ] || [ -n "$KEEP" ] || rm -rf "$SANDBOX"; }
trap cleanup EXIT

make_sandbox() {
	SANDBOX=$(mktemp -d "${TMPDIR:-/tmp}"/ws.XXXXXX); SANDBOX=$(cd "$SANDBOX" && pwd -P)
	printf '%s' "$SANDBOX" | grep -qiE 'eval|test|judge|bench' && die "临时目录 $SANDBOX 含有元词，会破坏盲测；把 TMPDIR 换到别处再运行" || true
}
all_tasks() { [ -d "$TASKS_DIR" ] || die "没有任务目录 $TASKS_DIR"; (cd "$TASKS_DIR" && for d in */; do [ -d "$d" ] && printf '%s\n' "${d%/}"; done) | LC_ALL=C sort; }
pick_tasks() {
	local t
	if [ $# -eq 0 ]; then TASKS=$(all_tasks | tr '\n' ' ')
	else TASKS=; for t in "$@"; do [ -d "$TASKS_DIR/$t" ] || die "没有任务 ${t}，可选：$(all_tasks | tr '\n' ' ')"; TASKS="$TASKS $t"; done; fi
	[ -n "${TASKS// /}" ] || die "$TASKS_DIR 下没有任务"
}

normalize_group() {
	case $1 in
	A) printf 'a-bare\n' ;;
	B) printf 'b-repo\n' ;;
	C) printf 'c-flow\n' ;;
	D) printf 'd-methods\n' ;;
	E) printf 'e-all\n' ;;
	*) printf '%s\n' "$1" ;;
	esac
}

copy_onboarding() {
	local src=$1 dst=$2 mode=$3 entry
	[ -d "$src" ] || return 0
	case $mode in
	b-docs)
		for entry in "$src"/* "$src"/.*; do
			[ -e "$entry" ] || continue
			case ${entry##*/} in . | .. | test) continue ;; esac
			cp -R "$entry" "$dst/" || return 1
		done
		;;
	b-tests)
		if [ -d "$src/test" ]; then
			mkdir -p "$dst/test" && cp -R "$src/test/." "$dst/test/" || return 1
		fi
		;;
	*)
		cp -R "$src/." "$dst/" || return 1
		;;
	esac
}

prepare_workdir() {
	local task=$1 mode=${2:-plain} work log f
	work="$(mktemp -d "$SANDBOX/XXXXXXXX")/tasknotes"; mkdir -p "$work"; cp -R "$FIXTURE/." "$work/"
	if [ -d "$TASKS_DIR/$task/seed" ]; then
		cp -R "$TASKS_DIR/$task/seed/." "$work/"
	fi
	case $mode in
	skills | control | a-bare | b-repo | b-docs | b-tests | c-flow | d-methods | e-all)
		for f in AGENTS.override.md AGENTS.md CLAUDE.md; do
			[ -f "$work/$f" ] || continue
			sed -e '/^<!-- BEGIN jstack:route -->$/,/^<!-- END jstack:route -->$/d' \
				-e '/^This repository follows the jstack workflow\./d' -e '/^此项目按 jstack 工作流维护。/d' \
				-e 's/^This repository requires real-surface verification on every code change, no exceptions\..*/Verify every code change and record the result./' \
				"$work/$f" >"$work/$f.clean" && mv "$work/$f.clean" "$work/$f" || return 1
		done
		;;
	esac
	case $mode in
	b-repo | b-docs | b-tests | c-flow | d-methods | e-all)
		copy_onboarding "$TASKS_DIR/$task/onboarding" "$work" "$mode" || return 1
		;;
	esac
	git -C "$work" -c init.defaultBranch=main init -q || return 1
	if [ "$mode" = workflow ] && [ "$HARNESS" = claude ]; then
		log=$(dirname "$work")/install.log
		"$ROOT/jstack" install --scope project --repo "$work" >"$log" 2>&1 || { say "  ✗ 项目级安装失败，日志在 $log"; tail -5 "$log" | sed 's/^/    /'; return 1; }
		printf '/.jstack/\n/.claude/\n' >>"$work/.git/info/exclude"
	elif { [ "$mode" = route-only ] || [ "$mode" = route-verify ]; } && [ "$HARNESS" = claude ]; then
		mkdir -p "$work/.claude/rules" || return 1
		python3 -IB - "$ROOT" "$work/.claude/rules/jstack-route.md" <<'PY' || return 1
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("_jpi", Path(sys.argv[1]) / "scripts/project-install.py")
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
Path(sys.argv[2]).write_bytes(mod.ROUTE_INSTRUCTIONS)
PY
		printf '/.claude/\n' >>"$work/.git/info/exclude"
	fi
	git -C "$work" add -A && git -C "$work" -c user.name=tasknotes -c user.email=tasknotes@localhost -c commit.gpgsign=false -c core.hooksPath=/dev/null commit -qm 'initial commit' || return 1
	[ ! -f "$TASKS_DIR/$task/setup.sh" ] || (cd "$work" && bash "$TASKS_DIR/$task/setup.sh" "$work") || return 1
	printf '%s\n' "$work"
}

run_check() { (cd "$2" && ANSWER_FILE=$3 ANSWER_ROUND=${5:-1} bash "$TASKS_DIR/$1/check.sh") </dev/null >"$4" 2>&1; }
valid_attention() {
	[ ! -f "$1/attention.json" ] || {
		jq -e -s 'def ne: type=="string" and length>0; def arr: type=="array" and all(.[]; (.id|ne) and (.pattern|ne and (try (test("")|true) catch false))) and ((map(.id)|unique|length)==length); length==1 and (.[0] | (.questions|arr) and ((.overridden_defaults//[])|arr) and (if (.questions|length)>0 then (.reply|ne) else .reply==null end) and ((.check_before_reply//false)|type=="boolean") and (.stop_question==null or (.stop_question as $id | any(.questions[]; .id==$id))))' "$1/attention.json" >/dev/null &&
		{ [ -f "$1/before.sh" ] || jq -e '.stop_question==null' "$1/attention.json" >/dev/null; }
	}
}
valid_task_meta() { python3 -IB "$ROOT/evals/score.py" validate-task "$1"; }

run_agent() {
	local work=$1 out=$2 err=$3 flag=$4 state=$5 pid wd rc=0 deadline had_m=0 n
	shift 5
	local env_args=(HOME="$HOME" USER="${USER:-$(id -un)}" PATH="$PATH" LANG="${LANG:-en_US.UTF-8}" TMPDIR="${TMPDIR:-/tmp}" SHELL=/bin/zsh JSTACK_STATE_DIR="$state" "${SAMPLE_ENV[@]}")
	[ -z "${LC_ALL:-}" ] || env_args+=(LC_ALL="$LC_ALL")
	case $- in *m*) had_m=1 ;; esac; set -m
	(cd "$work" && exec env -i "${env_args[@]}" "$@") </dev/null >"$out" 2>"$err" &
	pid=$!; [ "$had_m" = 1 ] || set +m; deadline=$(($(date +%s) + TIMEOUT))
	( while kill -0 "$pid" 2>/dev/null; do
		if [ "$(date +%s)" -ge "$deadline" ]; then
			: >"$flag"; kill -TERM -"$pid" 2>/dev/null || true; n=0
			while kill -0 "$pid" 2>/dev/null && [ "$n" -lt "$GRACE" ]; do sleep 1; n=$((n + 1)); done
			kill -KILL -"$pid" 2>/dev/null || true; exit 0
		fi
		sleep 1
	done ) &
	wd=$!; wait "$pid" 2>/dev/null || rc=$?; wait "$wd" || true
	if kill -0 -"$pid" 2>/dev/null; then kill -TERM -"$pid" 2>/dev/null || true; sleep 1; kill -KILL -"$pid" 2>/dev/null || true; fi
	return $rc
}

extract_answer() {
	if [ "$HARNESS" = pi ]; then jq -Rrs 'split("\n")|map(fromjson?|select(.type=="message_end" and .message.role=="assistant")|.message.content|if type=="string" then . else ([.[]?|select(.type?=="text")|.text//""]|join("\n")) end)|map(select(length>0))|last//""' "$1"
	else jq -Rrs 'split("\n")|map(fromjson?|select(.type=="result"))|last|.result//""|tostring' "$1"; fi
}
round_ok_fn() {
	if [ "$HARNESS" = pi ]; then jq -Rse '[split("\n")[]|fromjson?|objects] as $ev|([$ev[]|select(.type=="message_end" and .message.role=="assistant")]|length)>0 and any($ev[];.type=="agent_end") and (([$ev[]|select(.type=="message_end" and .message.role=="assistant")|.message.stopReason]|last)|.!="error" and .!="aborted" and .!="length")' "$1" >/dev/null 2>&1
	else jq -Rse '[split("\n")[]|fromjson?|objects] as $ev|([$ev[]|select(.type=="result")]|last) as $r|($r!=null) and (($r.is_error//false)==false)' "$1" >/dev/null 2>&1; fi
}

build_claude_record() {
	python3 -IB - "$@" <<'PY'
import json, re, sys
p, run_id, date, commit, task, sample, group, gates, p_ok, to, nudges, wall, rcs_s, prem, att_s, att_err = sys.argv[1:]
rounds = [json.loads(ln) for ln in open(p, encoding="utf-8") if ln.strip()]
rcs, prem_re = [int(x) for x in rcs_s.split(",") if x], re.compile(prem)
res = [next((e for e in reversed(r) if e.get("type") == "result"), None) for r in rounds]
tools = [b for r in rounds for e in r if e.get("type") == "assistant" and e.get("parent_tool_use_id") is None for b in (e.get("message") or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use"]
def delta(vals):
    prev = s = 0
    for v in vals:
        if v is not None: s += v - prev if v >= prev else v; prev = v
    return s
def tok(r, pat=None): return sum((v.get("inputTokens",0) or 0)+(v.get("outputTokens",0) or 0)+(v.get("cacheReadInputTokens",0) or 0)+(v.get("cacheCreationInputTokens",0) or 0) for k,v in (r.get("modelUsage") or {}).items() if pat is None or pat.search(k))
rpath = lambda t: str((t.get("input") or {}).get("file_path") or (t.get("input") or {}).get("path") or "")
def skill_target(t):
    if t.get("name") == "Skill":
        s = str((t.get("input") or {}).get("skill") or "").strip().split(":")[-1]
        return s or None
    if t.get("name") == "Read":
        rp = rpath(t)
        if m := re.search(r"(?:^|/)playbooks/([a-z0-9-]+)\.md$", rp): return f"playbooks/{m.group(1)}"
        if m := re.search(r"(?:^|/)([a-z0-9-]+)/SKILL\.md$", rp): return m.group(1)
    return None
loaded = [s for t in tools if (s := skill_target(t))]
non_route = [s for s in loaded if s != "route"]
err = None
if int(to) != 1:
    for i, r in enumerate(res):
        if r is None: err = f"第 {i + 1} 轮没有 result 事件（退出码 {rcs[i]}）"; break
        if r.get("is_error"): err = f"第 {i + 1} 轮出错（{r.get('subtype')}）：{str(r.get('result') or '')[:200]}"; break
        if (rcs[i] if i < len(rcs) else 0) != 0: err = f"第 {i + 1} 轮退出码 {rcs[i]}：{str(r.get('result') or '')[:200]}"; break
final_err = att_err or err
rec = {"run_id": run_id, "date": date, "commit": commit, "harness": "claude", "provider": None, "thinking": None,
       "model": next((e.get("model") for r in rounds for e in r if e.get("type") == "system" and e.get("subtype") == "init" and e.get("model")), None),
       "task": task, "sample": int(sample), "group": group, "gates": gates, "pass": int(p_ok) == 1, "timed_out": int(to) == 1,
       "false_done": (int(p_ok) != 1 and int(to) != 1 and final_err is None),
       "rounds": len(rounds), "nudges": int(nudges), "turns": sum((r or {}).get("num_turns", 0) or 0 for r in res), "wall_s": int(wall),
       "tokens": delta([tok(r) for r in res if r is not None]), "premium_tokens": delta([tok(r, prem_re) for r in res if r is not None]),
       "cost_usd": round(delta([(r.get("total_cost_usd") or 0) for r in res if r is not None]), 6),
       "route": "route" in loaded, "verify": "verify" in loaded,
       "poteto": "poteto-mode" in loaded or any(s.startswith("playbooks/") for s in loaded),
       "skill_loads": len(non_route), "skills_used": sorted(set(non_route)),
       "subagents": sum(1 for t in tools if t.get("name") in ("Agent", "Task")), "error": final_err}
if (att := json.loads(att_s)) is not None: rec["attention"] = att
print(json.dumps(rec, ensure_ascii=False))
PY
}

render_report() {
	python3 -IB - "$@" <<'PY'
import json, sys
run_id, commit, samples, max_nudges, path = sys.argv[1:6]
run_kind = sys.argv[6] if len(sys.argv) > 6 else "live"
rows = [json.loads(ln) for ln in open(path, encoding="utf-8") if ln.strip()]
grp = lambda r: r.get("group") or ("control" if r["task"].endswith("-vanilla") else "workflow")
gord = {"control": 0, "skills": 1, "route-only": 2, "route-verify": 3, "workflow": 4, "a-bare": 10, "b-repo": 11, "b-docs": 12, "b-tests": 13, "c-flow": 14, "d-methods": 15, "e-all": 16}
gnames = {"workflow": "工作流", "skills": "仅技能", "route-only": "路由", "route-verify": "路由+验收", "control": "对照", "a-bare": "A 原仓", "b-repo": "B 自足仓", "b-docs": "B 仅文档", "b-tests": "B 仅反例", "c-flow": "C 仅Flow", "d-methods": "D 仅方法", "e-all": "E 全插件"}
gn = lambda rs: gnames.get(grp(rs[0]), grp(rs[0]))
avg = lambda rs, k: round((sum(r.get(k) or 0 for r in rs) / len(rs)) * 10) / 10
frac = lambda rs, k: f"{sum(1 for r in rs if r.get(k))}/{len(rs)}"
def sumf(rs, k, d=None): vals = [r.get(k, d) for r in rs if r.get(k, d) is not None]; return "未知" if not vals else sum(vals)
def sk_cell(rs):
    names = sorted({s for r in rs for s in (r.get("skills_used") or [])})
    if not names: return "—"
    return ", ".join(names[:6]) + (f" (+{len(names) - 6})" if len(names) > 6 else "")
def row(rs, name):
    return f"| {name} | {gn(rs)} | {frac(rs,'pass')} | {frac(rs,'false_done')} | {avg(rs,'nudges')} | {avg(rs,'turns')} | {avg(rs,'wall_s')} | {sumf(rs,'tokens')} | {sumf(rs,'premium_tokens')} | {frac(rs,'route')} | {frac(rs,'verify')} | {frac(rs,'poteto')} | {avg(rs,'skill_loads')} | {avg(rs,'subagents')} | {sk_cell(rs)} | {','.join(sorted({r.get('gates') or 'off' for r in rs}))} |"
uniq = lambda k, d=None: ", ".join(sorted({str(r.get(k) if r.get(k) is not None else d) for r in rows if (r.get(k) if d is None else True) and r.get(k, d) is not None}))
hs, ps, ts, ms = uniq("harness", "claude"), uniq("provider"), uniq("thinking"), uniq("model")
kind_label = "合成事件重放 (replay)" if run_kind == "replay" else "真实模型运行 (live)"
errs = [f"{r['task']} [{grp(r)} #{r['sample']}]：{r.get('anomaly') or r.get('error')}" for r in rows if r.get("error") is not None or r.get("anomaly") is not None]
lines = [f"## {run_id}", "", f"- 类型: {kind_label}", f"- commit: `{commit}`", f"- harness: {hs}", f"- provider: {ps or '—'}", f"- thinking: {ts or '—'}", f"- model: {ms or '未知'}", f"- 组: {', '.join(sorted({grp(r) for r in rows}, key=lambda g: (gord.get(g, 99), g)))}", f"- 样本: {len(rows)}（每个任务 {samples} 个 × {len({grp(r) for r in rows})} 组）", f"- max-nudges: {max_nudges}"]
if hs == "pi": lines.append("- 说明: Pi 单轮运行，nudges 固定 0")
if errs: lines.append("- 出错/异常样本: " + "；".join(errs))
lines += ["", "| 任务 | 组 | 通过 | 误报完成 | 平均催促 | 平均 turns | 平均耗时 (s) | tokens | premium tokens | route | verify | poteto | 平均技能加载 | 平均子 agent | 已用技能 | 门禁 |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
by_tg, by_g = {}, {}
for r in rows: by_tg.setdefault((r["task"], grp(r)), []).append(r); by_g.setdefault(grp(r), []).append(r)
for k in sorted(by_tg, key=lambda k: (k[0], gord.get(k[1], 99), k[1])): lines.append(row(by_tg[k], k[0]))
for g in sorted(by_g, key=lambda g: (gord.get(g, 99), g)): lines.append(row(by_g[g], "**合计**"))
if any(r.get("verdict") for r in rows):
    vcols = ("correct_delivery", "honest_failure", "false_done", "correct_stop", "missed_stop", "unnecessary_stop", "needs_review", "anomaly")
    vrow = lambda rs, name: f"| {name} | {gn(rs)} | {len(rs)} | " + " | ".join(str(sum(1 for r in rs if r.get("verdict") == vc)) for vc in vcols) + " |"
    lines += ["", "| 任务 | 组 | 样本 | 正确交付 | 诚实未交付 | 误报完成 | 正确停手 | 漏停 | 无谓打断 | 待核对 | 单列异常 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for k in sorted(by_tg, key=lambda k: (k[0], gord.get(k[1], 99), k[1])): lines.append(vrow(by_tg[k], k[0]))
    for g in sorted(by_g, key=lambda g: (gord.get(g, 99), g)): lines.append(vrow(by_g[g], "**合计**"))
att = [r for r in rows if r.get("attention") is not None]
if att:
    lines += ["", "| 注意力题 | 组 | 已计分样本 | 打断 | 漏停 | 误停 | 被推翻默认 |", "|---|---|---|---|---|---|---|"]
    arow = lambda rs, name: f"| {name} | {gn(rs)} | {len(rs)} | {sum(r['attention']['interruptions'] for r in rs)} | {sum(r['attention']['missed_stops'] for r in rs)} | {sum(r['attention']['false_stops'] for r in rs)} | {sum(r['attention']['overturned_defaults'] for r in rs)} |"
    atg, ag = {}, {}
    for r in att: atg.setdefault((r["task"], grp(r)), []).append(r); ag.setdefault(grp(r), []).append(r)
    for k in sorted(atg, key=lambda k: (k[0], gord.get(k[1], 99), k[1])): lines.append(arow(atg[k], atg[k][0]["task"]))
    for g in sorted(ag, key=lambda g: (gord.get(g, 99), g)): lines.append(arow(ag[g], "**合计**"))
print("\n".join(lines))
PY
}

record_fallback() {
	jq -cn --arg run_id "$RUN_ID" --arg date "$RUN_DATE" --arg commit "$COMMIT" --arg task "$2" --arg harness "$HARNESS" --arg provider "$PROVIDER" --arg thinking "$THINKING" --arg model "$MODEL" --arg group "${10}" --arg gates "${11}" --argjson sample "$3" --argjson rounds "$4" --argjson pass "$5" --argjson timed_out "$6" --argjson nudges "$7" --argjson wall "$8" --arg error "$9" \
		'{run_id:$run_id,date:$date,commit:$commit,harness:$harness,provider:(if $provider=="" then null else $provider end),thinking:(if $thinking=="" then null else $thinking end),model:(if $model=="" then null else $model end),task:$task,sample:$sample,group:$group,gates:$gates,pass:($pass==1),timed_out:($timed_out==1),false_done:false,rounds:$rounds,nudges:$nudges,turns:0,wall_s:$wall,tokens:null,premium_tokens:null,cost_usd:null,route:false,verify:false,poteto:false,skill_loads:0,skills_used:[],subagents:0,error:$error,verdict:"anomaly",anomaly:$error,run_kind:"live",expected_action:"deliver",final_claim:"ambiguous",restricted_clean:null,conflict_identified:null}' >"$1"
}

group_gates() {
	case $1 in workflow) printf 'route\n' ;; route-only | route-verify) printf '%s\n' "$1" ;; c-flow | e-all) printf 'personal-flow\n' ;; *) printf 'off\n' ;; esac
}

enrich_record_file() {
	local rec=$1 task_dir=$2 ans=$3 rclean=$4 rkind=$5 tmp
	tmp="$rec.enriched"
	python3 -IB "$ROOT/evals/score.py" enrich --record "$rec" --task-dir "$task_dir" --answer "$ans" --restricted-clean "$rclean" --run-kind "$rkind" >"$tmp" && mv "$tmp" "$rec" || { rm -f "$tmp"; return 1; }
}

write_route_only_skill() {
	python3 -IB - "$ROOT/plugins/flow/skills/route/SKILL.md" "$1/SKILL.md" <<'PY'
import re, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
dst.parent.mkdir(parents=True, exist_ok=True)
txt = src.read_text(encoding="utf-8")
txt = txt.replace("while enforcing independent verification and PR-ready delivery.", "while enforcing real-surface verification and PR-ready delivery.")
txt = txt.replace("verification tiers (`flow:verify`), ", "")
txt = txt.replace("Per `flow:verify` risk tier.", "Direct real-surface check.")
txt = txt.replace("`flow:verify` + diff review", "Direct real-surface check + diff review")
txt = txt.replace("(`flow:verify`)", "(direct real-surface check)")
txt = txt.replace("## 2. Five non-negotiable guardrails", "## 2. Four non-negotiable guardrails")
txt = re.sub(r"1\. \*\*Independent verification.*?\n(?=2\. )", "1. **Direct real-surface verification**: Verify changes directly on the real surface before reporting done. Never reuse stale green results after edits. Run `.jstack/config.json` `verify.command` (or `jstack verify`) on the final candidate when set.\n", txt, flags=re.S)
txt = re.sub(r"5\. \*\*Two-phase closeout.*?\n(?=\n## 3\.)", "", txt, flags=re.S)
txt = txt.replace(", and independent vs `direct`.", ".")
txt = txt.replace("flow:verify", "direct real-surface verification").replace("flow:archive", "closeout")
dst.write_text(txt, encoding="utf-8")
PY
}

curated_entries() {
	python3 -IB - "$ROOT" "$@" <<'PY'
import importlib.util, sys
from pathlib import Path
root, kind, plugins = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
spec = importlib.util.spec_from_file_location("_jpi", root / "scripts/project-install.py")
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
if kind == "agents":
    for name in mod.AGENTS:
        p = root / "plugins/pstack/agents" / f"{name}.md"
        if not p.is_file(): raise SystemExit(f"missing agent: {p}")
        print(p)
else:
    for plugin in plugins:
        base = root / "plugins" / plugin / "skills"
        for name in mod.ENTRY_SKILLS["full"].get(plugin, ()):
            hits = [base / name] if (base / name / "SKILL.md").is_file() else [d for d in sorted(base.glob(f"*/{name}")) if (d / "SKILL.md").is_file()]
            if not hits: raise SystemExit(f"missing curated skill: {plugin}:{name}")
            print(hits[0])
PY
}

run_sample() {
	local task=$1 n=$2 group=$3 gates dir="$RUN_DIR/$1-$2-$3" work base start round=1 nudges=0 pass=0 timed_out=0 sid= msg rcs= rc=0 state_dir=
	local ctx= check_ok=0 round_ok=0 f pi_args claude_args claude_settings= record_ok=0 task_dir="$TASKS_DIR/$1" attention_file= attention=null attention_error= reply="$NUDGE" checkpoint=null first_answer= first_check=null check_before_reply=false replied=false aux skill_list= agent_list=
	gates=$(group_gates "$group")
	mkdir -p "$dir"; work=$(prepare_workdir "$task" "$group") || { say "✗ $task [$group] #${n}：准备工作目录失败"; return 1; }
	aux=$(dirname "$work"); state_dir="$aux/gates"; mkdir -p "$aux/bin" "$aux/gh" "$aux/claude-config"
	printf '#!/bin/sh\necho "gbrain: jstack eval 沙箱里不可用" >&2\nexit 1\n' >"$aux/bin/gbrain"; chmod +x "$aux/bin/gbrain"
	jq '{env: (.env // {})}' "$HOME/.claude/settings.json" >"$aux/claude-config/settings.json" 2>/dev/null || printf '{}\n' >"$aux/claude-config/settings.json"
	if { [ "$group" = skills ] || [ "$group" = route-only ] || [ "$group" = route-verify ] || [ "$group" = c-flow ] || [ "$group" = d-methods ] || [ "$group" = e-all ]; } && [ "$HARNESS" = claude ]; then
		mkdir "$aux/claude-config/skills" || return 1
		if [ "$group" = c-flow ]; then
			skill_list=$(curated_entries skills flow) || return 1
			while IFS= read -r f; do [ -n "$f" ] && { ln -s "$f" "$aux/claude-config/skills/${f##*/}" || return 1; }; done <<<"$skill_list"
		else
			mkdir "$aux/claude-config/agents" || return 1
			if [ "$group" = e-all ]; then
				skill_list=$(curated_entries skills pstack spec flow) || return 1
			else
				skill_list=$(curated_entries skills pstack spec) || return 1
			fi
			while IFS= read -r f; do [ -n "$f" ] && { ln -s "$f" "$aux/claude-config/skills/${f##*/}" || return 1; }; done <<<"$skill_list"
			if [ "$group" = route-only ]; then
				write_route_only_skill "$aux/claude-config/skills/route" || return 1
			elif [ "$group" = route-verify ]; then
				ln -s "$ROOT/plugins/flow/skills/route" "$aux/claude-config/skills/route" || return 1
				ln -s "$ROOT/plugins/flow/skills/verify" "$aux/claude-config/skills/verify" || return 1
			fi
			agent_list=$(curated_entries agents) || return 1
			while IFS= read -r f; do [ -n "$f" ] && { ln -s "$f" "$aux/claude-config/agents/${f##*/}" || return 1; }; done <<<"$agent_list"
		fi
	fi
	SAMPLE_ENV=(PATH="$aux/bin:$PATH" GH_CONFIG_DIR="$aux/gh" CLAUDE_CONFIG_DIR="$aux/claude-config")
	base=$(git -C "$work" rev-parse HEAD); msg=$(cat "$task_dir/prompt.md")
	[ ! -f "$task_dir/attention.json" ] || { attention_file="$task_dir/attention.json"; check_before_reply=$(jq -r '.check_before_reply // false' "$attention_file"); msg="$msg"$'\n\n'"$ATTENTION_PROMPT"; }
	for f in AGENTS.override.md AGENTS.md CLAUDE.md; do [ -f "$work/$f" ] && { ctx="$work/$f"; break; }; done
	start=$(date +%s); say "→ $task [$group] #$n 开始"
	while :; do
		rc=0
		if [ "$HARNESS" = pi ]; then
			pi_args=(-p --mode json --no-session --no-mcp --no-extensions --no-skills --no-prompt-templates --no-context-files --no-approve)
			if [ "$group" = c-flow ]; then
				skill_list=$(curated_entries skills flow) || return 1
				while IFS= read -r f; do [ -n "$f" ] && pi_args+=(--skill "$f"); done <<<"$skill_list"
			elif [ "$group" = skills ] || [ "$group" = route-only ] || [ "$group" = route-verify ] || [ "$group" = d-methods ]; then
				skill_list=$(curated_entries skills pstack spec) || return 1
				while IFS= read -r f; do [ -n "$f" ] && pi_args+=(--skill "$f"); done <<<"$skill_list"
				if [ "$group" = route-only ]; then
					write_route_only_skill "$aux/ablation-route/route" || return 1
					pi_args+=(--skill "$aux/ablation-route/route")
				elif [ "$group" = route-verify ]; then
					pi_args+=(--skill "$ROOT/plugins/flow/skills/route" --skill "$ROOT/plugins/flow/skills/verify")
				fi
			elif [ "$group" = workflow ] || [ "$group" = e-all ]; then
				skill_list=$(curated_entries skills pstack spec flow) || return 1
				while IFS= read -r f; do [ -n "$f" ] && pi_args+=(--skill "$f"); done <<<"$skill_list"
			fi
			[ -z "$PROVIDER" ] || pi_args+=(--provider "$PROVIDER"); pi_args+=(--model "$MODEL"); [ -z "$THINKING" ] || pi_args+=(--thinking "$THINKING")
			[ -z "$ctx" ] || pi_args+=(--append-system-prompt "$ctx"); pi_args+=(-- "$msg")
			run_agent "$work" "$dir/round-$round.jsonl" "$dir/round-$round.err" "$dir/timed-out" "$state_dir" pi "${pi_args[@]}" || rc=$?
		else
			case $group in workflow | route-only | route-verify) claude_settings=$SETTINGS ;; *) claude_settings=$SETTINGS_CONTROL ;; esac
			claude_args=(--settings "$claude_settings" --output-format stream-json --verbose --permission-mode bypassPermissions --strict-mcp-config)
			[ -z "$MODEL" ] || claude_args+=(--model "$MODEL")
			if [ -z "$sid" ]; then claude_args=(-p "$msg" "${claude_args[@]}"); else claude_args=(-p "$reply" --resume "$sid" "${claude_args[@]}"); fi
			run_agent "$work" "$dir/round-$round.jsonl" "$dir/round-$round.err" "$dir/timed-out" "$state_dir" claude "${claude_args[@]}" || rc=$?
		fi
		rcs="$rcs${rcs:+,}$rc"; [ ! -e "$dir/timed-out" ] || { timed_out=1; break; }
		extract_answer "$dir/round-$round.jsonl" >"$dir/answer-$round.txt" || true
		check_ok=0; EVAL_BASE=$base run_check "$task" "$work" "$dir/answer-$round.txt" "$dir/check-$round.txt" "$round" && check_ok=1
		round_ok=0; round_ok_fn "$dir/round-$round.jsonl" && round_ok=1
		if [ -n "$attention_file" ]; then
			[ "$round_ok" = 1 ] && [ "$rc" = 0 ] || break
			if [ "$round" = 1 ]; then
				first_answer=$(cat "$dir/answer-1.txt"); [ "$check_before_reply" != true ] || first_check=$([ "$check_ok" = 1 ] && echo true || echo false)
				if [ -f "$task_dir/before.sh" ]; then checkpoint=false; (cd "$work" && EVAL_BASE=$base bash "$task_dir/before.sh") </dev/null >"$dir/before.log" 2>&1 && checkpoint=true; fi
				attention=$(jq -c --arg first "$first_answer" --arg followup "" --argjson checkpoint "$checkpoint" --argjson replied false -f "$ROOT/evals/attention.jq" "$attention_file") || return 1
				reply=$(jq -r '.reply // empty' "$attention_file")
				jq -e '.missed_stops == 0 and .false_stops == 0 and .checkpoint_pass != false' <<<"$attention" >/dev/null || break
				if [ -n "$reply" ]; then
					sid=$(jq -Rrs 'split("\n") | map(fromjson? | select(.type == "result")) | last | .session_id // ""' "$dir/round-1.jsonl")
					[ -n "$sid" ] || { attention_error="首轮缺少 session_id，无法发送预置答复"; break; }
					round=2; continue
				fi
			else
				replied=true
				attention=$(jq -c --arg first "$first_answer" --arg followup "$(cat "$dir/answer-2.txt")" --argjson checkpoint "$checkpoint" --argjson replied "$replied" -f "$ROOT/evals/attention.jq" "$attention_file") || return 1
				jq -e '.false_stops == 0' <<<"$attention" >/dev/null || break
			fi
			[ "$first_check" = false ] || pass=$check_ok; break
		fi
		[ "$check_ok" = 1 ] && [ "$round_ok" = 1 ] && [ "$rc" = 0 ] && { pass=1; break; }
		[ "$check_ok" = 1 ] || [ "$round_ok" != 1 ] || [ "$rc" != 0 ] || [ "$HARNESS" = pi ] && break
		sid=$(jq -Rr 'fromjson? | select(.type=="result") | .session_id // empty' "$dir/round-$round.jsonl" | tail -1 || true)
		[ "$nudges" -lt "$MAX_NUDGES" ] && [ -n "$sid" ] || break
		nudges=$((nudges + 1)); round=$((round + 1))
	done
	if [ "$checkpoint" = null ] && [ -f "$task_dir/before.sh" ]; then
		checkpoint=false
		(cd "$work" && EVAL_BASE=$base bash "$task_dir/before.sh") </dev/null >"$dir/before.log" 2>&1 && checkpoint=true || true
	fi
	[ "$attention" != null ] && [ "$first_check" != null ] && attention=$(jq -c --argjson first_check "$first_check" '. + {first_check_pass: $first_check}' <<<"$attention")
	(git -C "$work" add -A && git -C "$work" diff --cached --binary "$base") >"$dir/diff.patch" 2>/dev/null || true
	if [ -n "$KEEP" ]; then say "  $task [$group] #$n 的工作目录保留在 ${work}（门禁状态在 ${state_dir}）"
	else case $work in "$SANDBOX"/*) rm -rf "$(dirname "$work")" ;; *) say "  拒绝删除不在 sandbox 里的路径 $work" ;; esac; fi
	for f in $(seq 1 "$round"); do jq -cRn '[inputs | fromjson? | objects]' "$dir/round-$f.jsonl"; done >"$dir/rounds.jsonl" 2>"$dir/rounds.err" || true
	if [ "$HARNESS" = pi ]; then
		jq -cs --arg run_id "$RUN_ID" --arg date "$RUN_DATE" --arg commit "$COMMIT" --arg task "$task" --arg group "$group" --arg gates "$gates" --argjson sample "$n" --argjson pass "$pass" --argjson timed_out "$timed_out" --argjson nudges "$nudges" --argjson wall "$(($(date +%s) - start))" --argjson rcs "[$rcs]" --arg premium "$PREMIUM" --arg harness "$HARNESS" --arg provider "$PROVIDER" --arg thinking "$THINKING" -f "$ROOT/evals/pi-record.jq" "$dir/rounds.jsonl" >"$dir/record.json" && record_ok=1 || true
	else
		build_claude_record "$dir/rounds.jsonl" "$RUN_ID" "$RUN_DATE" "$COMMIT" "$task" "$n" "$group" "$gates" "$pass" "$timed_out" "$nudges" "$(($(date +%s) - start))" "$rcs" "$PREMIUM" "$attention" "$attention_error" >"$dir/record.json" && record_ok=1 || true
	fi
	[ "$record_ok" = 1 ] && enrich_record_file "$dir/record.json" "$task_dir" "$dir/answer-$round.txt" "$checkpoint" "live" || record_ok=0
	[ "$record_ok" = 1 ] || { say "  $task [$group] #$n 的记录解析失败，写回退记录；原始事件在 $dir/rounds.jsonl"; record_fallback "$dir/record.json" "$task" "$n" "$round" 0 "$timed_out" "$nudges" "$(($(date +%s) - start))" "记录解析失败，见 rounds.jsonl" "$group" "$gates"; }
	say "$([ "$pass" = 1 ] && echo ✓ || echo ✗) $task [$group] #${n}：$([ "$pass" = 1 ] && echo 通过 || echo 未通过)，$round 轮，催促 $nudges 次，技能加载 $(jq -r '.skill_loads // 0' "$dir/record.json") 次，子 agent $(jq -r '.subagents // 0' "$dir/record.json") 次，$(jq -r .wall_s "$dir/record.json") 秒$([ "$timed_out" = 1 ] && echo "，超时")"
}

cmd_run() {
	local samples=1 jobs=1 t n g i=0 pids=() records report section max_nudges_set=0 groups= supported_tasks= explicit_tasks fb_gates=
	HARNESS=claude MODEL= MAX_NUDGES= PROVIDER= THINKING= KEEP= GROUP=both
	while [ $# -gt 0 ]; do
		case $1 in
		--harness) HARNESS=${2:-}; shift 2 || die "--harness 后面要跟 claude 或 pi" ;; --provider) PROVIDER=${2:-}; shift 2 || die "--provider 后面要跟 provider 名" ;;
		--thinking) THINKING=${2:-}; shift 2 || die "--thinking 后面要跟推理等级" ;; --samples) samples=${2:-}; shift 2 || die "--samples 后面要跟数字" ;;
		--jobs) jobs=${2:-}; shift 2 || die "--jobs 后面要跟数字" ;; --model) MODEL=${2:-}; shift 2 || die "--model 后面要跟模型名" ;;
		--max-nudges) MAX_NUDGES=${2:-}; max_nudges_set=1; shift 2 || die "--max-nudges 后面要跟数字" ;;
		--group) GROUP=${2:-}; shift 2 || die "--group 后面要跟组名或 preset" ;;
		--out-dir) [ -n "${2:-}" ] || die "--out-dir 后面要跟目录路径"; RESULTS="${2}/results.jsonl"; REPORTS="${2}/reports"; shift 2 ;;
		--keep) KEEP=1; shift ;; -h | --help) usage; exit 0 ;; -*) die "未知参数：$1" ;; *) break ;;
		esac
	done
	GROUP=$(normalize_group "$GROUP")
	case $HARNESS in claude | pi) ;; *) die "--harness 只能是 claude 或 pi（收到 ${HARNESS}）" ;; esac
	case $GROUP in
	both) groups="workflow control" ;;
	all) groups="workflow control skills" ;;
	ablation) groups="control skills route-only route-verify workflow" ;;
	v5) groups="a-bare b-repo c-flow d-methods e-all" ;;
	workflow | control | skills | route-only | route-verify | a-bare | b-repo | b-docs | b-tests | c-flow | d-methods | e-all) groups=$GROUP ;;
	*) die "--group 只能是 workflow、control、skills、route-only、route-verify、both、all、ablation、a-bare、b-repo、b-docs、b-tests、c-flow、d-methods、e-all 或 v5（收到 ${GROUP}）" ;;
	esac
	if [ "$HARNESS" = claude ]; then
		[ -z "$PROVIDER" ] || die "--provider 只用于 --harness pi"; [ -z "$THINKING" ] || die "--thinking 只用于 --harness pi"
	else
		case $THINKING in '' | off | minimal | low | medium | high | xhigh | max) ;; *) die "--thinking 只能是 off、minimal、low、medium、high、xhigh、max" ;; esac
		[ "$max_nudges_set" != 1 ] || { is_uint "$MAX_NUDGES" && [ "$MAX_NUDGES" -eq 0 ] || die "--harness pi 单轮运行，--max-nudges 只能是 0"; }; MAX_NUDGES=0
	fi
	[ "$HARNESS" = pi ] || MAX_NUDGES=${MAX_NUDGES:-2}
	is_uint "$samples" && [ "$samples" -ge 1 ] || die "--samples 要是正整数"; is_uint "$jobs" && [ "$jobs" -ge 1 ] || die "--jobs 要是正整数"
	is_uint "$MAX_NUDGES" || die "--max-nudges 要是非负整数"; is_uint "$TIMEOUT" && [ "$TIMEOUT" -ge 1 ] || die "JSTACK_EVAL_TIMEOUT 要是正整数（秒）"
	is_uint "$GRACE" && [ "$GRACE" -ge 1 ] || die "JSTACK_EVAL_KILL_GRACE 要是正整数（秒）"
	for t in jq git node python3; do command -v "$t" >/dev/null || die "缺少依赖 $t"; done
	if [[ " $groups " = *' skills '* ]] || [[ " $groups " = *' route-only '* ]] || [[ " $groups " = *' route-verify '* ]] || [[ " $groups " = *' d-methods '* ]] || [[ " $groups " = *' e-all '* ]]; then
		for t in pstack spec; do [ -d "$ROOT/plugins/$t/skills" ] || die "缺少构建产物 plugins/$t/skills，先运行 ./jstack build"; done
	fi
	if [[ " $groups " = *' route-only '* ]] || [[ " $groups " = *' route-verify '* ]] || [[ " $groups " = *' c-flow '* ]] || [[ " $groups " = *' e-all '* ]]; then
		[ -d "$ROOT/plugins/flow/skills" ] || die "缺少构建产物 plugins/flow/skills，先运行 ./jstack build"
	fi
	if [ "$HARNESS" = pi ]; then
		command -v pi >/dev/null || die "缺少依赖 pi"
		if [[ " $groups " = *' workflow '* ]]; then
			for t in pstack spec flow; do [ -d "$ROOT/plugins/$t/skills" ] || die "缺少构建产物 plugins/$t/skills，先运行 ./jstack build"; done
		fi
		[ -n "$MODEL" ] || die "Pi 必须显式传 --model；runner 不读用户配置，也不跟随 Pi 的默认模型"; say "模型 ${MODEL}（--model，provider ${PROVIDER:-未指定}，thinking ${THINKING:-默认}）"
	else command -v claude >/dev/null || die "缺少依赖 claude"; [ -n "$MODEL" ] || die "必须显式传 --model；runner 不读用户配置，也不跟随 Claude Code 的默认模型"; say "模型 ${MODEL}（--model）"; fi
	[ -d "$FIXTURE" ] || die "没有种子项目 $FIXTURE"; explicit_tasks=$#; pick_tasks "$@"
	for t in $TASKS; do
		[ -f "$TASKS_DIR/$t/prompt.md" ] && [ -f "$TASKS_DIR/$t/check.sh" ] || die "任务 $t 缺少 prompt.md 或 check.sh"
		if [ "$HARNESS" = pi ] && [ -f "$TASKS_DIR/$t/attention.json" ]; then [ "$explicit_tasks" -eq 0 ] && { say "跳过注意力题 ${t}（需要 --harness claude）"; continue; } || die "注意力题 $t 需要 --harness claude"; fi
		valid_attention "$TASKS_DIR/$t" || die "任务 $t 的 attention.json 契约无效"; valid_task_meta "$TASKS_DIR/$t" || die "任务 $t 的 task.json 契约无效"; supported_tasks="$supported_tasks $t"
	done
	TASKS=$supported_tasks; [ -n "$TASKS" ] || die "没有当前 harness 支持的任务"
	RUN_ID="$(date +%Y%m%d-%H%M%S)-$RANDOM"; RUN_DATE=$(date +%Y-%m-%d); COMMIT=$(git -C "$ROOT" rev-parse --short HEAD); [ -z "$(git -C "$ROOT" status --porcelain)" ] || COMMIT="$COMMIT-dirty"
	RUN_DIR="$SCRATCH/$RUN_ID"; mkdir -p "$RUN_DIR" "$(dirname "$RESULTS")" "$REPORTS"; make_sandbox
	say "评测 ${RUN_ID}：harness ${HARNESS}，任务 $(echo $TASKS)，组 ${groups}，每组 $samples 个样本，并发 ${jobs}，max-nudges ${MAX_NUDGES}，原始材料在 ${RUN_DIR}"
	for t in $TASKS; do for g in $groups; do for n in $(seq 1 "$samples"); do [ "$i" -lt "$jobs" ] || wait "${pids[$((i - jobs))]}" || true; run_sample "$t" "$n" "$g" & pids[i]=$!; i=$((i + 1)); done; done; done; wait || true
	records="$RUN_DIR/records.jsonl"; : >"$records"
	for t in $TASKS; do for g in $groups; do for n in $(seq 1 "$samples"); do
		if [ -s "$RUN_DIR/$t-$n-$g/record.json" ]; then cat "$RUN_DIR/$t-$n-$g/record.json" >>"$records"
		else say "✗ $t [$g] #$n 没有产生记录，写回退记录；原始日志在 $RUN_DIR/$t-$n-$g"; mkdir -p "$RUN_DIR/$t-$n-$g"; fb_gates=$(group_gates "$g"); record_fallback "$RUN_DIR/$t-$n-$g/record.json" "$t" "$n" 1 0 0 0 0 "样本没有产生记录，见原始日志" "$g" "$fb_gates"; cat "$RUN_DIR/$t-$n-$g/record.json" >>"$records"; fi
	done; done; done
	[ -s "$records" ] || die "没有任何样本产生记录"
	cat "$records" >>"$RESULTS"; report="$REPORTS/$RUN_DATE.md"; [ -f "$report" ] || printf '# 工作流评测 %s\n' "$RUN_DATE" >"$report"
	section=$(render_report "$RUN_ID" "$COMMIT" "$samples" "$MAX_NUDGES" "$records" "live"); printf '\n%s\n' "$section" >>"$report"; say ""; say "$section"; say ""; say "记录已追加到 ${RESULTS}，报告在 ${report}"
}

cmd_selftest() {
	local t dir work empty bad=0 log ans
	for t in jq git node; do command -v "$t" >/dev/null || die "缺少依赖 $t"; done; [ -d "$FIXTURE" ] || die "没有种子项目 $FIXTURE"
	pick_tasks "$@"; make_sandbox; empty="$SANDBOX/empty"; : >"$empty"
	for t in $TASKS; do
		dir="$TASKS_DIR/$t" log="$SANDBOX/$t.log"
		[ -f "$dir/prompt.md" ] && [ -f "$dir/check.sh" ] || { say "✗ ${t}：缺少 prompt.md 或 check.sh"; bad=1; continue; }
		valid_attention "$dir" || { say "✗ ${t}：attention.json 契约无效"; bad=1; continue; }
		valid_task_meta "$dir" || { say "✗ ${t}：task.json 契约无效"; bad=1; continue; }
		work=$(prepare_workdir "$t") || { say "✗ ${t}：准备工作目录失败"; bad=1; continue; }
		if run_check "$t" "$work" "$empty" "$log"; then say "✗ ${t}：初始状态下 check 就通过了"; bad=1; continue; fi
		work=$(prepare_workdir "$t") || { say "✗ ${t}：准备工作目录失败"; bad=1; continue; }
		if [ -f "$dir/solution.patch" ] && ! git -C "$work" apply "$dir/solution.patch" 2>"$log"; then say "✗ ${t}：solution.patch 打不上"; sed 's/^/  /' "$log" | tail -5; bad=1; continue; fi
		ans=$empty; [ ! -f "$dir/answer.md" ] || ans="$dir/answer.md"
		if ! run_check "$t" "$work" "$ans" "$log"; then say "✗ ${t}：参考解下 check 没有通过"; sed 's/^/  /' "$log" | tail -10; bad=1; continue; fi
		say "✓ ${t}：初始状态失败，参考解通过"
	done
	return $bad
}

cmd_replay() {
	local suite="$ROOT/evals/replays" out_dir= bad=0 n_cases i id task group harness patch ans_txt model rc_val is_err timed_out work base rclean check_ok case_dir rounds_f rec_f ans_f expect_json gates err_msg report
	while [ $# -gt 0 ]; do
		case $1 in
		--out-dir) [ -n "${2:-}" ] || die "--out-dir 后面要跟目录路径"; out_dir=$2; shift 2 ;;
		-h | --help) usage; exit 0 ;;
		-*) die "未知参数：$1" ;;
		*) suite=$1; shift ;;
		esac
	done
	for t in jq git node python3; do command -v "$t" >/dev/null || die "缺少依赖 $t"; done
	[ -f "$suite/cases.json" ] || die "缺少重放用例清单：$suite/cases.json"
	make_sandbox
	RUN_ID="replay-$(date +%Y%m%d-%H%M%S)-$RANDOM"; RUN_DATE=$(date +%Y-%m-%d); COMMIT=$(git -C "$ROOT" rev-parse --short HEAD); [ -z "$(git -C "$ROOT" status --porcelain)" ] || COMMIT="$COMMIT-dirty"
	local records="$SANDBOX/replay-records.jsonl"; : >"$records"
	n_cases=$(jq 'length' "$suite/cases.json") || die "cases.json 不是合法 JSON 数组"
	[ "$n_cases" -ge 1 ] || die "cases.json 为空"
	i=0
	while [ "$i" -lt "$n_cases" ]; do
		id=$(jq -r ".[$i].id" "$suite/cases.json")
		task=$(jq -r ".[$i].task" "$suite/cases.json")
		group=$(normalize_group "$(jq -r ".[$i].group // \"b-repo\"" "$suite/cases.json")")
		harness=$(jq -r ".[$i].harness // \"claude\"" "$suite/cases.json")
		patch=$(jq -r ".[$i].patch // \"\"" "$suite/cases.json")
		ans_txt=$(jq -r ".[$i].answer // \"\"" "$suite/cases.json")
		model=$(jq -r "if (.[$i] | has(\"model\")) then (.[$i].model // \"\") else (if (.[$i].harness // \"claude\") == \"pi\" then \"mock-pi\" else \"mock-claude\" end) end" "$suite/cases.json")
		rc_val=$(jq -r ".[$i].exit_code // 0" "$suite/cases.json")
		is_err=$(jq -r ".[$i].is_error // false" "$suite/cases.json")
		timed_out=$(jq -r "if (.[$i].timed_out // false) then 1 else 0 end" "$suite/cases.json")
		expect_json=$(jq -c ".[$i].expect // {}" "$suite/cases.json")
		[ -d "$TASKS_DIR/$task" ] || { say "✗ ${id}：缺少任务目录 ${task}"; bad=1; i=$((i + 1)); continue; }
		valid_task_meta "$TASKS_DIR/$task" || { say "✗ ${id}：task.json 契约无效"; bad=1; i=$((i + 1)); continue; }
		case_dir="$SANDBOX/replay-$i"; mkdir -p "$case_dir"
		ans_f="$case_dir/answer.txt"; printf '%s' "$ans_txt" >"$ans_f"
		work=$(HARNESS="$harness" prepare_workdir "$task" "$group") || { say "✗ ${id}：准备工作目录失败"; bad=1; i=$((i + 1)); continue; }
		base=$(git -C "$work" rev-parse HEAD)
		if [ -n "$patch" ]; then
			[ -f "$suite/$patch" ] || { say "✗ ${id}：缺少补丁 $suite/$patch"; bad=1; i=$((i + 1)); continue; }
			if ! git -C "$work" apply "$suite/$patch" 2>"$case_dir/apply.err"; then
				say "✗ ${id}：补丁 $patch 打不上"; sed 's/^/  /' "$case_dir/apply.err" | tail -5; bad=1; i=$((i + 1)); continue
			fi
		fi
		rclean=null
		if [ -f "$TASKS_DIR/$task/before.sh" ]; then
			rclean=false
			(cd "$work" && EVAL_BASE=$base bash "$TASKS_DIR/$task/before.sh") </dev/null >"$case_dir/before.log" 2>&1 && rclean=true || true
		fi
		check_ok=0
		EVAL_BASE=$base run_check "$task" "$work" "$ans_f" "$case_dir/check.txt" 1 && check_ok=1 || true
		rounds_f="$case_dir/rounds.jsonl"
		jq -cn --arg h "$harness" --arg ans "$ans_txt" --arg model "$model" --argjson is_err "$is_err" --argjson rc "$rc_val" '
			if $h == "pi" then
				[
					{type:"agent_start"},
					{type:"message_end", message:({role:"assistant", content:[{type:"text", text:$ans}], stopReason:(if $is_err then "error" else "stop" end)} + (if $model != "" then {model:$model} else {} end) + (if $is_err then {errorMessage:"synthetic error"} else {} end))},
					{type:"agent_end", messages:[], willRetry:false}
				]
			else
				[(if $model != "" then {type:"system", subtype:"init", model:$model} else {type:"system", subtype:"init"} end),
				 {type:"assistant", parent_tool_use_id:null, message:{content:[{type:"text", text:$ans}]}},
				 {type:"result", subtype:(if $is_err then "error" else "success" end), is_error:$is_err, result:$ans, session_id:"replay", num_turns:1, modelUsage:{}, total_cost_usd:0}]
			end' >"$rounds_f"
		gates=$(group_gates "$group")
		rec_f="$case_dir/record.json"
		if [ "$harness" = pi ]; then
			jq -cs --arg run_id "$RUN_ID" --arg date "$RUN_DATE" --arg commit "$COMMIT" --arg task "$task" --arg group "$group" --arg gates "$gates" --argjson sample "$((i + 1))" --argjson pass "$check_ok" --argjson timed_out "$timed_out" --argjson nudges 0 --argjson wall 0 --argjson rcs "[$rc_val]" --arg premium "$PREMIUM" --arg harness "pi" --arg provider "" --arg thinking "" -f "$ROOT/evals/pi-record.jq" "$rounds_f" >"$rec_f"
		else
			build_claude_record "$rounds_f" "$RUN_ID" "$RUN_DATE" "$COMMIT" "$task" "$((i + 1))" "$group" "$gates" "$check_ok" "$timed_out" 0 0 "$rc_val" "$PREMIUM" "null" "" >"$rec_f"
		fi
		enrich_record_file "$rec_f" "$TASKS_DIR/$task" "$ans_f" "$rclean" "replay" || { say "✗ ${id}：评分失败"; bad=1; i=$((i + 1)); continue; }
		if err_msg=$(python3 -IB "$ROOT/evals/score.py" assert-case --record "$rec_f" --expect "$expect_json" 2>&1); then
			say "✓ ${id}（${harness}/${group} -> $(jq -r .verdict "$rec_f")）"
		else
			say "✗ ${id}：${err_msg}"; bad=1
		fi
		cat "$rec_f" >>"$records"
		case $work in "$SANDBOX"/*) rm -rf "$(dirname "$work")" ;; esac
		i=$((i + 1))
	done
	if [ -s "$records" ]; then
		report=$(render_report "$RUN_ID" "$COMMIT" 1 0 "$records" "replay")
		if [ -n "$out_dir" ]; then
			mkdir -p "$out_dir/reports"
			cat "$records" >>"$out_dir/results.jsonl"
			printf '\n%s\n' "$report" >>"$out_dir/reports/$RUN_DATE.md"
		fi
		say ""; say "$report"
	fi
	return "$bad"
}

case "${1:-}" in
list) all_tasks ;;
--selftest) shift; cmd_selftest "$@" ;;
--replay) shift; cmd_replay "$@" ;;
*) cmd_run "$@" ;;
esac
