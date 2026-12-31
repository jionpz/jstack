"""Tests for JStack v7 personal installer, updater, rollback, OpenCode 2, generic portability, and ownership safety."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

from _harness import IsolatedEnv, JSTACK, REPO, disable_git_auto_gc, get_shared_mini_jstack, init_git_repo, make_mini_workspace, run_cmd


def _fake_claude_shim() -> str:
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
    print(json.dumps(load(mp_p, [])))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    src = args[3]
    mps = [m for m in load(mp_p, []) if m.get("name") != "jstack"]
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
    src_root = Path(mps[0]["path"])
    src = src_root / name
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
    if os.environ.get("CLAUDE_NOOP_UNINSTALL") != "1":
        inst = load(inst_p, {{"version": 2, "plugins": {{}}}})
        items = inst.get("plugins", {{}}).pop(pid, [])
        for it in items:
            ip = Path(it.get("installPath", ""))
            if ip.is_dir():
                (ip / ".orphaned_at").write_text("1798196409921\\n")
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


def _fake_omp_shim() -> str:
    return f"""#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path

pdir = Path(os.environ["OMP_PLUGINS_DIR"])
mp_p = pdir.parent / "marketplaces.json"
mp_cache_dir = pdir / "cache/marketplaces/jstack"
inst_p = pdir / "installed_plugins.json"
lock_p = pdir / "omp-plugins.lock.json"
nm_dir = pdir / "node_modules"
args = sys.argv[1:]

def load(p, default):
    return json.loads(p.read_text()) if p.is_file() else default

def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\\n")

if args[:3] == ["plugin", "marketplace", "list"]:
    mps = load(mp_p, {{"version": 1, "marketplaces": []}}).get("marketplaces", [])
    for m in mps:
        print(f"  {{m['name']}}  {{m['sourceUri']}}")
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    mps = [m for m in load(mp_p, {{"version": 1, "marketplaces": []}}).get("marketplaces", []) if m["name"] != "jstack"]
    mps.append({{"name": "jstack", "sourceType": "local", "sourceUri": args[3]}})
    save(mp_p, {{"version": 1, "marketplaces": mps}})
    mp_cache_dir.mkdir(parents=True, exist_ok=True)
    (mp_cache_dir / "marketplace.json").write_text('{{"name":"jstack"}}\\n')
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    mps = [m for m in load(mp_p, {{"version": 1, "marketplaces": []}}).get("marketplaces", []) if m["name"] != args[3]]
    save(mp_p, {{"version": 1, "marketplaces": mps}})
    if args[3] == "jstack" and mp_cache_dir.is_dir():
        shutil.rmtree(mp_cache_dir)
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "update"]:
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    print(json.dumps({{"npm": [], "marketplace": load(inst_p, [])}}))
    sys.exit(0)
