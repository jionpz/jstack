"""Tests for JStack v7 build, upgrade (including script & external-op audit), and all 9 check gates."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import jstack_core as core  # noqa: E402

from _harness import IsolatedEnv, REPO, disable_git_auto_gc, make_mini_workspace, run_cmd


def _clone_mini_workspace(dst: Path) -> Path:
    """Create a slim self-contained copy of the v7 workspace for destructive check/upgrade tests."""
    return make_mini_workspace(dst, include_scripts=False, include_dist=True)


class UpgradeAndCheckGatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-chk6-")
        self.addCleanup(self.iso.cleanup)

    def _run_check_capture(self, ws: Path) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = core.cmd_check(ws)
        return rc, buf.getvalue()

    def test_all_nine_check_gates_detect_breakage_precisely(self) -> None:
        ws = _clone_mini_workspace(self.iso.base / "ws")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 0, out)

        # Gate 1: tamper 1 character inside upstream/
        bf = ws / "upstream/pstack/skills/poteto-mode/SKILL.md"
        orig_bf = bf.read_text(encoding="utf-8")
        bf.write_text(orig_bf + "\n", encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 1", out)
        self.assertIn("upstream/pstack 内容与 jstack.json 的 tree 不一致", out)
        bf.write_text(orig_bf, encoding="utf-8")

        # Gate 3 (& 1): delete the poteto-mode entry
        bf.unlink()
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 3", out)
        self.assertIn("pstack:skills/poteto-mode/SKILL.md", out)
        bf.write_text(orig_bf, encoding="utf-8")
        core.build_dist(ws)

        # Gate 2: missing pick path, unpicked extra residue, & duplicate picked skill name
        shutil.rmtree(ws / "upstream/matt/skills/productivity/handoff")
        dup = ws / "upstream/matt/skills/productivity/architect"
        dup.mkdir(parents=True)
        (dup / "SKILL.md").write_text("---\nname: architect\n---\n", encoding="utf-8")
        extra_unpicked = ws / "upstream/matt/skills/productivity/unpicked-orphan"
        extra_unpicked.mkdir(parents=True)
        (extra_unpicked / "SKILL.md").write_text("---\nname: unpicked-orphan\n---\n", encoding="utf-8")
        cfg = json.loads((ws / "jstack.json").read_text(encoding="utf-8"))
        orig_matt_picks = list(cfg["sources"]["matt"]["pick"])
        cfg["sources"]["matt"]["pick"] = [*orig_matt_picks, "skills/productivity/architect"]
        cfg["sources"]["matt"]["tree"] = core.tree_hash(ws / "upstream/matt")
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 2", out)
        self.assertIn("skills/productivity/handoff", out)
        self.assertIn("存在未在 pick 中列出的多余文件", out)
        self.assertIn("技能重名 'architect'", out)
        shutil.rmtree(dup)
        shutil.rmtree(extra_unpicked)
        shutil.copytree(REPO / "upstream/matt/skills/productivity/handoff", ws / "upstream/matt/skills/productivity/handoff")
        cfg["sources"]["matt"]["pick"] = orig_matt_picks
        cfg["sources"]["matt"]["tree"] = core.tree_hash(ws / "upstream/matt")
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        core.build_dist(ws)

        # Gate 4 & build sync: change workflow in jstack.json -> Gate 4 fails until build updates route table
        orig_cfg_text = (ws / "jstack.json").read_text(encoding="utf-8")
        orig_route_text = (ws / "skills/route/SKILL.md").read_text(encoding="utf-8")
        cfg = json.loads(orig_cfg_text)
        cfg["workflow"][0]["use"] = ["matt:skills/engineering/research/SKILL.md"]
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 4", out)
        core.sync_route_workflow_table(ws)
        self.assertIn(
            f"| {cfg['workflow'][0]['when']} | `<matt>/skills/engineering/research/SKILL.md` |",
            (ws / "skills/route/SKILL.md").read_text(encoding="utf-8"),
        )
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 0, out)
        (ws / "jstack.json").write_text(orig_cfg_text, encoding="utf-8")
        (ws / "skills/route/SKILL.md").write_text(orig_route_text, encoding="utf-8")

        # Gate 5: no local role table or other configuration beyond the index and sources.
        cfg = json.loads(orig_cfg_text)
        cfg["pstack_roles"] = {"bug-fix": ["main"]}
        (ws / "jstack.json").write_text(json.dumps(cfg), encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 5", out)
        self.assertIn("pstack_roles", out)
        (ws / "jstack.json").write_text(orig_cfg_text, encoding="utf-8")

        # Gate 6: broken relative link inside a collected skill
        gr = ws / "upstream/matt/skills/productivity/grilling/SKILL.md"
        orig_gr = gr.read_text(encoding="utf-8")
        gr.write_text(orig_gr + "\nSee [broken](./does-not-exist.md).\n", encoding="utf-8")
        cfg = json.loads(orig_cfg_text)
        cfg["sources"]["matt"]["tree"] = core.tree_hash(ws / "upstream/matt")
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        core.build_dist(ws)
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 6", out)
        self.assertIn("./does-not-exist.md", out)
        gr.write_text(orig_gr, encoding="utf-8")

        # Gate 7: upstream claude-code.md adds a new mapping row (fails codex/pi/omp/opencode; exempts claude-code/cursor/generic)
        cc = ws / "upstream/pstack/docs/harness/claude-code.md"
        orig_cc = cc.read_text(encoding="utf-8")
        cc.write_text(orig_cc + "\n| `BrandNewCursorTool` | `NewClaudeTool` |\n", encoding="utf-8")
        cfg = json.loads(orig_cfg_text)
        cfg["sources"]["pstack"]["tree"] = core.tree_hash(ws / "upstream/pstack")
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        core.build_dist(ws)
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 7", out)
        self.assertIn("`BrandNewCursorTool`", out)
        self.assertNotIn("generic.md 缺少", out)
        self.assertNotIn("cursor.md 缺少", out)
        cc.write_text(orig_cc, encoding="utf-8")
        (ws / "jstack.json").write_text(orig_cfg_text, encoding="utf-8")
        core.build_dist(ws)

        # Gate 8: tamper agent body in dist/
        da = ws / "dist/opencode/pstack/agents/poteto-agent.md"
        da.write_text(da.read_text(encoding="utf-8") + "\nextra body line\n", encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 8", out)
        self.assertIn("poteto-agent.md 正文与上游不一致", out)
        core.build_dist(ws)

        # Gate 9: route > 165 lines
        (ws / "skills/route/SKILL.md").write_text(orig_route_text + "\n" * core.ROUTE_MAX_LINES + "extra\n", encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1)
        self.assertIn("检查 9", out)
        self.assertIn("超过上限 165 行", out)

    def test_route_only_indexes_skill_entries(self) -> None:
        skill = "pstack:skills/poteto-mode/SKILL.md"
        for row in (
            {"when": "修 bug", "use": []},
            {"when": "修 bug", "use": [skill, "pstack:skills/interrogate/SKILL.md"]},
            {"when": "修 bug", "use": [skill], "done": "PR-ready"},
            {"when": "修 bug", "use": ["pstack:skills/poteto-mode/playbooks/bug-fix.md"]},
            {"when": "修 bug", "use": ["pstack:skills/../agents/SKILL.md"]},
        ):
            with self.subTest(row=row), self.assertRaises(core.CoreError):
                core.workflow_entries({"workflow": [row]})

        route = (REPO / "skills/route/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`<pstack>/skills/poteto-mode/SKILL.md`", route)
        for token in ("PR-ready", "复核提交", "PASS+NOTES", "needs-human", "验证版本", "以本文为准"):
            self.assertNotIn(token, route)

    def test_upgrade_lists_scripts_and_external_ops_at_top_and_is_idempotent(self) -> None:
        ws = _clone_mini_workspace(self.iso.base / "ws-up")
        run_cmd(["git", "init", "-qb", "main"], cwd=ws)
        disable_git_auto_gc(ws)
        run_cmd(["git", "config", "user.name", "T"], cwd=ws)
        run_cmd(["git", "config", "user.email", "t@e.com"], cwd=ws)
        (ws / ".gitignore").write_text("dist/\n", encoding="utf-8")

        up_repo = self.iso.base / "matt-upstream"
        shutil.copytree(ws / "upstream/matt", up_repo)
        (up_repo / ".claude-plugin").mkdir(parents=True, exist_ok=True)
        (up_repo / ".claude-plugin/plugin.json").write_text('{"name":"mattpocock-skills","version":"1.3.2"}\n', encoding="utf-8")
        run_cmd(["git", "init", "-qb", "main"], cwd=up_repo)
        disable_git_auto_gc(up_repo)
        run_cmd(["git", "config", "user.name", "M"], cwd=up_repo)
        run_cmd(["git", "config", "user.email", "m@e.com"], cwd=up_repo)
        run_cmd(["git", "add", "-A"], cwd=up_repo)
        run_cmd(["git", "commit", "-qm", "v1.3.2"], cwd=up_repo)
        sha1 = run_cmd(["git", "rev-parse", "HEAD"], cwd=up_repo).stdout.strip()

        cfg = json.loads((ws / "jstack.json").read_text(encoding="utf-8"))
        cfg["sources"]["matt"]["repo"] = str(up_repo)
        cfg["sources"]["matt"]["sha"] = sha1
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=ws)
        run_cmd(["git", "commit", "-qm", "baseline"], cwd=ws)

        # Advance upstream to 1.4.0: add a new script inside a picked skill + an external op line `gh pr merge --auto`.
        (up_repo / ".claude-plugin/plugin.json").write_text('{"name":"mattpocock-skills","version":"1.4.0"}\n', encoding="utf-8")
        helper_sh = up_repo / "skills/productivity/grilling/helper.sh"
        helper_sh.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
        helper_sh.chmod(0o755)
        g_md = up_repo / "skills/productivity/grilling/SKILL.md"
        g_md.write_text(g_md.read_text(encoding="utf-8") + "\nRun `gh pr merge --auto` after review.\n", encoding="utf-8")
        unpicked = up_repo / "skills/engineering/implement"
        unpicked.mkdir(parents=True)
        (unpicked / "SKILL.md").write_text("---\nname: implement\n---\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=up_repo)
        run_cmd(["git", "commit", "-qm", "v1.4.0"], cwd=up_repo)
        sha2 = run_cmd(["git", "rev-parse", "HEAD"], cwd=up_repo).stdout.strip()

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = core.cmd_upgrade(ws, ["matt"])
        summary = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("1.4.0", summary)
        self.assertIn(sha2[:7], summary)
        self.assertFalse((ws / "upstream/matt/skills/engineering/implement").exists())

        # Verify the top two sections after the H2 title are scripts and external ops, both populated!
        idx_scripts = summary.index("### 新增或改动的脚本")
        idx_ext = summary.index("### 新增行里的对外操作")
        idx_ver = summary.index("### 版本与对比")
        self.assertLess(idx_scripts, idx_ext)
        self.assertLess(idx_ext, idx_ver)
        self.assertIn("- `skills/productivity/grilling/helper.sh`", summary[idx_scripts:idx_ext])
        self.assertIn("skills/productivity/grilling/SKILL.md:", summary[idx_ext:idx_ver])
        self.assertIn("gh pr merge --auto", summary[idx_ext:idx_ver])

        rc_chk, out_chk = self._run_check_capture(ws)
        self.assertEqual(rc_chk, 0, out_chk)

        # Commit upgraded state, run upgrade again -> zero working tree changes!
        run_cmd(["git", "add", "-A"], cwd=ws)
        run_cmd(["git", "commit", "-qm", "upgraded"], cwd=ws)
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            core.cmd_upgrade(ws, ["matt"])
        self.assertIn("上游没有变化", buf2.getvalue())
        self.assertEqual(run_cmd(["git", "status", "--porcelain"], cwd=ws).stdout.strip(), "")

    def test_pick_normalization_traversal_rejection_and_dynamic_skill_subset_install_doctor(self) -> None:
        ws = _clone_mini_workspace(self.iso.base / "ws-pick")
        shutil.copy2(REPO / "jstack", ws / "jstack")
        (ws / "jstack").chmod(0o755)
        shutil.copytree(REPO / "scripts", ws / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        # 1. `..`, absolute paths, invalid pick types, mixed `*`, file-level SKILL.md picks, and 0-skill picks are rejected cleanly.
        for bad_pick in ("../outside", "skills/../../escape", "/etc/passwd", ".", "./"):
            with self.assertRaises(core.CoreError):
                core.normalize_pick_entry(bad_pick, "matt")

        base_cfg = json.loads((ws / "jstack.json").read_text(encoding="utf-8"))
        for bad_val in (123, "skills/productivity/grilling", [], ["*", "LICENSE"], ["skills/productivity/grilling/SKILL.md"], ["LICENSE"]):
            bad_cfg = json.loads(json.dumps(base_cfg))
            bad_cfg["sources"]["matt"]["pick"] = bad_val
            (ws / "jstack.json").write_text(json.dumps(bad_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            rc_bad, out_bad = self._run_check_capture(ws)
            self.assertEqual(rc_bad, 1, f"expected rc=1 for matt.pick={bad_val!r}: {out_bad}")
            self.assertIn("检查 2", out_bad)

        # 2. `matt.pick = ["*"]` enumerates leaf `./skills/<cat>/<skill>` directories in Claude & Cursor plugin.json (never `["./skills"]`).
        star_cfg = json.loads(json.dumps(base_cfg))
        star_cfg["sources"]["matt"]["pick"] = ["*"]
        (ws / "jstack.json").write_text(json.dumps(star_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        core.build_dist(ws)
        matt_dir = ws / "upstream/matt"
        expected_skills = sorted(f"./{skill.parent.relative_to(matt_dir).as_posix()}" for skill in (matt_dir / "skills").glob("*/*/SKILL.md"))
        for mf_rel in ("dist/claude-code/matt/.claude-plugin/plugin.json", "dist/cursor/matt/.cursor-plugin/plugin.json"):
            mf_skills = json.loads((ws / mf_rel).read_text(encoding="utf-8"))["skills"]
            self.assertEqual(sorted(mf_skills), expected_skills)

        # 3. Subset `pstack.pick` without `.claude-plugin/plugin.json` still generates a valid Claude manifest with `"name": "pstack"`.
        (ws / "upstream/pstack/.claude-plugin/plugin.json").unlink()
        core.build_dist(ws)
        pstack_gen_mf = json.loads((ws / "dist/claude-code/pstack/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(pstack_gen_mf["name"], "pstack")
        shutil.copy2(REPO / "upstream/pstack/.claude-plugin/plugin.json", ws / "upstream/pstack/.claude-plugin/plugin.json")

        # 4. Inline triple-backtick span at line start (` ```foo``` `) does not swallow subsequent markdown links.
        links = core.extract_markdown_links("```foo``` fixed\n\nSee [doc](./real.md).\n")
        self.assertEqual(links, [(3, "./real.md")])

        # 4. `./` prefix in `pick` normalizes cleanly, AND removing `grilling` + `research` from `matt.pick`
        #    works end-to-end across `build`, `check`, `install`, and `doctor` (no hardcoded core skill list!).
        (ws / "jstack.json").write_text(json.dumps(base_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shutil.rmtree(ws / "upstream/matt/skills/productivity/grilling")
        shutil.rmtree(ws / "upstream/matt/skills/engineering/research")
        cfg = json.loads((ws / "jstack.json").read_text(encoding="utf-8"))
        cfg["sources"]["matt"]["pick"] = [
            f"./{p}" if idx == 0 else p
            for idx, p in enumerate(cfg["sources"]["matt"]["pick"])
            if p not in ("skills/productivity/grilling", "skills/engineering/research")
        ]
        cfg["sources"]["matt"]["tree"] = core.tree_hash(ws / "upstream/matt")
        cfg["workflow"] = [
            row for row in cfg["workflow"]
            if not any("grilling" in u or "research" in u for u in (row.get("use") or []))
        ]
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        core.sync_route_workflow_table(ws)
        core.build_dist(ws)
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 0, out)

        self.iso.write_shim("opencode", f"#!{sys.executable}\nimport sys\nif '--version' in sys.argv: print('2.6.7')\n")
        env = self.iso.env()
        for h in ("cursor", "opencode"):
            r_inst = run_cmd([str(ws / "jstack"), "install", "--harness", h], cwd=ws, env=env)
            self.assertEqual(r_inst.returncode, 0, r_inst.stdout + r_inst.stderr)
            r_doc = run_cmd([str(ws / "jstack"), "doctor", "--harness", h, "--json"], cwd=ws, env=env)
            self.assertEqual(r_doc.returncode, 0, r_doc.stdout + r_doc.stderr)
            self.assertTrue(json.loads(r_doc.stdout)["ok"])

    def test_dist_route_and_adapter_tampering_caught_by_check_and_rebuilt_on_install(self) -> None:
        ws = _clone_mini_workspace(self.iso.base / "ws-dist-tamper")
        shutil.copy2(REPO / "jstack", ws / "jstack")
        (ws / "jstack").chmod(0o755)
        shutil.copytree(REPO / "scripts", ws / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        # 1. Tamper dist/opencode/jstack/skills/route/SKILL.md -> Gate 8 fails!
        dist_route = ws / "dist/opencode/jstack/skills/route/SKILL.md"
        dist_route.write_text(dist_route.read_text(encoding="utf-8") + "\n<!-- harmless tamper marker -->\n", encoding="utf-8")
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("检查 8", out)
        self.assertIn("dist/opencode/jstack/skills/route", out)

        # 2. Running generic install detects dirty dist output stamp, rebuilds clean dist from repo, and never distributes tampered marker!
        exp_dir = self.iso.base / "clean-generic-out"
        r_inst = run_cmd([str(ws / "jstack"), "install", "--harness", "generic", "--dest", str(exp_dir)], cwd=ws, env=self.iso.env())
        self.assertEqual(r_inst.returncode, 0, r_inst.stdout + r_inst.stderr)
        self.assertNotIn("<!-- harmless tamper marker -->", (exp_dir / "route/SKILL.md").read_text(encoding="utf-8"))

        # 3. Tamper an adapter table in dist/codex/jstack/skills/route/harness/codex.md -> Gate 8 also fails!
        dist_adapter = ws / "dist/codex/jstack/skills/route/harness/codex.md"
        dist_adapter.write_text(dist_adapter.read_text(encoding="utf-8") + "\n<!-- adapter tamper -->\n", encoding="utf-8")
        rc2, out2 = self._run_check_capture(ws)
        self.assertEqual(rc2, 1, out2)
        self.assertIn("检查 8", out2)
        self.assertIn("harness/codex.md", out2)

    def test_dual_source_upgrade_is_atomic_when_second_source_fails(self) -> None:
        ws = _clone_mini_workspace(self.iso.base / "ws-dual-up")
        pstack_up = self.iso.base / "pstack-local-up"
        shutil.copytree(ws / "upstream/pstack", pstack_up / "harness/pstack/claude-code")
        run_cmd(["git", "init", "-qb", "main"], cwd=pstack_up)
        disable_git_auto_gc(pstack_up)
        run_cmd(["git", "config", "user.name", "P"], cwd=pstack_up)
        run_cmd(["git", "config", "user.email", "p@e.com"], cwd=pstack_up)
        mf = pstack_up / "harness/pstack/claude-code/.claude-plugin/plugin.json"
        mf_obj = json.loads(mf.read_text(encoding="utf-8"))
        mf_obj["version"] = "0.99.0"
        mf.write_text(json.dumps(mf_obj, indent=2) + "\n", encoding="utf-8")
        (pstack_up / "harness/pstack/claude-code/skills/poteto-mode/playbooks/bug-fix.md").write_text("### Bug fix v0.99\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=pstack_up)
        run_cmd(["git", "commit", "-qm", "pstack 0.99.0"], cwd=pstack_up)

        cfg = json.loads((ws / "jstack.json").read_text(encoding="utf-8"))
        orig_pstack_tree = cfg["sources"]["pstack"]["tree"]
        orig_pstack_ver = cfg["sources"]["pstack"]["version"]
        cfg["sources"]["pstack"]["repo"] = str(pstack_up)
        cfg["sources"]["matt"]["repo"] = str(self.iso.base / "nonexistent-matt-repo")
        (ws / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        with self.assertRaises(core.CoreError):
            core.cmd_upgrade(ws, [])

        # `upstream/pstack` and `jstack.json` remain completely consistent; Gate 1 passes!
        after_cfg = json.loads((ws / "jstack.json").read_text(encoding="utf-8"))
        self.assertEqual(after_cfg["sources"]["pstack"]["version"], orig_pstack_ver)
        self.assertEqual(after_cfg["sources"]["pstack"]["tree"], orig_pstack_tree)
        self.assertEqual(core.tree_hash(ws / "upstream/pstack"), orig_pstack_tree)
        rc, out = self._run_check_capture(ws)
        self.assertEqual(rc, 0, out)

    def test_bash32_compat_succeeds_in_non_git_source_archive(self) -> None:
        archive = _clone_mini_workspace(self.iso.base / "source-archive")
        shutil.copy2(REPO / "jstack", archive / "jstack")
        (archive / "jstack").chmod(0o755)
        shutil.copytree(REPO / "scripts", archive / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (archive / "tests").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "tests/bash32-compat.sh", archive / "tests/bash32-compat.sh")
        self.assertFalse((archive / ".git").exists())

        bash_bin = "/bin/bash" if Path("/bin/bash").is_file() else "bash"
        res = run_cmd([bash_bin, str(archive / "tests/bash32-compat.sh")], cwd=archive, env=self.iso.env())
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_curated_pstack_skills_have_no_dangling_calls_to_pruned_pstack_skills(self) -> None:
        import re

        pruned_pstack_skills = {
            "automate-me",
            "correct",
            "create-formal-verification-skill",
            "ketchup-video",
            "maintain-formal-verification-skill",
            "make-bot-ui",
            "no-prose",
            "poteto-help",
            "recall",
            "reflect",
            "reframe",
            "sharpen",
            "statechart",
        }
        # Documented optional prompt in setup-pstack step 8 (noted in local adapter/docs).
        documented_optional_refs = {
            ("skills/setup-pstack/SKILL.md", "create-formal-verification-skill"),
        }
        pstack_skills_root = REPO / "upstream/pstack/skills"
        picked_names = {d.name for d in pstack_skills_root.iterdir() if d.is_dir()}
        self.assertEqual(picked_names & pruned_pstack_skills, set())

        dangling: list[str] = []
        for md in sorted(pstack_skills_root.rglob("*.md")):
            rel_md = md.relative_to(REPO / "upstream/pstack").as_posix()
            text = md.read_text(encoding="utf-8")
            for pruned in sorted(pruned_pstack_skills):
                if (rel_md, pruned) in documented_optional_refs:
                    continue
                pat = re.compile(
                    rf"(?:\*\*{re.escape(pruned)}\*\*\s+skill|`/{re.escape(pruned)}`|(?<![A-Za-z0-9_.-])/{re.escape(pruned)}(?![A-Za-z0-9_./-])|\.\./{re.escape(pruned)}/)"
                )
                if pat.search(text):
                    dangling.append(f"{rel_md} -> {pruned}")
        self.assertEqual(dangling, [], f"Picked pstack skills reference pruned skills: {dangling}")
