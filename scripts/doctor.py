#!/usr/bin/env python3
"""JStack v7 read-only harness doctor: reports install status, versions, and here.md path integrity."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from jstack_core import CoreError, JSTACK_VERSION, load_jstack_json, parse_source_picks, workflow_entries

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ("pstack", "matt", "jstack")
STANDARD_HARNESSES = ("claude-code", "codex", "pi", "omp", "cursor", "opencode", "agents")
SUPPORTED_HARNESSES = (*STANDARD_HARNESSES, "generic")


def _expected_plugin_skills(plugin: str) -> tuple[str, ...]:
    if plugin == "jstack":
        return ("route",)
    try:
        cfg = load_jstack_json(ROOT)
        picks = parse_source_picks(cfg, plugin)
    except CoreError:
        picks = ["*"]
    up_skills = ROOT / "upstream" / plugin / "skills"
    if not up_skills.is_dir():
        return ()
    names: list[str] = []
    for sm in sorted(up_skills.rglob("SKILL.md")):
        if not sm.is_file():
            continue
        rel = sm.relative_to(ROOT / "upstream" / plugin).as_posix()
        if picks != ["*"] and not any(rel == p or rel.startswith(p + "/") for p in picks):
            continue
        names.append(sm.parent.name)
    return tuple(names)


def _expected_opencode_agents() -> tuple[str, ...]:
    try:
        cfg = load_jstack_json(ROOT)
        picks = parse_source_picks(cfg, "pstack")
    except CoreError:
        picks = ["*"]
    up_agents = ROOT / "upstream/pstack/agents"
    if not up_agents.is_dir():
        return ()
    out: list[str] = []
    for af in sorted(up_agents.glob("*.md")):
        rel = af.relative_to(ROOT / "upstream/pstack").as_posix()
        if picks == ["*"] or any(rel == p or rel.startswith(p + "/") for p in picks):
            out.append(af.stem)
    return tuple(out)

STATE_LABELS = {
    "not_installed": "没装",
    "disk_readable": "磁盘可读",
    "discovered": "已装",
    "broken": "损坏",
}

REMOVED_FLAGS = {"--repo", "--updates", "--probe-mcp", "--no-fail"}

USAGE = """用法：
  jstack doctor [--harness <claude-code|codex|pi|omp|cursor|opencode|agents|generic>] [--dest <目录>] [--json]

说明：
  - 不传 --harness 时检查全部宿主（若 config.json 配了 generic 也一并检查）。
  - 逐个报告装了没、pstack/matt/jstack 的版本、以及 route/here.md 里的路径是否真实存在。
