"""Tests for v5 pure personal plugin installer and uninstaller."""
from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import unittest
from pathlib import Path

from _harness import IsolatedEnv, JSTACK, REPO, init_git_repo, run_cmd


def _fake_claude_shim(repo_root: Path) -> str:
    return f"""#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path

cfg = Path(os.environ["CLAUDE_CONFIG_DIR"])
inst_p = cfg / "plugins/installed_plugins.json"
mp_p = cfg / "plugins/known_marketplaces.json"
settings_p = cfg / "settings.json"
args = sys.argv[1:]

def load(p, default):
    return json.loads(p.read_text()) if p.is_file() else default

def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\\n")

if args[:2] == ["plugin", "list"]:
    inst = load(inst_p, {{"version": 2, "plugins": {{}}}})
    out = []
    for pid, items in inst.get("plugins", {{}}).items():
        for it in items:
            out.append({{"id": pid, **it, "enabled": True}})
    print(json.dumps(out))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "list"]:
    mps = load(mp_p, [])
    print(json.dumps(mps))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    src = args[3]
    mps = load(mp_p, [])
    if not any(m.get("name") == "jstack" for m in mps):
        mps.append({{"name": "jstack", "source": "directory", "path": src, "installLocation": src}})
    save(mp_p, mps)
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    mps = [m for m in load(mp_p, []) if m.get("name") != args[3]]
    save(mp_p, mps)
    inst = load(inst_p, {{"version": 2, "plugins": {{}}}})
    inst["plugins"] = {{k: v for k, v in inst.get("plugins", {{}}).items() if not k.endswith(f"@{{args[3]}}")}}
    save(inst_p, inst)
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "update"]:
    sys.exit(0)
if args[:2] == ["plugin", "install"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    mps = load(mp_p, [])
    src_root = Path(mps[0]["path"]) if mps else Path({str(repo_root)!r})
    src = src_root / "plugins" / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = cfg / "plugins/cache/jstack" / name / ver.replace("+", "-")
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    inst = load(inst_p, {{"version": 2, "plugins": {{}}}})
    inst.setdefault("plugins", {{}})[pid] = [{{"scope": "user", "installPath": str(dst), "version": ver}}]
    save(inst_p, inst)
    sys.exit(0)
if args[:2] == ["plugin", "enable"]:
    pid = args[2]
    st = load(settings_p, {{}})
    st.setdefault("enabledPlugins", {{}})[pid] = True
    save(settings_p, st)
    sys.exit(0)
if args[:2] == ["plugin", "uninstall"]:
    pid = args[2]
    inst = load(inst_p, {{"version": 2, "plugins": {{}}}})
    items = inst.get("plugins", {{}}).pop(pid, [])
    for it in items:
        ip = Path(it.get("installPath", ""))
        if ip.is_dir():
            shutil.rmtree(ip)
    save(inst_p, inst)
    sys.exit(0)
sys.exit(2)
"""


def _fake_pi_shim() -> str:
    return f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

agent_dir = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent")
settings_p = agent_dir / "settings.json"
args = sys.argv[1:]
if args[0] == "install":
    src = args[1]
    data = json.loads(settings_p.read_text()) if settings_p.is_file() else {{}}
    pkgs = data.setdefault("packages", [])
    if src not in pkgs:
        pkgs.append(src)
    settings_p.parent.mkdir(parents=True, exist_ok=True)
    settings_p.write_text(json.dumps(data, indent=2) + "\\n")
    sys.exit(0)
if args[0] == "remove":
    src = args[1]
    data = json.loads(settings_p.read_text()) if settings_p.is_file() else {{}}
    data["packages"] = [x for x in data.get("packages", []) if x != src]
    settings_p.parent.mkdir(parents=True, exist_ok=True)
    settings_p.write_text(json.dumps(data, indent=2) + "\\n")
    sys.exit(0)
sys.exit(2)
"""


def _fake_omp_shim(repo_root: Path) -> str:
    return f"""#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path

pdir = Path(os.environ["OMP_PLUGINS_DIR"])
mp_p = pdir / "marketplaces.json"
inst_p = pdir / "installed.json"
args = sys.argv[1:]

def load(p, default):
    return json.loads(p.read_text()) if p.is_file() else default

def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\\n")

