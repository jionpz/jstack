"""Consolidates CAS/hydration, clone, project install/lifecycle/refresh, Pi, and OMP user tests."""
from __future__ import annotations
import hashlib, json, os, re, shutil, stat, subprocess, sys, unittest
from pathlib import Path
from _harness import IsolatedEnv, JSTACK, PROJECT_INSTALL, REPO, USER_INSTALL_SH, bash_exe, extract_shell_func, init_git_repo, run_cmd

PLUGINS = ("pstack", "spec", "flow")
PI_REC = "npm:@tintinweb/pi-subagents@0.23.2"
ROUTE_BEGIN = b"<!-- BEGIN jstack:route -->"
ROUTE_END = b"<!-- END jstack:route -->"
FAKE_PI = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
sp = Path(os.environ["FAKE_PI_STATE"])
st = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"user": None, "project": None, "installs": []}
st.setdefault("installs", [])
if sys.argv[1] == "list":
    for sc, lb in (("user", "User packages:"), ("project", "Project packages:")):
        src, ver = st.get(f"{sc}_source"), st.get(sc)
        if src or ver:
            print(lb); print(f"  {src or f'npm:@tintinweb/pi-subagents@{ver}'}"); print("    /fake/pkg")
    sys.exit(0)
if sys.argv[1] == "install":
    src = next((a for a in sys.argv[2:] if a.startswith("npm:")), None)
    sc = "project" if any(a in ("-l", "--local") for a in sys.argv[2:]) else "user"
    if os.environ.get("FAKE_PI_FAIL_INSTALL") == "1": sys.exit("fake fail")
    if os.environ.get("npm_config_ignore_scripts") != "true": sys.exit(2)
    st[sc] = "0.23.2"; st["installs"].append({"source": src, "scope": sc, "cwd": os.getcwd(), "args": sys.argv[2:], "ignore_scripts": os.environ.get("npm_config_ignore_scripts")})
    sp.write_text(json.dumps(st), encoding="utf-8")
    p = (Path.cwd() / ".pi/settings.json") if sc == "project" else (Path(os.environ["HOME"]) / ".pi/agent/settings.json")
    p.parent.mkdir(parents=True, exist_ok=True); d = json.loads(p.read_text()) if p.exists() else {}
    pkgs = d.get("packages", []); (pkgs.append(src) if src not in pkgs else None); d["packages"] = pkgs
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"); sys.exit(0)
sys.exit(3)
'''


def _chmod_writable_tree(root: Path) -> None:
    if not root.exists():
        return
    for dp, _, _ in os.walk(root):
        try:
            Path(dp).chmod(0o755)
        except OSError:
            pass


def _copy_checkout(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for item in ("jstack", "package.json", ".claude-plugin", "scripts", "plugins", "src"):
        s, d = REPO / item, dest / item
        if s.is_dir(): shutil.copytree(s, d, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else: shutil.copy2(s, d)
    (dest / "upstream").mkdir()
    for lk in (REPO / "upstream").glob("*.lock.json"): shutil.copy2(lk, dest / "upstream" / lk.name)


def _tree_hash(path: Path) -> str:
    buf = bytearray()
    if path.is_dir():
        files = []
        for p in path.rglob("*"):
            if p.is_file() and not p.is_symlink():
                rel = p.relative_to(path).as_posix()
                parts = Path(rel).parts[:-1]
                if p.name != ".DS_Store" and "node_modules" not in parts and "__pycache__" not in parts and not p.name.endswith(".pyc"):
                    files.append((rel, p))
        for rel, p in sorted(files, key=lambda x: os.fsencode(x[0])):
            d = hashlib.sha256(p.read_bytes()).hexdigest().encode()
            buf.extend(d + b"  ./" + os.fsencode(rel) + b"\n")
    return hashlib.sha256(buf).hexdigest()


class InstallAndCasTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-cas-", seed_cas=True)
        self.env = self.iso.env()
        self.bins = {p: self.iso.write_shim(p, '#!/bin/sh\nif [ "${0##*/} ${1:-} ${2:-}" = "claude plugin list" ]; then printf "[]\\n"; exit 0; fi\nprintf "%s\\n" "$0 $*" >>"$HOME/calls"\nexit 97\n') for p in ("claude", "pi", "omp", "cursor", "codex", "gbrain")}

    def tearDown(self) -> None:
        _chmod_writable_tree(self.iso.base)
        self.iso.cleanup()

    def _run_js(self, *args: str, cli: Path = JSTACK, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return run_cmd([str(cli), *args], cwd=cwd, env=env or self.env)

    def test_opencode_project_entry_shares_route_and_preserves_host_config(self) -> None:
        app = self.iso.base / "opencode-project"; init_git_repo(app)
        config = app / "opencode.json"
        config.write_text('{"permissions":[{"action":"*","resource":"*","effect":"deny"}]}')
        original = config.read_bytes()
        for cmd in (("install", "--scope", "project", "--harnesses", "opencode,codex"), ("refresh",)):
            result = self._run_js(*cmd, "--repo", str(app))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((app / ".agents/skills/route/SKILL.md").is_file())
            self.assertEqual(config.read_bytes(), original)
        lock = json.loads((app / ".jstack/lock.json").read_text())
        op_recs = set(lock["harnesses"]["opencode"]["records"])
        self.assertEqual(lock["entry_mode"], "full")
        self.assertEqual(len(op_recs), 19)
        self.assertTrue({"AGENTS.md", ".agents/skills/route", ".agents/skills/poteto-mode"} <= op_recs)
        self.assertTrue(all(p == "AGENTS.md" or p.startswith(".agents/skills/") for p in op_recs))
        result = self._run_js("uninstall", "--scope", "project", "--harnesses", "opencode", "--repo", str(app))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((app / ".agents/skills/route/SKILL.md").is_file())  # still owned by Codex
        self.assertEqual(config.read_bytes(), original)

    def test_cas_hydration_worktree_and_migrate(self) -> None:
        src_a, src_b = self.iso.base / "js-a", self.iso.base / "js-b"
        _copy_checkout(src_a)
        app = self.iso.base / "app-cas"; init_git_repo(app)
        res = self._run_js("install", "--all", "--scope", "project", "--repo", str(app), cli=src_a / "jstack")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr); self.assertIn("vendor 模式 cas", res.stdout)
        lock = json.loads((app / ".jstack/lock.json").read_text())
        self.assertEqual(lock["vendor_mode"], "cas"); tree = lock["vendor"]["tree"]
        sk, hk = "plugins/flow/skills/route/SKILL.md", "plugins/pstack/skills/poteto-mode/scripts/worktree-audit.sh"
        v_sk, c_sk = app / ".jstack/vendor" / sk, self.iso.cas_dir / tree / sk
        self.assertEqual(v_sk.stat().st_ino, c_sk.stat().st_ino)
        self.assertEqual(stat.S_IMODE(v_sk.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE((app / ".jstack/vendor" / hk).stat().st_mode), 0o555)
        self.assertFalse((app / ".gitignore").exists())
        self.assertIn("/.jstack/vendor/", (app / ".git/info/exclude").read_text())
        run_cmd(["git", "-C", str(app), "add", "-A"], env=self.env)
        self.assertEqual(run_cmd(["git", "-C", str(app), "ls-files", ".jstack/vendor"], env=self.env).stdout.strip(), "")
        run_cmd(["git", "-C", str(app), "commit", "-qm", "cas"], env=self.env)

        _copy_checkout(src_b)
        (src_b / "plugins/flow/skills/route/note.txt").write_text("v2\n")
        mf = src_b / "plugins/flow/.claude-plugin/plugin.json"
        md = json.loads(mf.read_text()); md["version"] = "0.1.2+jstack.upgrade"; mf.write_text(json.dumps(md) + "\n")
        self.assertEqual(self._run_js("refresh", "--repo", str(app), cli=src_b / "jstack").returncode, 0)
        self.assertEqual([l.strip() for l in run_cmd(["git", "-C", str(app), "status", "--short"], env=self.env).stdout.splitlines()], ["M .jstack/lock.json"])
        self.assertTrue((app / ".jstack/vendor/plugins/flow/skills/route/note.txt").is_file())
        self.assertEqual(self._run_js("doctor", "--repo", str(app), cli=src_b / "jstack").returncode, 0)

        # committed <-> cas switch + worktree cross-mount fallback + doctor corruption detection
        mode_r = self.iso.base / "app-mode"; init_git_repo(mode_r)
        self.assertEqual(self._run_js("install", "--scope", "project", "--vendor-mode", "committed", "--repo", str(mode_r)).returncode, 0)
        self.assertEqual(json.loads((mode_r / ".jstack/lock.json").read_text())["vendor_mode"], "committed")
        ms = mode_r / ".jstack/vendor" / sk; self.assertTrue(bool(ms.stat().st_mode & stat.S_IWUSR))
        run_cmd(["git", "-C", str(mode_r), "add", "-A"], env=self.env)
        self.assertIn(f".jstack/vendor/{sk}", run_cmd(["git", "-C", str(mode_r), "ls-files", ".jstack/vendor"], env=self.env).stdout)
        self.assertEqual(self._run_js("refresh", "--vendor-mode", "cas", "--repo", str(mode_r)).returncode, 0)
        self.assertEqual(stat.S_IMODE(ms.stat().st_mode), 0o444)
        self.assertEqual(self._run_js("refresh", "--vendor-mode", "committed", "--dry-run", "--repo", str(mode_r)).returncode, 0)
        self.assertEqual(self._run_js("refresh", "--vendor-mode", "committed", "--repo", str(mode_r)).returncode, 0)
        self.assertTrue(bool(ms.stat().st_mode & stat.S_IWUSR))
        self.assertNotIn("/.jstack/vendor/", (mode_r / ".git/info/exclude").read_text())

        wt = self.iso.base / "app-wt"; self.assertEqual(run_cmd(["git", "-C", str(app), "worktree", "add", "-qb", "feat/x", str(wt)], env=self.env).returncode, 0)
        self.assertFalse((wt / ".jstack/vendor").exists())
        _chmod_writable_tree(self.iso.cas_dir); shutil.rmtree(self.iso.cas_dir)
        cenv = {**self.env, "JSTACK_CAS_FORCE_COPY": "1"}
        hyd = self._run_js("hydrate", "--repo", str(wt), env=cenv)
        self.assertEqual(hyd.returncode, 0, hyd.stderr); self.assertIn("copy", hyd.stdout)
        self.assertEqual((wt / ".jstack/vendor" / sk).stat().st_nlink, 1)
        self.assertEqual(self._run_js("doctor", "--repo", str(wt), env=cenv).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(wt), "status", "--porcelain"], env=cenv).stdout.strip(), "")

        # Doctor detects writable file, missing exclude, tracked vendor under cas, and corrupt/missing CAS cache
        doc_r = self.iso.base / "app-doc"; init_git_repo(doc_r)
        self.assertEqual(self._run_js("install", "--scope", "project", "--repo", str(doc_r)).returncode, 0)
        v_doc_sk = doc_r / ".jstack/vendor" / sk
        v_doc_sk.chmod(0o644)
        bw = self._run_js("doctor", "--repo", str(doc_r)); self.assertNotEqual(bw.returncode, 0); self.assertIn("只读", bw.stderr); v_doc_sk.chmod(0o444)
        (doc_r / ".git/info/exclude").write_text("# empty\n")
        bx = self._run_js("doctor", "--repo", str(doc_r)); self.assertNotEqual(bx.returncode, 0); self.assertIn("info/exclude", bx.stderr)
        self.assertEqual(self._run_js("hydrate", "--repo", str(doc_r)).returncode, 0)
        run_cmd(["git", "-C", str(doc_r), "add", "-f", f".jstack/vendor/{sk}"], env=self.env)
        bt = self._run_js("doctor", "--repo", str(doc_r)); self.assertNotEqual(bt.returncode, 0); self.assertIn("migrate-cas", bt.stderr)
        run_cmd(["git", "-C", str(doc_r), "rm", "-rq", "--cached", ".jstack/vendor"], env=self.env)
        doc_tree = json.loads((doc_r / ".jstack/lock.json").read_text())["vendor"]["tree"]
        _chmod_writable_tree(self.iso.cas_dir / doc_tree); shutil.rmtree(self.iso.cas_dir / doc_tree)
        bc = self._run_js("doctor", "--repo", str(doc_r)); self.assertNotEqual(bc.returncode, 0); self.assertIn("CAS 缓存缺失", bc.stderr)
        self.assertEqual(self._run_js("hydrate", "--repo", str(doc_r)).returncode, 0)
        self.assertEqual(self._run_js("doctor", "--repo", str(doc_r)).returncode, 0)

        mig_r = self.iso.base / "app-mig"; init_git_repo(mig_r)
        self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--vendor-mode", "committed", "--repo", str(mig_r)).returncode, 0)
        run_cmd(["git", "-C", str(mig_r), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(mig_r), "commit", "-qm", "c"], env=self.env)
        self.assertGreater(len(run_cmd(["git", "-C", str(mig_r), "ls-files", ".jstack/vendor"], env=self.env).stdout.splitlines()), 50)
        self.assertIn("--dry-run", self._run_js("migrate-cas", "--dry-run", "--repo", str(mig_r)).stdout)
        self.assertEqual(json.loads((mig_r / ".jstack/lock.json").read_text())["vendor_mode"], "committed")
        self.assertEqual(self._run_js("migrate-cas", "--repo", str(mig_r)).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(mig_r), "ls-files", ".jstack/vendor"], env=self.env).stdout.strip(), "")
        self.assertEqual(json.loads((mig_r / ".jstack/lock.json").read_text())["vendor_mode"], "cas")
        self.assertEqual(stat.S_IMODE((mig_r / ".jstack/vendor" / sk).stat().st_mode), 0o444)
        self.assertEqual(self._run_js("doctor", "--repo", str(mig_r)).returncode, 0)

    def test_clone_guidance_and_bom_preservation(self) -> None:
        src = self.iso.base / "source checkout"; init_git_repo(src)
        (src / ".jstack").mkdir(); (src / ".jstack/config.json").write_text('{"must_stop_enabled":true}\n')
        (src / "AGENTS.override.md").write_text("# Codex override\n\nKeep.\n")
        inst = self._run_js("install", "--all", "--scope", "project", "--repo", str(src))
        self.assertEqual(inst.returncode, 0, inst.stderr)
        self.assertIn("接入 gbrain 项目记忆", inst.stdout); self.assertIn("gbrain doctor --only harness_wiring", inst.stdout)
        self.assertFalse((self.iso.home / "calls").exists())
        doc = self._run_js("doctor", "--repo", str(src))
        for res in (inst, doc):
            self.assertEqual(res.returncode, 0); self.assertIn("agents.override.md", res.stderr.casefold())
            self.assertIn(".jstack/vendor/plugins/flow/skills/route/SKILL.md", res.stderr)

        other = self.iso.base / "override-cases"; other.mkdir()
        for h, ov in (("pi", "# Local"), ("codex", " \r\n")):
            (other / "AGENTS.override.md").write_text(ov)
            self.assertNotIn("AGENTS.override.md", self._run_js("install", "--scope", "project", "--harnesses", h, "--repo", str(other)).stderr)
        (other / "AGENTS.override.md").unlink(); (other / "AGENTS.override.md").symlink_to("instructions.md")
        for content, expect in ((None, False), (" \n", False), ("Use mine", True)):
            if content is not None: (other / "instructions.md").write_text(content)
            self.assertEqual("AGENTS.override.md" in self._run_js("doctor", "--repo", str(other)).stderr, expect)

        run_cmd(["git", "-C", str(src), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(src), "commit", "-qm", "c"], env=self.env)
        clone = self.iso.base / "clean clone with spaces"
        self.assertEqual(run_cmd(["git", "clone", "-q", str(src), str(clone)], env=self.env).returncode, 0)
        clone = clone.resolve(); shutil.move(src, self.iso.base / "moved-aside")
        self.assertFalse((clone / ".jstack/vendor").exists())
        cold = self._run_js("doctor", "--repo", str(clone)); self.assertNotEqual(cold.returncode, 0); self.assertIn("jstack hydrate", cold.stderr)
        self.assertEqual(self._run_js("hydrate", "--repo", str(clone)).returncode, 0)
        self.assertEqual(self._run_js("doctor", "--repo", str(clone)).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(clone), "status", "--porcelain"], env=self.env).stdout.strip(), "")
        self.assertTrue({"route", "verify", "archive", "poteto-mode", "interrogate", "grill-with-docs"} <= {p.name for p in (clone / ".agents/skills").iterdir()})
        self.assertTrue((clone / ".agents/skills/poteto-mode/playbooks/bug-fix.md").resolve().is_relative_to(clone))

        agents = clone / "AGENTS.md"; rule = clone / ".claude/rules/jstack-route.md"
        ab, rb = agents.read_bytes(), rule.read_bytes()
        s, e = ab.find(ROUTE_BEGIN), ab.find(ROUTE_END)
        sg = ab[s + len(ROUTE_BEGIN):e].strip(b"\r\n")
        self.assertEqual(sg, rb.strip(b"\r\n")); self.assertFalse((clone / "CLAUDE.md").exists())
        self.assertIn(b".jstack/vendor/plugins/flow/skills/route/SKILL.md", sg)
        self.assertIn(b"never merge, enable auto-merge, or push to the default branch", sg)
        self.assertIsNone(re.search(rb"(?<![A-Za-z0-9_./])/(?:flow:[a-z-]+|skill:[a-z-]+|route|skills)(?![A-Za-z0-9_./:-])", sg))
        pi_s = clone / ".pi/settings.json"
        self.assertNotIn("npm:@tintinweb/pi-subagents", pi_s.read_text() if pi_s.is_file() else "")
        for h in ("pi", "omp"):
            self.assertFalse((clone / f".{h}/extensions/jstack-flow-gates.ts").exists())

        # AGENTS.md preservation (CRLF, modified-block rejection, BOM+frontmatter, EOF ---/..., preface/suffix)
        user_txt = b"# Repo\r\n\r\nKeep."
        exp = ab.replace(b"\n", b"\r\n") + user_txt; agents.write_bytes(exp)
        self.assertEqual(self._run_js("refresh", "--repo", str(clone)).returncode, 0); self.assertEqual(agents.read_bytes(), exp)
        sg_exp = exp[exp.find(ROUTE_BEGIN) + len(ROUTE_BEGIN):exp.find(ROUTE_END)].strip(b"\r\n")
        mod = exp.replace(sg_exp, b"Edited", 1); agents.write_bytes(mod)
        for act in (("refresh", "--dry-run"), ("doctor",), ("uninstall", "--scope", "project")):
            r = self._run_js(*act, "--repo", str(clone)); self.assertNotEqual(r.returncode, 0); self.assertIn("JStack 区块已改动", r.stderr)
        agents.write_bytes(exp)
        self.assertEqual(self._run_js("uninstall", "--scope", "project", "--harnesses", "claude-code,codex", "--repo", str(clone)).returncode, 0)
        self.assertFalse(rule.exists()); self.assertEqual(agents.read_bytes(), exp)
        self.assertEqual(self._run_js("uninstall", "--scope", "project", "--repo", str(clone)).returncode, 0); self.assertEqual(agents.read_bytes(), user_txt)

        hdr = b"\xef\xbb\xbf---\r\ndescription: Local\r\n---\r\n"
        for sample in (hdr + b"\r\n# Title" + b"\r\n\r\nKeep." * 50, hdr + b"\r\n# Title", b"---\ndescription: l\n---", b"---\ndescription: l\n..."):
            agents.write_bytes(sample)
            self.assertEqual(self._run_js("install", "--scope", "project", "--harnesses", "codex", "--repo", str(clone)).returncode, 0)
            self.assertIn(ROUTE_BEGIN, agents.read_bytes())
            self.assertEqual(self._run_js("uninstall", "--scope", "project", "--repo", str(clone)).returncode, 0)
            self.assertEqual(agents.read_bytes(), sample)
        pos = hdr + b"\r\n# Title\r\n\r\nBody.\r\n"; agents.write_bytes(pos)
        self._run_js("install", "--scope", "project", "--harnesses", "codex", "--repo", str(clone))
        ins = agents.read_bytes(); ba = ins.find(ROUTE_BEGIN)
        exp2 = ins[:ba] + b"Preface.\r\n\r\n" + ins[ba:] + b"Suffix.\r\n"; agents.write_bytes(exp2)
        self.assertEqual(self._run_js("refresh", "--repo", str(clone)).returncode, 0); self.assertEqual(agents.read_bytes(), exp2)

    def test_project_install_doctor_refresh_and_guards(self) -> None:
        r = self.iso.base / "proj-repo"; init_git_repo(r)
        self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--repo", str(r), "--dry-run").returncode, 0)
        self.assertFalse((r / ".jstack").exists())
        self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--repo", str(r)).returncode, 0)
        self.assertFalse((r / ".pi/settings.json").exists()); self.assertFalse((r / ".cursor/skills").exists())
        lock = json.loads((r / ".jstack/lock.json").read_text())
        self.assertEqual((lock["entry_mode"], lock["vendor_mode"]), ("full", "cas"))
        self.assertEqual(sorted(lock["harnesses"].keys()), ["claude-code", "codex", "cursor", "omp", "opencode", "pi"])
        self.assertEqual(lock["vendor"]["tree"], _tree_hash(r / ".jstack/vendor"))
        for p in PLUGINS:
            pv = json.loads((REPO / f"plugins/{p}/.claude-plugin/plugin.json").read_text())["version"]
            self.assertEqual(lock["plugins"][p]["version"], pv)
        for d in (".claude/skills", ".agents/skills"):
            self.assertEqual(len(list((r / d).iterdir())), 18); self.assertTrue((r / d / "route").is_symlink())
        # Stale .cursor/skills cleanup + user symlink preserved
        (r / ".cursor/skills").mkdir(parents=True)
        (r / ".cursor/skills/route").symlink_to("../../.jstack/vendor/plugins/flow/skills/route")
        (r / ".cursor/skills/keep").symlink_to("../../somewhere/else")
        cleanup = self._run_js("install", "--all", "--scope", "project", "--repo", str(r))
        self.assertEqual(cleanup.returncode, 0); self.assertFalse((r / ".cursor/skills/route").is_symlink())
        self.assertTrue((r / ".cursor/skills/keep").is_symlink()); self.assertIn(".cursor/skills", cleanup.stdout + cleanup.stderr)
        (r / ".cursor/skills/keep").unlink(); (r / ".cursor/skills").rmdir()

        snap = lambda: (_tree_hash(r / ".agents/agents"), _tree_hash(r / ".codex/agents"), (r / ".claude/rules/jstack-route.md").read_text(), (r / "AGENTS.md").read_text(), (r / ".jstack/lock.json").read_text())
        before = snap(); self._run_js("install", "--all", "--scope", "project", "--repo", str(r)); self.assertEqual(snap(), before)

        doc_json = json.loads(self._run_js("doctor", "--repo", str(r), "--json").stdout)
        v_rows = [row for row in doc_json if row["harness"] == "vendor"]
        self.assertTrue(len(v_rows) == 3 and all(row["lock"] == "ok" for row in v_rows))

        # Tampering / missing / user collisions + gitignore remediation
        for p_str in (".agents/skills/route", ".claude/rules/jstack-route.md", ".agents/agents/poteto-agent.md", ".codex/agents/poteto-agent.toml"):
            tgt = r / p_str; tgt.unlink()
            self.assertNotEqual(self._run_js("doctor", "--repo", str(r)).returncode, 0)
            self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--repo", str(r)).returncode, 0)
        rule_f = r / ".claude/rules/jstack-route.md"; saved = rule_f.read_text()
        rule_f.write_text("user owned\n")
        self.assertNotEqual(self._run_js("doctor", "--repo", str(r)).returncode, 0)
        self.assertNotEqual(self._run_js("install", "--all", "--scope", "project", "--repo", str(r)).returncode, 0)
        self.assertEqual(rule_f.read_text(), "user owned\n"); rule_f.write_text(saved)

        (r / ".gitignore").write_text("research/\n/.jstack/\n/.omp/\n/.claude/*\n")
        d_gi = self._run_js("doctor", "--repo", str(r), "--json")
        self.assertNotEqual(d_gi.returncode, 0); self.assertIn("被 Git 忽略", d_gi.stderr); self.assertIn("!/.jstack/lock.json", d_gi.stderr)
        json.loads(d_gi.stdout)
        fixes = [l[2:] for l in d_gi.stderr.splitlines() if l.startswith("  !/")]
        with (r / ".gitignore").open("a") as fh: fh.write("\n" + "\n".join(fixes) + "\n")
        self.assertEqual(self._run_js("doctor", "--repo", str(r)).returncode, 0)

        # Entry modes: full (18 curated skills), refresh preserves full, protected downgrade -> minimal
        em = self.iso.base / "entry-modes"; init_git_repo(em)
        self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--entry-mode", "full", "--repo", str(em)).returncode, 0)
        self.assertEqual(len(list((em / ".claude/skills").iterdir())), 18)
        self._run_js("refresh", "--repo", str(em))
        self.assertEqual(json.loads((em / ".jstack/lock.json").read_text())["entry_mode"], "full")
        (em / ".claude/skills/archive").unlink(); (em / ".claude/skills/archive").mkdir(); (em / ".claude/skills/archive/SKILL.md").write_text("user\n")
        self.assertNotEqual(self._run_js("refresh", "--entry-mode", "minimal", "--repo", str(em)).returncode, 0)
        self.assertEqual((em / ".claude/skills/archive/SKILL.md").read_text(), "user\n")
        shutil.rmtree(em / ".claude/skills/archive"); (em / ".claude/skills/archive").symlink_to("../../.jstack/vendor/plugins/flow/skills/archive")
        self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--entry-mode", "minimal", "--repo", str(em)).returncode, 0)
        self.assertEqual([p.name for p in (em / ".claude/skills").iterdir()], ["route"])

        # Lifecycle edge cases: symlink target dir, subdir rejected, v1/commit tamper, multi-repo atomic refresh
        lf = self.iso.base / "lifecycle"; lf.mkdir(); ext_d = self.iso.base / "ext-d"; ext_d.mkdir()
        (lf / ".agents").mkdir(); (lf / ".agents/skills").symlink_to(ext_d)
        self.assertNotEqual(self._run_js("install", "--scope", "project", "--harnesses", "codex", "--repo", str(lf)).returncode, 0)
        (lf / ".agents/skills").unlink(); (lf / ".codex").mkdir()
        init_git_repo(lf)
        self.assertNotEqual(self._run_js("install", "--scope", "project", "--harnesses", "codex", "--repo", str(lf / ".codex"), "--dry-run").returncode, 0)
        self.assertEqual(self._run_js("install", "--scope", "project", "--harnesses", "codex", "--repo", str(lf)).returncode, 0)
        lk = json.loads((lf / ".jstack/lock.json").read_text())
        for mod_lk, needle in (({**lk, "version": 1}, "v1 lock"), ({**lk, "jstack": {**lk["jstack"], "commit": "0" * 40}}, "无法验证 jstack.commit")):
            (lf / ".jstack/lock.json").write_text(json.dumps(mod_lk))
            bad = self._run_js("doctor", "--repo", str(lf)); self.assertNotEqual(bad.returncode, 0); self.assertIn(needle, bad.stderr)
        (lf / ".jstack/lock.json").write_text(json.dumps(lk))
        self.assertEqual(self._run_js("uninstall", "--scope", "project", "--repo", str(lf)).returncode, 0)
        self.assertFalse((lf / ".jstack/vendor").exists())

        ra, rb = self.iso.base / "ref a", self.iso.base / "ref b"; init_git_repo(ra); rb.mkdir()
        self._run_js("install", "--scope", "project", "--repo", str(ra), "--harnesses", "cursor")
        self._run_js("install", "--scope", "project", "--repo", str(rb), "--harnesses", "pi")
        (ra / ".cursor/agents/poteto-agent.md").unlink()
        self.assertNotEqual(self._run_js("refresh", "--repo", str(ra), "--repo", str(self.iso.base)).returncode, 0)
        self.assertFalse((ra / ".cursor/agents/poteto-agent.md").exists())
        self.assertEqual(self._run_js("refresh", "--repo", str(ra), "--repo", str(rb)).returncode, 0)
        self.assertTrue((ra / ".cursor/agents/poteto-agent.md").is_file())

        # Legacy v3 hook + extension retirement on refresh (preserving user hooks/settings)
        leg = self.iso.base / "legacy-retire"; init_git_repo(leg)
        self.assertEqual(self._run_js("install", "--scope", "project", "--harnesses", "claude-code,pi", "--repo", str(leg)).returncode, 0)
        leg_lock = json.loads((leg / ".jstack/lock.json").read_text())
        h_cmd = 'JSTACK_CURSOR_HOOK_SOURCE=claude-project exec "${CLAUDE_PROJECT_DIR}/.jstack/vendor/plugins/flow/hooks/prompt.sh"'
        frag = ["UserPromptSubmit", {}, {"type": "command", "command": h_cmd, "timeout": 10}]
        (leg / ".claude/settings.json").write_text(json.dumps({"userSetting": "keep", "hooks": {"UserPromptSubmit": [{"hooks": [frag[2]]}]}}))
        ext_f = leg / ".pi/extensions/jstack-flow-gates.ts"; ext_f.parent.mkdir(parents=True)
        ext_f.write_text('// generated by jstack install --scope project\nexport { default } from "../../.jstack/vendor/plugins/flow/extensions/pi.ts";\n')
        leg_lock["harnesses"]["claude-code"]["records"].append(".claude/settings.json")
        leg_lock["harnesses"]["pi"]["records"].append(".pi/extensions/jstack-flow-gates.ts")
        leg_lock["managed"][".claude/settings.json"] = {
            "kind": "hooks", "sha256": hashlib.sha256(json.dumps([frag], sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest(),
            "fragments": [frag], "created_file": False, "created_hooks": True, "created_events": ["UserPromptSubmit"],
        }
        leg_lock["managed"][".pi/extensions/jstack-flow-gates.ts"] = {"kind": "file", "sha256": hashlib.sha256(ext_f.read_bytes()).hexdigest(), "executable": False}
        (leg / ".jstack/lock.json").write_text(json.dumps(leg_lock))
        self.assertNotEqual(self._run_js("doctor", "--repo", str(leg)).returncode, 0)
        self.assertEqual(self._run_js("refresh", "--repo", str(leg)).returncode, 0)
        self.assertFalse(ext_f.exists())
        self.assertEqual(json.loads((leg / ".claude/settings.json").read_text()), {"userSetting": "keep"})
        self.assertEqual(self._run_js("doctor", "--repo", str(leg)).returncode, 0)

    def test_local_only_project_install(self) -> None:
        app = self.iso.base / "app-local-only"; init_git_repo(app)
        excluded = app / ".git/info/exclude"
        user_excludes = excluded.read_bytes() + b"/my-notes.txt\n"
        excluded.write_bytes(user_excludes)
        (app / "AGENTS.md").write_text("team\n")
        run_cmd(["git", "-C", str(app), "add", "-A"], env=self.env)
        run_cmd(["git", "-C", str(app), "commit", "-qm", "team"], env=self.env)
        (app / "AGENTS.md").write_text("team\nmy local edit\n")
        res = self._run_js("install", "--all", "--scope", "project", "--local-only", "--repo", str(app))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        lock_path = app / ".jstack/lock.json"
        self.assertTrue(json.loads(lock_path.read_text())["local_only"])
        self.assertEqual((app / "AGENTS.md").read_text(), "team\nmy local edit\n")
        self.assertEqual(run_cmd(["git", "-C", str(app), "status", "--porcelain"], env=self.env).stdout, " M AGENTS.md\n")
        self.assertIn("/.jstack/lock.json", excluded.read_text())
        self.assertTrue((app / ".agents/skills/route/SKILL.md").is_file())
        self.assertEqual(self._run_js("doctor", "--repo", str(app)).returncode, 0)
        self.assertEqual(self._run_js("refresh", "--repo", str(app)).returncode, 0)
        self.assertTrue(json.loads(lock_path.read_text())["local_only"])
        removed = self._run_js("uninstall", "--scope", "project", "--repo", str(app))
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertEqual(excluded.read_bytes(), user_excludes)
        self.assertEqual(run_cmd(["git", "-C", str(app), "ls-files", "-v", "AGENTS.md"], env=self.env).stdout, "H AGENTS.md\n")
        self.assertEqual(run_cmd(["git", "-C", str(app), "status", "--porcelain"], env=self.env).stdout, " M AGENTS.md\n")

    def test_local_only_refusals_leave_git_and_project_unmodified(self) -> None:
        app = self.iso.base / "local-refuse"; app.mkdir()
        args = ("install", "--harnesses", "claude-code", "--scope", "project", "--local-only", "--repo", str(app))
        def refused(*extra):
            res = self._run_js(*args, *extra)
            self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
            return res
        self.assertIn("独立 Git 克隆", refused().stderr)
        self.assertFalse((app / ".jstack").exists())
        init_git_repo(app)
        ignored = app / ".git/info/exclude"; initial_excludes = ignored.read_bytes()
        self.assertIn("只支持 cas", refused("--vendor-mode", "committed").stderr)
        config = app / ".claude/rules/jstack-route.md"; config.parent.mkdir(parents=True); config.write_text("# team rule\n")
        run_cmd(["git", "-C", str(app), "add", "-A"], env=self.env)
        run_cmd(["git", "-C", str(app), "commit", "-qm", "team"], env=self.env)
        self.assertIn(".claude/rules/jstack-route.md", refused().stderr)
        self.assertEqual(config.read_text(), "# team rule\n")
        run_cmd(["git", "-C", str(app), "rm", ".claude/rules/jstack-route.md"], env=self.env)
        (app / ".gitignore").write_text("!/.jstack/lock.json\n")
        self.assertIn("未被 Git 忽略", refused().stderr)
        self.assertEqual(ignored.read_bytes(), initial_excludes)
        self.assertFalse((app / ".jstack").exists())
        self.assertFalse(config.exists())

    def test_install_lock_rejects_ephemeral_source_branch(self) -> None:
        src = self.iso.base / "source"; _copy_checkout(src); init_git_repo(src)
        def git(*args):
            return run_cmd(["git", "-C", str(src), *args], env=self.env)
        git("add", "-A"); git("commit", "-qm", "release tree")
        git("remote", "add", "origin", "https://github.com/jionpz/jstack.git")
        main = git("rev-parse", "HEAD").stdout.strip()
        git("update-ref", "refs/remotes/origin/main", main)
        app = self.iso.base / "target"; init_git_repo(app)
        args = ("install", "--scope", "project", "--repo", str(app))
        applied = self._run_js(*args, cli=src / "jstack")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        lock = app / ".jstack/lock.json"
        self.assertEqual(json.loads(lock.read_text())["jstack"]["commit"], main)
        git("commit", "--allow-empty", "-qm", "candidate")
        head = git("rev-parse", "HEAD").stdout.strip()
        git("update-ref", "refs/remotes/origin/feature", head)
        applied = self._run_js("refresh", "--repo", str(app), cli=src / "jstack")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertNotIn("commit", json.loads(lock.read_text())["jstack"])

    def test_pi_skill_filter_and_recommended(self) -> None:
        # Pi skill duplicate-name filter
        repo_f = self.iso.base / "pi-flt"; agents = repo_f / ".agents/skills"; vp = repo_f / ".jstack/vendor"
        for d in (agents / "review", agents / "wayfinder", agents / "other", vp / "plugins/flow/skills/review", vp / "plugins/pstack/skills/poteto-mode", vp / "plugins/spec/skills/engineering/wayfinder"):
            d.mkdir(parents=True); (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: f\n---\n")
        ps = repo_f / ".pi/settings.json"; ps.parent.mkdir(parents=True)
        src_p = os.path.relpath(vp, ps.parent)
        (agents / "review/SKILL.md").unlink()
        ps.write_text(json.dumps({"packages": [{"source": "npm:x@1.0", "skills": ["-skills/x"]}, {"source": src_p, "skills": ["-plugins/flow/skills/review", "+plugins/flow/skills/execute", "-plugins/flow/skills/custom"]}]}))
        r1 = run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "pi-skill-filter", "--settings", str(ps), "--agents", str(agents), "--root", str(vp)], env=self.env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        pks = json.loads(ps.read_text())["packages"]
        self.assertEqual(pks[0], {"source": "npm:x@1.0", "skills": ["-skills/x"]})
        self.assertEqual(pks[1]["skills"], ["+plugins/flow/skills/execute", "-plugins/flow/skills/custom", "-plugins/spec/skills/engineering/wayfinder"])
        shutil.rmtree(agents); agents.mkdir()
        ps.write_text(json.dumps({"packages": [src_p]}))
        self.assertIn("no duplicate", run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "pi-skill-filter", "--settings", str(ps), "--agents", str(agents), "--root", str(vp)], env=self.env).stdout)

        # Pi recommended installer + project declaration staging
        st = self.iso.base / "pi-st.json"; self.iso.write_shim("pi", FAKE_PI)
        rp = self.iso.base / "pi-rec-repo"; rp.mkdir(); pe = self.iso.env({"FAKE_PI_STATE": str(st)})
        pi_cmd = lambda *a, env=pe: run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "pi-recommended", *a], env=env)
        st.write_text(json.dumps({"user": None, "project": None, "installs": []}))
        us = self.iso.home / ".pi/agent/settings.json"; us.parent.mkdir(parents=True); us.write_text('{"models":{"a":"x"},"packages":[]}\n')
        p1 = json.loads(pi_cmd("--scope", "user", "--json").stdout)
        self.assertEqual((p1["status"], p1["source"], p1["version"]), ("installed", PI_REC, "0.23.2"))
        self.assertEqual(json.loads(us.read_text())["packages"], [PI_REC])
        self.assertIn("跳过", pi_cmd("--scope", "user").stdout)
        st.write_text(json.dumps({"user": "0.23.2", "project": None, "project_source": "npm:@other/pi-subagents-helper@4.0.0", "installs": []}))
        p2 = json.loads(pi_cmd("--scope", "project", "--repo", str(rp), "--json").stdout)
        self.assertEqual((p2["status"], p2["config"]), ("installed", ".pi/settings.json"))
        st.write_text(json.dumps({"user": None, "project": "0.24.0", "installs": []}))
        self.assertEqual(json.loads(pi_cmd("--scope", "project", "--repo", str(rp), "--json").stdout)["matches_pinned"], False)
        self.assertNotEqual(pi_cmd("--scope", "user", env={**pe, "FAKE_PI_FAIL_INSTALL": "1"}).returncode, 0)
        self.assertNotEqual(pi_cmd("--scope", "user", "--pi", str(self.iso.base / "no-pi")).returncode, 0)
        self.assertEqual(json.loads(pi_cmd("--metadata", "--scope", "project", "--repo", str(rp), "--pi", str(self.iso.base / "no-pi")).stdout)["pinned_version"], "0.23.2")
        rp2 = self.iso.base / "pi-rec-stage"; rp2.mkdir()
        self.assertEqual(json.loads(pi_cmd("--stage-project-declaration", "--dry-run", "--scope", "project", "--repo", str(rp2), "--json").stdout)["declaration_created"], False)
        self.assertNotEqual(pi_cmd("--stage-project-declaration", "--json").returncode, 0)
        p3 = json.loads(pi_cmd("--stage-project-declaration", "--scope", "project", "--repo", str(rp2), "--json").stdout)
        self.assertEqual(p3, {"source": PI_REC, "version": "0.23.2", "declaration_created": True})
        self.assertEqual(json.loads(pi_cmd("--stage-project-declaration", "--scope", "project", "--repo", str(rp2), "--json").stdout)["declaration_created"], False)
        (rp2 / ".pi/settings.json").write_text('{"packages":[{"source":"npm:@tintinweb/pi-subagents@0.20.0"}]}\n')
        self.assertEqual(json.loads(pi_cmd("--project-declaration", "--scope", "project", "--repo", str(rp2), "--json").stdout)["version"], "0.20.0")

    def test_omp_user_install(self) -> None:
        gate = self.iso.home / ".omp/agent/extensions/jstack-flow-gates.ts"
        gate.parent.mkdir(parents=True)
        gate.write_text('// generated by jstack install\nexport { default } from "/old/omp.ts";\n')
        self.iso.write_shim("omp", '''#!/usr/bin/env bash
