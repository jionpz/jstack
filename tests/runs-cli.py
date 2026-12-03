#!/usr/bin/env python3
"""Tests for jq-free `scripts/runs.py` (`./jstack runs`) and CLI modularization."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"


def run_jstack(
    args: list[str],
    *,
    state_dir: Path | None = None,
    env_override: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if state_dir is not None:
        env["JSTACK_STATE_DIR"] = str(state_dir)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        [str(JSTACK), *args],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class RunsCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state" / "sessions"
        self.state_root = self.state_dir.parent
        self.active_dir = self.state_root / "runs" / "active"
        self.active_dir.mkdir(parents=True, exist_ok=True)
        self.repo_a = self.root / "repo-a"
        self.repo_b = self.root / "repo-b"
        for r in (self.repo_a, self.repo_b):
            r.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "-C", str(r), "init", "-q"], check=True)
        self.repo_a_real = os.path.realpath(str(self.repo_a))
        self.repo_b_real = os.path.realpath(str(self.repo_b))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed_sample_runs(self) -> None:
        done_records = [
            {
                "run_id": "run-old",
                "repo": self.repo_a_real,
                "ticket": "T-1",
                "size": "S",
                "path": "execute,verify",
                "status": "completed",
                "started_at": "2026-12-01T10:00:00Z",
                "ended_at": "2026-12-01T10:05:00Z",
                "duration_s": 300,
                "asks": 0,
                "evidence": ["verify echo ok -> 0"],
                "defaults": ["按创建时间排序 -> 默认约定"],
            },
            {
                "run_id": "run-b",
                "repo": self.repo_b_real,
                "ticket": "T-2",
                "size": "M",
                "path": "plan,execute,verify",
                "status": "completed",
                "started_at": "2026-12-02T11:00:00Z",
                "ended_at": "2026-12-02T11:20:00Z",
                "duration_s": 1200,
                "asks": 1,
                "evidence": ["test passed -> ok", "lint -> ok"],
                "defaults": ["保持向后兼容 -> 最小改动"],
            },
        ]
        (self.state_root / "runs.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in done_records),
            encoding="utf-8",
        )
        active_record = {
            "run_id": "run-active",
            "repo": self.repo_a_real,
            "ticket": "T-3",
            "size": "S",
            "path": "execute,verify",
            "status": "unfinished",
            "started_at": "2026-12-03T09:00:00Z",
            "ended_at": None,
            "duration_s": None,
            "asks": 2,
            "evidence": [],
            "defaults": ["使用 JSONL 账本 -> 兼容旧字段"],
        }
        (self.active_dir / "run-active.json").write_text(
            json.dumps(active_record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def test_empty_state_dir(self) -> None:
        proc = run_jstack(["runs"], state_dir=self.state_dir)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "没有运行记录")

    def test_runs_without_jq_on_path(self) -> None:
        self._seed_sample_runs()
        no_jq_bin = self.root / "no-jq-bin"
        no_jq_bin.mkdir()
        for tool in ("bash", "python3", "git", "dirname", "mktemp", "rm", "sed", "head", "tr", "cat", "env"):
            resolved = shutil.which(tool)
            if resolved:
                link = no_jq_bin / tool
                if not link.exists():
                    link.symlink_to(resolved)
        proc = run_jstack(
            ["runs"],
            state_dir=self.state_dir,
            env_override={"PATH": str(no_jq_bin)},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertGreaterEqual(len(lines), 4)
        for col in ("ENDED", "STATUS", "SIZE", "REPO", "TICKET", "PATH", "EVID", "DEFAULTS", "ASKS", "DURATION", "RUN"):
            self.assertIn(col, lines[0])
        self.assertIn("unfinished", lines[1])
        self.assertIn("execute→verify", lines[1])
        self.assertIn("run-active", lines[1])
        self.assertIn("run-b", lines[2])
        self.assertIn("run-old", lines[3])

    def test_repo_filter_subdir_symlink_and_missing(self) -> None:
        self._seed_sample_runs()
        sub = self.repo_a / "nested" / "dir"
        sub.mkdir(parents=True)
        symlink_repo = self.root / "repo-a-link"
        symlink_repo.symlink_to(self.repo_a)

        for target in (sub, symlink_repo):
            proc = run_jstack(["runs", "--repo", str(target), "--json"], state_dir=self.state_dir)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual([r["run_id"] for r in rows], ["run-active", "run-old"])

        empty_repo = self.root / "repo-empty"
        empty_repo.mkdir()
        subprocess.run(["git", "-C", str(empty_repo), "init", "-q"], check=True)
        proc_empty = run_jstack(["runs", "--repo", str(empty_repo)], state_dir=self.state_dir)
        self.assertEqual(proc_empty.returncode, 0, proc_empty.stderr)
        self.assertEqual(proc_empty.stdout.strip(), "没有匹配的运行记录")

        proc_missing = run_jstack(["runs", "--repo", str(self.root / "does-not-exist")], state_dir=self.state_dir)
        self.assertNotEqual(proc_missing.returncode, 0)
        self.assertIn("找不到仓库", proc_missing.stderr)

    def test_decision_filter_ignores_evidence(self) -> None:
        self._seed_sample_runs()
        hit = run_jstack(["runs", "--decision", "JSONL", "--json"], state_dir=self.state_dir)
        self.assertEqual(hit.returncode, 0, hit.stderr)
        rows = [json.loads(line) for line in hit.stdout.splitlines() if line.strip()]
        self.assertEqual([r["run_id"] for r in rows], ["run-active"])

        miss = run_jstack(["runs", "--decision", "echo ok"], state_dir=self.state_dir)
        self.assertEqual(miss.returncode, 0, miss.stderr)
        self.assertEqual(miss.stdout.strip(), "没有匹配的运行记录")

    def test_limit_and_validation(self) -> None:
        self._seed_sample_runs()
        for args in (["runs", "--limit", "2", "--json"], ["runs", "--limit=2", "--json"]):
            proc = run_jstack(args, state_dir=self.state_dir)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual([r["run_id"] for r in rows], ["run-active", "run-b"])

        for bad in (["runs", "--limit", "0"], ["runs", "--limit", "abc"], ["runs", "--limit=0"]):
            proc = run_jstack(bad, state_dir=self.state_dir)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--limit 需要正整数", proc.stderr)

    def test_show_and_corrupt_jsonl(self) -> None:
        self._seed_sample_runs()
        ok = run_jstack(["runs", "--show", "run-b"], state_dir=self.state_dir)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        rec = json.loads(ok.stdout)
        self.assertEqual(rec["run_id"], "run-b")

        missing = run_jstack(["runs", "--show", "run-unknown"], state_dir=self.state_dir)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("没有运行记录：run-unknown", missing.stderr)

        (self.state_root / "runs.jsonl").write_text("{not valid json\n", encoding="utf-8")
        bad = run_jstack(["runs"], state_dir=self.state_dir)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("运行记录格式损坏", bad.stderr)

    def test_cli_modularized(self) -> None:
        modules = [
            REPO / "scripts" / "runs.py",
            REPO / "scripts" / "jstack-build.sh",
            REPO / "scripts" / "jstack-smoke.sh",
            REPO / "scripts" / "jstack-doctor.sh",
            REPO / "scripts" / "jstack-check.sh",
        ]
        for path in modules:
            self.assertTrue(path.is_file(), f"missing module: {path}")

        shell_files = [str(JSTACK), *(str(p) for p in modules if p.suffix == ".sh")]
        syntax = subprocess.run(["/bin/bash", "-n", *shell_files], capture_output=True, text=True, check=False)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        line_count = len(JSTACK.read_text(encoding="utf-8").splitlines())
        self.assertLess(line_count, 2000, f"jstack unexpectedly large: {line_count} lines")

    def test_no_pycache_pollution(self) -> None:
        self.assertIn("export PYTHONDONTWRITEBYTECODE=1", JSTACK.read_text(encoding="utf-8"))
        gitignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("__pycache__/", gitignore)
        self.assertIn("*.pyc", gitignore)
        route_pycache = REPO / "src" / "flow" / "skills" / "route" / "__pycache__"
        existed = route_pycache.exists()
        proc = subprocess.run(
            ["python3", "-IB", str(REPO / "tests" / "managed-export.py")],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        if not existed:
            self.assertFalse(route_pycache.exists(), "managed-export.py unexpectedly created __pycache__")

    def test_smoke_run_settle_grace(self) -> None:
        smoke_sh = REPO / "scripts" / "jstack-smoke.sh"
        script = (
            'say() { printf "%s\\n" "$*"; }\n'
            f'source "{smoke_sh}"\n'
            'out="$1"; line="$2"\n'
            'smoke_run "settle-test" "$out" /bin/bash -c \'printf "%s\\n" "$1"; exec sleep 30\' _ "$line"\n'
        )
        ok_out = self.root / "settled.out"
        env_ok = os.environ.copy()
        env_ok.update({
            "SMOKE_SETTLE_LINE": '{"type":"agent_settled","aborted":false}',
            "JSTACK_SMOKE_SETTLE_GRACE": "1",
            "JSTACK_SMOKE_TIMEOUT": "15",
        })
        res_ok = subprocess.run(
            ["/bin/bash", "-c", script, "_", str(ok_out), '{"type":"agent_settled","aborted":false}'],
            env=env_ok, capture_output=True, text=True, timeout=12, check=False,
        )
        self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
        self.assertEqual(ok_out.read_text(encoding="utf-8").strip(), '{"type":"agent_settled","aborted":false}')

        timeout_out = self.root / "aborted.out"
        env_timeout = os.environ.copy()
        env_timeout.update({
            "SMOKE_SETTLE_LINE": '{"type":"agent_settled","aborted":false}',
            "JSTACK_SMOKE_SETTLE_GRACE": "1",
            "JSTACK_SMOKE_TIMEOUT": "2",
        })
        res_timeout = subprocess.run(
            ["/bin/bash", "-c", script, "_", str(timeout_out), '{"type":"agent_settled","aborted":true}'],
            env=env_timeout, capture_output=True, text=True, timeout=12, check=False,
        )
        self.assertNotEqual(res_timeout.returncode, 0)
        self.assertIn("超时", res_timeout.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