"""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_json_text(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve(strict=False)
    except (RuntimeError, OSError):
        return None


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _user_config_path() -> Path:
    if env_p := os.environ.get("JSTACK_CONFIG"):
        return Path(env_p)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "jstack/config.json"


def _opencode_config_dir(home: Path) -> Path:
    if val := os.environ.get("OPENCODE_CONFIG_DIR"):
        return Path(val)
    oc_bin = shutil.which("opencode")
    if oc_bin:
        try:
            proc = subprocess.run([oc_bin, "debug", "paths"], capture_output=True, text=True, timeout=10, check=False)
            if proc.returncode == 0:
                for ln in proc.stdout.splitlines():
                    parts = ln.strip().split(None, 1)
                    if len(parts) == 2 and parts[0] == "config":
                        return Path(parts[1].strip())
        except (OSError, subprocess.SubprocessError):
            pass
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (home / ".config")
    return base / "opencode"


def _manifest_version(plugin_dir: Path) -> str | None:
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", ".omp-plugin/plugin.json", "package.json"):
        data = _read_json(plugin_dir / rel)
        if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
            return data["version"]
    return None


def _receipt_version(receipt_path: Path) -> str | None:
    data = _read_json(receipt_path)
    if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
        return data["version"]
    return None


def _find_skill_files(base_dir: Path, *, ignore_top_dirs: set[str] | None = None) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not base_dir.is_dir():
        return found
    if (base_dir / "SKILL.md").is_file() and os.access(base_dir / "SKILL.md", os.R_OK):
        found[base_dir.name] = base_dir / "SKILL.md"
    sdir = base_dir / "skills"
    if sdir.is_dir():
        for sm in sorted(sdir.rglob("SKILL.md")):
            if ignore_top_dirs and any(part in ignore_top_dirs for part in sm.relative_to(base_dir).parts):
                continue
            if sm.is_file() and os.access(sm, os.R_OK):
                found[sm.parent.name] = sm
    return found


_TOML_PLUGIN_SECTION_RE = re.compile(r'^\[\s*plugins\s*\.\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_.@-]+))\s*\]\s*$')
_TOML_SECTION_RE = re.compile(r"^\[.*\]\s*$")
_TOML_ENABLED_RE = re.compile(r"^enabled\s*=\s*(true|false)\s*$", re.I)


def _codex_toml_plugin_states(codex_home: Path) -> dict[str, bool]:
    cfg_p = codex_home / "config.toml"
    if not cfg_p.is_file() or cfg_p.is_symlink():
        return {}
    try:
        raw = cfg_p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    states: dict[str, bool] = {}
    cur_pid: str | None = None
    for raw_ln in raw.splitlines():
        in_q: str | None = None
        esc = False
        clean_ln = raw_ln
        for idx, ch in enumerate(raw_ln):
            if esc:
                esc = False
                continue
            if in_q == '"' and ch == "\\":
                esc = True
                continue
            if ch in ('"', "'"):
                in_q = ch if in_q is None else (None if in_q == ch else in_q)
            elif ch == "#" and in_q is None:
                clean_ln = raw_ln[:idx]
                break
        ln = clean_ln.strip()
        if not ln:
            continue
        m_sec = _TOML_PLUGIN_SECTION_RE.match(ln)
        if m_sec:
            cur_pid = m_sec.group(1) or m_sec.group(2) or m_sec.group(3)
            if cur_pid is not None:
                states.setdefault(cur_pid, True)
            continue
        if _TOML_SECTION_RE.match(ln):
            cur_pid = None
            continue
        if cur_pid is not None:
            m_en = _TOML_ENABLED_RE.match(ln)
            if m_en:
                states[cur_pid] = (m_en.group(1).lower() == "true")
    return states


def _inspect_workflow_methods(harness: str, entries: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    workflow = workflow_entries(load_jstack_json(ROOT))
    missing: list[dict[str, str]] = []
    for task, src, rel in workflow:
        base = entries.get(src, {}).get("path")
        if not base:
            continue
        # Check bundled instructions without routing to individual playbooks.
        upstream = ROOT / "upstream" / src
        skill_dir = (upstream / rel).parent
        files = {rel}
        files.update(f.relative_to(upstream).as_posix() for f in skill_dir.rglob("*.md") if f.is_file())
        for path in sorted(files):
            target = Path(base) / path
            if not (target.is_file() and os.access(target, os.R_OK)):
                missing.append({
                    "harness": harness,
                    "task": task,
                    "plugin": src,
                    "use": f"{src}:{path}",
                    "path": str(target),
                })
    return missing


def _inspect_here_md(route_dir: Path | None, harness: str = "") -> dict[str, Any]:
    if route_dir is None or not route_dir.is_dir():
        return {"present": False, "ok": False, "path": None, "entries": {}, "missing_paths": [], "missing_workflow_files": []}
    here_path = route_dir / "here.md"
    if not here_path.is_file() or here_path.is_symlink():
        return {
            "present": False,
            "ok": False,
            "path": str(here_path),
            "entries": {},
            "missing_paths": [str(here_path)],
            "missing_workflow_files": [],
        }
    text = here_path.read_text(encoding="utf-8", errors="replace")
    adapter_rel = ""
    pstack_p = ""
    matt_p = ""
    for ln in text.splitlines():
        m_ad = re.match(r"^-\s*对照表：\s*(.+?)\s*$", ln)
        if m_ad:
            adapter_rel = m_ad.group(1)
        m_ps = re.match(r"^-\s*`<pstack>`：\s*(.+?)\s*$", ln)
        if m_ps:
            pstack_p = m_ps.group(1)
        m_mt = re.match(r"^-\s*`<matt>`：\s*(.+?)\s*$", ln)
        if m_mt:
            matt_p = m_mt.group(1)

    missing: list[str] = []
    entries: dict[str, dict[str, Any]] = {}
    if not adapter_rel:
        missing.append("对照表（未写入）")
    else:
        ap = Path(adapter_rel) if Path(adapter_rel).is_absolute() else (route_dir / adapter_rel)
        ex = ap.is_file()
        entries["adapter"] = {"path": str(ap), "raw": adapter_rel, "exists": ex}
        if not ex:
            missing.append(str(ap))
    for key, raw in (("pstack", pstack_p), ("matt", matt_p)):
        if not raw:
            missing.append(f"<{key}>（未写入）")
        else:
            dp = Path(raw) if Path(raw).is_absolute() else (route_dir / raw)
            ex = dp.is_dir() and (bool(_find_skill_files(dp)) or not _expected_plugin_skills(key))
            entries[key] = {"path": str(dp), "raw": raw, "exists": ex}
            if not ex:
                missing.append(str(dp))

    wf_missing = _inspect_workflow_methods(harness, entries) if not missing else []

    return {
        "present": True,
        "ok": len(missing) == 0 and len(wf_missing) == 0,
        "path": str(here_path),
        "entries": entries,
        "missing_paths": missing,
        "missing_workflow_files": wf_missing,
    }


def _inspect_plugin_dir(
    plugin: str,
    source: str,
    pdir: Path,
    *,
    active: bool,
    version_hint: str = "",
    reason: str = "",
    broken_force: bool = False,
    owned_by_jstack: bool = False,
) -> dict[str, Any]:
    ver = version_hint or _manifest_version(pdir) or "unknown"
    core_skills = _expected_plugin_skills(plugin)
    if broken_force:
        return {
            "source": source,
            "path": str(pdir),
            "version": ver,
            "active": False,
            "readable": False,
            "skills_readable": 0,
            "missing_core_skills": list(core_skills),
            "extra_skills": [],
            "reason": reason or "插件安装损坏",
        }
    skill_map = _find_skill_files(pdir, ignore_top_dirs={"upstream"} if plugin == "jstack" else None) if pdir.is_dir() else {}
    missing_core = [s for s in core_skills if s not in skill_map]
    extra_skills = sorted(set(skill_map) - set(core_skills)) if (owned_by_jstack and pdir.is_dir()) else []
    readable = bool(pdir.is_dir() and (not core_skills or (skill_map and not missing_core)) and not extra_skills)
    if not readable and not reason:
        if not pdir.is_dir():
            reason = "安装路径不存在"
        elif missing_core:
            reason = f"缺少核心技能：{', '.join(missing_core)}"
        elif extra_skills:
            reason = f"存在当前选集外残留技能（请运行 ./jstack update 同步）：{', '.join(extra_skills[:5])}"
        else:
            reason = "缺少技能文件"
    return {
        "source": source,
        "path": str(pdir),
        "version": ver,
        "active": active and readable,
        "readable": readable,
        "skills_readable": len(skill_map),
        "missing_core_skills": missing_core,
        "extra_skills": extra_skills,
        "reason": reason,
    }


def _has_external_symlink(plugin_dir: Path) -> str | None:
    root_real = _safe_resolve(plugin_dir)
    if root_real is None:
        return str(plugin_dir)
    for dp, dirs, files in os.walk(plugin_dir, followlinks=False):
        cur = Path(dp)
        for name in dirs + files:
            p = cur / name
            if p.is_symlink():
                tgt = _safe_resolve(p)
                if tgt is None or not _is_within(tgt, root_real):
                    return p.relative_to(plugin_dir).as_posix()
    return None


def _collect_claude(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    cli_ok = bool(shutil.which("claude"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    route_dir: Path | None = None

    inst_path = cfg_dir / "plugins/installed_plugins.json"
    settings_path = cfg_dir / "settings.json"
    cache_jstack = cfg_dir / "plugins/cache/jstack"
    receipts_dir = cfg_dir / "plugins/.jstack-receipts"

    settings_err: str | None = None
    enabled_map: dict[str, Any] = {}
    if settings_path.exists() or settings_path.is_symlink():
        st_data = _read_json(settings_path)
        if not isinstance(st_data, dict):
            settings_err = f"Claude Code settings.json 格式损坏或无效：{settings_path}"
        elif st_data.get("enabledPlugins") is not None:
            if not isinstance(st_data.get("enabledPlugins"), dict):
                settings_err = f"Claude Code settings.json 中 enabledPlugins 不是对象：{settings_path}"
            else:
                enabled_map = st_data["enabledPlugins"]

    inst_err: str | None = None
    plugins_map: dict[str, Any] = {}
    if inst_path.exists() or inst_path.is_symlink():
        inst = _read_json(inst_path)
        if not isinstance(inst, dict) or not isinstance(inst.get("plugins"), dict):
            inst_err = f"Claude Code installed_plugins.json 格式损坏或无效：{inst_path}"
        else:
            plugins_map = inst["plugins"]

    if inst_err is not None:
        for p in PLUGINS:
            cdir = cache_jstack / p
            sources[p].append(_inspect_plugin_dir(
                p, "claude-config-error:installed_plugins.json", cdir,
                active=False, broken_force=True, reason=inst_err,
            ))
        return cli_ok, sources, route_dir

    seen_plugins: set[str] = set()
    for pid, items in plugins_map.items():
        name, _, _ = str(pid).partition("@")
        if name not in sources:
            continue
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict) or it.get("scope") != "user":
                continue
            seen_plugins.add(name)
            ip = Path(str(it.get("installPath") or ""))
            if settings_err is not None:
                sources[name].append(_inspect_plugin_dir(
                    name, f"plugin:{pid}", ip,
                    active=False, broken_force=True,
                    version_hint=str(it.get("version") or ""),
                    reason=settings_err,
                ))
                continue
            disabled = enabled_map.get(str(pid)) is False
            entry = _inspect_plugin_dir(
                name, f"plugin:{pid}", ip,
                active=not disabled,
                version_hint=str(it.get("version") or ""),
                reason="已禁用" if disabled else "",
                owned_by_jstack=(str(pid).partition("@")[2] == "jstack"),
            )
            sources[name].append(entry)
            if name == "jstack" and entry["active"]:
                route_dir = ip / "skills/route"

    def _is_claude_orphaned(v: Path) -> bool:
        if v.is_symlink() or not v.is_dir():
            return False
        marker = v / ".orphaned_at"
        if marker.is_symlink() or not marker.is_file():
            return False
        try:
            return bool(re.fullmatch(r"\d{10,16}", marker.read_text(encoding="utf-8").strip()))
        except (OSError, UnicodeDecodeError):
            return False

    for p in PLUGINS:
        if p in seen_plugins:
            continue
        p_cache = cache_jstack / p
        v_dirs = [
            v for v in sorted(p_cache.iterdir())
            if (v.is_dir() or v.is_symlink()) and not _is_claude_orphaned(v)
        ] if p_cache.is_dir() else []
        has_rec = (receipts_dir / f"{p}.json").is_file()
        if v_dirs:
            for vd in v_dirs:
                if settings_err is not None:
                    sources[p].append(_inspect_plugin_dir(p, "claude-disk:settings-error", vd, active=False, broken_force=True, reason=settings_err))
                else:
                    sources[p].append(_inspect_plugin_dir(p, "claude-disk:unregistered", vd, active=False, reason="未在 installed_plugins.json 中登记", owned_by_jstack=True))
        elif has_rec:
            sources[p].append(_inspect_plugin_dir(p, "claude-receipt:unregistered", p_cache, active=False, broken_force=True, reason="存在 JStack 回执但未在 installed_plugins.json 或缓存中找到"))

    return cli_ok, sources, route_dir


def _collect_codex(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    cli_ok = bool(shutil.which("codex"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    route_dir: Path | None = None

    cache_root = codex_home / "plugins/cache"
    receipts_dir = codex_home / "plugins/.jstack-receipts"
    toml_states = _codex_toml_plugin_states(codex_home)

    mp_names: set[str] = set()
    if cache_root.is_dir():
        for mp_dir in sorted(cache_root.iterdir()):
            if mp_dir.is_dir() and any((mp_dir / p).is_dir() for p in PLUGINS):
                mp_names.add(mp_dir.name)
    if receipts_dir.is_dir() and any((receipts_dir / f"{p}.json").is_file() for p in PLUGINS):
        mp_names.add("jstack")
    for pid in toml_states:
        pname, _, mp = pid.partition("@")
        if pname in sources and mp:
            mp_names.add(mp)

    for mp_name in sorted(mp_names):
        mp_dir = cache_root / mp_name
        query_err: str | None = None
        reg_items: dict[str, dict[str, Any]] = {}
        if cli_ok:
            try:
                proc = subprocess.run(
                    ["codex", "plugin", "list", "--marketplace", mp_name, "--json"],
                    env={**os.environ, "CODEX_HOME": str(codex_home)},
                    text=True, capture_output=True, check=False, timeout=15,
                )
                if proc.returncode != 0:
                    detail = (proc.stderr or proc.stdout).strip()
                    query_err = f"Codex 插件查询失败（{detail or f'exit {proc.returncode}'}）"
                else:
                    data = _read_json_text(proc.stdout)
                    if not isinstance(data, dict) or not isinstance(data.get("installed"), list):
                        query_err = "Codex 插件查询返回无效 JSON"
                    else:
                        for it in data["installed"]:
                            if isinstance(it, dict):
                                pid = str(it.get("pluginId") or "")
                                name, _, mp = pid.partition("@")
                                if name in sources and (not mp or mp == mp_name):
                                    reg_items[name] = it
            except (OSError, subprocess.SubprocessError) as exc:
                query_err = f"Codex 插件查询异常（{exc}）"

        for p in PLUGINS:
            p_dir = mp_dir / p
            v_dirs = [v for v in sorted(p_dir.iterdir()) if v.is_dir() or v.is_symlink()] if p_dir.is_dir() else []
            pid = f"{p}@{mp_name}"
            has_receipt = (mp_name == "jstack" and (receipts_dir / f"{p}.json").is_file())
            toml_en = toml_states.get(pid)

            if query_err is not None:
                if v_dirs:
                    for v_dir in v_dirs:
                        sources[p].append(_inspect_plugin_dir(
                            p, f"codex-query-error:{mp_name}/{p}", v_dir,
                            active=False, broken_force=True, reason=query_err,
                        ))
                elif has_receipt or toml_en is not None:
                    sources[p].append(_inspect_plugin_dir(
                        p, f"codex-query-error:{mp_name}/{p}", p_dir,
                        active=False, broken_force=True, reason=query_err,
                    ))
                continue

            if not cli_ok:
                for v_dir in v_dirs:
                    sources[p].append(_inspect_plugin_dir(
                        p, f"codex-disk:no-cli", v_dir,
                        active=False, reason="未找到 codex CLI，无法核实插件启用状态",
                        owned_by_jstack=(mp_name == "jstack"),
                    ))
                continue

            reg_it = reg_items.get(p)
            if reg_it is not None:
                is_enabled = (
                    reg_it.get("installed") is not False
                    and reg_it.get("enabled") is not False
                    and toml_en is not False
                )
                if v_dirs:
                    for v_dir in v_dirs:
                        entry = _inspect_plugin_dir(
                            p, f"codex-cache:{mp_name}/{p}", v_dir,
                            active=is_enabled,
                            reason="已在 Codex 中禁用" if not is_enabled else "",
                            owned_by_jstack=(mp_name == "jstack"),
                        )
                        sources[p].append(entry)
                        if p == "jstack" and entry["active"]:
                            route_dir = v_dir / "skills/route"
                else:
                    sources[p].append(_inspect_plugin_dir(
                        p, f"codex-plugin:{pid}", p_dir,
                        active=is_enabled,
                        version_hint=str(reg_it.get("version") or ""),
                        owned_by_jstack=(mp_name == "jstack"),
                    ))
            else:
                if v_dirs:
                    for v_dir in v_dirs:
                        sources[p].append(_inspect_plugin_dir(
                            p, f"codex-disk:unregistered", v_dir,
                            active=False, reason="未在 Codex 插件列表中登记",
                            owned_by_jstack=(mp_name == "jstack"),
                        ))
                elif toml_en is True:
                    sources[p].append(_inspect_plugin_dir(
                        p, f"codex-config:{pid}", p_dir,
                        active=False, broken_force=True,
                        reason="config.toml 中仍启用但未在 Codex 插件列表或缓存中找到",
                    ))
    return cli_ok, sources, route_dir


def _collect_pi(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    agent_val = os.environ.get("PI_CODING_AGENT_DIR") or os.environ.get("PI_AGENT_DIR")
    agent_dir = Path(agent_val) if agent_val else home / ".pi/agent"
    cli_ok = bool(shutil.which("pi"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    settings_path = agent_dir / "settings.json"
    receipts_dir = agent_dir / "jstack/.receipts"
    route_dir: Path | None = None
    seen: set[Path] = set()

    if settings_path.exists() or settings_path.is_symlink():
        cfg = _read_json(settings_path)
        if not isinstance(cfg, dict) or (cfg.get("packages") is not None and not isinstance(cfg.get("packages"), list)):
            err_msg = f"Pi settings.json 格式损坏或 packages 字段不是数组：{settings_path}"
            for p in PLUGINS:
                cand = agent_dir / "jstack" / p
                if cand.exists() or cand.is_symlink() or (receipts_dir / f"{p}.json").is_file():
                    sources[p].append(_inspect_plugin_dir(p, "pi-config-error:settings.json", cand, active=False, broken_force=True, reason=err_msg))
            if not any(sources.values()):
                sources["jstack"].append(_inspect_plugin_dir("jstack", "pi-config-error:settings.json", agent_dir / "jstack/jstack", active=False, broken_force=True, reason=err_msg))
            return cli_ok, sources, route_dir
        pkgs = cfg.get("packages") or []
    else:
        pkgs = []

    for entry in pkgs:
        raw = entry if isinstance(entry, str) else (entry.get("source") if isinstance(entry, dict) and isinstance(entry.get("source"), str) else "")
        if not raw or raw.startswith(("npm:", "git:", "http://", "https://", "ssh://")):
            continue
        cand = Path(raw) if Path(raw).is_absolute() else (agent_dir / raw)
        rp = _safe_resolve(cand) or cand
        pkg_json = _read_json(cand / "package.json") if cand.is_dir() else None
        pkg_name = str(pkg_json.get("name") or "") if isinstance(pkg_json, dict) else ""
        plugin = pkg_name[len("jstack-"):] if pkg_name.startswith("jstack-") else (cand.name if cand.parent.name == "jstack" else "")
        if plugin in sources:
            seen.add(rp)
            is_jstack_pkg = pkg_name.startswith("jstack-") or cand.parent.name == "jstack"
            info = _inspect_plugin_dir(plugin, f"pi-package:{raw}", cand, active=True, owned_by_jstack=is_jstack_pkg)
            sources[plugin].append(info)
            if plugin == "jstack" and info["active"]:
                route_dir = cand / "skills/route"

    for p in PLUGINS:
        cand = agent_dir / "jstack" / p
        if (cand.is_dir() or cand.is_symlink()) and (_safe_resolve(cand) or cand) not in seen:
            sources[p].append(_inspect_plugin_dir(p, "pi-disk:unregistered", cand, active=False, reason="未在 settings.json 的 packages 中登记", owned_by_jstack=True))
    return cli_ok, sources, route_dir


def _collect_omp(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    pdir = Path(os.environ.get("OMP_PLUGINS_DIR") or home / ".omp/plugins")
    cli_ok = bool(shutil.which("omp"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    route_dir: Path | None = None

    cache_root = pdir / "cache/plugins"
    receipts_dir = pdir / ".jstack-receipts"
    nm_dir = pdir / "node_modules"
    lock_path = pdir / "omp-plugins.lock.json"

    cache_by_plugin: dict[str, list[tuple[str, str, Path]]] = {p: [] for p in PLUGINS}
    if cache_root.is_dir():
        for entry in sorted(cache_root.iterdir()):
            if (not entry.is_dir() and not entry.is_symlink()) or "___" not in entry.name:
                continue
            parts = entry.name.split("___")
            if len(parts) < 3:
                continue
            mp, name, ver = parts[0], parts[1], parts[-1]
            if name in cache_by_plugin:
                cache_by_plugin[name].append((mp, ver, entry))

    lock_err: str | None = None
    lock_plugins: dict[str, Any] = {}
    if lock_path.exists() or lock_path.is_symlink():
        ld = _read_json(lock_path)
        if not isinstance(ld, dict) or (ld.get("plugins") is not None and not isinstance(ld.get("plugins"), dict)):
            lock_err = f"OMP omp-plugins.lock.json 格式损坏或无效：{lock_path}"
        else:
            lock_plugins = ld.get("plugins") or {}

    has_footprint = (
        any(cache_by_plugin.values())
        or (receipts_dir.is_dir() and any((receipts_dir / f"{p}.json").is_file() for p in PLUGINS))
        or any(p in lock_plugins for p in PLUGINS)
        or (nm_dir.is_dir() and any((nm_dir / p).exists() or (nm_dir / p).is_symlink() for p in PLUGINS))
    )

    query_err: str | None = None
    reg_by_plugin: dict[str, list[tuple[str, Path, str]]] = {p: [] for p in PLUGINS}
    if cli_ok and (has_footprint or pdir.is_dir()):
        try:
            proc = subprocess.run(
                ["omp", "plugin", "list", "--json"],
                env={**os.environ, "OMP_PLUGINS_DIR": str(pdir)},
                text=True, capture_output=True, check=False, timeout=15,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()
                query_err = f"OMP 插件查询失败（{detail or f'exit {proc.returncode}'}）"
            else:
                data = _read_json_text(proc.stdout)
                if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
                    data = data[0]
                if not isinstance(data, dict) or not isinstance(data.get("marketplace"), list):
                    query_err = "OMP 插件查询返回无效 JSON"
                else:
                    for it in data["marketplace"]:
                        if not isinstance(it, dict):
                            continue
                        pid = str(it.get("id") or "")
                        name, _, _ = pid.partition("@")
                        if name not in reg_by_plugin:
                            continue
                        entries = it.get("entries") if isinstance(it.get("entries"), list) else [it]
                        for e in entries:
                            if not isinstance(e, dict) or e.get("scope") != "user":
                                continue
                            reg_by_plugin[name].append((pid, Path(str(e.get("installPath") or "")), str(e.get("version") or "")))
        except (OSError, subprocess.SubprocessError) as exc:
            query_err = f"OMP 插件查询异常（{exc}）"

    for p in PLUGINS:
        c_items = cache_by_plugin[p]
        has_rec = (receipts_dir / f"{p}.json").is_file()
        link_p = nm_dir / p
        has_link = link_p.exists() or link_p.is_symlink()
        in_lock = p in lock_plugins

        if query_err is not None:
            if c_items:
                for mp, ver, entry in c_items:
                    sources[p].append(_inspect_plugin_dir(p, f"omp-query-error:{mp}/{p}", entry, active=False, broken_force=True, version_hint=ver, reason=query_err))
            elif has_rec or has_link or in_lock:
                sources[p].append(_inspect_plugin_dir(p, f"omp-query-error:{p}", pdir / "cache/plugins" / p, active=False, broken_force=True, reason=query_err))
            continue

        if not cli_ok:
            for mp, ver, entry in c_items:
                sources[p].append(_inspect_plugin_dir(p, f"omp-disk:no-cli", entry, active=False, version_hint=ver, reason="未找到 omp CLI，无法核实插件启用状态", owned_by_jstack=(mp == "jstack")))
            continue

        regs = reg_by_plugin[p]
        if regs:
            for pid, ip, ver in regs:
                if lock_err is not None:
                    sources[p].append(_inspect_plugin_dir(p, f"omp-plugin:{pid}", ip, active=False, broken_force=True, version_hint=ver, reason=lock_err))
                    continue
                lock_ent = lock_plugins.get(p)
                disabled = isinstance(lock_ent, dict) and lock_ent.get("enabled") is False
                # Check node_modules/<p> runtime symlink when OMP uses lock/node_modules
                link_broken = False
                link_reason = ""
                if has_link:
                    if not link_p.exists() or (_safe_resolve(link_p) != _safe_resolve(ip)):
                        link_broken = True
                        link_reason = f"node_modules/{p} 运行时软链悬空或指向其它目录"
                elif lock_path.exists() or nm_dir.is_dir():
                    link_broken = True
                    link_reason = f"缺少 node_modules/{p} 运行时软链"

                if link_broken:
                    sources[p].append(_inspect_plugin_dir(p, f"omp-plugin:{pid}", ip, active=False, broken_force=True, version_hint=ver, reason=link_reason))
                    continue
                info = _inspect_plugin_dir(
                    p, f"omp-plugin:{pid}", ip,
                    active=not disabled,
                    version_hint=ver,
                    reason="已在 OMP 中禁用" if disabled else "",
                    owned_by_jstack=(str(pid).partition("@")[2] == "jstack"),
                )
                sources[p].append(info)
                if p == "jstack" and info["active"]:
                    route_dir = ip / "skills/route"
        else:
            if c_items:
                for mp, ver, entry in c_items:
                    sources[p].append(_inspect_plugin_dir(p, f"omp-disk:unregistered", entry, active=False, version_hint=ver, reason="未在 OMP 插件列表中登记", owned_by_jstack=(mp == "jstack")))
            elif has_rec or has_link or (isinstance(lock_plugins.get(p), dict) and lock_plugins[p].get("enabled") is not False):
                sources[p].append(_inspect_plugin_dir(p, f"omp-orphan:{p}", pdir / "cache/plugins" / p, active=False, broken_force=True, reason=lock_err or "存在残留配置或软链但未在 OMP 插件列表中登记"))

    return cli_ok, sources, route_dir


def _collect_cursor(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    if env_dir := os.environ.get("CURSOR_PLUGINS_DIR"):
        pdir = Path(env_dir)
    else:
        cursor_home = Path(os.environ.get("CURSOR_HOME") or home / ".cursor")
        pdir = cursor_home / "plugins"
    cli_ok = bool(shutil.which("cursor") or Path("/Applications/Cursor.app").is_dir())
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    local_dir = pdir / "local"
    route_dir: Path | None = None

    for p in PLUGINS:
        cand = local_dir / p
        if cand.is_symlink():
            sources[p].append(_inspect_plugin_dir(p, "cursor-local:symlink", cand, active=False, broken_force=True, reason="外部符号链接被 Cursor 本地加载器拒绝"))
        elif cand.is_dir():
            bad_sym = _has_external_symlink(cand)
            if bad_sym is not None:
                sources[p].append(_inspect_plugin_dir(p, "cursor-local:inner-symlink", cand, active=False, broken_force=True, reason=f"内部存在越界符号链接：{bad_sym}"))
            elif not (cand / ".cursor-plugin/plugin.json").is_file():
                sources[p].append(_inspect_plugin_dir(p, "cursor-local", cand, active=False, reason="缺少 .cursor-plugin/plugin.json"))
            else:
                has_cur_rec = (pdir / ".jstack-receipts" / f"{p}.json").is_file()
                info = _inspect_plugin_dir(p, "cursor-local", cand, active=True, owned_by_jstack=has_cur_rec)
                sources[p].append(info)
                if p == "jstack" and info["active"]:
                    route_dir = cand / "skills/route"
    return cli_ok, sources, route_dir


def _collect_opencode(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    oc_cfg = _opencode_config_dir(home)
    cli_ok = bool(shutil.which("opencode"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    receipts_dir = oc_cfg / "jstack/.receipts"
    mapping = {
        "pstack": oc_cfg / "jstack/pstack",
        "matt": oc_cfg / "jstack/matt",
        "jstack": oc_cfg / "skills/route",
    }
    route_dir: Path | None = None
    for p, cand in mapping.items():
        if not cand.exists() and not cand.is_symlink():
            continue
        if cand.is_symlink():
            sources[p].append(_inspect_plugin_dir(p, f"opencode:symlink", cand, active=False, broken_force=True, reason="安装目录是符号链接"))
            continue
        ver = _receipt_version(receipts_dir / f"{p}.json") or _manifest_version(cand) or (JSTACK_VERSION if p == "jstack" else "unknown")
        reason = ""
        broken_agents = False
        if p == "pstack":
            missing_agents = [n for n in _expected_opencode_agents() if not (oc_cfg / "agents" / f"{n}.md").is_file()]
            if missing_agents:
                broken_agents = True
                reason = f"缺少 agents：{', '.join(missing_agents)}"
        oc_owned = p in ("pstack", "matt") or (receipts_dir / "jstack.json").is_file()
        info = _inspect_plugin_dir(p, f"opencode:{cand}", cand, active=True, version_hint=ver, reason=reason, broken_force=broken_agents, owned_by_jstack=oc_owned)
        sources[p].append(info)
        if p == "jstack" and info["active"]:
            route_dir = cand
    return cli_ok, sources, route_dir


def _agents_home_dir(home: Path) -> Path:
    if val := os.environ.get("AGENTS_HOME"):
        return Path(val)
    return home / ".agents"


def _collect_agents(home: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    ag_home = _agents_home_dir(home)
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    jstack_base = ag_home / "jstack"
    receipts_dir = jstack_base / ".receipts"
    skills_dir = ag_home / "skills"
    docs_link = ag_home / "docs"
    mapping = {
        "pstack": jstack_base / "pstack",
        "matt": jstack_base / "matt",
        "jstack": jstack_base / "route",
    }

    cfg_data = _read_json(_user_config_path())
    registered_in_cfg = isinstance(cfg_data, dict) and isinstance(cfg_data.get("harnesses"), dict) and ("agents" in cfg_data["harnesses"])

    ag_is_dir = ag_home.is_dir()
    links_by_plugin: dict[str, list[str]] = {p: [] for p in PLUGINS}
    if ag_is_dir and skills_dir.is_dir() and not skills_dir.is_symlink():
        jbase_resolved = _safe_resolve(jstack_base)
        for entry in sorted(skills_dir.iterdir()):
            if not entry.is_symlink():
                continue
            raw_tgt = os.readlink(entry).replace("\\", "/")
            resolved_tgt = _safe_resolve(entry)
            if raw_tgt.startswith("../jstack/pstack/") or (jbase_resolved and resolved_tgt and _is_within(resolved_tgt, jbase_resolved / "pstack")):
                links_by_plugin["pstack"].append(entry.name)
            elif raw_tgt.startswith("../jstack/matt/") or (jbase_resolved and resolved_tgt and _is_within(resolved_tgt, jbase_resolved / "matt")):
                links_by_plugin["matt"].append(entry.name)
            elif raw_tgt == "../jstack/route" or raw_tgt.startswith("../jstack/route/") or (jbase_resolved and resolved_tgt and _is_within(resolved_tgt, jbase_resolved / "route")):
                links_by_plugin["jstack"].append(entry.name)

    has_docs_footprint = (
        ag_is_dir
        and os.path.lexists(docs_link)
        and docs_link.is_symlink()
        and os.readlink(docs_link).replace("\\", "/") == "jstack/pstack/docs"
    )
    has_footprint = (
        registered_in_cfg
        or (ag_is_dir and os.path.lexists(jstack_base))
        or any(links_by_plugin.values())
        or has_docs_footprint
    )
    if not has_footprint:
        return True, sources, None

    if ag_home.parent.is_symlink():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:symlink-parent", cand, active=False, broken_force=True, reason=f"Agents 父目录是符号链接：{ag_home.parent}"))
        return True, sources, None

    if ag_home.is_symlink():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:symlink", cand, active=False, broken_force=True, reason=f"Agents 目录是符号链接：{ag_home}"))
        return True, sources, None

    if ag_home.exists() and not ag_home.is_dir():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:not-dir", cand, active=False, broken_force=True, reason=f"Agents 路径不是普通目录：{ag_home}"))
        return True, sources, None

    if jstack_base.is_symlink():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:symlink", cand, active=False, broken_force=True, reason=f"Agents jstack 目录是符号链接：{jstack_base}"))
        return True, sources, None

    if jstack_base.exists() and not jstack_base.is_dir():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:not-dir", cand, active=False, broken_force=True, reason=f"Agents jstack 路径不是普通目录：{jstack_base}"))
        return True, sources, None

    if skills_dir.is_symlink():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:symlink", cand, active=False, broken_force=True, reason=f"Agents skills 目录是符号链接：{skills_dir}"))
        return True, sources, None

    if skills_dir.exists() and not skills_dir.is_dir():
        for p, cand in mapping.items():
            sources[p].append(_inspect_plugin_dir(p, "agents:not-dir", cand, active=False, broken_force=True, reason=f"Agents skills 路径不是普通目录：{skills_dir}"))
        return True, sources, None

    route_dir: Path | None = None
    for p, cand in mapping.items():
        rec_obj = _read_json(receipts_dir / f"{p}.json")
        has_rec = isinstance(rec_obj, dict)
        if not cand.exists() and not cand.is_symlink() and not has_rec and not links_by_plugin[p]:
            continue
        if cand.is_symlink():
            sources[p].append(_inspect_plugin_dir(p, "agents:symlink", cand, active=False, broken_force=True, reason="安装目录是符号链接"))
            continue
        ver = (rec_obj.get("version") if (has_rec and isinstance(rec_obj.get("version"), str) and rec_obj["version"]) else None) or _manifest_version(cand) or (JSTACK_VERSION if p == "jstack" else "unknown")
        info = _inspect_plugin_dir(p, f"agents:{cand}", cand, active=True, version_hint=ver, owned_by_jstack=True)
        if not info["readable"]:
            sources[p].append(info)
            continue

        cand_skills = _find_skill_files(cand)
        bad_links: list[str] = []
        for sname, sm_path in sorted(cand_skills.items()):
            lp = skills_dir / sname
            if p == "jstack":
                want_rel_tgt = "../jstack/route"
            else:
                want_rel_tgt = f"../jstack/{p}/{sm_path.parent.relative_to(cand).as_posix()}"
            if not lp.is_symlink():
                bad_links.append(sname)
            elif os.readlink(lp).replace("\\", "/") != want_rel_tgt or not (lp / "SKILL.md").is_file():
                bad_links.append(sname)
        for sname in links_by_plugin[p]:
            if sname not in cand_skills and sname not in bad_links:
                bad_links.append(sname)

        if p == "pstack" and has_rec and rec_obj.get("docs_link") == "jstack/pstack/docs":
            if not docs_link.is_symlink() or os.readlink(docs_link).replace("\\", "/") != "jstack/pstack/docs" or not (docs_link / "harness/claude-code.md").is_file():
                bad_links.append("../docs")

        if bad_links:
            sources[p].append(_inspect_plugin_dir(
                p, f"agents:{cand}", cand, active=False, version_hint=ver,
                broken_force=True, reason=f"~/.agents/skills 软链缺失或损坏：{', '.join(bad_links[:5])}",
            ))
            continue

        sources[p].append(info)
        if p == "jstack" and info["active"]:
            route_dir = cand
    return True, sources, route_dir


def _collect_generic(dest_dir: Path) -> tuple[bool, dict[str, list[dict[str, Any]]], Path | None]:
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    receipts_dir = dest_dir / ".jstack-receipts"
    route_cand = dest_dir / "route"
    mapping = {
        "pstack": route_cand / "upstream/pstack",
        "matt": route_cand / "upstream/matt",
        "jstack": route_cand,
    }
    route_dir: Path | None = None
    for p, cand in mapping.items():
        if not cand.exists() and not cand.is_symlink():
            continue
        if cand.is_symlink():
            sources[p].append(_inspect_plugin_dir(p, "generic:symlink", cand, active=False, broken_force=True, reason="导出目录是符号链接"))
            continue
        ver = _receipt_version(receipts_dir / f"{p}.json") or _manifest_version(cand) or (JSTACK_VERSION if p == "jstack" else "unknown")
        info = _inspect_plugin_dir(p, f"generic:{cand}", cand, active=True, version_hint=ver, owned_by_jstack=True)
        sources[p].append(info)
        if p == "jstack" and info["active"]:
            route_dir = cand
    return True, sources, route_dir


def _validate_user_config_file(cfg_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if cfg_path.is_symlink():
        return None, f"配置文件是符号链接，拒绝读取：{cfg_path}"
    if not cfg_path.exists():
        return None, None
    data = _read_json(cfg_path)
    if not isinstance(data, dict):
        return None, f"配置文件格式无效：{cfg_path}"
    h_map = data.get("harnesses")
    if h_map is not None:
        if not isinstance(h_map, dict):
            return None, f"{cfg_path} 中 harnesses 必须是 JSON 对象"
        for h_name, h_val in h_map.items():
            if h_name not in SUPPORTED_HARNESSES:
                return None, f"{cfg_path} 中包含未知宿主：{h_name}"
            if not isinstance(h_val, dict):
                return None, f"{cfg_path} 中 harnesses.{h_name} 必须是 JSON 对象"
            if h_name == "generic" and h_val.get("dest") is not None and not isinstance(h_val.get("dest"), str):
                return None, f"{cfg_path} 中 harnesses.generic.dest 必须是字符串"
    return data, None


def check_one_harness(harness: str, *, dest_override: str | None = None) -> tuple[int, dict[str, Any]]:
    if harness not in SUPPORTED_HARNESSES:
        return 1, {
            "ok": False,
            "harness": harness,
            "status": "unknown_harness",
            "diagnostics": [{"code": "UNKNOWN_HARNESS", "severity": "error", "message": f"未知宿主：{harness}（可选：{', '.join(SUPPORTED_HARNESSES)}）"}],
        }

    home = Path.home()
    if harness == "claude-code":
        cli_ok, raw_sources, route_dir = _collect_claude(home)
    elif harness == "codex":
        cli_ok, raw_sources, route_dir = _collect_codex(home)
    elif harness == "pi":
        cli_ok, raw_sources, route_dir = _collect_pi(home)
    elif harness == "omp":
        cli_ok, raw_sources, route_dir = _collect_omp(home)
    elif harness == "cursor":
        cli_ok, raw_sources, route_dir = _collect_cursor(home)
    elif harness == "opencode":
        cli_ok, raw_sources, route_dir = _collect_opencode(home)
    elif harness == "agents":
        cli_ok, raw_sources, route_dir = _collect_agents(home)
    else:
        if dest_override is not None:
            raw_dest = dest_override.strip()
            if not raw_dest:
                return 1, {
                    "ok": False,
                    "harness": "generic",
                    "status": "missing_dest",
                    "diagnostics": [{"code": "MISSING_DEST", "severity": "error", "message": "--dest 目录路径不能为空"}],
                }
        else:
            cfg_path = _user_config_path()
            user_cfg, cfg_err = _validate_user_config_file(cfg_path)
            if cfg_err is not None:
                return 1, {
                    "ok": False,
                    "harness": "generic",
                    "status": "invalid_config",
                    "diagnostics": [{"code": "INVALID_CONFIG", "severity": "error", "message": cfg_err}],
                }
            cfg_dest = ((user_cfg.get("harnesses") or {}).get("generic") or {}).get("dest") if isinstance(user_cfg, dict) else None
            raw_dest = (cfg_dest or "").strip()
            if not raw_dest:
                return 1, {
                    "ok": False,
                    "harness": "generic",
                    "status": "missing_dest",
                    "diagnostics": [{"code": "MISSING_DEST", "severity": "error", "message": "检查 generic 需传 --dest <目录> 或先在 config.json 中安装登记"}],
                }
        cli_ok, raw_sources, route_dir = _collect_generic(Path(raw_dest).expanduser())

    plugins_report: dict[str, Any] = {}
    diagnostics: list[dict[str, Any]] = []
    ok = True
    installed_count = 0

    for p in PLUGINS:
        srcs = raw_sources[p]
        active = [s for s in srcs if s["active"]]
        readable = [s for s in srcs if s["readable"]]
        broken = [s for s in srcs if not s["readable"]]
        conflict = len(active) > 1

        for b in broken:
            ok = False
            diagnostics.append({"code": "PLUGIN_BROKEN", "severity": "error", "plugin": p, "message": f"{harness} 中 {p} 安装损坏：{b['reason']}"})
        if conflict:
            ok = False
            diagnostics.append({"code": "SOURCE_CONFLICT", "severity": "error", "plugin": p, "message": f"{harness} 中 {p} 存在多份激活来源"})

        if not srcs:
            state = "not_installed"
            ver = None
        elif active:
            state = "discovered"
            ver = "unknown" if conflict else active[0]["version"]
            installed_count += 1
        elif readable:
            state = "disk_readable"
            ver = readable[0]["version"]
            ok = False
            diagnostics.append({
                "code": "PLUGIN_INACTIVE",
                "severity": "error",
                "plugin": p,
                "message": f"{harness} 中 {p} 未激活或缺少宿主清单：{readable[0]['reason'] or '未启用'}",
            })
        else:
            state = "broken"
            ver = srcs[0]["version"]

        plugins_report[p] = {
            "state": state,
            "state_label": STATE_LABELS[state],
            "version": ver,
            "conflict": conflict,
            "sources": srcs,
        }

    here_info = _inspect_here_md(route_dir, harness)
    if 0 < installed_count < len(PLUGINS):
        ok = False
        missing_p = [p for p in PLUGINS if plugins_report[p]["state"] != "discovered"]
        diagnostics.append({"code": "PARTIAL_INSTALL", "severity": "error", "plugin": None, "message": f"{harness} 仅安装了部分插件，缺少：{', '.join(missing_p)}"})

    if installed_count > 0 and not here_info["ok"]:
        ok = False
        if here_info.get("missing_paths") or not here_info.get("present"):
            miss = ", ".join(here_info["missing_paths"]) or str(here_info["path"])
            diagnostics.append({"code": "HERE_BROKEN", "severity": "error", "plugin": "jstack", "message": f"{harness} 的 here.md 缺失或路径不存在：{miss}"})
        for wm in here_info.get("missing_workflow_files") or []:
            diagnostics.append({
                "code": "WORKFLOW_FILE_MISSING",
                "severity": "error",
                "plugin": wm["plugin"],
                "harness": wm["harness"],
                "task": wm["task"],
                "path": wm["path"],
                "message": f"{harness} 技能索引中「{wm['task']}」所需文件缺失：{wm['path']}",
            })

    overall = (
        "not_installed" if all(plugins_report[p]["state"] == "not_installed" for p in PLUGINS)
        else ("ok" if ok and installed_count == len(PLUGINS) else "issues_found")
    )
    if harness == "agents" and installed_count > 0:
        codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
        codex_toml = _codex_toml_plugin_states(codex_home)
        has_codex_jstack = (
            (codex_home / "plugins/cache/jstack").is_dir()
            or (codex_home / "plugins/.jstack-receipts/jstack.json").is_file()
            or any(codex_toml.get(f"{p}@jstack") is True for p in PLUGINS)
        )
        if has_codex_jstack:
            diagnostics.append({
                "code": "CODEX_AGENTS_OVERLAP",
                "severity": "warning",
                "plugin": None,
                "message": "提示：检测到同时安装了 codex 与 agents 个人宿主，Codex 会同时加载插件缓存与 ~/.agents/skills/ 导致技能重复；仅需单份时可运行 ./jstack uninstall --harness codex",
            })
    return (0 if ok else 1), {
        "ok": ok,
        "harness": harness,
        "status": overall,
        "cli_present": cli_ok,
        "plugins": plugins_report,
        "here": here_info,
        "diagnostics": diagnostics,
    }


def _render_one_human(rep: dict[str, Any]) -> str:
    h = rep["harness"]
    if rep["status"] in ("unknown_harness", "missing_dest", "invalid_config"):
        return "\n".join(f"jstack: {d['message']}" for d in rep.get("diagnostics", []))

    cli_tag = "CLI ✓" if rep.get("cli_present") else "CLI ✗"
    if rep["status"] == "not_installed":
        return f"- {h}（{cli_tag}）：未安装"

    p_parts = []
    for p in PLUGINS:
        info = rep["plugins"][p]
        v = info["version"] or "—"
        p_parts.append(f"{p}={info['state_label']}({v})")
    here = rep["here"]
    if here["ok"]:
        here_tag = "here.md 路径齐全 ✓"
    elif not here["present"]:
        here_tag = "here.md 缺失 ✗"
    elif here.get("missing_paths"):
        here_tag = f"here.md 路径缺失 ✗ ({', '.join(here['missing_paths'])})"
    else:
        here_tag = "技能文件缺失 ✗"

    lines = [f"- {h}（{cli_tag}）：{'，'.join(p_parts)} | {here_tag}"]
    for d in rep.get("diagnostics", []):
        mark = "?" if d.get("severity") == "warning" else "!"
        lines.append(f"  {mark} [{d['code']}] {d['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(a in ("-h", "--help", "help") for a in args):
        print(USAGE, end="")
        return 0

    harness_arg: str | None = None
    dest_arg: str | None = None
    as_json = False
    i = 0
    while i < len(args):
        tok = args[i]
        flag = tok.split("=", 1)[0]
        if flag in REMOVED_FLAGS:
            print(f"jstack: v6 已移除参数 {flag}。\n{USAGE}", file=sys.stderr)
            return 1
        if tok == "--harness":
            if i + 1 >= len(args):
                print(f"jstack: --harness 后必须指定宿主名称\n{USAGE}", file=sys.stderr)
                return 1
            harness_arg = args[i + 1]
            i += 2
        elif tok.startswith("--harness="):
            harness_arg = tok.split("=", 1)[1]
            i += 1
        elif tok == "--dest":
            if i + 1 >= len(args):
                print(f"jstack: --dest 后必须指定目录\n{USAGE}", file=sys.stderr)
                return 1
            dest_arg = args[i + 1]
            i += 2
        elif tok.startswith("--dest="):
            dest_arg = tok.split("=", 1)[1]
            i += 1
        elif tok == "--json":
            as_json = True
            i += 1
        else:
            print(f"jstack: 未知参数：{tok}\n{USAGE}", file=sys.stderr)
            return 1

    try:
        if harness_arg is not None:
            rc, rep = check_one_harness(harness_arg, dest_override=dest_arg)
            if as_json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(_render_one_human(rep))
            return rc

        if dest_arg is not None:
            print(f"jstack: --dest 需配合 --harness generic 使用\n{USAGE}", file=sys.stderr)
            return 1

        targets = list(STANDARD_HARNESSES)
        cfg_path = _user_config_path()
        ucfg, cfg_err = _validate_user_config_file(cfg_path)
        if cfg_err is not None:
            if as_json:
                print(json.dumps({"ok": False, "error": cfg_err, "harnesses": {}}, ensure_ascii=False, indent=2))
            else:
                print(f"jstack: {cfg_err}", file=sys.stderr)
            return 1
        if isinstance(ucfg, dict) and "generic" in (ucfg.get("harnesses") or {}):
            targets.append("generic")

        overall_rc = 0
        reports: dict[str, Any] = {}
        lines: list[str] = []
        for h in targets:
            rc, rep = check_one_harness(h)
            if rc != 0:
                overall_rc = 1
            reports[h] = rep
            lines.append(_render_one_human(rep))

        if as_json:
            print(json.dumps({"ok": overall_rc == 0, "harnesses": reports}, ensure_ascii=False, indent=2))
        else:
            print("\n".join(lines))
        return overall_rc
    except BrokenPipeError:
        return 141
    except (OSError, CoreError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": f"检查失败：{exc}", "harnesses": {}}, ensure_ascii=False, indent=2))
        else:
            print(f"jstack: 检查失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
