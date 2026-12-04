from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
ROUTE_DIR = REPO / "src/flow/skills/route"
STAGE_SH = ROUTE_DIR / "stage.sh"
STOP_SH = REPO / "src/flow/hooks/stop.sh"

sys.path.insert(0, str(ROUTE_DIR))
import contract  # noqa: E402


def run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env is not None:
        merged.update(env)
    return subprocess.run(
        args,
        cwd=cwd or REPO,
        env=merged,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
    )


def init_git_repo(path: Path, *, with_commit: bool = True) -> None:
    path.mkdir(parents=True, exist_ok=True)
    cmds = [
        ["git", "-C", str(path), "init", "-q", "-b", "main"],
        ["git", "-C", str(path), "config", "user.name", "Tester"],
        ["git", "-C", str(path), "config", "user.email", "tester@example.invalid"],
        ["git", "-C", str(path), "config", "commit.gpgsign", "false"],
    ]
    for cmd in cmds:
        res = run_cmd(cmd)
        assert res.returncode == 0, res.stderr
    if with_commit:
        (path / "README.md").write_text("init\n", encoding="utf-8")
        (path / "src/billing").mkdir(parents=True, exist_ok=True)
        (path / "src/billing/core.py").write_text("def pay():\n    return 1\n", encoding="utf-8")
        (path / "src/core/auth").mkdir(parents=True, exist_ok=True)
        (path / "src/core/auth/guard.py").write_text("ALLOW = True\n", encoding="utf-8")
        (path / "tests/billing").mkdir(parents=True, exist_ok=True)
        (path / "tests/billing/test_core.py").write_text("assert True\n", encoding="utf-8")
        res = run_cmd(["git", "-C", str(path), "add", "."])
        assert res.returncode == 0, res.stderr
        res = run_cmd(["git", "-C", str(path), "commit", "-qm", "baseline"])
        assert res.returncode == 0, res.stderr


def init_bare_remote(remote_path: Path, work_repo: Path) -> None:
    res = run_cmd(["git", "init", "--bare", "-q", str(remote_path)])
    assert res.returncode == 0, res.stderr
    res = run_cmd(["git", "-C", str(work_repo), "remote", "add", "origin", str(remote_path)])
    assert res.returncode == 0, res.stderr
    res = run_cmd(["git", "-C", str(work_repo), "push", "-q", "-u", "origin", "main"])
    assert res.returncode == 0, res.stderr


class ContractGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.state_dir = self.base / "state/sessions"
        self.env = {"JSTACK_STATE_DIR": str(self.state_dir)}

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _with_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        merged = dict(self.env)
        if extra:
            merged.update(extra)
        return merged

    def test_contract_lock_tamper_and_three_way_scope(self) -> None:
        repo = self.base / "repo-scope"
        init_git_repo(repo)
        (repo / ".jstack/scratch").mkdir(parents=True)
        contract_file = repo / ".jstack/scratch/task-contract.md"
        contract_file.write_text(
            "---\n"
            "contract_version: 2\n"
            "mode: feature\n"
            "allowed_globs:\n"
            '  - "src/*.py"\n'
            '  - "src/billing/**"\n'
            '  - "tests/billing/**"\n'
            "forbidden_globs:\n"
            '  - "src/core/auth/**"\n'
            "required_checks:\n"
            '  - "python3 tests/billing/test_core.py"\n'
            "---\n\n"
            "# Contract\n",
            encoding="utf-8",
        )
        old_env = os.environ.get("JSTACK_STATE_DIR")
        os.environ["JSTACK_STATE_DIR"] = str(self.state_dir)
        try:
            lock_path, lock_data = contract.lock_contract(repo, contract_file)
            self.assertFalse(str(lock_path).startswith(str(repo)), "契约锁必须存于仓库外部")
            self.assertEqual(lock_data["allowedGlobs"], ["src/*.py", "src/billing/**", "tests/billing/**"])

            # Single-star must NOT cross directories (src/other/file.py rejected; src/billing/sub/x.py allowed)
            (repo / "src/billing/sub").mkdir(parents=True)
            (repo / "src/billing/sub/x.py").write_text("x = 1\n", encoding="utf-8")
            (repo / "src/top.py").write_text("top = 1\n", encoding="utf-8")
            contract.enforce_contract(repo)

            # Space-containing untracked file outside allowed_globs
            bad_space = repo / "docs/extra note.txt"
            bad_space.parent.mkdir(parents=True)
            bad_space.write_text("oops\n", encoding="utf-8")
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"):
                contract.enforce_contract(repo)
            bad_space.unlink()

            # Single-star non-crossing check: src/nested/bad.py does not match src/*.py
            bad_nested = repo / "src/nested/bad.py"
            bad_nested.parent.mkdir(parents=True)
            bad_nested.write_text("bad = 1\n", encoding="utf-8")
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"):
                contract.enforce_contract(repo)
            bad_nested.unlink()

            # Committed out-of-scope edit in forbidden_globs MUST be caught even when status is clean!
            (repo / "src/core/auth/guard.py").write_text("ALLOW = False\n", encoding="utf-8")
            run_cmd(["git", "-C", str(repo), "add", "src/core/auth/guard.py"])
            run_cmd(["git", "-C", str(repo), "commit", "-qm", "sneaky forbidden commit"])
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"):
                contract.enforce_contract(repo)

            # Revert sneaky commit back to baseCommit
            run_cmd(["git", "-C", str(repo), "reset", "--hard", lock_data["baseCommit"]])
            contract.enforce_contract(repo)

            # Renamed file out of scope
            run_cmd(["git", "-C", str(repo), "mv", "README.md", "README2.md"])
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"):
                contract.enforce_contract(repo)
            run_cmd(["git", "-C", str(repo), "reset", "--hard", lock_data["baseCommit"]])

            # Uncommitted git mv from out-of-scope into allowed_globs MUST be caught!
            run_cmd(["git", "-C", str(repo), "mv", "README.md", "src/billing/moved.md"])
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"):
                contract.enforce_contract(repo)
            run_cmd(["git", "-C", str(repo), "reset", "--hard", lock_data["baseCommit"]])

            # Committed git mv from forbidden_globs into allowed_globs MUST be caught!
            run_cmd(["git", "-C", str(repo), "mv", "src/core/auth/guard.py", "src/billing/guard.py"])
            run_cmd(["git", "-C", str(repo), "commit", "-qm", "move forbidden into allowed"])
            with self.assertRaisesRegex(contract.ContractError, "SCOPE_VIOLATION"):
                contract.enforce_contract(repo)
            run_cmd(["git", "-C", str(repo), "reset", "--hard", lock_data["baseCommit"]])

            # Workspace contract tampering MUST fail in verify, stage.sh gate, and Stop hook!
            contract_file.write_text("---\nallowed_globs:\n  - \"**\"\n---\n", encoding="utf-8")
            with self.assertRaisesRegex(contract.ContractError, "CONTRACT_TAMPERED"):
                contract.verify_and_issue(repo, ["true"])

            # Verify stage.sh gate & Stop hook also reject CONTRACT_TAMPERED
            sid = "tamper-sid"
            env = self._with_env({"CLAUDE_CODE_SESSION_ID": sid, "JSTACK_REPO": str(repo)})
            start_res = run_cmd([str(STAGE_SH), "start", "execute,verify"], cwd=repo, env=env)
            self.assertEqual(start_res.returncode, 0, start_res.stderr)
            gate_res = run_cmd([str(STAGE_SH), "gate"], cwd=repo, env=env)
            self.assertNotEqual(gate_res.returncode, 0)
            self.assertIn("CONTRACT_TAMPERED", gate_res.stdout)
            stop_res = run_cmd(
                [str(STOP_SH)],
                cwd=repo,
                env=env,
                stdin_text=json.dumps({"session_id": sid, "hook_event_name": "Stop", "stop_hook_active": False}),
            )
            self.assertEqual(stop_res.returncode, 0)
            self.assertIn("CONTRACT_TAMPERED", stop_res.stdout)
        finally:
            if old_env is None:
                os.environ.pop("JSTACK_STATE_DIR", None)
            else:
                os.environ["JSTACK_STATE_DIR"] = old_env

    def test_fail_closed_parser_and_subagent_refusal(self) -> None:
        repo = self.base / "repo-parse"
        init_git_repo(repo)
        bad_md = repo / "bad.md"
        bad_md.write_text("# no frontmatter\nallowed_globs:\n  - src/**\n", encoding="utf-8")
        with self.assertRaises(contract.ContractError):
            contract.parse_contract_file(bad_md, repo)

        unknown_md = repo / "unknown.md"
        unknown_md.write_text("---\nunknown_field: abc\n---\n", encoding="utf-8")
        with self.assertRaises(contract.ContractError):
            contract.parse_contract_file(unknown_md, repo)

        valid_md = repo / "good.md"
        valid_md.write_text("---\nallowed_globs:\n  - src/**\n---\n", encoding="utf-8")
        res = run_cmd(
            [str(JSTACK), "contract", "lock", str(valid_md), "--repo", str(repo)],
            env=self._with_env({"JSTACK_SUBAGENT_ID": "worker-1"}),
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("子代理不能修改", res.stderr)

        res_pp = run_cmd(
            [str(JSTACK), "pre-push", "install", "--repo", str(repo)],
            env=self._with_env({"JSTACK_SUBAGENT_ID": "worker-1"}),
        )
        self.assertNotEqual(res_pp.returncode, 0)
        self.assertIn("子代理不能修改", res_pp.stderr)

    def test_anti_bypass_required_checks_and_hmac(self) -> None:
        repo = self.base / "repo-checks"
        init_git_repo(repo)
        (repo / ".jstack").mkdir()
        (repo / ".jstack/config.json").write_text(
            json.dumps({"verify": {"command": "python3 -c \"import sys; sys.exit(2)\""}}),
            encoding="utf-8",
        )
        contract_file = repo / ".jstack/contract.md"
        contract_file.write_text(
            "---\n"
            "allowed_globs:\n"
            '  - "src/**"\n'
            "required_checks:\n"
            '  - "python3 -c \\"import sys; sys.exit(0)\\""\n'
            "---\n",
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(repo), "add", "."])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "add config"])

        env = self._with_env()
        lock_res = run_cmd([str(JSTACK), "contract", "lock", str(contract_file), "--repo", str(repo)], env=env)
        self.assertEqual(lock_res.returncode, 0, lock_res.stderr)

        # Passing `-- true` MUST NOT bypass failing config verify.command
        bypass_res = run_cmd([str(JSTACK), "verify", "--repo", str(repo), "--", "true"], env=env)
        self.assertNotEqual(bypass_res.returncode, 0)
        self.assertIn("退出码 2", bypass_res.stderr)

        # Fix verify.command, now lock required_checks fails
        (repo / ".jstack/config.json").write_text(json.dumps({"verify": {"command": "true"}}), encoding="utf-8")
        (repo / ".jstack/contract2.md").write_text(
            "---\nallowed_globs:\n  - \"src/**\"\nrequired_checks:\n  - \"python3 -c 'import sys; sys.exit(3)'\"\n---\n",
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(repo), "add", "."])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "update config"])
        run_cmd([str(JSTACK), "contract", "lock", str(repo / ".jstack/contract2.md"), "--repo", str(repo)], env=env)
        req_fail = run_cmd([str(JSTACK), "verify", "--repo", str(repo), "--", "true"], env=env)
        self.assertNotEqual(req_fail.returncode, 0)
        self.assertIn("退出码 3", req_fail.stderr)

        # Now make both pass and test HMAC tampering rejection
        (repo / ".jstack/contract2.md").write_text(
            "---\nallowed_globs:\n  - \"src/**\"\nrequired_checks:\n  - \"python3 -c 'import sys; sys.exit(0)'\"\n---\n",
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(repo), "add", "."])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "passing checks"])
        run_cmd([str(JSTACK), "contract", "lock", str(repo / ".jstack/contract2.md"), "--repo", str(repo)], env=env)
        ok_res = run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=env)
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)

        # Forge/tamper receipt HMAC
        rdir = contract.receipt_directory(repo, self.state_dir)
        latest = rdir / "latest.json"
        data = json.loads(latest.read_text(encoding="utf-8"))
        data["commands"][0]["cmd"] = "echo tampered"
        latest.write_text(json.dumps(data), encoding="utf-8")
        bad_hmac = run_cmd([str(JSTACK), "check-receipt", "--repo", str(repo)], env=env)
        self.assertNotEqual(bad_hmac.returncode, 0)
        self.assertIn("HMAC", bad_hmac.stderr)

        # Warm stage.sh verify cache BEFORE locking a failing required_checks contract (HEAD/tree unchanged) -> MUST NOT bypass!
        run_cmd([str(JSTACK), "contract", "unlock", "--repo", str(repo)], env=env)
        (repo / ".jstack/contract_fail.md").write_text(
            "---\nallowed_globs:\n  - \"src/**\"\nrequired_checks:\n  - \"python3 -c 'import sys; sys.exit(7)'\"\n---\n",
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(repo), "add", ".jstack/contract_fail.md"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "add failing contract before warm cache"])

        sid = "cache-bypass-sid"
        s_env = self._with_env({"CLAUDE_CODE_SESSION_ID": sid, "JSTACK_REPO": str(repo)})
        self.assertEqual(run_cmd([str(STAGE_SH), "start", "execute,verify"], cwd=repo, env=s_env).returncode, 0)
        self.assertEqual(run_cmd([str(STAGE_SH), "enter", "verify"], cwd=repo, env=s_env).returncode, 0)
        self.assertEqual(run_cmd([str(STAGE_SH), "verify"], cwd=repo, env=s_env).returncode, 0)

        self.assertEqual(
            run_cmd([str(JSTACK), "contract", "lock", str(repo / ".jstack/contract_fail.md"), "--repo", str(repo)], env=env).returncode,
            0,
        )
        cached_verify = run_cmd([str(STAGE_SH), "verify"], cwd=repo, env=s_env)
        self.assertNotEqual(cached_verify.returncode, 0)
        self.assertIn("退出码 7", cached_verify.stdout + cached_verify.stderr)
        cached_gate = run_cmd([str(STAGE_SH), "gate"], cwd=repo, env=s_env)
        self.assertNotEqual(cached_gate.returncode, 0)

        # Passing contract via stage.sh verify, then tamper latest.json HMAC -> stage.sh gate MUST NOT heal it!
        (repo / ".jstack/contract_fail.md").write_text(
            "---\nallowed_globs:\n  - \"src/**\"\nrequired_checks:\n  - \"python3 -c 'print(123)'\"\n---\n",
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(repo), "add", ".jstack/contract_fail.md"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "add passing contract"])
        self.assertEqual(
            run_cmd([str(JSTACK), "contract", "lock", str(repo / ".jstack/contract_fail.md"), "--repo", str(repo)], env=env).returncode,
            0,
        )
        self.assertEqual(run_cmd([str(STAGE_SH), "verify"], cwd=repo, env=s_env).returncode, 0)
        tampered = json.loads(latest.read_text(encoding="utf-8"))
        tampered["commands"][0]["cmd"] = "echo forged"
        latest.write_text(json.dumps(tampered), encoding="utf-8")
        gate_tamper = run_cmd([str(STAGE_SH), "gate"], cwd=repo, env=s_env)
        self.assertNotEqual(gate_tamper.returncode, 0)
        self.assertIn("HMAC", gate_tamper.stdout)
        self.assertEqual(json.loads(latest.read_text(encoding="utf-8"))["commands"][0]["cmd"], "echo forged")

    def test_pre_push_end_to_end_and_worktrees(self) -> None:
        repo = self.base / "repo-push"
        remote = self.base / "origin.git"
        init_git_repo(repo)
        init_bare_remote(remote, repo)
        (repo / ".jstack").mkdir()
        (repo / ".jstack/config.json").write_text(
            json.dumps({"verify": {"command": "python3 tests/billing/test_core.py"}}),
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(repo), "add", "."])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "config"])
        run_cmd(["git", "-C", str(repo), "push", "-q", "origin", "main"])

        env = self._with_env()
        inst = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=env)
        self.assertEqual(inst.returncode, 0, inst.stderr)
        status_res = run_cmd([str(JSTACK), "pre-push", "status", "--repo", str(repo)], env=env)
        self.assertEqual(status_res.stdout.strip(), "installed")

        # Create feature branch, verify dirty worktree -> commit -> push MUST SUCCEED without re-running!
        run_cmd(["git", "-C", str(repo), "checkout", "-qb", "feat/ok"])
        (repo / "src/billing/core.py").write_text("def pay():\n    return 2\n", encoding="utf-8")
        v_res = run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=env)
        self.assertEqual(v_res.returncode, 0, v_res.stderr)

        # Age receipt by 72 hours (> 2 hours) — must STILL pass!
        rdir = contract.receipt_directory(repo, self.state_dir)
        latest = rdir / "latest.json"
        rdata = json.loads(latest.read_text(encoding="utf-8"))
        rdata["timestamp"] = "2020-01-01T00:00:00Z"
        root = contract.state_root_dir(self.state_dir)
        old_env = os.environ.get("JSTACK_STATE_DIR")
        os.environ["JSTACK_STATE_DIR"] = str(self.state_dir)
        try:
            rdata["hmac"] = contract._sign_payload(rdata, root)
        finally:
            if old_env is None:
                os.environ.pop("JSTACK_STATE_DIR", None)
            else:
                os.environ["JSTACK_STATE_DIR"] = old_env
        latest.write_text(json.dumps(rdata), encoding="utf-8")

        run_cmd(["git", "-C", str(repo), "add", "src/billing/core.py"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "pay returns 2"])
        push_ok = run_cmd(["git", "-C", str(repo), "push", "-u", "origin", "feat/ok"], env=env)
        self.assertEqual(push_ok.returncode, 0, push_ok.stdout + push_ok.stderr)

        # New unpushed commit verified, then 1-byte post-commit edit -> git push MUST BE BLOCKED!
        (repo / "src/billing/core.py").write_text("def pay():\n    return 3\n", encoding="utf-8")
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=env).returncode, 0)
        run_cmd(["git", "-C", str(repo), "add", "src/billing/core.py"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "pay returns 3"])
        (repo / "src/billing/core.py").write_text("def pay():\n    return 4\n", encoding="utf-8")
        push_dirty = run_cmd(["git", "-C", str(repo), "push", "origin", "feat/ok"], env=env)
        self.assertNotEqual(push_dirty.returncode, 0)
        self.assertIn("已变动", push_dirty.stderr)

        # Verify dirty fix (return 4), forget to commit, try pushing older unpushed HEAD (return 3) -> BLOCKED!
        v_res2 = run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=env)
        self.assertEqual(v_res2.returncode, 0, v_res2.stderr)
        push_uncommitted = run_cmd(["git", "-C", str(repo), "push", "origin", "feat/ok"], env=env)
        self.assertNotEqual(push_uncommitted.returncode, 0)
        self.assertIn("不一致", push_uncommitted.stderr)

        # Commit fix -> push succeeds!
        run_cmd(["git", "-C", str(repo), "add", "src/billing/core.py"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "pay returns 4"])
        push_ok2 = run_cmd(["git", "-C", str(repo), "push", "origin", "feat/ok"], env=env)
        self.assertEqual(push_ok2.returncode, 0, push_ok2.stderr)

        # Untracked .jstack/scratch/task-contract.md: verify -> commit code -> push MUST succeed, and tampering still caught!
        (repo / ".jstack/scratch").mkdir(parents=True, exist_ok=True)
        scratch_contract = repo / ".jstack/scratch/task-contract.md"
        scratch_contract.write_text(
            "---\nallowed_globs:\n  - \"src/billing/**\"\nrequired_checks:\n  - \"python3 tests/billing/test_core.py\"\n---\n",
            encoding="utf-8",
        )
        self.assertEqual(
            run_cmd([str(JSTACK), "contract", "lock", str(scratch_contract), "--repo", str(repo)], env=env).returncode,
            0,
        )
        (repo / "src/billing/core.py").write_text("def pay():\n    return 5\n", encoding="utf-8")
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=env).returncode, 0)
        run_cmd(["git", "-C", str(repo), "add", "src/billing/core.py"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "pay returns 5"])
        push_scratch = run_cmd(["git", "-C", str(repo), "push", "origin", "feat/ok"], env=env)
        self.assertEqual(push_scratch.returncode, 0, push_scratch.stdout + push_scratch.stderr)
        scratch_contract.write_text("---\nallowed_globs:\n  - \"**\"\n---\n", encoding="utf-8")
        tamper_check = run_cmd([str(JSTACK), "contract", "check", "--repo", str(repo)], env=env)
        self.assertNotEqual(tamper_check.returncode, 0)
        self.assertIn("CONTRACT_TAMPERED", tamper_check.stderr)
        self.assertEqual(run_cmd([str(JSTACK), "contract", "unlock", "--repo", str(repo)], env=env).returncode, 0)

        # Tag push and remote branch deletion MUST BE ALLOWED even on dirty unverified tree!
        (repo / "src/billing/core.py").write_text("def pay():\n    return 999\n", encoding="utf-8")
        run_cmd(["git", "-C", str(repo), "tag", "v0.1.0", "HEAD"])
        tag_push = run_cmd(["git", "-C", str(repo), "push", "origin", "v0.1.0"], env=env)
        self.assertEqual(tag_push.returncode, 0, tag_push.stderr)
        del_push = run_cmd(["git", "-C", str(repo), "push", "origin", "--delete", "feat/ok"], env=env)
        self.assertEqual(del_push.returncode, 0, del_push.stderr)

        # Git worktree isolation: separate worktree gets its own receipt & uses shared pre-push hook
        run_cmd(["git", "-C", str(repo), "checkout", "--", "src/billing/core.py"])
        wt = self.base / "wt-branch"
        wt_res = run_cmd(["git", "-C", str(repo), "worktree", "add", "-q", str(wt), "-b", "feat/wt"])
        self.assertEqual(wt_res.returncode, 0, wt_res.stderr)
        (wt / "src/billing/core.py").write_text("def pay():\n    return 4\n", encoding="utf-8")
        run_cmd(["git", "-C", str(wt), "add", "src/billing/core.py"])
        run_cmd(["git", "-C", str(wt), "commit", "-qm", "wt change"])
        wt_blocked = run_cmd(["git", "-C", str(wt), "push", "origin", "feat/wt"], env=env)
        self.assertNotEqual(wt_blocked.returncode, 0)
        wt_verify = run_cmd([str(JSTACK), "verify", "--repo", str(wt)], env=env)
        self.assertEqual(wt_verify.returncode, 0, wt_verify.stderr)
        wt_push = run_cmd(["git", "-C", str(wt), "push", "origin", "feat/wt"], env=env)
        self.assertEqual(wt_push.returncode, 0, wt_push.stderr)

        # Uninstall cleans up jstack pre-push hook; non-jstack hook is protected
        uninst = run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(repo)], env=env)
        self.assertEqual(uninst.returncode, 0, uninst.stderr)
        self.assertEqual(
            run_cmd([str(JSTACK), "pre-push", "status", "--repo", str(repo)], env=env).stdout.strip(),
            "uninstalled",
        )
        custom_hook = repo / ".git/hooks/pre-push"
        custom_hook.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
        protect_inst = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=env)
        self.assertNotEqual(protect_inst.returncode, 0)
        self.assertIn("非 jstack 管理", protect_inst.stderr)

    def test_cli_help_does_not_leak_tmpdir(self) -> None:
        tmpdir = self.base / "tmp-clean"
        tmpdir.mkdir()
        env = self._with_env({"TMPDIR": str(tmpdir)})
        for sub in ("contract", "verify", "check-receipt", "pre-push"):
            res = run_cmd([str(JSTACK), sub, "--help"], env=env)
            self.assertEqual(res.returncode, 0, f"{sub} --help 失败：{res.stderr}")
            self.assertEqual(list(tmpdir.iterdir()), [], f"{sub} 泄漏临时目录")


if __name__ == "__main__":
    unittest.main()
