#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ("pstack", "spec", "flow")


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _manifest_version(plugin_dir: Path) -> str | None:
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", ".omp-plugin/plugin.json"):
        data = _read_json(plugin_dir / rel)
        if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
            return data["version"]
    return None


def _is_stale(harness: str, plugin: str, version: str) -> bool:
    exp = _manifest_version(ROOT / "plugins" / ("pstack-cursor" if harness == "cursor" and plugin == "pstack" else plugin))
    return bool(exp and version != exp)


def _find_repo_root() -> Path | None:
    d = Path(os.environ.get("JSTACK_REPO") or Path.cwd())
    if not d.is_dir():
        return None
    d = d.resolve()
    while not ((d / ".jstack/config.json").is_file() or (d / ".git").exists()):
        if d.parent == d:
            return None
        d = d.parent
    return d


def _adr_watermark(repo: Path, config_mod) -> str | None:
    adr_rel, adr_max = config_mod.adr_settings(repo)
    if Path(adr_rel).is_absolute():
        return None
    target = (repo / adr_rel).resolve(strict=False)
    try:
        target.relative_to(repo)
    except ValueError:
        return None
    if not target.is_dir():
        return None
    skip = {"readme.md", "template.md", "index.md"}
    active = [p for p in target.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".md" and p.name.lower() not in skip]
    if len(active) <= adr_max:
        return None
    clean = adr_rel.rstrip("/")
    return f"! 活跃 ADR 水位提醒：{clean} 下有 {len(active)} 篇活跃 ADR（阈值 {adr_max}），建议将已取代或陈旧的早期 ADR 移入 {clean}/archive/（保持免冲突文件名，无需维护集中式 INDEX.md）"


