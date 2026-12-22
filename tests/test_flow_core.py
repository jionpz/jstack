"""Unit and integration tests for v5 standalone flow skills and legacy pre-push bridge."""
from __future__ import annotations

import json
import os
import stat
import sys
import unittest
from pathlib import Path

from _harness import FLOW_BUILT, JSTACK, REPO, IsolatedEnv, init_git_repo, run_cmd


class FlowCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-core-", seed_cas=True)
        self.addCleanup(self.iso.cleanup)
        self.env = self.iso.env()

    def test_verify_receipt_and_pre_push_hook_lifecycle(self) -> None:
        origin = self.iso.base / "origin.git"
        repo = self.iso.base / "app"
        init_git_repo(repo, with_origin=origin)
        (repo / ".jstack").mkdir()
        (repo / ".jstack/config.json").write_text(json.dumps({"verify": {"command": "test -f ok.flag", "timeout_s": 30}}), encoding="utf-8")
        (repo / "ok.flag").write_text("yes\n", encoding="utf-8")
        run_cmd(["git", "-C", str(repo), "add", "-A"], env=self.env)
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "add config"], env=self.env)

        # Install pre-push hook; push without receipt fails
        ins = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env)
        self.assertEqual(ins.returncode, 0, ins.stderr)
        self.assertIn("installed", run_cmd([str(JSTACK), "pre-push", "status", "--repo", str(repo)], env=self.env).stdout)
        bad_push = run_cmd(["git", "-C", str(repo), "push", "origin", "main"], env=self.env)
        self.assertNotEqual(bad_push.returncode, 0)
        self.assertIn("jstack verify", bad_push.stderr)

        # Run verify -> receipt matches commit tree -> push succeeds
        v_ok = run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=self.env)
        self.assertEqual(v_ok.returncode, 0, v_ok.stdout + v_ok.stderr)
        good_push = run_cmd(["git", "-C", str(repo), "push", "origin", "main"], env=self.env)
        self.assertEqual(good_push.returncode, 0, good_push.stderr)

        # Tag push and branch delete bypass receipt check
        run_cmd(["git", "-C", str(repo), "checkout", "-qb", "tmp-del"], env=self.env)
        run_cmd(["git", "-C", str(repo), "push", "origin", "tmp-del"], env=self.env)
        (repo / "extra.txt").write_text("new\n", encoding="utf-8")
        run_cmd(["git", "-C", str(repo), "add", "extra.txt"], env=self.env)
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "unverified"], env=self.env)
        run_cmd(["git", "-C", str(repo), "tag", "v0.0.1"], env=self.env)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "push", "origin", "v0.0.1"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(repo), "push", "origin", ":tmp-del"], env=self.env).returncode, 0)

        # Failing verify invalidates receipt; concurrent edit invalidates receipt
        (repo / "ok.flag").unlink()
        self.assertNotEqual(run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=self.env).returncode, 0)
        (repo / "ok.flag").write_text("yes\n", encoding="utf-8")
        conc = run_cmd([str(JSTACK), "verify", "--repo", str(repo), "--", "echo dirty >> extra.txt"], env=self.env)
        self.assertNotEqual(conc.returncode, 0)
        self.assertIn("工作树发生变更", conc.stderr)

        # Uninstall cleans standalone hook; coexists cleanly with user POSIX hook (stdin + exit 0); rejects non-POSIX
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(repo)], env=self.env).returncode, 0)
        hook_p = repo / ".git/hooks/pre-push"
        self.assertFalse(hook_p.exists())
        seen_log = self.iso.base / "user-hook-seen.txt"
        user_hook = f"#!/bin/sh\nwhile read lr ls rr rs; do echo \"$lr:$rr\" >> {seen_log}; done\nexit 0\n"
        hook_p.write_text(user_hook, encoding="utf-8")
        hook_p.chmod(0o755)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env).returncode, 0)
        # Unverified branch push is blocked despite user hook's exit 0
        blk = run_cmd(["git", "-C", str(repo), "push", "origin", "tmp-del"], env=self.env)
        self.assertNotEqual(blk.returncode, 0)
        self.assertIn("jstack verify", blk.stderr)
        # Tag push bypasses receipt check AND still passes full stdin to user hook
        run_cmd(["git", "-C", str(repo), "tag", "v0.0.2"], env=self.env)
        tag_ok = run_cmd(["git", "-C", str(repo), "push", "origin", "v0.0.2"], env=self.env)
        self.assertEqual(tag_ok.returncode, 0, tag_ok.stderr)
        self.assertIn("仅标签或删分支", tag_ok.stdout + tag_ok.stderr)
        self.assertIn("refs/tags/v0.0.2:refs/tags/v0.0.2", seen_log.read_text(encoding="utf-8"))
        # Verified branch push succeeds and replays full stdin to user hook
        run_cmd(["git", "-C", str(repo), "checkout", "--", "extra.txt"], env=self.env)
        self.assertEqual(run_cmd([str(JSTACK), "verify", "--repo", str(repo)], env=self.env).returncode, 0)
        br_ok = run_cmd(["git", "-C", str(repo), "push", "origin", "tmp-del"], env=self.env)
        self.assertEqual(br_ok.returncode, 0, br_ok.stderr)
        self.assertIn("refs/heads/tmp-del:refs/heads/tmp-del", seen_log.read_text(encoding="utf-8"))
        # Uninstall restores exact user hook
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(repo)], env=self.env).returncode, 0)
        self.assertEqual(hook_p.read_text(encoding="utf-8"), user_hook)

        # Empty existing pre-push file gets a valid #!/bin/sh shebang
        hook_p.write_text("", encoding="utf-8")
        hook_p.chmod(0o755)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env).returncode, 0)
        self.assertTrue(hook_p.read_text(encoding="utf-8").startswith("#!/bin/sh\n"))
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(repo)], env=self.env).returncode, 0)

        # Repo-local core.hooksPath works when invoked with --repo from another cwd
        (repo / ".githooks").mkdir()
        run_cmd(["git", "-C", str(repo), "config", "core.hooksPath", ".githooks"], env=self.env)
        loc_ins = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], cwd=self.iso.base, env=self.env)
        self.assertEqual(loc_ins.returncode, 0, loc_ins.stderr)
        self.assertTrue((repo / ".githooks/pre-push").is_file())
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(repo)], cwd=self.iso.base, env=self.env).returncode, 0)

        # Out-of-repo core.hooksPath targets (absolute, relative .., symlink escape, ~/) and empty hooksPath are rejected
        outside = self.iso.base / "outside-hooks"; outside.mkdir()
        (repo / ".githooks-link").symlink_to(outside)
        for bad_hp in (str(outside), "../outside-hooks", ".githooks-link", "~/my-hooks"):
            run_cmd(["git", "-C", str(repo), "config", "core.hooksPath", bad_hp], env=self.env)
            res_out = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], cwd=self.iso.base, env=self.env)
            self.assertNotEqual(res_out.returncode, 0, f"should reject core.hooksPath={bad_hp}")
            self.assertIn("越出仓库边界", res_out.stderr)
        run_cmd(["git", "-C", str(repo), "config", "core.hooksPath", ""], env=self.env)
        res_empty = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], cwd=self.iso.base, env=self.env)
        self.assertNotEqual(res_empty.returncode, 0)
        self.assertIn("为空", res_empty.stderr)
        (repo / ".githooks-link").unlink()
        run_cmd(["git", "-C", str(repo), "config", "--unset", "core.hooksPath"], env=self.env)

        # Default .git/hooks symlink escape and .git/hooks/pre-push symlink are rejected
        secret_t = outside / "secret"; secret_t.write_text("#!/bin/sh\necho keep\n", encoding="utf-8")
        hook_p.symlink_to(secret_t)
        res_sym = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(res_sym.returncode, 0)
        self.assertIn("符号链接", res_sym.stderr)
        self.assertTrue(hook_p.is_symlink())
        hook_p.unlink()
        saved_hooks = self.iso.base / "saved-hooks"
        (repo / ".git/hooks").rename(saved_hooks)
        (repo / ".git/hooks").symlink_to(outside)
        res_hdir = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(res_hdir.returncode, 0)
        self.assertIn("越出仓库边界", res_hdir.stderr)
        self.assertFalse((outside / "pre-push").exists())
        (repo / ".git/hooks").unlink()
        saved_hooks.rename(repo / ".git/hooks")

        # CRLF user POSIX hook restores exact original bytes on uninstall
        crlf_hook = b"#!/bin/sh\r\necho crlf-user\r\nexit 0\r\n"
        hook_p.write_bytes(crlf_hook)
        hook_p.chmod(0o755)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "pre-push", "uninstall", "--repo", str(repo)], env=self.env).returncode, 0)
        self.assertEqual(hook_p.read_bytes(), crlf_hook)

        hook_p.write_text("#!/usr/bin/env python3\nprint('hi')\n", encoding="utf-8")
        bad_non_posix = run_cmd([str(JSTACK), "pre-push", "install", "--repo", str(repo)], env=self.env)
        self.assertNotEqual(bad_non_posix.returncode, 0)
        self.assertIn("POSIX sh", bad_non_posix.stderr)

    def test_flow_plugin_is_standalone_markdown_only_without_config_or_gbrain_scripts(self) -> None:
        expected_files = {
            ".claude-plugin/plugin.json",
            ".cursor-plugin/plugin.json",
            "skills/route/SKILL.md",
            "skills/verify/SKILL.md",
            "skills/archive/SKILL.md",
        }
        for root in (REPO / "src/flow", FLOW_BUILT):
            actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()}
            self.assertEqual(actual, expected_files, str(root))
            self.assertFalse(any(p.endswith(".py") for p in actual), str(root))

        forbidden = (
            ".jstack/config.json",
            ".jstack/vendor",
            "jstack verify",
            "pre-push",
            "gbrain_sink",
            "memory.gbrain",
            "conventions_mode",
            "domain_docs.",
            "disable-model-invocation",
            "XS",
            "XL",
        )
        route_txt = (FLOW_BUILT / "skills/route/SKILL.md").read_text(encoding="utf-8")
        verify_txt = (FLOW_BUILT / "skills/verify/SKILL.md").read_text(encoding="utf-8")
        archive_txt = (FLOW_BUILT / "skills/archive/SKILL.md").read_text(encoding="utf-8")
        for name, txt in (("route", route_txt), ("verify", verify_txt), ("archive", archive_txt)):
            for tok in forbidden:
                self.assertNotIn(tok, txt, f"{name} must not contain {tok!r}")

        for tok in (
            "Read-only question",
            "Known-approach small fix",
            "Missing product or policy decision",
            "Needs design or breakdown",
            "Real defect or regression",
            "Picking up existing work",
            "When `spec` or `pstack` are absent",
            "write permissions or auth scope",
            "authoritative data or metric sources",
            "persistent models or schemas",
            "external dependencies or services",
            "public contracts",
            "accepted ADRs",
            "2 consecutive failures",
            "flow:verify",
            "PR-ready",
        ):
            self.assertIn(tok, route_txt)

        for tok in (
            "target-branch baseline",
            "propose",
            "never** self-certify compliance",
            "Bounded local change",
            "combined/integration check",
            "2 mutually blinded independent reviews with distinct proof duties",
            "Verdict: <pass|fail|blocked> | HEAD: <sha>",
            "do not claim `PR-ready`",
            "已答复",
            "等待决定",
            "验证失败或证据不足",
            "本地完成",
            "no CI configured",
            "已合并并收尾",
        ):
            self.assertIn(tok, verify_txt)

        for tok in (
            "Before final verification",
            "regression or counterexample test",
            "pointer link",
            "propose",
            "After verified merge",
            "gh issue comment",
            "task-created",
            "no built-in memory writer",
            "without explicit user approval",
        ):
            self.assertIn(tok, archive_txt)

    def test_curated_native_skills_and_pstack_playbooks_reachable(self) -> None:
        repo = self.iso.base / "curated"
        init_git_repo(repo)
        res = run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(repo)], env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        expected = {
            "route", "verify", "archive",
            "poteto-mode", "interrogate", "tdd", "blast-radius", "why", "how", "figure-it-out",
            "grill-with-docs", "grilling", "domain-modeling", "to-spec", "to-tickets", "wayfinder", "handoff", "setup-matt-pocock-skills",
        }
        for sdir in (".agents/skills", ".claude/skills"):
            self.assertEqual({p.name for p in (repo / sdir).iterdir()}, expected)
        # Relative playbooks and principles resolve cleanly through poteto-mode symlink
        pm = repo / ".agents/skills/poteto-mode"
        for rel in ("playbooks/bug-fix.md", "playbooks/refactoring.md", "playbooks/investigation.md", "../principle-prove-it-works/SKILL.md", "../../docs/harness/agents.md"):
            self.assertTrue((pm / rel).resolve().is_file(), f"missing {rel}")
        # No hooks or extensions created on fresh v4 install
        for obsolete in (".claude/settings.json", ".cursor/hooks.json", ".codex/hooks.json", ".pi/extensions/jstack-flow-gates.ts", ".omp/extensions/jstack-flow-gates.ts"):
            self.assertFalse((repo / obsolete).exists(), f"unexpected legacy file {obsolete}")
        # Flow skill invariants: standalone gap-driven route, baseline-first verify, high-value archive
        route_txt = (FLOW_BUILT / "skills/route/SKILL.md").read_text(encoding="utf-8")
        verify_txt = (FLOW_BUILT / "skills/verify/SKILL.md").read_text(encoding="utf-8")
        archive_txt = (FLOW_BUILT / "skills/archive/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("XS / Clear S", route_txt)
        for token in ("Ownership", "flow:verify", "flow:archive", "Attention Protocol", "2 consecutive failures", "needs-human", "PR-ready"):
            self.assertIn(token, route_txt)
        self.assertIn("single source of truth", verify_txt)
        self.assertIn("distinct proof duties", verify_txt)
        self.assertIn("Verdict: <pass|fail|blocked> | HEAD: <sha>", verify_txt)
        self.assertIn("target-branch baseline", verify_txt)
        self.assertIn("Before final verification", archive_txt)
        self.assertIn("without explicit user approval", archive_txt)
        self.assertIn("propose", archive_txt)
        self.assertIn("no built-in memory writer", archive_txt)


if __name__ == "__main__":
    unittest.main()
