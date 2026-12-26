"""Tests for project-level jstack install, update, doctor, and uninstall."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSTACK = str(ROOT / "jstack")
INLINE_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^>\n]+)>|([^\s)\"']+))(?:\s+[\"'][^\"']*[\"'])?\s*\)")
FENCE_RE = re.compile(r"^[ \t>]*(`{3,}|~{3,})")


def _expected_skill_count() -> int:
    count = 1  # route
    p_skills = ROOT / "dist/claude-code/pstack/skills"
    for d in p_skills.iterdir():
        if d.is_dir() and not d.name.startswith("."):
            count += 1
    m_skills = ROOT / "dist/claude-code/matt/skills"
    for cat in m_skills.iterdir():
        if cat.is_dir() and not cat.name.startswith("."):
            for d in cat.iterdir():
                if d.is_dir() and not d.name.startswith("."):
                    count += 1
    return count


def _check_skill_relative_links(skills_dir: Path) -> list[str]:
    """Verify ../../docs/... and ../<skill>/... links in SKILL.md resolve to existing paths."""
    errs: list[str] = []
    for sk in sorted(skills_dir.glob("*/SKILL.md")):
        text = sk.read_text(encoding="utf-8")
        in_fence = False
        fence_char = ""
        fence_len = 0
        for lineno, line in enumerate(text.splitlines(), 1):
            m = FENCE_RE.match(line)
            if m:
                marker = m.group(1)
                if not in_fence:
                    in_fence = True
                    fence_char = marker[0]
                    fence_len = len(marker)
                elif marker[0] == fence_char and len(marker) >= fence_len:
                    in_fence = False
                continue
            if in_fence:
                continue
            # strip inline code spans before scanning markdown links
            cleaned = re.sub(r"`[^`]*`", "", line)
            for lm in INLINE_LINK_RE.finditer(cleaned):
                raw_target = lm.group(1) or lm.group(2) or ""
                if not raw_target.startswith(("../", "../../")):
                    continue
                target_path = raw_target.split("#", 1)[0].split("?", 1)[0]
                if not target_path:
                    continue
                resolved = (sk.parent / target_path).resolve()
                if not (resolved.is_file() or resolved.is_dir()):
                    errs.append(f"{sk.relative_to(skills_dir)}:{lineno} -> {raw_target} (missing)")
    return errs


class ProjectInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jstack-proj-test-")
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.env = os.environ.copy()
        self.env["JSTACK_CONFIG"] = str(self.tmp / "config.json")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        subprocess.run(["git", "-C", str(self.repo), "-c", "init.defaultBranch=main", "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.com"], check=True)
        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_jstack(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [JSTACK, *args],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_install_layout_links_and_no_symlinks(self) -> None:
        res = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

        # No symlinks anywhere in repo
        symlinks = [str(p.relative_to(self.repo)) for p in self.repo.rglob("*") if p.is_symlink() and ".git" not in p.parts]
        self.assertEqual(symlinks, [])

        # Expected top-level and bridge paths present
        for rel in (
            ".agents/skills/route/SKILL.md",
            ".agents/skills/route/here.md",
            ".agents/docs/harness/claude-code.md",
            ".agents/LICENSE-pstack",
            ".agents/LICENSE-matt",
            ".agents/README.md",
            ".agents/jstack.lock.json",
            ".claude/skills/jstack-project/.claude-plugin/plugin.json",
            ".claude/skills/jstack-project/skills/route/SKILL.md",
            ".claude/skills/jstack-project/skills/route/here.md",
            ".claude/skills/jstack-project/docs/harness/claude-code.md",
            ".claude/skills/jstack-project/agents/poteto-agent.md",
            ".claude/skills/jstack-project/agents/comment-sicko.md",
            ".claude/skills/jstack-project/LICENSE-pstack",
            ".claude/skills/jstack-project/LICENSE-matt",
            ".claude/skills/jstack-project/README.md",
            ".claude/rules/jstack.md",
            ".cursor/agents/poteto-agent.md",
            ".omp/agents/poteto-agent.md",
            ".opencode/agents/poteto-agent.md",
            ".pi/agents/poteto-agent.md",
            "AGENTS.md",
        ):
            self.assertTrue((self.repo / rel).is_file(), f"missing {rel}")

        # Deprecated spike paths and old plugin directory must NOT exist
        for forbidden in (".agents/agents", ".agents/.claude-plugin", ".claude/settings.json", ".claude/skills/jstack"):
            self.assertFalse((self.repo / forbidden).exists(), f"should not create {forbidden}")

        # Skill counts match dist
        expected_n = _expected_skill_count()
        agents_skills = sorted(d.name for d in (self.repo / ".agents/skills").iterdir() if (d / "SKILL.md").is_file())
        claude_skills = sorted(d.name for d in (self.repo / ".claude/skills/jstack-project/skills").iterdir() if (d / "SKILL.md").is_file())
        self.assertEqual(len(agents_skills), expected_n)
        self.assertEqual(agents_skills, claude_skills)

        # here.md A vs C
        here_a = (self.repo / ".agents/skills/route/here.md").read_text(encoding="utf-8")
        here_c = (self.repo / ".claude/skills/jstack-project/skills/route/here.md").read_text(encoding="utf-8")
        self.assertIn("OMP、Pi、OpenCode、Cursor", here_a)
        self.assertIn("`<pstack>`：../..", here_a)
        self.assertIn("claude-code（项目插件 jstack-project", here_c)
        self.assertIn("jstack-project:", here_c)
        self.assertIn("harness/claude-code.md", here_c)
        self.assertIn("`<pstack>`：../..", here_c)

        # Relative links in both copies resolve
        self.assertEqual(_check_skill_relative_links(self.repo / ".agents/skills"), [])
        self.assertEqual(_check_skill_relative_links(self.repo / ".claude/skills/jstack-project/skills"), [])

        # Did not touch personal config
        self.assertFalse(Path(self.env["JSTACK_CONFIG"]).exists())

    def test_reinstall_is_idempotent(self) -> None:
        r1 = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        lock_p = self.repo / ".agents/jstack.lock.json"
        route_p = self.repo / ".agents/skills/route/here.md"
        agents_p = self.repo / "AGENTS.md"
        before = {
            p: (p.stat().st_mtime_ns, p.read_bytes())
            for p in (lock_p, route_p, agents_p)
        }
        time.sleep(0.05)
        r2 = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        self.assertIn("无改动", r2.stdout)
        for p, (mtime, data) in before.items():
            self.assertEqual(p.stat().st_mtime_ns, mtime, f"mtime changed: {p}")
            self.assertEqual(p.read_bytes(), data, f"content changed: {p}")

    def test_existing_agents_md_preserved_and_restored_byte_for_byte(self) -> None:
        orig = b"# My Project\n\nCustom rules stay here.\n"
        (self.repo / "AGENTS.md").write_bytes(orig)
        subprocess.run(["git", "-C", str(self.repo), "add", "AGENTS.md"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "add agents"], check=True)

        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)
        after_in = (self.repo / "AGENTS.md").read_bytes()
        self.assertTrue(after_in.startswith(orig))
        self.assertIn(b"<!-- jstack:start -->", after_in)
        self.assertIn(b"<!-- jstack:end -->", after_in)

        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 0, r_un.stderr + r_un.stdout)
        self.assertEqual((self.repo / "AGENTS.md").read_bytes(), orig)

    def test_conflict_refuses_without_writing_any_file(self) -> None:
        conflict = self.repo / ".agents/skills/route/SKILL.md"
        conflict.parent.mkdir(parents=True)
        conflict.write_text("# user owned route\n", encoding="utf-8")

        res = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(res.returncode, 1)
        self.assertIn(".agents/skills/route/SKILL.md", res.stderr)
        # No other file was written
        self.assertFalse((self.repo / ".agents/jstack.lock.json").exists())
        self.assertFalse((self.repo / ".claude").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertEqual(conflict.read_text(encoding="utf-8"), "# user owned route\n")

    def test_modified_file_blocks_update_and_is_kept_on_uninstall(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)

        edited = self.repo / ".agents/skills/route/here.md"
        edited.write_text("user edit\n", encoding="utf-8")

        r_up = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_up.returncode, 1)
        self.assertIn(".agents/skills/route/here.md", r_up.stderr)

        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 1)
        self.assertTrue(edited.is_file())
        self.assertEqual(edited.read_text(encoding="utf-8"), "user edit\n")
        self.assertFalse((self.repo / ".claude/skills/jstack-project/.claude-plugin/plugin.json").exists())
        self.assertTrue((self.repo / ".agents/jstack.lock.json").is_file())
        lock = json.loads((self.repo / ".agents/jstack.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(list(lock["files"].keys()), [".agents/skills/route/here.md"])

    def test_clean_uninstall_restores_git_status(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)
        self.assertTrue(
            subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        )
        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 0, r_un.stderr + r_un.stdout)
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(status, "")

    def test_doctor_healthy_modified_and_personal_overlap_warning(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)

        r_ok = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr + r_ok.stdout)

        # Simulate personal config containing omp -> warning only, still exit 0
        Path(self.env["JSTACK_CONFIG"]).write_text(json.dumps({"harnesses": {"omp": {}}}), encoding="utf-8")
        r_warn = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_warn.returncode, 0, r_warn.stderr + r_warn.stdout)
        self.assertIn("个人安装与项目安装同时存在", r_warn.stdout)

        # Edit a managed file -> doctor exits non-zero and prints path
        target_rel = ".claude/rules/jstack.md"
        (self.repo / target_rel).write_text("tampered\n", encoding="utf-8")
        r_bad = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertIn(target_rel, r_bad.stdout)

    def test_project_with_harness_exits_2(self) -> None:
        for cmd in ("install", "update", "uninstall", "doctor"):
            res = self.run_jstack(cmd, "--project", str(self.repo), "--harness", "omp")
            self.assertEqual(res.returncode, 2, f"{cmd}: {res.stderr + res.stdout}")

    def test_stale_locked_file_is_removed_on_install(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)

        stale_rel = ".agents/skills/obsolete-skill/SKILL.md"
        stale_path = self.repo / stale_rel
        stale_path.parent.mkdir(parents=True)
        stale_bytes = b"# obsolete\n"
        stale_path.write_bytes(stale_bytes)

        import hashlib
        lock_path = self.repo / ".agents/jstack.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock["files"][stale_rel] = hashlib.sha256(stale_bytes).hexdigest()
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        r_up = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_up.returncode, 0, r_up.stderr + r_up.stdout)
        self.assertFalse(stale_path.exists())
        self.assertFalse(stale_path.parent.exists())
        new_lock = json.loads(lock_path.read_text(encoding="utf-8"))
        self.assertNotIn(stale_rel, new_lock["files"])


if __name__ == "__main__":
    unittest.main()