if args[:2] == ["plugin", "install"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    mps = load(mp_p, {{"version": 1, "marketplaces": []}}).get("marketplaces", [])
    src_root = Path(mps[0]["sourceUri"])
    src = src_root / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = pdir / "cache/plugins" / f"jstack___{{name}}___{{ver}}"
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    nm_dir.mkdir(parents=True, exist_ok=True)
    lnk = nm_dir / name
    if lnk.exists() or lnk.is_symlink():
        lnk.unlink()
    lnk.symlink_to(dst)
    lock = load(lock_p, {{"plugins": {{}}, "settings": {{}}}})
    lock.setdefault("plugins", {{}})[name] = {{"version": ver, "enabledFeatures": None, "enabled": True}}
    save(lock_p, lock)
    inst = [x for x in load(inst_p, []) if x["id"] != pid]
    inst.append({{"id": pid, "scope": "user", "entries": [{{"scope": "user", "installPath": str(dst), "version": ver}}]}})
    save(inst_p, inst)
    sys.exit(0)
if args[:2] in (["plugin", "enable"], ["plugin", "disable"]):
    name = args[2].split("@", 1)[0]
    lock = load(lock_p, {{"plugins": {{}}, "settings": {{}}}})
    lock.setdefault("plugins", {{}}).setdefault(name, {{}})["enabled"] = (args[1] == "enable")
    save(lock_p, lock)
    sys.exit(0)
if args[:2] == ["plugin", "uninstall"]:
    if os.environ.get("OMP_NOOP_UNINSTALL") == "1":
        sys.exit(0)
    pid = args[2]
    name = pid.split("@", 1)[0]
    keep = []
    for x in load(inst_p, []):
        if x["id"] == pid:
            for e in x.get("entries", []):
                ip = Path(e["installPath"])
                if ip.is_dir():
                    shutil.rmtree(ip)
        else:
            keep.append(x)
    save(inst_p, keep)
    lnk = nm_dir / name
    if lnk.exists() or lnk.is_symlink():
        lnk.unlink()
    lock = load(lock_p, {{"plugins": {{}}, "settings": {{}}}})
    lock.get("plugins", {{}}).pop(name, None)
    save(lock_p, lock)
    sys.exit(0)
sys.exit(2)
"""


def _fake_codex_shim() -> str:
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

if args == ["--version"]:
    print("codex 0.1.0")
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "list"]:
    mp = load(mp_p, None)
    if mp and not (Path(mp["source"]) / ".claude-plugin/marketplace.json").is_file():
        print(f"marketplace root does not contain a supported manifest: {{mp['source']}}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{"marketplaces": [{{"name": "jstack", "root": mp["source"], "marketplaceSource": {{"sourceType": "local", "source": mp["source"]}}}}] if mp else []}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    existing_mp = load(mp_p, None)
    if existing_mp and (Path(existing_mp["source"]) / ".claude-plugin/marketplace.json").is_file():
        if Path(existing_mp["source"]).resolve() != Path(args[3]).resolve():
            print("Error: marketplace 'jstack' is already added from a different source; remove it before adding this source", file=sys.stderr)
            sys.exit(1)
    save(mp_p, {{"source": args[3]}})
    print(json.dumps({{"marketplaceName": "jstack"}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    if mp_p.is_file():
        mp_p.unlink()
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    if "--marketplace" not in args:
        print("unscoped codex plugin list forbidden (#241)", file=sys.stderr)
        sys.exit(2)
    mp = load(mp_p, None)
    if mp and not (Path(mp["source"]) / ".claude-plugin/marketplace.json").is_file():
        print(f"marketplace root does not contain a supported manifest: {{mp['source']}}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{"installed": load(inst_p, [])}}))
    sys.exit(0)
if args[:2] == ["plugin", "add"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    src_root = Path(load(mp_p, {{}})["source"])
    src = src_root / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = home / "plugins/cache/jstack" / name / ver
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    inst = [x for x in load(inst_p, []) if x["pluginId"] != pid]
    inst.append({{"pluginId": pid, "installed": True, "enabled": True}})
    save(inst_p, inst)
    print(json.dumps({{"ok": True}}))
    sys.exit(0)
if args[:2] == ["plugin", "remove"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    cbase = home / "plugins/cache/jstack" / name
    if cbase.is_dir():
        shutil.rmtree(cbase)
    save(inst_p, [x for x in load(inst_p, []) if x["pluginId"] != pid])
    print(json.dumps({{"ok": True}}))
    sys.exit(0)
sys.exit(2)
"""


def _fake_opencode_shim(version: str = "2.6.7") -> str:
    return f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
if args in (["--version"], ["-v"]):
    print("{version}")
    sys.exit(0)
if args[:2] == ["debug", "paths"]:
    cfg = os.environ.get("OPENCODE_CONFIG_DIR") or (os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")) + "/opencode")
    print(f"config     {{cfg}}")
    sys.exit(0)
sys.exit(0)
"""


class PersonalInstallV6Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-inst6-")
        self.addCleanup(self.iso.cleanup)
        self.iso.write_shim("claude", _fake_claude_shim())
        self.iso.write_shim("pi", _fake_pi_shim())
        self.iso.write_shim("omp", _fake_omp_shim())
        self.iso.write_shim("codex", _fake_codex_shim())
        self.iso.write_shim("opencode", _fake_opencode_shim("2.6.7"))
        self.env = self.iso.env()

    def _clone_release(self, origin: Path, dest: Path, *options: str) -> None:
        # Use Git's transport instead of copying loose objects while a commit may be repacking them.
        result = run_cmd(["git", "clone", "-q", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *options, origin.as_uri(), str(dest)])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((dest / "jstack").is_file(), f"missing jstack in {dest}: {result.stderr}")
        disable_git_auto_gc(dest)

    def _assert_zero_upstream_diff(self, pstack_dir: Path, matt_dir: Path) -> None:
        for sub in ("skills", "docs"):
            up_base = REPO / "upstream/pstack" / sub
            inst_base = pstack_dir / sub
            up_files = {p.relative_to(up_base).as_posix(): p.read_bytes() for p in up_base.rglob("*") if p.is_file() and p.name != ".DS_Store"}
            inst_files = {p.relative_to(inst_base).as_posix(): p.read_bytes() for p in inst_base.rglob("*") if p.is_file() and p.name != ".DS_Store"}
            self.assertEqual(up_files, inst_files, f"pstack/{sub} differs from upstream")
        up_m = REPO / "upstream/matt/skills"
        inst_m = matt_dir / "skills"
        self.assertEqual(
            {p.relative_to(up_m).as_posix(): p.read_bytes() for p in up_m.rglob("*") if p.is_file() and p.name != ".DS_Store"},
            {p.relative_to(inst_m).as_posix(): p.read_bytes() for p in inst_m.rglob("*") if p.is_file() and p.name != ".DS_Store"},
            "matt/skills differs from upstream",
        )

    def test_all_seven_harnesses_lifecycle_config_update_and_zero_diff(self) -> None:
        biz_repo = self.iso.base / "biz-repo"
        init_git_repo(biz_repo)
        export_dir = self.iso.base / "generic-export"
        cfg_path = Path(self.env["JSTACK_CONFIG"])
        self.assertFalse(cfg_path.exists())

        cases = [
            ("claude-code", []),
            ("codex", []),
            ("pi", []),
            ("omp", []),
            ("cursor", []),
            ("opencode", []),
            ("agents", []),
            ("generic", ["--dest", str(export_dir)]),
        ]
        here_before = {}
        for h, extra in cases:
            r1 = run_cmd([str(JSTACK), "install", "--harness", h, *extra], cwd=biz_repo, env=self.env)
            self.assertEqual(r1.returncode, 0, f"{h} install failed: {r1.stdout}{r1.stderr}")
            self.assertIn("`route` 索引", r1.stdout)
            self.assertNotIn("全局说明", r1.stdout)

            # Reinstall is idempotent (3 plugins report 无变化).
            r2 = run_cmd([str(JSTACK), "install", "--harness", h, *extra], cwd=biz_repo, env=self.env)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(r2.stdout.count("无变化"), 3, f"{h} reinstall not idempotent:\n{r2.stdout}")

            # Doctor passes and reports valid here.md paths; installed skills/docs match upstream byte-for-byte.
            d = run_cmd([str(JSTACK), "doctor", "--harness", h, "--json"], cwd=biz_repo, env=self.env)
            self.assertEqual(d.returncode, 0, d.stdout + d.stderr)
            rep = json.loads(d.stdout)
            self.assertTrue(rep["ok"] and rep["here"]["ok"], rep)
            here_path = Path(rep["here"]["path"])
            here_text = here_path.read_text(encoding="utf-8")
            here_before[here_path] = here_text
            self.assertEqual(here_text.splitlines(), [
                f"- 宿主：{h}",
                f"- 对照表：harness/{h}.md",
                "- `<pstack>`：" + rep["here"]["entries"]["pstack"]["raw"],
                "- `<matt>`：" + rep["here"]["entries"]["matt"]["raw"],
            ])
            self._assert_zero_upstream_diff(
                Path(rep["here"]["entries"]["pstack"]["path"]),
                Path(rep["here"]["entries"]["matt"]["path"]),
            )

        # OpenCode 2 layout checks: route in skills/route, pstack & matt in jstack/, agents in agents/ with mode: subagent and no model.
        oc_cfg = Path(self.env["OPENCODE_CONFIG_DIR"])
        self.assertTrue((oc_cfg / "skills/route/SKILL.md").is_file())
        self.assertFalse((oc_cfg / "skills/pstack").exists())
        self.assertFalse((oc_cfg / "skills/matt").exists())
        self.assertTrue((oc_cfg / "jstack/pstack/skills/poteto-mode/SKILL.md").is_file())
        self.assertTrue((oc_cfg / "jstack/matt/skills/productivity/grilling/SKILL.md").is_file())
        for aname in ("poteto-agent", "comment-sicko"):
            atxt = (oc_cfg / f"agents/{aname}.md").read_text(encoding="utf-8")
            self.assertIn("\nmode: subagent\n", atxt)
            self.assertNotIn("\nmodel:", atxt)

        # Agents layout checks: skills symlinked flat under ~/.agents/skills/<name>, backing store in ~/.agents/jstack/.
        ag_home = Path(self.env["AGENTS_HOME"])
        self.assertTrue((ag_home / "jstack/route/here.md").is_file())
        ag_route_txt = (ag_home / "jstack/route/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("<pstack>", ag_route_txt)
        self.assertNotIn("<matt>", ag_route_txt)
        self.assertIn(f"`{(ag_home / 'jstack/pstack/skills/why/SKILL.md').resolve(strict=False).as_posix()}`", ag_route_txt)
        self.assertIn(f"`{(ag_home / 'jstack/matt/skills/engineering/code-review/SKILL.md').resolve(strict=False).as_posix()}`", ag_route_txt)
        ag_poteto_fm = (ag_home / "jstack/pstack/agents/poteto-agent.md").read_text(encoding="utf-8").split("---", 2)[1]
        self.assertNotIn("\nmodel:", "\n" + ag_poteto_fm)
        self.assertNotIn("\nis_background:", "\n" + ag_poteto_fm)
        self.assertNotIn("\nbackground:", "\n" + ag_poteto_fm)
        cur_poteto_fm = (self.iso.home / ".cursor/plugins/local/pstack/agents/poteto-agent.md").read_text(encoding="utf-8").split("---", 2)[1]
        self.assertIn("model: claude-opus-5-5-xhigh-fast", cur_poteto_fm)
        cur_route_txt = (self.iso.home / ".cursor/plugins/local/jstack/skills/route/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("<pstack>", cur_route_txt)
        self.assertIn(f"`{(self.iso.home / '.cursor/plugins/local/pstack/skills/why/SKILL.md').resolve(strict=False).as_posix()}`", cur_route_txt)
        self.assertTrue((ag_home / "skills/route").is_symlink())
        self.assertTrue((ag_home / "skills/poteto-mode").is_symlink())
        self.assertTrue((ag_home / "skills/grilling").is_symlink())
        expected_links = {"route"} | {
            skill.parent.name
            for source in ("pstack", "matt")
            for skill in (REPO / "upstream" / source / "skills").rglob("SKILL.md")
        }
        actual_links = {p.name for p in (ag_home / "skills").iterdir() if p.is_symlink() and (p / "SKILL.md").is_file()}
        self.assertEqual(actual_links, expected_links)

        # Generic self-contained portability: copy <dest>/route to a brand-new folder (even with spaces & '#') and verify relative Markdown links + doctor.
        relocated = self.iso.base / "moved #generic dir"
        relocated.mkdir()
        shutil.copytree(export_dir / "route", relocated / "route")
        gen_here = (relocated / "route/here.md").read_text(encoding="utf-8")
        self.assertIn("- `<pstack>`：upstream/pstack\n", gen_here)
        self.assertIn("- `<matt>`：upstream/matt\n", gen_here)
        gen_route_txt = (relocated / "route/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("<pstack>", gen_route_txt)
        self.assertNotIn("<matt>", gen_route_txt)
        import re as _re
        gen_links = _re.findall(r"\[[\w-]+\]\((upstream/(?:pstack|matt)/skills/[^)\s]+/SKILL\.md)\)", gen_route_txt)
        self.assertEqual(len(gen_links), 29)
        for rel_lnk in gen_links:
            self.assertTrue(((relocated / "route") / rel_lnk).is_file(), rel_lnk)
        d_moved = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(relocated), "--json"], env=self.env)
        self.assertEqual(d_moved.returncode, 0, d_moved.stdout + d_moved.stderr)
        self.assertTrue(json.loads(d_moved.stdout)["here"]["ok"])

        # Business repo untouched.
        self.assertEqual(run_cmd(["git", "status", "--porcelain"], cwd=biz_repo).stdout.strip(), "")

        # Settings from older releases are preserved on disk but never become instructions.
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(set(cfg), {"harnesses"})
        for h, _ in cases:
            if h != "generic":
                self.assertEqual(cfg["harnesses"][h], {})
        cfg["harnesses"]["claude-code"] = {"deep": "opus xhigh", "main": "sonnet high", "other": "gemini-4-neon-xhigh"}
        cfg["harnesses"]["cursor"] = {"main": "claude-opus-5-5-high-fast"}
        cfg["matt"] = {"tracker": "gitlab", "domain_docs": "multi"}
        cfg["self_merge"] = ["acme/web-ui"]
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

        cc_doc_before = json.loads(run_cmd([str(JSTACK), "doctor", "--harness", "claude-code", "--json"], env=self.env).stdout)
        cc_pstack_skill = Path(cc_doc_before["here"]["entries"]["pstack"]["path"]) / "skills/poteto-mode/SKILL.md"
        mtime_before = cc_pstack_skill.stat().st_mtime_ns

        up = run_cmd([str(JSTACK), "update"], cwd=biz_repo, env=self.env)
        self.assertEqual(up.returncode, 0, up.stdout + up.stderr)
        self.assertIn("Claude Code pstack 已是当前版本", up.stdout)
        self.assertIn("Claude Code matt 已是当前版本", up.stdout)
        self.assertEqual(cc_pstack_skill.stat().st_mtime_ns, mtime_before)

        self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8")), cfg)
        for path, old_text in here_before.items():
            self.assertEqual(path.read_text(encoding="utf-8"), old_text)
        self.assertFalse((self.iso.home / ".claude/rules/pstack-models.md").exists())
        self.assertFalse((self.iso.home / ".cursor/rules/pstack-models.mdc").exists())

        # Global doctor across all 8 registered harnesses passes.
        all_doc = run_cmd([str(JSTACK), "doctor", "--json"], env=self.env)
        self.assertEqual(all_doc.returncode, 0, all_doc.stdout + all_doc.stderr)
        self.assertEqual(set(json.loads(all_doc.stdout)["harnesses"].keys()), {"claude-code", "codex", "pi", "omp", "cursor", "opencode", "agents", "generic"})

        # Uninstall all 7 cleanly and verify post-uninstall doctor reports not_installed (ok=True).
        for h, extra in cases:
            u = run_cmd([str(JSTACK), "uninstall", "--harness", h], env=self.env)
            self.assertEqual(u.returncode, 0, f"{h} uninstall failed: {u.stdout}{u.stderr}")
            d_after = run_cmd([str(JSTACK), "doctor", "--harness", h, *extra, "--json"], env=self.env)
            self.assertEqual(d_after.returncode, 0, f"{h} post-uninstall doctor failed: {d_after.stdout}{d_after.stderr}")
            self.assertEqual(json.loads(d_after.stdout)["status"], "not_installed")
        self.assertFalse((self.iso.home / ".claude/rules/pstack-models.md").exists())
        self.assertFalse((self.iso.home / ".cursor/rules/pstack-models.mdc").exists())

    def test_opencode_v1_rejected_without_writing_any_files(self) -> None:
        self.iso.write_shim("opencode", _fake_opencode_shim("1.4.9"))
        cfg_path = Path(self.env["JSTACK_CONFIG"])
        oc_dir = Path(self.env["OPENCODE_CONFIG_DIR"])
        res = run_cmd([str(JSTACK), "install", "--harness", "opencode"], env=self.env)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("OpenCode 2", res.stderr)
        self.assertFalse(cfg_path.exists())
        self.assertFalse(oc_dir.exists())

    def test_single_harness_in_config_update_leaves_all_other_harnesses_untouched(self) -> None:
        cfg_path = Path(self.env["JSTACK_CONFIG"])
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps({
            "harnesses": {"cursor": {"main": "sonnet high"}},
            "matt": {"tracker": "github", "domain_docs": "single"},
            "self_merge": [],
        }, indent=2) + "\n", encoding="utf-8")

        mini_jstack = get_shared_mini_jstack()
        res = run_cmd([str(mini_jstack), "update"], env=self.env)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue((self.iso.home / ".cursor/plugins/local/jstack/skills/route/here.md").is_file())
        for untouched in (
            self.iso.home / ".claude",
            self.iso.home / ".codex",
            self.iso.home / ".pi",
            self.iso.home / ".omp",
            Path(self.env["OPENCODE_CONFIG_DIR"]),
            Path(self.env["AGENTS_HOME"]),
        ):
            self.assertFalse(untouched.exists(), f"unexpected write to unlisted harness dir: {untouched}")

    def test_update_version_rollback_and_return_to_latest_main(self) -> None:
        # Build a standalone mini git repo of jstack with an origin remote and two tagged versions.
        origin = self.iso.base / "jstack-origin"
        make_mini_workspace(origin, include_scripts=True, include_dist=False)
        (origin / ".gitignore").write_text("dist/\n", encoding="utf-8")

        run_cmd(["git", "init", "-qb", "main"], cwd=origin)
        disable_git_auto_gc(origin)
        run_cmd(["git", "config", "user.name", "Rel"], cwd=origin)
        run_cmd(["git", "config", "user.email", "rel@example.com"], cwd=origin)
        # Seed a pre-v6 tag `v5.0.2` (without `jstack.json`) before committing v6 files.
        (origin / "LEGACY_V5.txt").write_text("v5.0.2\n", encoding="utf-8")
        run_cmd(["git", "add", "LEGACY_V5.txt"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "release v5.0.2"], cwd=origin)
        run_cmd(["git", "tag", "v5.0.2"], cwd=origin)
        (origin / "LEGACY_V5.txt").unlink()
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "release v6.0.0-a"], cwd=origin)
        run_cmd(["git", "tag", "v6.0.0-a"], cwd=origin)

        clone = self.iso.base / "jstack-clone"
        self._clone_release(origin, clone)
        live_env = {**self.env, "JSTACK_NO_PULL": "0"}

        # Install cursor, opencode, and pi at v6.0.0-a and snapshot installed trees (including shared agents/ dirs).
        for h_init in ("cursor", "opencode", "pi"):
            r_inst = run_cmd([str(clone / "jstack"), "install", "--harness", h_init], env=live_env)
            self.assertEqual(r_inst.returncode, 0, r_inst.stdout + r_inst.stderr)
        cur_local = self.iso.home / ".cursor/plugins/local"
        oc_cfg = Path(self.env["OPENCODE_CONFIG_DIR"])
        pi_dir = self.iso.home / ".pi/agent"
        snap_a = {
            p.relative_to(cur_local).as_posix(): p.read_bytes()
            for p in sorted(cur_local.rglob("*"))
            if p.is_file()
        }
        snap_oc_a = {
            p.relative_to(oc_cfg).as_posix(): p.read_bytes()
            for p in sorted(oc_cfg.rglob("*"))
            if p.is_file() and ".receipts/" not in p.relative_to(oc_cfg).as_posix()
        }
        snap_pi_a = {
            p.relative_to(pi_dir).as_posix(): p.read_bytes()
            for p in sorted(pi_dir.rglob("*"))
            if p.is_file() and ".receipts/" not in p.relative_to(pi_dir).as_posix()
        }

        # Advance origin/main to v6.0.0-b with an updated note in route/SKILL.md AND a new upstream agent `extra-agent.md`.
        import sys as _sys
        _sys.path.insert(0, str(REPO / "scripts"))
        import jstack_core as _core
        route_md = origin / "skills/route/SKILL.md"
        route_md.write_text(route_md.read_text(encoding="utf-8") + "\n<!-- v6.0.0-b marker -->\n", encoding="utf-8")
        extra_ag = origin / "upstream/pstack/agents/extra-agent.md"
        extra_ag.write_text("---\nname: extra-agent\ndescription: extra\n---\nExtra body v1.\n", encoding="utf-8")
        ocfg = json.loads((origin / "jstack.json").read_text(encoding="utf-8"))
        ocfg["sources"]["pstack"]["tree"] = _core.tree_hash(origin / "upstream/pstack")
        (origin / "jstack.json").write_text(json.dumps(ocfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "release v6.0.0-b"], cwd=origin)
        run_cmd(["git", "tag", "v6.0.0-b"], cwd=origin)

        # `./jstack update` pulls v6.0.0-b, installs extra-agent.md in opencode & pi, and prints concrete rollback ref.
        up_latest = run_cmd([str(clone / "jstack"), "update"], env=live_env)
        self.assertEqual(up_latest.returncode, 0, up_latest.stdout + up_latest.stderr)
        self.assertIn("<!-- v6.0.0-b marker -->", (cur_local / "jstack/skills/route/SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue((oc_cfg / "agents/extra-agent.md").is_file())
        self.assertTrue((pi_dir / "agents/extra-agent.md").is_file())
        self.assertIn("退回命令：./jstack update v6.0.0-a", up_latest.stdout)

        # Tag-cloned checkout (`git clone -b v6.0.0-a`, no local `main` branch) also advances to latest `main` on `./jstack update`.
        tag_clone = self.iso.base / "jstack-tag-clone"
        self._clone_release(origin, tag_clone, "-b", "v6.0.0-a")
        up_tag = run_cmd([str(tag_clone / "jstack"), "update"], env=live_env)
        self.assertEqual(up_tag.returncode, 0, up_tag.stdout + up_tag.stderr)
        self.assertEqual(run_cmd(["git", "describe", "--tags"], cwd=tag_clone).stdout.strip(), "v6.0.0-b")

        # `./jstack update v6.0.0-a` rolls back byte-for-byte across cursor, opencode, AND pi (removing extra-agent.md!).
        rb = run_cmd([str(clone / "jstack"), "update", "v6.0.0-a"], env=live_env)
        self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
        self.assertFalse((oc_cfg / "agents/extra-agent.md").exists())
        self.assertFalse((pi_dir / "agents/extra-agent.md").exists())
        snap_rb = {p.relative_to(cur_local).as_posix(): p.read_bytes() for p in sorted(cur_local.rglob("*")) if p.is_file()}
        snap_oc_rb = {p.relative_to(oc_cfg).as_posix(): p.read_bytes() for p in sorted(oc_cfg.rglob("*")) if p.is_file() and ".receipts/" not in p.relative_to(oc_cfg).as_posix()}
        snap_pi_rb = {p.relative_to(pi_dir).as_posix(): p.read_bytes() for p in sorted(pi_dir.rglob("*")) if p.is_file() and ".receipts/" not in p.relative_to(pi_dir).as_posix()}
        self.assertEqual(snap_rb, snap_a)
        self.assertEqual(snap_oc_rb, snap_oc_a)
        self.assertEqual(snap_pi_rb, snap_pi_a)

        # Modify extra-agent.md on origin before returning to latest main -> `./jstack update` succeeds without ownership lockout!
        extra_ag.write_text("---\nname: extra-agent\ndescription: extra\n---\nExtra body v2.\n", encoding="utf-8")
        ocfg = json.loads((origin / "jstack.json").read_text(encoding="utf-8"))
        ocfg["sources"]["pstack"]["tree"] = _core.tree_hash(origin / "upstream/pstack")
        (origin / "jstack.json").write_text(json.dumps(ocfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "update extra-agent v2"], cwd=origin)

        back = run_cmd([str(clone / "jstack"), "update"], env=live_env)
        self.assertEqual(back.returncode, 0, back.stdout + back.stderr)
        self.assertIn("<!-- v6.0.0-b marker -->", (cur_local / "jstack/skills/route/SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("Extra body v2.", (oc_cfg / "agents/extra-agent.md").read_text(encoding="utf-8"))
        self.assertIn("Extra body v2.", (pi_dir / "agents/extra-agent.md").read_text(encoding="utf-8"))

        # Bumping JSTACK_VERSION alone invalidates .build-stamp so `./jstack update` upgrades manifests cleanly.
        import re as _re
        core_py = origin / "scripts/jstack_core.py"
        core_py.write_text(_re.sub(r'JSTACK_VERSION = "[^"]+"', 'JSTACK_VERSION = "6.99.0"', core_py.read_text(encoding="utf-8")), encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "release v6.99.0"], cwd=origin)
        sha_v601 = run_cmd(["git", "rev-parse", "HEAD"], cwd=origin).stdout.strip()
        up_v601 = run_cmd([str(clone / "jstack"), "update"], env=live_env)
        self.assertEqual(up_v601.returncode, 0, up_v601.stdout + up_v601.stderr)
        cur_mf = json.loads((cur_local / "jstack/.cursor-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(cur_mf["version"], "6.99.0")

        # Attempting `./jstack update v5.0.2` (pre-v6 without jstack.json) is refused leaving repo and harnesses completely untouched.
        head_before_v5 = run_cmd(["git", "rev-parse", "HEAD"], cwd=clone).stdout.strip()
        snap_before_v5 = {p.relative_to(cur_local).as_posix(): p.read_bytes() for p in sorted(cur_local.rglob("*")) if p.is_file()}
        bad_v5 = run_cmd([str(clone / "jstack"), "update", "v5.0.2"], env=live_env)
        self.assertNotEqual(bad_v5.returncode, 0)
        self.assertIn("v6 之前", bad_v5.stderr)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=clone).stdout.strip(), head_before_v5)
        self.assertEqual(run_cmd(["git", "status", "--porcelain"], cwd=clone).stdout.strip(), "")
        snap_after_v5 = {p.relative_to(cur_local).as_posix(): p.read_bytes() for p in sorted(cur_local.rglob("*")) if p.is_file()}
        self.assertEqual(snap_after_v5, snap_before_v5)

        # Real shallow + single-branch clone (`file://`, `--depth 1 -b v6.0.0-a`) advances across multi-commit gap and rolls back by 40-char SHA cleanly.
        shallow_clone = self.iso.base / "jstack-shallow"
        self._clone_release(origin, shallow_clone, "--depth", "1", "--single-branch", "-b", "v6.0.0-a")
        self.assertEqual(run_cmd(["git", "rev-parse", "--is-shallow-repository"], cwd=shallow_clone).stdout.strip(), "true")

        up_sh1 = run_cmd([str(shallow_clone / "jstack"), "update"], env=live_env)
        self.assertEqual(up_sh1.returncode, 0, up_sh1.stdout + up_sh1.stderr)
        self.assertNotIn("fatal:", up_sh1.stderr)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=shallow_clone).stdout.strip(), sha_v601)

        # Advance origin by 2 more untagged commits so shallow fetch has a parent gap, then update & roll back to untagged 40-char sha_v601.
        for idx in (2, 3):
            route_md.write_text(route_md.read_text(encoding="utf-8") + f"<!-- hop {idx} -->\n", encoding="utf-8")
            run_cmd(["git", "add", "-A"], cwd=origin)
            run_cmd(["git", "commit", "-qm", f"untagged hop {idx}"], cwd=origin)
        up_sh2 = run_cmd([str(shallow_clone / "jstack"), "update"], env=live_env)
        self.assertEqual(up_sh2.returncode, 0, up_sh2.stdout + up_sh2.stderr)
        self.assertNotIn("fatal:", up_sh2.stderr)
        self.assertIn(f"退回命令：./jstack update {sha_v601}", up_sh2.stdout)

        rb_sh = run_cmd([str(shallow_clone / "jstack"), "update", sha_v601], env=live_env)
        self.assertEqual(rb_sh.returncode, 0, rb_sh.stdout + rb_sh.stderr)
        self.assertNotIn("fatal:", rb_sh.stderr)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=shallow_clone).stdout.strip(), sha_v601)

        # Return shallow_clone to main, add a local unpushed commit that diverges from origin/main, and ensure `update` never wipes it.
        run_cmd([str(shallow_clone / "jstack"), "update"], env=live_env)
        (shallow_clone / "LOCAL_NOTE.md").write_text("local unpushed work\n", encoding="utf-8")
        run_cmd(["git", "config", "user.name", "Dev"], cwd=shallow_clone)
        run_cmd(["git", "config", "user.email", "dev@example.com"], cwd=shallow_clone)
        run_cmd(["git", "add", "LOCAL_NOTE.md"], cwd=shallow_clone)
        run_cmd(["git", "commit", "-qm", "local unpushed commit"], cwd=shallow_clone)
        local_sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=shallow_clone).stdout.strip()
        route_md.write_text(route_md.read_text(encoding="utf-8") + "<!-- remote diverge -->\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "remote diverge"], cwd=origin)
        div_up = run_cmd([str(shallow_clone / "jstack"), "update"], env=live_env)
        self.assertNotEqual(div_up.returncode, 0)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=shallow_clone).stdout.strip(), local_sha)

    def test_bash32_compat_preserves_external_jstack_config(self) -> None:
        sentinel_cfg = self.iso.base / "caller-config.json"
        payload = '{"harnesses":{"claude-code":{"main":"caller-sentinel-model"}}}\n'
        sentinel_cfg.write_text(payload, encoding="utf-8")
        bash_bin = "/bin/bash" if Path("/bin/bash").is_file() else "bash"
        mini_root = get_shared_mini_jstack().parent
        res = run_cmd([bash_bin, str(mini_root / "tests/bash32-compat.sh")], cwd=mini_root, env={**self.env, "JSTACK_CONFIG": str(sentinel_cfg)})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(sentinel_cfg.read_text(encoding="utf-8"), payload)

    def _seed_legacy_rule(self, harness: str) -> Path:
        root = self.iso.home / (".claude" if harness == "claude-code" else ".cursor")
        rule = root / ("rules/pstack-models.md" if harness == "claude-code" else "rules/pstack-models.mdc")
        rule.parent.mkdir(parents=True, exist_ok=True)
        rule.write_bytes(b"# managed by jstack\nbug-fix: inherit-parent\n")
        receipt = root / "plugins/.jstack-receipts/jstack.json"
        data = json.loads(receipt.read_text(encoding="utf-8"))
        data["model_rule_sha256"] = hashlib.sha256(rule.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(data), encoding="utf-8")
        return rule

    def test_update_retires_only_owned_legacy_rules(self) -> None:
        mini_jstack = get_shared_mini_jstack()
        for h in ("claude-code", "cursor"):
            r = run_cmd([str(mini_jstack), "install", "--harness", h], env=self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
            rule = self._seed_legacy_rule(h)
            up = run_cmd([str(mini_jstack), "update"], env=self.env)
            self.assertEqual(up.returncode, 0, up.stderr)
            self.assertFalse(rule.exists())
            receipt = rule.parent.parent / "plugins/.jstack-receipts/jstack.json"
            self.assertNotIn("model_rule_sha256", json.loads(receipt.read_text(encoding="utf-8")))
            self._seed_legacy_rule(h)
            target = self.iso.base / f"{h}-user-rule"
            rule.rename(target)
            rule.symlink_to(target)
            up = run_cmd([str(mini_jstack), "update"], env=self.env)
            self.assertEqual(up.returncode, 0, up.stderr)
            self.assertTrue(rule.is_symlink() and target.is_file())

    def test_user_owned_model_rules_and_modified_installed_files_are_protected(self) -> None:
        mini_jstack = get_shared_mini_jstack()
        user_rule = self.iso.home / ".claude/rules/pstack-models.md"
        user_rule.parent.mkdir(parents=True, exist_ok=True)
        user_rule.write_text("# user custom models\nbug-fix: opus low\n", encoding="utf-8")

        r = run_cmd([str(mini_jstack), "install", "--harness", "claude-code"], env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(user_rule.read_text(encoding="utf-8"), "# user custom models\nbug-fix: opus low\n")

        u = run_cmd([str(mini_jstack), "uninstall", "--harness", "claude-code"], env=self.env)
        self.assertEqual(u.returncode, 0, u.stderr)
        self.assertEqual(user_rule.read_text(encoding="utf-8"), "# user custom models\nbug-fix: opus low\n")

        # User hand-editing a jstack-generated pstack-models.mdc survives 2+ consecutive `jstack update` runs.
        run_cmd([str(mini_jstack), "install", "--harness", "cursor"], env=self.env)
        cur_rule = self._seed_legacy_rule("cursor")
        edited_rule = cur_rule.read_text(encoding="utf-8").replace("bug-fix: inherit-parent", "bug-fix: user-custom-model high")
        cur_rule.write_text(edited_rule, encoding="utf-8")
        for _ in range(2):
            up_r = run_cmd([str(mini_jstack), "update"], env=self.env)
            self.assertEqual(up_r.returncode, 0, up_r.stderr)
        self.assertIn("bug-fix: user-custom-model high", cur_rule.read_text(encoding="utf-8"))
        run_cmd([str(mini_jstack), "uninstall", "--harness", "cursor"], env=self.env)
        self.assertTrue(cur_rule.is_file())

        # Failed install does not create/pollute config.json; generic protects extra user files under route/upstream/.
        fresh_cfg = self.iso.base / "clean-cfg.json"
        (self.iso.home / ".cursor/plugins/local/flow").mkdir(parents=True, exist_ok=True)
        bad_inst = run_cmd([str(mini_jstack), "install", "--harness", "cursor"], env={**self.env, "JSTACK_CONFIG": str(fresh_cfg)})
        self.assertNotEqual(bad_inst.returncode, 0)
        self.assertFalse(fresh_cfg.exists())
        shutil.rmtree(self.iso.home / ".cursor/plugins/local/flow")

        g_exp = self.iso.base / "gen-safe"
        run_cmd([str(mini_jstack), "install", "--harness", "generic", "--dest", str(g_exp)], env=self.env)
        (g_exp / "route/upstream/USER_NOTES.md").write_text("keep me\n", encoding="utf-8")
        bad_gu = run_cmd([str(mini_jstack), "uninstall", "--harness", "generic"], env=self.env)
        self.assertNotEqual(bad_gu.returncode, 0)
        self.assertTrue((g_exp / "route/upstream/USER_NOTES.md").is_file())

        # Hand-modifying an installed file blocks overwrite and uninstall.
        run_cmd([str(mini_jstack), "install", "--harness", "opencode"], env=self.env)
        tampered = Path(self.env["OPENCODE_CONFIG_DIR"]) / "skills/route/SKILL.md"
        tampered.write_text("user edit\n", encoding="utf-8")
        reinst = run_cmd([str(mini_jstack), "install", "--harness", "opencode"], env=self.env)
        self.assertNotEqual(reinst.returncode, 0)
        self.assertIn("已改动", reinst.stderr)
        uninst = run_cmd([str(mini_jstack), "uninstall", "--harness", "opencode"], env=self.env)
        self.assertNotEqual(uninst.returncode, 0)
        self.assertIn("已改动", uninst.stderr)

        # Uninstalling an uninstalled Pi harness while user owns ~/.pi/agent/agents/poteto-agent.md succeeds cleanly and removes pi from config.json.
        pi_user_ag = self.iso.home / ".pi/agent/agents/poteto-agent.md"
        pi_user_ag.parent.mkdir(parents=True, exist_ok=True)
        pi_user_ag.write_text("# user own pi agent\n", encoding="utf-8")
        cfg_p = Path(self.env["JSTACK_CONFIG"])
        cfg_obj = json.loads(cfg_p.read_text(encoding="utf-8"))
        cfg_obj["harnesses"]["pi"] = {}
        cfg_p.write_text(json.dumps(cfg_obj, indent=2) + "\n", encoding="utf-8")
        pi_un = run_cmd([str(mini_jstack), "uninstall", "--harness", "pi"], env=self.env)
        self.assertEqual(pi_un.returncode, 0, pi_un.stdout + pi_un.stderr)
        self.assertEqual(pi_user_ag.read_text(encoding="utf-8"), "# user own pi agent\n")
        self.assertNotIn("pi", json.loads(cfg_p.read_text(encoding="utf-8"))["harnesses"])

    def test_removed_v5_flags_rejected(self) -> None:
        for bad in (
            ["install", "--harness", "cursor", "--plugins", "pstack"],
            ["uninstall", "--harness", "cursor", "--plugins", "pstack"],
            ["install", "--harness", "cursor", "--dest", "/tmp/x"],
            ["install", "--harness", "generic"],
            ["install", "--harness", "generic", "--dest="],
            ["uninstall", "--harness", "generic", "--dest="],
            ["doctor", "--harness", "generic", "--dest="],
            ["doctor", "--repo", str(REPO)],
        ):
            res = run_cmd([str(JSTACK), *bad], env=self.env)
            self.assertNotEqual(res.returncode, 0, f"expected failure for {bad}")

    def test_generic_nested_upstream_user_files_and_wrong_dest_uninstall_protection(self) -> None:
        mini_jstack = get_shared_mini_jstack()
        exp_a = self.iso.base / "generic-a"
        r_inst = run_cmd([str(mini_jstack), "install", "--harness", "generic", "--dest", str(exp_a)], env=self.env)
        self.assertEqual(r_inst.returncode, 0, r_inst.stderr)

        # Problem 1: nested directory named `upstream` (e.g. route/harness/upstream/my-file.md) must block update & uninstall before first write.
        nested_user = exp_a / "route/harness/upstream/my-file.md"
        nested_user.parent.mkdir(parents=True, exist_ok=True)
        nested_user.write_text("user nested note\n", encoding="utf-8")
        receipt_snap = {p.name: p.read_bytes() for p in sorted((exp_a / ".jstack-receipts").glob("*.json"))}

        bad_upd = run_cmd([str(mini_jstack), "update"], env=self.env)
        self.assertNotEqual(bad_upd.returncode, 0)
        self.assertIn("harness/upstream/my-file.md", bad_upd.stderr)
        self.assertEqual(nested_user.read_text(encoding="utf-8"), "user nested note\n")
        self.assertEqual({p.name: p.read_bytes() for p in sorted((exp_a / ".jstack-receipts").glob("*.json"))}, receipt_snap)

        bad_un = run_cmd([str(mini_jstack), "uninstall", "--harness", "generic"], env=self.env)
        self.assertNotEqual(bad_un.returncode, 0)
        self.assertIn("harness/upstream/my-file.md", bad_un.stderr)
        self.assertEqual(nested_user.read_text(encoding="utf-8"), "user nested note\n")
        self.assertEqual({p.name: p.read_bytes() for p in sorted((exp_a / ".jstack-receipts").glob("*.json"))}, receipt_snap)

        shutil.rmtree(nested_user.parent)

        # Problem 9: uninstalling generic with a different `--dest B` must NOT unregister `A` from config.json.
        exp_b = self.iso.base / "nonexistent-b"
        wrong_un = run_cmd([str(mini_jstack), "uninstall", "--harness", "generic", "--dest", str(exp_b)], env=self.env)
        self.assertEqual(wrong_un.returncode, 0, wrong_un.stderr)
        self.assertTrue((exp_a / "route/SKILL.md").is_file())
        cfg_path = Path(self.env["JSTACK_CONFIG"])
        cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertIn("generic", cfg_data["harnesses"])
        self.assertEqual(cfg_data["harnesses"]["generic"]["dest"], str(exp_a.resolve()))

        # Future `jstack update` still updates `A`.
        here = exp_a / "route/here.md"
        original = here.read_bytes()
        here.unlink()
        up_ok = run_cmd([str(mini_jstack), "update"], env=self.env)
        self.assertEqual(up_ok.returncode, 0, up_ok.stderr)
        self.assertEqual(here.read_bytes(), original)

        # Matching uninstall removes `A` and unregisters `generic`.
        real_un = run_cmd([str(mini_jstack), "uninstall", "--harness", "generic"], env=self.env)
        self.assertEqual(real_un.returncode, 0, real_un.stderr)
        self.assertFalse((exp_a / "route").exists())
        self.assertNotIn("generic", json.loads(cfg_path.read_text(encoding="utf-8"))["harnesses"])

    def test_pi_registration_failure_at_each_package_rolls_back_and_recovers(self) -> None:
        pi_dir = self.iso.home / ".pi/agent"
        (pi_dir / "agents").mkdir(parents=True, exist_ok=True)
        (pi_dir / "settings.json").write_text('{"defaultThinkingLevel": "high"}\n', encoding="utf-8")
        (pi_dir / "agents/user-own.md").write_text("# user own agent\n", encoding="utf-8")

        counter_f = self.iso.base / "pi_install_calls.txt"
        self.iso.write_shim("pi", f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

agent_dir = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent")
settings_p = agent_dir / "settings.json"
cnt_p = Path({str(counter_f)!r})
args = sys.argv[1:]
if args[0] == "install":
    n = (int(cnt_p.read_text()) if cnt_p.is_file() else 0) + 1
    cnt_p.write_text(str(n))
    fail_at = os.environ.get("FAIL_PI_AT")
    if fail_at and str(n) == fail_at:
        print(f"injected pi install failure at call {{n}}", file=sys.stderr)
        sys.exit(42)
    src = args[1]
    data = json.loads(settings_p.read_text()) if settings_p.is_file() else {{}}
    pkgs = data.setdefault("packages", [])
    if src not in pkgs:
        pkgs.append(src)
    settings_p.parent.mkdir(parents=True, exist_ok=True)
    settings_p.write_text(json.dumps(data, indent=2) + "\\n")
    sys.exit(0)
if args[0] == "remove":
    if os.environ.get("FAIL_PI_REMOVE") == "1":
        sys.exit(42)
    src = args[1]
    data = json.loads(settings_p.read_text()) if settings_p.is_file() else {{}}
    data["packages"] = [x for x in data.get("packages", []) if x != src]
    settings_p.parent.mkdir(parents=True, exist_ok=True)
    settings_p.write_text(json.dumps(data, indent=2) + "\\n")
    sys.exit(0)
sys.exit(2)
""")

        mini_jstack = get_shared_mini_jstack()
        for fail_idx in ("1", "2", "3"):
            if counter_f.exists():
                counter_f.unlink()
            bad = run_cmd([str(mini_jstack), "install", "--harness", "pi"], env={**self.env, "FAIL_PI_AT": fail_idx, "FAIL_PI_REMOVE": "1"})
            self.assertNotEqual(bad.returncode, 0, f"expected failure at pi package {fail_idx}")
            self.assertFalse((pi_dir / "jstack").exists(), f"jstack dir leaked after failure at {fail_idx}")
            self.assertFalse((pi_dir / "agents/poteto-agent.md").exists())
            self.assertTrue((pi_dir / "agents/user-own.md").is_file())
            st = json.loads((pi_dir / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(st.get("defaultThinkingLevel"), "high")
            self.assertEqual(st.get("packages", []), [])

            # Recovery: without hand-deleting anything, both uninstall and retry install succeed!
            u_ok = run_cmd([str(mini_jstack), "uninstall", "--harness", "pi"], env=self.env)
            self.assertEqual(u_ok.returncode, 0, u_ok.stdout + u_ok.stderr)
            i_ok = run_cmd([str(mini_jstack), "install", "--harness", "pi"], env=self.env)
            self.assertEqual(i_ok.returncode, 0, i_ok.stdout + i_ok.stderr)
            u_clean = run_cmd([str(mini_jstack), "uninstall", "--harness", "pi"], env=self.env)
            self.assertEqual(u_clean.returncode, 0, u_clean.stdout + u_clean.stderr)

        # Corrupting `settings.json` mid-`pi install` must not crash rollback, AND fresh install without pre-existing `settings.json` leaves no empty `settings.json`!
        (pi_dir / "settings.json").unlink()
        if counter_f.exists():
            counter_f.unlink()
        bad_fresh = run_cmd([str(mini_jstack), "install", "--harness", "pi"], env={**self.env, "FAIL_PI_AT": "2"})
        self.assertNotEqual(bad_fresh.returncode, 0)
        self.assertFalse((pi_dir / "settings.json").exists(), "fresh failed pi install leaked newly created settings.json")
        self.assertFalse((pi_dir / "jstack").exists())

        (pi_dir / "settings.json").write_text('{"defaultThinkingLevel": "high"}\n', encoding="utf-8")
        orig_pi_shim = (self.iso.bin_dir / "pi").read_text(encoding="utf-8")
        self.iso.write_shim("pi", "#!/bin/sh\nprintf '{\"defaultThinkingLevel\":\"high\",\"packages\":[' >\"$PI_CODING_AGENT_DIR/settings.json\"\nexit 42\n")
        bad_corrupt = run_cmd([str(mini_jstack), "install", "--harness", "pi"], env=self.env)
        self.assertNotEqual(bad_corrupt.returncode, 0)
        self.assertNotIn("无法读取 JSON 文件", bad_corrupt.stderr)
        self.assertEqual(json.loads((pi_dir / "settings.json").read_text(encoding="utf-8")), {"defaultThinkingLevel": "high"})
        self.assertFalse((pi_dir / "jstack").exists())
        self.assertFalse((pi_dir / "agents/poteto-agent.md").exists())
        self.iso.write_shim("pi", orig_pi_shim)

    def test_multi_harness_update_preflight_runtime_rollback_and_remote_fetch_warning(self) -> None:
        origin = self.iso.base / "upd-origin"
        make_mini_workspace(origin, include_scripts=True, include_dist=False)
        (origin / ".gitignore").write_text("dist/\n", encoding="utf-8")

        import re as _re
        core_py = origin / "scripts/jstack_core.py"
        core_py.write_text(_re.sub(r'JSTACK_VERSION = "[^"]+"', 'JSTACK_VERSION = "6.0.0"', core_py.read_text(encoding="utf-8")), encoding="utf-8")
        run_cmd(["git", "init", "-qb", "main"], cwd=origin)
        disable_git_auto_gc(origin)
        run_cmd(["git", "config", "user.name", "Rel"], cwd=origin)
        run_cmd(["git", "config", "user.email", "rel@example.com"], cwd=origin)
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "v6.0.0"], cwd=origin)
        run_cmd(["git", "tag", "v6.0.0"], cwd=origin)

        core_py.write_text(_re.sub(r'JSTACK_VERSION = "[^"]+"', 'JSTACK_VERSION = "6.0.2"', core_py.read_text(encoding="utf-8")), encoding="utf-8")
        route_md = origin / "skills/route/SKILL.md"
        route_md.write_text(route_md.read_text(encoding="utf-8") + "\n<!-- v6.0.2-tag -->\n", encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "v6.0.2"], cwd=origin)
        run_cmd(["git", "tag", "v6.0.2"], cwd=origin)
        sha_602 = run_cmd(["git", "rev-parse", "HEAD"], cwd=origin).stdout.strip()

        clone = self.iso.base / "upd-clone"
        self._clone_release(origin, clone)
        live_env = {**self.env, "JSTACK_NO_PULL": "0"}
        gen_dest = self.iso.base / "upd-generic"

        # Install generic first, omp second, cursor third, codex fourth (so generic & omp mutate before codex fails!).
        self.assertEqual(run_cmd([str(clone / "jstack"), "install", "--harness", "generic", "--dest", str(gen_dest)], env=live_env).returncode, 0)
        self.assertEqual(run_cmd([str(clone / "jstack"), "install", "--harness", "omp"], env=live_env).returncode, 0)
        self.assertEqual(run_cmd([str(clone / "jstack"), "install", "--harness", "cursor"], env=live_env).returncode, 0)
        self.assertEqual(run_cmd([str(clone / "jstack"), "install", "--harness", "codex"], env=live_env).returncode, 0)
        omp_pdir = Path(self.env["OMP_PLUGINS_DIR"])
        self.assertTrue((omp_pdir / "node_modules/jstack").exists())

        # 3a. Hand-edit Cursor's installed route/SKILL.md -> `./jstack update v6.0.0` rejected BEFORE git checkout or generic write!
        cur_route = self.iso.home / ".cursor/plugins/local/jstack/skills/route/SKILL.md"
        orig_cur_route = cur_route.read_text(encoding="utf-8")
        cur_route.write_text(orig_cur_route + "\nuser local edit\n", encoding="utf-8")
        bad_pre = run_cmd([str(clone / "jstack"), "update", "v6.0.0"], env=live_env)
        self.assertNotEqual(bad_pre.returncode, 0)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=clone).stdout.strip(), sha_602)
        self.assertEqual(json.loads((gen_dest / ".jstack-receipts/jstack.json").read_text(encoding="utf-8"))["version"], "6.0.2")
        self.assertIn("<!-- v6.0.2-tag -->", (gen_dest / "route/SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("user local edit", cur_route.read_text(encoding="utf-8"))
        cur_route.write_text(orig_cur_route, encoding="utf-8")

        # 3b. Inject runtime failure on codex `plugin add` AFTER generic, omp, & cursor updated to 6.0.0 -> Git & all harnesses (incl. OMP node_modules symlink!) roll back to 6.0.2!
        orig_codex_shim = (self.iso.bin_dir / "codex").read_text(encoding="utf-8")
        self.iso.write_shim("codex", orig_codex_shim.replace(
            'if args[:2] == ["plugin", "add"]:',
            'if args[:2] == ["plugin", "add"]:\n    if os.environ.get("FAIL_CODEX_ADD") == "1": sys.exit(42)',
        ))
        legacy_rule = self._seed_legacy_rule("cursor")
        old_rule = legacy_rule.read_bytes()
        bad_mid = run_cmd([str(clone / "jstack"), "update", "v6.0.0"], env={**live_env, "FAIL_CODEX_ADD": "1"})
        self.assertNotEqual(bad_mid.returncode, 0)
        self.assertIn("已回滚宿主", bad_mid.stderr)
        self.assertEqual(legacy_rule.read_bytes(), old_rule)
        self.assertIn("恢复命令：./jstack update", bad_mid.stderr)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=clone).stdout.strip(), sha_602)
        self.assertEqual(run_cmd(["git", "symbolic-ref", "--short", "HEAD"], cwd=clone).stdout.strip(), "main")
        self.assertEqual(json.loads((gen_dest / ".jstack-receipts/jstack.json").read_text(encoding="utf-8"))["version"], "6.0.2")
        self.assertIn("<!-- v6.0.2-tag -->", (gen_dest / "route/SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((self.iso.home / ".cursor/plugins/.jstack-receipts/jstack.json").read_text(encoding="utf-8"))["version"], "6.0.2")
        self.assertTrue((omp_pdir / "node_modules/jstack").exists(), "OMP node_modules/jstack symlink left dangling after rollback!")
        self.assertTrue((omp_pdir / "node_modules/jstack").resolve().name.endswith("6.0.2"))
        self.iso.write_shim("codex", orig_codex_shim)
        doc_after_rb = json.loads(run_cmd([str(clone / "jstack"), "doctor", "--json"], env=live_env).stdout)
        self.assertTrue(doc_after_rb["ok"], doc_after_rb)

        # OMP self-healing: dangling `node_modules/jstack` symlink or disabled plugin in `omp-plugins.lock.json` is healed by `install --harness omp`.
        (omp_pdir / "node_modules/jstack").unlink()
        (omp_pdir / "node_modules/jstack").symlink_to(omp_pdir / "cache/plugins/jstack___jstack___nonexistent")
        self.assertEqual(run_cmd([str(clone / "jstack"), "doctor", "--harness", "omp"], env=live_env).returncode, 1)
        heal_omp = run_cmd([str(clone / "jstack"), "install", "--harness", "omp"], env=live_env)
        self.assertEqual(heal_omp.returncode, 0, heal_omp.stdout + heal_omp.stderr)
        self.assertTrue((omp_pdir / "node_modules/jstack").exists())
        run_cmd(["omp", "plugin", "disable", "jstack"], env=live_env)
        self.assertEqual(run_cmd([str(clone / "jstack"), "doctor", "--harness", "omp"], env=live_env).returncode, 1)
        self.assertEqual(run_cmd([str(clone / "jstack"), "install", "--harness", "omp"], env=live_env).returncode, 0)
        self.assertEqual(run_cmd([str(clone / "jstack"), "doctor", "--harness", "omp"], env=live_env).returncode, 0)

        # 3c. Detached HEAD + diverged local `main` vs `origin/main` during no-arg `update` -> fails fast-forward AND restores repo back to detached `old_sha`!
        sha_600 = run_cmd(["git", "rev-parse", "v6.0.0"], cwd=clone).stdout.strip()
        (clone / "DIVERGE.txt").write_text("local diverged\n", encoding="utf-8")
        run_cmd(["git", "config", "user.name", "Dev"], cwd=clone)
        run_cmd(["git", "config", "user.email", "dev@e.com"], cwd=clone)
        run_cmd(["git", "add", "DIVERGE.txt"], cwd=clone)
        run_cmd(["git", "commit", "-qm", "local main diverge"], cwd=clone)
        (origin / "REMOTE_DIV.txt").write_text("remote diverged\n", encoding="utf-8")
        run_cmd(["git", "add", "REMOTE_DIV.txt"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "remote main diverge"], cwd=origin)
        self.assertEqual(run_cmd([str(clone / "jstack"), "update", "v6.0.0"], env=live_env).returncode, 0)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=clone).stdout.strip(), sha_600)
        div_from_detached = run_cmd([str(clone / "jstack"), "update"], env=live_env)
        self.assertNotEqual(div_from_detached.returncode, 0)
        self.assertEqual(run_cmd(["git", "rev-parse", "HEAD"], cwd=clone).stdout.strip(), sha_600)
        run_cmd(["git", "checkout", "-q", "-B", "main", sha_602], cwd=clone)

        # 3d. Broken origin remote during no-arg `./jstack update` explicitly warns that local cache was used.
        run_cmd(["git", "remote", "set-url", "origin", str(self.iso.base / "missing-remote.git")], cwd=clone)
        cached_up = run_cmd([str(clone / "jstack"), "update"], env=live_env)
        self.assertEqual(cached_up.returncode, 0, cached_up.stdout + cached_up.stderr)
        self.assertIn("本地缓存", cached_up.stdout + cached_up.stderr)

    def test_codex_uninstall_query_failure_and_config_toml_verification(self) -> None:
        # Codex shim writing real `[plugins."<id>"]\nenabled = true` entries to CODEX_HOME/config.toml.
        self.iso.write_shim("codex", f"""#!{sys.executable}
import json, os, re, shutil, sys
from pathlib import Path

home = Path(os.environ["CODEX_HOME"])
mp_p = home / "mp.json"
inst_p = home / "installed.json"
toml_p = home / "config.toml"
args = sys.argv[1:]

def load(p, default):
    return json.loads(p.read_text()) if p.is_file() else default

def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\\n")

if args[:3] == ["plugin", "marketplace", "list"]:
    mp = load(mp_p, None)
    print(json.dumps({{"marketplaces": [{{"name": "jstack", "root": mp["source"]}}] if mp else []}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    save(mp_p, {{"source": args[3]}})
    print(json.dumps({{"marketplaceName": "jstack"}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    if mp_p.is_file():
        mp_p.unlink()
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    if "--marketplace" not in args:
        sys.exit(2)
    if os.environ.get("CODEX_LIST_MODE") == "fail":
        print("codex registry unavailable", file=sys.stderr)
        sys.exit(42)
    if os.environ.get("CODEX_LIST_MODE") == "empty":
        print(json.dumps({{"installed": []}}))
        sys.exit(0)
    print(json.dumps({{"installed": load(inst_p, [])}}))
    sys.exit(0)
if args[:2] == ["plugin", "add"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    src = Path(load(mp_p, {{}})["source"]) / name
    ver = json.loads((src / ".claude-plugin/plugin.json").read_text())["version"]
    dst = home / "plugins/cache/jstack" / name / ver
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    inst = [x for x in load(inst_p, []) if x["pluginId"] != pid]
    inst.append({{"pluginId": pid, "installed": True, "enabled": True}})
    save(inst_p, inst)
    cur_t = toml_p.read_text() if toml_p.is_file() else ""
    sec = f'[plugins."{{pid}}"]\\nenabled = true\\n'
    if f'[plugins."{{pid}}"]' not in cur_t:
        toml_p.write_text(cur_t + "\\n" + sec)
    print(json.dumps({{"ok": True}}))
    sys.exit(0)
if args[:2] == ["plugin", "remove"]:
    pid = args[2]
    if os.environ.get("CODEX_KEEP_TOML") != "1":
        name = pid.split("@", 1)[0]
        cbase = home / "plugins/cache/jstack" / name
        if cbase.is_dir():
            shutil.rmtree(cbase)
        save(inst_p, [x for x in load(inst_p, []) if x["pluginId"] != pid])
        if toml_p.is_file():
            txt = toml_p.read_text()
            txt = re.sub(rf'\\[plugins\\."{{re.escape(pid)}}"\\]\\nenabled\\s*=\\s*true\\n?', '', txt)
            toml_p.write_text(txt)
    print(json.dumps({{"ok": True}}))
    sys.exit(0)
sys.exit(2)
""")
        mini_jstack = get_shared_mini_jstack()
        self.assertEqual(run_cmd([str(mini_jstack), "install", "--harness", "codex"], env=self.env).returncode, 0)
        codex_home = Path(self.env["CODEX_HOME"])
        self.assertIn('[plugins."pstack@jstack"]', (codex_home / "config.toml").read_text(encoding="utf-8"))

        # 5a. Query failure preserves cache, receipts, config.toml, and jstack config.json!
        u_fail = run_cmd([str(mini_jstack), "uninstall", "--harness", "codex"], env={**self.env, "CODEX_LIST_MODE": "fail"})
        self.assertNotEqual(u_fail.returncode, 0)
        self.assertTrue((codex_home / "plugins/.jstack-receipts/jstack.json").is_file())
        self.assertTrue((codex_home / "plugins/cache/jstack/jstack").is_dir())
        self.assertIn("codex", json.loads(Path(self.env["JSTACK_CONFIG"]).read_text(encoding="utf-8"))["harnesses"])

        # 5b. Empty `installed` list while `config.toml` still retains `enabled = true` after remove -> uninstall fails and preserves receipts!
        u_stale = run_cmd(
            [str(mini_jstack), "uninstall", "--harness", "codex"],
            env={**self.env, "CODEX_LIST_MODE": "empty", "CODEX_KEEP_TOML": "1"},
        )
        self.assertNotEqual(u_stale.returncode, 0)
        self.assertTrue((codex_home / "plugins/.jstack-receipts/jstack.json").is_file())
        self.assertIn("codex", json.loads(Path(self.env["JSTACK_CONFIG"]).read_text(encoding="utf-8"))["harnesses"])

        # 5c. Healthy uninstall removes plugins from config.toml, cache, receipts, and jstack config.json.
        u_ok = run_cmd([str(mini_jstack), "uninstall", "--harness", "codex"], env=self.env)
        self.assertEqual(u_ok.returncode, 0, u_ok.stdout + u_ok.stderr)
        self.assertNotIn("enabled = true", (codex_home / "config.toml").read_text(encoding="utf-8"))
        self.assertFalse((codex_home / "plugins/.jstack-receipts").exists())
        self.assertNotIn("codex", json.loads(Path(self.env["JSTACK_CONFIG"]).read_text(encoding="utf-8"))["harnesses"])

    def test_smoke_distinguishes_absent_optional_harness_from_broken_harness(self) -> None:
        smoke_iso = IsolatedEnv("js-smk6-")
        self.addCleanup(smoke_iso.cleanup)
        for util in (
            "bash", "sh", "git", "python3", "jq", "diff", "grep", "sed", "tail", "cat",
            "cp", "mv", "rm", "mkdir", "chmod", "dirname", "basename", "pwd", "mktemp",
            "env", "uname", "tr", "wc", "head", "sort", "find",
        ):
            real_u = shutil.which(util)
            if real_u and not (smoke_iso.bin_dir / util).exists():
                (smoke_iso.bin_dir / util).symlink_to(real_u)
        smoke_iso.write_shim(
            "claude",
            _fake_claude_shim().replace(
                "sys.exit(2)\n",
                'if args[:2] == ["plugin", "validate"]:\n    sys.exit(0)\nsys.exit(2)\n',
            ),
        )
        s_env = smoke_iso.env(inherit_path=False)

        # Build a lightweight workspace copy (without recursing into full unittest suite) for all smoke sub-checks.
        mini_ws = smoke_iso.base / "mini-check-ws"
        make_mini_workspace(mini_ws, include_scripts=True, include_dist=True)
        (mini_ws / "tests").mkdir()
        (mini_ws / "tests/test_noop.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n", encoding="utf-8")
        (mini_ws / "tests/bash32-compat.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (mini_ws / "tests/bash32-compat.sh").chmod(0o755)
        mini_jstack = str(mini_ws / "jstack")

        # 4a. Optional harnesses (codex, pi, omp, opencode) absent -> marked skipped, smoke exits 0.
        r_skip = run_cmd([mini_jstack, "smoke"], env=s_env, timeout=120)
        self.assertEqual(r_skip.returncode, 0, r_skip.stdout + r_skip.stderr)
        self.assertIn("- codex 未安装，跳过 smoke", r_skip.stdout)
        self.assertIn("✓ smoke 通过", r_skip.stdout)

        # 4b. Optional harness `codex` present in PATH and failing (exit 42) -> single smoke, full smoke, AND `check --smoke` exit non-zero!
        smoke_iso.write_shim("codex", "#!/bin/sh\nexit 42\n")
        r_single_fail = run_cmd([mini_jstack, "smoke", "codex"], env=s_env, timeout=60)
        self.assertNotEqual(r_single_fail.returncode, 0)
        r_all_fail = run_cmd([mini_jstack, "smoke"], env=s_env, timeout=120)
        self.assertNotEqual(r_all_fail.returncode, 0, r_all_fail.stdout + r_all_fail.stderr)
        self.assertIn("✗ codex smoke 失败", r_all_fail.stdout)
        self.assertIn("✗ smoke 未通过", r_all_fail.stdout)

        smoke_iso.write_shim(
            "claude",
            _fake_claude_shim().replace(
                "sys.exit(2)\n",
                'if args[:2] == ["plugin", "validate"]:\n    sys.exit(0)\nsys.exit(2)\n',
            ),
        )
        r_chk_smoke = run_cmd([mini_jstack, "check", "--smoke"], cwd=mini_ws, env=s_env, timeout=120)
        self.assertNotEqual(r_chk_smoke.returncode, 0, r_chk_smoke.stdout + r_chk_smoke.stderr)
        self.assertIn("✗ codex smoke 失败", r_chk_smoke.stdout)

        # 4c. Codex install succeeds, `codex debug prompt-input` exits 1 -> full smoke catches it and exits non-zero!
        smoke_iso.write_shim(
            "codex",
            _fake_codex_shim().replace(
                "sys.exit(2)\n",
                'if args[:2] == ["debug", "prompt-input"]:\n    print("prompt-input broken", file=sys.stderr)\n    sys.exit(1)\nsys.exit(2)\n',
            ),
        )
        r_dbg_fail = run_cmd([mini_jstack, "smoke", "codex"], env=s_env, timeout=60)
        self.assertNotEqual(r_dbg_fail.returncode, 0)
        self.assertIn("prompt-input", r_dbg_fail.stdout)

    def test_marketplace_staging_cache_lifecycle_fresh_clone_preflight_and_oserror(self) -> None:
        # Build a clean mini git repo clone (without pre-built dist/) to test repo clean/move + fresh clone preflight.
        origin = self.iso.base / "mp-origin"
        make_mini_workspace(origin, include_scripts=True, include_dist=False)
        (origin / ".gitignore").write_text("dist/\n", encoding="utf-8")
        run_cmd(["git", "init", "-qb", "main"], cwd=origin)
        disable_git_auto_gc(origin)
        run_cmd(["git", "config", "user.name", "Rel"], cwd=origin)
        run_cmd(["git", "config", "user.email", "rel@example.com"], cwd=origin)
        run_cmd(["git", "add", "-A"], cwd=origin)
        run_cmd(["git", "commit", "-qm", "v6.0.2"], cwd=origin)
        run_cmd(["git", "tag", "v6.0.2"], cwd=origin)

        repo1 = self.iso.base / "repo1"
        self._clone_release(origin, repo1)

        # 1. Unregistered user files inside Claude Code & OMP cache dirs must block install without deleting user files!
        cc_dir = Path(self.env["CLAUDE_CONFIG_DIR"])
        omp_pdir = Path(self.env["OMP_PLUGINS_DIR"])
        codex_home = Path(self.env["CODEX_HOME"])
        cc_note = cc_dir / "plugins/cache/jstack/jstack/6.0.2/USER_NOTE.md"
        omp_note = omp_pdir / "cache/plugins/jstack___jstack___6.0.2/USER_NOTE.md"
        cc_note.parent.mkdir(parents=True, exist_ok=True)
        omp_note.parent.mkdir(parents=True, exist_ok=True)
        cc_note.write_text("keep cc\n", encoding="utf-8")
        omp_note.write_text("keep omp\n", encoding="utf-8")

        self.assertNotEqual(run_cmd([str(repo1 / "jstack"), "install", "--harness", "claude-code"], env=self.env).returncode, 0)
        self.assertTrue(cc_note.is_file())
        self.assertNotEqual(run_cmd([str(repo1 / "jstack"), "install", "--harness", "omp"], env=self.env).returncode, 0)
        self.assertTrue(omp_note.is_file())
        shutil.rmtree(cc_dir / "plugins")
        shutil.rmtree(omp_pdir / "cache")

        # 1b. Inert unregistered v5 cache directories (`flow`/`spec`) and Claude Code `.orphaned_at` old-version tombstones do NOT block v6 install/update/uninstall!
        (cc_dir / "plugins/cache/jstack/flow/5.0.2").mkdir(parents=True, exist_ok=True)
        (cc_dir / "plugins/cache/jstack/spec/1.3.2").mkdir(parents=True, exist_ok=True)
        old_cc_pstack = cc_dir / "plugins/cache/jstack/pstack/0.15.51-jstack.97c13ca"
        old_cc_pstack.mkdir(parents=True, exist_ok=True)
        (old_cc_pstack / ".orphaned_at").write_text("1798196409921\n", encoding="utf-8")
        (old_cc_pstack / "README.md").write_text("old v5 orphaned snapshot\n", encoding="utf-8")
        (omp_pdir / "cache/plugins/jstack___flow___5.0.2").mkdir(parents=True, exist_ok=True)
        (codex_home / "plugins/cache/jstack/flow/5.0.2").mkdir(parents=True, exist_ok=True)
        (codex_home / "config.toml").write_text('[plugins."flow@jstack"]\nenabled = true\n', encoding="utf-8")

        # 2. Install codex, claude-code, omp -> `git clean -fdx` + `mv repo1 repo1-moved` -> doctor, update, reinstall, uninstall, post-uninstall doctor all rc=0!
        for h in ("codex", "claude-code", "omp"):
            self.assertEqual(run_cmd([str(repo1 / "jstack"), "install", "--harness", h], env=self.env).returncode, 0)
        self.assertTrue((codex_home / "plugins/.jstack-marketplace/.claude-plugin/marketplace.json").is_file())
        self.assertTrue((omp_pdir / ".jstack-marketplace/.claude-plugin/marketplace.json").is_file())

        run_cmd(["git", "clean", "-fdx"], cwd=repo1)
        self.assertFalse((repo1 / "dist").exists())
        repo_moved = self.iso.base / "repo1-moved"
        repo1.rename(repo_moved)

        self.assertEqual(run_cmd([str(repo_moved / "jstack"), "doctor"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(repo_moved / "jstack"), "update"], env={**self.env, "JSTACK_NO_PULL": "1"}).returncode, 0)

        # Legacy pre-v6.0.2 stale Codex marketplace source (`mp.json` + `config.toml` pointing to deleted path) self-heals on update & uninstall!
        dead_mp = str(self.iso.base / "deleted-old-repo/dist/codex")
        (codex_home / "mp.json").write_text(json.dumps({"source": dead_mp}) + "\n", encoding="utf-8")
        (codex_home / "config.toml").write_text(f'[marketplaces.jstack]\nsource_type = "local"\nsource = "{dead_mp}"\n', encoding="utf-8")
        self.assertEqual(run_cmd([str(repo_moved / "jstack"), "update"], env={**self.env, "JSTACK_NO_PULL": "1"}).returncode, 0)
        self.assertEqual(json.loads((codex_home / "mp.json").read_text(encoding="utf-8"))["source"], str(codex_home / "plugins/.jstack-marketplace"))

        # Simulate Codex background daemon having auto-synced raw `dist/codex/jstack` (without `here.md`) over an older v6.0.1 receipt -> `update` heals `here.md` & receipt!
        j_cache_602 = next((codex_home / "plugins/cache/jstack/jstack").iterdir())
        (j_cache_602 / "skills/route/here.md").unlink()
        stale_rec = json.loads((codex_home / "plugins/.jstack-receipts/jstack.json").read_text(encoding="utf-8"))
        stale_rec["version"] = "6.0.1"
        stale_rec["files"][".claude-plugin/plugin.json"]["sha256"] = "0" * 64
        (codex_home / "plugins/.jstack-receipts/jstack.json").write_text(json.dumps(stale_rec, indent=2) + "\n", encoding="utf-8")
        heal_daemon = run_cmd([str(repo_moved / "jstack"), "update"], env={**self.env, "JSTACK_NO_PULL": "1"})
        self.assertEqual(heal_daemon.returncode, 0, heal_daemon.stdout + heal_daemon.stderr)
        self.assertTrue((j_cache_602 / "skills/route/here.md").is_file())
        self.assertEqual(run_cmd([str(repo_moved / "jstack"), "doctor", "--harness", "codex"], env=self.env).returncode, 0)

        # Add an inactive old OMP cache copy (`jstack___jstack___6.0.0`) + test no-op uninstall CLI read-back on Claude & OMP!
        cur_omp_j = next((omp_pdir / "cache/plugins").glob("jstack___jstack___*"))
        shutil.copytree(cur_omp_j, omp_pdir / "cache/plugins/jstack___jstack___6.0.0")
        self.assertEqual(run_cmd([str(repo_moved / "jstack"), "doctor", "--harness", "omp"], env=self.env).returncode, 0)

        self.assertNotEqual(run_cmd([str(repo_moved / "jstack"), "uninstall", "--harness", "claude-code"], env={**self.env, "CLAUDE_NOOP_UNINSTALL": "1"}).returncode, 0)
        self.assertTrue((cc_dir / "plugins/.jstack-receipts/jstack.json").is_file())
        self.assertIn("claude-code", json.loads(Path(self.env["JSTACK_CONFIG"]).read_text(encoding="utf-8"))["harnesses"])

        self.assertNotEqual(run_cmd([str(repo_moved / "jstack"), "uninstall", "--harness", "omp"], env={**self.env, "OMP_NOOP_UNINSTALL": "1"}).returncode, 0)
        self.assertTrue((omp_pdir / ".jstack-receipts/jstack.json").is_file())
        self.assertIn("omp", json.loads(Path(self.env["JSTACK_CONFIG"]).read_text(encoding="utf-8"))["harnesses"])

        # Also test Codex uninstall when marketplace source points to deleted repo path!
        (codex_home / "mp.json").write_text(json.dumps({"source": dead_mp}) + "\n", encoding="utf-8")
        (codex_home / "config.toml").write_text(f'[marketplaces.jstack]\nsource_type = "local"\nsource = "{dead_mp}"\n', encoding="utf-8")
        for h in ("codex", "claude-code", "omp"):
            u_res = run_cmd([str(repo_moved / "jstack"), "uninstall", "--harness", h], env=self.env)
            self.assertEqual(u_res.returncode, 0, f"{h}: {u_res.stdout}{u_res.stderr}")
            d_res = run_cmd([str(repo_moved / "jstack"), "doctor", "--harness", h, "--json"], env=self.env)
            self.assertEqual(d_res.returncode, 0, f"{h} post-uninstall doctor: {d_res.stdout}{d_res.stderr}")
            self.assertEqual(json.loads(d_res.stdout)["status"], "not_installed")
        self.assertFalse((codex_home / "plugins/.jstack-marketplace").exists())
        for p_v6 in ("matt", "jstack"):
            self.assertFalse((cc_dir / "plugins/cache/jstack" / p_v6).exists())
        for p_v6 in ("pstack", "matt", "jstack"):
            self.assertFalse((codex_home / "plugins/cache/jstack" / p_v6).exists())
        # Old pre-existing `.orphaned_at` snapshot and `flow` directory were left untouched while post-uninstall doctor passed (`not_installed`)!
        self.assertEqual([p.name for p in (cc_dir / "plugins/cache/jstack/pstack").iterdir()], ["0.15.51-jstack.97c13ca"])
        self.assertTrue((cc_dir / "plugins/cache/jstack/flow/5.0.2").is_dir())
        self.assertFalse((omp_pdir / ".jstack-marketplace").exists())
        self.assertEqual([p.name for p in (omp_pdir / "cache/plugins").glob("jstack___*")] if (omp_pdir / "cache/plugins").is_dir() else [], ["jstack___flow___5.0.2"])

        # 3. Fresh clone WITHOUT `dist/`:
        # 3a. Receiptless clean Cursor install (keeping generated `here.md`!) succeeds on `update`; tampered `here.md` without receipt is rejected!
        fresh_a = self.iso.base / "fresh-a"
        self._clone_release(origin, fresh_a)
        self.assertEqual(run_cmd([str(repo_moved / "jstack"), "install", "--harness", "cursor"], env=self.env).returncode, 0)
        cur_pdir = self.iso.home / ".cursor/plugins"
        shutil.rmtree(cur_pdir / ".jstack-receipts")
        self.assertFalse((fresh_a / "dist").exists())
        up_fresh = run_cmd([str(fresh_a / "jstack"), "update"], env={**self.env, "JSTACK_NO_PULL": "1"})
        self.assertEqual(up_fresh.returncode, 0, up_fresh.stdout + up_fresh.stderr)
        self.assertTrue((cur_pdir / ".jstack-receipts/jstack.json").is_file())

        shutil.rmtree(cur_pdir / ".jstack-receipts")
        (cur_pdir / "local/jstack/skills/route/here.md").write_text("# user custom note\n", encoding="utf-8")
        self.assertNotEqual(run_cmd([str(fresh_a / "jstack"), "update"], env={**self.env, "JSTACK_NO_PULL": "1"}).returncode, 0)
        shutil.rmtree(cur_pdir)

        # 3b. Fresh clone WITHOUT `dist/` + OpenCode user custom `agents/poteto-agent.md` conflict -> blocked in `--prepare-update` BEFORE git checkout or generic write!
        fresh_b = self.iso.base / "fresh-b"
        self._clone_release(origin, fresh_b)
        gen_b = self.iso.base / "gen-b"
        cfg_p = Path(self.env["JSTACK_CONFIG"])
        cfg_p.write_text('{"harnesses":{},"matt":{"tracker":"github","domain_docs":"single"},"self_merge":[]}\n', encoding="utf-8")
        self.assertEqual(run_cmd([str(fresh_b / "jstack"), "install", "--harness", "generic", "--dest", str(gen_b)], env=self.env).returncode, 0)
        run_cmd(["git", "clean", "-fdx"], cwd=fresh_b)
        self.assertFalse((fresh_b / "dist").exists())

        oc_ag = Path(self.env["OPENCODE_CONFIG_DIR"]) / "agents/poteto-agent.md"
        oc_ag.parent.mkdir(parents=True, exist_ok=True)
        oc_ag.write_text("# user custom opencode agent\n", encoding="utf-8")
        cfg_b = json.loads(cfg_p.read_text(encoding="utf-8"))
        cfg_b["harnesses"]["opencode"] = {}
        cfg_p.write_text(json.dumps(cfg_b, indent=2) + "\n", encoding="utf-8")

        co_log = self.iso.base / "checkout.log"
        hook_p = fresh_b / ".git/hooks/post-checkout"
        hook_p.write_text(f"#!/bin/sh\necho \"$1 -> $2\" >> {str(co_log)!r}\n", encoding="utf-8")
        hook_p.chmod(0o755)
        bad_conflict = run_cmd([str(fresh_b / "jstack"), "update", "v6.0.2"], env={**self.env, "JSTACK_NO_PULL": "1"})
        self.assertNotEqual(bad_conflict.returncode, 0)
        self.assertIn("poteto-agent.md", bad_conflict.stderr)
        self.assertFalse(co_log.exists(), "git checkout ran despite preflight conflict on fresh clone!")

        # 4. Read-only target directory (`chmod 500`) produces a clean `jstack: ...` error without Python Traceback.
        ro_home = self.iso.base / "ro-home"
        ro_pdir = ro_home / ".cursor/plugins"
        ro_pdir.mkdir(parents=True)
        ro_pdir.chmod(0o500)
        try:
            ro_res = run_cmd(
                [str(get_shared_mini_jstack()), "install", "--harness", "cursor"],
                env={
                    **self.env,
                    "HOME": str(ro_home),
                    "XDG_CONFIG_HOME": str(ro_home / ".config"),
                    "JSTACK_CONFIG": str(ro_home / ".config/jstack/config.json"),
                    "CURSOR_HOME": str(ro_home / ".cursor"),
                    "CURSOR_PLUGINS_DIR": str(ro_pdir),
                },
            )
            self.assertNotEqual(ro_res.returncode, 0)
            self.assertIn("jstack:", ro_res.stderr)
            self.assertNotIn("Traceback", ro_res.stderr + ro_res.stdout)
        finally:
            ro_pdir.chmod(0o755)

        # 5. Host CLI returning a stale cached superset tree on same version (e.g. unpicked `poteto-help`)
        #    is rejected by post-install `diff_trees` AND rolled back cleanly so config.json stays untouched!
        stale_home = self.iso.base / "stale-cli-home"
        stale_cc = stale_home / ".claude"
        stale_cfg = stale_home / ".config/jstack/config.json"
        stale_shim_bin = self.iso.base / "stale-bin"
        stale_shim_bin.mkdir(parents=True, exist_ok=True)
        bad_claude = stale_shim_bin / "claude"
        bad_claude.write_text(
            _fake_claude_shim().replace(
                "shutil.copytree(src, dst)",
                "shutil.copytree(src, dst)\n"
                "    if name == 'pstack':\n"
                "        extra = dst / 'skills/poteto-help/SKILL.md'\n"
                "        extra.parent.mkdir(parents=True, exist_ok=True)\n"
                "        extra.write_text('---\\nname: poteto-help\\n---\\n')\n",
            ),
            encoding="utf-8",
        )
        bad_claude.chmod(0o755)
        r_stale_cli = run_cmd(
            [str(get_shared_mini_jstack()), "install", "--harness", "claude-code"],
            env={
                **self.env,
                "PATH": f"{stale_shim_bin}:{self.env['PATH']}",
                "HOME": str(stale_home),
                "XDG_CONFIG_HOME": str(stale_home / ".config"),
                "JSTACK_CONFIG": str(stale_cfg),
                "CLAUDE_CONFIG_DIR": str(stale_cc),
            },
        )
        self.assertNotEqual(r_stale_cli.returncode, 0)
        self.assertIn("当前选集不一致", r_stale_cli.stderr)
        self.assertFalse(stale_cfg.exists())
        self.assertFalse((stale_cc / "plugins/.jstack-receipts/pstack.json").exists())

    def test_agents_harness_protects_user_skills_conflicts_and_modified_symlinks(self) -> None:
        mini_jstack = get_shared_mini_jstack()
        ag_home = Path(self.env["AGENTS_HOME"])
        cfg_path = Path(self.env["JSTACK_CONFIG"])

        # 1. Pre-existing user skill with colliding name (including node_modules & __pycache__) blocks install without wiping ignored dirs!
        colliding = ag_home / "skills/poteto-mode/SKILL.md"
        nm_file = ag_home / "skills/poteto-mode/node_modules/pkg/index.js"
        pyc_file = ag_home / "skills/poteto-mode/__pycache__/mod.pyc"
        nm_file.parent.mkdir(parents=True, exist_ok=True)
        pyc_file.parent.mkdir(parents=True, exist_ok=True)
        colliding.write_text("# user poteto\n", encoding="utf-8")
        nm_file.write_text("module.exports = 1;\n", encoding="utf-8")
        pyc_file.write_bytes(b"pyc")
        r_blk = run_cmd([str(mini_jstack), "install", "--harness", "agents"], env=self.env)
        self.assertNotEqual(r_blk.returncode, 0)
        self.assertIn("poteto-mode", r_blk.stderr)
        self.assertTrue(nm_file.is_file())
        self.assertTrue(pyc_file.is_file())
        self.assertFalse(cfg_path.exists())
        self.assertFalse((ag_home / "jstack").exists())
        shutil.rmtree(colliding.parent)

        # 2. Non-colliding user skill & stale ../jstack/... symlink: install prunes stale link, creates ~/.agents/docs lexical bridge, and keeps user skill.
        user_sk = ag_home / "skills/my-own-skill/SKILL.md"
        user_sk.parent.mkdir(parents=True, exist_ok=True)
        user_sk.write_text("# keep me\n", encoding="utf-8")
        (ag_home / "skills/statechart").symlink_to("../jstack/pstack/skills/statechart")

        self.assertEqual(run_cmd([str(mini_jstack), "install", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertTrue(user_sk.is_file())
        self.assertFalse(os.path.lexists(ag_home / "skills/statechart"))
        self.assertTrue((ag_home / "skills/route").is_symlink())
        self.assertTrue((ag_home / "docs").is_symlink())
        # Lexical normpath from ~/.agents/skills/poteto-mode to ../../docs/harness/claude-code.md resolves cleanly.
        lex_cc = Path(os.path.normpath(os.path.join(str(ag_home / "skills/poteto-mode"), "../../docs/harness/claude-code.md")))
        self.assertTrue(lex_cc.is_file())
        self.assertEqual(run_cmd([str(mini_jstack), "doctor", "--harness", "agents"], env=self.env).returncode, 0)

        # 3. Repointing a managed symlink blocks uninstall to protect user changes.
        route_lnk = ag_home / "skills/route"
        orig_tgt = os.readlink(route_lnk)
        route_lnk.unlink()
        route_lnk.symlink_to("my-own-skill")
        r_bad_un = run_cmd([str(mini_jstack), "uninstall", "--harness", "agents"], env=self.env)
        self.assertNotEqual(r_bad_un.returncode, 0)
        self.assertIn("route", r_bad_un.stderr)
        self.assertEqual(os.readlink(route_lnk), "my-own-skill")

        # 4. Restoring original target allows clean uninstall while keeping user's own skill intact.
        route_lnk.unlink()
        route_lnk.symlink_to(orig_tgt)
        self.assertEqual(run_cmd([str(mini_jstack), "uninstall", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertFalse((ag_home / "jstack").exists())
        self.assertFalse(os.path.lexists(ag_home / "docs"))
        self.assertFalse((ag_home / "skills/route").exists())
        self.assertTrue(user_sk.is_file())

        # 5. Clean-repo uninstall without dist/ after ~/.agents/jstack was deleted still removes the orphan ../jstack/... symlinks.
        no_dist_ws = self.iso.base / "no-dist-ws"
        make_mini_workspace(no_dist_ws, include_scripts=True, include_dist=False)
        self.assertEqual(run_cmd([str(mini_jstack), "install", "--harness", "agents"], env=self.env).returncode, 0)
        shutil.rmtree(ag_home / "jstack")
        (ag_home / "docs").unlink()
        self.assertEqual(run_cmd([str(no_dist_ws / "jstack"), "uninstall", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertEqual(run_cmd([str(no_dist_ws / "jstack"), "doctor", "--harness", "agents", "--json"], env=self.env).returncode, 0)
        self.assertEqual(
            json.loads(run_cmd([str(no_dist_ws / "jstack"), "doctor", "--harness", "agents", "--json"], env=self.env).stdout)["status"],
            "not_installed",
        )

        # 6. Pre-existing user-owned ~/.agents/docs directory coexists peacefully (jstack skips docs_link) and regular file at ~/.agents/jstack blocks update preflight.
        (ag_home / "docs").mkdir(parents=True, exist_ok=True)
        (ag_home / "docs/mine.md").write_text("# user docs\n", encoding="utf-8")
        self.assertEqual(run_cmd([str(mini_jstack), "install", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertFalse((ag_home / "docs").is_symlink())
        self.assertTrue((ag_home / "docs/mine.md").is_file())
        self.assertEqual(run_cmd([str(mini_jstack), "uninstall", "--harness", "agents"], env=self.env).returncode, 0)
        self.assertTrue((ag_home / "docs/mine.md").is_file())

        (ag_home / "jstack").write_text("regular file\n", encoding="utf-8")
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text('{"harnesses":{"agents":{}}}\n', encoding="utf-8")
        r_upd_blk = run_cmd([str(mini_jstack), "update"], env=self.env)
        self.assertNotEqual(r_upd_blk.returncode, 0)
        self.assertIn("不是普通目录", r_upd_blk.stderr)
