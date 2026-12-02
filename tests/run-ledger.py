"""Tests for Python event-sourced ledger (run_ledger.py, ./jstack run, and thin stage.sh)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
FLOW = REPO / "plugins/flow"
STAGE_SH = FLOW / "skills/route/stage.sh"
SRC_STAGE_SH = REPO / "src/flow/skills/route/stage.sh"
PROMPT_SH = FLOW / "hooks/prompt.sh"


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


class RunLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.state_root = self.base / "state-root"
        self.state_dir = self.state_root / "sessions"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def init_repo(self, name: str = "repo") -> Path:
        repo = self.base / name
        repo.mkdir(parents=True, exist_ok=True)
        for args in (
            ["git", "-C", str(repo), "init", "-q", "-b", "main"],
            ["git", "-C", str(repo), "config", "user.name", "Tester"],
            ["git", "-C", str(repo), "config", "user.email", "tester@example.invalid"],
        ):
            subprocess.run(args, check=True)
        (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
        return repo

    def run_cli(
        self,
        repo: Path,
        args: list[str],
        *,
        sid: str | None = "ledger-sid",
        subagent: str | None = None,
        use_jstack_run: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["JSTACK_STATE_DIR"] = str(self.state_dir)
        env["CLAUDE_PLUGIN_ROOT"] = str(FLOW)
        env.pop("JSTACK_REPO", None)
        env.pop("JSTACK_SUBAGENT_ID", None)
        for key in (
            "JSTACK_SESSION_ID",
            "PI_SESSION_ID",
            "CLAUDE_CODE_SESSION_ID",
            "CURSOR_CONVERSATION_ID",
            "CODEX_SESSION_ID",
            "WORKLOOP_SESSION_ID",
        ):
            env.pop(key, None)
        if sid:
            env["JSTACK_SESSION_ID"] = sid
        if subagent:
            env["JSTACK_SUBAGENT_ID"] = subagent
        cmd = [str(JSTACK), "run", *args] if use_jstack_run else [bash_exe(), str(STAGE_SH), *args]
        return subprocess.run(cmd, cwd=repo, env=env, text=True, capture_output=True, check=False)

    def test_full_lifecycle_events_and_done_archive(self) -> None:
        repo = self.init_repo("lifecycle")
        self.assertEqual(
            self.run_cli(repo, ["start", "--size", "M", "execute,verify,review,land"]).returncode, 0
        )
        (repo / "app.py").write_text("x = 2\n", encoding="utf-8")

        status_before = self.run_cli(repo, ["status", "--json"])
        self.assertEqual(status_before.returncode, 0, status_before.stderr)
        st = json.loads(status_before.stdout)
        self.assertTrue(st["active"])
        run_id = st["run_id"]
        self.assertFalse(st["ok"])

        self.assertEqual(self.run_cli(repo, ["enter", "verify"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["evidence", "pytest -> 1 passed"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["enter", "review"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["finding", "R1", "missing docstring"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["resolution", "R1", "dismissed", "internal helper"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["review", "complete", "clean after resolution"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["decision", "keep flat config -> simpler"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["ask", "Should we keep default timeout?"]).returncode, 0)

        prompt_res = subprocess.run(
            [bash_exe(), str(PROMPT_SH)],
            cwd=repo,
            env={
                **os.environ,
                "JSTACK_STATE_DIR": str(self.state_dir),
                "JSTACK_SESSION_ID": "ledger-sid",
                "CLAUDE_PLUGIN_ROOT": str(FLOW),
            },
            input=json.dumps({"session_id": "ledger-sid", "hook_event_name": "UserPromptSubmit", "prompt": "yes"}),
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertIn("当前阶段 review", prompt_res.stdout)

        self.assertEqual(self.run_cli(repo, ["enter", "land"]).returncode, 0)
        subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "update"], check=True)
        sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True, capture_output=True, check=True
        ).stdout.strip()
        self.assertEqual(self.run_cli(repo, ["land", "commit", sha]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["gate", "--json"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["end"]).returncode, 0)

        active_events = self.state_root / "runs/events" / f"{run_id}.jsonl"
        done_events = self.state_root / "runs/done" / f"{run_id}.jsonl"
        self.assertFalse(active_events.exists())
        self.assertTrue(done_events.is_file())

        events_cli = self.run_cli(repo, ["events", "--run", run_id], sid=None)
        self.assertEqual(events_cli.returncode, 0, events_cli.stderr)
        rows = [json.loads(line) for line in events_cli.stdout.splitlines() if line.strip()]
        event_names = [row["event"] for row in rows]
        self.assertEqual(
            event_names,
            [
                "start",
                "enter",
                "evidence",
                "enter",
                "finding",
                "resolution",
                "review_complete",
                "decision",
                "ask",
                "clear_ask",
                "enter",
                "commit",
                "end",
            ],
        )
        for row in rows:
            self.assertEqual(row["run_id"], run_id)
            self.assertEqual(row["session"], "ledger-sid")
            self.assertIn("ts", row)
            self.assertIn("tree", row)

    def test_subagent_explicit_run_targeting(self) -> None:
        repo = self.init_repo("subagent")
        self.assertEqual(self.run_cli(repo, ["start", "execute,verify"]).returncode, 0)
        run_id = json.loads(self.run_cli(repo, ["status", "--json"]).stdout)["run_id"]

        blocked_no_run = self.run_cli(repo, ["evidence", "worker -> pass"], subagent="worker-1")
        self.assertNotEqual(blocked_no_run.returncode, 0)
        self.assertIn("子代理", blocked_no_run.stderr)

        allowed_with_run = self.run_cli(
            repo,
            ["--run", run_id, "evidence", "worker scoped check -> ok"],
            sid=None,
            subagent="worker-1",
        )
        self.assertEqual(allowed_with_run.returncode, 0, allowed_with_run.stderr)

        blocked_lifecycle = self.run_cli(
            repo, ["--run", run_id, "enter", "verify"], sid=None, subagent="worker-1"
        )
        self.assertNotEqual(blocked_lifecycle.returncode, 0)

        missing_run = self.run_cli(
            repo, ["--run", "no-such-run", "evidence", "x -> y"], sid=None, subagent="worker-1"
        )
        self.assertNotEqual(missing_run.returncode, 0)

        rows = [json.loads(line) for line in self.run_cli(repo, ["events", "--run", run_id]).stdout.splitlines()]
        ev_rows = [r for r in rows if r["event"] == "evidence"]
        self.assertEqual(len(ev_rows), 1)
        self.assertEqual(ev_rows[0]["actor"], "worker-1")

    def test_concurrent_run_appends_and_control_char_safety(self) -> None:
        repo = self.init_repo("concurrent")
        self.assertEqual(self.run_cli(repo, ["start", "execute,verify"]).returncode, 0)
        self.assertEqual(self.run_cli(repo, ["enter", "verify"]).returncode, 0)
        run_id = json.loads(self.run_cli(repo, ["status", "--json"]).stdout)["run_id"]

        errors: list[str] = []

        def push_evidence(idx: int) -> None:
            text = f"worker-{idx}\x07\x1b[31m\t\n -> ok"
            res = self.run_cli(repo, ["--run", run_id, "evidence", text], sid=None, subagent=f"sub-{idx}")
            if res.returncode != 0:
                errors.append(res.stderr)

        threads = [threading.Thread(target=push_evidence, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

        ev_lines = (self.state_root / "runs/events" / f"{run_id}.jsonl").read_text(encoding="utf-8").splitlines()
        parsed = [json.loads(line) for line in ev_lines if line.strip()]
        ev_msgs = [row["text"] for row in parsed if row["event"] == "evidence"]
        self.assertEqual(len(ev_msgs), 8)
        for i in range(8):
            self.assertTrue(any(msg.startswith(f"worker-{i}\x07\x1b") for msg in ev_msgs))

        self.assertEqual(self.run_cli(repo, ["end"]).returncode, 0)
        runs_lines = (self.state_root / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(runs_lines), 1)
        self.assertEqual(len(json.loads(runs_lines[0])["evidence"]), 8)

    def test_stale_cleanup_removes_events_with_no_orphans(self) -> None:
        repo = self.init_repo("stale")
        self.assertEqual(self.run_cli(repo, ["start", "execute,verify"], sid="old-sid").returncode, 0)
        old_run_id = json.loads(self.run_cli(repo, ["status", "--json"], sid="old-sid").stdout)["run_id"]
        old_ts = time.time() - 8 * 86400
        for p in (
            self.state_dir / "old-sid",
            self.state_root / "runs/active/old-sid.json",
            self.state_root / "runs/events" / f"{old_run_id}.jsonl",
        ):
            os.utime(p, (old_ts, old_ts))

        orphan_ev = self.state_root / "runs/events/orphan-run.jsonl"
        orphan_ev.write_text('{"event":"start"}\n', encoding="utf-8")

        res = self.run_cli(repo, ["start", "execute,verify"], sid="fresh-sid")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("已清理 1 条过期或孤儿运行记录", res.stdout)
        self.assertFalse((self.state_dir / "old-sid").exists())
        self.assertFalse((self.state_root / "runs/active/old-sid.json").exists())
        self.assertFalse((self.state_root / "runs/events" / f"{old_run_id}.jsonl").exists())
        self.assertFalse(orphan_ev.exists())

    def test_stage_sh_is_thin_wrapper(self) -> None:
        lines = SRC_STAGE_SH.read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), 60)
        self.assertIn("run_ledger.py", "\n".join(lines))
        help_res = subprocess.run([bash_exe(), str(STAGE_SH), "--help"], text=True, capture_output=True, check=False)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("status [--json]", help_res.stdout)


if __name__ == "__main__":
    unittest.main()
