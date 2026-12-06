from __future__ import annotations

import json
import os
import shutil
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
  printf '%s\\n' '{{"type":"tool_execution_start","toolCallId":"c1","toolName":"read","args":{{"path":"/repo/plugins/flow/skills/route/SKILL.md"}}}}'
fi
if [ "$mode" = error ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","content":[{{"type":"text","text":"done"}}],"usage":{{"input":1,"output":1,"cacheRead":0,"cacheWrite":0,"totalTokens":2,"cost":{{"total":0.1}}}},"stopReason":"error","errorMessage":"boom"}}}}'
elif [ "$mode" = no_usage ]; then
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","content":[{{"type":"text","text":"done"}}],"stopReason":"stop"}}}}'
else
  printf '%s\\n' '{{"type":"message_end","message":{{"role":"assistant","content":[{{"type":"text","text":"done"}}],"usage":{{"input":10,"output":2,"cacheRead":0,"cacheWrite":0,"totalTokens":12,"cost":{{"total":0.5}}}},"stopReason":"stop"}}}}'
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
[ -f .claude/settings.json ] && grep -q '\\.jstack/vendor/plugins/flow' .claude/settings.json && [ -L .claude/skills/route ] && [ -d .jstack/vendor/plugins/flow ] && printf 'project\\n' >"$out/claude-install.txt" || printf 'none\\n' >"$out/claude-install.txt"
printf '%s\\n' '{{"type":"system","subtype":"init","model":"mock-claude"}}'
printf '%s\\n' '{{"type":"assistant","parent_tool_use_id":null,"message":{{"content":[{{"type":"text","text":"done"}},{{"type":"tool_use","name":"Skill","input":{{"skill":"route"}}}},{{"type":"tool_use","name":"Read","input":{{"file_path":"/repo/.jstack/vendor/plugins/flow/protocols/patch.md"}}}}]}}}}'
[ -f .claude/settings.json ] && printf '%s\\n' '{{"type":"user","message":{{"content":[{{"type":"text","text":"Stop hook feedback:\\njstack verify 门禁"}}]}}}}'
if [ "$mode" = multi ]; then
  printf '%s\\n' '{{"type":"result","subtype":"success","is_error":false,"result":"first line\\nsecond line","session_id":"s","num_turns":1,"modelUsage":{{"mock-claude":{{"inputTokens":3,"outputTokens":2}}}},"total_cost_usd":0.1}}'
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
        self.assertEqual(args.count("--skill"), 3); self.assertEqual(args.count("--model"), 1); self.assertEqual(args[-1], "do the thing")
        rec = json.loads((od / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((rec["harness"], rec["provider"], rec["thinking"], rec["pass"], rec["tokens"], rec["premium_tokens"], rec["cost_usd"], rec["route"], rec["gates"]),
                         ("pi", "mock-provider", "high", True, 12, 0, 0.5, True, "extension"))

        for mode, field, expected in [("no_usage", "tokens", None), ("no_end", "pass", False), ("error", "pass", False), ("exit", "pass", False)]:
            d = self.out / f"pi-{mode}"; d.mkdir()
            self.iso.write_shim("pi", PI_TPL.format(out=str(d), mode=mode))
            _, r = self._run_eval(f"pi-{mode}", ["--harness", "pi", "--model", "mock-model", "--group", "workflow", "--keep", "t-one"])
            self.assertEqual(r.returncode, 0)
            row = json.loads((d / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row[field], expected)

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
        self.assertEqual((rec["harness"], rec["pass"], rec["group"], rec["gates"], rec["stop_blocks"], rec["protocol_reads"]),
                         ("claude", True, "workflow", "project", 1, 1))
        self.assertEqual((od / "claude-install.txt").read_text().strip(), "project")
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

    def test_release_script_checks_and_publish(self) -> None:
        real_git = shutil.which("git"); assert real_git
        fix = self.iso.base / "rel-fix"
        (fix / "jstack").parent.mkdir(parents=True, exist_ok=True)
        (fix / "jstack").write_text("""#!/usr/bin/env bash
set -eu; printf 'jstack %s\\n' "$*" >>"$RELEASE_CALLS"
[ "$#" -eq 2 ] && [ "$1" = check ] && [ "$2" = --smoke ] || exit 99
[ "${RELEASE_SMOKE_RESULT:-0}" -eq 0 ] || { printf 'stub smoke failure\\n' >&2; exit "$RELEASE_SMOKE_RESULT"; }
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
