"""Tests for JStack v7 read-only doctor CLI."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from _harness import IsolatedEnv, JSTACK, REPO, run_cmd


class DoctorV6Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-doc6-")
        self.addCleanup(self.iso.cleanup)
        self.env = self.iso.env()

    def test_help_fast_paths_do_not_leak_temp_files(self) -> None:
        tmp = self.iso.base / "td"
        tmp.mkdir()
        for cmd in ([str(JSTACK), "--help"], [str(JSTACK), "doctor", "--help"], [str(JSTACK), "install", "--help"], [str(JSTACK), "uninstall", "--help"]):
            res = run_cmd(cmd, env={**self.env, "TMPDIR": str(tmp)})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(list(tmp.iterdir()), [], f"{cmd} leaked temp files")

    def test_doctor_detects_clean_uninstalled_broken_here_partial_and_symlink(self) -> None:
        # Clean machine: all harnesses not_installed, exit 0.
        r0 = run_cmd([str(JSTACK), "doctor", "--json"], env=self.env)
        self.assertEqual(r0.returncode, 0, r0.stderr)
        d0 = json.loads(r0.stdout)
        self.assertTrue(d0["ok"])
        for h in ("claude-code", "codex", "pi", "omp", "cursor", "opencode", "agents"):
            self.assertEqual(d0["harnesses"][h]["status"], "not_installed")

        # Install cursor -> ok=True, here.ok=True.
        run_cmd([str(JSTACK), "install", "--harness", "cursor"], env=self.env)
        rc_ok = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(rc_ok.returncode, 0)
        rep_ok = json.loads(rc_ok.stdout)
        self.assertEqual(rep_ok["status"], "ok")
        self.assertTrue(rep_ok["here"]["ok"])

        # Corrupt a path inside here.md -> HERE_BROKEN (exit 1).
        here_p = Path(rep_ok["here"]["path"])
        orig_here = here_p.read_text(encoding="utf-8")
        here_p.write_text(orig_here.replace(str(self.iso.home), "/nonexistent/nowhere"), encoding="utf-8")
        rc_bad_here = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(rc_bad_here.returncode, 1)
        codes = {d["code"] for d in json.loads(rc_bad_here.stdout)["diagnostics"]}
        self.assertIn("HERE_BROKEN", codes)
        here_p.write_text(orig_here, encoding="utf-8")

        # Remove one plugin directory -> PARTIAL_INSTALL + HERE_BROKEN (exit 1).
        import shutil
        shutil.rmtree(self.iso.home / ".cursor/plugins/local/matt")
        rc_part = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(rc_part.returncode, 1)
        part_codes = {d["code"] for d in json.loads(rc_part.stdout)["diagnostics"]}
        self.assertIn("PARTIAL_INSTALL", part_codes)

        # External symlink in Cursor local plugins -> PLUGIN_BROKEN (exit 1).
        (self.iso.home / ".cursor/plugins/local/matt").symlink_to(REPO / "upstream/matt")
        rc_sym = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(rc_sym.returncode, 1)
        sym_codes = {d["code"] for d in json.loads(rc_sym.stdout)["diagnostics"]}
        self.assertIn("PLUGIN_BROKEN", sym_codes)

        # All 3 plugins disk_readable (e.g. missing .cursor-plugin/plugin.json) -> exit 1, ok=False, PLUGIN_INACTIVE.
        (self.iso.home / ".cursor/plugins/local/matt").unlink()
        shutil.copytree(REPO / "dist/cursor/matt", self.iso.home / ".cursor/plugins/local/matt")
        for p in ("pstack", "matt", "jstack"):
            (self.iso.home / f".cursor/plugins/local/{p}/.cursor-plugin/plugin.json").unlink()
        rc_inact = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(rc_inact.returncode, 1)
        rep_inact = json.loads(rc_inact.stdout)
        self.assertFalse(rep_inact["ok"])
        self.assertIn("PLUGIN_INACTIVE", {d["code"] for d in rep_inact["diagnostics"]})

    def test_doctor_malformed_user_config_returns_clean_error_without_traceback(self) -> None:
        exp_dir = self.iso.base / "standalone-exp"
        r_gen = run_cmd([str(JSTACK), "install", "--harness", "generic", "--dest", str(exp_dir)], env=self.env)
        self.assertEqual(r_gen.returncode, 0, r_gen.stderr)

        cfg_path = Path(self.env["JSTACK_CONFIG"])
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        bad_payloads = [
            "not-json-at-all",
            '["not", "an", "object"]',
            '{"harnesses": ["cursor"]}',
            '{"harnesses": {"cursor": "not-an-object"}}',
            '{"harnesses": {"claude": {"main": "sonnet"}}}',
            '{"harnesses": {"generic": "not-an-object"}}',
            '{"harnesses": {"generic": {"dest": 123}}}',
            '{"harnesses": {"generic": {"dest": "   "}}}',
        ]
        for raw in bad_payloads:
            cfg_path.write_text(raw + "\n", encoding="utf-8")
            for args in (["doctor"], ["doctor", "--json"], ["doctor", "--harness", "generic"], ["doctor", "--harness", "generic", "--json"]):
                res = run_cmd([str(JSTACK), *args], env=self.env)
                self.assertEqual(res.returncode, 1, f"expected rc=1 for {raw} with {args}: {res.stdout}{res.stderr}")
                self.assertNotIn("Traceback", res.stdout + res.stderr)
                if "--json" in args:
                    parsed = json.loads(res.stdout)
                    self.assertFalse(parsed["ok"])
            # Explicit `--dest <dir>` works standalone even when global JSTACK_CONFIG is malformed.
            r_exp = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(exp_dir), "--json"], env=self.env)
            self.assertEqual(r_exp.returncode, 0, r_exp.stdout + r_exp.stderr)

        # Symlinked JSTACK_CONFIG is also rejected cleanly.
        target_cfg = self.iso.base / "real-cfg.json"
        target_cfg.write_text('{"harnesses":{}}\n', encoding="utf-8")
        cfg_path.unlink()
        cfg_path.symlink_to(target_cfg)
        r_sym = run_cmd([str(JSTACK), "doctor", "--json"], env=self.env)
        self.assertEqual(r_sym.returncode, 1)
        self.assertFalse(json.loads(r_sym.stdout)["ok"])

    def test_doctor_detects_missing_workflow_method_files_with_harness_task_and_path(self) -> None:
        exp_dir = self.iso.base / "gen-wf-check"
        r_gen = run_cmd([str(JSTACK), "install", "--harness", "generic", "--dest", str(exp_dir)], env=self.env)
        self.assertEqual(r_gen.returncode, 0, r_gen.stderr)

        entry_md = exp_dir / "route/upstream/pstack/skills/poteto-mode/SKILL.md"
        self.assertTrue(entry_md.is_file())
        # A playbook is still checked for installation integrity even though only
        # its parent skill owns playbook selection.
        playbook = entry_md.parent / "playbooks/bug-fix.md"
        cfg = json.loads((REPO / "jstack.json").read_text(encoding="utf-8"))
        tasks = [row["when"] for row in cfg["workflow"] if row["use"] == ["pstack:skills/poteto-mode/SKILL.md"]]
        original = playbook.read_bytes()
        playbook.unlink()
        broken = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--json"], env=self.env)
        self.assertEqual(broken.returncode, 1)
        missing = json.loads(broken.stdout)["here"]["missing_workflow_files"]
        self.assertCountEqual(
            [(entry["task"], entry["path"]) for entry in missing],
            [(task, str(playbook)) for task in tasks],
        )
        playbook.write_bytes(original)
        entry_md.unlink()

        d_json = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(exp_dir), "--json"], env=self.env)
        self.assertEqual(d_json.returncode, 1, d_json.stdout + d_json.stderr)
        rep = json.loads(d_json.stdout)
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["here"]["ok"])
        wf_diags = [d for d in rep["diagnostics"] if d["code"] == "WORKFLOW_FILE_MISSING"]
        self.assertCountEqual(
            [(diag["harness"], diag["task"], diag["path"]) for diag in wf_diags],
            [("generic", task, str(entry_md)) for task in tasks],
        )

        d_txt = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(exp_dir)], env=self.env)
        self.assertEqual(d_txt.returncode, 1)
        self.assertIn("generic", d_txt.stdout)
        for task in tasks:
            self.assertIn(task, d_txt.stdout)
        self.assertIn("poteto-mode/SKILL.md", d_txt.stdout)

    def test_doctor_codex_query_failure_and_unregistered_cache_fail_loudly(self) -> None:
        import sys as _sys
        from test_personal_install import _fake_codex_shim

        self.iso.write_shim("codex", _fake_codex_shim())
        self.assertEqual(run_cmd([str(JSTACK), "install", "--harness", "codex"], env=self.env).returncode, 0)
        d_ok = run_cmd([str(JSTACK), "doctor", "--harness", "codex", "--json"], env=self.env)
        self.assertEqual(d_ok.returncode, 0, d_ok.stdout)

        # 1. `codex plugin list` fails (exit 42) -> doctor must report ok=False (PLUGIN_BROKEN), never infer active from cache!
        self.iso.write_shim("codex", "#!/bin/sh\necho 'codex list crashed' >&2\nexit 42\n")
        d_err = run_cmd([str(JSTACK), "doctor", "--harness", "codex", "--json"], env=self.env)
        self.assertEqual(d_err.returncode, 1, d_err.stdout)
        rep_err = json.loads(d_err.stdout)
        self.assertFalse(rep_err["ok"])
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in rep_err["diagnostics"]})

        # 2. `codex plugin list` returns empty `{"installed": []}` while cache dirs exist -> ok=False (PLUGIN_INACTIVE)!
        self.iso.write_shim("codex", f"#!{_sys.executable}\nprint('{{\"installed\": []}}')\n")
        d_empty = run_cmd([str(JSTACK), "doctor", "--harness", "codex", "--json"], env=self.env)
        self.assertEqual(d_empty.returncode, 1, d_empty.stdout)
        rep_empty = json.loads(d_empty.stdout)
        self.assertFalse(rep_empty["ok"])
        self.assertIn("PLUGIN_INACTIVE", {d["code"] for d in rep_empty["diagnostics"]})

    def test_doctor_omp_and_claude_query_disabled_unregistered_and_corrupt_json(self) -> None:
        import shutil
        import sys as _sys
        from test_personal_install import _fake_claude_shim, _fake_omp_shim

        self.iso.write_shim("omp", _fake_omp_shim())
        self.iso.write_shim("claude", _fake_claude_shim())
        self.assertEqual(run_cmd([str(JSTACK), "install", "--harness", "omp"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "install", "--harness", "claude-code"], env=self.env).returncode, 0)
        omp_pdir = Path(self.env["OMP_PLUGINS_DIR"])
        cc_dir = Path(self.env["CLAUDE_CONFIG_DIR"])

        # OMP: inactive old version cache dir alongside registered current version does NOT cause false SOURCE_CONFLICT.
        cur_j_cache = next((omp_pdir / "cache/plugins").glob("jstack___jstack___*"))
        shutil.copytree(cur_j_cache, omp_pdir / "cache/plugins/jstack___jstack___6.0.0-old")
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--harness", "omp"], env=self.env).returncode, 0)
        shutil.rmtree(omp_pdir / "cache/plugins/jstack___jstack___6.0.0-old")

        # OMP: disabled plugin in omp-plugins.lock.json -> PLUGIN_INACTIVE (rc=1).
        run_cmd(["omp", "plugin", "disable", "jstack"], env=self.env)
        r_dis = run_cmd([str(JSTACK), "doctor", "--harness", "omp", "--json"], env=self.env)
        self.assertEqual(r_dis.returncode, 1)
        self.assertIn("PLUGIN_INACTIVE", {d["code"] for d in json.loads(r_dis.stdout)["diagnostics"]})
        run_cmd(["omp", "plugin", "enable", "jstack"], env=self.env)

        # OMP: query exit 42 -> PLUGIN_BROKEN (rc=1); empty marketplace list -> PLUGIN_INACTIVE (rc=1).
        self.iso.write_shim("omp", "#!/bin/sh\necho crashed >&2\nexit 42\n")
        r_omp_err = run_cmd([str(JSTACK), "doctor", "--harness", "omp", "--json"], env=self.env)
        self.assertEqual(r_omp_err.returncode, 1)
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in json.loads(r_omp_err.stdout)["diagnostics"]})

        self.iso.write_shim("omp", f"#!{_sys.executable}\nprint('{{\"npm\":[],\"marketplace\":[]}}')\n")
        r_omp_unreg = run_cmd([str(JSTACK), "doctor", "--harness", "omp", "--json"], env=self.env)
        self.assertEqual(r_omp_unreg.returncode, 1)
        self.assertIn("PLUGIN_INACTIVE", {d["code"] for d in json.loads(r_omp_unreg.stdout)["diagnostics"]})

        # Claude Code: corrupt installed_plugins.json -> PLUGIN_BROKEN (rc=1, never not_installed/ok=True!).
        inst_p = cc_dir / "plugins/installed_plugins.json"
        orig_inst = inst_p.read_text(encoding="utf-8")
        inst_p.write_text("{corrupt\n", encoding="utf-8")
        r_cc_corrupt = run_cmd([str(JSTACK), "doctor", "--harness", "claude-code", "--json"], env=self.env)
        self.assertEqual(r_cc_corrupt.returncode, 1)
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in json.loads(r_cc_corrupt.stdout)["diagnostics"]})

        # Claude Code: empty installed_plugins.json while cache/receipts remain -> PLUGIN_INACTIVE (rc=1).
        inst_p.write_text('{"version": 2, "plugins": {}}\n', encoding="utf-8")
        r_cc_unreg = run_cmd([str(JSTACK), "doctor", "--harness", "claude-code", "--json"], env=self.env)
        self.assertEqual(r_cc_unreg.returncode, 1)
        self.assertIn("PLUGIN_INACTIVE", {d["code"] for d in json.loads(r_cc_unreg.stdout)["diagnostics"]})
        inst_p.write_text(orig_inst, encoding="utf-8")

        # Selection drift: extra unpicked skill inside jstack-owned cache dir is flagged PLUGIN_BROKEN,
        # whereas a third-party marketplace plugin (`pstack@thirdparty`) reports SOURCE_CONFLICT instead of drift.
        cc_inst_obj = json.loads(orig_inst)
        cc_pstack_ip = Path(cc_inst_obj["plugins"]["pstack@jstack"][0]["installPath"])
        stale_sk = cc_pstack_ip / "skills/poteto-help/SKILL.md"
        stale_sk.parent.mkdir(parents=True, exist_ok=True)
        stale_sk.write_text("---\nname: poteto-help\ndescription: old\n---\n", encoding="utf-8")
        r_drift = run_cmd([str(JSTACK), "doctor", "--harness", "claude-code", "--json"], env=self.env)
        self.assertEqual(r_drift.returncode, 1)
        rep_drift = json.loads(r_drift.stdout)
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in rep_drift["diagnostics"]})
        self.assertIn("poteto-help", json.dumps(rep_drift, ensure_ascii=False))
        shutil.rmtree(stale_sk.parent)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--harness", "claude-code"], env=self.env).returncode, 0)

    def test_doctor_agents_ignores_user_skills_and_detects_broken_symlinks(self) -> None:
        import shutil
        ag_home = Path(self.env["AGENTS_HOME"])
        user_sk = ag_home / "skills/user-custom-skill/SKILL.md"
        user_sk.parent.mkdir(parents=True, exist_ok=True)
        user_sk.write_text("---\nname: user-custom-skill\n---\n", encoding="utf-8")

        # User-owned ~/.agents/skills/* without jstack installed reports not_installed (ok=True).
        r_clean = run_cmd([str(JSTACK), "doctor", "--harness", "agents", "--json"], env=self.env)
        self.assertEqual(r_clean.returncode, 0, r_clean.stdout + r_clean.stderr)
        rep_clean = json.loads(r_clean.stdout)
        self.assertTrue(rep_clean["ok"])
        self.assertEqual(rep_clean["status"], "not_installed")

        # Install agents harness -> healthy.
        self.assertEqual(run_cmd([str(JSTACK), "install", "--harness", "agents"], env=self.env).returncode, 0)
        r_ok = run_cmd([str(JSTACK), "doctor", "--harness", "agents", "--json"], env=self.env)
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout)
        self.assertEqual(json.loads(r_ok.stdout)["status"], "ok")

        # Remove one managed skill symlink -> PLUGIN_BROKEN (exit 1).
        pm_link = ag_home / "skills/poteto-mode"
        target = pm_link.readlink()
        pm_link.unlink()
        r_miss = run_cmd([str(JSTACK), "doctor", "--harness", "agents", "--json"], env=self.env)
        self.assertEqual(r_miss.returncode, 1)
        rep_miss = json.loads(r_miss.stdout)
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in rep_miss["diagnostics"]})
        self.assertIn("poteto-mode", json.dumps(rep_miss, ensure_ascii=False))

        # Restore symlink -> healthy again, and user skill untouched.
        pm_link.symlink_to(target)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertTrue(user_sk.is_file())

        # Absolute symlink target (instead of relative ../jstack/route) is flagged PLUGIN_BROKEN consistently with update/uninstall.
        route_link = ag_home / "skills/route"
        orig_route_tgt = route_link.readlink()
        route_link.unlink()
        route_link.symlink_to(ag_home / "jstack/route")
        r_abs = run_cmd([str(JSTACK), "doctor", "--harness", "agents", "--json"], env=self.env)
        self.assertEqual(r_abs.returncode, 1)
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in json.loads(r_abs.stdout)["diagnostics"]})
        route_link.unlink()
        route_link.symlink_to(orig_route_tgt)

        # Codex + agents coexistence emits CODEX_AGENTS_OVERLAP warning while keeping ok=True (exit 0).
        from test_personal_install import _fake_codex_shim
        self.iso.write_shim("codex", _fake_codex_shim())
        self.assertEqual(run_cmd([str(JSTACK), "install", "--harness", "codex"], env=self.env).returncode, 0)
        r_coex = run_cmd([str(JSTACK), "doctor", "--harness", "agents", "--json"], env=self.env)
        self.assertEqual(r_coex.returncode, 0)
        rep_coex = json.loads(r_coex.stdout)
        self.assertTrue(rep_coex["ok"])
        self.assertIn("CODEX_AGENTS_OVERLAP", {d["code"] for d in rep_coex["diagnostics"]})

        # Uninstalling agents, then making ~/.agents a dotfiles symlink without jstack footprint -> global doctor exits 0 (not_installed).
        self.assertEqual(run_cmd([str(JSTACK), "uninstall", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "uninstall", "--harness", "codex"], env=self.env).returncode, 0)
        dotfiles_ag = self.iso.base / "dotfiles-agents"
        shutil.move(str(ag_home), str(dotfiles_ag))
        ag_home.symlink_to(dotfiles_ag)
        r_dot = run_cmd([str(JSTACK), "doctor", "--json"], env=self.env)
        self.assertEqual(r_dot.returncode, 0, r_dot.stdout + r_dot.stderr)
        self.assertEqual(json.loads(r_dot.stdout)["harnesses"]["agents"]["status"], "not_installed")

        # Regular file at ~/.agents/jstack is flagged PLUGIN_BROKEN (exit 1).
        ag_home.unlink()
        ag_home.mkdir(parents=True)
        (ag_home / "jstack").write_text("not a dir\n", encoding="utf-8")
        r_file = run_cmd([str(JSTACK), "doctor", "--harness", "agents", "--json"], env=self.env)
        self.assertEqual(r_file.returncode, 1)
        self.assertIn("PLUGIN_BROKEN", {d["code"] for d in json.loads(r_file.stdout)["diagnostics"]})
