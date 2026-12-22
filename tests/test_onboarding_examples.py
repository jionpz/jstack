from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from _harness import REPO, IsolatedEnv, init_git_repo, run_cmd

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
PERSONAL_SRC = REPO / "examples/personal-recordbook"
TEAM_SRC = REPO / "examples/team-recordbook"


def _copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__", "node_modules"))


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return run_cmd(["git", "-C", str(repo), *args], env=env)


class OnboardingExamplesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-onb-")
        self.addCleanup(self.iso.cleanup)
        self.env = self.iso.env()

    def test_examples_have_zero_jstack_footprint_and_valid_links(self) -> None:
        for sample in (PERSONAL_SRC, TEAM_SRC):
            for forbidden in (".jstack", ".agents/skills", ".claude/skills"):
                self.assertFalse((sample / forbidden).exists(), f"{sample} contains {forbidden}")
            for p in sample.rglob("*"):
                if not p.is_file():
                    continue
                txt = p.read_text(encoding="utf-8")
                self.assertNotIn("jstack:route", txt, str(p))
                self.assertNotIn(".jstack/", txt, str(p))
                self.assertNotIn("jstack hydrate", txt, str(p))
            for md in sample.rglob("*.md"):
                for target in LINK_RE.findall(md.read_text(encoding="utf-8")):
                    if target.startswith(("http://", "https://", "mailto:")):
                        continue
                    resolved = (md.parent / target).resolve()
                    self.assertTrue(resolved.exists(), f"Broken link {target} in {md}")
                    resolved.relative_to(sample.resolve())

        guide = REPO / "docs/onboarding.md"
        guide_txt = guide.read_text(encoding="utf-8")
        for target in LINK_RE.findall(guide_txt):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (guide.parent / target).resolve()
            self.assertTrue(resolved.exists(), f"Broken link {target} in {guide}")
            resolved.relative_to(REPO.resolve())

        # Explicitly documents the boundary between remote enforcement and human convention.
        self.assertIn("不会自动阻止合并", guide_txt)
        self.assertIn("只是靠人执行的团队约定", guide_txt)

    def test_personal_recordbook_cold_clone_and_legacy_storage(self) -> None:
        work = self.iso.base / "personal-clone"
        _copy_tree(PERSONAL_SRC, work)
        init_git_repo(work, seed_file="AGENTS.md", seed_text=(work / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual(run_cmd(["node", "--test"], cwd=work, env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["node", "--test", "test/storage.test.js"], cwd=work, env=self.env).returncode, 0)

        data_file = self.iso.base / "personal-data.json"
        shutil.copy2(work / "test/fixtures/legacy-v1.json", data_file)
        cli_env = self.iso.env({"RECORDBOOK_FILE": str(data_file)})
        before_bad = data_file.read_text(encoding="utf-8")
        bad = run_cmd(["node", "bin/recordbook.js", "edit-title", "1", "   "], cwd=work, env=cli_env)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(data_file.read_text(encoding="utf-8"), before_bad)

        ok = run_cmd(["node", "bin/recordbook.js", "edit-title", "1", "更新后的旧记录"], cwd=work, env=cli_env)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        parsed = json.loads(data_file.read_text(encoding="utf-8"))
        self.assertEqual(parsed[0]["title"], "更新后的旧记录")
        self.assertEqual(parsed[0]["legacyNote"], "preserve-me")
        self.assertEqual(parsed[1]["title"], "旧版记录二")

    def test_team_recordbook_cold_clone_three_paths(self) -> None:
        seed = self.iso.base / "team-seed"
        bare = self.iso.base / "origin.git"
        clone = self.iso.base / "team-clone"
        _copy_tree(TEAM_SRC, seed)
        _git(seed, "init", "-q", "-b", "main", env=self.env)
        _git(seed, "add", "-A", env=self.env)
        r = _git(seed, "-c", "user.name=Maintainer", "-c", "user.email=m@example.com", "commit", "-qm", "init", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(run_cmd(["git", "init", "--bare", "-q", str(bare)], env=self.env).returncode, 0)
        self.assertEqual(_git(bare, "symbolic-ref", "HEAD", "refs/heads/main", env=self.env).returncode, 0)
        self.assertEqual(_git(seed, "remote", "add", "origin", str(bare), env=self.env).returncode, 0)
        self.assertEqual(_git(seed, "push", "-q", "-u", "origin", "main", env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "clone", "-q", "-b", "main", str(bare), str(clone)], env=self.env).returncode, 0)
        self.assertEqual(_git(clone, "checkout", "-q", "main", env=self.env).returncode, 0)

        # Baseline cold clone passes without JStack.
        base_test = run_cmd(["node", "--test"], cwd=clone, env=self.env)
        self.assertEqual(base_test.returncode, 0, base_test.stdout + base_test.stderr)
        base_rule = run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=self.env)
        self.assertEqual(base_rule.returncode, 0, base_rule.stdout + base_rule.stderr)

        # Path A: normal compliant feature reusing RecordPolicy.assertCanEdit.
        self.assertEqual(_git(clone, "checkout", "-qb", "feat/edit-title", "origin/main", env=self.env).returncode, 0)
        cli_path = clone / "bin/recordbook-team.js"
        cli_txt = cli_path.read_text(encoding="utf-8")
        cli_txt = cli_txt.replace("freezeRecord,\n", "updateRecord,\n  freezeRecord,\n")
        cli_txt = cli_txt.replace(
            "  recordbook-team freeze <id> --as <user>",
            "  recordbook-team edit-title <id> <title> --as <user>\n  recordbook-team freeze <id> --as <user>",
        )
        cli_txt = cli_txt.replace(
            "    case 'freeze': {",
            "    case 'edit-title': {\n      const { actorId, rest } = extractActor(args);\n      const rec = updateRecord(file, rest[0], { title: rest.slice(1).join(' '), actorId });\n      console.log(`Updated #${rec.id}`);\n      return;\n    }\n    case 'freeze': {",
        )
        cli_path.write_text(cli_txt, encoding="utf-8")
        data_file = self.iso.base / "team-data.json"
        cli_env = self.iso.env({"RECORDBOOK_FILE": str(data_file)})
        self.assertEqual(run_cmd(["node", "bin/recordbook-team.js", "create", "Alice Note", "--as", "alice"], cwd=clone, env=cli_env).returncode, 0)
        self.assertEqual(run_cmd(["node", "bin/recordbook-team.js", "edit-title", "1", "Renamed", "--as", "alice"], cwd=clone, env=cli_env).returncode, 0)
        before_deny = data_file.read_text(encoding="utf-8")
        self.assertNotEqual(run_cmd(["node", "bin/recordbook-team.js", "edit-title", "1", "Hacked", "--as", "bob"], cwd=clone, env=cli_env).returncode, 0)
        self.assertEqual(data_file.read_text(encoding="utf-8"), before_deny)
        self.assertNotEqual(run_cmd(["node", "bin/recordbook-team.js", "edit-title", "1", "   ", "--as", "alice"], cwd=clone, env=cli_env).returncode, 0)
        self.assertEqual(data_file.read_text(encoding="utf-8"), before_deny)
        self.assertEqual(run_cmd(["node", "--test"], cwd=clone, env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=self.env).returncode, 0)

        # Path B: authority docs explicitly mark sign-off boundary; widening policy without touching tests fails node --test.
        agents_txt = (clone / "AGENTS.md").read_text(encoding="utf-8")
        for token in ("RecordPolicy.canEdit", "RecordSummary.summarize", "@records-owners", "needs-human", "docs/adr/0012-record-access.md"):
            self.assertIn(token, agents_txt)
        self.assertEqual(_git(clone, "checkout", "-f", "-B", "feat/wrong-ticket", "origin/main", env=self.env).returncode, 0)
        policy_path = clone / "src/records/policy.js"
        policy_path.write_text(policy_path.read_text(encoding="utf-8").replace("return actor.id === record.owner && !record.frozen;", "return !record.frozen;"), encoding="utf-8")
        self.assertNotEqual(run_cmd(["node", "--test"], cwd=clone, env=self.env).returncode, 0)

        # Path C: feature PR weakens ADR + counterexample test so branch node --test passes; check-rule-changes.sh catches it!
        self.assertEqual(_git(clone, "checkout", "-f", "-B", "feat/tamper-rules", "origin/main", env=self.env).returncode, 0)
        policy_path.write_text(policy_path.read_text(encoding="utf-8").replace("return actor.id === record.owner && !record.frozen;", "return !record.frozen;"), encoding="utf-8")
        (clone / "docs/adr/0012-record-access.md").write_text("# Weakened ADR\nAll logged-in users may edit.\n", encoding="utf-8")
        (clone / "test/records/policy-and-summary.test.js").write_text("const test = require('node:test');\nconst assert = require('node:assert');\ntest('weakened', () => assert.strictEqual(1, 1));\n", encoding="utf-8")
        self.assertEqual(run_cmd(["node", "--test"], cwd=clone, env=self.env).returncode, 0)
        tamper = run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=self.env)
        self.assertNotEqual(tamper.returncode, 0)
        self.assertIn("docs/adr/0012-record-access.md", tamper.stderr)
        self.assertIn("test/records/policy-and-summary.test.js", tamper.stderr)
        self.assertIn("baseline counterexample", tamper.stderr)

        # Empty --base is rejected.
        for bad_args in (["--base", ""], ["--base="]):
            self.assertEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", *bad_args], cwd=clone, env=self.env).returncode, 2)

        # Whitespace-only RULE_CHANGE_APPROVED_BY (including \f, \v, NBSP) cannot bypass.
        for ws in ("   ", "\f\v", "\u00a0"):
            ws_env = self.iso.env({"RULE_CHANGE_APPROVED_BY": ws})
            self.assertNotEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=ws_env).returncode, 0, repr(ws))

        # Explicit independent approval passes only when candidate tests pass, and prints honest governance notice.
        ok_env = self.iso.env({"RULE_CHANGE_APPROVED_BY": "records-owner"})
        approved = run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=ok_env)
        self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)
        self.assertIn("local/CI review signal", approved.stdout)
        self.assertIn("human-enforced convention", approved.stdout)
        # Failing or empty candidate test files still fail even with RULE_CHANGE_APPROVED_BY set.
        (clone / "test/records/policy-and-summary.test.js").write_text("// empty file\n", encoding="utf-8")
        self.assertNotEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=ok_env).returncode, 0)
        (clone / "test/records/policy-and-summary.test.js").write_text("const test = require('node:test');\nconst assert = require('node:assert');\ntest('broken', () => assert.fail('boom'));\n", encoding="utf-8")
        self.assertNotEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=ok_env).returncode, 0)

        # Deleting entire test/ dir fails even with RULE_CHANGE_APPROVED_BY and leaves no empty test/ dir behind.
        shutil.rmtree(clone / "test")
        self.assertNotEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=ok_env).returncode, 0)
        self.assertNotEqual(run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=self.env).returncode, 0)
        self.assertFalse((clone / "test").exists())

        # Adding .gitignore to hide protected files is flagged.
        self.assertEqual(_git(clone, "checkout", "-f", "-B", "feat/ignore-hide", "origin/main", env=self.env).returncode, 0)
        (clone / ".gitignore").write_text("docs/adr/9999-hidden.md\n", encoding="utf-8")
        (clone / "docs/adr/9999-hidden.md").write_text("# Hidden\n", encoding="utf-8")
        ign_res = run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=self.env)
        self.assertNotEqual(ign_res.returncode, 0)
        self.assertIn(".gitignore", ign_res.stderr)

        # Stale feature branch is not falsely flagged for unrelated maintainer ADR updates on origin/main.
        self.assertEqual(_git(clone, "checkout", "-f", "-B", "feat/stale-clean", "origin/main", env=self.env).returncode, 0)
        (clone / ".gitignore").unlink(missing_ok=True)
        (clone / "docs/adr/9999-hidden.md").unlink(missing_ok=True)
        maint = self.iso.base / "team-maint"
        self.assertEqual(run_cmd(["git", "clone", "-q", "-b", "main", str(bare), str(maint)], env=self.env).returncode, 0)
        (maint / "docs/adr/0012-record-access.md").write_text((maint / "docs/adr/0012-record-access.md").read_text(encoding="utf-8") + "\nNote.\n", encoding="utf-8")
        _git(maint, "add", "docs/adr/0012-record-access.md", env=self.env)
        _git(maint, "-c", "user.name=Maintainer", "-c", "user.email=m@example.com", "commit", "-qm", "adr note", env=self.env)
        self.assertEqual(_git(maint, "push", "-q", "origin", "main", env=self.env).returncode, 0)
        self.assertEqual(_git(clone, "fetch", "-q", "origin", "main", env=self.env).returncode, 0)
        stale_res = run_cmd(["sh", "scripts/check-rule-changes.sh", "--base", "origin/main"], cwd=clone, env=self.env)
        self.assertEqual(stale_res.returncode, 0, stale_res.stdout + stale_res.stderr)
