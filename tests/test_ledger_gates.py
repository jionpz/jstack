"""Consolidates run ledger, resume, gate matrix, runtime robustness, and contract gate / pre-push tests."""
from __future__ import annotations
import hashlib, json, os, shutil, stat, subprocess, sys, threading, time, unittest
from pathlib import Path
from _harness import FLOW_BUILT, FLOW_HOOKS, FLOW_ROUTE, FLOW_SRC, IsolatedEnv, JSTACK, REPO, bash_exe, init_git_repo, run_cmd

STAGE_SH, PROMPT_SH = FLOW_ROUTE / "stage.sh", FLOW_HOOKS / "prompt.sh"
LEDGER_PY, COMMANDS_TXT = FLOW_ROUTE / "run_ledger.py", FLOW_ROUTE / "commands.txt"
CONTRACT_PY, RECHECK_PY = FLOW_ROUTE / "contract.py", FLOW_ROUTE / "recheck.py"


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

    _SEED_FILES = (("src/a/one.py", "x = 1\n"), ("src/b/two.py", "y = 1\n"), ("api/spec.yaml", "v: 1\n"), ("tests/billing/test_core.py", "def test_ok(): pass\n"))

    def _init_repo(self, name: str, *, seed_tree: bool = True, remote_url: str = "") -> Path:
        repo = self.base / name
        init_git_repo(repo, extra_files=self._SEED_FILES if seed_tree else (), remote_url=remote_url)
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
        if extra and "PATH" in extra:
            return run_cmd([bash_exe(), str(STAGE_SH), *args], cwd=cwd or repo, env=e)
        return run_cmd([sys.executable, "-sEB", str(LEDGER_PY), "--commands", str(COMMANDS_TXT), *args], cwd=cwd or repo, env=e)

    def test_repeated_verify_failures_name_the_investigate_method(self) -> None:
        repo = self._init_repo("streak", seed_tree=False)
        for built in (False, True):
            sid = f"streak-{built}"
            run = (lambda *a: run_cmd([bash_exe(), str(FLOW_BUILT / "skills/route/stage.sh"), *a], cwd=repo, env={**self.env, "CLAUDE_CODE_SESSION_ID": sid})) if built else (lambda *a: self._stage(repo, sid, *a))
            self.assertEqual(run("start", "--size", "S", "execute,verify,land,archive").returncode, 0)
            run("enter", "verify")
            first = run("verify", "--", "false")
            self.assertNotEqual(first.returncode, 0)
            self.assertNotIn("连续失败", first.stderr + first.stdout)
            second = run("verify", "--", "false")
            out = second.stderr + second.stdout
            self.assertIn("验证已连续失败 2 次", out)
            if built: self.assertIn("playbooks/investigation.md", out)
            hint = json.loads(run("status", "--json").stdout)["recovery"]["hint"]
            self.assertIn("连续失败 2 次", hint)
            if built: self.assertIn("playbooks/investigation.md", hint)
            self.assertEqual(run("verify", "--", "true").returncode, 0)
            again = run("verify", "--", "false")
            self.assertNotIn("连续失败", again.stderr + again.stdout)
        # A replaced investigate provider replaces the named method; a missing one still escalates without a path.
        custom = repo / "stages-custom.md"
        text = (FLOW_ROUTE / "stages.md").read_text(encoding="utf-8")
        custom.write_text(text.replace("`pstack:poteto-mode/playbooks/investigation.md`", "`pstack:does-not-exist`"), encoding="utf-8")
        (repo / ".jstack").mkdir(exist_ok=True)
        (repo / ".jstack/config.json").write_text(json.dumps({"stages_file": "stages-custom.md"}), encoding="utf-8")
        self.assertEqual(self._stage(repo, "streak-custom", "start", "--size", "S", "execute,verify,land,archive").returncode, 0)
        self._stage(repo, "streak-custom", "enter", "verify")
        self._stage(repo, "streak-custom", "verify", "--", "false")
        res = self._stage(repo, "streak-custom", "verify", "--", "false")
        self.assertIn("验证已连续失败 2 次。停止同法重试，先定位根因", res.stderr + res.stdout)
        self.assertNotIn("investigation.md", res.stderr + res.stdout)
        hint = json.loads(self._stage(repo, "streak-custom", "status", "--json").stdout)["recovery"]["hint"]
        self.assertIn("先定位根因", hint); self.assertNotIn("按调查方法", hint)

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
        self.assertEqual(json.loads(self._run_cli(repo, ["status", "--json"]).stdout)["asks"], ["Keep timeout?"])
        self.assertEqual(self._run_cli(repo, ["answer", "Keep timeout?", "Keep it."]).returncode, 0)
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
        self.assertEqual(ev_names, ["start", "enter", "evidence", "enter", "finding", "resolution", "review_complete", "decision", "ask", "answer", "enter", "commit", "end"])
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

    def test_questions_follow_the_run_and_settle_one_at_a_time(self) -> None:
        repo = self._init_repo("questions")
        first, second = "Which format?", "保留旧格式？"
        for step in (["start", "--ticket", "#1", "execute,verify"], ["ask", first], ["ask", second],
                     ["enter", "execute", "--ticket", "#2"], ["enter", "verify"], ["evidence", "checked"]):
            self.assertEqual(self._run_cli(repo, step).returncode, 0)
        status = json.loads(self._run_cli(repo, ["status", "--json"]).stdout)
        self.assertEqual(status["asks"], [first, second])
        run = ["--run", status["run_id"]]
        for q, a in (("Unknown?", "yes"), (first, " ")):
            self.assertNotEqual(self._run_cli(repo, [*run, "answer", q, a], sid=None).returncode, 0)
        self.assertEqual(self._run_cli(repo, [*run, "answer", second, "不保留"], sid=None).returncode, 0)
        self.assertEqual(json.loads(self._run_cli(repo, ["status", "--json"]).stdout)["asks"], [first])
        self.assertNotEqual(self._run_cli(repo, ["end"]).returncode, 0)
        self.assertEqual(self._run_cli(repo, ["answer", first, "JSON"]).returncode, 0)
        self.assertEqual(self._run_cli(repo, ["end"]).returncode, 0)
        events = map(json.loads, self._run_cli(repo, [*run, "events"], sid=None).stdout.splitlines())
        self.assertEqual([(e["question"], e["answer"]) for e in events if e["event"] == "answer"],
                         [(second, "不保留"), (first, "JSON")])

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
        self.assertIn("verify 缺少本阶段", self._stage(repo, winner, "gate").stdout)
        self._stage(repo, winner, "evidence", "fresh -> ok")
        self.assertNotIn("verify 缺少本阶段", self._stage(repo, winner, "gate").stdout)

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
        (vr / ".jstack/config.json").write_text('{"verify":{"command":"exit 0"}}\n')
        self.assertEqual(self._stage(vr, "av", "verify").returncode, 0)
        self.assertEqual(self._stage(vr, "av", "end").returncode, 0)

    def _linked_worktree(self, repo: Path, name: str, ref: str = "HEAD") -> Path:
        dest = self.base / name
        r = run_cmd(["git", "worktree", "add", "-q", "-b", name, str(dest), ref], cwd=repo, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return dest

    def test_resume_rebind_moves_identity_but_not_gate_evidence(self) -> None:
        repo = self._init_repo("rebind-src", remote_url="https://github.com/example/rebind.git")
        cfg = repo / ".jstack/config.json"
        cfg.parent.mkdir()
        cfg.write_text(json.dumps({"verify": {"command": "pwd"}}))
        self.assertEqual(run_cmd(["git", "add", str(cfg)], cwd=repo, env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "commit", "-qm", "verify config"], cwd=repo, env=self.env).returncode, 0)

        src_sid, dst_sid, ticket = "rebind-old", "rebind-new", "#91"
        path = "execute,verify,review,land,archive"
        self.assertEqual(self._stage(repo, src_sid, "start", "--ticket", ticket, path).returncode, 0)
        self.assertEqual(self._stage(repo, src_sid, "evidence", "old execute").returncode, 0)
        (repo / "README.md").write_text("candidate\n")
        self.assertEqual(run_cmd(["git", "commit", "-qam", "candidate"], cwd=repo, env=self.env).returncode, 0)
        head = run_cmd(["git", "rev-parse", "HEAD"], cwd=repo, env=self.env).stdout.strip()
        dest = self._linked_worktree(repo, "rebind-dst")
        for args in (("enter", "verify"), ("verify",), ("evidence", "old verify -> pass"),
                     ("enter", "review"), ("review", "complete", "old review"),
                     ("enter", "land"), ("land", "commit", head),
                     ("enter", "archive"), ("evidence", "old archive")):
            r = self._stage(repo, src_sid, *args)
            self.assertEqual(r.returncode, 0, r.stderr)
        source_state = self.state_dir / src_sid
        original = source_state.read_text()
        old = json.loads(original)
        rid = old["run_id"]
        args = (rid, "--from-session", src_sid, "--ticket", ticket)
        dst_args = ("resume", "--repo", str(dest), *args, "--rebind-worktree")
        orig_receipt = self.contract.receipt_directory(repo, self.state_dir) / "latest.json"
        self.assertEqual(json.loads(orig_receipt.read_text())["treeSha"], head_tree := self.contract.tree(dest))

        discovery = self._stage(dest, dst_sid, "resume", "--ticket", ticket)
        self.assertEqual(json.loads(discovery.stdout)["run_id"], rid)
        clone = self.base / "rebind-clone"
        self.assertEqual(run_cmd(["git", "clone", "-q", str(repo), str(clone)], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "remote", "set-url", "origin", "https://github.com/example/rebind.git"], cwd=clone, env=self.env).returncode, 0)
        wrong_base = self._linked_worktree(repo, "rebind-before-base", "HEAD~2")
        for bad in (
            ("resume", *args),  # no implicit rebind, even from a linked worktree
            ("resume", *args, "--rebind-worktree"),  # an explicit destination is required
            ("resume", "--repo", str(clone), *args, "--rebind-worktree"),
            ("resume", "--repo", str(wrong_base), *args, "--rebind-worktree"),
            ("resume", "--repo", str(dest), rid, "--from-session", src_sid, "--ticket", "#other", "--rebind-worktree"),
        ):
            with self.subTest(bad=bad):
                self.assertNotEqual(self._stage(dest, dst_sid, *bad).returncode, 0)
                self.assertEqual(source_state.read_text(), original)
                self.assertFalse((self.state_dir / dst_sid).exists())

        dest_cfg = dest / ".jstack/config.json"
        unchanged = cfg.read_bytes()
        original_receipt = orig_receipt.read_bytes()
        for f in (cfg, dest_cfg): f.write_text(json.dumps({"verify": {"command": "true"}}))
        legacy = {k: v for k, v in old.items() if k not in ("verify_policy", "verify_timeout")}
        for doc, error in (
            (old, "原任务的 verify.command"),
            ({**legacy, "start_tree": "unknown"}, "无法确认原运行的 verify.command"),
            (legacy, "原任务的 verify.command"),
        ):
            snapshot = json.dumps(doc)
            source_state.write_text(snapshot)
            r = self._stage(dest, dst_sid, *dst_args)
            self.assertEqual(r.returncode, 1, r.stdout or r.stderr)
            self.assertIn(error, r.stderr)
            self.assertEqual(source_state.read_text(), snapshot)
            self.assertFalse((self.state_dir / dst_sid).exists())

        # Recover from the clean original tree while the source's current command still differs.
        dest_cfg.write_bytes(unchanged)
        r = self._stage(self.base, dst_sid, *dst_args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(source_state.exists())
        active = json.loads((self.state_dir / dst_sid).read_text())
        self.assertEqual((active["repo"], active["worktree"], active["stage"]), (str(dest), str(dest), "verify"))
        self.assertEqual((active["run_id"], active["base"], active["start_tree"]), (rid, old["base"], old["start_tree"]))
        self.assertTrue(active["verify_required"])
        self.assertFalse(active["evidence"] or active["land"]["commit"] or active["review"]["complete"])
        self.assertEqual(active["prior"][-1]["land"]["commit"], head)
        self.assertIn({"stage": "execute", "text": "old execute"}, active["prior"][-1]["evidence"])

        gate = self._stage(repo, dst_sid, "gate", "--json")
        self.assertEqual(gate.returncode, 1)
        self.assertTrue({"RECEIPT_MISSING", "REVIEW_MISSING", "LAND_COMMIT_MISSING", "ARCHIVE_EVIDENCE_MISSING"}
                        <= set(json.loads(gate.stdout)["reason_codes"]))
        self.assertEqual(self._stage(repo, dst_sid, "verify").returncode, 0)
        new_receipt = json.loads((self.contract.receipt_directory(dest, self.state_dir) / "latest.json").read_text())
        self.assertEqual((new_receipt["repoRoot"], new_receipt["treeSha"]), (str(dest), head_tree))
        self.assertEqual(new_receipt["commands"][0]["outputTail"], str(dest))
        self.assertEqual(orig_receipt.read_bytes(), original_receipt)
        for verify in (None, {"command": "true"}, {"command": "pwd", "timeout_s": 1200}):
            if verify is None: dest_cfg.unlink()
            else: dest_cfg.write_text(json.dumps({"verify": verify}))
            r = self._stage(dest, dst_sid, "verify")
            self.assertEqual(r.returncode, 1)
            self.assertIn("VERIFY_CONFIG_ERROR", r.stderr)
            r = self._stage(dest, dst_sid, "gate", "--json")
            self.assertEqual(r.returncode, 1)
            self.assertIn("VERIFY_CONFIG_ERROR", json.loads(r.stdout)["reason_codes"])
        event = json.loads(self._stage(dest, dst_sid, "events").stdout.splitlines()[-1])
        self.assertEqual((event["event"], event["from_worktree"], event["worktree"]), ("resume", str(repo), str(dest)))

    def test_resume_rebind_refuses_incomplete_command_baselines(self) -> None:
        for malformed_at_start in (False, True):
            with self.subTest(malformed_at_start=malformed_at_start):
                src = self._init_repo(f"malformed-src-{malformed_at_start}")
                dest = self._linked_worktree(src, f"malformed-dst-{malformed_at_start}")
                sid = f"malformed-{malformed_at_start}"
                cfg = src / ".jstack/config.json"
                cfg.parent.mkdir()
                if malformed_at_start: cfg.write_text('{"verify":false}')
                self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
                sf = self.state_dir / sid
                if malformed_at_start:
                    self.assertTrue(json.loads(sf.read_text())["policy_capture_failed"])
                cfg.write_text('{"verify":false}')
                self.assertEqual(self._stage(src, sid, "verify", "--", "true").returncode, 1)
                state = json.loads(sf.read_text())
                self.assertTrue(state["verify_required"])
                cfg.unlink()
                self.assertEqual(self._stage(src, sid, "verify", "--", "true").returncode, 1)
                cfg.write_text('{"verify":{"command":"true"}}')
                self.assertEqual(self._stage(src, sid, "verify").returncode, 0)
                before = sf.read_bytes()
                r = self._stage(src, sid, "resume", "--repo", str(dest), state["run_id"], "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("无法确认原", r.stderr)
                self.assertEqual(sf.read_bytes(), before)

    def test_ordinary_verification_does_not_replace_the_original_rebind_pin(self) -> None:
        src = self._init_repo("original-verify-pin")
        dest = self._linked_worktree(src, "new-verify-pin")
        cfg = src / ".jstack/config.json"
        cfg.parent.mkdir()
        cfg.write_text('{"verify":{"command":"pwd"}}')
        sid = "original-verify-pin"
        self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
        sf = self.state_dir / sid
        before = sf.read_bytes()
        replacement = '{"verify":{"command":"true"}}'
        cfg.write_text(replacement)
        r = self._stage(src, sid, "verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._stage(src, sid, "check-receipt", "--json").returncode, 0)
        dest_cfg = dest / ".jstack/config.json"
        dest_cfg.parent.mkdir()
        dest_cfg.write_text(replacement)
        r = self._stage(src, sid, "resume", "--repo", str(dest), json.loads(before)["run_id"],
                        "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("原任务的 verify.command", r.stderr)
        self.assertEqual(sf.read_bytes(), before)

    def test_verify_persists_an_obligation_even_if_contract_capture_fails(self) -> None:
        src = self._init_repo("verify-failed-contract-capture")
        sid = "verify-failed-contract-capture"
        self.assertEqual(self._stage(src, sid, "start", "execute,verify").returncode, 0)
        cfg = src / ".jstack/config.json"
        cfg.parent.mkdir()
        cfg.write_text('{"verify":{"command":"true","timeout_s":3}}')
        lp = self.contract.contract_lock_path(src, self.state_dir)
        lp.parent.mkdir()
        lp.write_text("not a lock")
        r = self._stage(src, sid, "verify")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("CONTRACT_TAMPERED", r.stderr)
        state = json.loads((self.state_dir / sid).read_text())
        self.assertTrue(state["verify_required"] and state["policy_capture_failed"])
        self.assertEqual((state["verify_policy"], state["verify_timeout"]), (hashlib.sha256(b"true").hexdigest(), 3))
        lp.unlink()
        cfg.unlink()
        self.assertEqual(self._stage(src, sid, "verify", "--", "true").returncode, 1)

    def test_verify_retries_if_config_appears_after_policy_capture(self) -> None:
        from unittest.mock import patch
        import run_ledger

        src = self._init_repo("verify-capture-race")
        sid = "verify-capture-race"
        self.assertEqual(self._stage(src, sid, "start", "execute,verify").returncode, 0)
        sf = self.state_dir / sid
        cfg = src / ".jstack/config.json"
        cfg.parent.mkdir()
        verify = self.contract.run_verify

        def add_config(*args, **kwargs):
            cfg.write_text('{"verify":{"command":"pwd"}}')
            return verify(*args, **kwargs)

        with patch.object(self.contract, "run_verify", side_effect=add_config):
            with self.assertRaisesRegex(run_ledger.LedgerError, "VERIFY_CONFIG_ERROR"):
                run_ledger._cmd_verify(["--", "true"], sf)
        self.assertFalse((self.contract.receipt_directory(src, self.state_dir) / "latest.json").exists())
        self.assertEqual(self._stage(src, sid, "verify").returncode, 0)
        self.assertEqual(json.loads(sf.read_bytes())["verify_policy"], hashlib.sha256(b"pwd").hexdigest())

    def test_resume_rebind_same_session_preserves_contract_and_scope(self) -> None:
        repo = self._init_repo("scope-src")
        dest = self._linked_worktree(repo, "scope-dst")
        sid = "scope-sid"
        policy = {"allowed_globs": ["api/**"], "forbidden_globs": ["README.md", "api/private.yaml"], "required_checks": ["pwd"]}
        for wt in (repo, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/task.json").write_text(json.dumps(policy))
        rc = self._stage(repo, sid, "start", "--ticket", "#92", "execute,verify,land", "--recheck-size")
        self.assertEqual(rc.returncode, 0, rc.stderr)
        rc = self._stage(repo, sid, "contract", "lock", ".jstack/task.json")
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertEqual(self._stage(repo, sid, "enter", "verify").returncode, 0)
        rc = self._stage(repo, sid, "verify")
        self.assertEqual(rc.returncode, 0, rc.stderr)
        orig_receipt = self.contract.receipt_directory(repo, self.state_dir) / "latest.json"
        orig_bytes = orig_receipt.read_bytes()
        src = self.state_dir / sid
        saved = src.read_text()
        before = json.loads(saved)
        args = ("resume", "--repo", str(dest), before["run_id"], "--from-session", sid, "--ticket", "#92", "--rebind-worktree")
        r = self._stage(repo, sid, *args)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(src.read_text(), saved)

        # An explicit unlock in the source does not erase the original run's policy.
        self.assertEqual(self._stage(repo, sid, "contract", "unlock").returncode, 0)
        r = self._stage(repo, sid, *args)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("原始契约基线", r.stderr)
        self.assertEqual(src.read_text(), saved)

        # The correct base with a broader contract still cannot replace the pinned policy.
        policy_file = dest / ".jstack/task.json"
        original_policy = policy_file.read_bytes()
        for field, weaker in (("allowed_globs", ["**"]), ("forbidden_globs", []), ("required_checks", [])):
            with self.subTest(field=field):
                policy_file.write_text(json.dumps({**policy, field: weaker}))
                r = self._stage(dest, sid, "contract", "lock", ".jstack/task.json", "--repo", str(dest), "--base", before["base"])
                self.assertEqual(r.returncode, 0, r.stderr)
                r = self._stage(repo, sid, *args)
                self.assertEqual(r.returncode, 1)
                self.assertIn("原始契约基线", r.stderr)
                self.assertEqual(src.read_text(), saved)
        policy_file.write_bytes(original_policy)

        # The original checkout can have drifted. The target still needs the original policy and base.
        (repo / "README.md").write_text("unrelated source change\n")
        (dest / "api/spec.yaml").write_text("v: 2\n")
        self.assertEqual(run_cmd(["git", "commit", "-qam", "task change"], cwd=dest, env=self.env).returncode, 0)
        r = self._stage(dest, sid, "contract", "lock", ".jstack/task.json", "--repo", str(dest))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self._stage(repo, sid, *args).returncode, 0)  # wrong lock base
        self.assertEqual(src.read_text(), saved)
        r = self._stage(dest, sid, "contract", "lock", ".jstack/task.json", "--repo", str(dest), "--base", before["base"])
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel, violation in (("README.md", "forbidden_globs"), ("src/a/one.py", "allowed_globs")):
            (dest / rel).write_text("out of scope\n")
            r = self._stage(repo, sid, *args)
            self.assertEqual(r.returncode, 1)
            self.assertIn("SCOPE_VIOLATION", r.stderr)
            self.assertIn(violation, r.stderr)
            self.assertEqual(src.read_text(), saved)
            self.assertEqual(run_cmd(["git", "restore", rel], cwd=dest, env=self.env).returncode, 0)

        # A committed change can violate the denylist even inside the allowlist.
        (dest / "api/private.yaml").write_text("hidden: true\n")
        for cmd in (["add", "api/private.yaml"], ["commit", "-qm", "fixture forbidden path"]):
            self.assertEqual(run_cmd(["git", *cmd], cwd=dest, env=self.env).returncode, 0)
        r = self._stage(repo, sid, *args)
        self.assertEqual(r.returncode, 1)
        self.assertIn("api/private.yaml 命中 forbidden_globs", r.stderr)
        self.assertEqual(src.read_text(), saved)
        self.assertEqual(run_cmd(["git", "revert", "--no-edit", "HEAD"], cwd=dest, env=self.env).returncode, 0)

        r = self._stage(repo, sid, *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        moved = json.loads(src.read_text())
        for field in ("base", "contract_policy"):
            self.assertEqual(moved[field], before[field])
        self.assertEqual(moved["scope_baseline"], {**before["scope_baseline"], "root": str(dest), "origin_root": str(repo)})
        self.assertFalse(moved["verify_required"])
        self.assertEqual(orig_receipt.read_bytes(), orig_bytes)
        r = self._stage(repo, sid, "gate", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("RECEIPT_MISSING", json.loads(r.stdout)["reason_codes"])
        self.assertEqual(self._stage(repo, sid, "verify").returncode, 0)  # fresh target contract-only checks
        r = self._stage(repo, sid, "check-receipt", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        receipt = json.loads(r.stdout)["receipt"]
        self.assertEqual((receipt["repoRoot"], receipt["commands"][0]["outputTail"]), (str(dest), str(dest)))
        self.assertEqual(orig_receipt.read_bytes(), orig_bytes)
        self.assertIn("范围复核追加 review", self._stage(repo, sid, "enter", "verify").stdout)
        self.assertEqual(json.loads(src.read_text())["path"], ["execute", "verify", "review", "land"])
        new_sid = "scope-new-owner"
        r = self._stage(dest, new_sid, "resume", before["run_id"], "--from-session", sid, "--ticket", "#92")
        self.assertEqual(r.returncode, 0, r.stderr)
        taken = json.loads((self.state_dir / new_sid).read_text())
        for field in ("base", "scope_baseline", "contract_policy"):
            self.assertEqual(taken[field], moved[field])
        self.assertFalse(taken["verify_required"])
        self.assertEqual(self._stage(dest, new_sid, "verify").returncode, 0)
        sid = new_sid
        self.assertEqual(self._stage(dest, sid, "contract", "unlock", "--repo", str(dest)).returncode, 0)
        r = self._stage(dest, sid, "verify")
        self.assertEqual(r.returncode, 1)
        self.assertIn("CONTRACT_TAMPERED", r.stderr)
        self.assertIn("CONTRACT_TAMPERED", json.loads(self._stage(dest, sid, "gate", "--json").stdout)["reason_codes"])

    def test_resume_rebind_requires_provenance_for_contract_only_receipt(self) -> None:
        repo = self._init_repo("receipt-src")
        dest = self._linked_worktree(repo, "receipt-dst")
        sid = "receipt-sid"
        log = self.base / "verify-provenance.log"
        command = 'pwd; printf "%s\\n" "$VERIFY_PROBE"; if [ -n "$VERIFY_LOG" ]; then printf "%s\\n" "$VERIFY_PROBE" >> "$VERIFY_LOG"; fi'
        for wt in (repo, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/task.json").write_text(json.dumps({"required_checks": [command]}))
            args = ("contract", "lock", ".jstack/task.json", "--repo", str(wt))
            r = self._stage(wt, sid, *args)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = self._stage(repo, sid, "start", "--ticket", "#94", "execute,verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        src = self.state_dir / sid
        saved = src.read_bytes()
        args = ("resume", "--repo", str(dest), json.loads(saved)["run_id"], "--from-session", sid, "--ticket", "#94", "--rebind-worktree")

        # The same tree and command list can have different verification policy.
        git_dir = repo / ".git"
        with (git_dir / "info/exclude").open("a") as f:
            f.write("\n/.jstack/config.json\n")
        receipt = self.contract.receipt_directory(repo, self.state_dir) / "latest.json"
        verify = [str(JSTACK), "verify", "--repo", str(repo)]
        r = run_cmd(verify, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        contract_only = json.loads(receipt.read_text())
        self.assertIsNone(contract_only["verifyCommandId"])
        forged = {**contract_only, "issuedNs": contract_only["issuedNs"] + 1}
        legacy = {k: v for k, v in contract_only.items() if k not in ("verifyCommandId", "contractPolicyId")}
        legacy["hmac"] = self.contract._sign_payload(legacy, self.state_root)
        for doc in (forged, legacy):
            receipt.write_text(json.dumps(doc))
            r = self._stage(repo, sid, *args)
            self.assertEqual(r.returncode, 1)
            self.assertIn("无法确认原运行的 verify.command", r.stderr)
            self.assertEqual(src.read_bytes(), saved)
        receipt.write_text(json.dumps(contract_only))

        cfg = repo / ".jstack/config.json"
        cfg.write_text(json.dumps({"verify": {"command": command}}))
        r = run_cmd(verify, env={**self.env, "VERIFY_PROBE": "provenance-change", "VERIFY_LOG": str(log)})
        self.assertEqual(r.returncode, 0, r.stderr)
        configured = json.loads(receipt.read_text())
        self.assertEqual(configured["treeSha"], contract_only["treeSha"])
        self.assertEqual(configured["verifyCommandId"], hashlib.sha256(command.encode()).hexdigest())
        self.assertEqual(configured["commands"][0]["outputTail"], f"{repo}\nprovenance-change")
        self.assertGreater(configured["issuedNs"], contract_only["issuedNs"])
        cfg.unlink()
        r = self._stage(repo, sid, *args)
        self.assertEqual(r.returncode, 1)
        self.assertIn("无法确认原运行的 verify.command", r.stderr)
        self.assertEqual(src.read_bytes(), saved)

        # A configured cache hit also counts if a run started after the receipt was issued.
        cached_sid = "cached-run"
        r = self._stage(repo, cached_sid, "start", "--ticket", "#95", "execute,verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        cached = (self.state_dir / cached_sid).read_bytes()
        cfg.write_text(json.dumps({"verify": {"command": command}}))
        self.assertEqual(run_cmd(verify, env={**self.env, "VERIFY_PROBE": "cache-hit", "VERIFY_LOG": str(log)}).returncode, 0)
        self.assertEqual(log.read_text().splitlines(), ["provenance-change"])
        self.assertEqual(json.loads(receipt.read_text()), configured)
        cfg.unlink()

        self.assertEqual(self._stage(repo, sid, "contract", "unlock").returncode, 0)
        self.assertEqual(self._stage(repo, sid, "contract", "lock", ".jstack/task.json").returncode, 0)
        r = run_cmd(verify, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(json.loads(receipt.read_text())["verifyCommandId"])
        self.assertEqual(self._stage(repo, sid, "contract", "unlock").returncode, 0)

        r = self._stage(repo, sid, *args)
        self.assertEqual(r.returncode, 1)
        self.assertIn("无法确认原运行的 verify.command", r.stderr)
        self.assertEqual(src.read_bytes(), saved)
        prefix = ("resume", "--repo", str(dest))
        r = self._stage(repo, cached_sid, *prefix, json.loads(cached)["run_id"], "--from-session",
                        cached_sid, "--ticket", "#95", "--rebind-worktree")
        self.assertEqual(r.returncode, 1)
        self.assertIn("无法确认原运行的 verify.command", r.stderr)
        self.assertEqual((self.state_dir / cached_sid).read_bytes(), cached)

        # A later run must not inherit observations that predate it.
        fresh_sid = "fresh-run"
        self.assertEqual(self._stage(repo, fresh_sid, "contract", "lock", ".jstack/task.json").returncode, 0)
        self.assertEqual(self._stage(repo, fresh_sid, "start", "--ticket", "#96", "execute,verify").returncode, 0)
        fresh = json.loads((self.state_dir / fresh_sid).read_bytes())
        r = self._stage(repo, fresh_sid, *prefix, fresh["run_id"], "--from-session",
                        fresh_sid, "--ticket", "#96", "--rebind-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        moved = json.loads((self.state_dir / fresh_sid).read_bytes())
        self.assertEqual((moved["repo"], moved["base"]), (str(dest), fresh["base"]))
        self.assertEqual(moved["contract_policy"], fresh["contract_policy"])
        r = self._stage(repo, fresh_sid, "check-receipt", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["reason_code"], "RECEIPT_MISSING")

    def test_verify_refreshes_failure_when_command_provenance_changes(self) -> None:
        from unittest.mock import patch

        repo = self._init_repo("receipt-fail")
        cfg = repo / ".jstack/config.json"
        log = self.base / "verify-failure.log"
        command = 'if [ -n "$VERIFY_LOG" ]; then printf "%s\\n" "$VERIFY_PROBE" >> "$VERIFY_LOG"; fi; exit 23'
        def verify(probe: str):
            with patch.dict(os.environ, {"VERIFY_LOG": str(log), "VERIFY_PROBE": probe}):
                return self.contract.run_verify(repo, sessions_dir=self.state_dir)[:2]
        dest = self._linked_worktree(repo, "receipt-fail-target")
        with (repo / ".git/info/exclude").open("a") as f:
            f.write("\n/.jstack/config.json\n")
        for wt in (repo, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/task.json").write_text(json.dumps({"required_checks": [command]}))
            self.contract.lock_contract(wt, ".jstack/task.json", sessions_dir=self.state_dir)
        sid = "failed-verification"
        self.assertEqual(self._stage(repo, sid, "start", "--ticket", "#97", "execute,verify").returncode, 0)
        src = self.state_dir / sid
        saved = src.read_bytes()
        receipt = self.contract.receipt_directory(repo, self.state_dir) / "last-fail.json"
        rc, msg, _ = self.contract.run_verify(repo, sessions_dir=self.state_dir)
        self.assertEqual(rc, 1, msg)
        contract_only = json.loads(receipt.read_text())
        self.assertEqual((contract_only["exitCode"], contract_only["verifyCommandId"]), (23, None))

        cfg.write_text(json.dumps({"verify": {"command": command}}))
        rc, msg = verify("configured-miss")
        self.assertEqual(rc, 1, msg)
        configured = json.loads(receipt.read_text())
        self.assertEqual(configured["treeSha"], contract_only["treeSha"])
        self.assertEqual((configured["exitCode"], configured["verifyCommandId"]), (23, hashlib.sha256(command.encode()).hexdigest()))
        self.assertGreater(configured["issuedNs"], contract_only["issuedNs"])
        cfg.unlink()

        # Only the failure-cache hit occurs after the second task starts.
        fresh = "failure-cache-hit"
        self.assertEqual(self._stage(repo, fresh, "start", "--ticket", "#97", "execute,verify").returncode, 0)
        fresh_saved = (self.state_dir / fresh).read_bytes()
        cfg.write_text(json.dumps({"verify": {"command": command}}))
        self.assertEqual(verify("configured-hit")[0], 1)
        self.assertEqual(json.loads(receipt.read_text()), configured)
        cfg.unlink()

        self.assertEqual(self._stage(repo, sid, "contract", "unlock").returncode, 0)
        self.contract.lock_contract(repo, ".jstack/task.json", sessions_dir=self.state_dir)
        self.assertEqual(verify("contract-only")[0], 1)
        self.assertEqual(log.read_text().splitlines(), ["configured-miss", "contract-only"])
        rotated = json.loads(receipt.read_text())
        self.assertEqual((rotated["exitCode"], rotated["verifyCommandId"]), (23, None))
        self.assertEqual(self._stage(repo, sid, "contract", "unlock").returncode, 0)
        for owner, snapshot in ((sid, saved), (fresh, fresh_saved)):
            r = self._stage(repo, owner, "resume", "--repo", str(dest), json.loads(snapshot)["run_id"], "--from-session",
                            owner, "--ticket", "#97", "--rebind-worktree")
            self.assertEqual(r.returncode, 1)
            self.assertIn("无法确认原运行的 verify.command", r.stderr)
            self.assertEqual((self.state_dir / owner).read_bytes(), snapshot)

    def test_resume_rebind_ignores_configured_receipts_from_before_run(self) -> None:
        for i, (command, expected, filename) in enumerate((("pwd", 0, "latest.json"), ("exit 23", 1, "last-fail.json"))):
            with self.subTest(command=command):
                repo = self._init_repo(f"history-src-{i}")
                dest = self._linked_worktree(repo, f"history-dst-{i}")
                sid = f"history-run-{i}"
                with (repo / ".git/info/exclude").open("a") as f:
                    f.write("\n/.jstack/config.json\n")
                for wt in (repo, dest):
                    (wt / ".jstack").mkdir()
                    (wt / ".jstack/task.json").write_text('{"required_checks":["pwd"]}')
                    self.contract.lock_contract(wt, ".jstack/task.json", sessions_dir=self.state_dir)
                cfg = repo / ".jstack/config.json"
                cfg.write_text(json.dumps({"verify": {"command": command}}))
                rc, msg, _ = self.contract.run_verify(repo, sessions_dir=self.state_dir)
                self.assertEqual(rc, expected, msg)
                receipt = self.contract.receipt_directory(repo, self.state_dir) / filename
                original = receipt.read_bytes()
                cfg.unlink()

                r = self._stage(repo, sid, "start", "--ticket", "#98", "execute,verify")
                self.assertEqual(r.returncode, 0, r.stderr)
                run = json.loads((self.state_dir / sid).read_text())["run_id"]
                self.assertEqual(self._stage(repo, sid, "contract", "unlock").returncode, 0)
                r = self._stage(repo, sid, "resume", "--repo", str(dest), run, "--from-session",
                                sid, "--ticket", "#98", "--rebind-worktree")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(receipt.read_bytes(), original)
                gate = self._stage(dest, sid, "gate", "--json")
                self.assertEqual(gate.returncode, 1)
                self.assertIn("RECEIPT_MISSING", json.loads(gate.stdout)["reason_codes"])

    def test_resume_rebind_requires_new_receipt_on_every_binding(self) -> None:
        src = self._init_repo("round-trip-src")
        (src / ".jstack").mkdir()
        command = 'test "$FAIL_TRANSIENT" != 1 && pwd && printf "%s\\n" "$VERIFY_PROBE"'
        (src / ".jstack/config.json").write_text(json.dumps({"verify": {"command": command}}))
        for args in (["add", ".jstack/config.json"], ["commit", "-qm", "verify command"]):
            r = run_cmd(["git", *args], cwd=src, env=self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
        dest = self._linked_worktree(src, "round-trip-dst")
        sid = "round-trip"
        for wt in (src, dest):
            rc, msg, _ = self.contract.run_verify(wt, sessions_dir=self.state_dir)
            self.assertEqual(rc, 0, msg)
        r = self._stage(src, sid, "start", "--ticket", "#99", "execute,verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        run = json.loads((self.state_dir / sid).read_text())["run_id"]

        seen = set()
        for source, target, mode in ((src, dest, "receipt"), (dest, src, "verify"), (src, dest, "end")):
            with self.subTest(mode=mode):
                receipt = self.contract.receipt_directory(target, self.state_dir) / "latest.json"
                prior = json.loads(receipt.read_text())
                r = self._stage(source, sid, "resume", "--repo", str(target), run, "--from-session",
                                sid, "--ticket", "#99", "--rebind-worktree")
                self.assertEqual(r.returncode, 0, r.stderr)
                binding = json.loads((self.state_dir / sid).read_text())["verify_binding"]
                self.assertNotEqual(binding, prior.get("runBinding"))
                self.assertNotIn(binding, seen)
                seen.add(binding)
                check_run = ["--run", run, "check-receipt", "--json"]
                by_run = self._run_cli(source, check_run, sid=None)
                self.assertEqual(by_run.returncode, 1)
                self.assertEqual(json.loads(by_run.stdout)["reason_code"], "RECEIPT_BINDING_MISMATCH")
                self.assertEqual(json.loads(receipt.read_text()), prior)

                # An unscoped run produces a valid repository receipt but cannot satisfy the task.
                r = run_cmd([str(JSTACK), "verify", "--repo", str(target), "--retry"], env=self.env)
                self.assertEqual(r.returncode, 0, r.stderr)
                standalone = json.loads(receipt.read_text())
                self.assertEqual(run_cmd([str(JSTACK), "check-receipt", "--repo", str(target)], env=self.env).returncode, 0)
                gate = self._stage(target, sid, "gate", "--json")
                self.assertEqual(gate.returncode, 1)
                self.assertIn("RECEIPT_BINDING_MISMATCH", json.loads(gate.stdout)["reason_codes"])
                check = self._stage(target, sid, "check-receipt", "--json")
                self.assertEqual(check.returncode, 1)
                self.assertEqual(json.loads(check.stdout)["reason_code"], "RECEIPT_BINDING_MISMATCH")
                self.assertEqual(json.loads(receipt.read_text()), standalone)

                probe = {"VERIFY_PROBE": mode}
                if mode == "verify":
                    r = run_cmd([str(JSTACK), "verify", "--repo", str(target), "--retry"],
                                env={**self.env, "FAIL_TRANSIENT": "1"})
                    self.assertEqual(r.returncode, 1)
                    fail = json.loads(receipt.with_name("last-fail.json").read_text())
                    self.assertNotIn("runBinding", fail)
                    r = self._stage(target, sid, "verify", extra=probe)  # no reuse of another binding's failure cache
                    self.assertEqual(r.returncode, 0, r.stderr)
                elif mode == "receipt":
                    for bad_id in ("unknown-run", ""):
                        r = self._run_cli(target, ["--run", bad_id, "check-receipt", "--json"], sid=None)
                        self.assertNotEqual(r.returncode, 0)
                    for cmd in ("check-receipt", "receipt"):
                        r = self._run_cli(source, ["--run", run, cmd, "--repo", str(source)], sid=None)
                        self.assertEqual(r.returncode, 1)
                        self.assertIn("任务当前绑定的工作树", r.stderr)
                    sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=target, env=self.env).stdout.strip()
                    line = f"refs/heads/probe {sha} refs/heads/probe {'0' * len(sha)}\n"
                    r = run_cmd([str(JSTACK), "run", "--run", run, "check-receipt", "--pre-push", "--json",
                                 "--repo", str(target)], env=self.env, input=line)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(json.loads(r.stdout)["receipt"]["repoRoot"], str(target))
                    r = self._run_cli(source, ["--run", run, "receipt", "--repo", str(target)], sid=None, extra=probe)
                    self.assertEqual(r.returncode, 0, r.stderr)
                else:
                    self.assertNotEqual(self._stage(target, sid, "end").returncode, 0)
                    self.assertEqual(self._stage(target, sid, "verify", extra=probe).returncode, 0)
                    r = self._stage(target, sid, mode, extra=probe)
                    self.assertEqual(r.returncode, 0, r.stderr)
                fresh = json.loads(receipt.read_text())
                self.assertEqual(fresh["treeSha"], prior["treeSha"])
                self.assertEqual(fresh["runBinding"], binding)
                self.assertGreater(fresh["issuedNs"], standalone["issuedNs"])
                self.assertEqual(fresh["commands"][0]["outputTail"], f"{target}\n{mode}")
                if mode != "end":
                    r = self._run_cli(source, check_run, sid=None)
                    self.assertEqual(r.returncode, 0, r.stdout or r.stderr)
                    self.assertEqual(json.loads(r.stdout)["receipt"], fresh)
                    self.assertEqual(self._stage(target, sid, "gate", "--json").returncode, 0)

    def test_resume_rebind_gate_checks_policy_after_verification(self) -> None:
        from unittest.mock import patch
        import gate

        src = self._init_repo("gate-policy-src")
        dest = self._linked_worktree(src, "gate-policy-dst")
        with (src / ".git/info/exclude").open("a") as f:
            f.write("\n/.jstack/config.json\n")
        for wt in (src, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/config.json").write_text('{"verify":{"command":"true","timeout_s":5}}')
        sid = "gate-policy"
        r = self._stage(src, sid, "start", "--ticket", "#99", "execute,verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        sf = self.state_dir / sid
        rid = json.loads(sf.read_text())["run_id"]
        r = self._stage(src, sid, "resume", "--repo", str(dest), rid, "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = dest / ".jstack/config.json"
        original = cfg.read_text()
        run = gate._run_verify

        receipt = self.contract.receipt_directory(dest, self.state_dir) / "latest.json"
        for mode in ("wait", "retry"):
            for restore in (False, True):
                def verify_after_config_change(*args, **kwargs):
                    cfg.write_text('{"verify":{"command":"true","timeout_s":60}}')
                    result = run(*args, **kwargs)
                    self.assertEqual(result[0], 0, result[1])
                    if restore: cfg.write_text(original)
                    return result

                with self.subTest(mode=mode, restore=restore), patch.object(gate, "_run_verify", side_effect=verify_after_config_change) as invoke:
                    cfg.write_text(original)
                    result = gate.evaluate_gate(sf, mode=mode, fallback_repo=src)
                    invoke.assert_called_once()
                    self.assertFalse(result["ok"], result)
                    self.assertIn("RECEIPT_INVALID", result["reason_codes"])
                    self.assertEqual(json.loads(receipt.read_text())["verifyTimeout"], 60)
                    receipt.unlink()

        cfg.write_text(original)
        self.assertEqual(self._stage(dest, sid, "verify").returncode, 0)
        self.assertEqual(self._stage(dest, sid, "gate", "--json").returncode, 0)

    def test_gate_cannot_pass_from_the_earlier_binding_or_another_worktree(self) -> None:
        from unittest.mock import patch
        import gate

        src = self._init_repo("gate-stale-src")
        dest = self._linked_worktree(src, "gate-stale-dst")
        for wt in (src, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/config.json").write_text('{"verify":{"command":"true"}}')
        sid = "gate-stale"
        self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
        sf = self.state_dir / sid
        rid = json.loads(sf.read_bytes())["run_id"]
        verify = gate._run_verify

        def run_then_rebind(*args, **kwargs):
            rc, output = verify(*args, **kwargs)
            self.assertEqual(rc, 0, output)
            r = self._stage(src, sid, "resume", "--repo", str(dest), rid, "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
            self.assertEqual(r.returncode, 0, r.stderr)
            return rc, output

        with patch.object(gate, "_run_verify", side_effect=run_then_rebind) as worker:
            result = gate.evaluate_gate(sf, mode="wait")
            worker.assert_called_once()
        self.assertFalse(result["ok"], result)
        self.assertIn("VERIFY_STATE_CHANGED", result["reason_codes"])

        state = json.loads(sf.read_bytes())
        state["verify_repo"] = str(src)
        sf.write_text(json.dumps(state))
        self.assertEqual(self.contract.run_verify(src, sessions_dir=self.state_dir, binding=state["verify_binding"])[0], 0)
        for mode in ("readonly", "wait", "retry"):
            with self.subTest(mode=mode), patch.object(gate, "_run_verify", wraps=verify) as worker:
                result = gate.evaluate_gate(sf, mode=mode)
                worker.assert_not_called()
                self.assertFalse(result["ok"], result)
                self.assertIn("VERIFY_CONFIG_ERROR", result["reason_codes"])

    def test_resume_rebind_preserves_failure_precedence_across_verify_extras(self) -> None:
        src = self._init_repo("verify-extras-src")
        dest = self._linked_worktree(src, "verify-extras-dst")
        sid = "verify-extras"
        self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
        rid = json.loads((self.state_dir / sid).read_bytes())["run_id"]
        r = self._stage(src, sid, "resume", "--repo", str(dest), rid, "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        binding = json.loads((self.state_dir / sid).read_bytes())["verify_binding"]
        cmd = 'printf "%s\\n" "$VERIFY_PROBE" && test "$FAIL_TRANSIENT" != 1'
        receipt = self.contract.receipt_directory(dest, self.state_dir) / "latest.json"
        r = self._stage(dest, sid, "verify", "--", cmd, extra={"VERIFY_PROBE": "before", "FAIL_TRANSIENT": "0"})
        self.assertEqual(r.returncode, 0, r.stderr)
        before = json.loads(receipt.read_bytes())
        self.assertEqual(self._stage(dest, sid, "verify", "--retry", "--", cmd, extra={"FAIL_TRANSIENT": "1"}).returncode, 1)
        self.assertEqual(self._stage(dest, sid, "verify", "--retry", "--", "false").returncode, 1)
        c = self.contract
        self.assertEqual(c.inspect_receipt(dest, sessions_dir=self.state_dir, binding=binding,
                                           extra_commands=[cmd])["reason_code"], "RECEIPT_SUPERSEDED_BY_FAILURE")
        r = self._stage(dest, sid, "verify", "--", cmd, extra={"VERIFY_PROBE": "after", "FAIL_TRANSIENT": "0"})
        self.assertEqual(r.returncode, 0, r.stderr)
        after = json.loads(receipt.read_bytes())
        self.assertGreater(after["issuedNs"], before["issuedNs"])
        self.assertEqual(after["commands"][0]["outputTail"], "after")

        del after["verifyTimeout"]
        after["hmac"] = c._sign_payload(after, self.state_root)
        receipt.write_text(json.dumps(after))
        self.assertEqual(c.inspect_receipt(dest, sessions_dir=self.state_dir, binding=binding)["reason_code"],
                         "RECEIPT_POLICY_MISMATCH")

    def test_resume_rebind_scopes_failure_precedence(self) -> None:
        src = self._init_repo("failure-precedence-src")
        dest = self._linked_worktree(src, "failure-precedence-dst")
        for wt in (src, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/config.json").write_text(json.dumps({"verify": {"command": 'test "$FAIL_TRANSIENT" != 1'}}))
        sid = "failure-precedence"
        self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
        run = json.loads((self.state_dir / sid).read_text())["run_id"]
        r = self._stage(src, sid, "resume", "--repo", str(dest), run, "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._stage(dest, sid, "verify").returncode, 0)
        r = run_cmd([str(JSTACK), "verify", "--repo", str(dest), "--retry"],
                    env={**self.env, "FAIL_TRANSIENT": "1"})
        self.assertEqual(r.returncode, 1)
        repo_check = run_cmd([str(JSTACK), "check-receipt", "--repo", str(dest), "--json"], env=self.env)
        self.assertEqual(json.loads(repo_check.stdout)["reason_code"], "RECEIPT_SUPERSEDED_BY_FAILURE")
        binding = json.loads((self.state_dir / sid).read_text())["verify_binding"]
        sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=dest, env=self.env).stdout.strip()
        push = self.contract.inspect_receipt(dest, sessions_dir=self.state_dir, pre_push=True,
                                             stdin_lines=[f"refs/heads/test {sha} refs/heads/test {'0' * len(sha)}"],
                                             binding=binding)
        self.assertEqual(push["reason_code"], "RECEIPT_SUPERSEDED_BY_FAILURE")
        r = self._stage(dest, sid, "check-receipt", "--json")
        self.assertEqual(r.returncode, 0, r.stdout or r.stderr)
        self.assertEqual(self._stage(dest, sid, "gate", "--json").returncode, 0)
        r = self._stage(dest, sid, "verify", "--retry", extra={"FAIL_TRANSIENT": "1"})
        self.assertEqual(r.returncode, 1)
        for external_failure in (False, True):
            if external_failure:
                r = run_cmd([str(JSTACK), "verify", "--repo", str(dest), "--retry"],
                            env={**self.env, "FAIL_TRANSIENT": "1"})
                self.assertEqual(r.returncode, 1)
            r = self._stage(dest, sid, "gate", "--json")
            self.assertEqual(r.returncode, 1)
            self.assertIn("RECEIPT_SUPERSEDED_BY_FAILURE", json.loads(r.stdout)["reason_codes"])
        other_tree = dest / "another-tree"
        other_tree.write_text("different tree")
        self.assertEqual(self._stage(dest, sid, "verify", "--retry", extra={"FAIL_TRANSIENT": "1"}).returncode, 1)
        other_tree.unlink()
        r = self._stage(dest, sid, "gate", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("RECEIPT_SUPERSEDED_BY_FAILURE", json.loads(r.stdout)["reason_codes"])
        self.assertEqual(self._stage(dest, sid, "verify", "--retry").returncode, 0)
        self.assertEqual(self._stage(dest, sid, "gate", "--json").returncode, 0)

    def test_resume_rebind_ignores_another_bindings_command_observation(self) -> None:
        src = self._init_repo("observation-scope-src")
        dest = self._linked_worktree(src, "observation-scope-dst")
        with (src / ".git/info/exclude").open("a") as f:
            f.write("\n/.jstack/config.json\n")
        for wt in (src, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/task.json").write_text('{"required_checks":["true"]}')
            self.contract.lock_contract(wt, ".jstack/task.json", sessions_dir=self.state_dir)
        ids = {}
        for sid in ("observe-a", "observe-b"):
            self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
            ids[sid] = json.loads((self.state_dir / sid).read_text())["run_id"]
            r = self._stage(src, sid, "resume", "--repo", str(dest), ids[sid], "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
            self.assertEqual(r.returncode, 0, r.stderr)

        cfg = dest / ".jstack/config.json"
        cfg.write_text('{"verify":{"command":"pwd"}}')
        b = "observe-b"
        state = self.state_dir / b
        baseline = state.read_bytes()
        r = self._stage(dest, b, "verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(state.read_bytes(), baseline)
        r = self._stage(dest, b, "gate")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg.unlink()
        receipt = self.contract.receipt_directory(dest, self.state_dir) / "latest.json"
        doc = json.loads(receipt.read_text())
        del doc["verifyCommandId"]
        doc["hmac"] = self.contract._sign_payload(doc, self.state_root)
        receipt.write_text(json.dumps(doc))
        # Rotating receipts must not remove B's observation or assign it to A.
        r = self._stage(dest, "observe-a", "verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        for sid, expected in (("observe-a", 0), (b, 1)):
            r = self._stage(dest, sid, "resume", "--repo", str(src), ids[sid], "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
            self.assertEqual(r.returncode, expected, r.stderr)
            if expected: self.assertIn("无法确认原运行的 verify.command", r.stderr)

    def test_resume_rebind_accepts_explicit_checks_without_configured_command(self) -> None:
        src = self._init_repo("manual-receipt-src")
        dest = self._linked_worktree(src, "manual-receipt-dst")
        sid = "manual-receipt"
        self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
        rid = json.loads((self.state_dir / sid).read_text())["run_id"]
        for command in ("true", "pwd"):
            r = self._stage(src, sid, "verify", "--retry", "--", command)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = self._stage(src, sid, "resume", "--repo", str(dest), rid, "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        rebound = json.loads((self.state_dir / sid).read_text())
        self.assertFalse(rebound["verify_required"])
        self.assertIsNone(rebound["verify_policy"])
        self.assertEqual(self._stage(dest, sid, "check-receipt").returncode, 1)
        self.assertEqual(self._stage(dest, sid, "verify", "--", "pwd").returncode, 0)
        r = self._stage(src, sid, "check-receipt", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        receipt = json.loads(r.stdout)["receipt"]
        self.assertEqual(receipt["runBinding"], rebound["verify_binding"])
        self.assertEqual(receipt["commands"][0]["outputTail"], str(dest))

    def test_resume_rebind_retains_a_scoped_failure_hint_after_publication_error(self) -> None:
        from unittest.mock import patch

        for retry_cmd in ("true", "false"):
            with self.subTest(retry_cmd=retry_cmd):
                src = self._init_repo(f"failure-history-src-{retry_cmd}")
                dest = self._linked_worktree(src, f"failure-history-dst-{retry_cmd}")
                sf = self.state_dir / f"failure-history-{retry_cmd}"
                self.assertEqual(self._stage(src, sf.name, "start", "--ticket", "#99", "execute,verify").returncode, 0)
                initial = json.loads(sf.read_text())
                r = self._stage(src, sf.name, "resume", "--repo", str(dest), initial["run_id"], "--from-session", sf.name, "--ticket", "#99", "--rebind-worktree")
                self.assertEqual(r.returncode, 0, r.stderr)
                rebound = json.loads(sf.read_text())
                binding = rebound["verify_binding"]
                c = self.contract
                rd = c.receipt_directory(dest, self.state_dir)
                task_failure = c._failure_path(rd, binding, c.tree(dest), None)
                write = c.config.atomic_write

                def fail_repo_publication(path, *args, **kwargs):
                    if path == rd / "last-fail.json": raise OSError("fixture publication interrupted")
                    return write(path, *args, **kwargs)

                with patch.object(c.config, "atomic_write", side_effect=fail_repo_publication):
                    with self.assertRaisesRegex(OSError, "fixture publication interrupted"):
                        c.run_verify(dest, extra_commands=["false"], sessions_dir=self.state_dir, binding=binding)
                self.assertFalse((rd / "last-fail.json").exists())
                # Model a scoped failure signed before explicit command provenance was present.
                legacy = json.loads(task_failure.read_text())
                self.assertTrue(c._verify_signed(legacy, self.state_root))
                self.assertEqual(legacy.get("runBinding"), binding)
                del legacy["verifyCommandId"]
                legacy["hmac"] = c._sign_payload(legacy, self.state_root)
                task_failure.write_text(json.dumps(legacy))
                self.assertTrue(c.has_unattributed_verify_receipts(dest, self.state_dir, None, rebound["verify_bound_ns"], binding))
                r = self._stage(dest, sf.name, "verify", "--retry", "--", retry_cmd)
                self.assertEqual(r.returncode, int(retry_cmd != "true"), r.stderr)
                self.assertTrue(c.has_unattributed_verify_receipts(dest, self.state_dir, None, rebound["verify_bound_ns"], binding))
                self.assertFalse(c.has_unattributed_verify_receipts(dest, self.state_dir, None, rebound["verify_bound_ns"], ""))

    def test_legacy_hint_preserves_owner_and_unknown_time_across_rotation(self) -> None:
        repo = self._init_repo("hint-rotation")
        c = self.contract
        a, b = "a" * 32, "b" * 32
        rd = c.receipt_directory(repo, self.state_dir)
        rd.mkdir(parents=True)
        old = rd / "last-fail.json"
        doc = {"repoRoot": str(repo), "schemaVersion": 2, "runBinding": a}
        doc["hmac"] = c._sign_payload(doc, self.state_root)
        old.write_text(json.dumps(doc))
        bound = time.time_ns() + 1_000_000_000_000  # undated observations stay ambiguous after a clock rollback

        def owes(binding):
            return c.has_unattributed_verify_receipts(repo, self.state_dir, None, bound, binding)

        self.assertTrue(owes(a))
        self.assertFalse(owes(b))
        self.assertEqual(c.run_verify(repo, sessions_dir=self.state_dir, extra_commands=["true"])[0], 0)
        self.assertFalse(old.exists())
        self.assertTrue(owes(a))
        self.assertFalse(owes(b))

    def test_resume_rebind_retains_unknown_legacy_receipt_history(self) -> None:
        for mode in ("archive", "replace-success", "replace-failure", "different-policy", "nonregular"):
            with self.subTest(mode=mode):
                src = self._init_repo(f"legacy-history-{mode}")
                dest = self._linked_worktree(src, f"legacy-history-target-{mode}")
                for wt in (src, dest):
                    (wt / ".jstack").mkdir()
                    (wt / ".jstack/task.json").write_text(json.dumps({"required_checks": ['test "$FAIL_TRANSIENT" != 1']}))
                    self.contract.lock_contract(wt, ".jstack/task.json", sessions_dir=self.state_dir)
                sid = f"legacy-{mode}"
                self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
                sf = self.state_dir / sid
                saved = sf.read_bytes()
                verify = [str(JSTACK), "verify", "--repo", str(src), "--retry"]
                failing = mode == "replace-failure"
                r = run_cmd(verify, env={**self.env, "FAIL_TRANSIENT": "1" if failing else "0"})
                self.assertEqual(r.returncode, int(failing), r.stderr)
                rd = self.contract.receipt_directory(src, self.state_dir)
                entry = rd / ("last-fail.json" if failing else "latest.json")
                genuine = json.loads(entry.read_text())
                legacy = {k: v for k, v in genuine.items() if k not in ("verifyCommandId", "contractPolicyId")}
                if mode == "different-policy":
                    legacy = {**genuine, "contractPolicyId": "a" * 64}
                legacy["hmac"] = self.contract._sign_payload(legacy, self.state_root)
                issued = json.dumps(legacy)
                if mode in ("archive", "replace-success"):
                    (rd / f"{genuine['treeSha']}.json").write_text(issued)
                if mode in ("replace-success", "replace-failure", "different-policy"):
                    entry.write_text(issued)
                    fresh = f"fresh-{mode}"
                    self.assertEqual(self._stage(src, fresh, "start", "--ticket", "#99", "execute,verify").returncode, 0)
                    r = run_cmd(verify, env={**self.env, "FAIL_TRANSIENT": "0"})
                    self.assertEqual(r.returncode, 0, r.stderr)
                    fresh_id = json.loads((self.state_dir / fresh).read_text())["run_id"]
                    r = self._stage(src, fresh, "resume", "--repo", str(dest), fresh_id, "--from-session", fresh, "--ticket", "#99", "--rebind-worktree")
                    self.assertEqual(r.returncode, 0, r.stderr)
                if mode == "nonregular":
                    entry.unlink()
                    entry.symlink_to(rd / "missing-receipt")
                r = self._stage(src, sid, "resume", "--repo", str(dest), json.loads(saved)["run_id"], "--from-session", sid, "--ticket", "#99", "--rebind-worktree")
                self.assertEqual(r.returncode, 1, r.stdout or r.stderr)
                self.assertIn("无法确认原运行的 verify.command", r.stderr)
                self.assertEqual(sf.read_bytes(), saved)

    def test_task_receipt_lookup_does_not_redirect_pre_push(self) -> None:
        src = self._init_repo("receipt-lookup-src")
        dest = self._linked_worktree(src, "receipt-lookup-dst")
        sid = "receipt-lookup"
        self.assertEqual(self._stage(src, sid, "start", "--ticket", "#99", "execute,verify").returncode, 0)
        run = json.loads((self.state_dir / sid).read_text())["run_id"]
        self.assertEqual(self.contract.run_verify(dest, extra_commands=["true"], sessions_dir=self.state_dir)[0], 0)
        r = self._run_cli(dest, ["--run", run, "check-receipt", "--repo", str(dest)], sid=None)
        self.assertEqual(r.returncode, 1)
        self.assertIn("任务当前绑定的工作树", r.stderr)
        r = self._run_cli(src, ["--run", run, "start", "execute,verify"], sid=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=dest, env=self.env).stdout.strip()
        line = f"refs/heads/probe {sha} refs/heads/probe {'0' * len(sha)}\n"
        for selected in (run, "unknown-run"):
            r = run_cmd([str(JSTACK), "run", "--run", selected, "check-receipt", "--pre-push", "--json"],
                        cwd=dest, env=self.env, input=line)
            self.assertEqual(r.returncode, 0, r.stdout or r.stderr)
            self.assertEqual(json.loads(r.stdout)["receipt"]["repoRoot"], str(dest))

    def test_resume_rebind_write_failure_keeps_source(self) -> None:
        from unittest.mock import patch
        import run_ledger

        repo = self._init_repo("rollback-src")
        dest = self._linked_worktree(repo, "rollback-dst")
        old, new = self.state_dir / "owner", self.state_dir / "receiver"
        self.assertEqual(self._stage(repo, old.name, "start", "--ticket", "#93", "execute,verify").returncode, 0)
        before = old.read_bytes()
        args = ["--repo", str(dest), json.loads(before)["run_id"], "--from-session", old.name,
                "--ticket", "#93", "--rebind-worktree"]
        with patch.object(run_ledger, "_write_state", side_effect=OSError("fixture write failure")):
            with self.assertRaisesRegex(run_ledger.LedgerError, "fixture write failure"):
                run_ledger._cmd_resume(args, new, self.state_dir)
        self.assertEqual(old.read_bytes(), before)
        self.assertFalse(new.exists())

        self.assertEqual(run_ledger._cmd_resume(args, new, self.state_dir), 0)
        self.assertFalse(old.exists())
        transferred = json.loads(new.read_bytes())
        self.assertEqual((transferred["run_id"], transferred["session"], transferred["worktree"]), (args[2], new.name, str(dest)))

        # Interrupt before and after rename. The old session is only reusable after rename.
        old, new = self.state_dir / "interrupted-owner", self.state_dir / "interrupted-receiver"
        self.assertEqual(self._stage(repo, old.name, "start", "--ticket", "#93", "execute,verify,land", "--recheck-size").returncode, 0)
        for wt in (repo, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/task.json").write_text('{"required_checks":["true"]}')
        self.assertEqual(self._stage(repo, old.name, "contract", "lock", ".jstack/task.json").returncode, 0)
        self.assertEqual(self._stage(dest, new.name, "contract", "lock", ".jstack/task.json").returncode, 0)
        before = old.read_bytes()
        original = json.loads(before)
        args[2], args[4] = original["run_id"], old.name
        replace = os.replace

        def interrupt_rename(src, dst):
            if (src, dst) == (old, new): raise OSError("fixture interrupted before rename")
            return replace(src, dst)

        with patch.object(run_ledger.os, "replace", side_effect=interrupt_rename):
            with self.assertRaisesRegex(run_ledger.LedgerError, "interrupted before rename"):
                run_ledger._cmd_resume(args, new, self.state_dir)
        pending = old.read_bytes()
        self.assertFalse(new.exists())
        third = self.state_dir / "third-owner"
        with self.assertRaisesRegex(run_ledger.LedgerError, "续跑尚未完成"):
            run_ledger._cmd_resume(args, third, self.state_dir)
        self.assertFalse(third.exists())
        self.assertEqual(old.read_bytes(), pending)
        with patch.object(run_ledger, "_finish_resume", side_effect=OSError("fixture interrupted after rename")):
            with self.assertRaisesRegex(run_ledger.LedgerError, "interrupted after rename"):
                run_ledger._cmd_resume(args, new, self.state_dir)
        self.assertFalse(old.exists())
        self.assertEqual(new.read_bytes(), pending)
        wrong = [*args[:4], new.name, *args[5:]]
        with self.assertRaisesRegex(run_ledger.LedgerError, "续跑尚未完成"):
            run_ledger._cmd_resume(wrong, third, self.state_dir)

        self.assertEqual(self._stage(repo, third.name, "start", "--ticket", "#96", "execute,verify").returncode, 0)
        other_run = json.loads(third.read_bytes())["run_id"]
        self.assertEqual(self._stage(repo, old.name, "resume", other_run, "--from-session", third.name, "--ticket", "#96").returncode, 0)
        reused = old.read_bytes()
        self.assertEqual(run_ledger._cmd_resume(args, new, self.state_dir), 0)
        self.assertEqual(old.read_bytes(), reused)
        recovered = json.loads(new.read_bytes())
        self.assertEqual((recovered["session"], recovered["worktree"]), (new.name, str(dest)))
        self.assertEqual(recovered["verify_binding"], json.loads(pending)["verify_binding"])
        self.assertEqual(recovered["scope_baseline"], {**original["scope_baseline"], "root": str(dest), "origin_root": str(repo)})
        for field in ("run_id", "base", "contract_policy"):
            self.assertEqual(recovered[field], original[field])

    def test_resume_rebind_retries_finalization_without_rebinding_again(self) -> None:
        from unittest.mock import patch
        import run_ledger

        for fail_event in (False, True):
            with self.subTest(fail_event=fail_event):
                src = self._init_repo(f"resume-finalize-src-{fail_event}")
                dest = self._linked_worktree(src, f"resume-finalize-dst-{fail_event}")
                old, new = [self.state_dir / f"{side}-{fail_event}" for side in ("finalize-old", "finalize-new")]
                self.assertEqual(self._stage(src, old.name, "start", "--ticket", "#99", "execute,verify").returncode, 0)
                run_id = json.loads(old.read_text())["run_id"]
                prompt = old.with_name(old.name + ".prompt")
                prompt.write_text("old prompt")
                args = ["--repo", str(dest), run_id, "--from-session", old.name, "--ticket", "#99", "--rebind-worktree"]
                unlink = Path.unlink

                def fail_prompt(path, *args, **kwargs):
                    if path == prompt: raise OSError("fixture cleanup interrupted")
                    return unlink(path, *args, **kwargs)

                events = self.state_root / "runs/events" / (run_id + ".jsonl")

                def fail_append(*args, **kwargs):
                    with events.open("ab") as fh: fh.write(b'{"event":"resume",')
                    raise OSError("fixture append interrupted")

                fault = (patch.object(run_ledger, "_append_event", side_effect=fail_append)
                         if fail_event else patch.object(Path, "unlink", fail_prompt))
                with fault, self.assertRaisesRegex(run_ledger.LedgerError, "interrupted"):
                    run_ledger._cmd_resume(args, new, self.state_dir)
                self.assertFalse(old.exists())
                state = json.loads(new.read_text())
                binding = state["verify_binding"]
                self.assertEqual(prompt.exists(), not fail_event)
                if not fail_event:
                    rows = [json.loads(line) for line in events.read_text().splitlines()]
                    self.assertEqual(rows[-1]["event"], "resume")
                    rows[-1]["test_key_after_resume_id"] = True
                    events.write_text("".join(json.dumps(row) + "\n" for row in rows))
                r = self._stage(dest, new.name, "gate", "--json")
                self.assertEqual(r.returncode, 1)
                self.assertIn("RESUME_INCOMPLETE", json.loads(r.stdout)["reason_codes"])
                self.assertEqual(run_ledger._cmd_resume(args, new, self.state_dir), 0)
                self.assertFalse(prompt.exists())
                self.assertEqual(json.loads(new.read_text())["verify_binding"], binding)
                self.assertEqual(sum(json.loads(line)["event"] == "resume" for line in events.read_text().splitlines()), 1)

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
        self.assertEqual(self._stage(au, "au1", "verify").returncode, 0)
        run_cmd(["git", "-C", str(au), "update-index", "--assume-unchanged", "--skip-worktree", "README.md"], env=self.env)
        (au / "README.md").write_text("fail\n")
        self.assertEqual(self._stage(au, "au1", "verify").returncode, 1)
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
            self.assertIn("PR URL", self._stage(rr, f"s-{label}", "gate", cwd=outside).stdout)
            self.assertEqual(self._stage(rr, f"s-{label}", "land", "pr", p_url, cwd=outside).returncode, 0)
            self.assertEqual(self._stage(rr, f"s-{label}", "gate", cwd=outside).returncode, 0)
            run_cmd(["git", "commit", "--allow-empty", "-qm", "new head"], cwd=rr, env=self.env)
            new_head = run_cmd(["git", "rev-parse", "HEAD"], cwd=rr, env=self.env).stdout.strip()
            self.assertEqual(self._stage(rr, f"s-{label}", "land", "commit", new_head).returncode, 0)
            self.assertIn("LAND_PR_MISSING", self._stage(rr, f"s-{label}", "gate", "--json").stdout)

        # Single Python process per gate call
        ctr = self.base / "py.calls"; sdir = self.base / "pyshim"; sdir.mkdir()
        (sdir / "python3").write_text(f"#!/bin/sh\necho 1 >> {str(ctr)!r}\nexec {sys.executable!r} \"$@\"\n")
        (sdir / "python3").chmod(0o755)
        pe = {"PATH": f"{sdir}:{os.environ.get('PATH', '')}"}
        self._stage(r, "s1", "gate", "--json", extra=pe)
        self.assertEqual(len(ctr.read_text().splitlines()), 1)

    def test_unfinished_planning_survives_end_and_resumes(self) -> None:
        for size, stage, route in (
            ("M", "clarify", "clarify,execute,verify,review,land,archive"),
            ("L", "plan", "clarify,plan,execute,verify,review,land,archive"),
        ):
            with self.subTest(size=size):
                repo = self._init_repo(size)
                if size == "L":
                    (repo / ".jstack").mkdir()
                    (repo / ".jstack/config.json").write_text('{"verify":{"command":"touch ../ran"}}')
                self.assertEqual(self._stage(repo, size, "start", "--size", size, "--ticket", "task", route).returncode, 0)
                if stage == "plan":
                    self.assertEqual(self._stage(repo, size, "enter", stage).returncode, 0)
                state = json.loads(self._stage(repo, size, "status", "--json").stdout)
                run_id = state["run_id"]
                view = json.loads(self._run_cli(repo, ["--run", run_id, "status", "--format", "agent-v1"], sid=None).stdout)
                gate = json.loads(self._stage(repo, size, "gate", "--json").stdout)
                end = self._stage(repo, size, "end")
                self.assertEqual((state["ok"], state["evidence_status"], view["data"]["gate"], end.returncode),
                                 (False, "unverified", "blocked", 1))
                self.assertFalse(state["asks"] or gate["changed"] or gate["ok"])
                self.assertFalse(any("stage.sh end" in cmd for cmd in state["legal_next"]))
                self.assertFalse((self.state_root / "runs.jsonl").exists())
                self.assertFalse((self.state_root / f"runs/done/{run_id}.jsonl").exists())
                resumed = self._stage(repo, size + "-next", "resume", run_id, "--from-session", size, "--ticket", "task")
                self.assertEqual(resumed.returncode, 0, resumed.stderr)
                current = json.loads(self._stage(repo, size + "-next", "status", "--json").stdout)
                self.assertEqual((current["active"], current["run_id"], current["stage"]), (True, run_id, stage))
                self.assertFalse((self.base / "ran").exists())

    def test_no_edits_required_for_investigation_or_verified_result(self) -> None:
        repo = self._init_repo("no-edits")
        self.assertEqual(self._stage(repo, "question", "start", "investigate").returncode, 0)
        self.assertEqual(self._stage(repo, "question", "end").returncode, 0)
        self.assertEqual(self._stage(repo, "checked", "start", "clarify,execute,verify").returncode, 0)
        self.assertEqual(self._stage(repo, "checked", "verify", "--", "false").returncode, 1)
        view = json.loads(self._stage(repo, "checked", "gate", "--json").stdout)
        self.assertEqual(view["evidence_status"], "failed")
        self.assertEqual(self._stage(repo, "checked", "end").returncode, 1)
        self.assertEqual(self._stage(repo, "no-change", "start", "clarify,execute,verify").returncode, 0)
        self.assertEqual(self._stage(repo, "no-change", "enter", "verify").returncode, 0)
        self.assertEqual(self._stage(repo, "no-change", "evidence", "Reproduced expected behavior, no change needed").returncode, 0)
        self.assertEqual(self._stage(repo, "no-change", "end").returncode, 0)

    def test_end_reads_evidence_without_launching_or_overwriting_checks(self):
        for configured in (True, False):
            repo = self._init_repo(f"explicit-{configured}")
            sid = repo.name
            if configured:
                (repo / ".jstack").mkdir()
                (repo / ".jstack/config.json").write_text('{"verify":{"command":"git diff --check"}}')
            self._stage(repo, sid, "start", "execute,verify")
            self._stage(repo, sid, "enter", "verify")
            self.assertEqual(self._stage(repo, sid, "verify", "--", "git diff --check").returncode, 0)
            self._stage(repo, sid, "evidence", "git diff --check -> pass")
            self.assertEqual(self._stage(repo, sid, "verify", "--", "test -f ../first").returncode, 1)
            self.assertEqual(self._stage(repo, sid, "end").returncode, 1)
            self.assertEqual(json.loads(self._stage(repo, sid, "status", "--json").stdout)["evidence_status"], "failed")
            self.assertEqual(self._stage(repo, sid, "verify", "--", "pwd").returncode, 0)
            self.assertEqual(self._stage(repo, sid, "end").returncode, 1)
            self.assertEqual(self._stage(repo, sid, "verify", "--", "test -f ../second").returncode, 1)
            (repo.parent / "first").touch()
            self.assertEqual(self._stage(repo, sid, "verify", "--retry", "--", "test -f ../first").returncode, 0)
            self.assertEqual(self._stage(repo, sid, "end").returncode, 1)
            (repo.parent / "second").touch()
            self.assertEqual(self._stage(repo, sid, "verify", "--retry", "--", "test -f ../second").returncode, 0)
            (repo.parent / "first").unlink()
            (repo.parent / "second").unlink()
            self._stage(repo, sid, "ask", "Which format?")
            self.assertEqual(self._stage(repo, sid, "end").returncode, 1)
            self.assertEqual(self._stage(repo, sid, "answer", "Which format?", "JSON").returncode, 0)
            self.assertEqual(self._stage(repo, sid, "end").returncode, 0)

    def test_extensions_and_codex_hook_discovery(self) -> None:
        node = shutil.which("node"); self.assertIsNotNone(node)
        ff = self.base / "fake-flow"; hd = ff / "hooks"; hd.mkdir(parents=True); plog = self.base / "hlog.jsonl"
        (hd / "prompt.sh").write_text(f'#!/usr/bin/env bash\nin=$(cat)\nif [ "${{FAKE_SLEEP:-0}}" -eq 1 ]; then sleep 1; exit 0; fi\nprintf "%s\\n" "$in" >> {str(plog)!r}\n')
        (hd / "prompt.sh").chmod(0o755)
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
assert.equal(ph.has("agent_before_settle"), false);
const oh = mk(ompExt), oc = {{ cwd: "/tmp/oc", sessionManager: {{ getSessionId: () => "os", getHeader: () => ({{}}) }} }};
await oh.get("session_start")({{}}, oc); await oh.get("before_agent_start")({{ messageType: "user", prompt: "hi" }}, oc);
assert.equal(oh.has("session_stop"), false);
await oh.get("session_end")({{}}, oc);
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

    def test_contract_lock_session_pins_policy_before_publish(self) -> None:
        from unittest.mock import patch

        c = self.contract
        src = self._init_repo("contract-pin-src")
        dest = self._linked_worktree(src, "contract-pin-dst")
        sid = "contract-pin"
        r = self._stage(src, sid, "start", "--ticket", "#99", "execute,verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        sf = self.state_dir / sid
        saved = sf.read_bytes()
        lock = c.contract_lock_path(src, self.state_dir)
        for wt in (src, dest):
            (wt / ".jstack").mkdir()
            (wt / ".jstack/task.json").write_text('{"required_checks":["pwd"]}')
        (src / ".jstack/weaker.json").write_text('{"required_checks":[]}')
        for repo, owner in ((src, "no-such-session"), (dest, sid)):
            r = self._run_cli(src, ["--session", owner, "contract", "lock", ".jstack/task.json", "--repo", str(repo)], sid=None)
            self.assertEqual(r.returncode, 1, r.stdout or r.stderr)
            self.assertFalse(c.contract_lock_path(repo, self.state_dir).exists())
            self.assertEqual(sf.read_bytes(), saved)

        write = c.config.atomic_write
        def fail_at(path_to_fail):
            def write_or_fail(path, *args, **kwargs):
                if path == path_to_fail: raise OSError("fixture write failure")
                return write(path, *args, **kwargs)
            return patch.object(c.config, "atomic_write", side_effect=write_or_fail)

        for path in (sf, lock):
            with fail_at(path), self.assertRaisesRegex(OSError, "fixture write failure"):
                c.lock_contract(src, ".jstack/task.json", sessions_dir=self.state_dir, session_id=sid)
            self.assertFalse(lock.exists())
        pinned = json.loads(sf.read_bytes())["contract_policy"]
        self.assertIsNotNone(pinned)
        _, doc = c.lock_contract(src, ".jstack/task.json", sessions_dir=self.state_dir, session_id=sid)
        self.assertEqual(c.policy_id(doc), pinned)
        before = lock.read_bytes()

        # An older unpinned run also cannot replace a live signed policy with a weaker one.
        for state in (sf.read_bytes(), saved):
            sf.write_bytes(state)
            with self.assertRaisesRegex(c.ContractError, "原始契约策略"):
                c.lock_contract(src, ".jstack/weaker.json", sessions_dir=self.state_dir, session_id=sid)
            self.assertEqual(lock.read_bytes(), before)
            self.assertEqual(sf.read_bytes(), state)
        self.assertTrue(c.unlock_contract(src, sessions_dir=self.state_dir, session_id=sid))
        self.assertEqual(json.loads(sf.read_bytes())["contract_policy"], pinned)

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
            self.assertIn("CONTRACT_TAMPERED", self._stage(r, "t-sid", "gate", "--json").stdout)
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

    def test_resume_preserves_verifiable_unchanged_review_only(self) -> None:
        import contextlib, io, unittest.mock, gate as gt, run_ledger as rl
        def lrun(wt: Path, sid: str, *args: str) -> int:
            with unittest.mock.patch.dict(os.environ, {**self.env, "JSTACK_REPO": str(wt)}, clear=True), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try: return rl.main(["--session", sid, *args])
                except rl.LedgerError: return 1
        def gcodes(wt: Path, sid: str) -> set[str]:
            with unittest.mock.patch.dict(os.environ, {**self.env, "JSTACK_REPO": str(wt)}, clear=True): return set(gt.evaluate_gate(self.state_dir / sid, mode="readonly", fallback_repo=wt)["reason_codes"])
        def lock_wt(wt: Path, cf_p: Path, base_c: str) -> None:
            with unittest.mock.patch.dict(os.environ, self.env, clear=True): self.contract.lock_contract(wt, cf_p, base_commit=base_c, sessions_dir=self.state_dir)
        def mk(name: str, *, local_tk: bool = False, lock_md: str | None = "## C\n- keep x\n", stage_sh: bool = False) -> tuple[Path, str, str]:
            r = self._init_repo(name, seed_tree=False, remote_url="" if local_tk else f"https://github.com/example/{name}.git"); run_cmd(["git", "-C", str(r), "commit", "--allow-empty", "-qm", "base2"], env=self.env); tk = "docs/agents/tickets/t1.md" if local_tk else "#206"
            if local_tk: (r / tk).parent.mkdir(parents=True, exist_ok=True); (r / tk).write_text("# T1\n- local\n"); run_cmd(["git", "-C", str(r), "add", tk], env=self.env); run_cmd(["git", "-C", str(r), "commit", "-qm", "tk"], env=self.env)
            call = (lambda *a: self._stage(r, f"{name}-1", *a).returncode) if stage_sh else (lambda *a: lrun(r, f"{name}-1", *a)); self.assertEqual(call("start", "--size", "L", "--ticket", tk, "execute,verify,review,land,archive"), 0)
            if lock_md is not None: cf = r / ".jstack/scratch/task-contract.md"; cf.parent.mkdir(parents=True, exist_ok=True); cf.write_text(f"---\ncontract_version: 1\n---\n{lock_md}"); self.assertEqual(call("contract", "lock", str(cf)), 0)
            (r / "a.txt").write_text("x\n"); run_cmd(["git", "-C", str(r), "add", "a.txt"], env=self.env); run_cmd(["git", "-C", str(r), "commit", "-qm", "feat"], env=self.env); hd = run_cmd(["git", "-C", str(r), "rev-parse", "HEAD"], env=self.env).stdout.strip()
            for a in (("evidence", "exec"), ("enter", "verify"), ("evidence", "v -> ok"), ("enter", "review"), ("review", "finding", "F1", "edge"), ("review", "resolution", "F1", "fixed", "done"), ("review", "complete", "clean"), ("enter", "land"), ("land", "commit", hd)): self.assertEqual(call(*a), 0)
            return r, json.loads((self.state_dir / f"{name}-1").read_text())["run_id"], tk
        r, rid, tk = mk("ok-c", stage_sh=True); sf1, cf, lp, ex, ev_p = self.state_dir / "ok-c-1", r / ".jstack/scratch/task-contract.md", self.contract.contract_lock_path(r, self.state_dir), r / ".git/info/exclude", self.state_root / f"runs/events/{rid}.jsonl"
        s_b, c_b, l_b, e_b, ev_b = sf1.read_bytes(), cf.read_bytes(), lp.read_bytes(), ex.read_bytes(), ev_p.read_bytes(); base_sha, rev_tree, p_base = json.loads(s_b)["base"], json.loads(s_b)["trees"]["review"], run_cmd(["git", "-C", str(r), "rev-parse", "HEAD~2"], env=self.env).stdout.strip()
        wt = self._linked_worktree(r, "rb-wt"); (wt / ".jstack/scratch").mkdir(parents=True, exist_ok=True); shutil.copy2(cf, wt / ".jstack/scratch/task-contract.md"); lock_wt(wt, wt / ".jstack/scratch/task-contract.md", base_sha)
        self.assertEqual(lrun(r, "ok-c-1", "enter", "execute"), 0); self.assertIn("REVIEW_MISSING", gcodes(r, "ok-c-1"))
        for tag, fn in (("sw", lambda: (lrun(r, "ok-c-1", "enter", "execute", "--ticket", "#207"), (r, ("resume", rid, "--from-session", "ok-c-1", "--ticket", "#207")))[1]), ("rb", lambda: (wt, ("resume", "--repo", str(wt), rid, "--from-session", "ok-c-1", "--ticket", tk, "--rebind-worktree"))), ("tr", lambda: (r / "a.txt").write_text("y\n")), ("bs", lambda: lock_wt(r, cf, p_base)), ("cr", lambda: (cf.write_text("---\ncontract_version: 1\n---\n## C\n- changed\n"), lock_wt(r, cf, base_sha), self.assertEqual(self.contract.tree(r), rev_tree))), ("pol", lambda: (ex.write_text(ex.read_text() + ".jstack/\n"), (r / ".jstack/config.json").write_text('{"stages_file":".jstack/stages.md"}\n'), (r / ".jstack/stages.md").write_text("## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | c | none | `flow:execute` |\n| verify | e | ev | `flow:verify` |\n| review | r | custom | `flow:review` |\n| land | l | lc | `flow:land` |\n| archive | a | ev | `flow:archive` |\n"), self.assertEqual(self.contract.tree(r), rev_tree))), ("leg", lambda: (d := json.loads(s_b), d["review"].pop("basis", None), sf1.write_text(json.dumps(d))) and None), ("f2", lambda: (lrun(r, "ok-c-1", "enter", "review"), lrun(r, "ok-c-1", "review", "finding", "F2", "open"))), ("fail", lambda: lrun(r, "ok-c-1", "verify", "--", "false"))):
            sf1.write_bytes(s_b); cf.write_bytes(c_b); lp.write_bytes(l_b); ex.write_bytes(e_b); ev_p.write_bytes(ev_b); (r / "a.txt").write_text("x\n"); [p.unlink(missing_ok=True) for p in (r / ".jstack/config.json", r / ".jstack/stages.md", self.contract.receipt_directory(r, self.state_dir) / "last-fail.json")]; res = fn(); twt, args = res if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], Path) else (r, ("resume", rid, "--from-session", "ok-c-1", "--ticket", tk)); self.assertEqual(lrun(twt, f"{tag}-2", *args), 0, tag); self.assertIn("REVIEW_MISSING", gcodes(twt, f"{tag}-2"), tag); (self.state_dir / f"{tag}-2").unlink(missing_ok=True)
        sf1.write_bytes(s_b); cf.write_bytes(c_b); lp.write_bytes(l_b); ex.write_bytes(e_b); ev_p.write_bytes(ev_b); (r / "a.txt").write_text("x\n"); [p.unlink(missing_ok=True) for p in (r / ".jstack/config.json", r / ".jstack/stages.md", self.contract.receipt_directory(r, self.state_dir) / "last-fail.json")]; self.assertEqual(self._stage(r, "ok-c-2", "resume", rid, "--from-session", "ok-c-1", "--ticket", tk).returncode, 0); self.assertFalse({"REVIEW_MISSING", "REVIEW_STALE"} & gcodes(r, "ok-c-2")); self.assertTrue({"VERIFY_EVIDENCE_MISSING", "LAND_COMMIT_MISSING", "ARCHIVE_EVIDENCE_MISSING"} <= gcodes(r, "ok-c-2")); self.assertNotEqual(self._stage(r, "ok-c-3", "resume", rid, "--from-session", "ok-c-1", "--ticket", tk).returncode, 0); self.assertEqual(sum(1 for ln in self._stage(r, "ok-c-2", "events").stdout.splitlines() if '"review_complete"' in ln), 1); self.assertEqual(lrun(r, "ok-c-2", "evidence", "recheck -> ok") + lrun(r, "ok-c-2", "enter", "land"), 0); self.assertFalse({"REVIEW_MISSING", "REVIEW_STALE"} & gcodes(r, "ok-c-2")); cf.write_text("---\ncontract_version: 1\n---\n## C\n- post\n"); lock_wt(r, cf, base_sha); self.assertIn("REVIEW_STALE", gcodes(r, "ok-c-2"))
        for tag, loc, lmd, want in (("ok-loc", True, None, False), ("dyn", False, None, True), ("emp", False, "", True)): rx, ridx, tkx = mk(tag, local_tk=loc, lock_md=lmd); self.assertEqual(lrun(rx, f"{tag}-2", "resume", ridx, "--from-session", f"{tag}-1", "--ticket", tkx), 0); self.assertIs("REVIEW_MISSING" in gcodes(rx, f"{tag}-2"), want, tag)


if __name__ == "__main__":
    unittest.main()
