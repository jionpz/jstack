"""Tests for JStack v6 personal installer, updater, rollback, OpenCode 2, generic portability, and ownership safety."""
from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from pathlib import Path

from _harness import IsolatedEnv, JSTACK, REPO, init_git_repo, run_cmd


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


def _fake_omp_shim() -> str:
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
    mps = [m for m in load(mp_p, []) if m["name"] != "jstack"]
    mps.append({{"name": "jstack", "source": args[3]}})
    save(mp_p, mps)
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    save(mp_p, [m for m in load(mp_p, []) if m["name"] != args[3]])
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
    print(json.dumps({{"npm": [], "marketplace": load(inst_p, [])}}))
    sys.exit(0)
if args[:2] == ["plugin", "install"]:
    pid = args[2]
    name = pid.split("@", 1)[0]
    src_root = Path(load(mp_p, [])[0]["source"])
    src = src_root / name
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

if args[:3] == ["plugin", "marketplace", "list"]:
    mp = load(mp_p, None)
    print(json.dumps({{"marketplaces": [{{"name": "jstack", "root": mp["source"], "marketplaceSource": {{"sourceType": "local", "source": mp["source"]}}}}] if mp else []}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "add"]:
    save(mp_p, {{"source": args[3]}})
    print(json.dumps({{"marketplaceName": "jstack"}}))
    sys.exit(0)
if args[:3] == ["plugin", "marketplace", "remove"]:
    if mp_p.is_file():
        mp_p.unlink()
    save(inst_p, [x for x in load(inst_p, []) if not x["pluginId"].endswith(f"@{{args[3]}}")])
    sys.exit(0)
if args[:2] == ["plugin", "list"]:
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
            ("generic", ["--dest", str(export_dir)]),
        ]
        for h, extra in cases:
            r1 = run_cmd([str(JSTACK), "install", "--harness", h, *extra], cwd=biz_repo, env=self.env)
            self.assertEqual(r1.returncode, 0, f"{h} install failed: {r1.stdout}{r1.stderr}")
            self.assertIn("先读 `route` 技能", r1.stdout)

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
            self.assertIn("bug-fix: inherit-parent", here_text)
            self.assertIn("arena runners: inherit-parent\n", here_text)
            self.assertIn("可以自己合：无（都要用户点名）", here_text)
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

        # Generic self-contained portability: copy <dest>/route to a brand-new folder and run doctor there.
        relocated = self.iso.base / "moved-generic"
        relocated.mkdir()
        shutil.copytree(export_dir / "route", relocated / "route")
        gen_here = (relocated / "route/here.md").read_text(encoding="utf-8")
        self.assertIn("- `<pstack>`：upstream/pstack\n", gen_here)
        self.assertIn("- `<matt>`：upstream/matt\n", gen_here)
        d_moved = run_cmd([str(JSTACK), "doctor", "--harness", "generic", "--dest", str(relocated), "--json"], env=self.env)
        self.assertEqual(d_moved.returncode, 0, d_moved.stdout + d_moved.stderr)
        self.assertTrue(json.loads(d_moved.stdout)["here"]["ok"])

        # Business repo untouched.
        self.assertEqual(run_cmd(["git", "status", "--porcelain"], cwd=biz_repo).stdout.strip(), "")

        # Edit model tiers & self_merge in config.json and run `jstack update`: only here.md & model rules update.
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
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

        cc_here = Path(cc_doc_before["here"]["path"]).read_text(encoding="utf-8")
        self.assertIn("bug-fix: sonnet high", cc_here)
        self.assertIn("arena runners: opus xhigh, gemini-4-neon-xhigh", cc_here)
        self.assertIn("arena cross-judge pool: gemini-4-neon-xhigh", cc_here)
        self.assertIn("可以自己合：acme/web-ui（没列的都要用户点名）", cc_here)
        self.assertIn("任务系统 gitlab，领域文档 multi", cc_here)
        cc_rule = (self.iso.home / ".claude/rules/pstack-models.md").read_text(encoding="utf-8")
        self.assertIn("# defaults: 3", cc_rule)
        self.assertIn("bug-fix: sonnet high", cc_rule)
        cur_rule = (self.iso.home / ".cursor/rules/pstack-models.mdc").read_text(encoding="utf-8")
        self.assertIn("alwaysApply: true", cur_rule)
        self.assertIn("# defaults: 3", cur_rule)
        self.assertIn("bug-fix: claude-opus-5-5-high-fast", cur_rule)

        # Global doctor across all 7 registered harnesses passes.
        all_doc = run_cmd([str(JSTACK), "doctor", "--json"], env=self.env)
        self.assertEqual(all_doc.returncode, 0, all_doc.stdout + all_doc.stderr)
        self.assertEqual(set(json.loads(all_doc.stdout)["harnesses"].keys()), {"claude-code", "codex", "pi", "omp", "cursor", "opencode", "generic"})

        # Uninstall all 7 cleanly.
        for h, _ in cases:
            u = run_cmd([str(JSTACK), "uninstall", "--harness", h], env=self.env)
            self.assertEqual(u.returncode, 0, f"{h} uninstall failed: {u.stdout}{u.stderr}")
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

        res = run_cmd([str(JSTACK), "update"], env=self.env)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue((self.iso.home / ".cursor/plugins/local/jstack/skills/route/here.md").is_file())
        for untouched in (
            self.iso.home / ".claude",
            self.iso.home / ".codex",
            self.iso.home / ".pi",
            self.iso.home / ".omp",
            Path(self.env["OPENCODE_CONFIG_DIR"]),
        ):
            self.assertFalse(untouched.exists(), f"unexpected write to unlisted harness dir: {untouched}")

    def test_update_version_rollback_and_return_to_latest_main(self) -> None:
        # Build a standalone mini git repo of jstack with an origin remote and two tagged versions.
        origin = self.iso.base / "jstack-origin"
        origin.mkdir(parents=True)
        shutil.copy2(REPO / "jstack", origin / "jstack")
        (origin / "jstack").chmod(0o755)
        shutil.copy2(REPO / "jstack.json", origin / "jstack.json")
        shutil.copytree(REPO / "scripts", origin / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copytree(REPO / "skills", origin / "skills")
        (origin / ".gitignore").write_text("dist/\n", encoding="utf-8")
        ignore_fn = shutil.ignore_patterns("node_modules", "__pycache__", "*.pyc", ".DS_Store")
        shutil.copytree(REPO / "upstream/pstack", origin / "upstream/pstack", ignore=ignore_fn)
        shutil.copytree(REPO / "upstream/matt", origin / "upstream/matt", ignore=ignore_fn)

        run_cmd(["git", "init", "-qb", "main"], cwd=origin)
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
        run_cmd(["git", "clone", "-q", str(origin), str(clone)])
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
        run_cmd(["git", "clone", "-q", "-b", "v6.0.0-a", str(origin), str(tag_clone)])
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
        run_cmd(["git", "clone", "-q", "--depth", "1", "--single-branch", "-b", "v6.0.0-a", f"file://{origin}", str(shallow_clone)])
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
        res = run_cmd([bash_bin, str(REPO / "tests/bash32-compat.sh")], cwd=REPO, env={**self.env, "JSTACK_CONFIG": str(sentinel_cfg)})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(sentinel_cfg.read_text(encoding="utf-8"), payload)

    def test_user_owned_model_rules_and_modified_installed_files_are_protected(self) -> None:
        user_rule = self.iso.home / ".claude/rules/pstack-models.md"
        user_rule.parent.mkdir(parents=True, exist_ok=True)
        user_rule.write_text("# user custom models\nbug-fix: opus low\n", encoding="utf-8")

        r = run_cmd([str(JSTACK), "install", "--harness", "claude-code"], env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("保留原文件不覆盖", r.stdout)
        self.assertIn("-bug-fix: opus low", r.stdout)
        self.assertEqual(user_rule.read_text(encoding="utf-8"), "# user custom models\nbug-fix: opus low\n")

        u = run_cmd([str(JSTACK), "uninstall", "--harness", "claude-code"], env=self.env)
        self.assertEqual(u.returncode, 0, u.stderr)
        self.assertEqual(user_rule.read_text(encoding="utf-8"), "# user custom models\nbug-fix: opus low\n")

        # User hand-editing a jstack-generated pstack-models.mdc survives 2+ consecutive `jstack update` runs.
        run_cmd([str(JSTACK), "install", "--harness", "cursor"], env=self.env)
        cur_rule = self.iso.home / ".cursor/rules/pstack-models.mdc"
        edited_rule = cur_rule.read_text(encoding="utf-8").replace("bug-fix: inherit-parent", "bug-fix: user-custom-model high")
        cur_rule.write_text(edited_rule, encoding="utf-8")
        for _ in range(2):
            up_r = run_cmd([str(JSTACK), "update"], env=self.env)
            self.assertEqual(up_r.returncode, 0, up_r.stderr)
        self.assertIn("bug-fix: user-custom-model high", cur_rule.read_text(encoding="utf-8"))
        run_cmd([str(JSTACK), "uninstall", "--harness", "cursor"], env=self.env)
        self.assertTrue(cur_rule.is_file())

        # Failed install does not create/pollute config.json; generic protects extra user files under route/upstream/.
        fresh_cfg = self.iso.base / "clean-cfg.json"
        (self.iso.home / ".cursor/plugins/local/flow").mkdir(parents=True, exist_ok=True)
        bad_inst = run_cmd([str(JSTACK), "install", "--harness", "cursor"], env={**self.env, "JSTACK_CONFIG": str(fresh_cfg)})
        self.assertNotEqual(bad_inst.returncode, 0)
        self.assertFalse(fresh_cfg.exists())
        shutil.rmtree(self.iso.home / ".cursor/plugins/local/flow")

        g_exp = self.iso.base / "gen-safe"
        run_cmd([str(JSTACK), "install", "--harness", "generic", "--dest", str(g_exp)], env=self.env)
        (g_exp / "route/upstream/USER_NOTES.md").write_text("keep me\n", encoding="utf-8")
        bad_gu = run_cmd([str(JSTACK), "uninstall", "--harness", "generic"], env=self.env)
        self.assertNotEqual(bad_gu.returncode, 0)
        self.assertTrue((g_exp / "route/upstream/USER_NOTES.md").is_file())

        # Hand-modifying an installed file blocks overwrite and uninstall.
        run_cmd([str(JSTACK), "install", "--harness", "opencode"], env=self.env)
        tampered = Path(self.env["OPENCODE_CONFIG_DIR"]) / "skills/route/SKILL.md"
        tampered.write_text("user edit\n", encoding="utf-8")
        reinst = run_cmd([str(JSTACK), "install", "--harness", "opencode"], env=self.env)
        self.assertNotEqual(reinst.returncode, 0)
        self.assertIn("已改动", reinst.stderr)
        uninst = run_cmd([str(JSTACK), "uninstall", "--harness", "opencode"], env=self.env)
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
        pi_un = run_cmd([str(JSTACK), "uninstall", "--harness", "pi"], env=self.env)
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
