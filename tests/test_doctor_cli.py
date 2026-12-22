from __future__ import annotations
import hashlib, importlib.util, io, json, os, runpy, shutil, signal, subprocess, sys, time, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from _harness import CHECK_SH, FLOW_BUILT, JSTACK, PROJECT_INSTALL, REPO, SMOKE_SH, USER_INSTALL_SH, IsolatedEnv, bash_exe, extract_shell_func, init_git_repo, run_cmd

CLI_MODULES = (REPO / "scripts/pre-push.py", REPO / "scripts/jstack-build.sh", SMOKE_SH, REPO / "scripts/doctor.py", CHECK_SH)


class DoctorAndCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-doc-", seed_cas=True)
        self.iso.write_shim("claude", '#!/bin/sh\nprintf "[]\\n"\n')
        self.addCleanup(self.iso.cleanup)

    def test_fast_paths_do_not_leak_tmpdir_and_atomic_pi_mode(self) -> None:
        tmp = self.iso.base / "td"; tmp.mkdir()
        for cmd in ([str(JSTACK), "verify", "--help"], [str(JSTACK), "pre-push", "--help"], [str(JSTACK), "--help"]):
            res = run_cmd(cmd, env={"TMPDIR": str(tmp)})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(list(tmp.iterdir()), [], f"{cmd} leaked temp files")

        repo = self.iso.base / "pi-mode"
        s = repo / ".pi/settings.json"; s.parent.mkdir(parents=True)
        s.write_text('{"theme":"dark"}\n', encoding="utf-8"); s.chmod(0o600)
        res = run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "pi-recommended", "--scope", "project", "--repo", str(repo), "--stage-project-declaration"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(s.read_text(encoding="utf-8"))
        self.assertEqual((data["theme"], s.stat().st_mode & 0o777), ("dark", 0o600))
        self.assertIn("npm:@tintinweb/pi-subagents@0.23.2", data["packages"])
        self.assertEqual([p.name for p in s.parent.iterdir() if p.name.startswith(".settings-")], [])

    def test_repo_and_user_config_validation_and_injection(self) -> None:
        funcs = extract_shell_func([JSTACK], "repo_config_errors") + "\n" + extract_shell_func([JSTACK], "user_config_errors")
        run_fn = lambda fn, arg, cwd=None: run_cmd([bash_exe(), "-c", f"set -u\nROOT={str(REPO)!r}\n{funcs}\n{fn} \"$1\"\n", "_", str(arg)], cwd=cwd)
        if (REPO / ".jstack/config.json").is_file():
            self.assertEqual(run_fn("repo_config_errors", REPO).returncode, 0)

        r = self.iso.base / "cfg-ok"
        (r / ".jstack").mkdir(parents=True); (r / ".git").mkdir()
        (r / "docs").mkdir(); (r / "docs/CONVENTIONS.md").write_text("# Conventions\n")
        (r / ".jstack/config.json").write_text(json.dumps({
            "tracker": {"type": "local"}, "verify": {"command": "./scripts/verify.sh"}, "memory": {"gbrain": False},
            "domain_docs": {"adr": "docs/adr", "adr_max": 50, "glossary": "GLOSSARY.md", "conventions": "docs/CONVENTIONS.md", "conventions_mode": "propose"},
        }))
        self.assertEqual(run_fn("repo_config_errors", r).returncode, 0)

        bad_cases = [
            ("bad-json", '{ "tracker": \n'),
            ("bad-mem", '{"memory":{"gbrain":"yes"}}\n'),
            ("bad-adr", '{"domain_docs":{"adr":"../../etc","adr_max":0}}\n'),
            ("bad-conv-root", '{"domain_docs":{"conventions":"."}}\n'),
            ("bad-conv-escape", '{"domain_docs":{"conventions":"../outside"}}\n'),
            ("bad-conv-jstack", '{"domain_docs":{"conventions":".jstack/conv"}}\n'),
            ("bad-conv-git", '{"domain_docs":{"conventions":".git/conv"}}\n'),
            ("bad-conv-ancestor", '{"domain_docs":{"adr":"docs/adr","conventions":"docs"}}\n'),
            ("bad-conv-equal-adr", '{"domain_docs":{"adr":"docs/adr","conventions":"docs/adr"}}\n'),
            ("bad-conv-equal-glossary", '{"domain_docs":{"glossary":"docs/GLOSSARY.md","conventions":"docs/GLOSSARY.md"}}\n'),
            ("bad-conv-mode", '{"domain_docs":{"conventions_mode":"always"}}\n'),
            ("forbidden-models", '{"models":{"claude-code":{}}}\n'),
            ("bad-verify", '{"verify":{"command":"ok","timeout_s":0}}\n'),
        ]
        for name, cfg_txt in bad_cases:
            d = self.iso.base / name; (d / ".jstack").mkdir(parents=True); (d / ".git").mkdir()
            (d / ".jstack/config.json").write_text(cfg_txt)
            self.assertNotEqual(run_fn("repo_config_errors", d).returncode, 0, f"expected failure for {name}")

        # File vs directory type mismatches
        ft = self.iso.base / "cfg-types"; (ft / ".jstack").mkdir(parents=True); (ft / ".git").mkdir()
        (ft / "docs/conv.md").parent.mkdir(parents=True); (ft / "docs/conv.md").write_text("c\n")
        (ft / "glodir").mkdir(); (ft / "adrfile.md").write_text("a\n")
        for cfg_obj in (
            {"domain_docs": {"conventions": "docs/conv.md/"}},
            {"domain_docs": {"conventions": "docs/conv.md/."}},
            {"domain_docs": {"glossary": "glodir"}},
            {"domain_docs": {"adr": "adrfile.md"}},
        ):
            (ft / ".jstack/config.json").write_text(json.dumps(cfg_obj))
            self.assertNotEqual(run_fn("repo_config_errors", ft).returncode, 0, f"expected type error for {cfg_obj}")

        # doctor --structured surfaces REPO_CONFIG_INVALID
        doc_bad = self.iso.base / "bad-conv-ancestor"
        st_bad = run_cmd([str(JSTACK), "doctor", "--structured", "--repo", str(doc_bad)], env=self.iso.env())
        self.assertEqual(st_bad.returncode, 1)
        self.assertTrue(any(d["code"] == "REPO_CONFIG_INVALID" for d in json.loads(st_bad.stdout)["diagnostics"]))

        bad_u = self.iso.base / "badu.json"; bad_u.write_text('{"memory":{"gbrain":"nope"}}\n')
        leg_u = self.iso.base / "legu.json"; leg_u.write_text('{"memory":{"gbrain":false},"models":{"claude-code":{}}}\n')
        self.assertNotEqual(run_fn("user_config_errors", bad_u).returncode, 0)
        self.assertEqual(run_fn("user_config_errors", leg_u).returncode, 0)

    def test_sync_rollback_keeps_worktree_clean(self) -> None:
        co = self.iso.base / "co"; co.mkdir()
        for item in ("jstack", "package.json", "scripts", "upstream", "patches", "plugins", "src"):
            src, dst = REPO / item, co / item
            if src.is_dir(): shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else: shutil.copy2(src, dst)
        init_git_repo(co, seed_file="")
        run_cmd(["git", "-C", str(co), "add", "."]); run_cmd(["git", "-C", str(co), "commit", "-qm", "base"])

        up = self.iso.base / "up"; tgt = up / "harness/pstack/claude-code"
        shutil.copytree(REPO / "upstream/pstack", tgt)
        mf = json.loads((tgt / ".claude-plugin/plugin.json").read_text()); mf["version"] = "0.15.99"
        (tgt / ".claude-plugin/plugin.json").write_text(json.dumps(mf, indent=2) + "\n")
        (tgt / "skills/poteto-mode/SYNC_SENTINEL.md").write_text("sentinel\n")
        init_git_repo(up, seed_file="harness/pstack/claude-code/skills/poteto-mode/SYNC_SENTINEL.md", seed_text="sentinel\n")
        run_cmd(["git", "-C", str(up), "add", "."]); run_cmd(["git", "-C", str(up), "commit", "-qm", "bump"])

        bp = co / "patches/pstack/9999-broken.patch"
        bp.write_text("diff --git a/no.txt b/no.txt\n--- a/no.txt\n+++ b/no.txt\n@@ -1 +1 @@\n-old\n+new\n")
        run_cmd(["git", "-C", str(co), "add", str(bp)]); run_cmd(["git", "-C", str(co), "commit", "-qm", "broken patch"])
        genv = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.file://{up}.insteadOf", "GIT_CONFIG_VALUE_0": "https://github.com/cursor/plugins.git"}
        self.assertNotEqual(run_cmd([str(co / "jstack"), "sync", "pstack", "main"], cwd=co, env=genv).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(co), "status", "--porcelain"]).stdout.strip(), "")
        bp.unlink()
        ok = run_cmd([str(co / "jstack"), "sync", "pstack", "main"], cwd=co, env=genv)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(json.loads((co / "upstream/pstack.lock.json").read_text())["version"], "0.15.99")
        self.assertTrue((co / "plugins/pstack-cursor/skills/poteto-mode/SYNC_SENTINEL.md").is_file())

    def test_doctor_worktree_submodule_matrix_drift_stale_and_user_installs(self) -> None:
        # Worktree, submodule, relative --repo
        main_r = self.iso.base / "main-repo"; init_git_repo(main_r)
        self.assertEqual(run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--vendor-mode", "committed", "--repo", str(main_r)]).returncode, 0)
        run_cmd(["git", "-C", str(main_r), "add", "."]); run_cmd(["git", "-C", str(main_r), "commit", "-qm", "inst"])
        wt = self.iso.base / "wt"; run_cmd(["git", "-C", str(main_r), "worktree", "add", "-q", str(wt), "-b", "wt"])
        parent = self.iso.base / "parent"; init_git_repo(parent)
        run_cmd(["git", "-C", str(parent), "-c", "protocol.file.allow=always", "submodule", "add", "-q", f"file://{main_r}", "sub"])
        clean_env = {k: str(self.iso.base / "clean" / v) for k, v in [("HOME", ""), ("CLAUDE_CONFIG_DIR", ".claude"), ("PI_AGENT_DIR", ".pi/agent"), ("OMP_PLUGINS_DIR", ".omp/plugins"), ("CURSOR_PLUGINS_DIR", ".cursor/plugins"), ("CODEX_HOME", ".codex")]}
        (self.iso.base / "clean").mkdir()
        for cwd, extra in ((wt, []), (parent / "sub", []), (self.iso.base, ["--repo", "./main-repo"])):
            res = run_cmd([str(JSTACK), "doctor", "--json", "--no-fail", *extra], cwd=cwd, env=clean_env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual({r["plugin"]: r["lock"] for r in json.loads(res.stdout) if r["harness"] == "vendor"}, {"flow": "ok", "pstack": "ok", "spec": "ok"})

        # Synthetic 6-source matrix + drift + stale + warn_claude_cache + install_claude/codex
        ver = lambda p: json.loads((REPO / "plugins" / p / ".claude-plugin/plugin.json").read_text())["version"]
        pv, fv, sv = ver("pstack"), ver("flow"), ver("spec")
        h, r = self.iso.home, self.iso.base / "doc-repo"
        for d in (h / f".omp/plugins/cache/plugins/jstack___flow___{fv}", h / ".cursor/plugins/local/spec/.claude-plugin",
                  h / ".pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin", h / ".codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin",
                  r / ".git", r / ".jstack/vendor/plugins/pstack/.claude-plugin", r / ".jstack/vendor/plugins/flow/.claude-plugin"):
            d.mkdir(parents=True, exist_ok=True)
        (h / ".pi/agent/npm/node_modules/jstack/package.json").write_text('{"name":"jstack","version":"0.1.0"}\n')
        (h / ".pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin/plugin.json").write_text(json.dumps({"version": pv}))
        (h / ".cursor/plugins/local/spec/.claude-plugin/plugin.json").write_text(json.dumps({"version": sv}))
        (h / ".codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin/plugin.json").write_text(json.dumps({"version": sv}))
        (r / ".jstack/vendor/plugins/pstack/.claude-plugin/plugin.json").write_text('{"version":"9.9.9"}\n')
        (r / ".jstack/vendor/plugins/flow/.claude-plugin/plugin.json").write_text('{"version":"1.0.0"}\n')

        spec = importlib.util.spec_from_file_location("pi_mod", PROJECT_INSTALL); assert spec and spec.loader
        pi_mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(pi_mod)
        integ, _, tree = pi_mod.vendor_snapshot(r / ".jstack/vendor")
        (r / ".jstack/lock.json").write_text(json.dumps({"version": 2, "vendor_mode": "committed", "vendor": {"tree": tree, "integrity": integ}, "plugins": {"pstack": {"version": "9.9.9"}, "flow": {"version": "1.0.0"}}, "harnesses": {}, "managed": {}, "recommended": {"pi": {}}}))
        self.iso.write_shim("claude", f"#!/usr/bin/env bash\nprintf '%s\\n' '[{{\"id\":\"pstack@jstack\",\"version\":\"9.9.9\",\"scope\":\"user\",\"installPath\":\"/fake/u/p\",\"readFromFolder\":\"/fake/s/p\",\"folderVersion\":\"9.9.9\"}},{{\"id\":\"flow@jstack\",\"version\":\"1.0.0\",\"scope\":\"project\",\"installPath\":\"/fake/p/f\",\"readFromFolder\":\"/fake/s/f\",\"folderVersion\":\"1.0.0\",\"projectPath\":\"{r}\"}}]'\n")
        env = self.iso.env()
        ok_doc = run_cmd([str(JSTACK), "doctor", "--repo", str(r), "--json"], env=env)
        self.assertEqual(ok_doc.returncode, 0, ok_doc.stderr)
        rows = {(x["harness"], x["scope"], x["plugin"]): x for x in json.loads(ok_doc.stdout)}
        self.assertEqual(rows[("claude-code", "user", "pstack")]["lock"], "-")
        self.assertEqual(rows[("claude-code", "project", "flow")]["lock"], "ok")
        self.assertEqual((rows[("pi", "package", "pstack")]["version"], rows[("omp", "cache", "flow")]["version"], rows[("cursor", "local", "spec")]["version"], rows[("codex", "cache", "spec")]["version"]), (pv, fv, sv, sv))

        # Tampered lock drift + --no-fail + stale caches across all harnesses + folderVersion drift
        (r / ".jstack/lock.json").write_text(json.dumps({"version": 2, "vendor_mode": "committed", "vendor": {"tree": tree, "integrity": integ}, "plugins": {"pstack": {"version": "9.9.9"}, "flow": {"version": "0.0.0"}}, "harnesses": {}, "managed": {}, "recommended": {"pi": {}}}))
        self.assertNotEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(r)], env=env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "doctor", "--repo", str(r), "--no-fail"], env=env).returncode, 0)
        self.assertIn("drift", run_cmd([str(JSTACK), "doctor", "--repo", str(r), "--json"], env=env).stdout)

        for p in (h / ".pi/agent/npm/node_modules/jstack/plugins/pstack/.claude-plugin/plugin.json", h / ".cursor/plugins/local/spec/.claude-plugin/plugin.json", h / ".codex/plugins/cache/jstack/spec/0.9.0/.claude-plugin/plugin.json"):
            p.write_text('{"version":"0.0.0"}\n')
        (h / f".omp/plugins/cache/plugins/jstack___flow___{fv}").rename(h / ".omp/plugins/cache/plugins/jstack___flow___0.0.0")
        st_rows = json.loads(run_cmd([str(JSTACK), "doctor", "--repo", str(r), "--json"], env=env).stdout)
        self.assertTrue({"pi", "omp", "cursor", "codex"} <= {x["harness"] for x in st_rows if x["lock"] == "stale"})
        (h / ".omp/plugins/cache/plugins/jstack___flow___0.0.0").rename(h / f".omp/plugins/cache/plugins/jstack___flow___{fv}")

        # install_claude_user / warn_claude_cache / install_codex_user
        (h / ".claude/plugins").mkdir(parents=True, exist_ok=True)
        (h / ".claude/plugins/installed_plugins.json").write_text(json.dumps({"plugins": {"flow@jstack": [{"scope": "local", "projectPath": str(r), "version": "0.0.0"}]}}))
        b_funcs = extract_shell_func([JSTACK], "json_get") + "\n" + extract_shell_func([REPO / "scripts/jstack-build.sh"], "warn_claude_cache")
        wout = run_cmd([bash_exe(), "-c", f"set -eu\nROOT={str(REPO)!r}\nPLUGINS='pstack spec flow'\nMARKETPLACE=jstack\nsay() {{ printf '%s\\n' \"$*\"; }}\n{b_funcs}\nwarn_claude_cache"], env=env).stdout
        self.assertIn("flow", wout)

    def test_tree_hash_dogfood_codex_agents_sigterm_pi_and_zero_jq_lifecycle(self) -> None:
        # tree_hash cross-platform sha256sum vs shasum & dogfood drift
        pop = self.iso.base / "pop"; (pop / "sub").mkdir(parents=True); (pop / "node_modules").mkdir(parents=True)
        (pop / "a.txt").write_text("alpha\n"); (pop / "sub/b.txt").write_text("beta\n"); (pop / ".DS_Store").write_text("x"); (pop / "node_modules/x.js").write_text("y")
        empty = self.iso.base / "empty"; empty.mkdir()
        def mk_bin(name: str, tool: str) -> Path:
            bd = self.iso.base / name; bd.mkdir()
            for c in ("find", "sort", "xargs", "awk", "mktemp", "rm", "dirname"): bd.joinpath(c).symlink_to(shutil.which(c))  # type: ignore[arg-type]
            w = bd / tool
            w.write_text(f"#!{sys.executable}\nimport hashlib, sys\na = [x for x in sys.argv[1:] if x not in ('-a','256')]\nif not a: print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), ' -')\nelse:\n for p in a: print(hashlib.sha256(open(p,'rb').read()).hexdigest(), '', p)\n")
            w.chmod(0o755); return bd
        funcs = extract_shell_func([JSTACK], "sha256_stdin") + "\n" + extract_shell_func([JSTACK], "tree_hash")
        scr = f"set -eu\ndie() {{ echo \"$*\" >&2; exit 1; }}\n{funcs}\ntree_hash \"$1\"\n"
        self.assertEqual(run_cmd([bash_exe(), "-c", scr, "_", str(empty)], env={"PATH": str(mk_bin("b1", "sha256sum"))}).stdout.strip(), hashlib.sha256(b"").hexdigest())
        self.assertEqual(run_cmd([bash_exe(), "-c", scr, "_", str(pop)], env={"PATH": str(mk_bin("b2", "shasum"))}).stdout.strip(), run_cmd([bash_exe(), "-c", scr, "_", str(pop)]).stdout.strip())

        df = self.iso.base / "dogfood"; (df / ".claude-plugin").mkdir(parents=True); (df / ".jstack/vendor/.claude-plugin").mkdir(parents=True)
        for p in ("pstack", "spec", "flow"):
            shutil.copytree(REPO / f"plugins/{p}", df / f"plugins/{p}"); shutil.copytree(REPO / f"plugins/{p}", df / f".jstack/vendor/plugins/{p}")
        shutil.copy2(REPO / ".claude-plugin/marketplace.json", df / ".claude-plugin/marketplace.json")
        shutil.copy2(REPO / ".claude-plugin/marketplace.json", df / ".jstack/vendor/.claude-plugin/marketplace.json")
        df_fn = extract_shell_func([CHECK_SH], "check_dogfood_vendor")
        df_cmd = f"set -eu\nROOT={str(df)!r}\nPLUGINS='pstack spec flow'\nsay() {{ printf '%s\\n' \"$*\"; }}\ndie() {{ echo \"$*\" >&2; exit 1; }}\n{funcs}\n{df_fn}\ncheck_dogfood_vendor\n"
        self.assertEqual(run_cmd([bash_exe(), "-c", df_cmd]).returncode, 0)
        (df / "plugins/flow/skills/verify/SKILL.md").write_text("drift\n")
        self.assertNotEqual(run_cmd([bash_exe(), "-c", df_cmd]).returncode, 0)

        # Codex TOML special chars & escaping
        rc = self.iso.base / "rcodex"; agents = rc / ".jstack/vendor/plugins/pstack/agents"; agents.mkdir(parents=True)
        body = "\n# Title\n\n---\n\nKeep ```bash\necho '''hi'''\n```\n\n---"
        (agents / "poteto-agent.md").write_text('---\nname: poteto-agent\ndescription: A "quoted" \\desc\n---\n' + body + "\n")
        (agents / "comment-sicko.md").write_text('---\nname: comment-sicko\ndescription: Simple\n---\nLine 1\n---\n')
        self.assertEqual(run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "stage-codex-agents", str(rc), str(rc / ".jstack/vendor")]).returncode, 0)
        tlines = (rc / ".codex/agents/poteto-agent.toml").read_text().splitlines()
        self.assertEqual((tlines[1], json.loads(tlines[3].split(" = ", 1)[1])), ('name = "poteto-agent"', body))

        # SIGTERM rollback during apply_changes
        rsig = self.iso.base / "rsig"; rsig.mkdir(); tgt = rsig / "existing.txt"; tgt.write_text("original"); rdy = self.iso.base / "rdy"
        run_py = self.iso.base / "run_apply.py"
        run_py.write_text(f"""import importlib.util, os, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("pi", {str(PROJECT_INSTALL)!r}); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orig, calls = os.replace, 0
def slow(s, d):
    global calls; orig(s, d); calls += 1
    if calls == 1: Path({str(rdy)!r}).write_text("1"); time.sleep(10)
os.replace = slow
try: mod.apply_changes(Path({str(rsig)!r}), {{"existing.txt": b"upd", "new.txt": b"add"}}, False)
except mod.TerminatedError: sys.exit(143)
""")
        proc = subprocess.Popen([sys.executable, "-IB", str(run_py)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        dl = time.monotonic() + 5.0
        while not rdy.exists() and time.monotonic() < dl: time.sleep(0.02)
        self.assertTrue(rdy.exists()); proc.send_signal(signal.SIGTERM); proc.communicate(timeout=5)
        self.assertEqual((tgt.read_text(), (rsig / "new.txt").exists(), list(rsig.glob(".jstack-install-*"))), ("original", False, []))

        # install-pi skips third-party pkg by default; retire-trellis removed; zero rsync/jq lifecycle + must_stop warning
        pr = self.iso.base / "pi-r"; (pr / "scripts").mkdir(parents=True); shutil.copy2(REPO / "package.json", pr / "package.json")
        shutil.copy2(PROJECT_INSTALL, pr / "scripts/project-install.py"); shutil.copytree(REPO / "plugins/pstack/agents", pr / "plugins/pstack/agents")
        self.iso.write_shim("pi", "#!/bin/sh\nexit 0\n")
        pi_fn = extract_shell_func([USER_INSTALL_SH], "cmd_install_pi")
        res_pi = run_cmd([bash_exe(), "-c", f"set -eu\nROOT={str(pr)!r}\nsay() {{ printf '%s\\n' \"$*\"; }}\ndie() {{ echo \"$*\" >&2; exit 1; }}\ninstall_pi_recommended() {{ return 99; }}\n{pi_fn}\ncmd_install_pi"], env=self.iso.env())
        self.assertEqual(res_pi.returncode, 0, res_pi.stderr); self.assertIn("可选的 Pi 子代理包未自动安装", res_pi.stdout)
        self.assertEqual(run_cmd([str(JSTACK), "retire", "trellis"]).returncode, 2)

        cb = self.iso.base / "clean-bin"; cb.mkdir()
        for t in ("git", "bash", "sh", "python3", "dirname", "awk", "sed", "grep", "cat", "rm", "mkdir", "cp", "mv", "printf", "env", "tr", "wc", "mktemp", "uname", "date"):
            if f := shutil.which(t): (cb / t).symlink_to(f)
        rlife = self.iso.base / "rlife"; init_git_repo(rlife)
        lenv = {"PATH": str(cb), "HOME": str(self.iso.home), "JSTACK_CAS_DIR": str(self.iso.cas_dir)}
        self.assertEqual(run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(rlife)], env=lenv).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "refresh", "--repo", str(rlife)], env=lenv).returncode, 0)
        (rlife / ".jstack/config.json").write_text('{"must_stop_enabled": true}\n')
        doc = run_cmd([str(JSTACK), "doctor", "--repo", str(rlife)], env={"HOME": str(self.iso.home), "JSTACK_CAS_DIR": str(self.iso.cas_dir)})
        self.assertEqual(doc.returncode, 0); self.assertIn("must_stop_enabled", doc.stderr); self.assertIn("docs/harness.md", doc.stderr)
        (rlife / ".jstack/config.json").unlink(); shutil.rmtree(rlife / ".jstack/vendor")
        self.assertEqual(run_cmd([str(JSTACK), "hydrate", "--repo", str(rlife)], env=lenv).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "uninstall", "--scope", "project", "--repo", str(rlife)], env=lenv).returncode, 0)

    def test_updates_and_smoke_settle_grace(self) -> None:
        for m in CLI_MODULES: self.assertTrue(m.is_file(), f"missing {m}")

        ok_out, to_out = self.iso.base / "settle.out", self.iso.base / "to.out"
        scr = f'say() {{ printf "%s\\n" "$*"; }}\nsource "{SMOKE_SH}"\nsmoke_run "t" "$1" /bin/bash -c \'printf "%s\\n" "$1"; exec sleep 30\' _ "$2"\n'
        r_ok = run_cmd(["/bin/bash", "-c", scr, "_", str(ok_out), '{"type":"agent_settled","aborted":false}'],
                       env={"SMOKE_SETTLE_LINE": '{"type":"agent_settled","aborted":false}', "JSTACK_SMOKE_SETTLE_GRACE": "1", "JSTACK_SMOKE_TIMEOUT": "15"})
        self.assertEqual(r_ok.returncode, 0)
        r_to = run_cmd(["/bin/bash", "-c", scr, "_", str(to_out), '{"type":"agent_settled","aborted":true}'],
                       env={"SMOKE_SETTLE_LINE": '{"type":"agent_settled","aborted":false}', "JSTACK_SMOKE_SETTLE_GRACE": "1", "JSTACK_SMOKE_TIMEOUT": "2"})
        self.assertNotEqual(r_to.returncode, 0); self.assertIn("超时", r_to.stdout)

        # updates.py unit checks
        upd = runpy.run_path(str(REPO / "scripts/updates.py"))
        src_u, proj_u = self.iso.base / "u-src", self.iso.base / "u-proj"; init_git_repo(src_u); init_git_repo(proj_u)
        commit_e = lambda p, m: (run_cmd(["git", "-C", str(p), "commit", "--allow-empty", "-qm", m]), run_cmd(["git", "-C", str(p), "rev-parse", "HEAD"]).stdout.strip())[1]
        old, stable, ahead = commit_e(src_u, "b"), commit_e(src_u, "s"), commit_e(src_u, "a")
        run_cmd(["git", "-C", str(src_u), "checkout", "-q", "--detach", old]); diverged = commit_e(src_u, "d")
        (proj_u / ".jstack").mkdir(); lkp = proj_u / ".jstack/lock.json"
        def qry(req, timeout):
            eps = {"/releases/latest": {"tag_name": "v0.2.0", "draft": False, "prerelease": False}, "/git/ref/tags/v0.2.0": {"object": {"type": "tag", "sha": "1" * 40}}, "/git/tags/" + "1" * 40: {"object": {"type": "commit", "sha": stable}}}
            return io.BytesIO(json.dumps(eps[req.full_url[len(upd["API"]):]]).encode())
        with patch("urllib.request.OpenerDirector.open", side_effect=qry):
            for sha, exp in ((old[:7], "available"), (stable[:7], "current"), (ahead, "ahead"), (diverged, "diverged"), ("0" * 40, "unknown")):
                lkp.write_text(json.dumps({"version": 1, "jstack": {"version": "0.1.0", "commit": sha}}))
                buf = io.StringIO()
                with redirect_stdout(buf): upd["check"](src_u, proj_u, True)
                self.assertEqual(json.loads(buf.getvalue())["status"], exp)
        with patch("urllib.request.OpenerDirector.open", side_effect=HTTPError(upd["API"], 404, "NF", {}, None)):
            buf = io.StringIO()
            with redirect_stdout(buf): upd["check"](src_u, proj_u, True)
            self.assertEqual(json.loads(buf.getvalue())["status"], "unknown")
        self.assertIn("usage: jstack doctor --updates", run_cmd([sys.executable, "-IB", str(REPO / "scripts/updates.py"), "--help"]).stdout)

    def test_structured_doctor_and_mcp_probe(self) -> None:
        r = self.iso.base / "doc-cap"; init_git_repo(r)
        srv = self.iso.base / "mcp_srv.py"
        srv.write_text(
            "import json, sys\n"
            "req = json.loads(sys.stdin.readline())\n"
            "if '--fail' in sys.argv: sys.exit(2)\n"
            "print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05', 'capabilities': {}}}), flush=True)\n"
        )
        (r / ".jstack").mkdir()
        (r / ".jstack/config.json").write_text(json.dumps({
            "capabilities": {
                "mcp": [{"id": "local-echo", "enabled": True, "command": sys.executable, "args": [str(srv)]}],
                "settings": [{"id": "s1", "harness": "claude-code", "key": "cleanupPeriodDays", "value": 14}],
            }
        }))
        self.assertEqual(run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(r)], env=self.iso.env()).returncode, 0)

        # Legacy --json remains an array; --structured returns schema_version 2.0
        leg = json.loads(run_cmd([str(JSTACK), "doctor", "--json", "--repo", str(r)], env=self.iso.env()).stdout)
        self.assertIsInstance(leg, list)
        st = json.loads(run_cmd([str(JSTACK), "doctor", "--structured", "--repo", str(r)], env=self.iso.env()).stdout)
        self.assertEqual((st["schema_version"], st["ok"]), ("2.0", True))
        by_h = {h["harness"]: h for h in st["harnesses"]}
        self.assertEqual((by_h["codex"]["catalog_visible_skills"], by_h["codex"]["explicit_only_skills"]), (12, 6))
        self.assertEqual((by_h["claude-code"]["catalog_visible_skills"], by_h["claude-code"]["explicit_only_skills"]), (3, 15))
        self.assertFalse(by_h["pi"]["native_subagents"])
        self.assertTrue(any(d["code"] == "HARNESS_DIRECT_VERIFY_ONLY" and d["harness"] == "pi" for d in st["diagnostics"]))
        self.assertTrue(any(d["code"] == "HARNESS_EXPLICIT_ONLY_SKILLS" and d["harness"] == "codex" for d in st["diagnostics"]))
        mcp_cap = next(c for c in st["capabilities"] if c["id"] == "local-echo")
        self.assertEqual((mcp_cap["configured"], mcp_cap["runtime_verified"]), (True, False))
        self.assertTrue(any(d["code"] == "CAPABILITY_UNSUPPORTED" and d["status"] == "unsupported" for d in st["diagnostics"]))

        # Explicit --probe-mcp runs real JSON-RPC initialize handshake
        pr_ok = run_cmd([str(JSTACK), "doctor", "--structured", "--probe-mcp", "local-echo", "--repo", str(r)], env=self.iso.env())
        self.assertEqual(pr_ok.returncode, 0, pr_ok.stdout + pr_ok.stderr)
        pr_data = json.loads(pr_ok.stdout)
        self.assertTrue(next(c for c in pr_data["capabilities"] if c["id"] == "local-echo")["runtime_verified"])

        # Broken MCP fails probe cleanly
        (r / ".jstack/config.json").write_text(json.dumps({"capabilities": {"mcp": [{"id": "local-echo", "enabled": True, "command": sys.executable, "args": [str(srv), "--fail"]}]}}))
        self.assertEqual(run_cmd([str(JSTACK), "refresh", "--repo", str(r)], env=self.iso.env()).returncode, 0)
        pr_bad = run_cmd([str(JSTACK), "doctor", "--structured", "--probe-mcp", "local-echo", "--repo", str(r)], env=self.iso.env())
        self.assertEqual(pr_bad.returncode, 1)
        self.assertTrue(any(d["code"] == "MCP_PROBE_FAILED" for d in json.loads(pr_bad.stdout)["diagnostics"]))

        # User + project duplicate wiring warning without overwriting either
        c_loc = self.iso.home / ".cursor/plugins/local/flow/.cursor-plugin"
        c_loc.mkdir(parents=True)
        shutil.copy2(REPO / "plugins/flow/.cursor-plugin/plugin.json", c_loc / "plugin.json")
        dup_st = json.loads(run_cmd([str(JSTACK), "doctor", "--structured", "--repo", str(r)], env=self.iso.env()).stdout)
        self.assertTrue(any(d["code"] == "DUPLICATE_USER_PROJECT_WIRING" and d["harness"] == "cursor" for d in dup_st["diagnostics"]))
        self.assertTrue((c_loc / "plugin.json").is_file())

        # Unhydrated CAS vendor reports status=unhydrated, 0 visible skills, and exit code 1
        shutil.rmtree(r / ".jstack/vendor")
        unh = run_cmd([str(JSTACK), "doctor", "--structured", "--repo", str(r)], env=self.iso.env())
        self.assertEqual(unh.returncode, 1)
        unh_doc = json.loads(unh.stdout)
        self.assertTrue(any(d["status"] == "unhydrated" for d in unh_doc["diagnostics"]))
        self.assertTrue(all(h["catalog_visible_skills"] == 0 and h["explicit_only_skills"] == 0 for h in unh_doc["harnesses"]))
