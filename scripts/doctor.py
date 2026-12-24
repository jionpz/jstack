#!/usr/bin/env python3
"""JStack v5 dual-mode offline read-only doctor (--repo | --harness)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ("flow", "spec", "pstack")
SUPPORTED_HARNESSES = ("claude-code", "pi", "omp", "cursor", "codex")
PLUGIN_CORE_SKILLS: dict[str, tuple[str, ...]] = {
    "flow": ("route", "verify", "archive"),
    "spec": (
        "grill-with-docs", "to-spec", "to-tickets", "wayfinder", "handoff",
        "grilling", "domain-modeling", "research", "prototype", "setup-matt-pocock-skills",
    ),
    "pstack": ("poteto-mode",),
}
STATE_LABELS = {
    "not_installed": "没装",
    "disk_readable": "磁盘可读",
    "discovered": "已在宿主目录发现",
    "broken": "安装损坏",
}
EXTERNAL_SCHEMES = {"http", "https", "mailto", "tel", "data"}
REMOVED_FLAGS = {"--updates", "--probe-mcp", "--no-fail"}

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)+?\1")
INLINE_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^>\n]+)>|([^\s)\"']+))(?:\s+[\"'][^\"']*[\"'])?\s*\)")
REF_LINK_RE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?")
AT_INCLUDE_RE = re.compile(r"^@([^\s]+)")
SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")

USAGE = """用法：
  jstack doctor --repo <dir> [--json]
  jstack doctor --harness <claude-code|pi|omp|cursor|codex> [--json]

说明：
  - --repo 与 --harness 互斥，均为只读、离线检查，不执行文档内命令，也不触发付费模型运行。
  - --repo 缺少根 AGENTS.md 时报告“未采用”（退出码 0）。
  - --harness 分开报告“没装”“磁盘可读”“已在宿主目录发现”“运行未验证（未知）”。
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


def _manifest_version(plugin_dir: Path) -> str | None:
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", ".omp-plugin/plugin.json", "package.json"):
        data = _read_json(plugin_dir / rel)
        if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
            return data["version"]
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


def _symlink_hop_status(path: Path, repo_root: Path, *, max_hops: int = 40) -> str:
    """Resolve path component-by-component, rejecting any '..' or symlink hop outside repo_root."""
    root_real = _safe_resolve(repo_root)
    if root_real is None:
        return "loop"

    # Normalize the starting path itself without collapsing '..' past root_real.
    cur = _safe_resolve(path.parent)
    if cur is None:
        return "loop"
    if not _is_within(cur, root_real):
        return "escape"

    pending: list[str] = [path.name]
    seen_symlinks: dict[Path, int] = {}
    hops = 0

    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            nxt = cur.parent
            if not _is_within(nxt, root_real):
                return "escape"
            cur = nxt
            continue
        cand = cur / part
        if cand.is_symlink():
            hops += 1
            if hops > max_hops or seen_symlinks.get(cand, 0) >= 2:
                return "loop"
            seen_symlinks[cand] = seen_symlinks.get(cand, 0) + 1
            try:
                raw_target = os.readlink(cand)
            except OSError:
                return "loop"
            if os.path.isabs(raw_target):
                tgt = Path(raw_target)
                if ".." not in tgt.parts:
                    # Resolve OS prefix symlinks (e.g. macOS /var -> /private/var) on the parent dir only.
                    tgt_parent_real = _safe_resolve(tgt.parent)
                    if tgt_parent_real is None:
                        return "loop"
                    if not _is_within(tgt_parent_real, root_real):
                        return "escape"
                    cur = tgt_parent_real
                    pending = [tgt.name] + pending
                else:
                    # Walk absolute path with '..' explicitly from root_real if prefix matches.
                    root_prefix_parts = root_real.parts
                    raw_parent_parts = tgt.parts
                    if not _is_within(Path(os.path.normpath(str(tgt))), root_real):
                        # Check if macOS symlinked prefix (e.g. /var -> /private/var) still escapes on '..'.
                        return "escape"
                    if raw_parent_parts[:len(root_prefix_parts)] == root_prefix_parts:
                        cur = root_real
                        pending = list(raw_parent_parts[len(root_prefix_parts):]) + pending
                    else:
                        return "escape"
            else:
                pending = list(Path(raw_target).parts) + pending
            continue
        cur = cand
        if not _is_within(cur, root_real):
            return "escape"

    return "ok" if _is_within(cur, root_real) else "escape"


def _symlink_path_status(base_dir: Path, raw_rel: str, repo_root: Path) -> str:
    """Returns 'ok', 'escape', or 'loop' across every intermediate prefix component."""
    root_real = _safe_resolve(repo_root)
    cur = _safe_resolve(base_dir)
    if root_real is None or cur is None:
        return "loop"
    if not _is_within(cur, root_real):
        return "escape"
    for part in Path(raw_rel).parts:
        if part in ("", "."):
            continue
        if part == "..":
            nxt = cur.parent
            if not _is_within(nxt, root_real):
                return "escape"
            cur = nxt
            continue
        cand = cur / part
        st = _symlink_hop_status(cand, root_real)
        if st != "ok":
            return st
        resolved = _safe_resolve(cand)
        if resolved is None:
            return "loop"
        if not _is_within(resolved, root_real):
            return "escape"
        cur = resolved
    return "ok"


