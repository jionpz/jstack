"""Table-driven gate matrix tests for #144 Phase 2."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
FLOW = REPO / "plugins/flow"
STAGE_SH = FLOW / "skills/route/stage.sh"
STOP_SH = FLOW / "hooks/stop.sh"
PROMPT_SH = FLOW / "hooks/prompt.sh"


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


class GateMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.state_dir = self.base / "state/sessions"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def init_repo(self, name: str = "repo", *, remote_url: str = "") -> Path:
        repo = self.base / name
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        (repo / "src/a").mkdir(parents=True)
        (repo / "src/b").mkdir(parents=True)
        (repo / "src/a/one.py").write_text("x = 1\n", encoding="utf-8")
        (repo / "src/b/two.py").write_text("y = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "init",
            ],
            check=True,
        )
        if remote_url:
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", remote_url], check=True)
        return repo

    def env_for(self, sid: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ)
        env["JSTACK_STATE_DIR"] = str(self.state_dir)
        env["JSTACK_SESSION_ID"] = sid
        env["CLAUDE_PLUGIN_ROOT"] = str(FLOW)
        env.pop("JSTACK_REPO", None)
        env.pop("JSTACK_SUBAGENT_ID", None)
        if extra:
            env.update(extra)
        return env

    def run_stage(
        self, repo: Path, sid: str, *args: str, cwd: Path | None = None, extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [bash_exe(), str(STAGE_SH), *args],
            cwd=cwd or repo,
            env=self.env_for(sid, extra_env),
            text=True,
            capture_output=True,
            check=False,
        )

    def run_stop(
        self, repo: Path, sid: str, payload: dict[str, object], cwd: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [bash_exe(), str(STOP_SH)],
            cwd=cwd or repo,
            env=self.env_for(sid),
            input=json.dumps({"session_id": sid, **payload}),
            text=True,
            capture_output=True,
            check=False,
        )

    def test_table_driven_gate_obligations(self) -> None:
        cases = [
            "rollback_clarify",
            "skip_without_enter_execute",
            "recheck_size_blocks_land_skip",
            "edit_invalidates_verify",
            "edit_invalidates_review_and_unresolved_finding",
        ]
        for name in cases:
            with self.subTest(case=name):
                repo = self.init_repo(name)
                sid = f"sid-{name}"
                if name == "rollback_clarify":
                    self.assertEqual(self.run_stage(repo, sid, "start", "clarify,execute,verify,review,land").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "enter", "execute").returncode, 0)
                    (repo / "src/a/one.py").write_text("x = 2\n", encoding="utf-8")
                    self.assertEqual(self.run_stage(repo, sid, "enter", "clarify").returncode, 0)
                    gate = self.run_stage(repo, sid, "gate", "--json")
                    self.assertEqual(gate.returncode, 1)
                    data = json.loads(gate.stdout)
                    self.assertFalse(data["ok"])
                    self.assertTrue(data["changed"])
                    joined = "\n".join(data["missing"])
                    for expected in ("verify", "review", "land"):
                        self.assertIn(expected, joined)

                elif name == "skip_without_enter_execute":
                    self.assertEqual(self.run_stage(repo, sid, "start", "clarify,execute,verify,land").returncode, 0)
                    (repo / "src/a/one.py").write_text("x = 3\n", encoding="utf-8")
                    end = self.run_stage(repo, sid, "end")
                    self.assertNotEqual(end.returncode, 0)
                    stop = self.run_stop(repo, sid, {"hook_event_name": "Stop", "stop_hook_active": False})
                    self.assertEqual(json.loads(stop.stdout)["decision"], "block")

                elif name == "recheck_size_blocks_land_skip":
                    self.assertEqual(
                        self.run_stage(repo, sid, "start", "execute,verify,land", "--recheck-size").returncode, 0
                    )
                    (repo / "src/a/one.py").write_text("x = 10\n", encoding="utf-8")
                    (repo / "src/b/two.py").write_text("y = 20\n", encoding="utf-8")
                    skip_land = self.run_stage(repo, sid, "enter", "land")
                    self.assertNotEqual(skip_land.returncode, 0)
                    self.assertIn("review", skip_land.stderr)

                elif name == "edit_invalidates_verify":
                    self.assertEqual(self.run_stage(repo, sid, "start", "execute,verify").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "enter", "verify").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "evidence", "pytest -> ok").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "gate", "--json").returncode, 0)
                    (repo / "src/a/one.py").write_text("x = 99\n", encoding="utf-8")
                    stale_gate = self.run_stage(repo, sid, "gate", "--json")
                    self.assertEqual(stale_gate.returncode, 1)
                    self.assertIn("verify 证据已过期", "\n".join(json.loads(stale_gate.stdout)["missing"]))
                    self.assertEqual(self.run_stage(repo, sid, "enter", "verify").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "evidence", "pytest -> ok again").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "gate").returncode, 0)

                elif name == "edit_invalidates_review_and_unresolved_finding":
                    self.assertEqual(self.run_stage(repo, sid, "start", "execute,verify,review").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "enter", "verify").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "evidence", "check -> pass").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "enter", "review").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "review", "finding", "F1", "missing check").returncode, 0)
                    self.assertEqual(self.run_stage(repo, sid, "review", "complete", "found F1").returncode, 0)
                    unresolved = json.loads(self.run_stage(repo, sid, "gate", "--json").stdout)
                    self.assertIn("F1", "\n".join(unresolved["missing"]))

                    self.assertEqual(
                        self.run_stage(repo, sid, "review", "resolution", "F1", "fixed", "added guard").returncode, 0
                    )
                    (repo / "src/a/one.py").write_text("x = 77\n", encoding="utf-8")
                    after_edit = json.loads(self.run_stage(repo, sid, "gate", "--json").stdout)
                    msg = "\n".join(after_edit["missing"])
                    self.assertIn("verify 证据已过期", msg)
                    self.assertIn("review 结论已过期", msg)

    def test_pending_questions_and_protocol_handling(self) -> None:
        repo = self.init_repo("ask")
        sid = "sid-ask"
        self.assertEqual(self.run_stage(repo, sid, "start", "execute,verify").returncode, 0)
        (repo / "src/a/one.py").write_text("x = 5\n", encoding="utf-8")

        stray_q = self.run_stop(
            repo, sid, {"hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": "Done?"}
        )
        self.assertEqual(json.loads(stray_q.stdout)["decision"], "block")

        question = "Use synchronous or async webhook retries?"
        self.assertEqual(self.run_stage(repo, sid, "ask", question).returncode, 0)
        paused = json.loads(self.run_stage(repo, sid, "gate", "--json").stdout)
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["asks"], [question])

        non_matching = self.run_stop(
            repo, sid, {"hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": "Wait?"}
        )
        self.assertEqual(json.loads(non_matching.stdout)["decision"], "block")

        verbatim = self.run_stop(
            repo,
            sid,
            {"hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": f"Confirm: {question}"},
        )
        self.assertEqual(verbatim.stdout.strip(), "")

        cursor_pause = self.run_stop(repo, sid, {"hook_event_name": "stop", "status": "completed", "loop_count": 0})
        self.assertEqual(cursor_pause.stdout.strip(), "")

        prompt_res = subprocess.run(
            [bash_exe(), str(PROMPT_SH)],
            cwd=repo,
            env=self.env_for(sid),
            input=json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": "async please"}),
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertIn("当前阶段 execute", prompt_res.stdout)
        resumed = json.loads(self.run_stage(repo, sid, "gate", "--json").stdout)
        self.assertFalse(resumed["paused"])

    def test_concurrent_sessions_and_atomic_appends_and_subagent_rejection(self) -> None:
        repo = self.init_repo("conc")
        s1, s2 = "session-one", "session-two"
        self.assertEqual(self.run_stage(repo, s1, "start", "execute,verify").returncode, 0)
        self.assertEqual(self.run_stage(repo, s2, "start", "execute,verify").returncode, 0)
        self.assertEqual(self.run_stage(repo, s2, "enter", "verify").returncode, 0)
        self.assertEqual(self.run_stage(repo, s2, "evidence", "s2 check -> ok").returncode, 0)

        self.assertEqual(self.run_stage(repo, s2, "gate").returncode, 0)
        self.assertEqual(self.run_stage(repo, s1, "gate").returncode, 1)

        errors: list[str] = []

        def writer(idx: int) -> None:
            res = self.run_stage(repo, s1, "evidence", f"check-{idx} -> ok")
            if res.returncode != 0:
                errors.append(res.stderr)

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

        state_data = json.loads((self.state_dir / s1).read_text(encoding="utf-8"))
        recorded = {e["text"] for e in state_data.get("evidence", []) if e.get("stage") == "execute" and str(e.get("text", "")).startswith("check-")}
        self.assertEqual(len(recorded), 8)

        sub_blocked = self.run_stage(repo, s1, "enter", "verify", extra_env={"JSTACK_SUBAGENT_ID": "sub-1"})
        self.assertNotEqual(sub_blocked.returncode, 0)
        self.assertIn("子代理", sub_blocked.stderr)

        sub_gate = self.run_stage(repo, s1, "gate", "--json", extra_env={"JSTACK_SUBAGENT_ID": "sub-1"})
        self.assertIn(sub_gate.returncode, (0, 1))
        self.assertIn("missing", json.loads(sub_gate.stdout))

    def test_outside_repo_and_self_hosted_and_gitlab_remotes(self) -> None:
        outside = self.base / "elsewhere"
        outside.mkdir()

        for label, remote_url, pr_url, pr_ref in (
            (
                "github-enterprise",
                "https://git.corp.example/team/app.git",
                "https://git.corp.example/team/app/pull/12",
                "refs/pull/12/head",
            ),
            (
                "gitlab-nested",
                "https://gitlab.example.com/group/sub/repo.git",
                "https://gitlab.example.com/group/sub/repo/-/merge_requests/42",
                "refs/merge-requests/42/head",
            ),
        ):
            with self.subTest(remote=label):
                bare = self.base / f"{label}.git"
                subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
                repo = self.init_repo(label, remote_url=remote_url)
                subprocess.run(
                    ["git", "-C", str(repo), "config", f"url.file://{bare}.insteadOf", remote_url],
                    check=True,
                )
                sid = f"sid-{label}"
                self.assertEqual(
                    self.run_stage(repo, sid, "start", "--repo", str(repo), "execute,verify,land", cwd=outside).returncode,
                    0,
                )
                (repo / "src/a/one.py").write_text("x = 8\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repo),
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=test@example.invalid",
                        "commit",
                        "-qm",
                        "change",
                    ],
                    check=True,
                )
                subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", f"HEAD:{pr_ref}"], check=True)
                head = subprocess.run(
                    ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True, capture_output=True, check=True
                ).stdout.strip()

                self.assertEqual(self.run_stage(repo, sid, "enter", "verify", cwd=outside).returncode, 0)
                self.assertEqual(self.run_stage(repo, sid, "evidence", "test -> pass", cwd=outside).returncode, 0)
                self.assertEqual(self.run_stage(repo, sid, "enter", "land", cwd=outside).returncode, 0)
                self.assertEqual(self.run_stage(repo, sid, "land", "commit", head, cwd=outside).returncode, 0)

                no_pr_stop = self.run_stop(
                    repo, sid, {"hook_event_name": "Stop", "stop_hook_active": False}, cwd=outside
                )
                self.assertIn("PR URL", json.loads(no_pr_stop.stdout)["reason"])

                self.assertEqual(self.run_stage(repo, sid, "land", "pr", pr_url, cwd=outside).returncode, 0)
                ok_stop = self.run_stop(repo, sid, {"hook_event_name": "Stop", "stop_hook_active": False}, cwd=outside)
                self.assertEqual(ok_stop.stdout.strip(), "")
                self.assertEqual(self.run_stage(repo, sid, "gate", cwd=outside).returncode, 0)

    def test_single_python_process_per_gate_call(self) -> None:
        repo = self.init_repo("pycount")
        sid = "sid-pycount"
        self.assertEqual(self.run_stage(repo, sid, "start", "execute,verify,review,land").returncode, 0)
        (repo / "src/a/one.py").write_text("x = 123\n", encoding="utf-8")

        shim_dir = self.base / "bin"
        shim_dir.mkdir()
        counter_file = self.base / "py.calls"
        shim = shim_dir / "python3"
        shim.write_text(
            f"#!/bin/sh\necho call >> {str(counter_file)!r}\nexec {sys.executable!r} \"$@\"\n",
            encoding="utf-8",
        )
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR)

        env = self.env_for(sid, {"PATH": f"{shim_dir}:{os.environ.get('PATH', '')}"})

        stop_res = subprocess.run(
            [bash_exe(), str(STOP_SH)],
            cwd=repo,
            env=env,
            input=json.dumps({"session_id": sid, "hook_event_name": "Stop", "stop_hook_active": False}),
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(json.loads(stop_res.stdout)["decision"], "block")
        self.assertEqual(len(counter_file.read_text(encoding="utf-8").splitlines()), 1)

        counter_file.unlink()
        gate_res = subprocess.run(
            [bash_exe(), str(STAGE_SH), "gate", "--json"],
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(gate_res.returncode, 1)
        self.assertFalse(json.loads(gate_res.stdout)["ok"])
        self.assertEqual(len(counter_file.read_text(encoding="utf-8").splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