if args[:3] == ["plugin", "marketplace", "list"]:
    for m in load(mp_p, []):
        print(f"  {{m['name']}}  {{m['source']}}")
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    mps = load(mp_p, [])
    if not any(m["name"] == "jstack" for m in mps):
        mps.append({{"name": "jstack", "source": args[3]}})
    save(mp_p, mps)
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    save(mp_p, [m for m in load(mp_p, []) if m["name"] != args[3]])
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    inst = load(inst_p, [])
    print(json.dumps({{"npm": [], "marketplace": inst}}))
    sys.exit(0)
if args[:2] == ["plugin", "install"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    mps = load(mp_p, [])
    src_root = Path(mps[0]["source"]) if mps else Path({str(repo_root)!r})
    src = src_root / "plugins" / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = pdir / "cache/plugins" / f"jstack___{{name}}___{{ver}}"
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    inst = [x for x in load(inst_p, []) if x["id"] != pid]
    inst.append({{"id": pid, "scope": "user", "entries": [{{"scope": "user", "installPath": str(dst), "version": ver}}]}})
    save(inst_p, inst)
    sys.exit(0)
if args[:2] == ["plugin", "uninstall"]:
    pid = args[2]
    inst = load(inst_p, [])
    keep = []
    for x in inst:
        if x["id"] == pid:
            for e in x.get("entries", []):
                ip = Path(e["installPath"])
                if ip.is_dir():
                    shutil.rmtree(ip)
        else:
            keep.append(x)
    save(inst_p, keep)
    sys.exit(0)
sys.exit(2)
"""


def _fake_codex_shim(repo_root: Path) -> str:
    return f"""#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path

home = Path(os.environ["CODEX_HOME"])
mp_p = home / "mp.json"
inst_p = home / "installed.json"
args = sys.argv[1:]

def load(p, default):
    return json.loads(p.read_text()) if p.is_file() else default

def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\\n")

if args[:3] == ["plugin", "marketplace", "list"]:
    mp = load(mp_p, None)
    print(json.dumps({{"marketplaces": [{{"name": "jstack", "root": mp["source"], "marketplaceSource": {{"sourceType": "local", "source": mp["source"]}}}}] if mp else []}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    save(mp_p, {{"source": args[3]}})
    print(json.dumps({{"marketplaceName": "jstack"}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    if mp_p.is_file(): mp_p.unlink()
    save(inst_p, [x for x in load(inst_p, []) if not x["pluginId"].endswith(f"@{{args[3]}}")])
    print(json.dumps({{"marketplaceName": args[3]}}))
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    assert "--marketplace" in args, f"unscoped codex plugin list: {{args}}"
    print(json.dumps({{"installed": load(inst_p, []), "available": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "add"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    src_root = Path(load(mp_p, {{"source": {str(repo_root)!r}}})["source"])
    src = src_root / "plugins" / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = home / "plugins/cache/jstack" / name / ver
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    inst = [x for x in load(inst_p, []) if x["pluginId"] != pid]
    inst.append({{"pluginId": pid, "name": name, "marketplaceName": "jstack", "version": ver, "installed": True, "enabled": True}})
    save(inst_p, inst)
    print(json.dumps({{"pluginId": pid, "version": ver}}))
    sys.exit(0)
if args[:2] == ["plugin", "remove"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    inst = [x for x in load(inst_p, []) if x["pluginId"] != pid]
    save(inst_p, inst)
    cdir = home / "plugins/cache/jstack" / name
    if cdir.is_dir():
        shutil.rmtree(cdir)
    print(json.dumps({{"pluginId": pid}}))
    sys.exit(0)
sys.exit(2)
"""


def _copy_release_tree(dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in ("jstack", "package.json", ".claude-plugin", "scripts", "plugins", "src"):
        s, d = REPO / item, dst / item
        if s.is_dir():
            shutil.copytree(s, d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(s, d)


def _bump_flow_version(release_root: Path, new_ver: str) -> None:
    (release_root / "plugins/flow/skills/route/UPGRADE.md").write_text("upgraded\n", encoding="utf-8")
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json"):
        mp = release_root / "plugins/flow" / rel
        data = json.loads(mp.read_text(encoding="utf-8"))
        data["version"] = new_ver
        mp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


class PersonalInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-pers-")
        self.addCleanup(self.iso.cleanup)
        self.biz_repo = self.iso.base / "biz"
        init_git_repo(self.biz_repo)
        self.env = self.iso.env()

    def _assert_biz_clean(self) -> None:
        st = run_cmd(["git", "-C", str(self.biz_repo), "status", "--porcelain"], env=self.env)
        self.assertEqual(st.stdout.strip(), "", st.stdout)
        self.assertFalse((self.biz_repo / ".jstack").exists())
        self.assertFalse((self.biz_repo / ".agents").exists())
        self.assertFalse((self.biz_repo / ".claude").exists())

    def test_cursor_default_idempotent_upgrade_partial_uninstall_and_safety(self) -> None:
        # Default install installs ONLY flow, zero repo mutation.
        r1 = run_cmd([str(JSTACK), "install", "--harness", "cursor"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        pdir = self.iso.home / ".cursor/plugins"
        self.assertTrue((pdir / "local/flow/skills/route/SKILL.md").is_file())
        self.assertFalse((pdir / "local/spec").exists())
        self.assertFalse((pdir / "local/pstack").exists())
        self._assert_biz_clean()

        # Idempotent reinstall preserves exact mtime (zero writes to target).
        route_f = pdir / "local/flow/skills/route/SKILL.md"
        old_mtime_ns = route_f.stat().st_mtime_ns
        r2 = run_cmd([str(JSTACK), "install", "--harness", "cursor"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("无变化", r2.stdout)
        self.assertEqual(route_f.stat().st_mtime_ns, old_mtime_ns)

        # Adding spec,pstack keeps flow intact.
        r3 = run_cmd([str(JSTACK), "install", "--harness", "cursor", "--plugins", "spec,pstack"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertTrue((pdir / "local/spec/.cursor-plugin/plugin.json").is_file())
        self.assertTrue((pdir / "local/pstack/.cursor-plugin/plugin.json").is_file())
        self.assertEqual(route_f.stat().st_mtime_ns, old_mtime_ns)

        # Foreign plugin directory in cursor/plugins/local/ is preserved.
        user_plug = pdir / "local/my-custom"
        user_plug.mkdir(parents=True)
        (user_plug / "note.txt").write_text("keep\n", encoding="utf-8")

        # User edit inside flow blocks uninstall AND blocks multi-plugin uninstall atomically!
        route_f.write_text("user customized\n", encoding="utf-8")
        bad_u = run_cmd([str(JSTACK), "uninstall", "--harness", "cursor", "--plugins", "spec,flow"], cwd=self.biz_repo, env=self.env)
        self.assertNotEqual(bad_u.returncode, 0)
        self.assertTrue((pdir / "local/spec").is_dir(), "atomic pre-check must not delete spec when flow fails ownership")
        self.assertEqual(route_f.read_text(encoding="utf-8"), "user customized\n")

        # Empty user dir and node_modules inside Cursor flow block uninstall; symlinked parent dir is rejected.
        empty_udir = pdir / "local/flow/my-empty-user-dir"
        empty_udir.mkdir()
        self.assertNotEqual(run_cmd([str(JSTACK), "uninstall", "--harness", "cursor", "--plugins", "flow"], env=self.env).returncode, 0)
        empty_udir.rmdir()
        nm_uf = pdir / "local/flow/node_modules/user-pkg/index.js"
        nm_uf.parent.mkdir(parents=True)
        nm_uf.write_text("keep\n", encoding="utf-8")
        self.assertNotEqual(run_cmd([str(JSTACK), "uninstall", "--harness", "cursor", "--plugins", "flow"], env=self.env).returncode, 0)
        shutil.rmtree(pdir / "local/flow/node_modules")

        # Symlinked parent directory (local -> external) is refused on install/uninstall.
        sym_pdir = self.iso.base / "sym-cursor-plugins"
        real_ext_local = self.iso.base / "real-ext-local"
        real_ext_local.mkdir()
        sym_pdir.mkdir()
        (sym_pdir / "local").symlink_to(real_ext_local)
        self.assertNotEqual(run_cmd([str(JSTACK), "install", "--harness", "cursor"], env={**self.env, "CURSOR_PLUGINS_DIR": str(sym_pdir)}).returncode, 0)
        self.assertEqual(list(real_ext_local.iterdir()), [])

        # Restore flow -> partial uninstall removes only flow; upgrade works cleanly.
        shutil.copy2(REPO / "plugins/flow/skills/route/SKILL.md", route_f)
        u_flow = run_cmd([str(JSTACK), "uninstall", "--harness", "cursor", "--plugins", "flow"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(u_flow.returncode, 0, u_flow.stderr)
        self.assertFalse((pdir / "local/flow").exists())
        self.assertTrue((pdir / "local/spec").is_dir())
        self.assertTrue((pdir / "local/pstack").is_dir())
        self.assertTrue((user_plug / "note.txt").is_file())

        # Clean upgrade of flow using a copied release tree with bumped version.
        rel2 = self.iso.base / "rel2"
        _copy_release_tree(rel2)
        self.assertEqual(run_cmd([str(JSTACK), "install", "--harness", "cursor", "--plugins", "flow"], env=self.env).returncode, 0)
        _bump_flow_version(rel2, "9.9.9+jstack.abcdef1")
        up = run_cmd([str(rel2 / "jstack"), "install", "--harness", "cursor", "--plugins", "flow"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(up.returncode, 0, up.stderr)
        self.assertTrue((pdir / "local/flow/skills/route/UPGRADE.md").is_file())
        self.assertEqual(json.loads((pdir / "local/flow/.cursor-plugin/plugin.json").read_text())["version"], "9.9.9+jstack.abcdef1")
        self._assert_biz_clean()

    def test_pi_per_plugin_install_preserves_settings_mode_and_refuses_modified_agent(self) -> None:
        self.iso.write_shim("pi", _fake_pi_shim())
        agent_dir = self.iso.home / ".pi/agent"
        agent_dir.mkdir(parents=True, exist_ok=True)
        settings_p = agent_dir / "settings.json"
        settings_p.write_text('{"theme":"solarized","packages":["npm:some-other-pkg"]}\n', encoding="utf-8")
        settings_p.chmod(0o600)

        # Default installs ONLY flow, never creates pstack agents or touches unrelated settings.
        r1 = run_cmd([str(JSTACK), "install", "--harness", "pi"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertTrue((agent_dir / "jstack/flow/package.json").is_file())
        self.assertFalse((agent_dir / "jstack/pstack").exists())
        self.assertFalse((agent_dir / "agents/poteto-agent.md").exists())
        cfg = json.loads(settings_p.read_text(encoding="utf-8"))
        self.assertEqual(cfg["theme"], "solarized")
        self.assertIn("npm:some-other-pkg", cfg["packages"])
        self.assertEqual(stat.S_IMODE(settings_p.stat().st_mode), 0o600)

        # Idempotent reinstall is a no-op.
        r2 = run_cmd([str(JSTACK), "install", "--harness", "pi"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("无变化", r2.stdout)

        # Installing pstack adds rendered agents; user modifying agent blocks uninstall.
        r3 = run_cmd([str(JSTACK), "install", "--harness", "pi", "--plugins", "pstack"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        pa = agent_dir / "agents/poteto-agent.md"
        orig_pa = pa.read_text(encoding="utf-8")
        self.assertIn("run_in_background: true", orig_pa)
        pa.write_text(orig_pa + "\n# user tweak\n", encoding="utf-8")
        bad_u = run_cmd([str(JSTACK), "uninstall", "--harness", "pi", "--plugins", "pstack"], env=self.env)
        self.assertNotEqual(bad_u.returncode, 0)
        self.assertTrue((agent_dir / "jstack/pstack").is_dir())
        pa.write_text(orig_pa, encoding="utf-8")

        u = run_cmd([str(JSTACK), "uninstall", "--harness", "pi", "--plugins", "flow,pstack"], env=self.env)
        self.assertEqual(u.returncode, 0, u.stderr)
        cfg_after = json.loads(settings_p.read_text(encoding="utf-8"))
        self.assertEqual(cfg_after["packages"], ["npm:some-other-pkg"])
        self.assertFalse((agent_dir / "jstack").exists())
        self.assertFalse(pa.exists())
        self._assert_biz_clean()

    def test_claude_omp_codex_lifecycle_upgrade_and_conflicts(self) -> None:
        self.iso.write_shim("claude", _fake_claude_shim(REPO))
        self.iso.write_shim("omp", _fake_omp_shim(REPO))
        self.iso.write_shim("codex", _fake_codex_shim(REPO))

        # Verify all three: default flow -> idempotent -> add spec -> partial uninstall flow -> spec remains -> upgrade.
        rel2 = self.iso.base / "rel2"
        _copy_release_tree(rel2)
        _bump_flow_version(rel2, "9.9.9+jstack.abcdef1")

        for harness in ("claude-code", "omp", "codex"):
            r1 = run_cmd([str(JSTACK), "install", "--harness", harness], cwd=self.biz_repo, env=self.env)
            self.assertEqual(r1.returncode, 0, f"{harness}: {r1.stderr}")
            r2 = run_cmd([str(JSTACK), "install", "--harness", harness], cwd=self.biz_repo, env=self.env)
            self.assertEqual(r2.returncode, 0, f"{harness}: {r2.stderr}")
            self.assertIn("无变化", r2.stdout, harness)
            doc = run_cmd([str(JSTACK), "doctor", "--harness", harness, "--json"], env=self.env)
            self.assertEqual(doc.returncode, 0, f"{harness}: {doc.stdout}{doc.stderr}")
            djson = json.loads(doc.stdout)
            self.assertEqual(djson["plugins"]["flow"]["state"], "discovered")
            self.assertEqual(djson["plugins"]["spec"]["state"], "not_installed")
            self.assertEqual(djson["plugins"]["flow"]["runtime_verification"], "unverified")

            r_up = run_cmd([str(rel2 / "jstack"), "install", "--harness", harness, "--plugins", "flow"], cwd=self.biz_repo, env=self.env)
            self.assertEqual(r_up.returncode, 0, f"{harness}: {r_up.stderr}")
            r_sp = run_cmd([str(rel2 / "jstack"), "install", "--harness", harness, "--plugins", "spec"], cwd=self.biz_repo, env=self.env)
            self.assertEqual(r_sp.returncode, 0, f"{harness}: {r_sp.stderr}")
            u_fl = run_cmd([str(rel2 / "jstack"), "uninstall", "--harness", harness, "--plugins", "flow"], cwd=self.biz_repo, env=self.env)
            self.assertEqual(u_fl.returncode, 0, f"{harness}: {u_fl.stderr}")
            doc2 = json.loads(run_cmd([str(JSTACK), "doctor", "--harness", harness, "--json"], env=self.env).stdout)
            self.assertEqual(doc2["plugins"]["flow"]["state"], "not_installed")
            self.assertEqual(doc2["plugins"]["spec"]["state"], "discovered")
            self._assert_biz_clean()

            # Switching marketplace source when unlisted spec is installed refuses on claude-code/codex instead of dropping spec.
            if harness in ("claude-code", "codex"):
                r_ref = run_cmd([str(JSTACK), "install", "--harness", harness, "--plugins", "flow"], cwd=self.biz_repo, env=self.env)
                self.assertNotEqual(r_ref.returncode, 0, harness)
                self.assertIn("连带移除", r_ref.stderr)
                doc3 = json.loads(run_cmd([str(JSTACK), "doctor", "--harness", harness, "--json"], env=self.env).stdout)
                self.assertEqual(doc3["plugins"]["spec"]["state"], "discovered")

        # Claude conflict with foreign mattpocock-skills@other blocks install without modifying state.
        inst_p = self.iso.home / ".claude/plugins/installed_plugins.json"
        inst = json.loads(inst_p.read_text(encoding="utf-8"))
        inst["plugins"]["mattpocock-skills@other"] = [{"scope": "user", "installPath": str(self.iso.base / "missing"), "version": "1.0.0"}]
        inst_p.write_text(json.dumps(inst, indent=2) + "\n", encoding="utf-8")
        conf = run_cmd([str(JSTACK), "install", "--harness", "claude-code", "--plugins", "spec"], env=self.env)
        self.assertNotEqual(conf.returncode, 0)
        self.assertIn("冲突", conf.stderr)

        # Non-user (project) @jstack plugin blocks marketplace switch when installing from another release tree.
        del inst["plugins"]["mattpocock-skills@other"]
        inst["plugins"]["pstack@jstack"] = [{"scope": "project", "installPath": str(self.iso.base / "missing-proj"), "version": "0.15.51"}]
        inst_p.write_text(json.dumps(inst, indent=2) + "\n", encoding="utf-8")
        proj_ref = run_cmd([str(JSTACK), "install", "--harness", "claude-code", "--plugins", "flow"], env=self.env)
        self.assertNotEqual(proj_ref.returncode, 0)
        self.assertIn("pstack@jstack (project)", proj_ref.stderr)

        # Disabled identical plugin re-enables without touching marketplace (even from another checkout).
        spec_ver = json.loads((REPO / "plugins/spec/.claude-plugin/plugin.json").read_text())["version"]
        (rel2 / "plugins/spec").chmod(0o755)
        st_p = self.iso.home / ".claude/settings.json"
        st_p.write_text(json.dumps({"enabledPlugins": {"spec@jstack": False}}), encoding="utf-8")
        reen = run_cmd([str(JSTACK), "install", "--harness", "claude-code", "--plugins", "spec"], env=self.env)
        self.assertEqual(reen.returncode, 0, reen.stderr)
        self.assertTrue(json.loads(st_p.read_text())["enabledPlugins"]["spec@jstack"])

        # Corrupt installed_plugins.json / failing codex CLI must NOT silently report "not installed" exit 0.
        inst_p.write_text("{corrupt", encoding="utf-8")
        self.assertNotEqual(run_cmd([str(JSTACK), "uninstall", "--harness", "claude-code", "--plugins", "spec"], env=self.env).returncode, 0)
        self.iso.write_shim("codex", "#!/bin/sh\nexit 1\n")
        self.assertNotEqual(run_cmd([str(JSTACK), "uninstall", "--harness", "codex", "--plugins", "spec"], env=self.env).returncode, 0)

        # OMP marketplace path containing spaces must NOT trigger spurious remove+add.
        sp_rel = self.iso.base / "rel with spaces"
        _copy_release_tree(sp_rel)
        omp_calls = self.iso.base / "omp-calls.log"
        self.iso.write_shim("omp", f"""#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path
pdir = Path(os.environ["OMP_PLUGINS_DIR"])
mp_p, inst_p = pdir / "marketplaces.json", pdir / "installed.json"
args = sys.argv[1:]
with open({str(omp_calls)!r}, "a") as fh: fh.write(" ".join(args) + "\\n")
load = lambda p, d: json.loads(p.read_text()) if p.is_file() else d
save = lambda p, o: (p.parent.mkdir(parents=True, exist_ok=True), p.write_text(json.dumps(o)))
if args[:3] == ["plugin", "marketplace", "list"]:
    for m in load(mp_p, []): print(f"  {{m['name']}}  {{m['source']}}")
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    save(mp_p, [{{"name": "jstack", "source": args[3]}}]); sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    save(mp_p, []); sys.exit(0)
if args[:2] == ["plugin", "list"]:
    print(json.dumps({{"npm": [], "marketplace": load(inst_p, [])}})); sys.exit(0)
if args[:2] == ["plugin", "install"]:
    pid = args[2]; name = pid.split("@", 1)[0]
    src = Path(load(mp_p, [])[0]["source"]) / "plugins" / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = pdir / "cache/plugins" / f"jstack___{{name}}___{{ver}}"
    if dst.exists(): shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(src, dst)
    inst = [x for x in load(inst_p, []) if x["id"] != pid]
    inst.append({{"id": pid, "scope": "user", "entries": [{{"scope": "user", "installPath": str(dst), "version": ver}}]}})
    save(inst_p, inst); sys.exit(0)
if args[:2] == ["plugin", "uninstall"]:
    pid = args[2]
    save(inst_p, [x for x in load(inst_p, []) if x["id"] != pid]); sys.exit(0)
sys.exit(2)
""")
        sp_env = {**self.env, "OMP_PLUGINS_DIR": str(self.iso.base / "omp-sp")}
        self.assertEqual(run_cmd([str(sp_rel / "jstack"), "install", "--harness", "omp", "--plugins", "flow"], env=sp_env).returncode, 0)
        _bump_flow_version(sp_rel, "8.8.8+jstack.1234567")
        omp_calls.write_text("")
        self.assertEqual(run_cmd([str(sp_rel / "jstack"), "install", "--harness", "omp", "--plugins", "flow"], env=sp_env).returncode, 0)
        self.assertNotIn("marketplace remove", omp_calls.read_text())

    def test_unsupported_harness_and_removed_v4_flags_and_commands(self) -> None:
        op = run_cmd([str(JSTACK), "install", "--harness", "opencode"], cwd=self.biz_repo, env=self.env)
        self.assertEqual(op.returncode, 1)
        self.assertIn("opencode 不支持", op.stderr)
        self._assert_biz_clean()

        for bad_args in (
            ["install", "--scope", "project", "--repo", str(self.biz_repo)],
            ["install", "--harness", "cursor", "--local-only"],
            ["install", "--harness", "cursor", "--entry-mode", "minimal"],
            ["install", "--harness", "cursor", "--vendor-mode", "cas"],
            ["uninstall", "--harness", "cursor"],
            ["refresh"],
            ["hydrate"],
            ["migrate-cas"],
            ["verify"],
            ["pre-push"],
            ["install-pi"],
            ["install-cursor"],
        ):
            res = run_cmd([str(JSTACK), *bad_args], cwd=self.biz_repo, env=self.env)
            self.assertEqual(res.returncode, 2, f"{bad_args}: rc={res.returncode} err={res.stderr}")
        self._assert_biz_clean()


if __name__ == "__main__":
    unittest.main()