set -eu
printf '%s\\n' "$*" >>"$HOME/omp-calls"
case "$1 $2" in
  "plugin marketplace") [ "$3" = list ] && { [ -f "$HOME/mk" ] && printf "jstack  local\\n" || true; } || touch "$HOME/mk" ;;
  "plugin list") [ "${JSTACK_OMP_TEST_FAIL:-}" != list ] || exit 17
    { [ ! -f "$HOME/ins" ] || cat "$HOME/ins"; } | jq -Rn --arg p "$HOME/.omp/plugins/cache/plugins/jstack flow" '{marketplace:([inputs|{id:.,scope:"user",entries:[{installPath:$p}]}])}' ;;
  "plugin install") [ "${JSTACK_OMP_TEST_FAIL:-}" != install ] || exit 17; printf "%s\\n" "$3" >>"$HOME/ins" ;;
  "plugin upgrade") [ "${JSTACK_OMP_TEST_FAIL:-}" != upgrade ] || exit 17; grep -Fxq "$3" "$HOME/ins" ;;
  *) exit 19 ;;
esac
''')
        fn = extract_shell_func([USER_INSTALL_SH], "cleanup_legacy_omp_extension") + "\n" + extract_shell_func([USER_INSTALL_SH], "install_omp_user")
        def run_omp(extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            scr = f'set -eu\nROOT={str(REPO)!r}\nPLUGINS="pstack spec flow"\nMARKETPLACE=jstack\nsay() {{ :; }}\ndie() {{ echo "$*" >&2; exit 1; }}\n{fn}\ninstall_omp_user\n'
            return run_cmd([bash_exe(), "-c", scr], env=self.iso.env(extra))

        self.assertEqual(run_omp().returncode, 0)
        self.assertFalse(gate.exists())
        calls = (self.iso.home / "omp-calls").read_text().splitlines()
        self.assertEqual((sum(c.startswith("plugin install ") for c in calls), sum(c.startswith("plugin upgrade ") for c in calls)), (3, 0))
        (self.iso.home / "ins").write_text("pstack@jstack\nflow@jstack\n")
        self.assertEqual(run_omp().returncode, 0)
        for fail in ("list", "upgrade", "install"):
            if fail == "install": (self.iso.home / "ins").write_text("pstack@jstack\nspec@jstack\n")
            self.assertNotEqual(run_omp({"JSTACK_OMP_TEST_FAIL": fail}).returncode, 0)
        # User-owned extension file or symlink is preserved
        gate.write_text("user owned\n"); self.assertEqual(run_omp().returncode, 0); self.assertEqual(gate.read_text(), "user owned\n")
        gate.unlink(); (self.iso.home / "lt").write_text("keep\n"); gate.symlink_to(self.iso.home / "lt")
        self.assertEqual(run_omp().returncode, 0); self.assertEqual((self.iso.home / "lt").read_text(), "keep\n")

    def test_managed_capabilities_projection_coexistence_and_rollback(self) -> None:
        r = self.iso.base / "cap-proj"; init_git_repo(r)
        # Pre-existing user configs & third-party MCP/hooks/settings
        (r / ".mcp.json").write_text(json.dumps({"mcpServers": {"third-party": {"command": "echo", "args": ["tp"]}}}))
        (r / ".claude").mkdir(); (r / ".claude/settings.json").write_text(json.dumps({"userSetting": "keep", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]}}))
        (r / ".pi").mkdir(); (r / ".pi/settings.json").write_text(json.dumps({"theme": "nord"}))
        (r / ".jstack/custom/skills/team-lint").mkdir(parents=True)
        (r / ".jstack/custom/skills/team-lint/SKILL.md").write_text("---\nname: team-lint\ndescription: lint\n---\n")
        (r / ".jstack/custom/agents").mkdir(parents=True)
        (r / ".jstack/custom/agents/sec-auditor.md").write_text("---\nname: sec-auditor\ndescription: audit\nbackground: true\n---\nCheck security.\n")

        # Reject secrets in MCP and forbidden boundary keys in settings
        for bad_cfg in (
            {"capabilities": {"mcp": [{"id": "bad", "enabled": True, "command": "node", "env": {"API_KEY": "secret"}}]}},
            {"capabilities": {"settings": [{"id": "s1", "harness": "claude-code", "key": "permissions", "value": "allow"}]}},
        ):
            (r / ".jstack/config.json").write_text(json.dumps(bad_cfg))
            self.assertNotEqual(run_cmd([str(JSTACK), "install", "--scope", "project", "--harnesses", "claude-code", "--repo", str(r)], env=self.env).returncode, 0)

        # Default MCP disabled (opt-in) + skill/agent/settings enabled
        cfg = {
            "capabilities": {
                "skills": [{"id": "team-lint", "source": ".jstack/custom/skills/team-lint"}],
                "agents": [{"id": "sec-auditor", "source": ".jstack/custom/agents/sec-auditor.md"}],
                "mcp": [{"id": "echo-mcp", "command": sys.executable, "args": ["-c", "pass"], "env_refs": ["DEMO_API_TOKEN"]}],
                "settings": [
                    {"id": "cl-clean", "harness": "claude-code", "key": "cleanupPeriodDays", "value": 30},
                    {"id": "pi-think", "harness": "pi", "key": "defaultThinkingLevel", "value": "medium"},
                ],
            }
        }
        (r / ".jstack/config.json").write_text(json.dumps(cfg))
        dry = self._run_js("install", "--all", "--scope", "project", "--repo", str(r), "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr); self.assertIn("新增 .claude/skills/team-lint", dry.stdout)
        self.assertFalse((r / ".jstack/lock.json").exists())

        self.assertEqual(self._run_js("install", "--all", "--scope", "project", "--repo", str(r)).returncode, 0)
        self.assertNotIn("echo-mcp", json.loads((r / ".mcp.json").read_text())["mcpServers"])
        self.assertTrue((r / ".claude/skills/team-lint/SKILL.md").is_file())
        self.assertTrue((r / ".agents/skills/team-lint/SKILL.md").is_file())
        self.assertIn("run_in_background: true", (r / ".agents/agents/sec-auditor.md").read_text())
        self.assertIn("developer_instructions", (r / ".codex/agents/sec-auditor.toml").read_text())
        self.assertEqual(json.loads((r / ".claude/settings.json").read_text())["cleanupPeriodDays"], 30)
        self.assertEqual(json.loads((r / ".claude/settings.json").read_text())["userSetting"], "keep")
        self.assertEqual(json.loads((r / ".pi/settings.json").read_text())["defaultThinkingLevel"], "medium")
        self.assertEqual(json.loads((r / ".pi/settings.json").read_text())["theme"], "nord")

        # Enable MCP -> dry-run reports unsupported on pi/omp/codex; install writes .mcp.json + .cursor/mcp.json
        cfg["capabilities"]["mcp"][0]["enabled"] = True
        (r / ".jstack/config.json").write_text(json.dumps(cfg))
        dry2 = self._run_js("refresh", "--repo", str(r), "--dry-run")
        self.assertEqual(dry2.returncode, 0); self.assertIn("! 不支持：echo-mcp (mcp) -> pi", dry2.stdout)
        self.assertEqual(self._run_js("refresh", "--repo", str(r)).returncode, 0)
        self.assertEqual(self._run_js("refresh", "--repo", str(r)).returncode, 0)  # idempotent
        cl_mcp = json.loads((r / ".mcp.json").read_text())["mcpServers"]
        cu_mcp = json.loads((r / ".cursor/mcp.json").read_text())["mcpServers"]
        self.assertEqual(cl_mcp["third-party"], {"command": "echo", "args": ["tp"]})
        self.assertEqual(cl_mcp["echo-mcp"]["env"], {"DEMO_API_TOKEN": "${DEMO_API_TOKEN}"})
        self.assertEqual(cu_mcp["echo-mcp"]["env"], {"DEMO_API_TOKEN": "${env:DEMO_API_TOKEN}"})

        # Partial disable removes ONLY disabled capability while keeping others & third-party config
        cfg["capabilities"]["mcp"][0]["enabled"] = False
        cfg["capabilities"]["settings"][1]["enabled"] = False
        (r / ".jstack/config.json").write_text(json.dumps(cfg))
        self.assertEqual(self._run_js("refresh", "--repo", str(r)).returncode, 0)
        self.assertEqual(list(json.loads((r / ".mcp.json").read_text())["mcpServers"]), ["third-party"])
        self.assertFalse((r / ".cursor/mcp.json").exists())
        self.assertEqual(json.loads((r / ".pi/settings.json").read_text()), {"theme": "nord"})

        # Third-party MCP server ID conflict refuses without overwriting
        cfg["capabilities"]["mcp"][0]["id"] = "third-party"; cfg["capabilities"]["mcp"][0]["enabled"] = True
        (r / ".jstack/config.json").write_text(json.dumps(cfg))
        conf = self._run_js("refresh", "--repo", str(r))
        self.assertNotEqual(conf.returncode, 0); self.assertIn("已有第三方 MCP 服务 third-party", conf.stderr)
        self.assertEqual(json.loads((r / ".mcp.json").read_text())["mcpServers"]["third-party"]["args"], ["tp"])

        # Restore valid config, hydrate cold clone, and verify clean uninstall
        cfg["capabilities"]["mcp"][0]["id"] = "echo-mcp"
        (r / ".jstack/config.json").write_text(json.dumps(cfg))
        self.assertEqual(self._run_js("refresh", "--repo", str(r)).returncode, 0)
        run_cmd(["git", "-C", str(r), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(r), "commit", "-qm", "caps"], env=self.env)
        clone = self.iso.base / "cap-clone"; run_cmd(["git", "clone", "-q", str(r), str(clone)], env=self.env)
        self.assertEqual(self._run_js("hydrate", "--repo", str(clone)).returncode, 0)
        self.assertEqual(self._run_js("doctor", "--repo", str(clone)).returncode, 0)
        self.assertEqual(self._run_js("uninstall", "--scope", "project", "--repo", str(clone)).returncode, 0)
        self.assertEqual(json.loads((clone / ".mcp.json").read_text()), {"mcpServers": {"third-party": {"command": "echo", "args": ["tp"]}}})
        self.assertEqual(json.loads((clone / ".claude/settings.json").read_text())["userSetting"], "keep")
        self.assertNotIn("cleanupPeriodDays", json.loads((clone / ".claude/settings.json").read_text()))

    def test_vendor_mode_flow_cold_clone_git_history_hydrate_and_transitions(self) -> None:
        src_git = self.iso.base / "jstack-src"
        _copy_checkout(src_git); init_git_repo(src_git)
        def sgit(*args: str) -> subprocess.CompletedProcess[str]:
            return run_cmd(["git", "-C", str(src_git), *args], env=self.env)
        sgit("add", "-A"); sgit("commit", "-qm", "release A")
        sgit("remote", "add", "origin", "https://github.com/jionpz/jstack.git")
        sha_a = sgit("rev-parse", "HEAD").stdout.strip()
        sgit("update-ref", "refs/remotes/origin/main", sha_a)

        # Install --vendor-mode flow --entry-mode minimal
        app = self.iso.base / "team-app"; init_git_repo(app)
        ins = self._run_js("install", "--all", "--scope", "project", "--entry-mode", "minimal", "--vendor-mode", "flow", "--repo", str(app), cli=src_git / "jstack")
        self.assertEqual(ins.returncode, 0, ins.stdout + ins.stderr)
        self.assertIn("vendor 模式 flow", ins.stdout)
        lock = json.loads((app / ".jstack/lock.json").read_text())
        self.assertEqual((lock["vendor_mode"], lock["entry_mode"], lock["jstack"]["commit"]), ("flow", "minimal", sha_a))
        tree = lock["vendor"]["tree"]
        sk_flow = "plugins/flow/skills/route/SKILL.md"
        sk_pstack = "plugins/pstack/skills/poteto-mode/SKILL.md"
        # flow is writable copy (not hardlinked to read-only CAS inode); CAS inode remains 0444; pstack is 0444 hardlink
        v_flow, c_flow = app / ".jstack/vendor" / sk_flow, self.iso.cas_dir / tree / sk_flow
        self.assertNotEqual(v_flow.stat().st_ino, c_flow.stat().st_ino)
        self.assertEqual(stat.S_IMODE(v_flow.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(c_flow.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE((app / ".jstack/vendor" / sk_pstack).stat().st_mode), 0o444)
        self.assertEqual((app / ".jstack/vendor" / sk_pstack).stat().st_ino, (self.iso.cas_dir / tree / sk_pstack).stat().st_ino)
        # Fallback instructions updated without extra config keys
        agents_txt = (app / "AGENTS.md").read_text()
        self.assertIn("domain_docs", agents_txt); self.assertIn("reuse existing mechanisms", agents_txt)
        # Git tracks ONLY plugins/flow under .jstack/vendor
        excl_txt = (app / ".git/info/exclude").read_text()
        self.assertNotIn("/.jstack/vendor/\n", excl_txt)
        self.assertIn("/.jstack/vendor/plugins/pstack/", excl_txt)
        self.assertIn("/.jstack/vendor/plugins/spec/", excl_txt)
        self.assertIn("/.jstack/vendor/.claude-plugin/", excl_txt)
        run_cmd(["git", "-C", str(app), "add", "-A"], env=self.env)
        tracked_v = run_cmd(["git", "-C", str(app), "ls-files", ".jstack/vendor"], env=self.env).stdout.splitlines()
        self.assertGreater(len(tracked_v), 0)
        self.assertTrue(all(p.startswith(".jstack/vendor/plugins/flow/") for p in tracked_v), tracked_v)
        run_cmd(["git", "-C", str(app), "commit", "-qm", "team flow install"], env=self.env)

        # Cold clone works immediately for route/verify/archive with zero broken symlinks
        clone = self.iso.base / "team-clone"
        self.assertEqual(run_cmd(["git", "clone", "-q", str(app), str(clone)], env=self.env).returncode, 0)
        self.assertTrue((clone / ".agents/skills/route/SKILL.md").is_file())
        self.assertTrue((clone / ".claude/skills/route/SKILL.md").is_file())
        self.assertTrue((clone / ".jstack/vendor/plugins/flow/skills/verify/SKILL.md").is_file())
        self.assertTrue((clone / ".jstack/vendor/plugins/flow/skills/archive/SKILL.md").is_file())
        self.assertFalse((clone / ".jstack/vendor/plugins/pstack").exists())
        cold_doc = self._run_js("doctor", "--structured", "--repo", str(clone), cli=src_git / "jstack")
        self.assertEqual(cold_doc.returncode, 1)
        cd = json.loads(cold_doc.stdout)
        self.assertTrue(any(d["status"] == "unhydrated" and "jstack hydrate" in d["message"] and "hydrate --repo" in d["message"] for d in cd["diagnostics"]))
        v_map = {r["plugin"]: r["version"] for r in cd["installations"] if r["harness"] == "vendor"}
        self.assertEqual((v_map["pstack"], v_map["spec"]), ("missing", "missing"))
        self.assertNotEqual(v_map["flow"], "missing")

        # .DS_Store inside partial flow vendor (including plugins/flow/) still counts as unhydrated and hydrates cleanly
        ds = clone / ".jstack/vendor/.DS_Store"; ds.write_bytes(b"")
        ds_flow = clone / ".jstack/vendor/plugins/flow/.DS_Store"; ds_flow.write_bytes(b"")
        ds_doc = json.loads(self._run_js("doctor", "--structured", "--repo", str(clone), cli=src_git / "jstack").stdout)
        self.assertTrue(any(d["status"] == "unhydrated" for d in ds_doc["diagnostics"]))
        mig_p = self._run_js("migrate-cas", "--repo", str(clone), cli=src_git / "jstack")
        self.assertNotEqual(mig_p.returncode, 0); self.assertIn("hydrate", mig_p.stderr)
        ds_dry = self._run_js("hydrate", "--dry-run", "--repo", str(clone), cli=src_git / "jstack")
        self.assertEqual(ds_dry.returncode, 0, ds_dry.stdout + ds_dry.stderr)
        ds.unlink(); ds_flow.unlink()

        # Tampered plugins/flow in cold clone refuses overwrite on hydrate
        cf = clone / ".jstack/vendor" / sk_flow; saved_cf = cf.read_bytes()
        cf.write_text("tampered\n")
        bad_hyd = self._run_js("hydrate", "--repo", str(clone), cli=src_git / "jstack")
        self.assertNotEqual(bad_hyd.returncode, 0)
        self.assertIn("拒绝覆盖", bad_hyd.stderr)
        cf.write_bytes(saved_cf)

        # Advance jstack-src to commit B and wipe CAS cache -> hydrate still succeeds via Git history archive!
        (src_git / "plugins/flow/skills/route/future-note.txt").write_text("v2\n")
        mf = src_git / "plugins/flow/.claude-plugin/plugin.json"
        md = json.loads(mf.read_text()); md["version"] = "4.0.1+jstack.future"; mf.write_text(json.dumps(md) + "\n")
        sgit("add", "-A"); sgit("commit", "-qm", "release B")
        _chmod_writable_tree(self.iso.cas_dir); shutil.rmtree(self.iso.cas_dir)
        hyd = self._run_js("hydrate", "--repo", str(clone), cli=src_git / "jstack")
        self.assertEqual(hyd.returncode, 0, hyd.stdout + hyd.stderr)
        self.assertFalse((clone / ".jstack/vendor/plugins/flow/skills/route/future-note.txt").exists())
        self.assertEqual(stat.S_IMODE(cf.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE((clone / ".jstack/vendor" / sk_pstack).stat().st_mode), 0o444)
        self.assertEqual(self._run_js("doctor", "--repo", str(clone), cli=src_git / "jstack").returncode, 0)

        # Mode transitions: flow -> cas -> flow -> committed -> flow -> migrate-cas
        tr = self.iso.base / "mode-tr"; init_git_repo(tr)
        self.assertEqual(self._run_js("install", "--scope", "project", "--vendor-mode", "flow", "--repo", str(tr)).returncode, 0)
        run_cmd(["git", "-C", str(tr), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(tr), "commit", "-qm", "f"], env=self.env)
        ref_cas = self._run_js("refresh", "--vendor-mode", "cas", "--repo", str(tr))
        self.assertEqual(ref_cas.returncode, 0); self.assertIn("git rm -r --cached", ref_cas.stderr)
        # doctor must not emit false-positive info/exclude error when /.jstack/vendor/ is present and files remain tracked
        tr_doc = json.loads(self._run_js("doctor", "--structured", "--repo", str(tr)).stdout)
        self.assertFalse(any("未被 <git-common-dir>/info/exclude 忽略" in str(d["message"]) for d in tr_doc["diagnostics"]))
        self.assertTrue(any("仍跟踪上游 vendor" in str(d["message"]) for d in tr_doc["diagnostics"]))
        self.assertEqual(stat.S_IMODE((tr / ".jstack/vendor" / sk_flow).stat().st_mode), 0o444)
        self.assertIn("/.jstack/vendor/\n", (tr / ".git/info/exclude").read_text())
        run_cmd(["git", "-C", str(tr), "rm", "-rq", "--cached", ".jstack/vendor"], env=self.env)
        run_cmd(["git", "-C", str(tr), "add", ".jstack/lock.json"], env=self.env)
        run_cmd(["git", "-C", str(tr), "commit", "-qm", "switch to cas"], env=self.env)
        self.assertEqual(self._run_js("doctor", "--repo", str(tr)).returncode, 0)
        # User-written exclude on plugins/flow refuses cas -> flow atomically even when placed ABOVE /.jstack/vendor/
        excl_p = tr / ".git/info/exclude"; saved_excl = excl_p.read_text()
        prepended_excl = "/.jstack/vendor/plugins/flow/\n" + saved_excl
        excl_p.write_text(prepended_excl)
        bad_sw = self._run_js("refresh", "--vendor-mode", "flow", "--repo", str(tr))
        self.assertNotEqual(bad_sw.returncode, 0)
        self.assertEqual(json.loads((tr / ".jstack/lock.json").read_text())["vendor_mode"], "cas")
        self.assertEqual(excl_p.read_text(), prepended_excl)
        excl_p.write_text(saved_excl)
        # Sibling worktree conflict refuses incompatible mode switch BEFORE mutating lock.json or shared exclude
        # (tr_wt is checked out at commit 'f' whose .jstack/lock.json uses vendor_mode='flow')
        tr_wt = self.iso.base / "mode-tr-wt"
        self.assertEqual(run_cmd(["git", "-C", str(tr), "worktree", "add", "-qb", "wt-c", str(tr_wt)], env=self.env).returncode, 0)
        bad_wt = self._run_js("refresh", "--vendor-mode", "committed", "--repo", str(tr))
        self.assertNotEqual(bad_wt.returncode, 0); self.assertIn("其他 worktree", bad_wt.stderr)
        self.assertEqual(json.loads((tr / ".jstack/lock.json").read_text())["vendor_mode"], "cas")
        self.assertIn("/.jstack/vendor/\n", excl_p.read_text())
        run_cmd(["git", "-C", str(tr), "worktree", "remove", "--force", str(tr_wt)], env=self.env)
        self.assertEqual(self._run_js("refresh", "--vendor-mode", "flow", "--repo", str(tr)).returncode, 0)
        self.assertEqual(stat.S_IMODE((tr / ".jstack/vendor" / sk_flow).stat().st_mode), 0o644)
        self.assertIn("/.jstack/vendor/plugins/pstack/", (tr / ".git/info/exclude").read_text())
        self.assertEqual(self._run_js("refresh", "--vendor-mode", "committed", "--repo", str(tr)).returncode, 0)
        self.assertEqual(stat.S_IMODE((tr / ".jstack/vendor" / sk_pstack).stat().st_mode), 0o644)
        self.assertNotIn("/.jstack/vendor/plugins/pstack/", (tr / ".git/info/exclude").read_text())
        self.assertEqual(self._run_js("refresh", "--vendor-mode", "flow", "--repo", str(tr)).returncode, 0)
        run_cmd(["git", "-C", str(tr), "add", "-A"], env=self.env); run_cmd(["git", "-C", str(tr), "commit", "-qm", "back to flow"], env=self.env)
        # migrate-cas refuses when a sibling worktree uses flow mode
        mig_wt = self.iso.base / "mode-tr-mig-wt"
        self.assertEqual(run_cmd(["git", "-C", str(tr), "worktree", "add", "-qb", "wt-flow-mig", str(mig_wt)], env=self.env).returncode, 0)
        bad_mig = self._run_js("migrate-cas", "--repo", str(tr))
        self.assertNotEqual(bad_mig.returncode, 0); self.assertIn("其他 worktree", bad_mig.stderr)
        self.assertEqual(json.loads((tr / ".jstack/lock.json").read_text())["vendor_mode"], "flow")
        run_cmd(["git", "-C", str(tr), "worktree", "remove", "--force", str(mig_wt)], env=self.env)
        mig_res = self._run_js("migrate-cas", "--repo", str(tr))
        self.assertEqual(mig_res.returncode, 0, mig_res.stdout + mig_res.stderr)
        self.assertEqual(json.loads((tr / ".jstack/lock.json").read_text())["vendor_mode"], "cas")
        self.assertEqual(run_cmd(["git", "-C", str(tr), "ls-files", ".jstack/vendor"], env=self.env).stdout.strip(), "")
        self.assertEqual(self._run_js("doctor", "--repo", str(tr)).returncode, 0)
        # .DS_Store-only .jstack/vendor in cas mode reports unhydrated and hydrates cleanly
        shutil.rmtree(tr / ".jstack/vendor"); (tr / ".jstack/vendor").mkdir(parents=True)
        (tr / ".jstack/vendor/.DS_Store").write_bytes(b"")
        ds_cas_doc = json.loads(self._run_js("doctor", "--structured", "--repo", str(tr)).stdout)
        self.assertTrue(any(d["status"] == "unhydrated" for d in ds_cas_doc["diagnostics"]))
        self.assertEqual(self._run_js("hydrate", "--repo", str(tr)).returncode, 0)
        self.assertEqual(self._run_js("doctor", "--repo", str(tr)).returncode, 0)

        # _stage_vendor_from_git rejects symlink-chain escape and cyclic symlink loops, cleaning up dest
        import importlib.util, io, tarfile
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("pi_tar", PROJECT_INSTALL); assert spec and spec.loader
        pi_tar = importlib.util.module_from_spec(spec); spec.loader.exec_module(pi_tar)
        for pairs in (
            (("plugins/flow/d/a", "b/../../.."), ("plugins/flow/d/b", "../..")),
            (("plugins/flow/self", "self"),),
            (("plugins/flow/loop/a", "b"), ("plugins/flow/loop/b", "a")),
        ):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf:
                for name, tgt in pairs:
                    ti = tarfile.TarInfo(name); ti.type = tarfile.SYMTYPE; ti.linkname = tgt; tf.addfile(ti)
            dest_t = self.iso.base / "tar-escape"
            def fake_git(_repo, *args, _raw=buf.getvalue(), **_kw):
                out = _raw if args[0] == "archive" else (b"commit\n" if args[0] == "cat-file" else (os.fsencode(str(src_git)) + b"\n" if args[0] == "rev-parse" and args[1] == "--show-toplevel" else os.fsencode(sha_a) + b"\n"))
                return subprocess.CompletedProcess(["git"], 0, stdout=out, stderr=b"")
            with patch.object(pi_tar, "_git", side_effect=fake_git):
                self.assertFalse(pi_tar._stage_vendor_from_git(src_git, {"jstack": {"commit": sha_a}}, dest_t))
            self.assertFalse(dest_t.exists())


if __name__ == "__main__":
    unittest.main()
