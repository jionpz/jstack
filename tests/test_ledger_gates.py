"""Consolidates run ledger, resume, gate matrix, runtime robustness, and contract gate / pre-push tests."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import threading
import time
import unittest

from _harness import FLOW_BUILT, FLOW_HOOKS, FLOW_ROUTE, FLOW_SRC, IsolatedEnv, JSTACK, REPO, bash_exe, init_git_repo, run_cmd

STAGE_SH = FLOW_ROUTE / "stage.sh"
STOP_SH = FLOW_HOOKS / "stop.sh"
PROMPT_SH = FLOW_HOOKS / "prompt.sh"
CONTRACT_PY = FLOW_ROUTE / "contract.py"
RECHECK_PY = FLOW_ROUTE / "recheck.py"


class LedgerAndGatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-lg-")
        self.base = self.iso.base
        self.state_dir = self.iso.state_dir
        self.state_root = self.state_dir.parent
        self.env = self.iso.env({"JSTACK_STATE_DIR": str(self.state_dir), "JSTACK_USER_CONFIG": str(self.base / "no-cfg.json")})
        if str(FLOW_ROUTE) not in sys.path:
            sys.path.insert(0, str(FLOW_ROUTE))
        import contract  # noqa: PLC0415
        self.contract = contract

    def tearDown(self) -> None:
        self.iso.cleanup()

    def _init_repo(self, name: str, *, seed_tree: bool = True, remote_url: str = "") -> Path:
        repo = self.base / name
        init_git_repo(repo)
        if seed_tree:
            for rel, content in (("src/a/one.py", "x = 1\n"), ("src/b/two.py", "y = 1\n"), ("api/spec.yaml", "v: 1\n"), ("tests/billing/test_core.py", "def test_ok(): pass\n")):
                p = repo / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(content)
            run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env)
            run_cmd(["git", "-C", str(repo), "commit", "-qm", "seed"], env=self.env)
        if remote_url:
            run_cmd(["git", "-C", str(repo), "remote", "add", "origin", remote_url], env=self.env)
        return repo

    def _run_cli(self, repo: Path, args: list[str], *, sid: str | None = "lg-sid", subagent: str | None = None, cwd: Path | None = None, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        e = {**self.env, **(extra or {})}
        if sid is not None:
            e["JSTACK_SESSION_ID"] = sid
        else:
            for k in ("JSTACK_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "PI_SESSION_ID", "CURSOR_CONVERSATION_ID", "CODEX_SESSION_ID"):
                e.pop(k, None)
        if subagent:
            e["JSTACK_SUBAGENT_ID"] = subagent
        return run_cmd([str(JSTACK), "run", *args], cwd=cwd or repo, env=e)

    def _stage(self, repo: Path, sid: str, *args: str, cwd: Path | None = None, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        e = {**self.env, "CLAUDE_CODE_SESSION_ID": sid, **(extra or {})}
        return run_cmd([bash_exe(), str(STAGE_SH), *args], cwd=cwd or repo, env=e)

    def _stop(self, repo: Path, sid: str, payload: dict[str, object], *, cwd: Path | None = None, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        e = {**self.env, "CLAUDE_CODE_SESSION_ID": sid, **(extra or {})}
        body = {"session_id": sid, "hook_event_name": "Stop", "stop_hook_active": False, **payload}
        return run_cmd([bash_exe(), str(STOP_SH)], cwd=cwd or repo, env=e, input=json.dumps(body))

    def test_ledger_lifecycle_subagent_concurrency_and_cleanup(self) -> None:
        self.assertLessEqual(len((FLOW_SRC / "skills/route/stage.sh").read_text().splitlines()), 60)
        self.assertIn("status [--json]", run_cmd([bash_exe(), str(STAGE_SH), "--help"], env=self.env).stdout)

        repo = self._init_repo("ledger")
        self.assertEqual(self._run_cli(repo, ["start", "--size", "M", "execute,verify,review,land"]).returncode, 0)
        (repo / "src/a/one.py").write_text("x = 2\n")
        st = json.loads(self._run_cli(repo, ["status", "--json"]).stdout)
        run_id = st["run_id"]
        self.assertTrue(st["active"] and not st["ok"])

        self._run_cli(repo, ["enter", "verify"]); self._run_cli(repo, ["evidence", "cmd -> ok\x01\x0b\x1f \"q\" \\s"])
        self._run_cli(repo, ["enter", "review"]); self._run_cli(repo, ["finding", "R1", "doc"]); self._run_cli(repo, ["resolution", "R1", "dismissed", "internal"])
        self._run_cli(repo, ["review", "complete", "clean"]); self._run_cli(repo, ["decision", "flat -> simple"])
        self._run_cli(repo, ["ask", "Keep timeout?"])
        self.assertIn("当前阶段 review", run_cmd([bash_exe(), str(PROMPT_SH)], cwd=repo, env={**self.env, "JSTACK_SESSION_ID": "lg-sid", "CLAUDE_PLUGIN_ROOT": str(FLOW_BUILT)}, input='{"session_id":"lg-sid","hook_event_name":"UserPromptSubmit","prompt":"yes"}').stdout)
        self._run_cli(repo, ["enter", "land"])
        run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(repo), "commit", "-qm", "u"], env=self.env)
        sha = run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], env=self.env).stdout.strip()
        self._run_cli(repo, ["land", "commit", sha])
        self.assertEqual(self._run_cli(repo, ["gate", "--json"]).returncode, 0)
        rpt = self.base / "a7-report.md"; rpt.write_text("## 目标\n测\x01\x0b\x1f试\n\n## 状态\ndone\n\n## 改动\na\n\n## 需要你处理\n无\n")
        self.assertEqual(self._stage(repo, "lg-sid", "end", "--report-file", str(rpt)).returncode, 0)
        self.assertFalse((self.state_root / f"runs/events/{run_id}.jsonl").exists())
        self.assertTrue((self.state_root / f"runs/done/{run_id}.jsonl").is_file())
        ev_names = [json.loads(l)["event"] for l in self._run_cli(repo, ["events", "--run", run_id], sid=None).stdout.splitlines() if l.strip()]
        self.assertEqual(ev_names, ["start", "enter", "evidence", "enter", "finding", "resolution", "review_complete", "decision", "ask", "clear_ask", "enter", "commit", "end"])
        rec = json.loads((self.state_root / "runs.jsonl").read_text().splitlines()[-1])
        self.assertIn("\x01\x0b\x1f", rec["report"])
        self.assertIn("lg-sid", run_cmd([str(JSTACK), "runs"], env=self.env).stdout)

        # Subagent targeting + concurrent appends + stale/orphan cleanup
        r_con = self._init_repo("conc")
        self._run_cli(r_con, ["start", "execute,verify"], sid="c-sid"); self._run_cli(r_con, ["enter", "verify"], sid="c-sid")
        rid2 = json.loads(self._run_cli(r_con, ["status", "--json"], sid="c-sid").stdout)["run_id"]
        self.assertNotEqual(self._run_cli(r_con, ["evidence", "x -> y"], sid="c-sid", subagent="w1").returncode, 0)
        self.assertNotEqual(self._run_cli(r_con, ["--run", rid2, "enter", "execute"], sid=None, subagent="w1").returncode, 0)
        errs: list[str] = []
        def worker(i: int) -> None:
            r = self._run_cli(r_con, ["--run", rid2, "evidence", f"worker-{i}\x07\x1b[31m -> ok"], sid=None, subagent=f"sub-{i}")
            if r.returncode != 0: errs.append(r.stderr)
        ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in ts: t.start()
        for t in ts: t.join()
        self.assertEqual(errs, [])
        self.assertEqual(len([1 for l in (self.state_root / f"runs/events/{rid2}.jsonl").read_text().splitlines() if json.loads(l)["event"] == "evidence"]), 8)
        self.assertEqual(self._run_cli(r_con, ["end"], sid="c-sid").returncode, 0)

        self._run_cli(r_con, ["start", "execute,verify"], sid="old-1")
        orid = json.loads(self._run_cli(r_con, ["status", "--json"], sid="old-1").stdout)["run_id"]
        old_ts = time.time() - 8 * 86400
        for p in (self.state_dir / "old-1", self.state_root / f"runs/events/{orid}.jsonl"): os.utime(p, (old_ts, old_ts))
        orph = self.state_root / "runs/events/orphan.jsonl"; orph.write_text('{"event":"start"}\n')
        res_f = self._run_cli(r_con, ["start", "execute,verify"], sid="new-1")
        self.assertIn("已清理 1 条过期或孤儿运行记录", res_f.stdout)
        self.assertFalse((self.state_dir / "old-1").exists()); self.assertFalse(orph.exists())

    def test_resume_discovery_takeover_and_revalidation(self) -> None:
        def setup_remote_repo(name: str) -> Path:
            r = self._init_repo(name, seed_tree=False, remote_url=f"https://github.com/example/{name}.git")
            bare = self.base / f"{name}.remote.git"
            run_cmd(["git", "clone", "-q", "--bare", str(r), str(bare)], env=self.env)
            head = run_cmd(["git", "-C", str(r), "rev-parse", "HEAD"], env=self.env).stdout.strip()
            for n in (1, 2): run_cmd(["git", "-C", str(bare), "update-ref", f"refs/pull/{n}/head", head], env=self.env)
            run_cmd(["git", "-C", str(r), "config", f"url.file://{bare}.insteadOf", f"https://github.com/example/{name}.git"], env=self.env)
            return r

        repo, other = setup_remote_repo("res-repo"), setup_remote_repo("res-other")
        for args in (("start", "--size", "L", "--ticket", "#1", "clarify,plan,execute,verify,review,land,archive"), ("enter", "plan"), ("enter", "execute"), ("evidence", "e1 -> ok"), ("enter", "verify"), ("evidence", "v1 -> ok"), ("enter", "review"), ("review", "complete", "c1"), ("enter", "land"), ("land", "commit", run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], env=self.env).stdout.strip()), ("land", "pr", "https://github.com/example/res-repo/pull/1"), ("enter", "execute", "--ticket", "#2"), ("evidence", "e2 -> ok"), ("enter", "verify"), ("evidence", "v2 -> ok")):
            self.assertEqual(self._stage(repo, "old-w", *args).returncode, 0)
        run_id = json.loads((self.state_dir / "old-w").read_text())["run_id"]
        (repo / "README.md").write_text("changed\n")
        clone_r = self.base / "res-clone"; run_cmd(["git", "clone", "-q", str(repo), str(clone_r)], env=self.env)
        run_cmd(["git", "-C", str(clone_r), "remote", "set-url", "origin", "https://github.com/example/res-repo.git"], env=self.env)

        disc = json.loads(self._stage(repo, "new-w", "resume", "--ticket", "#2").stdout.splitlines()[0])
        self.assertEqual((disc["run_id"], disc["current_ticket"], disc["tickets"]), (run_id, "#2", ["#1", "#2"]))
        self.assertEqual(self._stage(repo, "new-w", "resume", "--repo", str(repo), "--ticket", "#1", cwd=self.base).stdout.splitlines()[0].find(run_id) >= 0, True)
        self.assertEqual(self._stage(other, "other-w", "resume", "--ticket", "#2").stdout.strip(), "")
        for bad_call in (
            self._stage(repo, "bad-t", "resume", run_id, "--from-session", "old-w", "--ticket", "#1"),
            self._stage(clone_r, "bad-wt", "resume", run_id, "--from-session", "old-w", "--ticket", "#2"),
            self._stage(repo, "sub-w", "resume", run_id, "--from-session", "old-w", "--ticket", "#2", extra={"JSTACK_SUBAGENT_ID": "child"}),
        ):
            self.assertNotEqual(bad_call.returncode, 0)
        self.assertTrue((self.state_dir / "old-w").is_file())

        results: list[int] = []
        def race(name: str) -> None:
            results.append(self._stage(repo, name, "resume", run_id, "--from-session", "old-w", "--ticket", "#2").returncode)
        t1, t2 = threading.Thread(target=race, args=("succ-a",)), threading.Thread(target=race, args=("succ-b",))
        t1.start(); t2.start(); t1.join(); t2.join()
        self.assertEqual(sorted(results), [0, 1])
        winner = "succ-a" if (self.state_dir / "succ-a").exists() else "succ-b"
        wdata = json.loads((self.state_dir / winner).read_text())
        self.assertEqual(wdata["run_id"], run_id); self.assertFalse((self.state_dir / "old-w").exists())
        self.assertIn("verify 缺少本阶段", self._stop(repo, winner, {}).stdout)
        self._stage(repo, winner, "evidence", "fresh -> ok")
        self.assertNotIn("verify 缺少本阶段", self._stop(repo, winner, {}).stdout)

        # Handoff from land + resumed run with failed receipt requires revalidation
        self._stage(repo, winner, "enter", "review"); self._stage(repo, winner, "review", "complete", "c2")
        self._stage(repo, winner, "enter", "land"); self._stage(repo, winner, "land", "commit", run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], env=self.env).stdout.strip())
        self._stage(repo, winner, "land", "pr", "https://github.com/example/res-repo/pull/2")
        self.assertEqual(self._stage(repo, "after-l", "resume", run_id, "--from-session", winner, "--ticket", "#2").returncode, 0)
        prs = [pr for p in json.loads((self.state_dir / "after-l").read_text())["prior"] for pr in p.get("land", {}).get("prs", [])]
        self.assertTrue({"https://github.com/example/res-repo/pull/1", "https://github.com/example/res-repo/pull/2"} <= set(prs))

        vr = setup_remote_repo("ver-res"); (vr / ".jstack").mkdir(exist_ok=True); (vr / ".jstack/config.json").write_text('{"verify":{"command":"exit 23"}}\n')
        self._stage(vr, "bv", "start", "--size", "S", "--ticket", "#57", "execute,verify"); self._stage(vr, "bv", "enter", "verify")
        self.assertNotEqual(self._stage(vr, "bv", "verify").returncode, 0)
        (vr / ".jstack/config.json").unlink()
        vrid = json.loads((self.state_dir / "bv").read_text())["run_id"]
        self.assertEqual(self._stage(vr, "av", "resume", vrid, "--from-session", "bv", "--ticket", "#57").returncode, 0)
        self._stage(vr, "av", "evidence", "f -> pass"); self.assertNotEqual(self._stage(vr, "av", "end").returncode, 0)
        (vr / ".jstack/config.json").write_text('{"verify":{"command":"exit 0"}}\n'); self.assertEqual(self._stage(vr, "av", "end").returncode, 0)

    def test_gate_matrix_verify_cmd_recheck_and_land_refs(self) -> None:
        # Table-driven obligations: rollback, skip execute, recheck-size (+ unmerged conflict), edit invalidation, ask, remotes, 1 python process
        r = self._init_repo("gm")
        self._stage(r, "s1", "start", "clarify,execute,verify,review,land"); self._stage(r, "s1", "enter", "execute")
        (r / "src/a/one.py").write_text("x = 2\n"); self._stage(r, "s1", "enter", "clarify")
        gm = json.loads(self._stage(r, "s1", "gate", "--json").stdout); self.assertTrue(gm["changed"] and not gm["ok"])
        self.assertTrue(all(x in "\n".join(gm["missing"]) for x in ("verify", "review", "land")))

        r2 = self._init_repo("recheck"); (r2 / "src/b/two.py").write_text("pre\n")
        self._stage(r2, "s2", "start", "execute,verify,land", "--recheck-size")
        (r2 / "src/a/one.py").write_text("c1\n"); self._stage(r2, "s2", "enter", "verify")
        self.assertEqual(json.loads((self.state_dir / "s2").read_text())["path"], ["execute", "verify", "land"])
        (r2 / "api/spec.yaml").write_text("c2\n"); run_cmd(["git", "-C", str(r2), "add", "api/spec.yaml"], env=self.env)
        (r2 / "api/spec.yaml").write_text("v: 1\n")  # staged-only api change must still insert review!
        self.assertNotEqual(self._stage(r2, "s2", "enter", "land").returncode, 0)
        self.assertEqual(json.loads((self.state_dir / "s2").read_text())["path"], ["execute", "verify", "review", "land"])
        self._stage(r2, "s2", "enter", "review"); self._stage(r2, "s2", "review", "finding", "F1", "bug"); self._stage(r2, "s2", "review", "complete", "found")
        self.assertIn("F1", "\n".join(json.loads(self._stage(r2, "s2", "gate", "--json").stdout)["missing"]))
        self._stage(r2, "s2", "review", "resolution", "F1", "fixed", "ok")
        self._stage(r2, "s2", "enter", "verify"); self._stage(r2, "s2", "evidence", "test -> pass")
        (r2 / "src/a/one.py").write_text("c3\n")
        miss = "\n".join(json.loads(self._stage(r2, "s2", "gate", "--json").stdout)["missing"])
        self.assertIn("verify 证据已过期", miss); self.assertIn("review 结论已过期", miss)

        # Unmerged conflict index in recheck.py
        conf = self._init_repo("conflict"); run_cmd(["git", "-C", str(conf), "checkout", "-qb", "side"], env=self.env)
        (conf / "README.md").write_text("side\n"); run_cmd(["git", "-C", str(conf), "commit", "-am", "side"], env=self.env)
        run_cmd(["git", "-C", str(conf), "checkout", "-q", "main"], env=self.env); (conf / "README.md").write_text("main\n")
        run_cmd(["git", "-C", str(conf), "commit", "-am", "main"], env=self.env); run_cmd(["git", "-C", str(conf), "merge", "side"], env=self.env)
        bl = json.loads(run_cmd([sys.executable, "-IB", str(RECHECK_PY), "capture", str(conf)], env=self.env).stdout)
        self.assertEqual(bl["staged"]["README.md"][0], "unmerged")

        # Assume-unchanged + skip-worktree + sparse-checkout + uppercase SHA + FIFO
        au = self._init_repo("assume"); (au / ".jstack").mkdir(); (au / ".jstack/config.json").write_text('{"verify":{"command":"grep -qx pass README.md"}}\n')
        (au / "README.md").write_text("pass\n"); run_cmd(["git", "-C", str(au), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(au), "commit", "-qm", "c"], env=self.env)
        self._stage(au, "au1", "start", "execute,verify"); self._stage(au, "au1", "enter", "verify")
        self.assertEqual(self._stop(au, "au1", {}).stdout, "")
        run_cmd(["git", "-C", str(au), "update-index", "--assume-unchanged", "--skip-worktree", "README.md"], env=self.env)
        (au / "README.md").write_text("fail\n")
        self.assertEqual(json.loads(self._stop(au, "au1", {}).stdout)["decision"], "block")
        run_cmd(["git", "-C", str(au), "update-index", "--no-assume-unchanged", "--no-skip-worktree", "README.md"], env=self.env)
        (au / "README.md").write_text("pass\n")
        head_up = run_cmd(["git", "-C", str(au), "rev-parse", "HEAD"], env=self.env).stdout.strip().upper()
        self._stage(au, "au2", "start", "execute,land"); self._stage(au, "au2", "enter", "land")
        self.assertEqual(self._stage(au, "au2", "land", "commit", head_up).returncode, 0)
        self.assertNotEqual(self._stage(au, "au2", "land", "commit", "deadbeef").returncode, 0)

        # verify.command FIFO + subrepo skip + GitHub Enterprise / GitLab nested remotes + single Python process per call
        os.mkfifo(au / "pipe.fifo"); sub_r = self._init_repo("assume/subrepo"); (sub_r / "x.txt").write_text("1\n")
        self.assertIn("跳过非常规未跟踪路径 subrepo/", run_cmd([sys.executable, "-IB", str(CONTRACT_PY), "tree", str(au)], env=self.env).stderr)

        outside = self.base / "outside"; outside.mkdir()
        for label, r_url, p_url, p_ref in (
            ("ghe", "https://git.corp.example/team/app.git", "https://git.corp.example/team/app/pull/12", "refs/pull/12/head"),
            ("gl", "https://gitlab.example.com/group/sub/repo.git", "https://gitlab.example.com/group/sub/repo/-/merge_requests/42", "refs/merge-requests/42/head"),
        ):
            bare = self.base / f"{label}.git"; run_cmd(["git", "init", "--bare", "-q", str(bare)], env=self.env)
            rr = self._init_repo(label, remote_url=r_url)
            run_cmd(["git", "-C", str(rr), "config", f"url.file://{bare}.insteadOf", r_url], env=self.env)
            self._stage(rr, f"s-{label}", "start", "--repo", str(rr), "execute,verify,land", cwd=outside)
            (rr / "src/a/one.py").write_text("x = 8\n"); run_cmd(["git", "-C", str(rr), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(rr), "commit", "-qm", "c"], env=self.env)
            run_cmd(["git", "-C", str(rr), "push", "-q", "origin", f"HEAD:{p_ref}"], env=self.env)
            hd = run_cmd(["git", "-C", str(rr), "rev-parse", "HEAD"], env=self.env).stdout.strip()
            self._stage(rr, f"s-{label}", "enter", "verify", cwd=outside); self._stage(rr, f"s-{label}", "evidence", "ok -> pass", cwd=outside)
            self._stage(rr, f"s-{label}", "enter", "land", cwd=outside); self._stage(rr, f"s-{label}", "land", "commit", hd, cwd=outside)
            self.assertIn("PR URL", self._stop(rr, f"s-{label}", {}, cwd=outside).stdout)
            self.assertEqual(self._stage(rr, f"s-{label}", "land", "pr", p_url, cwd=outside).returncode, 0)
            self.assertEqual(self._stop(rr, f"s-{label}", {}, cwd=outside).stdout.strip(), "")

        # Single Python process per stop.sh / gate call
        ctr = self.base / "py.calls"; sdir = self.base / "pyshim"; sdir.mkdir()
        (sdir / "python3").write_text(f"#!/bin/sh\necho 1 >> {str(ctr)!r}\nexec {sys.executable!r} \"$@\"\n")
        (sdir / "python3").chmod(0o755)
        pe = {"PATH": f"{sdir}:{os.environ.get('PATH', '')}"}
        self.assertEqual(json.loads(self._stop(r, "s1", {}, extra=pe).stdout)["decision"], "block")
        self.assertEqual(len(ctr.read_text().splitlines()), 1)
        ctr.unlink()
        self._stage(r, "s1", "gate", "--json", extra=pe)
        self.assertEqual(len(ctr.read_text().splitlines()), 1)

    def test_extensions_and_codex_hook_discovery(self) -> None:
        node = shutil.which("node"); self.assertIsNotNone(node)
        ff = self.base / "fake-flow"; hd = ff / "hooks"; hd.mkdir(parents=True); plog = self.base / "hlog.jsonl"
        (hd / "prompt.sh").write_text(f'#!/usr/bin/env bash\nin=$(cat)\nif [ "${{FAKE_SLEEP:-0}}" -eq 1 ]; then sleep 1; exit 0; fi\nprintf "%s\\n" "$in" >> {str(plog)!r}\n')
        (hd / "stop.sh").write_text(f'#!/usr/bin/env bash\nin=$(cat); printf "%s\\n" "$in" >> {str(plog)!r}\nprintf "{{\\"decision\\":\\"block\\",\\"reason\\":\\"v\\"}}\\n"\n')
        (hd / "prompt.sh").chmod(0o755); (hd / "stop.sh").chmod(0o755)
        drv = self.base / "ext.mjs"
        drv.write_text(f"""import assert from "node:assert/strict"; import fs from "node:fs";