def _find_skill_files(plugin_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    sdir = plugin_dir / "skills"
    if not sdir.is_dir():
        return found
    for sm in sorted(sdir.rglob("SKILL.md")):
        if sm.is_file() and os.access(sm, os.R_OK):
            found[sm.parent.name] = sm
    return found


def _skill_explicit_only(skill_file: Path, harness: str) -> bool:
    if harness == "codex":
        oy = skill_file.parent / "agents/openai.yaml"
        if oy.is_file():
            try:
                return bool(re.search(r"^\s*allow_implicit_invocation\s*:\s*false\b", oy.read_text(encoding="utf-8", errors="ignore"), re.M))
            except OSError:
                return False
        return False
    try:
        lines = skill_file.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return False
    if not lines or lines[0].strip() != "---":
        return False
    for ln in lines[1:40]:
        if ln.strip() == "---":
            break
        if re.match(r"^\s*disable-model-invocation\s*:\s*true\b", ln):
            return True
    return False


# ---- Mode 1: --repo <dir> ----
def _extract_doc_targets(text: str, *, allow_at_include: bool) -> list[tuple[int, str]]:
    targets: list[tuple[int, str]] = []
    in_fence: tuple[str, int] | None = None
    for lineno, line in enumerate(text.splitlines(), 1):
        mf = FENCE_RE.match(line)
        if mf:
            tok = mf.group(1)
            if in_fence is None:
                in_fence = (tok[0], len(tok))
            elif tok[0] == in_fence[0] and len(tok) >= in_fence[1] and not line[mf.end():].strip():
                in_fence = None
            continue
        if in_fence is not None:
            continue
        clean = INLINE_CODE_RE.sub("", line)
        found_on_line = False
        for m in INLINE_LINK_RE.finditer(clean):
            tgt = (m.group(1) or m.group(2) or "").strip()
            if tgt:
                targets.append((lineno, tgt))
                found_on_line = True
        if not found_on_line:
            mr = REF_LINK_RE.match(clean)
            if mr:
                targets.append((lineno, mr.group(1).strip()))
        if allow_at_include:
            ma = AT_INCLUDE_RE.match(clean.strip())
            if ma:
                inc = ma.group(1).strip()
                if inc.endswith((".md", ".mdc")) or "/" in inc:
                    targets.append((lineno, inc))
    return targets


def check_repo(repo_arg: str) -> tuple[int, dict[str, Any]]:
    t0 = time.monotonic()
    raw_dir = Path(repo_arg)
    if not raw_dir.is_dir():
        return 1, {
            "schema_version": "3.0",
            "mode": "repo",
            "ok": False,
            "repo": repo_arg,
            "status": "invalid_repo",
            "label": "目录不存在",
            "diagnostics": [{"code": "REPO_NOT_FOUND", "severity": "error", "file": None, "line": None, "target": repo_arg, "message": f"--repo 指向的目录不存在：{repo_arg}"}],
            "timing_ms": round((time.monotonic() - t0) * 1000, 2),
        }

    repo_root = raw_dir.resolve()
    entry_path = repo_root / "AGENTS.md"
    diagnostics: list[dict[str, Any]] = []

    if entry_path.is_symlink():
        hop = _symlink_hop_status(entry_path, repo_root)
        if hop == "escape":
            diagnostics.append({"code": "ENTRY_ESCAPES_REPO", "severity": "error", "file": "AGENTS.md", "line": None, "target": os.readlink(entry_path), "message": "根入口 AGENTS.md 是越出仓库根目录的符号链接"})
            return 1, {"schema_version": "3.0", "mode": "repo", "ok": False, "repo": str(repo_root), "status": "broken_entry", "label": "入口损坏", "entry": "AGENTS.md", "checked_files": [], "checked_links": 0, "external_links_skipped": 0, "diagnostics": diagnostics, "timing_ms": round((time.monotonic() - t0) * 1000, 2)}
        if hop == "loop" or not entry_path.is_file() or not os.access(entry_path, os.R_OK):
            diagnostics.append({"code": "BROKEN_ENTRY", "severity": "error", "file": "AGENTS.md", "line": None, "target": os.readlink(entry_path), "message": "根入口 AGENTS.md 符号链接失效、循环或不可读"})
            return 1, {"schema_version": "3.0", "mode": "repo", "ok": False, "repo": str(repo_root), "status": "broken_entry", "label": "入口损坏", "entry": "AGENTS.md", "checked_files": [], "checked_links": 0, "external_links_skipped": 0, "diagnostics": diagnostics, "timing_ms": round((time.monotonic() - t0) * 1000, 2)}
    elif not entry_path.exists():
        return 0, {
            "schema_version": "3.0",
            "mode": "repo",
            "ok": True,
            "repo": str(repo_root),
            "status": "not_adopted",
            "label": "未采用",
            "entry": None,
            "checked_files": [],
            "checked_links": 0,
            "external_links_skipped": 0,
            "diagnostics": [],
            "timing_ms": round((time.monotonic() - t0) * 1000, 2),
        }
    elif not entry_path.is_file() or not os.access(entry_path, os.R_OK):
        diagnostics.append({"code": "BROKEN_ENTRY", "severity": "error", "file": "AGENTS.md", "line": None, "target": "AGENTS.md", "message": "根入口 AGENTS.md 不是可读的普通文件"})
        return 1, {"schema_version": "3.0", "mode": "repo", "ok": False, "repo": str(repo_root), "status": "broken_entry", "label": "入口损坏", "entry": "AGENTS.md", "checked_files": [], "checked_links": 0, "external_links_skipped": 0, "diagnostics": diagnostics, "timing_ms": round((time.monotonic() - t0) * 1000, 2)}

    queue: list[Path] = [entry_path]
    claude_md = repo_root / "CLAUDE.md"
    if claude_md.exists() or claude_md.is_symlink():
        queue.append(claude_md)
    cursor_rules = repo_root / ".cursor/rules"
    if cursor_rules.is_symlink():
        hop = _symlink_hop_status(cursor_rules, repo_root)
        if hop == "escape":
            diagnostics.append({"code": "LINK_ESCAPES_REPO", "severity": "error", "file": ".cursor/rules", "line": None, "target": os.readlink(cursor_rules), "message": ".cursor/rules 符号链接越出仓库根目录"})
        elif hop == "loop" or not cursor_rules.is_dir():
            diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": ".cursor/rules", "line": None, "target": os.readlink(cursor_rules), "message": ".cursor/rules 符号链接失效或循环"})
    elif cursor_rules.is_dir():
        for rp in sorted(cursor_rules.iterdir()):
            if rp.suffix.lower() in (".md", ".mdc") and (rp.is_file() or rp.is_symlink()):
                queue.append(rp)

    visited: set[Path] = set()
    checked_files: list[str] = []
    checked_links = 0
    external_skipped = 0

    while queue:
        cur = queue.pop(0)
        cur_rel = cur.relative_to(repo_root).as_posix() if _is_within(cur, repo_root) else str(cur)
        hop = _symlink_hop_status(cur, repo_root)
        if hop == "escape":
            diagnostics.append({"code": "LINK_ESCAPES_REPO", "severity": "error", "file": cur_rel, "line": None, "target": cur_rel, "message": f"入口或规则文件越出仓库根目录：{cur_rel}"})
            continue
        resolved = _safe_resolve(cur)
        if hop == "loop" or resolved is None:
            diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": cur_rel, "line": None, "target": cur_rel, "message": f"入口或规则文件存在符号链接循环：{cur_rel}"})
            continue
        if not _is_within(resolved, repo_root):
            diagnostics.append({"code": "LINK_ESCAPES_REPO", "severity": "error", "file": cur_rel, "line": None, "target": cur_rel, "message": f"入口或规则文件越出仓库根目录：{cur_rel}"})
            continue
        if resolved in visited:
            continue
        if not cur.is_file() or not os.access(cur, os.R_OK):
            diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": cur_rel, "line": None, "target": cur_rel, "message": f"入口或规则文件不可读：{cur_rel}"})
            continue
        visited.add(resolved)
        checked_files.append(resolved.relative_to(repo_root).as_posix())
        try:
            content = cur.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": cur_rel, "line": None, "target": cur_rel, "message": f"读取失败：{exc}"})
            continue

        allow_at = cur.name == "CLAUDE.md" and cur.parent == repo_root
        for lineno, raw_target in _extract_doc_targets(content, allow_at_include=allow_at):
            if raw_target.startswith("#"):
                continue
            ms = SCHEME_RE.match(raw_target)
            if ms:
                scheme = ms.group(1).lower()
                if scheme in EXTERNAL_SCHEMES:
                    external_skipped += 1
                    continue
                if scheme == "file":
                    diagnostics.append({"code": "LINK_ESCAPES_REPO", "severity": "error", "file": cur_rel, "line": lineno, "target": raw_target, "message": f"禁止在仓内文档中使用 file:// 链接：{raw_target}"})
                    continue
                external_skipped += 1
                continue

            path_part = unquote(raw_target.split("#", 1)[0].split("?", 1)[0])
            if not path_part:
                continue
            checked_links += 1
            if Path(path_part).is_absolute():
                diagnostics.append({"code": "LINK_ESCAPES_REPO", "severity": "error", "file": cur_rel, "line": lineno, "target": raw_target, "message": f"绝对路径链接越出仓内相对链接范围：{raw_target}"})
                continue

            pstatus = _symlink_path_status(resolved.parent, path_part, repo_root)
            if pstatus == "escape":
                diagnostics.append({"code": "LINK_ESCAPES_REPO", "severity": "error", "file": cur_rel, "line": lineno, "target": raw_target, "message": f"相对链接越出仓库根目录：{raw_target}"})
                continue
            if pstatus == "loop":
                diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": cur_rel, "line": lineno, "target": raw_target, "message": f"相对链接存在符号链接循环：{raw_target}"})
                continue

            cand = resolved.parent / path_part
            if not cand.exists() or not (cand.is_file() or cand.is_dir()) or not os.access(cand, os.R_OK):
                diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": cur_rel, "line": lineno, "target": raw_target, "message": f"仓内链接目标不存在或不可读：{raw_target}"})
                continue

            cand_resolved = _safe_resolve(cand)
            if cand_resolved is None:
                diagnostics.append({"code": "BROKEN_REPO_LINK", "severity": "error", "file": cur_rel, "line": lineno, "target": raw_target, "message": f"仓内链接存在符号链接循环：{raw_target}"})
                continue
            if cand_resolved.is_file() and cand_resolved.suffix.lower() in (".md", ".mdc") and cand_resolved not in visited:
                queue.append(cand_resolved)

    ok = not any(d["severity"] == "error" for d in diagnostics)
    return (0 if ok else 1), {
        "schema_version": "3.0",
        "mode": "repo",
        "ok": ok,
        "repo": str(repo_root),
        "status": "adopted_ok" if ok else "broken_links",
        "label": "自足入口正常" if ok else "存在断链或越界链接",
        "entry": "AGENTS.md",
        "checked_files": checked_files,
        "checked_links": checked_links,
        "external_links_skipped": external_skipped,
        "diagnostics": diagnostics,
        "timing_ms": round((time.monotonic() - t0) * 1000, 2),
    }


# ---- Mode 2: --harness <harness> ----
def _add_personal_skill_conflicts(dirs: list[tuple[str, Path]], plugin: str, sources: list[dict[str, Any]], harness: str) -> None:
    core = set(PLUGIN_CORE_SKILLS[plugin])
    seen_paths: set[Path] = set()
    for label, base in dirs:
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if entry.name not in core:
                continue
            sm = entry / "SKILL.md"
            rp = _safe_resolve(entry) or entry
            if rp in seen_paths:
                continue
            seen_paths.add(rp)
            readable = sm.is_file() and os.access(sm, os.R_OK)
            sources.append({
                "source": f"{label}:{entry.name}",
                "path": str(entry),
                "version": "unknown",
                "active": readable,
                "readable": readable,
                "kind": "personal-skill",
                "skill_name": entry.name,
                "competing": True,
                "skills_readable": 1 if readable else 0,
                "catalog_visible_skills": 0 if (not readable or _skill_explicit_only(sm, harness)) else 1,
                "explicit_only_skills": 1 if (readable and _skill_explicit_only(sm, harness)) else 0,
                "missing_core_skills": [],
                "reason": "" if readable else "技能目录存在但 SKILL.md 不可读",
            })


def _inspect_plugin_dir_source(plugin: str, source: str, pdir: Path, *, harness: str, active: bool, version_hint: str = "", reason: str = "", external_symlink_error: bool = False) -> dict[str, Any]:
    ver = version_hint or _manifest_version(pdir) or "unknown"
    if external_symlink_error:
        return {
            "source": source,
            "path": str(pdir),
            "version": ver,
            "active": False,
            "readable": False,
            "kind": "plugin",
            "competing": False,
            "skills_readable": 0,
            "catalog_visible_skills": 0,
            "explicit_only_skills": 0,
            "missing_core_skills": list(PLUGIN_CORE_SKILLS[plugin]),
            "reason": reason or "外部符号链接被宿主本地加载器拒绝",
        }
    skill_map = _find_skill_files(pdir) if pdir.is_dir() else {}
    missing_core = [s for s in PLUGIN_CORE_SKILLS[plugin] if s not in skill_map]
    vis = sum(1 for sm in skill_map.values() if not _skill_explicit_only(sm, harness))
    exp = len(skill_map) - vis
    readable = bool(pdir.is_dir() and not missing_core)
    if not readable and not reason:
        reason = f"缺少可读核心技能：{', '.join(missing_core)}" if pdir.is_dir() else "安装路径不存在"
    return {
        "source": source,
        "path": str(pdir),
        "version": ver,
        "active": active and readable,
        "readable": readable,
        "kind": "plugin",
        "competing": True,
        "skills_readable": len(skill_map),
        "catalog_visible_skills": vis,
        "explicit_only_skills": exp,
        "missing_core_skills": missing_core,
        "reason": reason,
    }


def _collect_claude_sources(home: Path) -> tuple[bool, dict[str, Any], dict[str, list[dict[str, Any]]]]:
    cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    cli_ok = bool(shutil.which("claude"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    settings = _read_json(cfg_dir / "settings.json")
    enabled_map = settings.get("enabledPlugins", {}) if isinstance(settings, dict) and isinstance(settings.get("enabledPlugins"), dict) else {}

    seen_ids: dict[tuple[str, str, str], dict[str, Any]] = {}
    inst = _read_json(cfg_dir / "plugins/installed_plugins.json")
    if isinstance(inst, dict) and isinstance(inst.get("plugins"), dict):
        for pid, items in inst["plugins"].items():
            name, _, mp = str(pid).partition("@")
            target_p = "spec" if name == "mattpocock-skills" else name
            if target_p not in sources:
                continue
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict) or it.get("scope") != "user":
                    continue
                ip = Path(str(it.get("installPath") or ""))
                rp = str(_safe_resolve(ip) or ip)
                ver = str(it.get("version") or "")
                disabled = enabled_map.get(str(pid)) is False
                key = (target_p, str(pid), rp)
                entry = _inspect_plugin_dir_source(
                    target_p, f"plugin:{pid}", ip, harness="claude-code",
                    active=not disabled, version_hint=ver,
                    reason="已在 settings.json 中禁用" if disabled else "",
                )
                seen_ids[key] = entry
                sources[target_p].append(entry)

    if cli_ok:
        try:
            proc = subprocess.run(["claude", "plugin", "list", "--json"], env={**os.environ, "CLAUDE_CONFIG_DIR": str(cfg_dir)}, text=True, capture_output=True, check=False, timeout=15)
            items = _read_json_text(proc.stdout) if proc.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            items = None
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict) or it.get("scope") != "user":
                continue
            pid = str(it.get("id") or "")
            name, _, _ = pid.partition("@")
            target_p = "spec" if name == "mattpocock-skills" else name
            if target_p not in sources:
                continue
            ip = Path(str(it.get("installPath") or ""))
            rp = str(_safe_resolve(ip) or ip)
            key = (target_p, pid, rp)
            disabled = enabled_map.get(pid) is False or it.get("enabled") is False
            if key in seen_ids:
                if disabled:
                    seen_ids[key]["active"] = False
                    seen_ids[key]["reason"] = seen_ids[key]["reason"] or "已在 CLI 列表中禁用"
                continue
            entry = _inspect_plugin_dir_source(
                target_p, f"plugin:{pid}", ip, harness="claude-code",
                active=not disabled, version_hint=str(it.get("version") or ""),
                reason="已禁用" if disabled else "",
            )
            seen_ids[key] = entry
            sources[target_p].append(entry)

    for p in PLUGINS:
        _add_personal_skill_conflicts([("user-skills", cfg_dir / "skills")], p, sources[p], "claude-code")

    delegation = {"status": "supported", "label": "宿主支持原生子代理（本次运行未验证）", "runtime_verified": False}
    return cli_ok, delegation, sources


def _collect_pi_sources(home: Path) -> tuple[bool, dict[str, Any], dict[str, list[dict[str, Any]]]]:
    agent_val = os.environ.get("PI_CODING_AGENT_DIR") or os.environ.get("PI_AGENT_DIR")
    agent_dir = Path(agent_val) if agent_val else home / ".pi/agent"
    cli_ok = bool(shutil.which("pi"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    cfg = _read_json(agent_dir / "settings.json")
    pkgs = cfg.get("packages", []) if isinstance(cfg, dict) and isinstance(cfg.get("packages"), list) else []
    has_subagents = any(isinstance(x, str) and "@tintinweb/pi-subagents" in x for x in pkgs)

    seen_dirs: set[Path] = set()
    for entry in pkgs:
        if not isinstance(entry, str) or not entry or entry.startswith(("npm:", "git:", "http://", "https://", "ssh://")):
            continue
        cand = Path(entry) if Path(entry).is_absolute() else (agent_dir / entry)
        rp = _safe_resolve(cand) or cand
        pkg_json = _read_json(cand / "package.json") if cand.is_dir() else None
        pkg_name = str(pkg_json.get("name") or "") if isinstance(pkg_json, dict) else ""
        if pkg_name in ("jstack-flow", "jstack-spec", "jstack-pstack"):
            plugin = pkg_name.split("-", 1)[1]
            seen_dirs.add(rp)
            sources[plugin].append(_inspect_plugin_dir_source(plugin, f"pi-package:{entry}", cand, harness="pi", active=True))
        elif pkg_name == "jstack" and cand.is_dir():
            seen_dirs.add(rp)
            for plugin in PLUGINS:
                pdir = cand / "plugins" / plugin
                if pdir.is_dir():
                    sources[plugin].append(_inspect_plugin_dir_source(plugin, f"pi-monorepo:{entry}", pdir, harness="pi", active=True))
        elif cand.parent.name == "jstack" and cand.name in PLUGINS:
            seen_dirs.add(rp)
            sources[cand.name].append(_inspect_plugin_dir_source(cand.name, f"pi-package:{entry}", cand, harness="pi", active=True, reason="路径已登记在 settings.json 但目录无效或缺少 manifest" if not cand.is_dir() else ""))

    for plugin in PLUGINS:
        cand = agent_dir / "jstack" / plugin
        if (cand.is_dir() or cand.is_symlink()) and (_safe_resolve(cand) or cand) not in seen_dirs:
            sources[plugin].append(_inspect_plugin_dir_source(plugin, "pi-disk:unregistered", cand, harness="pi", active=False, reason="磁盘可读但未在 settings.json 的 packages 中登记"))

    mono_npm = agent_dir / "npm/node_modules/jstack"
    if mono_npm.is_dir() and (_safe_resolve(mono_npm) or mono_npm) not in seen_dirs:
        for plugin in PLUGINS:
            pdir = mono_npm / "plugins" / plugin
            if pdir.is_dir():
                sources[plugin].append(_inspect_plugin_dir_source(plugin, "pi-npm:jstack", pdir, harness="pi", active=True))

    for p in PLUGINS:
        _add_personal_skill_conflicts([("pi-skills", agent_dir / "skills"), ("agents-skills", home / ".agents/skills")], p, sources[p], "pi")

    delegation = (
        {"status": "configured", "label": "已配置 @tintinweb/pi-subagents（本次运行未验证）", "runtime_verified": False}
        if has_subagents
        else {"status": "direct_only", "label": "未检测到 @tintinweb/pi-subagents（仅 direct 验证）", "runtime_verified": False}
    )
    return cli_ok, delegation, sources


def _collect_omp_sources(home: Path) -> tuple[bool, dict[str, Any], dict[str, list[dict[str, Any]]]]:
    pdir = Path(os.environ.get("OMP_PLUGINS_DIR") or home / ".omp/plugins")
    cli_ok = bool(shutil.which("omp"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    seen_paths: set[Path] = set()

    if cli_ok:
        try:
            proc = subprocess.run(["omp", "plugin", "list", "--json"], env={**os.environ, "OMP_PLUGINS_DIR": str(pdir)}, text=True, capture_output=True, check=False, timeout=15)
            data = _read_json_text(proc.stdout) if proc.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            data = None
        if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
            data = data[0]
        if isinstance(data, dict) and isinstance(data.get("marketplace"), list):
            for it in data["marketplace"]:
                if not isinstance(it, dict):
                    continue
                pid = str(it.get("id") or "")
                name, _, _ = pid.partition("@")
                target_p = "spec" if name == "mattpocock-skills" else name
                if target_p not in sources:
                    continue
                entries = it.get("entries") if isinstance(it.get("entries"), list) else [it]
                for e in entries:
                    if not isinstance(e, dict) or e.get("scope") != "user":
                        continue
                    ip = Path(str(e.get("installPath") or ""))
                    seen_paths.add(_safe_resolve(ip) or ip)
                    sources[target_p].append(_inspect_plugin_dir_source(target_p, f"omp-plugin:{pid}", ip, harness="omp", active=True, version_hint=str(e.get("version") or "")))

    cache_root = pdir / "cache/plugins"
    if cache_root.is_dir():
        for entry in sorted(cache_root.iterdir()):
            if not entry.is_dir() or "___" not in entry.name:
                continue
            parts = entry.name.split("___")
            if len(parts) < 3:
                continue
            mp, name, ver = parts[0], parts[1], parts[-1]
            target_p = "spec" if name == "mattpocock-skills" else name
            er = _safe_resolve(entry) or entry
            if target_p not in sources or er in seen_paths:
                continue
            seen_paths.add(er)
            sources[target_p].append(_inspect_plugin_dir_source(target_p, f"omp-cache:{mp}/{name}", entry, harness="omp", active=True, version_hint=ver))

    for p in PLUGINS:
        _add_personal_skill_conflicts([("omp-skills", home / ".omp/agent/skills"), ("agents-skills", home / ".agents/skills")], p, sources[p], "omp")

    delegation = {"status": "supported", "label": "宿主支持子代理（OMP 属尽力而为，本次运行未验证）", "runtime_verified": False}
    return cli_ok, delegation, sources


def _has_escaping_inner_symlink(plugin_dir: Path, boundary: Path) -> str | None:
    for dp, dirs, files in os.walk(plugin_dir, followlinks=False):
        cur = Path(dp)
        for name in dirs + files:
            p = cur / name
            if p.is_symlink():
                hop = _symlink_hop_status(p, boundary)
                if hop != "ok":
                    return p.relative_to(plugin_dir).as_posix()
    return None


def _collect_cursor_sources(home: Path) -> tuple[bool, dict[str, Any], dict[str, list[dict[str, Any]]]]:
    if env_dir := os.environ.get("CURSOR_PLUGINS_DIR"):
        pdir = Path(env_dir)
        cursor_home = pdir.parent
    else:
        cursor_home = Path(os.environ.get("CURSOR_HOME") or home / ".cursor")
        pdir = cursor_home / "plugins"
    cli_ok = bool(shutil.which("cursor") or Path("/Applications/Cursor.app").is_dir())
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    local_dir = pdir / "local"
    local_root = _safe_resolve(local_dir) or local_dir

    for p in PLUGINS:
        cand = local_dir / p
        if cand.is_symlink():
            if _symlink_hop_status(cand, local_root) != "ok":
                sources[p].append(_inspect_plugin_dir_source(p, "cursor-local:symlink", cand, harness="cursor", active=False, external_symlink_error=True))
            else:
                sources[p].append(_inspect_plugin_dir_source(p, "cursor-local", cand, harness="cursor", active=True))
        elif cand.is_dir():
            cand_root = _safe_resolve(cand) or cand
            bad_sym = _has_escaping_inner_symlink(cand_root, cand_root)
            if bad_sym is not None:
                sources[p].append(_inspect_plugin_dir_source(p, "cursor-local:inner-symlink", cand, harness="cursor", active=False, external_symlink_error=True, reason=f"插件内部符号链接越出目录边界：{bad_sym}"))
            elif not (cand / ".cursor-plugin/plugin.json").is_file():
                sources[p].append(_inspect_plugin_dir_source(p, "cursor-local", cand, harness="cursor", active=False, reason="缺少 .cursor-plugin/plugin.json，Cursor 本地加载器无法发现"))
            else:
                sources[p].append(_inspect_plugin_dir_source(p, "cursor-local", cand, harness="cursor", active=True))
        _add_personal_skill_conflicts([("cursor-skills", cursor_home / "skills"), ("agents-skills", home / ".agents/skills")], p, sources[p], "cursor")

    delegation = {"status": "supported", "label": "宿主支持子代理（本次运行未验证）", "runtime_verified": False}
    return cli_ok, delegation, sources


def _collect_codex_sources(home: Path) -> tuple[bool, dict[str, Any], dict[str, list[dict[str, Any]]]]:
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    cli_ok = bool(shutil.which("codex"))
    sources: dict[str, list[dict[str, Any]]] = {p: [] for p in PLUGINS}
    reg_active: dict[str, bool] = {}

    cache_root = codex_home / "plugins/cache"
    cand_mps = (
        [
            mp_dir.name for mp_dir in sorted(cache_root.iterdir())
            if mp_dir.is_dir() and any((mp_dir / n).is_dir() for n in (*PLUGINS, "mattpocock-skills"))
        ]
        if cache_root.is_dir()
        else []
    )
    if cli_ok and codex_home.is_dir():
        for mp_name in cand_mps:
            try:
                proc = subprocess.run(
                    ["codex", "plugin", "list", "--marketplace", mp_name, "--json"],
                    env={**os.environ, "CODEX_HOME": str(codex_home)},
                    text=True, capture_output=True, check=False, timeout=15,
                )
                data = _read_json_text(proc.stdout) if proc.returncode == 0 else None
            except (OSError, subprocess.SubprocessError):
                data = None
            if isinstance(data, dict) and isinstance(data.get("installed"), list):
                for it in data["installed"]:
                    if not isinstance(it, dict):
                        continue
                    pid = str(it.get("pluginId") or "")
                    name, _, mp = pid.partition("@")
                    target_p = "spec" if name == "mattpocock-skills" else name
                    if target_p not in sources:
                        continue
                    reg_active[f"{mp}/{name}"] = it.get("enabled") is not False and it.get("installed") is not False

    if cache_root.is_dir():
        for mp_dir in sorted(cache_root.iterdir()):
            if not mp_dir.is_dir():
                continue
            for p_dir in sorted(mp_dir.iterdir()):
                if not p_dir.is_dir():
                    continue
                target_p = "spec" if p_dir.name == "mattpocock-skills" else p_dir.name
                if target_p not in sources:
                    continue
                key = f"{mp_dir.name}/{p_dir.name}"
                for v_dir in sorted(p_dir.iterdir()):
                    if not v_dir.is_dir() and not v_dir.is_symlink():
                        continue
                    active = reg_active.get(key, True)
                    reason = "已在 Codex 配置中禁用" if not active else ""
                    sources[target_p].append(_inspect_plugin_dir_source(target_p, f"codex-cache:{mp_dir.name}/{p_dir.name}", v_dir, harness="codex", active=active, reason=reason))

    for p in PLUGINS:
        _add_personal_skill_conflicts([("codex-skills", codex_home / "skills"), ("agents-skills", home / ".agents/skills")], p, sources[p], "codex")

    delegation = {"status": "unknown", "label": "仅验证目录发现，模型与委派运行未验证", "runtime_verified": False}
    return cli_ok, delegation, sources


def check_harness(harness: str) -> tuple[int, dict[str, Any]]:
    t0 = time.monotonic()
    if harness == "opencode":
        return 1, {
            "schema_version": "3.0",
            "mode": "harness",
            "ok": False,
            "harness": harness,
            "status": "unsupported",
            "cli_present": bool(shutil.which("opencode")),
            "delegation": {"status": "unsupported", "label": "OpenCode 2 无 JStack 个人插件安装", "runtime_verified": False},
            "plugins": {},
            "diagnostics": [{"code": "HARNESS_UNSUPPORTED", "severity": "error", "plugin": None, "message": "opencode 不支持 JStack 个人插件安装；项目侧请直接维护根 AGENTS.md（详见 docs/harness.md）"}],
            "timing_ms": round((time.monotonic() - t0) * 1000, 2),
        }
    if harness not in SUPPORTED_HARNESSES:
        return 1, {
            "schema_version": "3.0",
            "mode": "harness",
            "ok": False,
            "harness": harness,
            "status": "unknown_harness",
            "diagnostics": [{"code": "UNKNOWN_HARNESS", "severity": "error", "plugin": None, "message": f"未知宿主：{harness}（可选：{', '.join(SUPPORTED_HARNESSES)}）"}],
            "timing_ms": round((time.monotonic() - t0) * 1000, 2),
        }

    home = Path.home()
    collectors = {
        "claude-code": _collect_claude_sources,
        "pi": _collect_pi_sources,
        "omp": _collect_omp_sources,
        "cursor": _collect_cursor_sources,
        "codex": _collect_codex_sources,
    }
    cli_ok, delegation, raw_sources = collectors[harness](home)
    diagnostics: list[dict[str, Any]] = []
    if not cli_ok:
        diagnostics.append({"code": "HARNESS_CLI_MISSING", "severity": "warning", "plugin": None, "message": f"本机 PATH 未检测到 {harness} CLI"})

    plugins_report: dict[str, Any] = {}
    ok = True
    for p in PLUGINS:
        srcs = raw_sources[p]
        active_srcs = [s for s in srcs if s["active"]]
        readable_srcs = [s for s in srcs if s["readable"]]
        broken_plugins = [s for s in srcs if s["kind"] == "plugin" and not s["readable"]]
        active_plugins = [s for s in active_srcs if s["kind"] == "plugin"]
        active_skills = [s for s in active_srcs if s["kind"] == "personal-skill"]
        skill_names_by_count: dict[str, list[dict[str, Any]]] = {}
        for s in active_skills:
            skill_names_by_count.setdefault(s.get("skill_name", ""), []).append(s)
        dup_skill_groups = [gs for gs in skill_names_by_count.values() if len(gs) > 1]
        competing = (
            (active_plugins + active_skills)
            if (len(active_plugins) > 1 or (active_plugins and active_skills))
            else [s for gs in dup_skill_groups for s in gs]
        )
        conflict = len(competing) > 1
        all_core_covered = bool(active_plugins) or set(PLUGIN_CORE_SKILLS[p]).issubset({s.get("skill_name", "") for s in active_skills})

        for bp in broken_plugins:
            ok = False
            diagnostics.append({"code": "PLUGIN_BROKEN", "severity": "error", "plugin": p, "message": f"{harness} 中 {p} 安装损坏：{bp['reason'] or '核心 SKILL.md 不可读'}"})

        if not srcs:
            state = "not_installed"
            eff_ver: str | None = None
        elif active_srcs and all_core_covered:
            state = "discovered"
            eff_ver = "unknown" if conflict else (active_plugins[0]["version"] if active_plugins else active_srcs[0]["version"])
        elif readable_srcs:
            state = "disk_readable"
            eff_ver = "unknown" if conflict else readable_srcs[0]["version"]
        else:
            state = "broken"
            eff_ver = srcs[0]["version"]
            if not broken_plugins:
                ok = False
                diagnostics.append({"code": "PLUGIN_BROKEN", "severity": "error", "plugin": p, "message": f"{harness} 中 {p} 安装损坏：{srcs[0]['reason'] or '核心 SKILL.md 不可读'}"})

        if conflict:
            ok = False
            listed = "，".join(f"{s['source']}({s['path']})" for s in competing)
            diagnostics.append({"code": "SOURCE_CONFLICT", "severity": "error", "plugin": p, "message": f"{harness} 中 {p} 存在多来源冲突，不猜测有效版本：{listed}"})

        if harness == "codex" and state == "discovered" and not conflict and active_plugins:
            exp_n = active_plugins[0]["explicit_only_skills"]
            vis_n = active_plugins[0]["catalog_visible_skills"]
            if exp_n > 0:
                diagnostics.append({"code": "EXPLICIT_ONLY_SKILLS", "severity": "info", "plugin": p, "message": f"{p} 有 {vis_n} 个目录可见技能、{exp_n} 个显式调用技能（磁盘可读）"})

        plugins_report[p] = {
            "state": state,
            "state_label": STATE_LABELS[state],
            "effective_version": eff_ver,
            "effective_version_label": "未知（多来源冲突）" if conflict else (eff_ver or "—"),
            "conflict": conflict,
            "runtime_verification": "unverified",
            "runtime_label": "运行未验证（未知）",
            "sources": [
                {
                    "source": s["source"],
                    "path": s["path"],
                    "version": s["version"],
                    "active": s["active"],
                    "readable": s["readable"],
                    "skills_readable": s["skills_readable"],
                    "catalog_visible_skills": s["catalog_visible_skills"],
                    "explicit_only_skills": s["explicit_only_skills"],
                    "reason": s["reason"],
                }
                for s in srcs
            ],
        }

    return (0 if ok else 1), {
        "schema_version": "3.0",
        "mode": "harness",
        "ok": ok,
        "harness": harness,
        "status": "ok" if ok else "issues_found",
        "cli_present": cli_ok,
        "delegation": delegation,
        "plugins": plugins_report,
        "diagnostics": diagnostics,
        "timing_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def _render_human(report: dict[str, Any]) -> str:
    if report["mode"] == "repo":
        lines = [f"仓库入口诊断：{report['repo']} — {report['label']}"]
        if report.get("status") == "adopted_ok":
            lines.append(f"  已检查 {len(report['checked_files'])} 个文档，{report['checked_links']} 条仓内相对链接（跳过 {report['external_links_skipped']} 条外部链接）")
        for d in report["diagnostics"]:
            loc = f"{d['file']}:{d['line']}" if d.get("file") and d.get("line") else (d.get("file") or "")
            prefix = f"  ! [{d['code']}] {loc}: " if loc else f"  ! [{d['code']}] "
            lines.append(prefix + d["message"])
        return "\n".join(lines)

    lines = [f"个人宿主诊断：{report['harness']}（CLI {'✓' if report.get('cli_present') else '✗'}）"]
    lines.append(f"  委派能力：{report['delegation']['label']}")
    for p in PLUGINS:
        info = report.get("plugins", {}).get(p)
        if not info:
            continue
        lines.append(f"  - {p}: {info['state_label']} | 版本 {info['effective_version_label']} | {info['runtime_label']}")
        for s in info["sources"]:
            extra = f"（{s['reason']}）" if s["reason"] else ""
            lines.append(f"      来源 {s['source']}: {s['path']} [version={s['version']}, active={s['active']}, readable={s['readable']}]{extra}")
    for d in report["diagnostics"]:
        lines.append(f"  ! [{d['code']}] {d['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print(USAGE, file=sys.stderr, end="")
        return 1
    if any(a in ("-h", "--help") for a in args):
        print(USAGE, end="")
        return 0

    repo_arg: str | None = None
    harness_arg: str | None = None
    as_json = False
    i = 0
    while i < len(args):
        tok = args[i]
        flag = tok.split("=", 1)[0]
        if flag in REMOVED_FLAGS:
            print(f"jstack: v5 已移除参数 {flag}。\n{USAGE}", file=sys.stderr)
            return 1
        if tok == "--repo":
            if i + 1 >= len(args):
                print(f"jstack: --repo 后必须指定目录路径\n{USAGE}", file=sys.stderr)
                return 1
            repo_arg = args[i + 1]
            i += 2
        elif tok.startswith("--repo="):
            repo_arg = tok.split("=", 1)[1]
            i += 1
        elif tok == "--harness":
            if i + 1 >= len(args):
                print(f"jstack: --harness 后必须指定宿主名称\n{USAGE}", file=sys.stderr)
                return 1
            harness_arg = args[i + 1]
            i += 2
        elif tok.startswith("--harness="):
            harness_arg = tok.split("=", 1)[1]
            i += 1
        elif tok in ("--json", "--structured"):
            as_json = True
            i += 1
        else:
            print(f"jstack: 未知参数：{tok}\n{USAGE}", file=sys.stderr)
            return 1

    if bool(repo_arg) == bool(harness_arg):
        print(f"jstack: 请在 --repo <dir> 与 --harness <h> 中二选一。\n{USAGE}", file=sys.stderr)
        return 1

    rc, report = check_repo(repo_arg) if repo_arg is not None else check_harness(harness_arg or "")
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_render_human(report))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
