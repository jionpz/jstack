"""Tests for v5 dual-mode offline doctor, release provenance manifest, and sync rollback."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import unittest
from pathlib import Path

from _harness import CHECK_SH, IsolatedEnv, JSTACK, REPO, SMOKE_SH, bash_exe, extract_shell_func, init_git_repo, run_cmd


class DoctorAndCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-doc-")
        self.addCleanup(self.iso.cleanup)
        self.env = self.iso.env()

    def test_fast_paths_do_not_leak_tmpdir_and_removed_flags_rejected(self) -> None:
        tmp = self.iso.base / "td"
        tmp.mkdir()
        for cmd in ([str(JSTACK), "--help"], [str(JSTACK), "doctor", "--help"], [str(JSTACK), "install", "--help"], [str(JSTACK), "uninstall", "--help"]):
            res = run_cmd(cmd, env={**self.env, "TMPDIR": str(tmp)})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(list(tmp.iterdir()), [], f"{cmd} leaked temp files")

        for bad in (
            ["doctor"],
            ["doctor", "--repo", str(REPO), "--harness", "cursor"],
            ["doctor", "--repo", str(REPO), "--updates"],
            ["doctor", "--repo", str(REPO), "--probe-mcp", "x"],
            ["doctor", "--repo", str(REPO), "--no-fail"],
        ):
            res = run_cmd([str(JSTACK), *bad], env=self.env)
            self.assertEqual(res.returncode, 1, f"{bad}: {res.stdout}{res.stderr}")

    def test_doctor_repo_modes_links_escapes_cycles_and_no_exec(self) -> None:
        # Plain git repo without AGENTS.md -> "未采用" (exit 0).
        plain = self.iso.base / "plain"
        init_git_repo(plain)
        r_plain = run_cmd([str(JSTACK), "doctor", "--repo", str(plain), "--json"], env=self.env)
        self.assertEqual(r_plain.returncode, 0, r_plain.stderr)
        p_doc = json.loads(r_plain.stdout)
        self.assertEqual((p_doc["ok"], p_doc["status"], p_doc["label"]), (True, "not_adopted", "未采用"))

        # Valid adopted repo with cyclic docs, fenced code, inline code, external URLs, and shell command text (never executed).
        repo = self.iso.base / "adopted"
        init_git_repo(repo)
        marker = self.iso.base / "should-not-exist"
        (repo / "docs").mkdir()
        (repo / "AGENTS.md").write_text(
            f"# Entry\nSee [guide](docs/guide.md) and [external](https://example.com/x).\n"
            f"Ignore `[inline](missing-inline.md)`.\n"
            f"```sh\ntouch {marker}\n[fenced](missing-fenced.md)\n```\n",
            encoding="utf-8",
        )
        (repo / "docs/guide.md").write_text("Back to [root](../AGENTS.md#entry).\n", encoding="utf-8")
        (repo / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        r_ok = run_cmd([str(JSTACK), "doctor", "--repo", str(repo), "--json"], env=self.env)
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        ok_doc = json.loads(r_ok.stdout)
        self.assertEqual((ok_doc["ok"], ok_doc["status"], ok_doc["external_links_skipped"]), (True, "adopted_ok", 1))
        self.assertFalse(marker.exists(), "doctor --repo must never execute commands in docs")

        # Broken link, parent traversal escape, file:// URL, and symlink escape reported with exact file/line/target.
        outside = self.iso.base / "outside.md"
        outside.write_text("secret\n", encoding="utf-8")
        (repo / "docs/escape-link.md").symlink_to(outside)
        (repo / "AGENTS.md").write_text(
            "# Entry\n"
            "1 [missing](docs/nope.md)\n"
            "2 [up](../../outside.md)\n"
            "3 [file](file:///etc/hosts)\n"
            "4 [sym](docs/escape-link.md)\n",
            encoding="utf-8",
        )
        r_bad = run_cmd([str(JSTACK), "doctor", "--repo", str(repo), "--json"], env=self.env)
        self.assertEqual(r_bad.returncode, 1)
        diags = json.loads(r_bad.stdout)["diagnostics"]
        by_line = {d["line"]: (d["code"], d["target"]) for d in diags}
        self.assertEqual(by_line[2], ("BROKEN_REPO_LINK", "docs/nope.md"))
        self.assertEqual(by_line[3], ("LINK_ESCAPES_REPO", "../../outside.md"))
        self.assertEqual(by_line[4], ("LINK_ESCAPES_REPO", "file:///etc/hosts"))
        self.assertEqual(by_line[5], ("LINK_ESCAPES_REPO", "docs/escape-link.md"))

        # Symlink loop, hop-out-and-back symlink chain, and escaping .cursor/rules symlink handled cleanly (no traceback).
        loop_a, loop_b = repo / "docs/loop_a.md", repo / "docs/loop_b.md"
        loop_a.symlink_to(loop_b)
        loop_b.symlink_to(loop_a)
        ext_hop = self.iso.base / "ext-hop.md"
        real_in = repo / "docs/real.md"
        real_in.write_text("# real\n", encoding="utf-8")
        ext_hop.symlink_to(real_in)
        chain_back = repo / "docs/chain-back.md"
        chain_back.symlink_to(ext_hop)
        lex_hop = repo / "docs/lex-hop.md"
        lex_hop.symlink_to(f"../../{repo.name}/docs/real.md")
        ext_rules = self.iso.base / "ext-rules"
        ext_rules.mkdir()
        (ext_rules / "evil.mdc").write_text("[bad](nope.md)\n", encoding="utf-8")
        (repo / ".cursor/rules").parent.mkdir(parents=True, exist_ok=True)
        (repo / ".cursor/rules").symlink_to(ext_rules)
        (repo / "AGENTS.md").write_text(
            "# Entry\n"
            "1 [loop](docs/loop_a.md)\n"
            "2 [chain](docs/chain-back.md)\n"
            "3 [lex](docs/lex-hop.md)\n",
            encoding="utf-8",
        )
        r_adv = run_cmd([str(JSTACK), "doctor", "--repo", str(repo), "--json"], env=self.env)
        self.assertEqual(r_adv.returncode, 1)
        adv_diags = json.loads(r_adv.stdout)["diagnostics"]
        adv_codes = {(d["file"], d["line"], d["code"]) for d in adv_diags}
        self.assertIn(("AGENTS.md", 2, "BROKEN_REPO_LINK"), adv_codes)
        self.assertIn(("AGENTS.md", 3, "LINK_ESCAPES_REPO"), adv_codes)
        self.assertIn(("AGENTS.md", 4, "LINK_ESCAPES_REPO"), adv_codes)
        self.assertIn((".cursor/rules", None, "LINK_ESCAPES_REPO"), adv_codes)

        # Self-repo and both v5 onboarding examples pass doctor --repo.
        for target in (REPO, REPO / "examples/personal-recordbook", REPO / "examples/team-recordbook"):
            rr = run_cmd([str(JSTACK), "doctor", "--repo", str(target)], env=self.env)
            self.assertEqual(rr.returncode, 0, rr.stdout + rr.stderr)

    def test_doctor_harness_tiers_conflicts_and_delegation(self) -> None:
        # Cursor: not installed -> ok=True, "没装", runtime unverified.
        c0 = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c0.returncode, 0, c0.stderr)
        d0 = json.loads(c0.stdout)
        self.assertEqual((d0["plugins"]["flow"]["state"], d0["plugins"]["flow"]["state_label"], d0["plugins"]["flow"]["runtime_verification"]), ("not_installed", "没装", "unverified"))

        # Cursor: external symlink -> "安装损坏" (exit 1).
        local_dir = self.iso.home / ".cursor/plugins/local"
        local_dir.mkdir(parents=True)
        (local_dir / "flow").symlink_to(REPO / "plugins/flow")
        c_sym = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c_sym.returncode, 1)
        self.assertEqual(json.loads(c_sym.stdout)["plugins"]["flow"]["state"], "broken")
        (local_dir / "flow").unlink()

        # Cursor: readable files on disk without .cursor-plugin/plugin.json -> "磁盘可读".
        shutil.copytree(REPO / "plugins/flow", local_dir / "flow")
        (local_dir / "flow/.cursor-plugin/plugin.json").unlink()
        c_disk = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c_disk.returncode, 0, c_disk.stdout + c_disk.stderr)
        self.assertEqual(json.loads(c_disk.stdout)["plugins"]["flow"]["state_label"], "磁盘可读")
        shutil.rmtree(local_dir / "flow")

        # Multi-source conflict lists all sources and refuses to guess effective version.
        shutil.copytree(REPO / "plugins/flow", local_dir / "flow")
        dup_skill = self.iso.home / ".agents/skills/route"
        dup_skill.mkdir(parents=True)
        (dup_skill / "SKILL.md").write_text("---\nname: route\n---\n", encoding="utf-8")
        c_dup = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c_dup.returncode, 1)
        fl = json.loads(c_dup.stdout)["plugins"]["flow"]
        self.assertTrue(fl["conflict"])
        self.assertEqual(fl["effective_version"], "unknown")
        self.assertEqual(len(fl["sources"]), 2)
        shutil.rmtree(self.iso.home / ".agents")
        shutil.rmtree(local_dir / "flow")

        # Distinct personal skills of the same plugin do NOT conflict; incomplete coverage stays disk_readable.
        for sname in ("route", "verify"):
            sd = self.iso.home / ".agents/skills" / sname
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "SKILL.md").write_text(f"---\nname: {sname}\n---\n", encoding="utf-8")
        c_part = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c_part.returncode, 0, c_part.stdout + c_part.stderr)
        fl_part = json.loads(c_part.stdout)["plugins"]["flow"]
        self.assertEqual((fl_part["state"], fl_part["conflict"]), ("disk_readable", False))

        # Broken Cursor external symlink is NOT masked by readable personal skill.
        (local_dir / "flow").symlink_to(REPO / "plugins/flow")
        c_mask = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c_mask.returncode, 1)
        self.assertTrue(any(d["code"] == "PLUGIN_BROKEN" for d in json.loads(c_mask.stdout)["diagnostics"]))
        (local_dir / "flow").unlink()
        shutil.rmtree(self.iso.home / ".agents")

        # Cursor inner external symlink inside non-symlink plugin dir fails with PLUGIN_BROKEN; valid in-dir symlink passes even under unresolved /var path.
        shutil.copytree(REPO / "plugins/flow", local_dir / "flow")
        in_dir_sym = local_dir / "flow/skills/route/extra.md"
        in_dir_sym.symlink_to("SKILL.md")
        unresolved_pdir = str(self.iso.home / ".cursor/plugins")
        if unresolved_pdir.startswith("/private/var/"):
            unresolved_pdir = unresolved_pdir[len("/private"):]
        c_indir = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env={**self.env, "CURSOR_PLUGINS_DIR": unresolved_pdir})
        self.assertEqual(c_indir.returncode, 0, c_indir.stdout + c_indir.stderr)
        in_dir_sym.unlink()
        inner_sm = local_dir / "flow/skills/route/SKILL.md"
        inner_sm.unlink()
        inner_sm.symlink_to(REPO / "plugins/flow/skills/route/SKILL.md")
        c_inner = run_cmd([str(JSTACK), "doctor", "--harness", "cursor", "--json"], env=self.env)
        self.assertEqual(c_inner.returncode, 1)
        self.assertTrue(any(d["code"] == "PLUGIN_BROKEN" for d in json.loads(c_inner.stdout)["diagnostics"]))
        shutil.rmtree(local_dir / "flow")

        # Pi: unregistered jstack/flow is "磁盘可读"; delegation is direct_only without pi-subagents.
        pi_flow = self.iso.home / ".pi/agent/jstack/flow"
        shutil.copytree(REPO / "plugins/flow", pi_flow)
        (pi_flow / "package.json").write_text('{"name":"jstack-flow","version":"4.0.0","pi":{"skills":["./skills"]}}\n', encoding="utf-8")
        p_doc = json.loads(run_cmd([str(JSTACK), "doctor", "--harness", "pi", "--json"], env=self.env).stdout)
        self.assertEqual(p_doc["plugins"]["flow"]["state"], "disk_readable")
        self.assertEqual(p_doc["delegation"]["status"], "direct_only")

        # OpenCode 2 reports unsupported cleanly.
        oc = run_cmd([str(JSTACK), "doctor", "--harness", "opencode", "--json"], env=self.env)
        self.assertEqual(oc.returncode, 1)
        self.assertEqual(json.loads(oc.stdout)["status"], "unsupported")

    def test_doctor_codex_scopes_plugin_list_to_cached_marketplace(self) -> None:
        codex_home = self.iso.home / ".codex"
        flow_cache = codex_home / "plugins/cache/jstack/flow/5.0.2+jstack.fcd042c"
        shutil.copytree(REPO / "plugins/flow", flow_cache)
        calls = self.iso.base / "codex-calls.log"
        self.iso.write_shim("codex", f"""#!{os.sys.executable}
