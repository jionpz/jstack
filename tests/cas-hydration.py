"""Tests for global CAS store, read-only hydration, Git worktree exclude, doctor, and migrate-cas."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"


def run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env is not None:
        merged.update(env)
    return subprocess.run(
        args,
        cwd=cwd or REPO,
        env=merged,
        text=True,
        capture_output=True,
        check=False,
    )


def init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ["git", "-C", str(path), "init", "-q", "-b", "main"],
        ["git", "-C", str(path), "config", "user.name", "Tester"],
        ["git", "-C", str(path), "config", "user.email", "tester@example.invalid"],
        ["git", "-C", str(path), "config", "commit.gpgsign", "false"],
    ):
        res = run_cmd(cmd)
        assert res.returncode == 0, res.stderr
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    assert run_cmd(["git", "-C", str(path), "add", "README.md"]).returncode == 0
    assert run_cmd(["git", "-C", str(path), "commit", "-qm", "init"]).returncode == 0


def copy_jstack_checkout(dest: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {n for n in names if n in ("__pycache__", "node_modules", ".git", ".scratch") or n.endswith(".pyc")}

    shutil.copytree(REPO / "plugins", dest / "plugins", symlinks=True, ignore=_ignore)
    shutil.copytree(REPO / ".claude-plugin", dest / ".claude-plugin", symlinks=True, ignore=_ignore)
    shutil.copytree(REPO / "scripts", dest / "scripts", symlinks=True, ignore=_ignore)
    shutil.copytree(REPO / "src", dest / "src", symlinks=True, ignore=_ignore)
    shutil.copy2(REPO / "package.json", dest / "package.json")
    shutil.copy2(REPO / "jstack", dest / "jstack")
    (dest / "jstack").chmod(0o755)


class CasHydrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / "home"
        self.cas_dir = self.base / "cas"
        self.home.mkdir()
        self.env = {
            "HOME": str(self.home),
            "JSTACK_CAS_DIR": str(self.cas_dir),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Tester",
            "GIT_AUTHOR_EMAIL": "tester@example.invalid",
            "GIT_COMMITTER_NAME": "Tester",
            "GIT_COMMITTER_EMAIL": "tester@example.invalid",
        }

    def tearDown(self) -> None:
        for directory, _, names in os.walk(self.base, followlinks=False):
            p = Path(directory)
            try:
                p.chmod(0o755)
            except OSError:
                pass
            for n in names:
                f = p / n
                if not f.is_symlink():
                    try:
                        f.chmod(0o644)
                    except OSError:
                        pass
        self.temp.cleanup()

    def test_cas_default_hardlink_readonly_and_zero_vendor_upgrade_diff(self) -> None:
        src_a = self.base / "jstack-a"
        copy_jstack_checkout(src_a)
        repo = self.base / "app-cas"
        init_git_repo(repo)

        res = run_cmd([str(src_a / "jstack"), "install", "--all", "--scope", "project", "--repo", str(repo)], env=self.env)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("vendor 模式 cas", res.stdout)

        lock = json.loads((repo / ".jstack/lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["vendor_mode"], "cas")
        tree = lock["vendor"]["tree"]

        # Verify CAS store populated and hardlinked read-only into .jstack/vendor
        cas_entry = self.cas_dir / tree
        self.assertTrue(cas_entry.is_dir())
        skill_rel = "plugins/flow/skills/route/SKILL.md"
        hook_rel = "plugins/flow/hooks/stop.sh"
        vendor_skill = repo / ".jstack/vendor" / skill_rel
        vendor_hook = repo / ".jstack/vendor" / hook_rel
        cas_skill = cas_entry / skill_rel
        cas_hook = cas_entry / hook_rel

        self.assertEqual(vendor_skill.stat().st_ino, cas_skill.stat().st_ino)
        self.assertEqual(stat.S_IMODE(vendor_skill.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(cas_skill.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(vendor_hook.stat().st_mode), 0o555)
        self.assertEqual(stat.S_IMODE(cas_hook.stat().st_mode), 0o555)

        # Verify info/exclude ignores .jstack/vendor while .gitignore stays untouched
        self.assertFalse((repo / ".gitignore").exists())
        exclude = (repo / ".git/info/exclude").read_text(encoding="utf-8")
        self.assertIn("/.jstack/vendor/", exclude)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "ls-files", ".jstack/vendor"], env=self.env).stdout.strip(), "")
        self.assertEqual(run_cmd(["git", "-C", str(repo), "commit", "-qm", "install cas"], env=self.env).returncode, 0)

        # Simulate jstack upgrade: bump flow version, refresh -> diff contains ONLY .jstack/lock.json (KPI-5)
        src_b = self.base / "jstack-b"
        copy_jstack_checkout(src_b)
        marker = src_b / "plugins/flow/protocols/note.txt"
        marker.write_text("v2 upgrade\n", encoding="utf-8")
        mf = src_b / "plugins/flow/.claude-plugin/plugin.json"
        data = json.loads(mf.read_text(encoding="utf-8"))
        data["version"] = "0.1.2+jstack.upgrade"
        mf.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        up = run_cmd([str(src_b / "jstack"), "refresh", "--repo", str(repo)], env=self.env)
        self.assertEqual(up.returncode, 0, up.stdout + up.stderr)
        diff_names = run_cmd(["git", "-C", str(repo), "status", "--short"], env=self.env).stdout.strip().splitlines()
        self.assertEqual([line.strip() for line in diff_names], ["M .jstack/lock.json"], diff_names)
        self.assertTrue((repo / ".jstack/vendor/plugins/flow/protocols/note.txt").is_file())
        self.assertEqual(run_cmd([str(src_b / "jstack"), "doctor", "--repo", str(repo)], env=self.env).returncode, 0)

    def test_committed_mode_and_bidirectional_mode_switch(self) -> None:
        repo = self.base / "app-mode"
        init_git_repo(repo)
        res = run_cmd(
            [str(JSTACK), "install", "--scope", "project", "--vendor-mode", "committed", "--repo", str(repo)],
            env=self.env,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        lock = json.loads((repo / ".jstack/lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["vendor_mode"], "committed")
        vendor_skill = repo / ".jstack/vendor/plugins/flow/skills/route/SKILL.md"
        self.assertTrue(bool(vendor_skill.stat().st_mode & stat.S_IWUSR))
        self.assertEqual(run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env).returncode, 0)
        tracked = run_cmd(["git", "-C", str(repo), "ls-files", ".jstack/vendor"], env=self.env).stdout
        self.assertIn(".jstack/vendor/plugins/flow/skills/route/SKILL.md", tracked)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env).returncode, 0)

        # Switch cas <-> committed via refresh --vendor-mode
        to_cas = run_cmd([str(JSTACK), "refresh", "--vendor-mode", "cas", "--repo", str(repo)], env=self.env)
        self.assertEqual(to_cas.returncode, 0, to_cas.stdout + to_cas.stderr)
        self.assertEqual(stat.S_IMODE(vendor_skill.stat().st_mode), 0o444)
        self.assertIn("/.jstack/vendor/", (repo / ".git/info/exclude").read_text(encoding="utf-8"))

        # Dry-run back to committed should preview cleanly without failing on info/exclude
        dry_comm = run_cmd(
            [str(JSTACK), "refresh", "--vendor-mode", "committed", "--dry-run", "--repo", str(repo)],
            env=self.env,
        )
        self.assertEqual(dry_comm.returncode, 0, dry_comm.stdout + dry_comm.stderr)
        to_comm = run_cmd([str(JSTACK), "refresh", "--vendor-mode", "committed", "--repo", str(repo)], env=self.env)
        self.assertEqual(to_comm.returncode, 0, to_comm.stdout + to_comm.stderr)
        self.assertTrue(bool(vendor_skill.stat().st_mode & stat.S_IWUSR))
        self.assertNotIn("/.jstack/vendor/", (repo / ".git/info/exclude").read_text(encoding="utf-8"))
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env).returncode, 0)

    def test_hydrate_worktree_cross_mount_fallback_and_empty_cas_rebuild(self) -> None:
        repo = self.base / "app-wt"
        init_git_repo(repo)
        self.assertEqual(
            run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(repo)], env=self.env).returncode,
            0,
        )
        run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env)
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "add jstack cas"], env=self.env)

        wt = self.base / "app-wt-branch"
        wt_res = run_cmd(["git", "-C", str(repo), "worktree", "add", "-qb", "feat/x", str(wt)], env=self.env)
        self.assertEqual(wt_res.returncode, 0, wt_res.stderr)
        self.assertFalse((wt / ".jstack/vendor").exists())

        # Empty CAS completely + simulate cross-filesystem fallback (JSTACK_CAS_FORCE_COPY=1)
        shutil.rmtree(self.cas_dir)
        copy_env = {**self.env, "JSTACK_CAS_FORCE_COPY": "1"}
        hyd = run_cmd([str(JSTACK), "hydrate", "--repo", str(wt)], env=copy_env)
        self.assertEqual(hyd.returncode, 0, hyd.stdout + hyd.stderr)
        self.assertIn("copy", hyd.stdout)
        self.assertTrue((self.cas_dir / json.loads((wt / ".jstack/lock.json").read_text())["vendor"]["tree"]).is_dir())
        wt_skill = wt / ".jstack/vendor/plugins/flow/skills/route/SKILL.md"
        self.assertEqual(stat.S_IMODE(wt_skill.stat().st_mode), 0o444)
        self.assertEqual(wt_skill.stat().st_nlink, 1)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(wt)], env=copy_env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(wt), "status", "--porcelain"], env=copy_env).stdout.strip(), "")

    def test_doctor_detects_unhydrated_writable_corrupt_cas_exclude_and_tracked(self) -> None:
        repo = self.base / "app-doc"
        init_git_repo(repo)
        self.assertEqual(
            run_cmd([str(JSTACK), "install", "--scope", "project", "--repo", str(repo)], env=self.env).returncode,
            0,
        )
        lock = json.loads((repo / ".jstack/lock.json").read_text(encoding="utf-8"))
        tree = lock["vendor"]["tree"]

        # 1. Writable file inside hydrated vendor
        v_skill = repo / ".jstack/vendor/plugins/flow/skills/route/SKILL.md"
        v_skill.chmod(0o644)
        bad_w = run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(bad_w.returncode, 0)
        self.assertIn("只读", bad_w.stderr)
        v_skill.chmod(0o444)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env).returncode, 0)

        # 2. Missing info/exclude entry
        exclude = repo / ".git/info/exclude"
        exclude.write_text("# empty\n", encoding="utf-8")
        bad_ex = run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(bad_ex.returncode, 0)
        self.assertIn("info/exclude", bad_ex.stderr)
        self.assertEqual(run_cmd([str(JSTACK), "hydrate", "--repo", str(repo)], env=self.env).returncode, 0)

        # 3. Tracked .jstack/vendor under cas mode
        self.assertEqual(run_cmd(["git", "-C", str(repo), "add", "-f", ".jstack/vendor/plugins/flow/skills/route/SKILL.md"], env=self.env).returncode, 0)
        bad_tr = run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(bad_tr.returncode, 0)
        self.assertIn("migrate-cas", bad_tr.stderr)
        run_cmd(["git", "-C", str(repo), "rm", "-rq", "--cached", ".jstack/vendor"], env=self.env)

        # 4. Missing CAS cache entry
        shutil.rmtree(self.cas_dir / tree)
        bad_cas = run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(bad_cas.returncode, 0)
        self.assertIn("CAS 缓存缺失", bad_cas.stderr)
        self.assertEqual(run_cmd([str(JSTACK), "hydrate", "--repo", str(repo)], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env).returncode, 0)

    def test_migrate_cas_lossless_and_dry_run(self) -> None:
        repo = self.base / "app-mig"
        init_git_repo(repo)
        self.assertEqual(
            run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--vendor-mode", "committed", "--repo", str(repo)], env=self.env).returncode,
            0,
        )
        run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env)
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "committed install"], env=self.env)
        before_tracked = run_cmd(["git", "-C", str(repo), "ls-files", ".jstack/vendor"], env=self.env).stdout.splitlines()
        self.assertGreater(len(before_tracked), 50)

        dry = run_cmd([str(JSTACK), "migrate-cas", "--dry-run", "--repo", str(repo)], env=self.env)
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertIn("--dry-run", dry.stdout)
        self.assertEqual(json.loads((repo / ".jstack/lock.json").read_text())["vendor_mode"], "committed")

        mig = run_cmd([str(JSTACK), "migrate-cas", "--repo", str(repo)], env=self.env)
        self.assertEqual(mig.returncode, 0, mig.stdout + mig.stderr)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "ls-files", ".jstack/vendor"], env=self.env).stdout.strip(), "")
        lock = json.loads((repo / ".jstack/lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["vendor_mode"], "cas")
        self.assertEqual(stat.S_IMODE((repo / ".jstack/vendor/plugins/flow/skills/route/SKILL.md").stat().st_mode), 0o444)
        self.assertIn("/.jstack/vendor/", (repo / ".git/info/exclude").read_text(encoding="utf-8"))
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "ls-files", ".jstack/vendor"], env=self.env).stdout.strip(), "")
        self.assertEqual(run_cmd(["git", "-C", str(repo), "commit", "-qm", "migrate to cas"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "status", "--porcelain"], env=self.env).stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
