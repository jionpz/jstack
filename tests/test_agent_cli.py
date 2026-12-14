"""Exercise the public agent CLI against the real run ledger in temporary worktrees."""
from concurrent.futures import ThreadPoolExecutor
import json
import unittest

from _harness import IsolatedEnv, JSTACK, init_git_repo, run_cmd


class AgentCliTests(unittest.TestCase):
    def setUp(self):
        self.iso = IsolatedEnv()
        self.addCleanup(self.iso.cleanup)
        self.repo = self.iso.base / "repo"
        init_git_repo(self.repo)
        self.env = self.iso.env()

    def cli(self, *argv, cwd=None, stdin=None, env=None):
        return run_cmd([str(JSTACK), *argv], cwd=cwd or self.repo, input=stdin,
                       env={**self.env, **(env or {})}, keep_env=False)

    def reply(self, *argv, rc=0, **options):
        proc = self.cli(*argv, **options)
        self.assertEqual(proc.returncode, rc, (proc.stderr, proc.stdout))
        value = json.loads(proc.stdout)
        self.assertEqual(value["version"], 1)
        self.assertEqual(value["status"], "error" if rc else "ok")
        self.assertNotIn("Traceback", proc.stderr)
        return value

    def run_stage(self, *argv, session="one"):
        proc = self.cli("run", "--session", session, *argv)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def finding(self):
        self.run_stage("start", "--ticket", "#17", "execute,review")
        self.run_stage("enter", "review")
        self.run_stage("review", "finding", "F1", "示例缺返回值")
        self.run_stage("review", "complete", "已审查，待处置 F1")
        return json.loads(self.run_stage("status", "--json"))["run_id"]

    def test_discovery_to_resolution_without_session_or_source(self):
        self.assertIn("schema", self.cli("--help").stdout)
        catalog = self.reply("schema")["data"]["operations"]
        self.assertEqual({op["operation"]: op["effect"] for op in catalog},
                         {"run.list": "read", "run.status": "read", "review.resolve": "write"})
        schema = self.reply("schema", "review.resolve")["data"]
        self.assertEqual(schema["input_schema"]["properties"]["outcome"]["enum"], ["fixed", "dismissed"])
        self.assertIn("output_schema", schema)
        self.assertEqual(self.reply("runs", "--format", "agent-v1")["data"]["runs"], [])
        self.finding()
        missing = self.reply("call", "run.status", rc=2)
        self.assertEqual(missing["error"]["code"], "RUN_CONTEXT_REQUIRED")

        def follow(action, **fields):
            self.assertEqual(set(action["requires"]), set(fields))
            args = {**action["arguments"], **fields}
            return self.reply("call", action["operation"], "-", stdin=json.dumps(args))

        runs = follow(missing["next_actions"][0])
        status = follow(runs["next_actions"][0])
        self.assertEqual(status["data"]["gate"], "blocked")
        self.assertEqual(status["data"]["blockers"], [{"code": "REVIEW_FINDING_OPEN", "finding_id": "F1",
                                                      "message": "示例缺返回值"}])
        # A real fix changes the reviewed tree. Resolving the finding alone cannot renew that review.
        (self.repo / "README.md").write_text("example returns 42\n")
        result = follow(status["next_actions"][0], outcome="fixed", reason='补上返回值 "42"')
        stale = follow(result["next_actions"][0])
        self.assertEqual([b["code"] for b in stale["data"]["blockers"]], ["REVIEW_STALE"])
        self.assertTrue(any("review complete" in c for c in stale["data"]["recovery"]["commands"]))
        self.run_stage("review", "complete", "复核示例返回 42")
        renewed = follow(result["next_actions"][0])
        self.assertEqual((renewed["data"]["gate"], renewed["data"]["ci_status"]), ("satisfied", "unobserved"))

    def test_bad_input_has_one_json_error_and_no_writes(self):
        rid = self.finding()
        values = {"run_id": rid, "finding_id": "F1", "outcome": "fixed", "reason": "已复核"}
        def snapshot():
            return {p: p.read_bytes() for p in self.iso.state_dir.parent.rglob("*") if p.is_file()}
        before = snapshot()
        for raw, code, field in [
            ("{", "INVALID_JSON", None), ('{"reason":"a","reason":"b"}', "INVALID_JSON", "reason"),
            ("[]", "INVALID_ARGUMENT", None), ('{"reason":NaN}', "INVALID_JSON", None),
            (json.dumps({k: v for k, v in values.items() if k != "reason"}), "MISSING_ARGUMENT", "reason"),
            (json.dumps({**values, "reason": " \t"}), "INVALID_ARGUMENT", "reason"),
            (json.dumps({**values, "outcome": "resolved"}), "INVALID_ARGUMENT", "outcome"),
            (json.dumps({**values, "finding_id": "F1\n"}), "INVALID_ARGUMENT", "finding_id"),
            (json.dumps({**values, "run_id": ".."}), "INVALID_ARGUMENT", "run_id"),
            (json.dumps({**values, "unknown": 3}), "UNKNOWN_ARGUMENT", "unknown"),
        ]:
            with self.subTest(code=code, raw=raw):
                error = self.reply("call", "review.resolve", raw, rc=2)["error"]
                self.assertEqual((error["code"], error.get("field")), (code, field))
                self.assertEqual(error["schema_argv"], ["jstack", "schema", "review.resolve"])
        self.assertEqual(self.reply("schema", "run.missing", rc=2)["error"]["code"], "UNKNOWN_OPERATION")
        self.assertEqual(snapshot(), before)
        legacy = self.cli("run", "--run", rid, "evidence", "literal suffix", "--format", "agent-v1")
        self.assertEqual(legacy.returncode, 0, legacy.stderr)
        self.assertIn("literal suffix --format agent-v1", self.run_stage("show"))

    def test_parallel_idempotent_resolution_and_conflict(self):
        rid = self.finding()
        argv = ["run", "--run", rid, "review", "resolution", "F1", "fixed", "复核通过", "--format", "agent-v1"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: self.reply(*argv), range(8)))
        self.assertTrue(all(reply == replies[0] for reply in replies))
        events = [json.loads(line) for line in self.cli("run", "events", "--run", rid).stdout.splitlines()]
        self.assertEqual(sum(e["event"] == "resolution" for e in events), 1)
        before = (self.iso.state_dir / "one").read_bytes()
        conflict = self.reply("call", "review.resolve", json.dumps({**replies[0]["data"], "outcome": "dismissed"}), rc=1)
        self.assertEqual(conflict["error"]["code"], "RESOLUTION_CONFLICT")
        self.assertEqual((self.iso.state_dir / "one").read_bytes(), before)
        # Simulate activation of a persisted snapshot whose matching event failed to append.
        log = self.iso.state_dir.parent / "runs/events" / (rid + ".jsonl")
        log.write_bytes(b"".join(log.read_bytes().splitlines(keepends=True)[:-1]))
        self.assertEqual(self.reply(*argv), replies[0])
        self.assertEqual([json.loads(line)["event"] for line in log.read_text().splitlines()].count("resolution"), 1)
        with log.open("a") as events:
            events.write("[]\n")
        self.assertEqual(self.reply(*argv, rc=1)["error"]["code"], "STATE_CORRUPT")

    def test_scope_legacy_snapshot_pause_and_multiple_runs(self):
        rid = self.finding()
        sf = self.iso.state_dir / "one"
        old = json.loads(sf.read_text())
        del old["worktree"]
        sf.write_text(json.dumps(old))
        self.run_stage("start", "investigate", session="two")
        subdir = self.repo / "nested"
        subdir.mkdir()
        listed = self.reply("call", "run.list", cwd=subdir)
        self.assertEqual(len(listed["data"]["runs"]), 2)
        self.assertEqual(listed["next_actions"], [])
        status_args = ["run", "--run", rid, "status", "--format", "agent-v1"]
        self.assertEqual(self.reply(*status_args, cwd=subdir)["data"]["run_id"], rid)
        other = self.iso.base / "sibling"
        res = run_cmd(["git", "worktree", "add", "-qb", "other", str(other)], cwd=self.repo, env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.reply("call", "run.list", cwd=other)["data"]["runs"], [])
        self.assertEqual(self.reply(*status_args, cwd=other, rc=1)["error"]["code"], "RUN_NOT_FOUND")
        resolve = ["call", "review.resolve", json.dumps({"run_id": rid, "finding_id": "F1", "outcome": "fixed", "reason": "复核通过"})]
        self.assertEqual(self.reply(*resolve, cwd=other, rc=1)["error"]["code"], "RUN_NOT_FOUND")
        self.run_stage("ask", "采用新的返回值吗？")
        paused = self.reply(*status_args)
        self.assertIn("NEEDS_HUMAN_ASK", [b["code"] for b in paused["data"]["blockers"]])
        self.assertEqual(paused["next_actions"], [])
        self.assertEqual(self.reply(*resolve, rc=1)["error"]["code"], "NEEDS_HUMAN_ASK")
        self.run_stage("enter", "execute")
        self.assertIn("NEEDS_HUMAN_ASK", [b["code"] for b in self.reply(*status_args)["data"]["blockers"]])
        self.run_stage("answer", "采用新的返回值吗？", "保留原值")
        self.assertEqual(self.reply(*resolve, rc=1)["error"]["code"], "WRONG_STAGE")
        sf.write_text(json.dumps({**old, "evidence": 3}))
        self.assertEqual(self.reply(*status_args, rc=1)["error"]["code"], "STATE_CORRUPT")
        old["review"]["resolutions"]["F1"] = None
        sf.write_text(json.dumps(old))
        self.assertEqual(self.reply(*status_args, rc=1)["error"]["code"], "STATE_CORRUPT")
        sf.write_text("{")
        self.assertEqual(self.reply("call", "run.status", env={"JSTACK_SESSION_ID": "one"}, rc=1)["error"]["code"], "STATE_CORRUPT")

    def test_legacy_recovery_names_open_findings_on_an_unchanged_tree(self):
        self.run_stage("start", "review")
        for fid in ("R2", "R5"):
            self.run_stage("review", "finding", fid, "需要检查")
        self.run_stage("review", "complete", "已经检查")
        view = json.loads(self.run_stage("status", "--json"))
        self.assertEqual(view["reason_codes"], ["REVIEW_FINDING_OPEN"])
        self.assertEqual([cmd.split()[3] for cmd in view["legal_next"]], ["R2", "R5"])
        self.assertEqual(self.cli("run", "--session", "one", "gate", "--json").returncode, 1)
