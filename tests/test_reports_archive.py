from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

from _harness import FLOW_BUILT, JSTACK, PROMPT_SH, REPO, STAGE_SH, IsolatedEnv, bash_exe, init_git_repo, run_cmd

REPORT = "## 目标\n整理运行报告。\n\n## 状态\nPR-ready。\n\n## 改动\n归档并发布报告。\n\n## 需要你处理\n无。\n"
PR_URL = "https://github.com/example/repo/pull/7"
SINK = FLOW_BUILT / "skills/archive/gbrain_sink.py"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

args, method, endpoint, skip = sys.argv[1:], "GET", "", False
if "-X" in args: method = args[args.index("-X") + 1]
host = args[args.index("--hostname") + 1] if "--hostname" in args else ""
for it in args[1:]:
    if skip: skip = False; continue
    if it in {"--hostname", "-X", "--method", "--input"}: skip = True
    elif not it.startswith("-"): endpoint = it; break
body = sys.stdin.read() if "--input" in args else ""
log = Path(os.environ["GH_FIXTURE_LOG"])
reqs = [json.loads(ln) for ln in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
archived, rid = False, os.environ.get("GH_FIXTURE_RUN_ID", "")
if rid:
    res = subprocess.run([os.environ["GH_FIXTURE_CLI"], "runs", "--json"], cwd=os.environ["GH_FIXTURE_REPO"], env=os.environ.copy(), text=True, capture_output=True)
    if res.returncode == 0:
        archived = any((row := json.loads(ln)).get("run_id") == rid and isinstance(row.get("report"), str) for ln in res.stdout.splitlines())
fail_m = os.environ.get("GH_FIXTURE_FAIL_MATCH", "")
failed = bool(fail_m and fail_m in endpoint and method == os.environ.get("GH_FIXTURE_FAIL_METHOD", "POST"))
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"method": method, "host": host, "endpoint": endpoint, "argv": args, "input": body, "archived_before_publish": archived, "failed": failed}, ensure_ascii=False) + "\n")
if failed: print("fixture GitHub failure", file=sys.stderr); raise SystemExit(1)
if endpoint == "/user" and method == "GET": resp = {"login": "fixture"}
elif endpoint.startswith("repos/example/repo/issues/") and method == "GET":
    resp = [{"body": json.loads(it["input"]).get("body", "")} for it in reqs if it["method"] == "POST" and it["endpoint"] == endpoint and not it["failed"]]
elif endpoint.endswith("repos/example/repo/pulls/7") and method == "GET":
    patches = [it for it in reqs if it["method"] == "PATCH" and it["endpoint"].endswith("repos/example/repo/pulls/7")]
    resp = {"title": "Fixture pull request", "body": json.loads(patches[-1]["input"]).get("body", "") if patches else "Existing PR description.\n"}
