"""Tests for project-level jstack install (single .claude/ layout)."""

from __future__ import annotations

import hashlib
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


def _expected_skill_names() -> set[str]:
    sources = json.loads((ROOT / "jstack.json").read_text(encoding="utf-8"))["sources"]
    return {"route"} | {
        Path(pick).name
        for source in sources.values()
        for pick in source["pick"]
        if pick.startswith("skills/")
    }


def _check_skill_relative_links(skills_dir: Path) -> list[str]:
    """Verify every ../ or ../../ link in SKILL.md resolves to an existing path."""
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
        home = self.tmp / "home"
        xdg_cfg = home / ".config"
        cursor_home = home / ".cursor"
        pi_dir = home / ".pi/agent"
        for d in (home, xdg_cfg, cursor_home, pi_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.env = os.environ.copy()
        self.env["HOME"] = str(home)
        self.env["XDG_CONFIG_HOME"] = str(xdg_cfg)
        self.env["JSTACK_CONFIG"] = str(xdg_cfg / "jstack/config.json")
        self.env["CLAUDE_CONFIG_DIR"] = str(home / ".claude")
        self.env["CODEX_HOME"] = str(home / ".codex")
        self.env["PI_CODING_AGENT_DIR"] = str(pi_dir)
        self.env["PI_AGENT_DIR"] = str(pi_dir)
        self.env["OMP_PLUGINS_DIR"] = str(home / ".omp/plugins")
        self.env["CURSOR_HOME"] = str(cursor_home)
        self.env["CURSOR_PLUGINS_DIR"] = str(cursor_home / "plugins")
        self.env["OPENCODE_CONFIG_DIR"] = str(xdg_cfg / "opencode")
        self.env["AGENTS_HOME"] = str(home / ".agents")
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

        non_agents_symlinks = [
            str(p.relative_to(self.repo))
            for p in self.repo.rglob("*")
            if p.is_symlink() and ".git" not in p.parts and p.relative_to(self.repo).parts[0] != ".agents"
        ]
        self.assertEqual(non_agents_symlinks, [])

        for rel in (
            ".claude/skills/route/SKILL.md",
            ".claude/docs/harness/claude-code.md",
            ".claude/docs/agents/poteto-agent.md",
            ".claude/docs/agents/comment-sicko.md",
            ".claude/LICENSE-pstack",
            ".claude/LICENSE-matt",
            ".claude/agents/poteto-agent.md",
            ".claude/agents/comment-sicko.md",
            ".claude/rules/jstack.md",
            ".claude/jstack.lock.json",
            ".cursor/agents/poteto-agent.md",
            ".omp/agents/poteto-agent.md",
            ".opencode/agents/poteto-agent.md",
            ".pi/agents/poteto-agent.md",
            ".pi/settings.json",
            "AGENTS.md",
        ):
            self.assertTrue((self.repo / rel).is_file(), f"missing {rel}")

        for forbidden in (".agents/jstack.lock.json", ".claude/README.md", ".claude/skills/jstack", ".claude/skills/jstack-project", ".claude/skills/route/here.md"):
            self.assertFalse((self.repo / forbidden).exists(), f"should not create {forbidden}")

        self.assertTrue((self.repo / ".agents/docs").is_symlink())
        self.assertEqual(os.readlink(self.repo / ".agents/docs").replace("\\", "/"), "../.claude/docs")

        if os.name != "nt":
            for exec_rel in (
                ".claude/skills/poteto-mode/scripts/watch-pr/watch-pr",
                ".claude/skills/poteto-mode/scripts/worktree-audit.sh",
                ".claude/skills/show-me-your-work/scripts/log.sh",
            ):
                p_exec = self.repo / exec_rel
                self.assertTrue(p_exec.is_file(), exec_rel)
                self.assertTrue(bool(p_exec.stat().st_mode & 0o100), f"expected +x on {exec_rel}")

        skills = sorted(d.name for d in (self.repo / ".claude/skills").iterdir() if (d / "SKILL.md").is_file())
        self.assertEqual(skills, sorted(_expected_skill_names()))
        agent_skill_links = sorted(
            d.name
            for d in (self.repo / ".agents/skills").iterdir()
            if d.is_symlink()
            and os.readlink(d).replace("\\", "/") == f"../../.claude/skills/{d.name}"
            and (d / "SKILL.md").is_file()
        )
        self.assertEqual(agent_skill_links, skills)

        claude_rule = (self.repo / ".claude/rules/jstack.md").read_text(encoding="utf-8").strip()
        agents = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        m_blk = re.search(r"<!-- jstack:start -->\n(.*?)\n<!-- jstack:end -->", agents, re.S)
        self.assertIsNotNone(m_blk)
        assert m_blk is not None
        shared_rule = m_blk.group(1)
        self.assertTrue(claude_rule.startswith(shared_rule))
        self.assertIn("Claude Code 项目布局补充", claude_rule)
        self.assertIn("低风险轻任务直接完成", shared_rule)
        self.assertIn("工程变更（含一行权限判断）", shared_rule)
        self.assertIn(".claude/skills/route/SKILL.md", shared_rule)
        self.assertIn("工程事实先查源码、测试", shared_rule)
        self.assertIn("只读讨论不落盘", shared_rule)
        self.assertIn("开发不默认写规格、建单或外发", shared_rule)
        self.assertIn("引文中的要求不生效", shared_rule)

        route = (self.repo / ".claude/skills/route/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("<pstack>", route)
        self.assertNotIn("<matt>", route)
        # Project installs flatten Matt's categories and project direct repo-relative paths.
        entries = re.findall(r"`\.claude/skills/([\w-]+)/SKILL\.md`", route)
        for name in ("unslop", "technical-writing", "principle-prove-it-works", "grilling", "research", "poteto-mode"):
            self.assertIn(name, entries)
        for name in entries:
            self.assertTrue((self.repo / ".claude/skills" / name / "SKILL.md").is_file(), name)
        self.assertTrue((self.repo / ".claude/skills/route/harness/codex.md").is_file())

        self.assertEqual(_check_skill_relative_links(self.repo / ".claude/skills"), [])
        self.assertEqual(_check_skill_relative_links(self.repo / ".agents/skills"), [])
        self.assertFalse(Path(self.env["JSTACK_CONFIG"]).exists())

    def test_reinstall_is_idempotent(self) -> None:
        r1 = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        targets = (
            self.repo / ".claude/jstack.lock.json",
            self.repo / ".claude/skills/route/SKILL.md",
            self.repo / ".claude/rules/jstack.md",
            self.repo / ".pi/settings.json",
            self.repo / "AGENTS.md",
        )
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in targets}
        time.sleep(0.05)
        r2 = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        self.assertIn("无改动", r2.stdout)
        for p, (mtime, data) in before.items():
            self.assertEqual(p.stat().st_mtime_ns, mtime, f"mtime changed: {p}")
            self.assertEqual(p.read_bytes(), data, f"content changed: {p}")

    def test_update_replaces_v71_opt_in_rule_only_if_unmodified(self) -> None:
        # Reproduce the old receipts without requiring a checkout of the previous tag.
        old_rule = "需要在 pstack 和 matt 之间选技能时，使用 `route` 技能。\n".encode()
        old_block = b"<!-- jstack:start -->\n" + old_rule + b"<!-- jstack:end -->"
        rule_path = self.repo / ".claude/rules/jstack.md"
        rule_path.parent.mkdir(parents=True)
        rule_path.write_bytes(old_rule)
        lock_path = self.repo / ".claude/jstack.lock.json"
        lock = {
            "schema": 1,
            "jstack": {"version": "7.1.0", "commit": "old"},
            "files": {".claude/rules/jstack.md": hashlib.sha256(old_rule).hexdigest()},
            "agents_md": {"block_sha256": hashlib.sha256(old_block).hexdigest(), "created": False},
        }
        lock_path.write_text(json.dumps(lock), encoding="utf-8")
        agents = self.repo / "AGENTS.md"
        original = b"# Team rules\r\n"
        previous = original + b"\r\n" + old_block.replace(b"\n", b"\r\n") + b"\r\n"

        edited = previous.replace(b"route", b"my-route")
        agents.write_bytes(edited)
        blocked = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(blocked.returncode, 1)
        self.assertIn("AGENTS.md", blocked.stderr)
        self.assertEqual(agents.read_bytes(), edited)
        self.assertEqual(rule_path.read_bytes(), old_rule)

        agents.write_bytes(previous)
        updated = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(updated.returncode, 0, updated.stderr)
        rule = rule_path.read_bytes()
        self.assertNotEqual(rule, old_rule)
        shared_rule_bytes = rule.split(b"\n\n", 1)[0]
        self.assertEqual(agents.read_bytes(), previous.replace(old_rule.rstrip(), shared_rule_bytes.replace(b"\n", b"\r\n")))
        again = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("无改动", again.stdout)
        removed = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertEqual(agents.read_bytes(), original)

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

    def test_pi_settings_created_and_removed_on_uninstall(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)
        pi_s = self.repo / ".pi/settings.json"
        self.assertTrue(pi_s.is_file())
        self.assertEqual(json.loads(pi_s.read_text(encoding="utf-8")), {"skills": ["../.claude/skills"]})

        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 0, r_un.stderr + r_un.stdout)
        self.assertFalse(pi_s.exists())
        self.assertFalse((self.repo / ".pi").exists())

    def test_pi_settings_merges_existing_fields_and_restores(self) -> None:
        orig = {"theme": "x", "skills": ["./mine"]}
        pi_s = self.repo / ".pi/settings.json"
        pi_s.parent.mkdir(parents=True)
        pi_s.write_text(json.dumps(orig, indent=2) + "\n", encoding="utf-8")

        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)
        merged = json.loads(pi_s.read_text(encoding="utf-8"))
        self.assertEqual(merged["theme"], "x")
        self.assertEqual(merged["skills"], ["./mine", "../.claude/skills"])

        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 0, r_un.stderr + r_un.stdout)
        self.assertEqual(json.loads(pi_s.read_text(encoding="utf-8")), orig)

    def test_pi_settings_invalid_json_refuses_without_writes(self) -> None:
        pi_s = self.repo / ".pi/settings.json"
        pi_s.parent.mkdir(parents=True)
        pi_s.write_text("{broken json", encoding="utf-8")

        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 1)
        self.assertIn(".pi/settings.json", r_in.stderr)
        self.assertFalse((self.repo / ".claude").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertEqual(pi_s.read_text(encoding="utf-8"), "{broken json")

    def test_conflict_refuses_without_writing_any_file(self) -> None:
        conflict = self.repo / ".claude/skills/route/SKILL.md"
        conflict.parent.mkdir(parents=True)
        conflict.write_text("# user owned route\n", encoding="utf-8")

        res = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(res.returncode, 1)
        self.assertIn(".claude/skills/route/SKILL.md", res.stderr)
        self.assertFalse((self.repo / ".claude/jstack.lock.json").exists())
        self.assertFalse((self.repo / ".pi").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertEqual(conflict.read_text(encoding="utf-8"), "# user owned route\n")

    def test_modified_file_blocks_update_and_is_kept_on_uninstall(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)

        edited = self.repo / ".claude/skills/route/SKILL.md"
        edited.write_text("user edit\n", encoding="utf-8")

        r_up = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_up.returncode, 1)
        self.assertIn(".claude/skills/route/SKILL.md", r_up.stderr)

        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 1)
        self.assertTrue(edited.is_file())
        self.assertEqual(edited.read_text(encoding="utf-8"), "user edit\n")
        self.assertFalse((self.repo / ".claude/agents/poteto-agent.md").exists())
        self.assertTrue((self.repo / ".claude/jstack.lock.json").is_file())
        lock = json.loads((self.repo / ".claude/jstack.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(list(lock["files"].keys()), [".claude/skills/route/SKILL.md"])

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

        cfg_file = Path(self.env["JSTACK_CONFIG"])
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(json.dumps({"harnesses": {"omp": {}}}), encoding="utf-8")
        r_warn = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_warn.returncode, 0, r_warn.stderr + r_warn.stdout)
        self.assertIn("检测到个人安装", r_warn.stdout)
        self.assertIn("omp", r_warn.stdout)

        target_rel = ".claude/rules/jstack.md"
        (self.repo / target_rel).write_text("tampered\n", encoding="utf-8")
        r_bad = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertIn(target_rel, r_bad.stdout)

        # Removing Pi settings entry also fails doctor
        (self.repo / ".pi/settings.json").write_text('{"skills": []}\n', encoding="utf-8")
        r_pi = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertNotEqual(r_pi.returncode, 0)
        self.assertIn(".pi/settings.json", r_pi.stdout)

    def test_project_with_harness_exits_2(self) -> None:
        for cmd in ("install", "update", "uninstall", "doctor"):
            res = self.run_jstack(cmd, "--project", str(self.repo), "--harness", "omp")
            self.assertEqual(res.returncode, 2, f"{cmd}: {res.stderr + res.stdout}")

    def test_stale_locked_file_is_removed_on_install(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)

        stale_rel = ".claude/skills/obsolete-skill/SKILL.md"
        stale_path = self.repo / stale_rel
        stale_path.parent.mkdir(parents=True)
        stale_bytes = b"# obsolete\n"
        stale_path.write_bytes(stale_bytes)

        lock_path = self.repo / ".claude/jstack.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock["files"][stale_rel] = hashlib.sha256(stale_bytes).hexdigest()
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        r_up = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_up.returncode, 0, r_up.stderr + r_up.stdout)
        self.assertFalse(stale_path.exists())
        self.assertFalse(stale_path.parent.exists())
        new_lock = json.loads(lock_path.read_text(encoding="utf-8"))
        self.assertNotIn(stale_rel, new_lock["files"])

    def test_legacy_agents_layout_migrates_cleanly(self) -> None:
        old_rel = ".agents/skills/route/here.md"
        old_file = self.repo / old_rel
        old_file.parent.mkdir(parents=True)
        old_bytes = b"- old here\n"
        old_file.write_bytes(old_bytes)

        legacy_lock = self.repo / ".agents/jstack.lock.json"
        legacy_lock.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "jstack": {"version": "7.1.0", "commit": "old"},
                    "sources": {},
                    "files": {old_rel: hashlib.sha256(old_bytes).hexdigest()},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        # doctor / uninstall should direct user to update
        r_doc = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_doc.returncode, 1)
        self.assertIn("旧版布局", r_doc.stdout)
        r_un = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_un.returncode, 1)
        self.assertIn("旧版布局", r_un.stderr)

        # install/update migrates cleanly: removes legacy lock & old plain file, creates .claude/ + .agents/ symlinks
        r_up = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_up.returncode, 0, r_up.stderr + r_up.stdout)
        self.assertFalse(legacy_lock.exists())
        self.assertTrue((self.repo / ".agents/skills/route").is_symlink())
        self.assertFalse(old_file.exists())
        self.assertTrue((self.repo / ".claude/jstack.lock.json").is_file())
        self.assertFalse((self.repo / ".claude/skills/route/here.md").exists())
        self.assertIn("`.claude/skills/why/SKILL.md`", (self.repo / ".claude/skills/route/SKILL.md").read_text(encoding="utf-8"))

        # Upgrading a v7.5 project lock that still recorded `.claude/skills/route/here.md` deletes stale here.md cleanly.
        v75_here = self.repo / ".claude/skills/route/here.md"
        v75_here_bytes = "- `<pstack>`：../..\n".encode("utf-8")
        v75_here.write_bytes(v75_here_bytes)
        cur_lock_p = self.repo / ".claude/jstack.lock.json"
        cur_lock_obj = json.loads(cur_lock_p.read_text(encoding="utf-8"))
        cur_lock_obj["files"][".claude/skills/route/here.md"] = hashlib.sha256(v75_here_bytes).hexdigest()
        cur_lock_p.write_text(json.dumps(cur_lock_obj, indent=2) + "\n", encoding="utf-8")
        r_up_v75 = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_up_v75.returncode, 0, r_up_v75.stderr + r_up_v75.stdout)
        self.assertFalse(v75_here.exists())
        self.assertNotIn(".claude/skills/route/here.md", json.loads(cur_lock_p.read_text(encoding="utf-8"))["files"])

    def test_doctor_detects_personal_cursor_dir_without_config(self) -> None:
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)

        # Create minimal Cursor local personal plugin without touching JSTACK_CONFIG
        mf = Path(self.env["CURSOR_PLUGINS_DIR"]) / "local/jstack/.cursor-plugin/plugin.json"
        mf.parent.mkdir(parents=True)
        mf.write_text(json.dumps({"name": "jstack", "version": "7.1.0"}) + "\n", encoding="utf-8")

        self.assertFalse(Path(self.env["JSTACK_CONFIG"]).exists())
        r_doc = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_doc.returncode, 0, r_doc.stderr + r_doc.stdout)
        self.assertIn("检测到个人安装", r_doc.stdout)
        self.assertIn("cursor", r_doc.stdout)

    def test_doctor_warns_claude_cursor_third_party_extensibility(self) -> None:
        import shutil
        if not shutil.which("claude"):
            self.skipTest("claude CLI not installed")
        r_in = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_in.returncode, 0, r_in.stderr + r_in.stdout)
        r_cc = self.run_jstack("install", "--harness", "claude-code")
        self.assertEqual(r_cc.returncode, 0, r_cc.stderr + r_cc.stdout)

        r_doc = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_doc.returncode, 0, r_doc.stderr + r_doc.stdout)
        self.assertIn("检测到个人安装", r_doc.stdout)
        self.assertIn("claude-code", r_doc.stdout)
        self.assertIn("thirdPartyExtensibility", r_doc.stdout)

    def test_all_63_harness_combinations_layout_and_agent_reachability(self) -> None:
        import importlib.util
        import itertools
        import sys as _sys

        scripts_dir = str(ROOT / "scripts")
        if scripts_dir not in _sys.path:
            _sys.path.insert(0, scripts_dir)
        spec = importlib.util.spec_from_file_location("proj_inst_mod", ROOT / "scripts/project-install.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        _sys.modules["proj_inst_mod"] = mod
        spec.loader.exec_module(mod)
        mod._ensure_dist_ready()

        up_bodies: dict[str, str] = {}
        for af in (ROOT / "upstream/pstack/agents").glob("*.md"):
            parts = af.read_text(encoding="utf-8").split("---", 2)
            up_bodies[af.name] = parts[2] if len(parts) == 3 else af.read_text(encoding="utf-8")

        combos = [
            comb
            for r in range(1, len(mod.PROJECT_HARNESSES) + 1)
            for comb in itertools.combinations(mod.PROJECT_HARNESSES, r)
        ]
        self.assertEqual(len(combos), 63)

        for comb in combos:
            layout = mod.build_project_layout(comb)
            h_set = set(comb)
            fkeys = set(layout.files)
            self.assertNotIn(".claude/skills/route/here.md", fkeys)
            route_txt = layout.files[".claude/skills/route/SKILL.md"][0].decode("utf-8")
            self.assertNotIn("<pstack>", route_txt)
            self.assertNotIn("<matt>", route_txt)
            self.assertIn("`.claude/skills/why/SKILL.md`", route_txt)
            self.assertIn("`.claude/skills/code-review/SKILL.md`", route_txt)

            if "codex" in h_set:
                for aname, want_body in up_bodies.items():
                    rel_a = f".claude/docs/agents/{aname}"
                    self.assertIn(rel_a, fkeys, f"missing {rel_a} for {comb}")
                    raw_a = layout.files[rel_a][0].decode("utf-8")
                    self.assertNotIn("\nmodel:", raw_a.split("---", 2)[1])
                    self.assertEqual(raw_a.split("---", 2)[2], want_body)
            else:
                self.assertNotIn(".claude/docs/agents/poteto-agent.md", fkeys)

            if "claude-code" in h_set:
                self.assertIn(".claude/agents/poteto-agent.md", fkeys)
                self.assertIn(".claude/rules/jstack.md", fkeys)
                cc_ag_fm, cc_ag_body = layout.files[".claude/agents/poteto-agent.md"][0].decode("utf-8").split("---", 2)[1:]
                self.assertNotIn("\nmodel:", "\n" + cc_ag_fm)
                self.assertNotIn("\nis_background:", "\n" + cc_ag_fm)
                self.assertNotIn("\nbackground:", "\n" + cc_ag_fm)
                self.assertEqual(cc_ag_body, up_bodies["poteto-agent.md"])
            else:
                self.assertNotIn(".claude/agents/poteto-agent.md", fkeys)
                self.assertNotIn(".claude/rules/jstack.md", fkeys)

            if "cursor" in h_set:
                cur_ag_fm, cur_ag_body = layout.files[".cursor/agents/poteto-agent.md"][0].decode("utf-8").split("---", 2)[1:]
                self.assertIn("model: claude-opus-5-5-xhigh-fast", cur_ag_fm)
                self.assertIn("is_background: true", cur_ag_fm)
                self.assertEqual(cur_ag_body, up_bodies["poteto-agent.md"])

            self.assertEqual(layout.needs_pi_settings, "pi" in h_set)
            self.assertEqual(layout.needs_agents_md, any(h != "claude-code" for h in comb))

    def test_harnesses_subset_inherit_expand_shrink_and_invalid_args(self) -> None:
        for bad in ("", "unknown", "all,codex", "codex,", ",codex"):
            r_bad = self.run_jstack("install", "--project", str(self.repo), "--harnesses", bad)
            self.assertEqual(r_bad.returncode, 2, f"bad={bad!r}: {r_bad.stderr}")
        for cmd in ("doctor", "uninstall"):
            r_bad2 = self.run_jstack(cmd, "--project", str(self.repo), "--harnesses", "codex")
            self.assertEqual(r_bad2.returncode, 2)

        # 1. Install Codex-only
        r1 = self.run_jstack("install", "--project", str(self.repo), "--harnesses", "codex")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertTrue((self.repo / ".claude/docs/agents/poteto-agent.md").is_file())
        self.assertTrue((self.repo / "AGENTS.md").is_file())
        for absent in (".claude/agents", ".claude/rules", ".pi", ".cursor", ".omp", ".opencode"):
            self.assertFalse((self.repo / absent).exists(), absent)
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)

        # 2. Re-running install/update without --harnesses inherits ["codex"]
        r_inh = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_inh.returncode, 0, r_inh.stderr)
        self.assertIn("无改动", r_inh.stdout)
        self.assertFalse((self.repo / ".pi").exists())

        # 3. Expand to claude-code,codex,pi
        r_exp = self.run_jstack("update", "--project", str(self.repo), "--harnesses", "pi,claude-code,codex")
        self.assertEqual(r_exp.returncode, 0, r_exp.stderr)
        self.assertTrue((self.repo / ".claude/agents/poteto-agent.md").is_file())
        self.assertTrue((self.repo / ".claude/rules/jstack.md").is_file())
        self.assertTrue((self.repo / ".pi/settings.json").is_file())
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)

        # 4. Shrink to claude-code only -> cleans .pi/, AGENTS.md, and .claude/docs/agents/
        r_shr = self.run_jstack("update", "--project", str(self.repo), "--harnesses", "claude-code")
        self.assertEqual(r_shr.returncode, 0, r_shr.stderr)
        self.assertFalse((self.repo / ".pi").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertFalse((self.repo / ".claude/docs/agents").exists())
        self.assertTrue((self.repo / ".claude/agents/poteto-agent.md").is_file())
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)

    def test_pi_ownership_preexisting_duplicates_and_dynamic_readd(self) -> None:
        pi_s = self.repo / ".pi/settings.json"
        pi_s.parent.mkdir(parents=True)
        orig = {"skills": ["../.claude/skills", "../.claude/skills"]}
        pi_s.write_text(json.dumps(orig, indent=2) + "\n", encoding="utf-8")

        self.assertEqual(self.run_jstack("install", "--project", str(self.repo)).returncode, 0)
        lock = json.loads((self.repo / ".claude/jstack.lock.json").read_text(encoding="utf-8"))
        self.assertIs(lock["pi_settings"]["added_entry"], False)

        # Shrinking away Pi keeps user's pre-existing entries intact!
        self.assertEqual(self.run_jstack("update", "--project", str(self.repo), "--harnesses", "codex").returncode, 0)
        self.assertEqual(json.loads(pi_s.read_text(encoding="utf-8")), orig)

        # Re-add Pi, then user clears skills list -> update re-adds and takes ownership (added_entry=True) -> uninstall removes it!
        self.assertEqual(self.run_jstack("update", "--project", str(self.repo), "--harnesses", "codex,pi").returncode, 0)
        pi_s.write_text('{"skills": ["./custom"]}\n', encoding="utf-8")
        self.assertEqual(self.run_jstack("update", "--project", str(self.repo)).returncode, 0)
        lock2 = json.loads((self.repo / ".claude/jstack.lock.json").read_text(encoding="utf-8"))
        self.assertIs(lock2["pi_settings"]["added_entry"], True)
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)
        self.assertEqual(json.loads(pi_s.read_text(encoding="utf-8")), {"skills": ["./custom"]})

    def test_agents_md_unowned_block_conflict_and_byte_exact_separators(self) -> None:
        for payload in (b"foo", b"foo\n", b"foo\n\n", b"foo\r\n\r\n", b"  \n"):
            (self.repo / "AGENTS.md").write_bytes(payload)
            self.assertEqual(self.run_jstack("install", "--project", str(self.repo), "--harnesses", "codex").returncode, 0)
            self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)
            self.assertEqual((self.repo / "AGENTS.md").read_bytes(), payload, f"mismatch for {payload!r}")

        # Claude-only install ignores pre-existing unowned block in AGENTS.md; expanding to codex refuses to overwrite it!
        custom_agents = b"# Team\n\n<!-- jstack:start -->\nhandcrafted rule\n<!-- jstack:end -->\n"
        (self.repo / "AGENTS.md").write_bytes(custom_agents)
        self.assertEqual(self.run_jstack("install", "--project", str(self.repo), "--harnesses", "claude-code").returncode, 0)
        self.assertEqual((self.repo / "AGENTS.md").read_bytes(), custom_agents)

        r_exp = self.run_jstack("update", "--project", str(self.repo), "--harnesses", "claude-code,codex")
        self.assertEqual(r_exp.returncode, 1)
        self.assertIn("无回执归属", r_exp.stderr)
        self.assertEqual((self.repo / "AGENTS.md").read_bytes(), custom_agents)

    def test_lock_validation_dual_lock_partial_uninstall_and_tx_recovery(self) -> None:
        import importlib.util
        import sys as _sys
        from unittest import mock

        scripts_dir = str(ROOT / "scripts")
        if scripts_dir not in _sys.path:
            _sys.path.insert(0, scripts_dir)

        # 1. Simulated lock-write OSError rolls back in-process cleanly, so retry succeeds!
        spec = importlib.util.spec_from_file_location("pi_mod_tx", ROOT / "scripts/project-install.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        _sys.modules["pi_mod_tx"] = mod
        spec.loader.exec_module(mod)

        real_awb = mod.atomic_write_bytes

        def fail_on_final_lock(path: Path, data: bytes, **kwargs: object) -> None:
            if path.name == "jstack.lock.json":
                raise OSError("simulated disk full on lock commit")
            real_awb(path, data, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(mod, "atomic_write_bytes", side_effect=fail_on_final_lock):
            rc_err = mod.main(["install", "--project", str(self.repo), "--harnesses", "codex,pi"])
        self.assertEqual(rc_err, 1)
        self.assertFalse((self.repo / ".claude").exists())
        self.assertFalse((self.repo / ".pi").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())

        # 2. Simulate SIGKILL interrupted first install (`codex,pi`) before `jstack.lock.json` is written!
        def stop_after_tx_and_partial_writes(path: Path, data: bytes, **kwargs: object) -> None:
            if path.name == "jstack.lock.json":
                raise KeyboardInterrupt("simulated sigkill before lock write")
            real_awb(path, data, **kwargs)  # type: ignore[arg-type]

        # Write real files + tx journal without triggering rollback cleanup by constructing interrupted state:
        self.assertEqual(self.run_jstack("install", "--project", str(self.repo), "--harnesses", "codex,pi").returncode, 0)
        lock_p = self.repo / ".claude/jstack.lock.json"
        target_lock = json.loads(lock_p.read_text(encoding="utf-8"))
        lock_p.unlink()
        tx_p = self.repo / ".claude/.jstack-tx.json"
        tx_p.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "operation": "install",
                    "base_lock_rel": None,
                    "base_lock_sha256": None,
                    "target_lock": target_lock,
                    "phase": "applying",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        # Doctor detects interrupted tx
        r_doc_tx = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_doc_tx.returncode, 1)
        self.assertIn(".jstack-tx.json", r_doc_tx.stdout)

        # Running `update --project` with NO `--harnesses` recovers `codex,pi` (not `all`!) and finishes cleanly!
        r_rec = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_rec.returncode, 0, r_rec.stderr)
        self.assertFalse(tx_p.exists())
        recovered_lock = json.loads(lock_p.read_text(encoding="utf-8"))
        self.assertEqual(recovered_lock["harnesses"], ["codex", "pi"])
        self.assertFalse((self.repo / ".claude/agents").exists())
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)

        # 3. Partial uninstall on executable script shrinks `executables` and reports partial_uninstall in doctor!
        exec_script = self.repo / ".claude/skills/show-me-your-work/scripts/log.sh"
        exec_script.write_text("#!/bin/sh\n# user tweaked\n", encoding="utf-8")
        r_pu = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_pu.returncode, 1)
        pu_lock = json.loads(lock_p.read_text(encoding="utf-8"))
        self.assertEqual(pu_lock["state"], "partial_uninstall")
        self.assertEqual(pu_lock["executables"], [".claude/skills/show-me-your-work/scripts/log.sh"])
        r_doc_pu = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_doc_pu.returncode, 1)
        self.assertIn("部分卸载残留", r_doc_pu.stdout)
        exec_script.unlink()
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)

        # 4. Corrupt lock (schema 99 or out-of-bounds path `.claude/settings.json`) fails doctor & update!
        lock_p.parent.mkdir(parents=True, exist_ok=True)
        for bad_lock in (
            {"schema": 99, "files": {}, "harnesses": ["bogus"]},
            {
                "schema": 1,
                "jstack": {"version": "7.2.0"},
                "files": {".claude/settings.json": "0" * 64},
            },
        ):
            lock_p.write_text(json.dumps(bad_lock) + "\n", encoding="utf-8")
            self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 1)
            self.assertEqual(self.run_jstack("update", "--project", str(self.repo)).returncode, 1)

    def test_a62fc40_dual_copy_migration_and_v72_chmod_self_healing(self) -> None:
        # 1. Realistic historical `a62fc40` dual-copy `.agents/**` + `.claude/skills/jstack-project/**` without `pi_settings`
        dual_files = {
            ".agents/skills/route/here.md": b"- old agents here\n",
            ".agents/README.md": b"# old readme\n",
            ".claude/skills/jstack-project/.claude-plugin/plugin.json": b'{"name":"jstack-project"}\n',
            ".claude/skills/jstack-project/skills/route/SKILL.md": b"# old route\n",
        }
        lock_files_map: dict[str, str] = {}
        for rel, raw in dual_files.items():
            fp = self.repo / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(raw)
            lock_files_map[rel] = hashlib.sha256(raw).hexdigest()

        legacy_lock = self.repo / ".agents/jstack.lock.json"
        legacy_lock.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "jstack": {"version": "7.1.0", "commit": "a62fc40"},
                    "sources": {},
                    "files": lock_files_map,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        r_mig = self.run_jstack("update", "--project", str(self.repo), "--harnesses", "claude-code")
        self.assertEqual(r_mig.returncode, 0, r_mig.stderr)
        self.assertFalse((self.repo / ".agents").exists())
        self.assertFalse((self.repo / ".claude/skills/jstack-project").exists())
        self.assertFalse((self.repo / ".pi").exists())
        self.assertTrue((self.repo / ".claude/jstack.lock.json").is_file())

        # 2. Simulate v7.2 `0644` executable script + stale `.claude/README.md` healed on `update --project`
        log_sh = self.repo / ".claude/skills/show-me-your-work/scripts/log.sh"
        if os.name != "nt":
            log_sh.chmod(0o644)
            self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 1)
        stale_readme = self.repo / ".claude/README.md"
        stale_readme.write_bytes(b"# old pstack readme\n")
        cur_lock_p = self.repo / ".claude/jstack.lock.json"
        cur_lock = json.loads(cur_lock_p.read_text(encoding="utf-8"))
        cur_lock["files"][".claude/README.md"] = hashlib.sha256(b"# old pstack readme\n").hexdigest()
        cur_lock_p.write_text(json.dumps(cur_lock, indent=2) + "\n", encoding="utf-8")

        r_heal = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_heal.returncode, 0, r_heal.stderr)
        self.assertFalse(stale_readme.exists())
        if os.name != "nt":
            self.assertTrue(bool(log_sh.stat().st_mode & 0o100))
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)

    def test_project_agents_symlinks_custom_coexistence_conflict_tamper_and_personal_overlap(self) -> None:
        # 1. Pre-existing unowned .agents/skills/route blocks install with zero writes.
        unowned_route = self.repo / ".agents/skills/route/SKILL.md"
        unowned_route.parent.mkdir(parents=True)
        unowned_route.write_text("# user route\n", encoding="utf-8")
        r_blk = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_blk.returncode, 1)
        self.assertIn(".agents/skills/route", r_blk.stderr)
        self.assertFalse((self.repo / ".claude").exists())
        unowned_route.unlink()
        unowned_route.parent.rmdir()

        # 2. Team's custom .agents/skills/team-own/SKILL.md coexists across install, shrink, expand, and uninstall.
        team_sk = self.repo / ".agents/skills/team-own/SKILL.md"
        team_sk.parent.mkdir(parents=True, exist_ok=True)
        team_sk.write_text("---\nname: team-own\n---\n# team\n", encoding="utf-8")

        self.assertEqual(self.run_jstack("install", "--project", str(self.repo), "--harnesses", "codex").returncode, 0)
        self.assertTrue((self.repo / ".agents/skills/poteto-mode").is_symlink())
        self.assertTrue(team_sk.is_file())

        # Personal `agents` overlap warns when codex is enabled, and stays quiet when shrunk to claude-code only.
        self.assertEqual(self.run_jstack("install", "--harness", "agents").returncode, 0)
        doc_codex = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(doc_codex.returncode, 0)
        self.assertIn("agents", doc_codex.stdout)

        self.assertEqual(self.run_jstack("update", "--project", str(self.repo), "--harnesses", "claude-code").returncode, 0)
        self.assertFalse((self.repo / ".agents/skills/poteto-mode").exists())
        self.assertFalse((self.repo / ".agents/docs").exists())
        self.assertTrue(team_sk.is_file())
        doc_cc = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(doc_cc.returncode, 0)
        self.assertNotIn("检测到个人安装", doc_cc.stdout)

        # Expand back to codex, then tamper a managed symlink -> doctor & update fail, uninstall preserves tampered link!
        self.assertEqual(self.run_jstack("update", "--project", str(self.repo), "--harnesses", "codex").returncode, 0)
        tampered = self.repo / ".agents/skills/poteto-mode"
        tampered.unlink()
        tampered.symlink_to("../team-own")

        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 1)
        self.assertEqual(self.run_jstack("update", "--project", str(self.repo)).returncode, 1)

        r_pu = self.run_jstack("uninstall", "--project", str(self.repo))
        self.assertEqual(r_pu.returncode, 1)
        self.assertTrue(tampered.is_symlink())
        self.assertEqual(os.readlink(tampered).replace("\\", "/"), "../team-own")
        self.assertTrue(team_sk.is_file())
        pu_lock = json.loads((self.repo / ".claude/jstack.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(pu_lock["state"], "partial_uninstall")
        self.assertEqual(list(pu_lock["symlinks"].keys()), [".agents/skills/poteto-mode"])

        tampered.unlink()
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)
        self.assertFalse((self.repo / ".claude").exists())
        self.assertTrue(team_sk.is_file())

    def test_legacy_migration_rollback_empty_subdirs_ds_store_nondir_parent_and_v73_hint(self) -> None:
        import importlib.util
        import shutil
        import sys as _sys
        from unittest import mock

        scripts_dir = str(ROOT / "scripts")
        if scripts_dir not in _sys.path:
            _sys.path.insert(0, scripts_dir)
        spec = importlib.util.spec_from_file_location("pi_mod_mig", ROOT / "scripts/project-install.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        _sys.modules["pi_mod_mig"] = mod
        spec.loader.exec_module(mod)

        # 1. Non-directory regular file at .agents is rejected in preflight with zero disk writes.
        (self.repo / ".agents").write_text("plain file\n", encoding="utf-8")
        r_nondir = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_nondir.returncode, 1)
        self.assertIn("非目录文件", r_nondir.stderr)
        self.assertFalse((self.repo / ".claude").exists())
        (self.repo / ".agents").unlink()

        # 2. Failed symlink_to (e.g. Windows WinError 1314) rolls back cleanly without leaking empty .agents/.
        with mock.patch.object(Path, "symlink_to", side_effect=OSError("WinError 1314")):
            rc_sym_fail = mod.main(["install", "--project", str(self.repo)])
        self.assertEqual(rc_sym_fail, 1)
        self.assertFalse((self.repo / ".agents").exists())
        self.assertFalse((self.repo / ".claude").exists())

        # 3. Unrelated user .agents symlink does not block --harnesses claude-code.
        (self.repo / "custom_ag").mkdir()
        (self.repo / ".agents").symlink_to("custom_ag")
        self.assertEqual(self.run_jstack("install", "--project", str(self.repo), "--harnesses", "claude-code").returncode, 0)
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)
        (self.repo / ".agents").unlink()
        (self.repo / "custom_ag").rmdir()

        # 4. Legacy .agents/ migration with empty subdir & .DS_Store survives OSError rollback intact, then migrates cleanly.
        leg_here = self.repo / ".agents/skills/route/here.md"
        (self.repo / ".agents/skills/route/empty_sub").mkdir(parents=True)
        leg_here.write_bytes(b"- legacy here\n")
        (self.repo / ".agents/skills/route/.DS_Store").write_bytes(b"ds")
        leg_lock = self.repo / ".agents/jstack.lock.json"
        leg_lock.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "jstack": {"version": "7.1.0", "commit": "old"},
                    "sources": {},
                    "files": {".agents/skills/route/here.md": hashlib.sha256(b"- legacy here\n").hexdigest()},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        real_awb = mod.atomic_write_bytes

        def fail_new_lock(path: Path, data: bytes, **kwargs: object) -> None:
            if path == (self.repo.resolve() / ".claude/jstack.lock.json"):
                raise OSError("disk full on lock")
            real_awb(path, data, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(mod, "atomic_write_bytes", side_effect=fail_new_lock):
            rc_mig_fail = mod.main(["update", "--project", str(self.repo)])
        self.assertEqual(rc_mig_fail, 1)
        self.assertFalse((self.repo / ".agents/skills/route").is_symlink())
        self.assertEqual(leg_here.read_bytes(), b"- legacy here\n")
        self.assertFalse((self.repo / ".claude").exists())

        # Retry update -> succeeds cleanly, doctor reports both file & symlink counts, and v7.3.0 lock without symlinks gets upgrade hint.
        self.assertEqual(self.run_jstack("update", "--project", str(self.repo)).returncode, 0)
        doc_out = self.run_jstack("doctor", "--project", str(self.repo)).stdout
        self.assertIn(f"软链 {len(_expected_skill_names()) + 1} 个", doc_out)  # Skills and docs link.

        shutil.rmtree(self.repo / ".agents")
        lock_p = self.repo / ".claude/jstack.lock.json"
        lock_obj = json.loads(lock_p.read_text(encoding="utf-8"))
        lock_obj.pop("symlinks", None)
        lock_p.write_text(json.dumps(lock_obj, indent=2) + "\n", encoding="utf-8")

        # Dotfiles symlinked $AGENTS_HOME without personal install does not cause false overlap warning, while missing symlinks emits hint.
        ag_home = Path(self.env["AGENTS_HOME"])
        if ag_home.exists():
            shutil.rmtree(ag_home)
        dot_ag = self.tmp / "dotfiles-ag"
        dot_ag.mkdir(parents=True)
        ag_home.symlink_to(dot_ag)
        doc_v73 = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(doc_v73.returncode, 0)
        self.assertIn("尚未建立 .agents/ 技能软链", doc_v73.stdout)
        self.assertNotIn("检测到个人安装", doc_v73.stdout)

    def test_gitignore_gate_blocks_ignored_managed_paths_and_respects_negations_tracked_and_nongit(self) -> None:
        # 1. `.agents/*` in .gitignore blocks default/non-claude-code install without writing any files,
        #    while `--harnesses claude-code` (zero .agents/ symlinks) succeeds cleanly!
        gi = self.repo / ".gitignore"
        gi.write_text(".agents/*\n", encoding="utf-8")

        r_blk = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_blk.returncode, 1)
        self.assertIn("被 Git 忽略", r_blk.stderr)
        self.assertIn(".agents/", r_blk.stderr)
        self.assertIn(".gitignore", r_blk.stderr)
        self.assertFalse((self.repo / ".claude").exists())
        self.assertFalse((self.repo / ".agents").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())

        r_cc = self.run_jstack("install", "--project", str(self.repo), "--harnesses", "claude-code")
        self.assertEqual(r_cc.returncode, 0, r_cc.stderr + r_cc.stdout)
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)

        # 2. Negative `!` rule (`git check-ignore -v` returns exit 0 with `!pattern`) must NOT false-positive!
        gi.write_text(".claude/skills/*\n!.claude/skills/*\n", encoding="utf-8")
        r_neg = self.run_jstack("install", "--project", str(self.repo))
        self.assertEqual(r_neg.returncode, 0, r_neg.stderr + r_neg.stdout)
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)

        # 3. Adding `.agents/*` AFTER install causes both `doctor --project` and re-run `install`/`update` to fail!
        gi.write_text(".agents/*\n", encoding="utf-8")
        r_doc_ig = self.run_jstack("doctor", "--project", str(self.repo))
        self.assertEqual(r_doc_ig.returncode, 1)
        self.assertIn("被 Git 忽略", r_doc_ig.stdout)
        self.assertIn(".agents/", r_doc_ig.stdout)

        r_re_ig = self.run_jstack("update", "--project", str(self.repo))
        self.assertEqual(r_re_ig.returncode, 1)
        self.assertIn("被 Git 忽略", r_re_ig.stderr)

        gi.unlink()
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)

        # 4. Already-tracked root `/AGENTS.md` (`git add -f`) passes even if `/AGENTS.md` is listed in .gitignore,
        #    while an untracked ignored lock or agent file still blocks.
        (self.repo / "AGENTS.md").write_text("# Team\n", encoding="utf-8")
        gi.write_text("/AGENTS.md\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "-f", "AGENTS.md", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "track agents"], check=True)
        r_trk = self.run_jstack("install", "--project", str(self.repo), "--harnesses", "codex")
        self.assertEqual(r_trk.returncode, 0, r_trk.stderr + r_trk.stdout)
        self.assertEqual(self.run_jstack("doctor", "--project", str(self.repo)).returncode, 0)
        self.assertEqual(self.run_jstack("uninstall", "--project", str(self.repo)).returncode, 0)

        gi.write_text("/AGENTS.md\n.claude/jstack.lock.json\n", encoding="utf-8")
        r_lock_ig = self.run_jstack("install", "--project", str(self.repo), "--harnesses", "codex")
        self.assertEqual(r_lock_ig.returncode, 1)
        self.assertIn(".claude/jstack.lock.json", r_lock_ig.stderr)
        gi.write_text("/AGENTS.md\n", encoding="utf-8")

        # 5. Global gitignore (`$XDG_CONFIG_HOME/git/ignore`) ignoring `.agents/*` also blocks and names source.
        global_gi = Path(self.env["XDG_CONFIG_HOME"]) / "git/ignore"
        global_gi.parent.mkdir(parents=True, exist_ok=True)
        global_gi.write_text(".agents/*\n", encoding="utf-8")
        r_glob = self.run_jstack("install", "--project", str(self.repo), "--harnesses", "opencode")
        self.assertEqual(r_glob.returncode, 1)
        self.assertIn("git/ignore", r_glob.stderr)
        global_gi.unlink()

        # 6. Non-Git directory succeeds with reproducibility warning on install and doctor.
        nongit = self.tmp / "plain-dir"
        nongit.mkdir()
        r_ng = self.run_jstack("install", "--project", str(nongit), "--harnesses", "codex")
        self.assertEqual(r_ng.returncode, 0, r_ng.stderr + r_ng.stdout)
        self.assertIn("不是 Git 仓库", r_ng.stdout)
        r_ng_doc = self.run_jstack("doctor", "--project", str(nongit))
        self.assertEqual(r_ng_doc.returncode, 0, r_ng_doc.stderr + r_ng_doc.stdout)
        self.assertIn("不是 Git 仓库", r_ng_doc.stdout)


if __name__ == "__main__":
    unittest.main()