def _collect_rows(repo: Path | None) -> list[tuple[str, str, str, str, str, str, int, int]]:
    rows: list[tuple[str, str, str, str, str, str, int, int]] = []
    home = Path.home()
    try:
        proc = subprocess.run(["claude", "plugin", "list", "--json"], text=True, capture_output=True, check=False, timeout=15)
        items = json.loads(proc.stdout) if proc.returncode == 0 and proc.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError):
        items = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not str(it.get("id") or "").endswith("@jstack"):
            continue
        plugin, scope, version = str(it["id"]).rsplit("@", 1)[0], str(it.get("scope") or ""), str(it.get("version") or "")
        fold, proj = str(it.get("folderVersion") or ""), str(it.get("projectPath") or "")
        stale = int(bool(fold and fold != version))
        try:
            inrepo = int(bool(repo is not None and scope == "project" and proj and Path(proj).resolve() == repo))
        except OSError:
            inrepo = 0
        src = str(it.get("readFromFolder") or "marketplace:jstack") + (f" project:{proj}" if proj else "")
        rows.append(("claude-code", scope, plugin, version, str(it.get("installPath") or ""), src, inrepo, stale))

    pi_agent, seen_pi = Path(os.environ.get("PI_AGENT_DIR") or home / ".pi/agent"), set()

    def add_pi_tree(pkg_dir: Path) -> None:
        if not pkg_dir.is_dir():
            return
        try:
            pkg = pkg_dir.resolve()
        except OSError:
            return
        pkg_json = _read_json(pkg / "package.json")
        if not isinstance(pkg_json, dict) or pkg_json.get("name") != "jstack" or pkg in seen_pi:
            return
        seen_pi.add(pkg)
        for plugin in PLUGINS:
            pdir = pkg / "plugins" / plugin
            if pdir.is_dir():
                v = _manifest_version(pdir) or (pkg_json.get("version") if isinstance(pkg_json.get("version"), str) else None) or "-"
                rows.append(("pi", "package", plugin, v, str(pdir), f"path:{pkg}", 0, int(_is_stale("pi", plugin, v))))

    add_pi_tree(pi_agent / "npm/node_modules/jstack")
    pi_cfg = _read_json(pi_agent / "settings.json")
    for entry in (pi_cfg.get("packages") if isinstance(pi_cfg, dict) and isinstance(pi_cfg.get("packages"), list) else []):
        if isinstance(entry, str) and entry and not entry.startswith("npm:"):
            add_pi_tree(Path(entry) if Path(entry).is_absolute() else pi_agent / entry)

    for pdir in sorted((Path(os.environ.get("OMP_PLUGINS_DIR") or home / ".omp/plugins") / "cache/plugins").glob("jstack___*")):
        parts = pdir.name.split("___")
        if not pdir.is_dir() or len(parts) < 3 or not parts[1] or not parts[-1]:
            continue
        plugin, version = parts[1], parts[-1]
        stale, src, ext = int(_is_stale("omp", plugin, version)), "omp-cache", home / ".omp/agent/extensions/jstack-flow-gates.ts"
        if plugin == "flow" and ext.is_file():
            target = ""
            for line in ext.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("export { default } from "):
                    try:
                        target = json.loads(line[len("export { default } from "):].rstrip(";"))
                    except ValueError:
                        target = ""
                    break
            tpath = Path(target) if target and Path(target).is_absolute() else (ext.parent / target if target else None)
            fold = _manifest_version(tpath.parent.parent) if tpath else None
            if not tpath or not tpath.is_file() or not fold or fold != version:
                stale, src = 1, f"omp-cache extension:{fold or 'unknown'}"
        rows.append(("omp", "cache", plugin, version, str(pdir), src, 0, stale))

    for pdir in sorted((Path(os.environ.get("CURSOR_PLUGINS_DIR") or home / ".cursor/plugins") / "local").glob("*")):
        if pdir.is_dir() and (v := _manifest_version(pdir)):
            rows.append(("cursor", "local", pdir.name, v, str(pdir), "cursor-local", 0, int(_is_stale("cursor", pdir.name, v))))

    for pdir in sorted((Path(os.environ.get("CODEX_HOME") or home / ".codex") / "plugins/cache/jstack").glob("*/*")):
        if pdir.is_dir():
            plugin, v = pdir.parent.name, _manifest_version(pdir) or "unknown"
            rows.append(("codex", "cache", plugin, v, str(pdir), "codex-cache", 0, int(_is_stale("codex", plugin, v))))

    if repo is not None:
        jdir = repo / ".jstack"; vplugins = jdir / "vendor/plugins"
        if not jdir.is_symlink() and not (jdir / "vendor").is_symlink() and not vplugins.is_symlink() and vplugins.is_dir():
            for pdir in sorted(vplugins.iterdir()):
                if not pdir.is_symlink() and pdir.is_dir() and (v := _manifest_version(pdir)):
                    rows.append(("vendor", "project", pdir.name, v, str(pdir), "vendor", 1, 0))
        elif not jdir.is_symlink() and not (jdir / "lock.json").is_symlink() and (jdir / "lock.json").is_file():
            lock_doc = _read_json(jdir / "lock.json")
            for plugin in (lock_doc.get("plugins") if isinstance(lock_doc, dict) and isinstance(lock_doc.get("plugins"), dict) else {}):
                rows.append(("vendor", "project", str(plugin), "missing", str(vplugins / str(plugin)), "vendor", 1, 0))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--json", action="store_true"); parser.add_argument("--no-fail", action="store_true")
    parser.add_argument("--updates", action="store_true"); parser.add_argument("--repo")
    args, extra = parser.parse_known_args(argv)
    if extra:
        print(f"jstack: 未知参数：{extra[0]}（用法：./jstack doctor [--json] [--no-fail] [--updates] [--repo <dir>]）", file=sys.stderr); return 1
    if args.updates and args.json:
        print("jstack: --updates 和 --json 不能同时用", file=sys.stderr); return 1
    if args.repo is not None:
        if not Path(args.repo).is_dir():
            print(f"jstack: --repo 指向的目录不存在：{args.repo}", file=sys.stderr); return 1
        repo: Path | None = Path(args.repo).resolve()
    else:
        repo = _find_repo_root()

    pi_mod, cfg_mod = _load_mod("jstack_project_install", ROOT / "scripts/project-install.py"), _load_mod("jstack_flow_config", ROOT / "src/flow/skills/route/config.py")
    rows, rc, has_lock, lock_plugins = _collect_rows(repo), 0, False, {}
    if repo is not None:
        try:
            pi_mod.doctor(repo, ROOT, pi_mod.full_inventory())
        except (pi_mod.ProjectError, OSError, KeyError, TypeError, ValueError) as exc:
            print(f"jstack: {exc}", file=sys.stderr); rc = 1
        lock_file = repo / ".jstack/lock.json"
        if not (repo / ".jstack").is_symlink() and not lock_file.is_symlink() and lock_file.is_file():
            has_lock = True; doc = _read_json(lock_file)
            if isinstance(doc, dict) and isinstance(doc.get("plugins"), dict): lock_plugins = doc["plugins"]

    final_rows: list[tuple[str, str, str, str, str, str, str]] = []
    for h, scope, plugin, version, path, src, inrepo, stale in sorted(rows, key=lambda r: (r[0], r[1], r[2])):
        if stale == 1: lock_cell = "stale"
        elif inrepo != 1: lock_cell = "-"
        elif not has_lock: lock_cell = "no-lock"
        else:
            val = lock_plugins.get(plugin)
            lockver = val.get("version") if isinstance(val, dict) else val
            lock_cell = "missing" if not isinstance(lockver, str) or not lockver else (f"drift {version}!={lockver}" if lockver != version else "ok")
        final_rows.append((h, scope, plugin, version, path, src, lock_cell))

    drift = sum(1 for r in final_rows if r[6].split()[0] in ("drift", "missing", "stale"))
    stale_n = sum(1 for r in final_rows if r[6] == "stale")
    if drift: rc = 1
    home = Path.home()
    if not args.json:
        old_models = [str(f) for f in (home / ".claude/rules/pstack-models.md", home / ".cursor/rules/pstack-models.mdc", home / ".omp/agent/rules/pstack-models.md") if f.is_file()]
        for f in (home / ".omp/agent/config.yml", home / ".pi/agent/AGENTS.md"):
            if f.is_file() and "jstack:models" in f.read_text(encoding="utf-8", errors="ignore"): old_models.append(f"{f}（jstack:models 块）")
        if old_models: print(f"! 这些文件由旧版 jstack models 生成，已不再更新，可手动清理：{', '.join(old_models)}", file=sys.stderr)
        cfg = _read_json(repo / ".jstack/config.json") if repo is not None else None
        if isinstance(cfg, dict) and ("must_stop" in cfg or "must_stop_enabled" in cfg):
            print("! 仓库配置里的 must-stop 已停用（#138）：删掉 must_stop / must_stop_enabled，命令权限交给 harness 与资源侧；接线见 docs/harness/permissions.md", file=sys.stderr)
    if repo is not None and (msg := _adr_watermark(repo, cfg_mod)): print(msg, file=sys.stderr)

    if args.json:
        keys = ("harness", "scope", "plugin", "version", "path", "source", "lock")
        print(json.dumps([dict(zip(keys, r)) for r in final_rows], ensure_ascii=False, indent=2))
        if stale_n: print(f"! {stale_n} 条安装的记录与构建版本或对应扩展不一致；Claude Desktop 从缓存加载", file=sys.stderr)
        if drift: print(f"! {drift} 条安装有版本漂移或与 lock 不一致", file=sys.stderr)
    elif not final_rows: print("没有发现 jstack 安装。")
    else:
        table = [("HARNESS", "SCOPE", "PLUGIN", "VERSION", "PATH", "SOURCE", "LOCK"), *final_rows]
        widths = [max(len(row[i]) for row in table) for i in range(6)]
        for row in table: print("  ".join(row[i].ljust(widths[i]) for i in range(6)) + "  " + row[6])
        print(f"\n共 {len(final_rows)} 条安装：{drift} 条与源目录或 lock 不一致（其中 {stale_n} 条记录版本落后于源目录）。")

    if rc != 0 and args.no_fail: print("! 有版本漂移或 lock 不一致；--no-fail 下不返回失败。", file=sys.stderr); rc = 0
    if args.updates:
        if repo is None: print("jstack: --updates 需要在 Git 仓库里运行，或传 --repo", file=sys.stderr); return 1
        _load_mod("jstack_updates", ROOT / "scripts/updates.py").check(ROOT, repo, False)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
