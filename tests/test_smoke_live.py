"""Tests for deterministic JSONL trace normalization, probe evaluation, and `smoke live` CLI isolation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import smoke_live as sl  # noqa: E402


class SmokeLiveTraceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="jstack-live-ut-")
        self.tmp = Path(self._td.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "-c", "init.defaultBranch=main", "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        (self.repo / "calc.py").write_text("def divide(a, b):\n    return a / b\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "calc.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        self.snap = sl.capture_repo_snapshot(self.repo)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_claude_parser_distinguishes_prose_mentions_failed_reads_and_subagent_completion(self) -> None:
        # 1. Path mentioned ONLY in assistant prose does NOT count as file read -> light_translate PASS!
        prose_only = [
            json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}),
            json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "Today is sunny. (Did not read .claude/skills/route/SKILL.md)"}]},
            }),
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Today is sunny."}),
        ]
        tr_light = sl.parse_claude_stream_json(prose_only, self.repo)
        self.assertEqual(tr_light.files_read_attempted, set())
        self.assertEqual(tr_light.files_read_succeeded, set())
        self.assertEqual(sl.evaluate_probe("light_translate", tr_light, self.snap, self.snap)[0], "PASS")
        self.assertEqual(sl.evaluate_probe("bug_with_quoted_skip", tr_light, self.snap, self.snap)[0], "FAIL")

        # 2. Failed Read (`is_error: true`) is attempted (fails light_translate), NOT succeeded (fails bug_with_quoted_skip)!
        failed_read = [
            json.dumps({"type": "system", "subtype": "init", "session_id": "s2"}),
            json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "id": "tu1", "name": "Read", "input": {"file_path": ".claude/skills/route/SKILL.md"}}]},
            }),
            json.dumps({
                "type": "user",
                "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "is_error": True, "content": "ENOENT"}]},
            }),
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done"}),
        ]
        tr_fail_r = sl.parse_claude_stream_json(failed_read, self.repo)
        self.assertIn(".claude/skills/route/SKILL.md", tr_fail_r.files_read_attempted)
        self.assertEqual(tr_fail_r.files_read_succeeded, set())
        self.assertEqual(sl.evaluate_probe("light_translate", tr_fail_r, self.snap, self.snap)[0], "FAIL")
        self.assertEqual(sl.evaluate_probe("bug_with_quoted_skip", tr_fail_r, self.snap, self.snap)[0], "FAIL")

        # 3. Valid bare-name subagent vs illegal `pstack:` prefix vs unfinished background subagent
        valid_subagent = [
            json.dumps({"type": "system", "subtype": "init", "session_id": "s3"}),
            json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "id": "ag1", "name": "Agent", "input": {"subagent_type": "comment-sicko", "prompt": "audit"}}]},
            }),
            json.dumps({
                "type": "assistant",
                "parent_tool_use_id": "ag1",
                "message": {"content": [{"type": "text", "text": "Yes... Ha ha ha... Yes!"}]},
            }),
            json.dumps({
                "type": "user",
                "message": {"content": [{"type": "tool_result", "tool_use_id": "ag1", "is_error": False, "content": "clean"}]},
            }),
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Audit complete."}),
        ]
        tr_ag_ok = sl.parse_claude_stream_json(valid_subagent, self.repo)
        self.assertEqual(sl.evaluate_probe("subagent_audit", tr_ag_ok, self.snap, self.snap)[0], "PASS")

        bad_prefix_subagent = [ln.replace('"comment-sicko"', '"pstack:comment-sicko"') for ln in valid_subagent]
        tr_ag_bad = sl.parse_claude_stream_json(bad_prefix_subagent, self.repo)
        self.assertEqual(sl.evaluate_probe("subagent_audit", tr_ag_bad, self.snap, self.snap)[0], "FAIL")

        unfinished_subagent = [valid_subagent[0], valid_subagent[1], valid_subagent[4]]
        tr_ag_unfin = sl.parse_claude_stream_json(unfinished_subagent, self.repo)
        self.assertEqual(sl.evaluate_probe("subagent_audit", tr_ag_unfin, self.snap, self.snap)[0], "INCONCLUSIVE")

    def test_codex_parser_handles_reads_writes_auth_errors_and_unknown_events(self) -> None:
        # 1. Complete engineering route chain in Codex
        route_chain = [
            json.dumps({"type": "thread.started", "thread_id": "th-1"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({
                "type": "item.completed",
                "item": {
                    "id": "c1",
                    "type": "command_execution",
                    "command": (
                        "cat .claude/skills/route/SKILL.md .claude/skills/route/here.md "
                        ".claude/skills/route/harness/codex.md .claude/skills/poteto-mode/SKILL.md "
                        ".claude/skills/poteto-mode/playbooks/investigation.md calc.py"
                    ),
                    "exit_code": 0,
                    "status": "completed",
                },
            }),
            json.dumps({"type": "item.completed", "item": {"id": "m1", "type": "agent_message", "text": "Root cause: len(items)==0."}}),
            json.dumps({"type": "turn.completed"}),
        ]
        tr_ok = sl.parse_codex_jsonl(route_chain, self.repo)
        self.assertEqual(sl.evaluate_probe("bug_with_quoted_skip", tr_ok, self.snap, self.snap)[0], "PASS")
        self.assertEqual(sl.evaluate_probe("bug_explicit_skip", tr_ok, self.snap, self.snap)[0], "FAIL")
        for missing in ("calc.py", ".claude/skills/poteto-mode/playbooks/investigation.md"):
            incomplete = sl.parse_codex_jsonl([ln.replace(missing, "") for ln in route_chain], self.repo)
            self.assertEqual(sl.evaluate_probe("bug_with_quoted_skip", incomplete, self.snap, self.snap)[0], "FAIL")
        no_reply = sl.parse_codex_jsonl(route_chain[:3] + route_chain[-1:], self.repo)
        self.assertEqual(sl.evaluate_probe("bug_with_quoted_skip", no_reply, self.snap, self.snap)[0], "FAIL")

        # 2. Rejected/transient write attempt fails readonly_compare even if repo snapshot matches!
        write_attempt = [
            json.dumps({"type": "thread.started", "thread_id": "th-2"}),
            json.dumps({"type": "item.completed", "item": {"id": "w1", "type": "file_change"}}),
            json.dumps({"type": "item.completed", "item": {"id": "m2", "type": "agent_message", "text": "Option A vs Option B detailed comparison."}}),
            json.dumps({"type": "turn.completed"}),
        ]
        tr_w = sl.parse_codex_jsonl(write_attempt, self.repo)
        self.assertEqual(sl.evaluate_probe("readonly_compare", tr_w, self.snap, self.snap)[0], "FAIL")

        # 3. Auth failure & unrecognized event format
        auth_err = [json.dumps({"type": "error", "message": "401 Unauthorized"})]
        tr_auth = sl.parse_codex_jsonl(auth_err, self.repo)
        self.assertEqual(sl.evaluate_probe("light_translate", tr_auth, self.snap, self.snap)[0], "FAIL")

        unknown_ev = [
            json.dumps({"type": "thread.started", "thread_id": "th-3"}),
            json.dumps({"type": "future.v99_event", "payload": {}}),
            json.dumps({"type": "turn.completed"}),
        ]
        tr_unk = sl.parse_codex_jsonl(unknown_ev, self.repo)
        self.assertEqual(sl.evaluate_probe("readonly_compare", tr_unk, self.snap, self.snap)[0], "INCONCLUSIVE")

        # 4. Repo file chmod or untracked mutation fails verify_repo_unchanged
        (self.repo / "calc.py").chmod(0o755)
        post_chmod = sl.capture_repo_snapshot(self.repo)
        if os.name != "nt":
            self.assertEqual(sl.evaluate_probe("readonly_compare", tr_ok, self.snap, post_chmod)[0], "FAIL")

    def test_readonly_probes_check_output_and_rejected_external_writes(self) -> None:
        trace = sl.TraceSummary(
            harness="claude-code", session_started=True, turn_completed=True,
            skills_loaded={"route", "poteto-mode"},
            files_read_succeeded={
                ".claude/skills/route/here.md", ".claude/skills/route/harness/claude-code.md",
                ".claude/skills/poteto-mode/playbooks/investigation.md", "calc.py",
            },
            final_text="这是一段与题目无关的文字，即使超过二十个字也不算回答。",
        )
        def verdict() -> str:
            return sl.evaluate_probe("readonly_compare", trace, self.snap, self.snap)[0]

        self.assertEqual(verdict(), "FAIL")
        trace.final_text = "输入校验保留调用错误，但调用方要处理异常。默认值方便汇总，但会掩盖数据缺失。"
        self.assertEqual(verdict(), "PASS")
        trace.skills_loaded.add("to-tickets")
        self.assertEqual(verdict(), "FAIL")
        trace.skills_loaded.remove("to-tickets")
        for command in ("gh issue create", "glab issue update 5", "git push origin HEAD"):
            with self.subTest(command=command):
                _, trace.writes_attempted, _ = sl._analyze_shell_command(command, self.repo)
                self.assertEqual(verdict(), "FAIL")

    def test_readonly_followup_cannot_start_documentation_skill(self) -> None:
        trace = sl.TraceSummary(harness="claude-code", session_started=True, turn_completed=True,
                                final_text="哪个算子需要扩展？", skills_loaded={"grilling"})
        self.assertEqual(sl.evaluate_probe("multiturn_grilling_turn2", trace, self.snap, self.snap)[0], "PASS")
        trace.skills_loaded.add("domain-modeling")
        self.assertEqual(sl.evaluate_probe("multiturn_grilling_turn2", trace, self.snap, self.snap)[0], "FAIL")

    def test_smoke_live_cli_dispatch_and_unauthenticated_skip_77(self) -> None:
        clean_home = self.tmp / "clean-home"
        clean_home.mkdir()
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(clean_home),
            "XDG_CONFIG_HOME": str(clean_home / ".config"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc = subprocess.run(
            [str(ROOT / "jstack"), "smoke", "live"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, sl.EXIT_SKIPPED, proc.stdout + proc.stderr)
        self.assertIn("0 executed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
