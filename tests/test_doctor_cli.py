"""Tests for JStack v6 read-only doctor CLI."""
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
        for h in ("claude-code", "codex", "pi", "omp", "cursor", "opencode"):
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
            '{"harnesses": {"cursor": {"main": 123}}}',
            '{"harnesses": {"cursor": {"light": 123}}}',
            '{"harnesses": {"generic": "not-an-object"}}',
            '{"harnesses": {"generic": {"dest": 123}}}',
            '{"harnesses": {"generic": {"dest": "   "}}}',
            '{"harnesses": {}, "matt": "bad"}',
            '{"harnesses": {}, "self_merge": "bad"}',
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

        bugfix_md = exp_dir / "route/upstream/pstack/skills/poteto-mode/playbooks/bug-fix.md"
        self.assertTrue(bugfix_md.is_file())
        bugfix_md.unlink()

        d_json = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(exp_dir), "--json"], env=self.env)
        self.assertEqual(d_json.returncode, 1, d_json.stdout + d_json.stderr)
        rep = json.loads(d_json.stdout)
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["here"]["ok"])
        wf_diags = [d for d in rep["diagnostics"] if d["code"] == "WORKFLOW_FILE_MISSING"]
        self.assertEqual(len(wf_diags), 1, rep["diagnostics"])
        self.assertEqual(wf_diags[0]["harness"], "generic")
        self.assertEqual(wf_diags[0]["task"], "修 bug")
        self.assertEqual(wf_diags[0]["path"], str(bugfix_md))

        d_txt = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(exp_dir)], env=self.env)
        self.assertEqual(d_txt.returncode, 1)
        self.assertIn("generic", d_txt.stdout)
        self.assertIn("修 bug", d_txt.stdout)
        self.assertIn("playbooks/bug-fix.md", d_txt.stdout)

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