import {{ runHook }} from {str((FLOW_SRC / "extensions/common.ts").resolve().as_uri())!r};
import piExt from {str((FLOW_SRC / "extensions/pi.ts").resolve().as_uri())!r};
import ompExt from {str((FLOW_SRC / "extensions/omp.ts").resolve().as_uri())!r};
process.env.FAKE_SLEEP = "1"; let ticks = 0; const t = setInterval(() => ticks++, 30);
const td = await runHook({str(ff)!r}, "prompt", {{}}, 200); clearInterval(t);
assert.equal(td.error, "timeout"); assert.ok(ticks >= 2); delete process.env.FAKE_SLEEP;
const mk = e => {{ const m = new Map(); e({{ on(k, f) {{ m.set(k, f); }} }}); return m; }};
const ph = mk(piExt), pc = {{ cwd: "/tmp/pc", sessionManager: {{ getSessionId: () => "ps", getHeader: () => ({{}}) }} }};
await ph.get("before_agent_start")({{ messageType: "user", prompt: "hi", cwd: "/tmp/pe" }}, pc);
assert.equal((await ph.get("agent_before_settle")({{ outcome: "completed" }}, pc))?.continue, true);
assert.equal((await ph.get("agent_before_settle")({{ outcome: "completed" }}, pc))?.continue, true);
await ph.get("before_agent_start")({{ messageType: "user", isContinuation: true, prompt: "c" }}, pc);
assert.equal((await ph.get("agent_before_settle")({{ outcome: "completed" }}, pc))?.continue, true);
assert.equal(await ph.get("agent_before_settle")({{ outcome: "completed" }}, pc), undefined);
await ph.get("before_agent_start")({{ messageType: "user", prompt: "next" }}, pc);
assert.equal((await ph.get("agent_before_settle")({{ outcome: "completed" }}, pc))?.continue, true);
const oh = mk(ompExt), oc = {{ cwd: "/tmp/oc", sessionManager: {{ getSessionId: () => "os", getHeader: () => ({{}}) }} }};
await oh.get("session_start")({{}}, oc); await oh.get("before_agent_start")({{ messageType: "user", prompt: "hi" }}, oc);
for (let i=0;i<3;i++) assert.equal((await oh.get("session_stop")({{}}, oc))?.decision, "block");
assert.equal(await oh.get("session_stop")({{}}, oc), undefined); await oh.get("session_end")({{}}, oc);
const rows = fs.readFileSync({str(plog)!r}, "utf8").trim().split("\\n").map(JSON.parse);
assert.equal(rows[0].cwd, "/tmp/pe"); assert.ok(rows.some(r => r.cwd === "/tmp/oc"));
""")
        res = run_cmd([node, str(drv)], env={"JSTACK_FLOW_ROOT": str(ff), "JSTACK_BASH": bash_exe()})
        self.assertEqual(res.returncode, 0, res.stderr); self.assertIn("[jstack-gates] prompt hook 超时", res.stderr)

        pcmd = json.loads((REPO / ".codex/hooks.json").read_text())["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        ng = self.base / "ng"; (ng / "sub").mkdir(parents=True); shutil.copytree(FLOW_SRC, ng / ".jstack/vendor/plugins/flow")
        self.assertIn("session=ng-1", run_cmd([bash_exe(), "-c", pcmd], env=self.env, input=json.dumps({"session_id": "ng-1", "turn_id": "t", "cwd": str(ng / "sub")})).stdout)
        co = self._init_repo("co", seed_tree=False); par = self._init_repo("par", seed_tree=False)
        shutil.copytree(FLOW_SRC, par / ".jstack/vendor/plugins/flow")
        run_cmd(["git", "-C", str(par), "add", "."], env=self.env); run_cmd(["git", "-C", str(par), "commit", "-qm", "p"], env=self.env)
        run_cmd(["git", "-C", str(par), "-c", "protocol.file.allow=always", "submodule", "add", "-q", f"file://{co}", "sub"], env=self.env)
        self.assertIn("session=sub-1", run_cmd([bash_exe(), "-c", pcmd], env=self.env, input=json.dumps({"session_id": "sub-1", "turn_id": "t", "cwd": str(par / "sub")})).stdout)

    def test_contract_lock_scope_hmac_and_pre_push(self) -> None:
        contract = self.contract
        r = self._init_repo("c-scope"); (r / ".jstack/scratch").mkdir(parents=True)
        cf = r / ".jstack/scratch/task-contract.md"
        cf.write_text('---\ncontract_version: 2\nmode: feature\nallowed_globs:\n  - "src/*.py"\n  - "src/billing/**"\n  - "tests/billing/**"\nforbidden_globs:\n  - "src/a/**"\nrequired_checks:\n  - "python3 tests/billing/test_core.py"\n---\n')
        old_s = os.environ.get("JSTACK_STATE_DIR"); os.environ["JSTACK_STATE_DIR"] = str(self.state_dir)
        try:
            lpath, ldata = contract.lock_contract(r, cf)
            self.assertFalse(str(lpath).startswith(str(r)))
            (r / "src/billing/sub").mkdir(parents=True); (r / "src/billing/sub/x.py").write_text("x=1\n"); (r / "src/top.py").write_text("t=1\n")
            contract.enforce_contract(r)
            for bad_rel, action in (("docs/a b.txt", "write"), ("src/nested/b.py", "write")):
                bp = r / bad_rel; bp.parent.mkdir(parents=True, exist_ok=True); bp.write_text("x\n")
                with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"): contract.enforce_contract(r)
                bp.unlink()
            (r / "src/a/one.py").write_text("bad\n"); run_cmd(["git", "-C", str(r), "commit", "-am", "f"], env=self.env)
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"): contract.enforce_contract(r)
            run_cmd(["git", "-C", str(r), "reset", "--hard", ldata["baseCommit"]], env=self.env)
            run_cmd(["git", "-C", str(r), "mv", "README.md", "src/billing/m.md"], env=self.env)
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"): contract.enforce_contract(r)
            run_cmd(["git", "-C", str(r), "reset", "--hard", ldata["baseCommit"]], env=self.env)
            cf.write_text('---\nallowed_globs:\n  - "**"\n---\n')
            with self.assertRaisesRegex(contract.ContractError, "CONTRACT_TAMPERED"): contract.verify_and_issue(r, ["true"])
            self._stage(r, "t-sid", "start", "execute,verify")
            self.assertIn("CONTRACT_TAMPERED", self._stage(r, "t-sid", "gate").stdout)
            self.assertIn("CONTRACT_TAMPERED", self._stop(r, "t-sid", {}).stdout)
        finally:
            if old_s is None: os.environ.pop("JSTACK_STATE_DIR", None)
            else: os.environ["JSTACK_STATE_DIR"] = old_s

        # Fail-closed parser, subagent refusal, anti-bypass verify -- true + HMAC tamper
        bm = r / "bad.md"; bm.write_text("no frontmatter\n")
        with self.assertRaises(contract.ContractError): contract.parse_contract_file(bm, r)
        um = r / "u.md"; um.write_text("---\nunknown_field: 1\n---\n")
        with self.assertRaises(contract.ContractError): contract.parse_contract_file(um, r)
        self.assertIn("子代理不能修改", run_cmd([str(JSTACK), "contract", "lock", str(um), "--repo", str(r)], env={**self.env, "JSTACK_SUBAGENT_ID": "w1"}).stderr)

        rc = self._init_repo("anti-bypass"); (rc / ".jstack").mkdir()
        (rc / ".jstack/config.json").write_text('{"verify":{"command":"python3 -c \\"import sys; sys.exit(2)\\""}}\n')
        c2 = rc / ".jstack/c.md"; c2.write_text('---\nallowed_globs:\n  - "src/**"\nrequired_checks:\n  - "true"\n---\n')
        run_cmd(["git", "-C", str(rc), "add", "."], env=self.env); run_cmd(["git", "-C", str(rc), "commit", "-qm", "c"], env=self.env)
        run_cmd([str(JSTACK), "contract", "lock", str(c2), "--repo", str(rc)], env=self.env)
        self.assertIn("退出码 2", run_cmd([str(JSTACK), "verify", "--repo", str(rc), "--", "true"], env=self.env).stderr)
        (rc / ".jstack/config.json").write_text('{"verify":{"command":"true"}}\n'); run_cmd(["git", "-C", str(rc), "commit", "-am", "u"], env=self.env)
        run_cmd([str(JSTACK), "contract", "lock", str(c2), "--repo", str(rc)], env=self.env)
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(rc)], env=self.env).returncode, 0)
        latest = contract.receipt_directory(rc, self.state_dir) / "latest.json"
        td = json.loads(latest.read_text()); td["commands"][0]["cmd"] = "forged"; latest.write_text(json.dumps(td))
        self.assertIn("HMAC", run_cmd([str(JSTACK), "check-receipt", "--repo", str(rc)], env=self.env).stderr)

        # pre-push E2E + worktrees + custom hook protection + clean --help tmpdir
        rp = self._init_repo("rpush"); rem = self.base / "orig.git"
        run_cmd(["git", "clone", "-q", "--bare", str(rp), str(rem)], env=self.env)
        run_cmd(["git", "-C", str(rp), "remote", "add", "origin", str(rem)], env=self.env)
        (rp / ".jstack").mkdir(); (rp / ".jstack/config.json").write_text('{"verify":{"command":"python3 tests/billing/test_core.py"}}\n')
        run_cmd(["git", "-C", str(rp), "add", "."], env=self.env); run_cmd(["git", "-C", str(rp), "commit", "-qm", "cfg"], env=self.env)
        run_cmd(["git", "-C", str(rp), "push", "-q", "origin", "main"], env=self.env)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(rp)], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "status", "--repo", str(rp)], env=self.env).stdout.strip(), "installed")
        run_cmd(["git", "-C", str(rp), "checkout", "-qb", "feat/ok"], env=self.env)
        (rp / "src/billing").mkdir(parents=True, exist_ok=True); (rp / "src/billing/core.py").write_text("x=2\n")
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(rp)], env=self.env).returncode, 0)
        run_cmd(["git", "-C", str(rp), "add", "src/billing/core.py"], env=self.env); run_cmd(["git", "-C", str(rp), "commit", "-qm", "c2"], env=self.env)
        self.assertEqual(run_cmd(["git", "-C", str(rp), "push", "-u", "origin", "feat/ok"], env=self.env).returncode, 0)
        (rp / "src/billing/core.py").write_text("x=3\n")
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(rp)], env=self.env).returncode, 0)
        run_cmd(["git", "-C", str(rp), "commit", "-am", "c3"], env=self.env)
        (rp / "src/billing/core.py").write_text("x=4\n")
        self.assertIn("已变动", run_cmd(["git", "-C", str(rp), "push", "origin", "feat/ok"], env=self.env).stderr)
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(rp)], env=self.env).returncode, 0)
        self.assertIn("不一致", run_cmd(["git", "-C", str(rp), "push", "origin", "feat/ok"], env=self.env).stderr)
        run_cmd(["git", "-C", str(rp), "add", "src/billing/core.py"], env=self.env); run_cmd(["git", "-C", str(rp), "commit", "-qm", "c4"], env=self.env)
        self.assertEqual(run_cmd(["git", "-C", str(rp), "push", "origin", "feat/ok"], env=self.env).returncode, 0)

        wt = self.base / "wt-p"; run_cmd(["git", "-C", str(rp), "worktree", "add", "-q", str(wt), "-b", "feat/wt"], env=self.env)
        (wt / "src/billing/core.py").write_text("x=5\n"); run_cmd(["git", "-C", str(wt), "commit", "-am", "w"], env=self.env)
        self.assertNotEqual(run_cmd(["git", "-C", str(wt), "push", "origin", "feat/wt"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(wt)], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(wt), "push", "origin", "feat/wt"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(rp)], env=self.env).returncode, 0)
        (rp / ".git/hooks/pre-push").write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n")
        self.assertIn("非 jstack 管理", run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(rp)], env=self.env).stderr)

        td_c = self.base / "tmp-clean"; td_c.mkdir()
        for sub in ("contract", "verify", "check-receipt", "pre-push"):
            self.assertEqual(run_cmd([str(JSTACK), sub, "--help"], env={**self.env, "TMPDIR": str(td_c)}).returncode, 0)
            self.assertEqual(list(td_c.iterdir()), [])

    def test_receipt_binding_recovery_isolation_and_hooks(self) -> None:
        contract = self.contract
        r = self._init_repo("rc-bind")
        rem = self.base / "rc-bind.git"; run_cmd(["git", "clone", "-q", "--bare", str(r), str(rem)], env=self.env)
        run_cmd(["git", "-C", str(r), "remote", "add", "origin", str(rem)], env=self.env)
        (r / ".jstack").mkdir(); (r / ".jstack/config.json").write_text('{"verify":{"command":"python3 -c \\"import os,sys; sys.exit(1 if os.path.exists(\'fail.flag\') else 0)\\""}}\n')
        c1, c2 = r / ".jstack/c1.md", r / ".jstack/c2.md"
        c1.write_text('---\nallowed_globs:\n  - "src/**"\n  - "fail.flag"\n---\n')
        c2.write_text('---\nallowed_globs:\n  - "src/**"\n  - "fail.flag"\n---\n')
        run_cmd(["git", "-C", str(r), "add", "."], env=self.env); run_cmd(["git", "-C", str(r), "commit", "-qm", "init"], env=self.env)
        run_cmd(["git", "-C", str(r), "push", "-q", "origin", "main"], env=self.env)

        old_s = os.environ.get("JSTACK_STATE_DIR"); os.environ["JSTACK_STATE_DIR"] = str(self.state_dir)
        try:
            # 1. Real index bytes and .git/objects set unchanged by tree() & inspect_receipt()
            idx_before = (r / ".git/index").read_bytes()
            objs_before = {p.relative_to(r / ".git/objects").as_posix() for p in (r / ".git/objects").rglob("*") if p.is_file()}
            t0 = time.monotonic(); t_sha = contract.tree(r); t_ms = (time.monotonic() - t0) * 1000
            self.assertEqual(len(t_sha), 40)
            self.assertGreaterEqual(t_ms, 0.0)
            self.assertEqual((r / ".git/index").read_bytes(), idx_before)
            self.assertEqual({p.relative_to(r / ".git/objects").as_posix() for p in (r / ".git/objects").rglob("*") if p.is_file()}, objs_before)

            # 2. Lock swap & unlock invalidate receipt
            contract.lock_contract(r, c1)
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            self.assertEqual(json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(r), "--json"], env=self.env).stdout)["reason_code"], "RECEIPT_VALID")
            contract.lock_contract(r, c2)
            self.assertEqual(json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(r), "--json"], env=self.env).stdout)["reason_code"], "RECEIPT_LOCK_MISMATCH")
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            contract.unlock_contract(r)
            self.assertEqual(json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(r), "--json"], env=self.env).stdout)["reason_code"], "RECEIPT_LOCK_MISMATCH")

            # 3. Required check change invalidates receipt; same-tree retry fail supersedes old latest.json; retry pass recovers
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            (r / ".jstack/config.json").write_text('{"verify":{"command":"python3 -c \\"import os,sys; sys.exit(1 if os.path.exists(\'fail.flag\') else 0)\\""}}\n')
            # Same command still valid; change verify command -> RECEIPT_COMMANDS_MISSING
            (r / ".jstack/config.json").write_text('{"verify":{"command":"python3 -c \\"import os,sys; sys.exit(1 if os.path.exists(\'fail.flag\') else 0)\\" # v2"}}\n')
            self.assertEqual(json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(r), "--json"], env=self.env).stdout)["reason_code"], "RECEIPT_COMMANDS_MISSING")
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            # Same-tree transient failure via --retry with a separate trigger file outside git (or toggle via env!)
            (r / ".jstack/config.json").write_text('{"verify":{"command":"python3 -c \\"import os,sys; sys.exit(1 if os.environ.get(\'FAIL_TRANSIENT\')==\'1\' else 0)\\""}}\n')
            run_cmd(["git", "-C", str(r), "commit", "-am", "transient-cmd"], env=self.env)
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            self.assertNotEqual(run_cmd([str(JSTACK), "verify", "--retry", "--repo", str(r)], env={**self.env, "FAIL_TRANSIENT": "1"}).returncode, 0)
            sup = json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(r), "--json"], env=self.env).stdout)
            self.assertEqual((sup["ok"], sup["reason_code"]), (False, "RECEIPT_SUPERSEDED_BY_FAILURE"))
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--retry", "--repo", str(r)], env=self.env).returncode, 0)
            self.assertEqual(json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(r), "--json"], env=self.env).stdout)["reason_code"], "RECEIPT_VALID")

            # 4. Mid-verify tree drift & mid-verify lock change fail without issuing receipt
            (r / ".jstack/config.json").write_text('{"verify":{"command":"python3 -c \\"open(\'src/a/drift.py\',\'w\').write(\'d=1\')\\""}}\n')
            run_cmd(["git", "-C", str(r), "commit", "-am", "drift-cmd"], env=self.env)
            drift_res = run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env)
            self.assertNotEqual(drift_res.returncode, 0); self.assertIn("变化", drift_res.stderr)
            (r / "src/a/drift.py").unlink(missing_ok=True)
            (r / ".jstack/config.json").write_text('{"verify":{"command":"true"}}\n'); run_cmd(["git", "-C", str(r), "commit", "-am", "true-cmd"], env=self.env)

            # 5. Cross-worktree copied receipt rejected & sparse checkout + untracked + verify->commit->push
            wt2 = self.base / "wt-cross"; run_cmd(["git", "-C", str(r), "worktree", "add", "-q", str(wt2), "-b", "feat/cross"], env=self.env)
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            rd1, rd2 = contract.receipt_directory(r, self.state_dir), contract.receipt_directory(wt2, self.state_dir)
            rd2.mkdir(parents=True, exist_ok=True); shutil.copy2(rd1 / "latest.json", rd2 / "latest.json")
            self.assertEqual(json.loads(run_cmd([str(JSTACK), "check-receipt", "--repo", str(wt2), "--json"], env=self.env).stdout)["reason_code"], "RECEIPT_WORKTREE_MISMATCH")

            sp = self._init_repo("sparse-r")
            run_cmd(["git", "-C", str(sp), "sparse-checkout", "init", "--cone"], env=self.env)
            run_cmd(["git", "-C", str(sp), "sparse-checkout", "set", "src/a"], env=self.env)
            (sp / "src/a/untracked.py").write_text("u = 1\n")
            st1 = contract.tree(sp)
            self.assertEqual(len(st1), 40)
            self.assertFalse((sp / "api/spec.yaml").exists())

            # 6. Pre-push: existing composable hook + custom hooksPath + global hooksPath refusal + multi-ref/tag/delete/no-op
            hp_dir = self.base / "local-hooks"; hp_dir.mkdir(); user_hook = hp_dir / "pre-push"
            user_log = self.base / "user_hook.log"
            orig_hook = f"#!/bin/sh\ncat > {str(user_log)!r}\nexit 0\n"
            user_hook.write_text(orig_hook); user_hook.chmod(0o750)
            run_cmd(["git", "-C", str(r), "config", "--local", "core.hooksPath", "../local-hooks"], env=self.env)
            self.assertEqual(run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(r)], env=self.env).returncode, 0)
            self.assertEqual(run_cmd([str(JSTACK), "pre-push", "status", "--repo", str(r)], env=self.env).stdout.strip(), "installed")
            self.assertEqual(stat.S_IMODE(user_hook.stat().st_mode), 0o755)
            # Multi-ref: one verified commit + one unverified commit -> blocked; tag/delete/no-op -> allowed
            (r / "src/a/one.py").write_text("x=9\n"); run_cmd(["git", "-C", str(r), "commit", "-am", "ok1"], env=self.env)
            ok_sha = run_cmd(["git", "-C", str(r), "rev-parse", "HEAD"], env=self.env).stdout.strip()
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            run_cmd(["git", "-C", str(r), "checkout", "-qb", "feat/multi"], env=self.env)
            (r / "src/a/one.py").write_text("x=10\n"); run_cmd(["git", "-C", str(r), "commit", "-am", "bad2"], env=self.env)
            bad_sha = run_cmd(["git", "-C", str(r), "rev-parse", "HEAD"], env=self.env).stdout.strip()
            run_cmd(["git", "-C", str(r), "checkout", "-q", "main"], env=self.env)
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            self.assertEqual(contract.inspect_receipt(r, pre_push=True, stdin_lines=[f"refs/tags/v1 {bad_sha} refs/tags/v1 {'0'*40}\n"])["reason_code"], "PRE_PUSH_NO_BRANCH_CHANGES")
            self.assertEqual(contract.inspect_receipt(r, pre_push=True, stdin_lines=[f"(delete) {'0'*40} refs/heads/old {bad_sha}\n"])["reason_code"], "PRE_PUSH_NO_BRANCH_CHANGES")
            self.assertEqual(contract.inspect_receipt(r, pre_push=True, stdin_lines=[f"refs/heads/main {bad_sha} refs/heads/main {bad_sha}\n"])["reason_code"], "PRE_PUSH_NO_BRANCH_CHANGES")
            multi = contract.inspect_receipt(r, pre_push=True, stdin_lines=[f"refs/heads/main {ok_sha} refs/heads/main {'0'*40}\n", f"refs/heads/feat/multi {bad_sha} refs/heads/feat/multi {'0'*40}\n"])
            self.assertEqual((multi["ok"], multi["reason_code"]), (False, "PUSH_TREE_MISMATCH"))
            # Real push triggers jstack check AND chains user_hook with exact stdin!
            self.assertEqual(run_cmd(["git", "-C", str(r), "push", "origin", "main"], env=self.env).returncode, 0)
            self.assertIn(ok_sha, user_log.read_text())
            # User hook non-zero exit code preserved!
            user_hook.write_text(user_hook.read_text().replace("exit 0", "exit 42"))
            (r / "src/a/one.py").write_text("x=11\n"); run_cmd(["git", "-C", str(r), "commit", "-am", "ok2"], env=self.env)
            self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(r)], env=self.env).returncode, 0)
            push_42 = run_cmd(["git", "-C", str(r), "push", "origin", "main"], env=self.env)
            self.assertNotEqual(push_42.returncode, 0)
            # Uninstall restores exact user hook without jstack markers
            user_hook.write_text(user_hook.read_text().replace("exit 42", "exit 0"))
            self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(r)], env=self.env).returncode, 0)
            self.assertEqual(user_hook.read_text(), orig_hook)
            # Global core.hooksPath refused without modifying global config
            gcfg = self.base / "global.gitconfig"; gh_dir = self.base / "global-hooks"; gh_dir.mkdir()
            g_env = {**self.env, "GIT_CONFIG_GLOBAL": str(gcfg)}
            run_cmd(["git", "config", "--global", "core.hooksPath", str(gh_dir)], env=g_env)
            r_glob = self._init_repo("r-glob")
            g_res = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(r_glob)], env=g_env)
            self.assertNotEqual(g_res.returncode, 0); self.assertIn("拒绝修改全局", g_res.stderr)
            self.assertFalse((gh_dir / "pre-push").exists())
        finally:
            if old_s is None: os.environ.pop("JSTACK_STATE_DIR", None)
            else: os.environ["JSTACK_STATE_DIR"] = old_s

    def test_readonly_status_gate_projection_and_recovery(self) -> None:
        import fcntl
        r = self._init_repo("ro-proj")
        marker = self.base / "sentinel.calls"
        fail_flag = self.base / "sentinel.fail"
        sentinel = self.base / "sentinel_verify.py"
        sentinel.write_text(
            "import os, pathlib, sys, time\n"
            "with open(sys.argv[1], 'a') as f: f.write('call\\n')\n"
            "if os.path.exists(sys.argv[2]): sys.exit(3)\n"
            "time.sleep(2.5)\n"
        )
        (r / ".jstack").mkdir()
        (r / ".jstack/config.json").write_text(json.dumps({"verify": {"command": f"{sys.executable} {sentinel} {marker} {fail_flag}"}}))
        run_cmd(["git", "-C", str(r), "add", "."], env=self.env); run_cmd(["git", "-C", str(r), "commit", "-qm", "cfg"], env=self.env)

        self.assertEqual(self._stage(r, "ro-1", "start", "--size", "S", "execute,verify").returncode, 0)
        (r / "src/a/one.py").write_text("x = 42\n")
        idx_before = (r / ".git/index").read_bytes()
        objs_before = {p.relative_to(r / ".git/objects").as_posix() for p in (r / ".git/objects").rglob("*") if p.is_file()}

        # 1. status & gate are strictly read-only, non-blocking, and never trigger sentinel
        t0 = time.monotonic()
        st_res = self._stage(r, "ro-1", "status", "--json")
        gt_res = self._stage(r, "ro-1", "gate", "--json")
        ro_ms = (time.monotonic() - t0) * 1000
        self.assertLess(ro_ms, 2000.0)
        self.assertFalse(marker.exists())
        self.assertEqual((r / ".git/index").read_bytes(), idx_before)
        self.assertEqual({p.relative_to(r / ".git/objects").as_posix() for p in (r / ".git/objects").rglob("*") if p.is_file()}, objs_before)
        st = json.loads(st_res.stdout); gt = json.loads(gt_res.stdout)
        self.assertEqual(st_res.returncode, 0); self.assertEqual(gt_res.returncode, 1)
        self.assertEqual((st["active"], st["projection_version"], st["evidence_status"], st["ci_status"]), (True, "1.0", "unverified", "unobserved"))
        self.assertIn("RECEIPT_MISSING", st["reason_codes"]); self.assertEqual(st["recovery"]["kind"], "auto_recover")
        self.assertEqual(gt["reason_codes"], st["reason_codes"])

        # 2. Active .verify.lock -> immediate running status without blocking
        rdir = self.contract.receipt_directory(r, self.state_dir); rdir.mkdir(parents=True, exist_ok=True)
        with (rdir / ".verify.lock").open("ab") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                t1 = time.monotonic()
                run_st = json.loads(self._stage(r, "ro-1", "status", "--json").stdout)
                self.assertLess((time.monotonic() - t1) * 1000, 1500.0)
                self.assertEqual((run_st["evidence_status"], run_st["recovery"]["kind"]), ("running", "external_wait"))
                self.assertIn("VERIFY_RUNNING", run_st["reason_codes"])
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
        self.assertFalse(marker.exists())

        # 3. Failure + recovery without duplicate verification on status/gate
        fail_flag.write_text("1\n")
        self.assertNotEqual(self._stage(r, "ro-1", "verify").returncode, 0)
        self.assertEqual(len(marker.read_text().splitlines()), 1)
        fst = json.loads(self._stage(r, "ro-1", "status", "--json").stdout)
        self.assertEqual((fst["evidence_status"], fst["recovery"]["kind"]), ("failed", "auto_recover"))
        self.assertIn("VERIFY_FAILED", fst["reason_codes"])
        self.assertEqual(len(marker.read_text().splitlines()), 1)
        fail_flag.unlink()
        self.assertEqual(self._stage(r, "ro-1", "verify", "--retry").returncode, 0)
        self.assertEqual(len(marker.read_text().splitlines()), 2)
        vst = json.loads(self._stage(r, "ro-1", "status", "--json").stdout)
        self.assertEqual((vst["ok"], vst["evidence_status"]), (True, "valid"))
        self.assertEqual(len(marker.read_text().splitlines()), 2)

        # 4. Multi-session & multi-worktree discovery without auto-takeover
        wt_ro = self.base / "wt-ro"; run_cmd(["git", "-C", str(r), "worktree", "add", "-q", str(wt_ro), "-b", "feat/ro"], env=self.env)
        self._stage(wt_ro, "ro-wt", "start", "--ticket", "#180", "execute,verify")
        nost = json.loads(self._stage(r, "ro-fresh", "status", "--json").stdout)
        self.assertFalse(nost["active"])
        self.assertIn("NO_ACTIVE_RUN", nost["reason_codes"]); self.assertIn("OTHER_ACTIVE_RUNS", nost["reason_codes"])
        self.assertEqual({x["session"] for x in nost["other_runs"]}, {"ro-1", "ro-wt"})
        self.assertFalse((self.state_dir / "ro-fresh").exists())

        # 5. Remote PR keeps ci_status="unobserved" (never falsely PR-ready)
        bare = self.base / "ro-rem.git"; run_cmd(["git", "clone", "-q", "--bare", str(r), str(bare)], env=self.env)
        run_cmd(["git", "-C", str(r), "remote", "add", "origin", "https://github.com/example/ro-proj.git"], env=self.env)
        run_cmd(["git", "-C", str(r), "config", f"url.file://{bare}.insteadOf", "https://github.com/example/ro-proj.git"], env=self.env)
        run_cmd(["git", "-C", str(r), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(r), "commit", "-qm", "c"], env=self.env)
        hd = run_cmd(["git", "-C", str(r), "rev-parse", "HEAD"], env=self.env).stdout.strip()
        run_cmd(["git", "-C", str(r), "push", "-q", "origin", "HEAD:refs/pull/9/head"], env=self.env)
        self.assertEqual(self._stage(r, "ro-pr", "start", "execute,verify,land").returncode, 0)
        self.assertEqual(self._stage(r, "ro-pr", "verify").returncode, 0)
        self._stage(r, "ro-pr", "enter", "land"); self._stage(r, "ro-pr", "land", "commit", hd)
        self._stage(r, "ro-pr", "land", "pr", "https://github.com/example/ro-proj/pull/9")
        prst = json.loads(self._stage(r, "ro-pr", "status", "--json").stdout)
        self.assertEqual(prst["ci_status"], "unobserved"); self.assertIn("REMOTE_CI_UNOBSERVED", prst["reason_codes"])

        # 6. Corrupted state JSON + tree hash failure + custom stages_file
        (self.state_dir / "bad-s").write_text("{corrupt\n")
        bad_st = self._stage(r, "bad-s", "status", "--json")
        self.assertEqual(bad_st.returncode, 1)
        self.assertIn("STATE_CORRUPT", json.loads(bad_st.stdout)["reason_codes"])

        r_tf = self._init_repo("tf-repo")
        self._stage(r_tf, "tf-s", "start", "execute,verify")
        shutil.rmtree(r_tf / ".git")
        tf_st = json.loads(self._stage(r_tf, "tf-s", "status", "--json").stdout)
        self.assertEqual(tf_st["evidence_status"], "unknown"); self.assertIn("TREE_HASH_FAILED", tf_st["reason_codes"])
        self.assertTrue(tf_st["tree_error"])

        r_cust = self._init_repo("cust-st"); (r_cust / ".jstack").mkdir()
        (r_cust / ".jstack/stages.md").write_text("## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | c | none | `flow:execute` |\n| verify | e | ev | `flow:verify` |\n")
        (r_cust / ".jstack/config.json").write_text('{"stages_file":".jstack/stages.md"}\n')
        self._stage(r_cust, "cs", "start", "execute,verify")
        self.assertEqual(json.loads(self._stage(r_cust, "cs", "status", "--json").stdout)["path"], ["execute", "verify"])


if __name__ == "__main__":
    unittest.main()
