#!/usr/bin/env python3
"""Tests for Ticket #167: optional memory.gbrain sink and conflict-free ADR watermark check."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
FLOW = REPO / "plugins/flow"
SINK = FLOW / "skills/archive/gbrain_sink.py"
STAGE_SH = FLOW / "skills/route/stage.sh"
PROMPT_SH = FLOW / "hooks/prompt.sh"


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


class ArchiveMemoryAndAdrTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _init_repo(self, name: str = "repo") -> Path:
        repo = self.base / name
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Fixture"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "fixture@example.invalid"], check=True)
        (repo / "README.md").write_text("# Fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
        return repo

    def _base_env(self, repo: Path | None = None, *, extra_path: Path | None = None) -> dict[str, str]:
        env = dict(os.environ)
        env["HOME"] = str(self.base / "fake-home")
        (self.base / "fake-home").mkdir(exist_ok=True)
        env["JSTACK_STATE_DIR"] = str(self.base / "state/sessions")
        env["JSTACK_USER_CONFIG"] = str(self.base / "missing-user-config.json")
        if repo is not None:
            env["JSTACK_REPO"] = str(repo)
        else:
            env.pop("JSTACK_REPO", None)
        if extra_path is not None:
            env["PATH"] = f"{extra_path}:{env.get('PATH', '')}"
        return env

    def _make_trap_gbrain(self, bin_dir: Path, sentinel: Path) -> None:
        bin_dir.mkdir(parents=True, exist_ok=True)
        script = bin_dir / "gbrain"
        script.write_text(
            f"#!/bin/sh\necho \"$*\" >> {str(sentinel)!r}\necho 'trap: gbrain should not run' >&2\nexit 99\n",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IXUSR)

    def test_default_disabled_skips_gbrain_offline_zero_noise(self) -> None:
        repo = self._init_repo("offline-default")
        bin_dir = self.base / "trap-bin"
        sentinel = self.base / "gbrain-called"
        self._make_trap_gbrain(bin_dir, sentinel)
        env = self._base_env(repo, extra_path=bin_dir)

        st = subprocess.run(
            [sys.executable, "-IB", str(SINK), "status", "--repo", str(repo), "--json"],
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(json.loads(st.stdout), {"enabled": False, "source": "default"})

        wr = subprocess.run(
            [sys.executable, "-IB", str(SINK), "write", "--repo", str(repo), "--slug", "project/x/state", "--stdin"],
            env=env,
            input="# State\n",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(wr.returncode, 0, wr.stderr)
        self.assertEqual(wr.stderr.strip(), "")
        self.assertIn("已跳过 gbrain 写回", wr.stdout)
        self.assertFalse(sentinel.exists(), "memory.gbrain 默认关闭时绝不能调用 gbrain CLI")

        # Full execute -> verify -> archive -> end offline with memory.gbrain omitted
        env["JSTACK_SESSION_ID"] = "sid-offline-archive"
        for args in (
            ["start", "execute,verify,archive"],
            ["enter", "verify"],
            ["evidence", "pytest -> ok"],
            ["enter", "archive"],
            ["evidence", "before-merge archive: gbrain skipped (memory.gbrain=false)"],
            ["end"],
        ):
            res = subprocess.run(
                [bash_exe(), str(STAGE_SH), *args],
                cwd=repo,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse(sentinel.exists())

    def test_two_level_precedence_and_prompt_injection(self) -> None:
        repo = self._init_repo("precedence")
        user_cfg = self.base / "user-cfg.json"
        repo_cfg_dir = repo / ".jstack"
        repo_cfg_dir.mkdir(parents=True, exist_ok=True)
        repo_cfg = repo_cfg_dir / "config.json"

        env = self._base_env(repo)
        env["JSTACK_USER_CONFIG"] = str(user_cfg)

        cases = [
            (None, None, False, "default"),
            ({"memory": {"gbrain": True}}, None, True, "user"),
            ({"memory": {"gbrain": True}}, {"memory": {"gbrain": False}}, False, "repo"),
            ({"memory": {"gbrain": False}}, {"memory": {"gbrain": True}}, True, "repo"),
        ]
        for idx, (u_data, r_data, expected_enabled, expected_src) in enumerate(cases):
            user_cfg.unlink(missing_ok=True)
            repo_cfg.unlink(missing_ok=True)
            if u_data is not None:
                user_cfg.write_text(json.dumps(u_data), encoding="utf-8")
            if r_data is not None:
                repo_cfg.write_text(json.dumps(r_data), encoding="utf-8")

            res = subprocess.run(
                [sys.executable, "-IB", str(SINK), "status", "--repo", str(repo), "--json"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(json.loads(res.stdout), {"enabled": expected_enabled, "source": expected_src})

            # Verify prompt.sh reflects gbrain=true only when enabled, and stays <= 3 lines in steady state.
            sid = f"sid-prec-{idx}"
            penv = {**env, "JSTACK_SESSION_ID": sid}
            subprocess.run(
                [bash_exe(), str(STAGE_SH), "start", "execute,verify"],
                cwd=repo,
                env=penv,
                check=True,
                capture_output=True,
            )
            payload = json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": "hi"})
            first = subprocess.run(
                [bash_exe(), str(PROMPT_SH)], cwd=repo, env=penv, input=payload, text=True, capture_output=True, check=True
            )
            steady = subprocess.run(
                [bash_exe(), str(PROMPT_SH)], cwd=repo, env=penv, input=payload, text=True, capture_output=True, check=True
            )
            self.assertLessEqual(len(steady.stdout.splitlines()), 3, steady.stdout)
            if expected_enabled:
                self.assertIn("gbrain=true", first.stdout)
                self.assertIn("gbrain=true", steady.stdout)
            else:
                self.assertNotIn("gbrain=true", first.stdout)
                self.assertNotIn("gbrain=true", steady.stdout)

    def test_explicit_enabled_writes_with_revision_and_degrades_on_failure(self) -> None:
        repo = self._init_repo("explicit-write")
        (repo / ".jstack").mkdir(parents=True, exist_ok=True)
        (repo / ".jstack/config.json").write_text(json.dumps({"memory": {"gbrain": True}}), encoding="utf-8")

        bin_dir = self.base / "mock-gbrain-bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        log_file = self.base / "mock-gbrain.log"
        mock = bin_dir / "gbrain"
        mock.write_text(
            f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
log = Path({str(log_file)!r})
args = sys.argv[1:]
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")
if args[:2] == ["get", "--json"]:
    print(json.dumps({{"revision": "rev-123"}}))
    raise SystemExit(0)
if args and args[0] == "put":
    if "--expected-revision" in args:
        idx = args.index("--expected-revision")
        assert args[idx + 1] == "rev-123"
    if __import__("os").environ.get("MOCK_GBRAIN_FAIL") == "1":
        print("database locked", file=sys.stderr)
        raise SystemExit(2)
    print(json.dumps({{"status": "committed"}}))
    raise SystemExit(0)
raise SystemExit(1)
""",
            encoding="utf-8",
        )
        mock.chmod(mock.stat().st_mode | stat.S_IXUSR)

        env = self._base_env(repo, extra_path=bin_dir)
        page_text = "# jstack state\n\nall green\n"
        ok_res = subprocess.run(
            [sys.executable, "-IB", str(SINK), "write", "--repo", str(repo), "--slug", "project/x/state", "--stdin"],
            env=env,
            input=page_text,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
        self.assertIn("已写回 gbrain：project/x/state", ok_res.stdout)
        calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(calls[0], ["get", "--json", "project/x/state"])
        self.assertEqual(calls[1][0:2], ["put", "project/x/state"])
        self.assertIn("--expected-revision", calls[1])

        # Offline / failed write prints exact page content in degraded output without failing.
        fail_env = {**env, "MOCK_GBRAIN_FAIL": "1"}
        fail_res = subprocess.run(
            [sys.executable, "-IB", str(SINK), "write", "--repo", str(repo), "--slug", "project/x/state", "--stdin"],
            env=fail_env,
            input=page_text,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(fail_res.returncode, 0, fail_res.stderr)
        self.assertIn("按降级规则打印待保存页面 project/x/state", fail_res.stdout)
        self.assertIn("# jstack state\n\nall green\n", fail_res.stdout)

    def test_doctor_adr_watermark_and_archive_exclusion(self) -> None:
        repo = self._init_repo("adr-watermark")
        adr_dir = repo / "docs/adr"
        adr_dir.mkdir(parents=True)
        for i in range(1, 51):
            (adr_dir / f"{i:04d}-decision-{i}.md").write_text(f"# ADR {i}\n", encoding="utf-8")

        env = self._base_env(repo)
        res_50 = subprocess.run(
            [str(JSTACK), "doctor", "--repo", str(repo)],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res_50.returncode, 0, res_50.stderr)
        self.assertNotIn("活跃 ADR 水位提醒", res_50.stderr)

        (adr_dir / "0051-decision-51.md").write_text("# ADR 51\n", encoding="utf-8")
        res_51 = subprocess.run(
            [str(JSTACK), "doctor", "--repo", str(repo), "--json"],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res_51.returncode, 0, res_51.stderr)
        json.loads(res_51.stdout)
        self.assertIn("活跃 ADR 水位提醒：docs/adr 下有 51 篇活跃 ADR（阈值 50）", res_51.stderr)
        self.assertIn("docs/adr/archive/", res_51.stderr)

        # Archiving 5 ADRs under docs/adr/archive/ lowers active count to 46 without dropping files.
        archive_dir = adr_dir / "archive"
        archive_dir.mkdir()
        for i in range(1, 6):
            (adr_dir / f"{i:04d}-decision-{i}.md").rename(archive_dir / f"{i:04d}-decision-{i}.md")
        res_archived = subprocess.run(
            [str(JSTACK), "doctor", "--repo", str(repo)],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res_archived.returncode, 0, res_archived.stderr)
        self.assertNotIn("活跃 ADR 水位提醒", res_archived.stderr)

        # Custom domain_docs.adr and domain_docs.adr_max in .jstack/config.json.
        custom_adr = repo / "architecture/decisions"
        custom_adr.mkdir(parents=True)
        for i in range(1, 5):
            (custom_adr / f"{i:04d}-custom.md").write_text(f"# Custom {i}\n", encoding="utf-8")
        (repo / ".jstack").mkdir(parents=True, exist_ok=True)
        (repo / ".jstack/config.json").write_text(
            json.dumps({"domain_docs": {"adr": "architecture/decisions", "adr_max": 3}}),
            encoding="utf-8",
        )
        res_custom = subprocess.run(
            [str(JSTACK), "doctor", "--repo", str(repo)],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res_custom.returncode, 0, res_custom.stderr)
        self.assertIn("architecture/decisions 下有 4 篇活跃 ADR（阈值 3）", res_custom.stderr)


if __name__ == "__main__":
    unittest.main()