import json, sys
args = sys.argv[1:]
with open({str(calls)!r}, "a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\\n")
if args[:2] == ["plugin", "list"]:
    if "--marketplace" not in args:
        sys.exit(99)
    print(json.dumps({{"installed": [{{"pluginId": "flow@jstack", "installed": True, "enabled": True}}], "available": []}}))
    sys.exit(0)
sys.exit(2)
""")
        env = self.iso.env({"CODEX_HOME": str(codex_home)})
        r = run_cmd([str(JSTACK), "doctor", "--harness", "codex", "--json"], env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = json.loads(r.stdout)
        self.assertTrue(d["ok"])
        self.assertEqual(d["plugins"]["flow"]["state"], "discovered")
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["plugin list --marketplace jstack --json"])

    def test_release_manifest_provenance_and_tree_hash(self) -> None:
        rm_path = REPO / "plugins/release-manifest.json"
        self.assertTrue(rm_path.is_file())
        data = json.loads(rm_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(data["package_version"], json.loads((REPO / "package.json").read_text())["version"])
        self.assertEqual(set(data["plugins"].keys()), {"flow", "spec", "pstack"})
        for p in ("flow", "spec", "pstack"):
            entry = data["plugins"][p]
            built_ver = json.loads((REPO / f"plugins/{p}/.claude-plugin/plugin.json").read_text())["version"]
            self.assertEqual(entry["version"], built_ver)
            self.assertEqual(len(entry["artifacts"]["default"]["tree_sha256"]), 64)
        for p in ("spec", "pstack"):
            src = data["plugins"][p]["source"]
            lk = json.loads((REPO / f"upstream/{p}.lock.json").read_text())
            self.assertEqual((src["commit"], src["tree_sha256"]), (lk["sha"], lk["tree"]))
            self.assertTrue(len(data["plugins"][p]["patches"]) >= 1)
        self.assertEqual(data["plugins"]["pstack"]["artifacts"]["cursor"]["path"], "plugins/pstack-cursor")

        # tree_hash parity across sha256sum vs shasum.
        empty = self.iso.base / "empty"
        empty.mkdir()
        funcs = extract_shell_func([JSTACK], "sha256_stdin") + "\n" + extract_shell_func([JSTACK], "tree_hash")
        scr = f'set -eu\ndie() {{ echo "$*" >&2; exit 1; }}\n{funcs}\ntree_hash "$1"\n'
        self.assertEqual(run_cmd([bash_exe(), "-c", scr, "_", str(empty)]).stdout.strip(), hashlib.sha256(b"").hexdigest())

    def test_sync_rollback_keeps_worktree_clean(self) -> None:
        co = self.iso.base / "co"
        co.mkdir()
        for item in ("jstack", "package.json", "scripts", "upstream", "patches", "plugins", "src"):
            src, dst = REPO / item, co / item
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy2(src, dst)
        init_git_repo(co, seed_file="")
        run_cmd(["git", "-C", str(co), "add", "."])
        run_cmd(["git", "-C", str(co), "commit", "-qm", "base"])

        up = self.iso.base / "up"
        tgt = up / "harness/pstack/claude-code"
        shutil.copytree(REPO / "upstream/pstack", tgt)
        mf = json.loads((tgt / ".claude-plugin/plugin.json").read_text())
        mf["version"] = "0.15.99"
        (tgt / ".claude-plugin/plugin.json").write_text(json.dumps(mf, indent=2) + "\n")
        (tgt / "skills/poteto-mode/SYNC_SENTINEL.md").write_text("sentinel\n")
        init_git_repo(up, seed_file="harness/pstack/claude-code/skills/poteto-mode/SYNC_SENTINEL.md", seed_text="sentinel\n")
        run_cmd(["git", "-C", str(up), "add", "."])
        run_cmd(["git", "-C", str(up), "commit", "-qm", "bump"])

        bp = co / "patches/pstack/9999-broken.patch"
        bp.write_text("diff --git a/no.txt b/no.txt\n--- a/no.txt\n+++ b/no.txt\n@@ -1 +1 @@\n-old\n+new\n")
        run_cmd(["git", "-C", str(co), "add", str(bp)])
        run_cmd(["git", "-C", str(co), "commit", "-qm", "broken patch"])
        genv = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.file://{up}.insteadOf", "GIT_CONFIG_VALUE_0": "https://github.com/cursor/plugins.git"}
        self.assertNotEqual(run_cmd([str(co / "jstack"), "sync", "pstack", "main"], cwd=co, env=genv).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(co), "status", "--porcelain"]).stdout.strip(), "")
        bp.unlink()
        ok = run_cmd([str(co / "jstack"), "sync", "pstack", "main"], cwd=co, env=genv)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(json.loads((co / "upstream/pstack.lock.json").read_text())["version"], "0.15.99")
        self.assertTrue((co / "plugins/pstack-cursor/skills/poteto-mode/SYNC_SENTINEL.md").is_file())
        rm = json.loads((co / "plugins/release-manifest.json").read_text())
        self.assertEqual(rm["plugins"]["pstack"]["source"]["upstream_version"], "0.15.99")

    def test_smoke_settle_grace_and_check_modules_present(self) -> None:
        self.assertTrue(CHECK_SH.is_file())
        self.assertTrue(SMOKE_SH.is_file())
        ok_out, to_out = self.iso.base / "settle.out", self.iso.base / "to.out"
        scr = f'say() {{ printf "%s\\n" "$*"; }}\nsource "{SMOKE_SH}"\nsmoke_run "t" "$1" /bin/bash -c \'printf "%s\\n" "$1"; exec sleep 30\' _ "$2"\n'
        r_ok = run_cmd(["/bin/bash", "-c", scr, "_", str(ok_out), '{"type":"agent_settled","aborted":false}'],
                       env={"SMOKE_SETTLE_LINE": '{"type":"agent_settled","aborted":false}', "JSTACK_SMOKE_SETTLE_GRACE": "1", "JSTACK_SMOKE_TIMEOUT": "15"})
        self.assertEqual(r_ok.returncode, 0)
        r_to = run_cmd(["/bin/bash", "-c", scr, "_", str(to_out), '{"type":"agent_settled","aborted":true}'],
                       env={"SMOKE_SETTLE_LINE": '{"type":"agent_settled","aborted":false}', "JSTACK_SMOKE_SETTLE_GRACE": "1", "JSTACK_SMOKE_TIMEOUT": "2"})
        self.assertNotEqual(r_to.returncode, 0)
        self.assertIn("超时", r_to.stdout)


if __name__ == "__main__":
    unittest.main()