elif endpoint.endswith("repos/example/repo/pulls/7") and method == "PATCH": resp = json.loads(body)
elif endpoint.endswith("repos/example/repo/issues/60/comments") and method == "POST": resp = {"id": 600, "body": json.loads(body).get("body", "")}
else: resp = []
print(json.dumps([resp] if "--slurp" in args else resp, ensure_ascii=False))
'''


class FlowReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-rep-")
        self.addCleanup(self.iso.cleanup)
        self.gh_log = self.iso.base / "gh-requests.jsonl"
        self.iso.write_shim("gh", FAKE_GH)
        self.repo = self.make_repo("target", github=True)
        self.env = self.iso.env({"GH_FIXTURE_LOG": str(self.gh_log), "GH_FIXTURE_CLI": str(JSTACK), "GH_FIXTURE_REPO": str(self.repo)})

    def make_repo(self, name: str, *, github: bool) -> Path:
        repo = self.iso.base / name
        (repo / ".jstack").mkdir(parents=True); (repo / "docs/agents/tickets").mkdir(parents=True)
        cfg = {"tracker": {"type": "github"}} if github else {"tracker": {"type": "local", "local_dir": "docs/agents/tickets"}}
        (repo / ".jstack/config.json").write_text(json.dumps(cfg), encoding="utf-8")
        init_git_repo(repo)
        if github:
            run_cmd(["git", "-C", str(repo), "remote", "add", "origin", f"https://github.com/example/{'other' if name == 'other' else 'repo'}.git"])
        (repo / "jstack").write_text(f"#!/usr/bin/env bash\nexec \"{JSTACK}\" \"$@\"\n", encoding="utf-8")
        (repo / "jstack").chmod(0o755)
        run_cmd(["git", "-C", str(repo), "add", "."]); run_cmd(["git", "-C", str(repo), "commit", "-qm", "fixture"])
        return repo

    def stage(self, sid: str, *args: str, repo: Path | None = None, extra_env: dict[str, str] | None = None, input_text: str | None = None):
        return run_cmd([bash_exe(), str(STAGE_SH), *args], cwd=repo or self.repo, env={**self.env, "JSTACK_SESSION_ID": sid, **(extra_env or {})}, input=input_text)

    def cli(self, *args: str, repo: Path | None = None, extra_env: dict[str, str] | None = None):
        return run_cmd(["./jstack", *args], cwd=repo or self.repo, env={**self.env, **(extra_env or {})})

    def start_run(self, sid: str, *, ticket: str | None = None, with_pr: bool = False, repo: Path | None = None, pr_url: str = PR_URL) -> str:
        t = repo or self.repo
        args = ["start", "--size", "M", *(["--ticket", ticket] if ticket else []), "execute,verify,land" if with_pr else "execute,verify"]
        self.assertEqual(self.stage(sid, *args, repo=t).returncode, 0)
        for step in (("default", "choose stable scope -> requested"), ("enter", "verify"), ("evidence", "./check -> passed")):
            self.assertEqual(self.stage(sid, *step, repo=t).returncode, 0)
        if with_pr:
            head = run_cmd(["git", "-C", str(t), "rev-parse", "HEAD"]).stdout.strip()
            bare = t.parent / f"{t.name}.remote.git"
            if not bare.exists(): run_cmd(["git", "clone", "-q", "--bare", str(t), str(bare)])
            run_cmd(["git", "-C", str(bare), "update-ref", "refs/pull/7/head", head])
            rurl = run_cmd(["git", "-C", str(t), "remote", "get-url", "origin"]).stdout.strip()
            run_cmd(["git", "-C", str(t), "config", f"url.file://{bare}.insteadOf", rurl])
            for step in (("enter", "land"), ("land", "commit", head), ("land", "pr", pr_url)):
                self.assertEqual(self.stage(sid, *step, repo=t).returncode, 0)
        rows = self.run_rows(t)
        m = [r for r in rows if r["status"] == "unfinished" and (ticket is None or r.get("ticket") == ticket)]
        self.assertEqual(len(m), 1, rows)
        return str(m[0]["run_id"])

    def run_rows(self, repo: Path | None = None) -> list[dict[str, object]]:
        res = self.cli("runs", "--json", "--repo", str(repo or self.repo))
        self.assertEqual(res.returncode, 0, res.stderr)
        return [json.loads(ln) for ln in res.stdout.splitlines()]

    def request_rows(self) -> list[dict[str, object]]:
        return [json.loads(ln) for ln in self.gh_log.read_text(encoding="utf-8").splitlines()] if self.gh_log.exists() else []

    def publish(self, sid: str, run_id: str, *, report: str = REPORT, repo: Path | None = None, extra_env: dict[str, str] | None = None):
        return self.stage(sid, "end", "--report-file", "-", repo=repo, extra_env={"GH_FIXTURE_RUN_ID": run_id, **(extra_env or {})}, input_text=report)

    def row(self, run_id: str, repo: Path | None = None) -> dict[str, object]:
        return next(r for r in self.run_rows(repo) if r["run_id"] == run_id)

    def test_restart_only_preserves_matching_identity(self) -> None:
        sid = "same-owner"
        self.start_run(sid, ticket="#60")
        current = self.iso.state_dir / sid
        saved = current.read_bytes()
        for issue, size, ok in (("#60", "M", True), ("#61", "M", False), ("#60", "L", False)):
            res = self.stage(sid, "start", "--ticket", issue, "--size", size, "execute,verify")
            self.assertEqual(res.returncode == 0, ok, res.stderr)
            self.assertEqual(current.read_bytes(), saved)
        for env in ({"JSTACK_SIZE": "L"}, {"JSTACK_TICKET": "#61"}):
            self.assertNotEqual(self.stage(sid, "start", "execute,verify", extra_env=env).returncode, 0)
            self.assertEqual(current.read_bytes(), saved)

    def test_two_tickets_latest_per_ticket_and_retry(self) -> None:
        sid = "epic"
        rid = self.start_run(sid, ticket="#60")
        for ref, result in (("#61", "second"), ("#60", "first-rechecked")):
            for step in (("enter", "execute", "--ticket", ref), ("enter", "verify"), ("evidence", result)):
                self.assertEqual(self.stage(sid, *step).returncode, 0)
        self.assertEqual(self.publish(sid, rid).returncode, 0)
        row = self.row(rid)
        self.assertCountEqual(row["evidence"], ["verify first-rechecked", "verify second"])
        self.assertEqual(self.cli("report", rid).returncode, 0)
        posts = [r for r in self.request_rows() if r["method"] == "POST"]
        self.assertEqual(len(posts), 2)
        for num, own, other in (("60", "first-rechecked", "second"), ("61", "second", "first-rechecked")):
            body = next(json.loads(p["input"])["body"] for p in posts if p["endpoint"].endswith(f"issues/{num}/comments"))
            self.assertIn(f"[#{num}] {own}", body)
            self.assertNotIn(other, body)
            self.assertNotIn("./check", body)

    def test_multi_local_only_write_tracked_on_explicit_report(self) -> None:
        repo = self.make_repo("epic-local", github=False)
        first, second = ("docs/agents/tickets/" + t for t in ("01.md", "02.md"))
        for ref in (first, second): (repo / ref).write_text("# Local ticket\n")
        run_cmd(["git", "add", "."], cwd=repo)
        run_cmd(["git", "commit", "-qm", "local tickets"], cwd=repo)
        sid = "local-report"
        rid = self.start_run(sid, ticket=first, repo=repo)
        for step in (("enter", "execute", "--ticket", second), ("enter", "verify"), ("evidence", "build -> ok")):
            self.assertEqual(self.stage(sid, *step, repo=repo).returncode, 0)
        end = self.publish(sid, rid, repo=repo)
        self.assertEqual(end.returncode, 0, end.stderr)
        self.assertIn(f"./jstack report {rid}", end.stdout)
        self.assertEqual(run_cmd(["git", "status", "--porcelain"], cwd=repo).stdout, "")
        for _ in range(2): self.assertEqual(self.cli("report", rid, repo=repo).returncode, 0)
        self.assertIn("./check -> passed", (repo / first).read_text())
        self.assertIn("build -> ok", (repo / second).read_text())
        for ref in (first, second): self.assertEqual((repo / ref).read_text().count("## 验证"), 1)

    def test_resolved_question_keeps_count_but_not_needs_human(self) -> None:
        sid = "resolved-question"
        rid = self.start_run(sid)
        self.assertEqual(self.stage(sid, "ask", "Which format?").returncode, 0)
        self.assertTrue(self.row(rid)["needs_human"])
        self.assertEqual(self.stage(sid, "answer", "Which format?", "JSON").returncode, 0)
        self.assertFalse(self.row(rid)["needs_human"])
        self.assertEqual(self.publish(sid, rid).returncode, 0)
        row = self.row(rid)
        self.assertEqual((row["status"], row["asks"], row["needs_human"]), ("completed", 1, False))

    def test_end_archives_then_publishes_and_idempotent_retry(self) -> None:
        rid = self.start_run("report-normal", ticket="#60", with_pr=True)
        self.assertEqual(self.publish("report-normal", rid).returncode, 0)
        row = self.row(rid)
        self.assertEqual((row["report"], row["status"], row["prs"]), (REPORT, "completed", [PR_URL]))
        reqs = self.request_rows()
        self.assertTrue(reqs and all(i["archived_before_publish"] for i in reqs))
        post = next(i for i in reqs if i["method"] == "POST" and i["endpoint"].endswith("issues/60/comments"))
        for txt in ("## 运行摘要", "## 验证", "## 默认决定", rid): self.assertIn(txt, json.loads(post["input"])["body"])
        patch = next(i for i in reqs if i["method"] == "PATCH" and i["endpoint"].endswith("pulls/7"))
        for txt in ("Existing PR description.", "## 目标", "## 验证", "./check -> passed", "choose stable scope -> requested"):
            self.assertIn(txt, json.loads(patch["input"])["body"])
        self.assertFalse(any(i["endpoint"].endswith("/user") for i in reqs))

        # Retry is idempotent; no duplicate issue comments or duplicate sections
        self.assertEqual(self.cli("report", rid, extra_env={"GH_FIXTURE_RUN_ID": rid}).returncode, 0)
        reqs2 = self.request_rows()
        self.assertEqual(sum(1 for i in reqs2 if i["method"] == "POST" and i["endpoint"].endswith("issues/60/comments")), 1)
        last_patch = [i for i in reqs2 if i["method"] == "PATCH" and i["endpoint"].endswith("pulls/7")][-1]
        self.assertEqual(json.loads(last_patch["input"])["body"].count("## 验证"), 1)

    def test_publish_failure_keeps_archive_and_retry_from_any_dir(self) -> None:
        rid = self.start_run("report-failure", ticket="#60", with_pr=True)
        failed = self.publish("report-failure", rid, extra_env={"GH_FIXTURE_FAIL_MATCH": "/pulls/7", "GH_FIXTURE_FAIL_METHOD": "PATCH"})
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.row(rid)["report"], REPORT)
        before = len(self.request_rows())
        other = self.make_repo("other", github=True)
        retry = self.cli("report", rid, repo=other, extra_env={"GH_FIXTURE_RUN_ID": rid, "JSTACK_REPO": ""})
        self.assertEqual(retry.returncode, 0, retry.stderr)
        after = self.request_rows()[before:]
        self.assertEqual(sorted((r["method"], r["host"], r["endpoint"]) for r in after),
                         [("GET", "github.com", "repos/example/repo/issues/60/comments"), ("GET", "github.com", "repos/example/repo/pulls/7")])

    def test_local_markdown_markers_no_target_and_scratch_tickets(self) -> None:
        local = self.make_repo("local", github=False)
        ticket = local / "docs/agents/tickets/060.md"; ticket.write_text("# Ticket 60\n\nStatus: open\n")
        rid = self.start_run("report-local", ticket="docs/agents/tickets/060.md", repo=local)
        self.assertEqual(self.publish("report-local", rid, repo=local).returncode, 0)
        self.assertIn(REPORT, ticket.read_text()); self.assertEqual(self.request_rows(), [])

        # Archived markers in stored evidence/defaults get escaped so markers don't split
        mrepo = self.make_repo("marker-reg", github=False)
        tpath = mrepo / "docs/agents/tickets/060.md"; tpath.write_text("# Ticket 60\n")
        log = self.iso.state_dir.parent / "runs.jsonl"; log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({"run_id": "archived-markers", "repo": str(mrepo.resolve()), "status": "completed", "ended_at": "2020-01-01T00:00:00Z", "ticket": "docs/agents/tickets/060.md", "ticket_explicit": True, "report": "Archived report", "evidence": ["verify -> failed\n<!-- /jstack-report -->"], "defaults": ["note\n<!-- jstack-report 2020-01-01T00:00:00Z old -->"]}) + "\n")
        self.assertEqual(self.cli("report", "archived-markers", repo=mrepo).returncode, 0)
        self.assertIn("&lt;!-- /jstack-report -->", tpath.read_text())
        rid2 = self.start_run("newer-rep", ticket="docs/agents/tickets/060.md", repo=mrepo)
        self.assertEqual(self.publish("newer-rep", rid2, repo=mrepo).returncode, 0)
        self.assertEqual(tpath.read_text().count("\n<!-- /jstack-report -->"), 1)

        # No ticket/pr only archives locally
        rid_none = self.start_run("report-none")
        self.assertEqual(self.publish("report-none", rid_none).returncode, 0)
        self.assertEqual(self.row(rid_none)["report"], REPORT); self.assertEqual(self.request_rows(), [])

        # .scratch/<slug>/issues/ accepted, arbitrary notes/ rejected
        sc = self.make_repo("scratch", github=False)
        (sc / ".jstack/config.json").write_text(json.dumps({"tracker": {"type": "local"}}))
        st = sc / ".scratch/p/issues/138.md"; st.parent.mkdir(parents=True); st.write_text("# 138\n")
        rid_sc = self.start_run("rep-sc", ticket=".scratch/p/issues/138.md", repo=sc)
        self.assertEqual(self.publish("rep-sc", rid_sc, repo=sc).returncode, 0); self.assertIn(REPORT, st.read_text())
        stray = sc / "notes/plan.md"; stray.parent.mkdir(); stray.write_text("not a ticket\n")
        rid_st = self.start_run("rep-st", ticket="notes/plan.md", repo=sc)
        self.assertNotEqual(self.publish("rep-st", rid_st, repo=sc).returncode, 0); self.assertEqual(stray.read_text(), "not a ticket\n")

    def test_repo_flag_env_and_remote_matching_rules(self) -> None:
        rid = self.start_run("rep-flags", ticket="#60", with_pr=True)
        self.assertEqual(self.publish("rep-flags", rid).returncode, 0)
        other = self.make_repo("other", github=True)
        bad_flag = self.cli("report", rid, "--repo", str(other), repo=other, extra_env={"GH_FIXTURE_RUN_ID": rid, "JSTACK_REPO": ""})
        self.assertNotEqual(bad_flag.returncode, 0); self.assertIn("另一个仓库", bad_flag.stderr)
        sub_ok = self.cli("report", rid, "--repo", str(self.repo / "docs"), extra_env={"GH_FIXTURE_RUN_ID": rid, "JSTACK_REPO": ""})
        self.assertEqual(sub_ok.returncode, 0, sub_ok.stderr)
        before = len(self.request_rows())
        env_ok = self.cli("report", rid, repo=other, extra_env={"GH_FIXTURE_RUN_ID": rid, "JSTACK_REPO": str(other)})
        self.assertEqual(env_ok.returncode, 0); self.assertTrue(all(r["host"] == "github.com" for r in self.request_rows()[before:]))

        # GitHub Enterprise + trailing slash
        ent = self.make_repo("ent", github=True)
        run_cmd(["git", "-C", str(ent), "remote", "set-url", "origin", "https://ghe.example.test/example/repo/"])
        self.gh_log.unlink(missing_ok=True)
        rid_e = self.start_run("rep-ghe", ticket="#60", with_pr=True, repo=ent, pr_url="https://ghe.example.test/example/repo/pull/7")
        self.assertEqual(self.publish("rep-ghe", rid_e, repo=ent).returncode, 0)
        self.assertTrue(all(r["host"] == "ghe.example.test" for r in self.request_rows()))

        # Cross-host PR rejected without requests
        cross = self.make_repo("cross", github=True)
        run_cmd(["git", "-C", str(cross), "remote", "set-url", "origin", "https://ghe.example.test/example/repo.git"])
        self.gh_log.unlink(missing_ok=True)
        rid_c = self.start_run("rep-cross", with_pr=True, repo=cross)
        bad_c = self.publish("rep-cross", rid_c, repo=cross)
        self.assertNotEqual(bad_c.returncode, 0); self.assertIn("报告只发往当前仓库", bad_c.stderr); self.assertEqual(self.request_rows(), [])

        # Bad remote shapes / unknown host rejected without falling back to local ticket
        for idx, (url, err_sub) in enumerate([
            ("https://forge.example.com/repo.git", "认不出远端地址"),
            ("git@forge.example.com:repo.git", "认不出远端地址"),
            ("git@internal_forge:owner/repo", "认不出远端地址"),
            ("git@代码.example.com:owner/repo.git", "认不出远端地址"),
            ("https://git.example.test/example/repo/", "没有对应的 tracker"),
        ]):
            r = self.make_repo(f"bad-{idx}", github=True)
            run_cmd(["git", "-C", str(r), "remote", "set-url", "origin", url])
            (r / ".jstack/config.json").write_text("{}\n")
            tp = r / "docs/agents/tickets/060.md"; tp.write_text("# 60\n")
            rid_b = self.start_run(f"rep-b-{idx}", ticket="docs/agents/tickets/060.md", repo=r)
            res = self.publish(f"rep-b-{idx}", rid_b, repo=r)
            self.assertNotEqual(res.returncode, 0); self.assertIn(err_sub, res.stderr); self.assertEqual(tp.read_text(), "# 60\n")

        # Renamed origin (upstream only) rejected; local bare path auto-publishes to local ticket
        no_org = self.make_repo("no-orig", github=True); run_cmd(["git", "-C", str(no_org), "remote", "rename", "origin", "upstream"])
        (no_org / ".jstack/config.json").write_text("{}\n"); tp2 = no_org / "docs/agents/tickets/060.md"; tp2.write_text("# 60\n")
        bad_no = self.publish("rep-no", self.start_run("rep-no", ticket="docs/agents/tickets/060.md", repo=no_org), repo=no_org)
        self.assertNotEqual(bad_no.returncode, 0); self.assertIn("upstream", bad_no.stderr)

        loc_org = self.make_repo("loc-org", github=False); (loc_org / ".jstack/config.json").write_text("{}\n")
        bare = self.iso.base / "loc-org.git"; run_cmd(["git", "clone", "-q", "--bare", str(loc_org), str(bare)])
        run_cmd(["git", "-C", str(loc_org), "remote", "add", "origin", str(bare)])
        tp3 = loc_org / "docs/agents/tickets/060.md"; tp3.write_text("# 60\n")
        self.assertEqual(self.publish("rep-loc", self.start_run("rep-loc", ticket="docs/agents/tickets/060.md", repo=loc_org), repo=loc_org).returncode, 0)
        self.assertIn(REPORT, tp3.read_text())


class ArchiveMemoryAndAdrTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-adr-")
        self.addCleanup(self.iso.cleanup)

    def test_gbrain_sink_default_precedence_and_degrade(self) -> None:
        repo = self.iso.base / "offline"; init_git_repo(repo)
        sentinel = self.iso.base / "gbrain-called"
        self.iso.write_shim("gbrain", f"#!/bin/sh\necho \"$*\" >> {str(sentinel)!r}\nexit 99\n")
        env = self.iso.env({"JSTACK_REPO": str(repo)})
        st = run_cmd([sys.executable, "-IB", str(SINK), "status", "--repo", str(repo), "--json"], env=env)
        self.assertEqual(json.loads(st.stdout), {"enabled": False, "source": "default"})
        wr = run_cmd([sys.executable, "-IB", str(SINK), "write", "--repo", str(repo), "--slug", "project/x/state", "--stdin"], env=env, input="# State\n")
        self.assertEqual(wr.returncode, 0); self.assertEqual(wr.stderr.strip(), ""); self.assertIn("已跳过 gbrain 写回", wr.stdout)
        self.assertFalse(sentinel.exists())

        # Full execute -> verify -> archive -> end offline with gbrain omitted
        env["JSTACK_SESSION_ID"] = "sid-off-arch"
        for args in (["start", "execute,verify,archive"], ["enter", "verify"], ["evidence", "pytest -> ok"], ["enter", "archive"], ["evidence", "skipped"], ["end"]):
            self.assertEqual(run_cmd([bash_exe(), str(STAGE_SH), *args], cwd=repo, env=env).returncode, 0)
        self.assertFalse(sentinel.exists())

        # Two-level precedence and prompt injection (<= 3 lines steady)
        (repo / ".jstack").mkdir(parents=True, exist_ok=True); rcfg = repo / ".jstack/config.json"
        for idx, (u_d, r_d, exp_en, exp_src) in enumerate([(None, None, False, "default"), ({"memory": {"gbrain": True}}, None, True, "user"),
                                                             ({"memory": {"gbrain": True}}, {"memory": {"gbrain": False}}, False, "repo"), ({"memory": {"gbrain": False}}, {"memory": {"gbrain": True}}, True, "repo")]):
            self.iso.user_cfg.unlink(missing_ok=True); rcfg.unlink(missing_ok=True)
            if u_d is not None: self.iso.user_cfg.write_text(json.dumps(u_d))
            if r_d is not None: rcfg.write_text(json.dumps(r_d))
            res = run_cmd([sys.executable, "-IB", str(SINK), "status", "--repo", str(repo), "--json"], env=env)
            self.assertEqual(json.loads(res.stdout), {"enabled": exp_en, "source": exp_src})
            sid = f"sid-prec-{idx}"; penv = {**env, "JSTACK_SESSION_ID": sid}
            run_cmd([bash_exe(), str(STAGE_SH), "start", "execute,verify"], cwd=repo, env=penv)
            p1 = run_cmd([bash_exe(), str(PROMPT_SH)], cwd=repo, env=penv, input=json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": "hi"}))
            p2 = run_cmd([bash_exe(), str(PROMPT_SH)], cwd=repo, env=penv, input=json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": "hi"}))
            self.assertLessEqual(len(p2.stdout.splitlines()), 3)
            self.assertEqual("gbrain=true" in p1.stdout, exp_en); self.assertEqual("gbrain=true" in p2.stdout, exp_en)

        # Explicit enabled calls get+put with revision and degrades cleanly on failure
        log = self.iso.base / "gbrain.log"
        self.iso.write_shim("gbrain", f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
Path({str(log)!r}).open("a").write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ["get", "--json"]: print(json.dumps({{"revision": "rev-123"}})); raise SystemExit(0)
if sys.argv[1:2] == ["put"]:
    assert sys.argv[sys.argv.index("--expected-revision") + 1] == "rev-123"
    if os.environ.get("MOCK_FAIL") == "1": print("locked", file=sys.stderr); raise SystemExit(2)
    print(json.dumps({{"status": "committed"}})); raise SystemExit(0)
raise SystemExit(1)
""")
        ok = run_cmd([sys.executable, "-IB", str(SINK), "write", "--repo", str(repo), "--slug", "project/x/state", "--stdin"], env=env, input="# state\n")
        self.assertEqual(ok.returncode, 0); self.assertIn("已写回 gbrain：project/x/state", ok.stdout)
        fl = run_cmd([sys.executable, "-IB", str(SINK), "write", "--repo", str(repo), "--slug", "project/x/state", "--stdin"], env={**env, "MOCK_FAIL": "1"}, input="# state\n")
        self.assertEqual(fl.returncode, 0); self.assertIn("按降级规则打印待保存页面", fl.stdout); self.assertIn("# state\n", fl.stdout)

    def test_doctor_adr_watermark_and_archive_exclusion(self) -> None:
        repo = self.iso.base / "adr-repo"; init_git_repo(repo)
        adr = repo / "docs/adr"; adr.mkdir(parents=True)
        for i in range(1, 51): (adr / f"{i:04d}-d.md").write_text(f"# ADR {i}\n")
        env = self.iso.env({"JSTACK_REPO": str(repo)})
        self.assertNotIn("活跃 ADR 水位提醒", run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=env).stderr)
        (adr / "0051-d.md").write_text("# ADR 51\n")
        r51 = run_cmd([str(JSTACK), "doctor", "--repo", str(repo), "--json"], env=env)
        self.assertEqual(r51.returncode, 0); json.loads(r51.stdout)
        self.assertIn("活跃 ADR 水位提醒：docs/adr 下有 51 篇活跃 ADR（阈值 50）", r51.stderr)
        (adr / "archive").mkdir()
        for i in range(1, 6): (adr / f"{i:04d}-d.md").rename(adr / f"archive/{i:04d}-d.md")
        self.assertNotIn("活跃 ADR 水位提醒", run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=env).stderr)
        cust = repo / "arch/dec"; cust.mkdir(parents=True)
        for i in range(1, 5): (cust / f"{i:04d}-c.md").write_text(f"# C {i}\n")
        (repo / ".jstack").mkdir(exist_ok=True); (repo / ".jstack/config.json").write_text(json.dumps({"domain_docs": {"adr": "arch/dec", "adr_max": 3}}))
        self.assertIn("arch/dec 下有 4 篇活跃 ADR（阈值 3）", run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=env).stderr)
