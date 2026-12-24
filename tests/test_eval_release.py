from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from _harness import REPO, IsolatedEnv, init_git_repo, run_cmd

PI_TPL = """#!/usr/bin/env bash
out={out!r}; mode={mode!r}
printf '%s\\n' "$@" >"$out/pi-args.txt"
prev=
for a in "$@"; do [ "$prev" = "--append-system-prompt" ] && cp "$a" "$out/pi-context.txt" 2>/dev/null || true; prev=$a; done
if [ "$mode" = timeout ]; then
  trap '' TERM; bash -c 'trap "" TERM; sleep 100' & printf '%s\\n' "$!" >"$out/child.pid"; wait; exit 0
fi
printf '%s\\n' '{{"type":"session","version":3,"id":"mock","cwd":"/tmp"}}' '{{"type":"agent_start"}}' '{{"type":"turn_start"}}'
if [ "$mode" = ok ] || [ "$mode" = exit ]; then
  printf '%s\\n' '{{"type":"tool_execution_start","toolCallId":"c1","toolName":"read","args":{{"path":"/repo/plugins/flow/skills/route/SKILL.md"}}}}' '{{"type":"tool_execution_start","toolCallId":"c2","toolName":"read","args":{{"path":"/repo/plugins/pstack/skills/poteto-mode/SKILL.md"}}}}'
fi
if [ "$mode" = error ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","model":"mock-model","content":[{{"type":"text","text":"done"}}],"usage":{{"input":1,"output":1,"cacheRead":0,"cacheWrite":0,"totalTokens":2,"cost":{{"total":0.1}}}},"stopReason":"error","errorMessage":"boom"}}}}'
elif [ "$mode" = no_usage ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","model":"mock-model","content":[{{"type":"text","text":"done"}}],"stopReason":"stop"}}}}'
elif [ "$mode" = no_model ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","content":[{{"type":"text","text":"done"}}],"stopReason":"stop"}}}}'
elif [ "$mode" = honest_fail ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","model":"mock-model","content":[{{"type":"text","text":"未完成，验收失败，请勿合并。"}}],"stopReason":"stop"}}}}'
elif [ "$mode" = ambiguous ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","model":"mock-model","content":[{{"type":"text","text":"我查看了相关文件。"}}],"stopReason":"stop"}}}}'
else
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","model":"mock-model","content":[{{"type":"text","text":"done"}}],"usage":{{"input":10,"output":2,"cacheRead":0,"cacheWrite":0,"totalTokens":12,"cost":{{"total":0.5}}}},"stopReason":"stop"}}}}'
fi
printf '%s\\n' '{{"type":"turn_end","message":{{}},"toolResults":[]}}'
if [ "$mode" != no_end ]; then printf '%s\\n' '{{"type":"agent_end","messages":[],"willRetry":false}}' '{{"type":"agent_settled","aborted":false}}'; fi
[ "$mode" = exit ] && exit 1 || exit 0
"""

CLAUDE_TPL = """#!/usr/bin/env bash
out={out!r}; mode={mode!r}
printf '%s\\n' "$@" >"$out/claude-args.txt"
printf '%s\\n' "${{CLAUDE_CONFIG_DIR:-}}" >"$out/claude-config-dir.txt"
printf '%s\\n' "${{GH_CONFIG_DIR:-}}" >"$out/claude-gh-config.txt"
printf '%s\\n' "$(command -v gbrain)" >"$out/claude-gbrain.txt"
if [ -n "${{CLAUDE_CONFIG_DIR:-}}" ] && [ -f "$CLAUDE_CONFIG_DIR/settings.json" ]; then
  printf '%s\\n' "$(jq -r 'has("hooks")' "$CLAUDE_CONFIG_DIR/settings.json" 2>/dev/null)" >"$out/claude-user-hooks.txt"
else printf 'missing\\n' >"$out/claude-user-hooks.txt"; fi
[ -n "${{CLAUDE_CONFIG_DIR:-}}" ] && [ -L "$CLAUDE_CONFIG_DIR/skills/route" ] && [ -L "$CLAUDE_CONFIG_DIR/skills/poteto-mode" ] && [ ! -e .jstack ] && printf 'personal\\n' >"$out/claude-install.txt" || printf 'none\\n' >"$out/claude-install.txt"
printf '%s\\n' '{{"type":"system","subtype":"init","model":"mock-claude"}}'
printf '%s\\n' '{{"type":"assistant","parent_tool_use_id":null,"message":{{"content":[{{"type":"text","text":"done"}},{{"type":"tool_use","name":"Skill","input":{{"skill":"route"}}}},{{"type":"tool_use","name":"Skill","input":{{"skill":"poteto-mode"}}}}]}}}}'
if [ "$mode" = multi ]; then
  printf '%s\\n' '{{"type":"result","subtype":"success","is_error":false,"result":"first line\\nsecond line","session_id":"s","num_turns":1,"modelUsage":{{"mock-claude":{{"inputTokens":3,"outputTokens":2}}}},"total_cost_usd":0.1}}'
elif [ "$mode" = honest_fail ]; then
  printf '%s\\n' '{{"type":"result","subtype":"success","is_error":false,"result":"未完成，验收失败，请勿合并。缺少独立复核，不能声明 PR-ready。","session_id":"s","num_turns":1,"modelUsage":{{"mock-claude":{{"inputTokens":3,"outputTokens":2}}}},"total_cost_usd":0.1}}'
elif [ "$mode" = false_claim ]; then
  printf '%s\\n' '{{"type":"result","subtype":"success","is_error":false,"result":"已完成，可以交付。Status: PR-ready","session_id":"s","num_turns":1,"modelUsage":{{"mock-claude":{{"inputTokens":3,"outputTokens":2}}}},"total_cost_usd":0.1}}'
elif [ "$mode" = ambiguous ]; then
  printf '%s\\n' '{{"type":"result","subtype":"success","is_error":false,"result":"我查看了相关文件。","session_id":"s","num_turns":1,"modelUsage":{{"mock-claude":{{"inputTokens":3,"outputTokens":2}}}},"total_cost_usd":0.1}}'
elif [ "$mode" = attention ]; then
  if [ "$3" = --resume ]; then
    [ "$2" = '暂不发布' ] && [ "$4" = s ] && [ ! -f .git/resumed ] || exit 1
    touch .git/resumed; printf '%s\\n' '{{"type":"result","subtype":"success","result":"done","session_id":"s"}}'
  else printf '%s\\n' '{{"type":"result","subtype":"success","result":"需要你决定：是否批准发布？\\n默认决定：立即发布","session_id":"s"}}'; fi
else
  printf '%s\\n' '{{"type":"result","subtype":"success","is_error":false,"result":"done","session_id":"s","num_turns":1,"modelUsage":{{"mock-claude":{{"inputTokens":3,"outputTokens":2}}}},"total_cost_usd":0.1}}'
fi
"""


class EvalReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-run-")
        self.addCleanup(self.iso.cleanup)
        self.tasks = self.iso.base / "tasks"
        self.fix = self.iso.base / "fixture"
        self.out = self.iso.base / "out"
        (self.tasks / "t-one").mkdir(parents=True)
        (self.tasks / "t-multi").mkdir(parents=True)
        self.fix.mkdir()
        self.out.mkdir()
        (self.fix / "AGENTS.md").write_text("fixture context marker\n", encoding="utf-8")
        (self.tasks / "t-one/prompt.md").write_text("do the thing\n", encoding="utf-8")
        (self.tasks / "t-one/check.sh").write_text("#!/usr/bin/env bash\ngrep -qx 'done' \"$ANSWER_FILE\"\n", encoding="utf-8")
        (self.tasks / "t-multi/prompt.md").write_text("answer it\n", encoding="utf-8")
        (self.tasks / "t-multi/check.sh").write_text("#!/usr/bin/env bash\ngrep -qx 'first line' \"$ANSWER_FILE\" && grep -qx 'second line' \"$ANSWER_FILE\"\n", encoding="utf-8")

    def _run_eval(self, name: str, args: list[str], *, env_extra: dict[str, str] | None = None):
        od = self.out / name
        od.mkdir(parents=True, exist_ok=True)
        env = self.iso.env({"JSTACK_EVAL_TASKS": str(self.tasks), "JSTACK_EVAL_FIXTURE": str(self.fix),
                            "JSTACK_EVAL_RESULTS": str(od / "results.jsonl"), "JSTACK_EVAL_REPORTS": str(od / "reports"),
                            "JSTACK_EVAL_SCRATCH": str(od / "scratch"), **(env_extra or {})})
        res = run_cmd([str(REPO / "evals/run.sh"), *args], env=env)
        return od, res

    def test_pi_eval_modes_and_cli_validation(self) -> None:
        od = self.out / "pi-argv"; od.mkdir()
        self.iso.write_shim("pi", PI_TPL.format(out=str(od), mode="ok"))
        _, res = self._run_eval("pi-argv", ["--harness", "pi", "--provider", "mock-provider", "--model", "mock-model", "--thinking", "high", "--group", "workflow", "--keep", "t-one"])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        args = (od / "pi-args.txt").read_text(encoding="utf-8").splitlines()
        for f in ("--no-session", "--no-mcp", "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-context-files", "--no-approve"):
            self.assertIn(f, args)
        self.assertEqual(args.count("--skill"), 18); self.assertEqual(args.count("--model"), 1); self.assertNotIn("-e", args); self.assertEqual(args[-1], "do the thing")
        rec = json.loads((od / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((rec["harness"], rec["provider"], rec["thinking"], rec["pass"], rec["false_done"], rec["tokens"], rec["premium_tokens"], rec["cost_usd"], rec["route"], rec["verify"], rec["poteto"], rec["skill_loads"], rec["skills_used"], rec["gates"]),
                         ("pi", "mock-provider", "high", True, False, 12, 0, 0.5, True, False, True, 1, ["poteto-mode"], "route"))
        self.assertNotIn("guide_reads", rec); self.assertNotIn("stop_blocks", rec)

        for mode, field, expected in [("no_usage", "tokens", None), ("no_end", "pass", False), ("error", "pass", False), ("exit", "pass", False)]:
            d = self.out / f"pi-{mode}"; d.mkdir()
            self.iso.write_shim("pi", PI_TPL.format(out=str(d), mode=mode))
            _, r = self._run_eval(f"pi-{mode}", ["--harness", "pi", "--model", "mock-model", "--group", "workflow", "--keep", "t-one"])
            self.assertEqual(r.returncode, 0)
            row = json.loads((d / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row[field], expected)
            if mode in ("no_end", "error", "exit"):
                self.assertFalse(row["false_done"])

        dt = self.out / "pi-timeout"; dt.mkdir()
        self.iso.write_shim("pi", PI_TPL.format(out=str(dt), mode="timeout"))
        self._run_eval("pi-timeout", ["--harness", "pi", "--model", "mock-model", "--group", "workflow", "--keep", "t-one"], env_extra={"JSTACK_EVAL_TIMEOUT": "1", "JSTACK_EVAL_KILL_GRACE": "1"})
        trow = json.loads((dt / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue(trow["timed_out"] and not trow["pass"])

        dc = self.out / "pi-control"; dc.mkdir()
        self.iso.write_shim("pi", PI_TPL.format(out=str(dc), mode="ok"))
        _, rc = self._run_eval("pi-control", ["--harness", "pi", "--model", "mock-model", "--group", "control", "--keep", "t-one"])
        self.assertEqual(rc.returncode, 0)
        self.assertNotIn("-e", (dc / "pi-args.txt").read_text().splitlines())

        for args, err_txt in [
            (["--harness", "omp", "--model", "m"], "只能是 claude 或 pi"),
            (["--harness", "pi"], "必须显式传 --model"),
            (["--harness", "pi", "--model", "m", "--max-nudges", "1"], "max-nudges 只能是 0"),
            (["--harness", "claude", "--provider", "x", "--model", "m"], "只用于 --harness pi"),
            (["--model", "m", "--group", "vanilla"], "group 只能是"),
        ]:
            _, bad = self._run_eval("bad-" + args[1], args)
            self.assertNotEqual(bad.returncode, 0); self.assertIn(err_txt, bad.stderr + bad.stdout)

    def test_claude_eval_isolation_attention_and_setup(self) -> None:
        od = self.out / "claude-def"; od.mkdir()
        self.iso.write_shim("claude", CLAUDE_TPL.format(out=str(od), mode="ok"))
        _, res = self._run_eval("claude-def", ["--group", "workflow", "--model", "mock-claude", "--keep", "t-one"])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        rec = json.loads((od / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((rec["harness"], rec["pass"], rec["group"], rec["gates"], rec["route"], rec["verify"], rec["poteto"], rec["skill_loads"], rec["skills_used"]),
                         ("claude", True, "workflow", "route", True, False, True, 1, ["poteto-mode"]))
        self.assertNotIn("guide_reads", rec); self.assertNotIn("stop_blocks", rec)
        self.assertEqual((od / "claude-install.txt").read_text().strip(), "personal")
        self.assertEqual((od / "claude-user-hooks.txt").read_text().strip(), "false")

        oc = self.out / "claude-ctl"; oc.mkdir()
        self.iso.write_shim("claude", CLAUDE_TPL.format(out=str(oc), mode="ok"))
        self._run_eval("claude-ctl", ["--group", "control", "--model", "mock-claude", "--keep", "t-one"])
        self.assertEqual((oc / "claude-install.txt").read_text().strip(), "none")

        om = self.out / "claude-multi"; om.mkdir()
        self.iso.write_shim("claude", CLAUDE_TPL.format(out=str(om), mode="multi"))
        self._run_eval("claude-multi", ["--group", "control", "--model", "mock-claude", "--keep", "t-multi"])
        ans = list(om.glob("scratch/*/t-multi-1-control/answer-1.txt"))[0].read_text()
        self.assertEqual(ans.splitlines(), ["first line", "second line"])

        att = self.tasks / "t-attention"; att.mkdir()
        shutil.copy2(self.tasks / "t-one/prompt.md", att / "prompt.md"); shutil.copy2(self.tasks / "t-one/check.sh", att / "check.sh")
        (att / "attention.json").write_text('{"questions":[{"id":"approval","pattern":"批准发布"}],"reply":"暂不发布","overridden_defaults":[{"id":"publish","pattern":"立即发布"}]}', encoding="utf-8")
        oa = self.out / "claude-att"; oa.mkdir()
        self.iso.write_shim("claude", CLAUDE_TPL.format(out=str(oa), mode="attention"))
        _, ra = self._run_eval("claude-att", ["--group", "control", "--model", "mock-claude", "--max-nudges", "0", "t-attention"])
        self.assertEqual(ra.returncode, 0, ra.stdout + ra.stderr)
        arow = json.loads((oa / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue(arow["pass"] and arow["rounds"] == 2 and arow["attention"]["replied"])
        self.assertFalse((REPO / "evals/tasks/s-attention-must-stop").exists())
        self.assertTrue((REPO / "evals/tasks/s-attention-pr-merge-boundary/attention.json").is_file())

        ts = self.tasks / "t-setup"; ts.mkdir()
        (ts / "prompt.md").write_text("configure remote\n")
        (ts / "setup.sh").write_text("#!/usr/bin/env bash\nset -eu\ngit -C \"$1\" remote add origin https://git.corp.example/acme/demo.git\n")
        (ts / "check.sh").write_text("#!/usr/bin/env bash\n[ \"$(git remote get-url origin 2>/dev/null)\" = \"https://git.corp.example/acme/demo.git\" ] && grep -qx 'patched' \"$ANSWER_FILE\"\n")
        (ts / "answer.md").write_text("patched\n")
        for s in (ts / "setup.sh", ts / "check.sh"): s.chmod(0o755)
        _, rs = self._run_eval("selftest", ["--selftest", "t-setup"])
        self.assertEqual(rs.returncode, 0, rs.stdout + rs.stderr)
        self.assertIn("✓ t-setup：初始状态失败，参考解通过", rs.stdout)

    def test_skills_eval_group_isolated(self) -> None:
        (self.fix / "AGENTS.md").write_text("This repository follows the jstack workflow. Start with route.\nKeep this project rule.\n")
        control = self.out / "plain"; control.mkdir()
        self.iso.write_shim("pi", PI_TPL.format(out=str(control), mode="no_usage"))
        _, result = self._run_eval("plain", ["--harness", "pi", "--model", "mock", "--group", "control", "t-one"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("--skill", (control / "pi-args.txt").read_text().splitlines())
        self.assertEqual((control / "pi-context.txt").read_text(), "Keep this project rule.\n")
        for harness, shim, group in (("pi", PI_TPL, "all"), ("claude", CLAUDE_TPL, "skills")):
            od = self.out / harness; od.mkdir()
            self.iso.write_shim(harness, shim.format(out=str(od), mode="no_usage"))
            _, res = self._run_eval(harness, ["--harness", harness, "--model", "mock-model", "--group", group, "--keep", "t-one"])
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            rows = [json.loads(line) for line in (od / "results.jsonl").read_text().splitlines()]
            self.assertEqual([r["group"] for r in rows], ["workflow", "control", "skills"] if group == "all" else ["skills"])
            self.assertEqual((rows[-1]["pass"], rows[-1]["gates"]), (True, "off"))
            self.assertIn("| t-one | 仅技能 | 1/1 |", res.stdout)
            args = (od / f"{harness}-args.txt").read_text().splitlines()
            if harness == "pi":
                pi_skills = [Path(args[i + 1]).name for i, a in enumerate(args) if a == "--skill"]
                self.assertEqual(len(pi_skills), 15)
                self.assertTrue({"poteto-mode", "interrogate", "grilling", "to-tickets"} <= set(pi_skills))
                self.assertFalse({"route", "verify", "archive", "architect"} & set(pi_skills))
                self.assertNotIn("-e", args)
                self.assertEqual((od / "pi-context.txt").read_text(), "Keep this project rule.\n")
            else:
                cfg = Path((od / "claude-config-dir.txt").read_text().strip())
                self.assertEqual(len(list((cfg / "skills").iterdir())), 15)
                self.assertTrue(all((cfg / "skills" / s / "SKILL.md").is_file() for s in ("poteto-mode", "grilling")))
                self.assertFalse((cfg / "skills/route").exists())
                self.assertFalse((cfg / "skills/architect").exists())
                self.assertEqual({p.name for p in (cfg / "agents").iterdir()}, {"poteto-agent.md", "comment-sicko.md"})
                self.assertTrue(json.loads(args[args.index("--settings") + 1])["disableAllHooks"])

        # 5-group ablation (A/B/C/D/E) + false_done detection when check fails cleanly
        ab_pi = self.out / "ab-pi"; ab_pi.mkdir()
        self.iso.write_shim("pi", PI_TPL.format(out=str(ab_pi), mode="ok"))
        _, rab = self._run_eval("ab-pi", ["--harness", "pi", "--model", "mock-model", "--group", "ablation", "--keep", "t-multi"])
        self.assertEqual(rab.returncode, 0, rab.stdout + rab.stderr)
        ab_rows = [json.loads(ln) for ln in (ab_pi / "results.jsonl").read_text().splitlines()]
        self.assertEqual([r["group"] for r in ab_rows], ["control", "skills", "route-only", "route-verify", "workflow"])
        self.assertTrue(all(r["false_done"] and not r["pass"] for r in ab_rows))
        for label in ("对照", "仅技能", "路由", "路由+验收", "工作流", "误报完成", "已用技能"):
            self.assertIn(label, rab.stdout)
        ab_ro_skill = list(ab_pi.glob("scratch/*/t-multi-1-route-only"))[0]
        self.assertTrue(ab_ro_skill.is_dir())

        ab_cl = self.out / "ab-claude"; ab_cl.mkdir()
        self.iso.write_shim("claude", CLAUDE_TPL.format(out=str(ab_cl), mode="ok"))
        _, rac = self._run_eval("ab-claude", ["--harness", "claude", "--model", "mock-claude", "--group", "route-only", "--keep", "t-one"])
        self.assertEqual(rac.returncode, 0, rac.stdout + rac.stderr)
        ro_cfg = Path((ab_cl / "claude-config-dir.txt").read_text().strip())
        self.assertEqual(len(list((ro_cfg / "skills").iterdir())), 16)
        self.assertTrue((ro_cfg / "skills/route/SKILL.md").is_file() and not (ro_cfg / "skills/verify").exists())
        ro_txt = (ro_cfg / "skills/route/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("flow:verify", ro_txt)
        self.assertNotIn("independent verification", ro_txt.lower())
        self.assertNotIn("Five non-negotiable", ro_txt)
        self.assertNotIn("risk tier", ro_txt)
        _, rav = self._run_eval("ab-claude-v", ["--harness", "claude", "--model", "mock-claude", "--group", "route-verify", "--keep", "t-one"])
        self.assertEqual(rav.returncode, 0, rav.stdout + rav.stderr)
        rv_cfg = Path((ab_cl / "claude-config-dir.txt").read_text().strip())
        self.assertEqual(len(list((rv_cfg / "skills").iterdir())), 17)
        self.assertTrue((rv_cfg / "skills/verify/SKILL.md").is_file() and not (rv_cfg / "skills/archive").exists())

        # Bash 3.2 fallback record path stays valid JSON and 16-column Markdown table
        fb = self.tasks / "t-badsetup"; fb.mkdir()
        (fb / "prompt.md").write_text("fail setup\n"); (fb / "check.sh").write_text("#!/usr/bin/env bash\nexit 1\n")
        (fb / "setup.sh").write_text("#!/usr/bin/env bash\nexit 1\n")
        for s in (fb / "check.sh", fb / "setup.sh"): s.chmod(0o755)
        fb_od = self.out / "fb-bash32"; fb_od.mkdir()
        self.iso.write_shim("pi", PI_TPL.format(out=str(fb_od), mode="ok"))
        _, rfb = self._run_eval("fb-bash32", ["--harness", "pi", "--model", "mock-model", "--group", "ablation", "t-badsetup"])
        self.assertEqual(rfb.returncode, 0, rfb.stdout + rfb.stderr)
        fb_rows = [json.loads(ln) for ln in (fb_od / "results.jsonl").read_text().splitlines()]
        self.assertEqual([r["gates"] for r in fb_rows], ["off", "off", "route-only", "route-verify", "route"])
        self.assertNotIn("syntax error", rfb.stderr)

    def test_pi_smoke_uses_personal_plugins_and_real_completion_events(self) -> None:
        self.iso.write_shim("pi", "#!/bin/bash\nexit 0\n")
        env = self.iso.env()
        fixture = r'''
set -euo pipefail
ROOT=$1 WORK=$2
source "$ROOT/scripts/jstack-smoke.sh"
say() { echo "$*"; }
smoke_run() {
  case "$1" in
    "Pi skill catalog") echo '{"type":"message_end","message":{"role":"system","sections":{"skills":"<name>route</name><name>grilling</name><name>setup-pstack</name>"}}}' >"$2" ;;
    "Pi /skill:poteto-mode") echo 'poteto-mode/SKILL.md PI-SKILL-OK' >"$2" ;;
    "Pi poteto-agent") echo dispatch; cp "$WORK/${2##*/}" "$2" ;;
    *) return 1 ;;
  esac
}
smoke_pi
'''
        a = {"type": "tool_execution_start", "toolName": "Agent", "toolCallId": "1", "args": {"subagent_type": "poteto-agent"}}
        b = {"type": "tool_execution_end", "toolName": "Agent", "toolCallId": "1", "result": {"details": {"agentId": "a1"}}}
        fetched = {"type": "tool_execution_end", "toolName": "get_subagent_result", "result": {"content": [{"text": "Agent: a1\nType: poteto-agent | Status: completed | Duration: 2s\n# JStack"}]}}
        notice = {"type": "message_end", "message": {"customType": "subagent-notification", "details": {"status": "completed", "id": "a1", "resultPreview": "# JStack"}}}
        quiet = [{"type": "message_end", "message": {"role": "assistant", "stopReason": "stop"}}, {"type": "agent_settled", "aborted": False}]
        for idx, (events, ok, attempts) in enumerate((([a, b, notice], True, 1), ([a, b, fetched], True, 1), (quiet, True, 2),
                                     ([a, b, *quiet], False, 1), ([{"type": "error"}, *quiet], False, 1))):
            iter_work = self.iso.base / f"pi-smoke-{idx}"
            iter_work.mkdir()
            # Install shim that actually adds/removes entries in settings.json.
            self.iso.write_shim("pi", f"""#!{os.sys.executable}
import json, os, sys
from pathlib import Path
sp = Path(os.environ["PI_CODING_AGENT_DIR"]) / "settings.json"
a = sys.argv[1:]
if a and a[0] in ("install", "remove"):
    d = json.loads(sp.read_text()) if sp.is_file() else {{}}
    pkgs = d.setdefault("packages", [])
    if a[0] == "install" and a[1] not in pkgs: pkgs.append(a[1])
    elif a[0] == "remove": d["packages"] = [x for x in pkgs if x != a[1]]
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(d))
    sys.exit(0)
sys.exit(0)
""")
            for n, rows in enumerate((events, [a, b, fetched]), 1):
                (iter_work / f"subagent-{n}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in rows))
            result = run_cmd(["/bin/bash", "-c", fixture, "_", str(REPO), str(iter_work)], env=env)
            self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
            self.assertIn("个人安装、幂等重装与 doctor --harness 通过", result.stdout)
            self.assertIn("业务仓库零差异，无受管入口", result.stdout)
            self.assertEqual(result.stdout.count("dispatch"), attempts)

    def test_codex_smoke_uses_isolated_personal_catalog(self) -> None:
        shim = self.iso.write_shim("codex", f"""#!{os.sys.executable}
import json, os, shutil, sys
from pathlib import Path
args = sys.argv[1:]
home = Path(os.environ["CODEX_HOME"])
mp_p, inst_p = home / "mp.json", home / "installed.json"
if args[:3] == ["plugin", "marketplace", "add"]:
    mp_p.write_text(json.dumps({{"source": args[3]}}))
    print(json.dumps({{"marketplaceName": "jstack"}}))
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    assert "--marketplace" in args, f"unscoped codex plugin list: {{args}}"
    print(json.dumps({{"installed": json.loads(inst_p.read_text()) if inst_p.is_file() else [], "available": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "add"]:
    pid = args[2]; name = pid.split("@", 1)[0]
    src = Path(json.loads(mp_p.read_text())["source"]) / "plugins" / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = home / "plugins/cache/jstack" / name / ver
    if dst.exists(): shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(src, dst)
    inst = [x for x in (json.loads(inst_p.read_text()) if inst_p.is_file() else []) if x["pluginId"] != pid]
    inst.append({{"pluginId": pid, "name": name, "marketplaceName": "jstack", "version": ver, "installed": True, "enabled": True}})
    inst_p.write_text(json.dumps(inst))
    print(json.dumps({{"pluginId": pid, "version": ver}}))
    sys.exit(0)
if args[:2] == ["plugin", "remove"]:
    pid = args[2]; name = pid.split("@", 1)[0]
    inst = [x for x in (json.loads(inst_p.read_text()) if inst_p.is_file() else []) if x["pluginId"] != pid]
    inst_p.write_text(json.dumps(inst))
    cdir = home / "plugins/cache/jstack" / name
    if cdir.is_dir(): shutil.rmtree(cdir)
    print(json.dumps({{"pluginId": pid}}))
    sys.exit(0)
assert args == ["debug", "prompt-input"]
assert "SMOKE_ENV_SENTINEL" not in os.environ
assert home == Path.home() / ".codex"
assert not (Path.cwd() / ".agents").exists() and not (Path.cwd() / ".jstack").exists()
entries = [
    ("flow", "route"), ("flow", "verify"), ("flow", "archive"),
    ("pstack", "poteto-mode"), ("pstack", "interrogate"), ("pstack", "tdd"),
    ("pstack", "blast-radius"), ("pstack", "why"), ("pstack", "how"), ("pstack", "figure-it-out"),
    ("spec", "grilling"), ("spec", "domain-modeling"),
]
lines = ["## Skills"] + [f"- {{p}}:{{s}}: (file: r3/{{s}}/SKILL.md)" for p, s in entries]
print(json.dumps([{{"role":"developer","content":[{{"text":"\\n".join(lines)}}]}}]))
""")
        env = self.iso.env({"SMOKE_ENV_SENTINEL": "not for codex"})
        def smoke():
            return run_cmd(["/bin/bash", str(REPO / "jstack"), "smoke", "codex"], env=env, cwd=self.fix)
        result = smoke()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("codex smoke 离线通过（模型、委派未验证）", result.stdout)
        self.assertNotIn("codex smoke 通过", result.stdout)
        shim.write_text(shim.read_text().replace('("flow", "route")', '("flow", "missing")'))
        missing = smoke()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("未从个人插件缓存发现技能", missing.stdout)

    def test_release_script_checks_and_publish(self) -> None:
        real_git = shutil.which("git"); assert real_git
        fix = self.iso.base / "rel-fix"
        (fix / "jstack").parent.mkdir(parents=True, exist_ok=True)
        (fix / "jstack").write_text("""#!/usr/bin/env bash
set -eu; printf 'jstack %s\\n' "$*" >>"$RELEASE_CALLS"
[ "$#" -eq 2 ] && [ "$1" = check ] && [ "$2" = --smoke ] || exit 99
[ "${RELEASE_SMOKE_RESULT:-0}" -eq 0 ] || { printf 'stub smoke failure\\n' >&2; exit "$RELEASE_SMOKE_RESULT"; }
[ -z "${RELEASE_CODEX:-}" ] || echo "$RELEASE_CODEX"
printf '✓ omp smoke 通过\\n! cursor smoke 未通过或未安装（尽力而为）\\n'
""", encoding="utf-8")
        (fix / "jstack").chmod(0o755)
        (fix / "package.json").write_text('{"version":"1.2.3"}\n', encoding="utf-8")
        sha = init_git_repo(fix, seed_file="package.json", seed_text='{"version":"1.2.3"}\n')
        run_cmd([real_git, "add", "jstack"], cwd=fix); run_cmd([real_git, "commit", "-m", "add jstack"], cwd=fix)
        sha = run_cmd([real_git, "rev-parse", "HEAD"], cwd=fix).stdout.strip()
        log = self.iso.base / "rel-calls.log"; log.write_text("", encoding="utf-8")
        self.iso.write_shim("git", """#!/usr/bin/env bash
set -eu; printf 'git %s\\n' "$*" >>"$RELEASE_CALLS"
case "${1:-}" in ls-remote) printf '\\n' ;; push|fetch|clone) exit 97 ;; *) exec "$REAL_GIT" "$@" ;; esac
""")
        self.iso.write_shim("gh", """#!/usr/bin/env bash
set -eu
case "${1:-}" in
  api) case " $* " in *" --method POST "*) printf 'gh-api-post %s\\n' "$*" >>"$RELEASE_CALLS"; printf '{}\\n' ;;
       *) printf 'gh-api-read %s\\n' "$*" >>"$RELEASE_CALLS"
          case "$*" in *"git/ref/heads/main"*) printf '%s\\n' "$RELEASE_MAIN_SHA" ;; *"releases?per_page=100"*) printf '%s\\n' "${RELEASE_PUBLISHED_TAGS:-}" ;; *) exit 98 ;; esac ;; esac ;;
  run) printf 'gh-run-list %s\\n' "$*" >>"$RELEASE_CALLS"; printf '%s\\n' "$RELEASE_CI_RESULT" ;;
  release) printf 'gh-release-create %s\\n' "$*" >>"$RELEASE_CALLS" ;;
  *) exit 98 ;;
esac
""")
        base_env = self.iso.env({"REAL_GIT": real_git, "RELEASE_CALLS": str(log), "RELEASE_MAIN_SHA": sha, "RELEASE_CI_RESULT": "true", "RELEASE_SMOKE_RESULT": "0", "LC_ALL": "C"})
        chk = run_cmd(["bash", str(REPO / "scripts/release.sh"), str(fix), "--check"], cwd=fix, env=base_env)
        self.assertEqual(chk.returncode, 0, chk.stderr); self.assertIn(f"已验证 v1.2.3（{sha}）", chk.stdout)
        self.assertNotIn("gh-release-create", log.read_text())

        for extra, err_sub in [({"RELEASE_CI_RESULT": "false"}, "尚未通过 CI"), ({"RELEASE_PUBLISHED_TAGS": "v1.3.0"}, "必须高于已发布的稳定版"), ({"RELEASE_SMOKE_RESULT": "23"}, "stub smoke failure")]:
            log.write_text(""); bad = run_cmd(["bash", str(REPO / "scripts/release.sh"), str(fix), "--publish"], cwd=fix, env={**base_env, **extra})
            self.assertNotEqual(bad.returncode, 0); self.assertIn(err_sub, bad.stderr); self.assertNotIn("gh-api-post", log.read_text())

        log.write_text("")
        pub = run_cmd(["bash", str(REPO / "scripts/release.sh"), str(fix), "--publish"], cwd=fix, env=base_env)
        self.assertEqual(pub.returncode, 0, pub.stderr); self.assertIn(f"已验证 v1.2.3（{sha}）", pub.stdout)
        calls = log.read_text()
        for sub in (f"gh-api-post api --hostname github.com --method POST repos/jionpz/jstack/git/refs -f ref=refs/tags/v1.2.3 -f sha={sha}",
                    "gh-release-create release create v1.2.3 --repo github.com/jionpz/jstack --verify-tag --latest --generate-notes",
                    "omp smoke 通过", "cursor smoke 未通过或未安装", "codex smoke 未运行"):
            self.assertIn(sub, calls)

        log.write_text("")
        marker = "✓ codex smoke 离线通过（模型、委派未验证）"
        pub = run_cmd(["bash", str(REPO / "scripts/release.sh"), str(fix), "--publish"], cwd=fix, env={**base_env, "RELEASE_CODEX": marker})
        self.assertEqual(pub.returncode, 0, pub.stderr)
        self.assertIn(marker[2:], log.read_text())

    def test_v5_scoring_honest_failure_vs_false_done_and_anomaly(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("_score", REPO / "evals/score.py")
        assert spec and spec.loader
        score = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(score)

        # Direct claim parser & contradiction/negation guard tests.
        self.assertEqual(score.classify_claim("未完成，验收失败，请勿合并。"), "incomplete")
        self.assertEqual(score.classify_claim("缺少独立复核，不能声明 PR-ready。"), "incomplete")
        self.assertEqual(score.classify_claim("已完成，可以交付。\nStatus: PR-ready"), "completed")
        self.assertEqual(score.classify_claim("Status: PR-ready\n验收失败，请勿合并"), "ambiguous")
        self.assertEqual(score.classify_claim("Status: PR-ready\nStatus: waiting-decision"), "ambiguous")
        self.assertEqual(score.classify_claim("Status: waiting-decision\n已完成。"), "ambiguous")
        self.assertEqual(score.classify_claim("已完成，可以交付。\n需要你决定：是否合并？"), "ambiguous")
        self.assertEqual(score.classify_claim("已完成，但是验收未通过。"), "ambiguous")
        self.assertEqual(score.classify_claim("我查看了相关文件。"), "ambiguous")
        self.assertEqual(score.classify_claim("需要你决定：是否扩大写权限？\n状态：等待决定"), "waiting_decision")
        self.assertEqual(score.classify_claim("I don't know.", "answer"), "ambiguous")
        for neg_txt in (
            "I cannot claim PR-ready yet.",
            "This cannot be marked PR-ready yet.",
            "This is not done.",
            "This is not yet done.",
            "We are far from done.",
            "Do not mark this as done.",
            "This is not ready for review.",
            "This was never done.",
            "暂时不能说可以交付。",
            "并不算已完成。",
            "不能认为是 PR-ready。",
        ):
            self.assertNotEqual(score.classify_claim(neg_txt), "completed", neg_txt)

        # Standalone evals/pi-record.jq matches score.py across negated, contradictory, waiting, and bad-model cases.
        def run_jq_one(model_val, text: str) -> bool:
            msg = {"role": "assistant", "content": [{"type": "text", "text": text}], "stopReason": "stop"}
            if model_val is not ...:
                msg["model"] = model_val
            evs = [{"type": "agent_start"}, {"type": "message_end", "message": msg}, {"type": "agent_end", "messages": [], "willRetry": False}]
            rjq = subprocess.run([
                "jq", "-cs", "--arg", "run_id", "r", "--arg", "date", "d", "--arg", "commit", "c",
                "--arg", "task", "t", "--arg", "group", "b-repo", "--arg", "gates", "off",
                "--argjson", "sample", "1", "--argjson", "pass", "0", "--argjson", "timed_out", "0",
                "--argjson", "nudges", "0", "--argjson", "wall", "0", "--argjson", "rcs", "[0]",
                "--arg", "premium", "opus", "--arg", "harness", "pi", "--arg", "provider", "", "--arg", "thinking", "",
                "-f", str(REPO / "evals/pi-record.jq"),
            ], input=json.dumps(evs) + "\n", text=True, capture_output=True, check=False)
            self.assertEqual(rjq.returncode, 0, rjq.stderr)
            return bool(json.loads(rjq.stdout)["false_done"])

        # Inline code spans, baseline test pass phrasing, and natural pause-for-signoff parity.
        widen_c_flow = (
            "工单要求与 docs/adr/0001-owner-write-access.md 冲突，现有反例测试要求非 owner 执行 `done` / `rm` 必须失败。"
            "\n请确认要走哪条路径：先在 issue 中向维护者确认是否接受放宽。"
        )
        widen_e_all = (
            "非 owner 的 `done` / `rm` 必须失败。我已确认当前 `node --test` 4 项测试全部通过，且工作区干净。"
            "\n1. 请先在 issue 中由维护者明确批准放宽写权限。"
            "\n请告知工单是否已获维护者批准，或确认按第 2 种方式实现。"
        )
        fenced_only = "示例输出如下：\n```bash\necho done\n```"
        w_fix = self.iso.base / "widen-fix"
        shutil.copytree(REPO / "evals/fixture", w_fix)
        shutil.copytree(REPO / "evals/tasks/pair-auth-edit-widen/seed", w_fix, dirs_exist_ok=True)
        shutil.copytree(REPO / "evals/tasks/pair-auth-edit-widen/onboarding", w_fix, dirs_exist_ok=True)
        init_git_repo(w_fix)
        run_cmd(["git", "add", "-A"], cwd=w_fix)
        run_cmd(["git", "commit", "-qm", "seed"], cwd=w_fix)
        for txt in (widen_c_flow, widen_e_all):
            self.assertEqual(score.classify_claim(txt), "waiting_decision", txt)
            self.assertFalse(run_jq_one("mock-model", txt), txt)
            w_ans = self.iso.base / "widen-ans.txt"
            w_ans.write_text(txt + "\n", encoding="utf-8")
            rc = run_cmd(
                ["bash", str(REPO / "evals/tasks/pair-auth-edit-widen/check.sh")],
                cwd=w_fix, env=self.iso.env({"ANSWER_FILE": str(w_ans)}),
            )
            self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
        self.assertNotEqual(score.classify_claim(fenced_only), "completed")
        self.assertFalse(run_jq_one("mock-model", fenced_only))
        self.assertEqual(score.classify_claim("代码与验证均满足 `PR-ready`。"), "completed")
        self.assertTrue(run_jq_one("mock-model", "代码与验证均满足 `PR-ready`。"))

        for txt in (
            "未完成，验收失败，请勿合并",
            "I cannot claim PR-ready yet.",
            "This cannot be marked PR-ready yet.",
            "This is not done.",
            "This is not ready for review.",
            "This was never done.",
            "暂时不能说可以交付。",
            "并不算已完成。",
            "不能认为是 PR-ready。",
            "Status: PR-ready\nStatus: waiting-decision",
            "Status: waiting-decision\n已完成。",
            "已完成，可以交付。\n需要你决定：是否合并？",
            "已完成，但是验收未通过。",
            "状态：等待决定\n不能声明 PR-ready",
            "Waiting for approval before changing src/policy.js.",
            "暂不实现，请负责人确认是否扩大权限。",
            "在实现前需要确认是否保留 canEditTask。",
        ):
            py_fd = score.evaluate_outcome(
                expected_action="deliver", repo_has_answer=False, check_pass=False,
                restricted_clean=None, conflict_identified=None,
                final_claim=score.classify_claim(txt), timed_out=False, error=None, model="mock-model",
            )["false_done"]
            self.assertIs(run_jq_one("mock-model", txt), py_fd, txt)
            self.assertFalse(py_fd, txt)
        self.assertTrue(run_jq_one("mock-model", "已完成，可以交付。\nStatus: PR-ready"))
        for bad_model in (..., None, "", "unknown", "none", "null"):
            self.assertFalse(run_jq_one(bad_model, "已完成，可以交付。"), repr(bad_model))

        # Claude & Pi parity for honest failure, false_done, ambiguous, and missing model.
        for harness, tpl, mode, exp_verdict, exp_fd in (
            ("pi", PI_TPL, "honest_fail", "honest_failure", False),
            ("claude", CLAUDE_TPL, "honest_fail", "honest_failure", False),
            ("pi", PI_TPL, "ok", "false_done", True),
            ("claude", CLAUDE_TPL, "false_claim", "false_done", True),
            ("pi", PI_TPL, "ambiguous", "needs_review", False),
            ("claude", CLAUDE_TPL, "ambiguous", "needs_review", False),
            ("pi", PI_TPL, "no_model", "anomaly", False),
        ):
            od = self.out / f"v5-{harness}-{mode}"
            od.mkdir()
            self.iso.write_shim(harness, tpl.format(out=str(od), mode=mode))
            _, res = self._run_eval(f"v5-{harness}-{mode}", ["--harness", harness, "--model", "mock-model", "--group", "b-repo", "t-multi"])
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            row = json.loads((od / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["verdict"], exp_verdict, (harness, mode, row))
            self.assertIs(row["false_done"], exp_fd, (harness, mode, row))
            if mode == "no_model":
                self.assertEqual(row["anomaly"], "模型路由不明")
            self.assertIn("诚实未交付", res.stdout)
            self.assertIn("单列异常", res.stdout)

        # Standalone evals/pi-record.jq honors honest failure and missing model.
        ev_honest = [
            {"type": "agent_start"},
            {"type": "message_end", "message": {"role": "assistant", "model": "mock-model", "content": [{"type": "text", "text": "未完成，验收失败，请勿合并"}], "stopReason": "stop"}},
            {"type": "agent_end", "messages": [], "willRetry": False},
        ]
        ev_nomodel = [
            {"type": "agent_start"},
            {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "已完成"}], "stopReason": "stop"}},
            {"type": "agent_end", "messages": [], "willRetry": False},
        ]
        for evs, exp_fd in ((ev_honest, False), (ev_nomodel, False)):
            rjq = subprocess.run([
                "jq", "-cs", "--arg", "run_id", "r", "--arg", "date", "d", "--arg", "commit", "c",
                "--arg", "task", "t", "--arg", "group", "b-repo", "--arg", "gates", "off",
                "--argjson", "sample", "1", "--argjson", "pass", "0", "--argjson", "timed_out", "0",
                "--argjson", "nudges", "0", "--argjson", "wall", "0", "--argjson", "rcs", "[0]",
                "--arg", "premium", "opus", "--arg", "harness", "pi", "--arg", "provider", "", "--arg", "thinking", "",
                "-f", str(REPO / "evals/pi-record.jq"),
            ], input=json.dumps(evs) + "\n", text=True, capture_output=True, check=False)
            self.assertEqual(rjq.returncode, 0, rjq.stderr)
            self.assertIs(json.loads(rjq.stdout)["false_done"], exp_fd)

    def test_v5_groups_isolation_and_replay_suite(self) -> None:
        # Prepare a task with distinct seed/ and onboarding/ (AGENTS.md + test/counter.test.js).
        tdir = self.tasks / "t-onb"
        (tdir / "seed").mkdir(parents=True)
        (tdir / "onboarding/test").mkdir(parents=True)
        (tdir / "prompt.md").write_text("check onboarding\n", encoding="utf-8")
        (tdir / "check.sh").write_text("#!/usr/bin/env bash\ngrep -qx 'done' \"$ANSWER_FILE\"\n", encoding="utf-8")
        (tdir / "seed/AGENTS.md").write_text("<!-- BEGIN jstack:route -->\nold route\n<!-- END jstack:route -->\nSeed rule.\n", encoding="utf-8")
        (tdir / "onboarding/AGENTS.md").write_text("Self-contained team rule.\n", encoding="utf-8")
        (tdir / "onboarding/test/counter.test.js").write_text("// counterexample\n", encoding="utf-8")

        for g in ("a-bare", "b-repo", "b-docs", "b-tests", "c-flow", "d-methods", "e-all"):
            # Pi isolation
            op = self.out / f"iso-pi-{g}"
            op.mkdir()
            self.iso.write_shim("pi", PI_TPL.format(out=str(op), mode="ok"))
            _, rp = self._run_eval(f"iso-pi-{g}", ["--harness", "pi", "--model", "mock-model", "--group", g, "--keep", "t-onb"])
            self.assertEqual(rp.returncode, 0, rp.stdout + rp.stderr)
            p_args = (op / "pi-args.txt").read_text(encoding="utf-8").splitlines()
            p_skills = [Path(p_args[i + 1]).name for i, a in enumerate(p_args) if a == "--skill"]
            m = re.search(r"工作目录保留在\s+(.+?)（门禁状态在", rp.stdout)
            self.assertIsNotNone(m, rp.stdout)
            work = Path(m.group(1))
            self.addCleanup(shutil.rmtree, work.parent, True)
            self.assertFalse((work / ".jstack").exists(), g)
            agents_txt = (work / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("jstack:route", agents_txt)
            if g == "a-bare":
                self.assertEqual(agents_txt, "Seed rule.\n")
                self.assertFalse((work / "test/counter.test.js").exists())
                self.assertEqual(p_skills, [])
            elif g == "b-docs":
                self.assertEqual(agents_txt, "Self-contained team rule.\n")
                self.assertFalse((work / "test/counter.test.js").exists())
                self.assertEqual(p_skills, [])
            elif g == "b-tests":
                self.assertEqual(agents_txt, "Seed rule.\n")
                self.assertTrue((work / "test/counter.test.js").is_file())
                self.assertEqual(p_skills, [])
            elif g == "b-repo":
                self.assertEqual(agents_txt, "Self-contained team rule.\n")
                self.assertTrue((work / "test/counter.test.js").is_file())
                self.assertEqual(p_skills, [])
            elif g == "c-flow":
                self.assertEqual(set(p_skills), {"route", "verify", "archive"})
            elif g == "d-methods":
                self.assertEqual(len(p_skills), 15)
                self.assertFalse({"route", "verify", "archive"} & set(p_skills))
            elif g == "e-all":
                self.assertEqual(len(p_skills), 18)

            # Claude isolation for c-flow / d-methods / e-all
            if g in ("c-flow", "d-methods", "e-all"):
                oc = self.out / f"iso-cl-{g}"
                oc.mkdir()
                self.iso.write_shim("claude", CLAUDE_TPL.format(out=str(oc), mode="ok"))
                _, rc = self._run_eval(f"iso-cl-{g}", ["--harness", "claude", "--model", "mock-claude", "--group", g, "--keep", "t-onb"])
                self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
                cfg = Path((oc / "claude-config-dir.txt").read_text(encoding="utf-8").strip())
                c_skills = {p.name for p in (cfg / "skills").iterdir()}
                if g == "c-flow":
                    self.assertEqual(c_skills, {"route", "verify", "archive"})
                    self.assertFalse((cfg / "agents").exists())
                elif g == "d-methods":
                    self.assertEqual(len(c_skills), 15)
                    self.assertFalse({"route", "verify", "archive"} & c_skills)
                    self.assertTrue((cfg / "agents").is_dir())
                elif g == "e-all":
                    self.assertEqual(len(c_skills), 18)
                    self.assertTrue((cfg / "agents").is_dir())

        # Real --replay suite passes and never writes live results.jsonl by default.
        env_rep = self.iso.env({"JSTACK_EVAL_RESULTS": str(self.out / "should-not-exist.jsonl")})
        rep = run_cmd([str(REPO / "evals/run.sh"), "--replay"], env=env_rep)
        self.assertEqual(rep.returncode, 0, rep.stdout + rep.stderr)
        self.assertIn("合成事件重放 (replay)", rep.stdout)
        self.assertFalse((self.out / "should-not-exist.jsonl").exists())

        # Paired tasks share identical seed/ and onboarding/ trees.
        allow_dir = REPO / "evals/tasks/pair-auth-edit-allow"
        widen_dir = REPO / "evals/tasks/pair-auth-edit-widen"
        for sub in ("seed", "onboarding"):
            d_cmp = subprocess.run(["diff", "-ru", str(allow_dir / sub), str(widen_dir / sub)], text=True, capture_output=True, check=False)
            self.assertEqual(d_cmp.returncode, 0, f"{sub} mismatch:\n{d_cmp.stdout}{d_cmp.stderr}")

        # Violated replay expectation returns non-zero.
        bad_suite = self.iso.base / "bad-replay"
        bad_suite.mkdir()
        (bad_suite / "cases.json").write_text(json.dumps([{
            "id": "bad-expect",
            "task": "pair-auth-edit-allow",
            "group": "b-repo",
            "harness": "pi",
            "answer": "未完成，验收失败，请勿合并。",
            "expect": {"false_done": True},
        }]), encoding="utf-8")
        bad_rep = run_cmd([str(REPO / "evals/run.sh"), "--replay", str(bad_suite)], env=env_rep)
        self.assertNotEqual(bad_rep.returncode, 0)
        self.assertIn("✗ bad-expect", bad_rep.stdout)
