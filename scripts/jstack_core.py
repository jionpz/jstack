#!/usr/bin/env python3
"""JStack v7 core: build (route table + dist/), upgrade (with script/external-op audit), and 9 check gates."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import difflib
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from urllib.parse import unquote

ROOT = Path(os.environ["JSTACK_ROOT"]).resolve() if os.environ.get("JSTACK_ROOT") else Path(__file__).resolve().parent.parent
JSTACK_VERSION = "7.6.0"
DIST_HARNESSES = ("claude-code", "codex", "omp", "pi", "cursor", "opencode")
ADAPTER_HARNESSES = ("claude-code", "codex", "pi", "omp", "cursor", "opencode", "agents", "generic")
ADAPTER_CHECK_EXEMPT = {"claude-code.md", "cursor.md", "agents.md", "generic.md"}
IGNORED_NAMES = {".DS_Store"}
IGNORED_DIRS = {"node_modules", "__pycache__"}

WORKFLOW_START = "<!-- workflow:start 由 jstack.json 生成，不要手改 -->"
WORKFLOW_END = "<!-- workflow:end -->"
ROUTE_MAX_LINES = 165

SCRIPT_SUFFIXES = {".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1"}
EXTERNAL_OP_RE = re.compile(
    r"(?:gh\s+pr\s+merge|--auto(?![A-Za-z0-9_-])|git\s+push|--force(?![A-Za-z0-9_-])|npm\s+publish|\bcurl\b|webhook|\bdeploy\b|rm\s+-rf\b)",
    re.I,
)

FENCE_RE = re.compile(r"^[ \t>]*(`{3,}|~{3,})(.*)$")
INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)+?\1")
INLINE_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^>\n]+)>|([^\s)\"']+))(?:\s+[\"'][^\"']*[\"'])?\s*\)")
REF_LINK_RE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?")
SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")


class CoreError(Exception):
    pass


def load_jstack_json(root: Path = ROOT) -> dict[str, Any]:
    path = root / "jstack.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CoreError(f"无法读取 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise CoreError(f"{path} 顶层必须是 JSON 对象")
    return data


def atomic_write_text(path: Path, text: str, *, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.chmod(mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def tree_hash(dir_path: Path) -> str:
    if not dir_path.is_dir():
        return ""
    rels: list[bytes] = []
    for dp, dirs, files in os.walk(dir_path, followlinks=False):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        cur = Path(dp)
        for name in files:
            if name in IGNORED_NAMES or name.endswith(".pyc"):
                continue
            p = cur / name
            if p.is_symlink() or not p.is_file():
                continue
            rel = "./" + p.relative_to(dir_path).as_posix()
            rels.append(rel.encode("utf-8", errors="surrogateescape"))
    if not rels:
        return hashlib.sha256(b"").hexdigest()
    rels.sort()
    lines: list[bytes] = []
    for raw_rel in rels:
        rel_str = raw_rel.decode("utf-8", errors="surrogateescape")[2:]
        digest = hashlib.sha256((dir_path / rel_str).read_bytes()).hexdigest().encode("ascii")
        lines.append(digest + b"  " + raw_rel + b"\n")
    return hashlib.sha256(b"".join(lines)).hexdigest()


def workflow_entries(cfg: dict[str, Any]) -> list[tuple[str, str, str]]:
    """One task points to one upstream skill. Its internal steps belong to that skill."""
    workflow = cfg.get("workflow")
    if not isinstance(workflow, list) or not workflow:
        raise CoreError("workflow 必须是非空数组")
    entries = []
    for idx, row in enumerate(workflow, 1):
        if not isinstance(row, dict) or set(row) != {"when", "use"}:
            raise CoreError(f"workflow 第 {idx} 行只能包含 when 和 use")
        task, uses = row["when"], row["use"]
        if not isinstance(task, str) or not task.strip() or "|" in task or task.splitlines() != [task]:
            raise CoreError(f"workflow 第 {idx} 行的 when 应为单行任务描述")
        if not isinstance(uses, list) or len(uses) != 1 or not isinstance(uses[0], str):
            raise CoreError(f"workflow 第 {idx} 行需要一个技能入口")
        source, _, path = uses[0].partition(":")
        if source not in ("pstack", "matt") or not re.fullmatch(r"skills/(?:[\w-]+/)+SKILL\.md", path):
            raise CoreError(f"workflow 第 {idx} 行应指向上游 SKILL.md：{uses[0]}")
        entries.append((task, source, path))
    return entries


def render_workflow_table(entries: list[tuple[str, str, str]]) -> str:
    rows = ["| 需要什么 | 上游入口 |", "|---|---|"]
    rows.extend(f"| {task} | `<{source}>/{path}` |" for task, source, path in entries)
    return "\n".join(rows)


def render_projected_workflow_table(
    entries: list[tuple[str, str, str]],
    *,
    mode: str,
    pstack_ref: str = "",
    matt_ref: str = "",
) -> str:
    rows = ["| 需要什么 | 上游入口 |", "|---|---|"]
    for task, source, path in entries:
        skill_name = Path(path).parent.name
        if mode == "project":
            cell = f"`.claude/skills/{skill_name}/SKILL.md`"
        elif mode == "generic":
            cell = f"[{skill_name}](upstream/{source}/{path})"
        elif mode == "personal":
            base = pstack_ref if source == "pstack" else matt_ref
            joined = Path(base) / path
            resolved = joined.as_posix() if ("/" in base and "\\" not in base) else str(joined)
            cell = f"`{resolved}`"
        else:
            raise CoreError(f"未知的 route 投影模式：{mode!r}")
        rows.append(f"| {task} | {cell} |")
    return "\n".join(rows)


def project_installed_route_skill_md(
    raw_route_text: str,
    entries: list[tuple[str, str, str]],
    *,
    mode: str,
    pstack_ref: str = "",
    matt_ref: str = "",
) -> bytes:
    if extract_route_workflow_table(raw_route_text) is None:
        raise CoreError("route/SKILL.md 缺少 workflow 标记块，无法投影具体路径")
    projected_tbl = render_projected_workflow_table(
        entries,
        mode=mode,
        pstack_ref=pstack_ref,
        matt_ref=matt_ref,
    )
    replacement = f"{WORKFLOW_START}\n{projected_tbl}\n{WORKFLOW_END}"
    updated = re.sub(
        re.escape(WORKFLOW_START) + r"\n.*?\n" + re.escape(WORKFLOW_END),
        lambda _: replacement,
        raw_route_text,
        count=1,
        flags=re.S,
    )
    return updated.encode("utf-8")


def extract_route_workflow_table(route_text: str) -> str | None:
    pattern = re.compile(re.escape(WORKFLOW_START) + r"\n(.*?)\n" + re.escape(WORKFLOW_END), re.S)
    m = pattern.search(route_text)
    return m.group(1) if m else None


def sync_route_workflow_table(root: Path = ROOT) -> bool:
    cfg = load_jstack_json(root)
    route_path = root / "skills/route/SKILL.md"
    if not route_path.is_file():
        raise CoreError(f"缺少 {route_path}")
    raw = route_path.read_text(encoding="utf-8")
    current = extract_route_workflow_table(raw)
    if current is None:
        raise CoreError(f"{route_path} 缺少 workflow 标记块")
    wanted = render_workflow_table(workflow_entries(cfg))
    if current == wanted:
        return False
    replacement = f"{WORKFLOW_START}\n{wanted}\n{WORKFLOW_END}"
    updated = re.sub(re.escape(WORKFLOW_START) + r"\n.*?\n" + re.escape(WORKFLOW_END), lambda _: replacement, raw, count=1, flags=re.S)
    atomic_write_text(route_path, updated)
    return True


def split_frontmatter(text: str) -> tuple[list[str], str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return [], text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return lines[1:idx], "".join(lines[idx + 1:])
    return [], text


def transform_agent_markdown(raw_text: str, harness: str) -> str:
    """Only transform frontmatter per harness; body after closing --- stays byte-for-byte identical."""
    if harness == "cursor":
        return raw_text
    fm_lines, body = split_frontmatter(raw_text)
    if not fm_lines:
        return raw_text
    if harness == "claude-code":
        kept = [
            ln for ln in fm_lines
            if not re.match(r"^(?:model|is_background)\s*:", ln.strip())
        ]
        return "---\n" + "".join(kept) + "---\n" + body
    if harness == "opencode":
        # OpenCode 2: keep only `description`, add `mode: subagent`, drop `model`/`name`/`is_background`.
        desc_lines: list[str] = []
        capturing_desc = False
        for ln in fm_lines:
            if re.match(r"^description\s*:", ln):
                desc_lines.append(ln if ln.endswith("\n") else ln + "\n")
                capturing_desc = True
            elif capturing_desc and ln.startswith((" ", "\t")):
                desc_lines.append(ln if ln.endswith("\n") else ln + "\n")
            else:
                capturing_desc = False
        return "---\n" + "".join(desc_lines) + "mode: subagent\n---\n" + body

    new_fm: list[str] = []
    bg_key = "run_in_background" if harness == "pi" else "background"
    for ln in fm_lines:
        stripped = ln.strip()
        if stripped.startswith("model:"):
            continue
        if stripped in ("is_background: true", "background: true", "run_in_background: true"):
            ending = "\r\n" if ln.endswith("\r\n") else "\n"
            new_fm.append(f"{bg_key}: true{ending}")
            continue
        new_fm.append(ln)
    return "---\n" + "".join(new_fm) + "---\n" + body


def copy_clean_tree(src: Path, dst: Path) -> None:
    if dst.exists() or dst.is_symlink():
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        else:
            shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for dp, dirs, files in os.walk(src, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        cur = Path(dp)
        rel = cur.relative_to(src)
        tdir = dst / rel if rel != Path(".") else dst
        tdir.mkdir(parents=True, exist_ok=True)
        for d in list(dirs):
            sp = cur / d
            if sp.is_symlink():
                dirs.remove(d)
                (tdir / d).symlink_to(os.readlink(sp))
        for name in sorted(files):
            if name in IGNORED_NAMES or name.endswith(".pyc"):
                continue
            sp = cur / name
            tp = tdir / name
            if sp.is_symlink():
                tp.symlink_to(os.readlink(sp))
            else:
                shutil.copy2(sp, tp)


def normalize_pick_entry(raw_p: str, source_name: str) -> str:
    s = raw_p.strip()
    if s == "*":
        return "*"
    if not s or s.startswith("/") or Path(s).is_absolute():
        raise CoreError(f"{source_name} 的 pick 路径非法（禁止空路径、绝对路径或 ..）：{raw_p!r}")
    parts = [pt for pt in s.split("/") if pt and pt != "."]
    if not parts or ".." in parts:
        raise CoreError(f"{source_name} 的 pick 路径非法（禁止空路径、绝对路径或 ..）：{raw_p!r}")
    return "/".join(parts)


def parse_source_picks(cfg: dict[str, Any], source_name: str) -> list[str]:
    sources = cfg.get("sources")
    if not isinstance(sources, dict):
        raise CoreError("jstack.json 的 sources 必须是 JSON 对象")
    scfg = sources.get(source_name)
    if not isinstance(scfg, dict):
        raise CoreError(f"jstack.json 缺少有效的 sources.{source_name}")
    if "pick" not in scfg or scfg["pick"] is None:
        return ["*"]
    raw = scfg["pick"]
    if not isinstance(raw, list) or not raw or any(not isinstance(x, str) for x in raw):
        raise CoreError(f"{source_name} 的 pick 必须是非空字符串数组")
    out: list[str] = []
    for item in raw:
        norm = normalize_pick_entry(item, source_name)
        if norm == "SKILL.md" or norm.endswith("/SKILL.md"):
            raise CoreError(f"{source_name} 的 pick 应填写技能目录而非 SKILL.md 文件：{item!r}")
        if norm not in out:
            out.append(norm)
    if "*" in out and len(out) > 1:
        raise CoreError(f"{source_name} 的 pick 中 '*' 不能与其它路径混写")
    return out


def matt_skill_relpaths(matt_dir: Path) -> list[str]:
    sroot = matt_dir / "skills"
    if not sroot.is_dir():
        return []
    return [f"./{sm.parent.relative_to(matt_dir).as_posix()}" for sm in sorted(sroot.rglob("SKILL.md")) if sm.is_file()]


def _claude_manifest_matt(version: str, skill_paths: list[str]) -> dict[str, Any]:
    return {
        "name": "matt",
        "version": version,
        "description": "Matt Pocock skills 选集：需求澄清、领域建模、代码评审、工单分诊、拆单与会话协作。",
        "author": {"name": "Matt Pocock", "url": "https://www.aihero.dev"},
        "homepage": "https://github.com/mattpocock/skills",
        "repository": "https://github.com/mattpocock/skills",
        "license": "MIT",
        "keywords": ["matt", "requirements", "grilling", "tickets", "planning", "handoff"],
        "skills": skill_paths,
    }


def _cursor_manifest_matt(version: str, skill_paths: list[str]) -> dict[str, Any]:
    return {
        **_claude_manifest_matt(version, skill_paths),
        "displayName": "matt",
        "category": "developer-tools",
        "tags": ["matt", "requirements", "planning", "tickets"],
    }


def _claude_manifest_jstack(version: str) -> dict[str, Any]:
    return {
        "name": "jstack",
        "version": version,
        "description": "按独立交付物定位历史追溯、设计、评审、核验、领域建模与正式写作方法，组合 pstack 和 matt 精选技能。",
        "author": {"name": "jionpz"},
        "license": "MIT",
        "keywords": ["jstack", "route", "workflow", "pstack", "matt"],
        "skills": ["./skills/route"],
    }


def _cursor_manifest_jstack(version: str) -> dict[str, Any]:
    return {
        **_claude_manifest_jstack(version),
        "displayName": "jstack",
        "category": "developer-tools",
        "tags": ["workflow", "route", "pstack", "matt"],
    }


def _cursor_manifest_pstack(claude_manifest: dict[str, Any]) -> dict[str, Any]:
    base = {k: v for k, v in claude_manifest.items() if k != "$schema"}
    base.update({
        "name": "pstack",
        "displayName": "pstack",
        "category": "developer-tools",
        "tags": ["workflow", "subagents", "principles", "review", "planning"],
        "skills": "./skills/",
        "agents": "./agents/",
    })
    return base


def _marketplace_manifest() -> dict[str, Any]:
    return {
        "name": "jstack",
        "owner": {"name": "jionpz"},
        "metadata": {
            "description": "pstack、matt 与 jstack 任务路由（route）本地插件集。"
        },
        "plugins": [
            {
                "name": "pstack",
                "source": "./pstack",
                "description": "Lauren Tan (poteto) 的 pstack 排错、重构、设计与审查技能集（上游原文）。",
                "author": {"name": "Lauren Tan"},
                "homepage": "https://github.com/cursor/plugins/tree/main/pstack",
                "license": "MIT",
                "keywords": ["pstack", "poteto-mode", "workflow", "subagents"],
            },
            {
                "name": "matt",
                "source": "./matt",
                "description": "Matt Pocock 的需求澄清、领域建模、规格与拆单技能选集（上游原文）。",
                "author": {"name": "Matt Pocock", "url": "https://www.aihero.dev"},
                "homepage": "https://github.com/mattpocock/skills",
                "license": "MIT",
                "keywords": ["matt", "grilling", "tickets", "planning"],
            },
            {
                "name": "jstack",
                "source": "./jstack",
                "description": "按当前交付物分流任务、pstack 和 matt 技能索引与宿主对照表。",
                "author": {"name": "jionpz"},
                "license": "MIT",
                "keywords": ["jstack", "route", "workflow"],
            },
        ],
    }


def _pi_package_manifest(plugin: str, version: str) -> dict[str, Any]:
    return {
        "name": f"jstack-{plugin}",
        "version": version,
        "license": "MIT",
        "pi": {"skills": ["./skills"]},
    }


def _write_json(path: Path, obj: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def copy_picked_source(up_dir: Path, picks: list[str], dst: Path, source_name: str) -> None:
    if not picks:
        raise CoreError(f"{source_name} 的 pick 不能为空")
    norm_picks = [normalize_pick_entry(str(p), source_name) for p in picks]
    if norm_picks == ["*"]:
        copy_clean_tree(up_dir, dst)
        return
    if dst.exists() or dst.is_symlink():
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        else:
            shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for p in norm_picks:
        sp = up_dir / p
        if not sp.exists():
            raise CoreError(f"{source_name} 的 pick 路径在 upstream/{source_name} 中不存在：{p}（若刚新增该技能，请先运行 ./jstack upgrade {source_name} <锁定提交>）")
        dp = dst / p
        if sp.is_dir():
            copy_clean_tree(sp, dp)
        else:
            dp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, dp)


def _unexpected_unpicked_paths(up_dir: Path, picks: list[str], source_name: str = "source") -> list[str]:
    norm_picks = [normalize_pick_entry(str(p), source_name) for p in picks]
    if norm_picks == ["*"] or not up_dir.is_dir():
        return []
    allowed_exact: set[str] = set()
    allowed_prefixes: list[str] = []
    for p in norm_picks:
        sp = up_dir / p
        if sp.is_dir():
            allowed_prefixes.append(p + "/")
        else:
            allowed_exact.add(p)
    extras: list[str] = []
    for dp, dirs, files in os.walk(up_dir, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        cur = Path(dp)
        for name in sorted(files):
            if name in IGNORED_NAMES or name.endswith(".pyc"):
                continue
            rel = (cur / name).relative_to(up_dir).as_posix()
            if rel in allowed_exact or any(rel.startswith(pref) for pref in allowed_prefixes):
                continue
            extras.append(rel)
    return extras


def compute_build_stamp(root: Path = ROOT, precomputed_trees: dict[str, str] | None = None) -> str:
    h = hashlib.sha256()
    h.update(JSTACK_VERSION.encode("utf-8") + b"\0")
    core_py = root / "scripts/jstack_core.py"
    h.update((core_py.read_bytes() if core_py.is_file() else Path(__file__).read_bytes()) + b"\0")
    h.update((root / "jstack.json").read_bytes() + b"\0")
    for sub in ("skills/route", "upstream/pstack", "upstream/matt"):
        digest = precomputed_trees[sub] if (precomputed_trees and sub in precomputed_trees) else tree_hash(root / sub)
        h.update(digest.encode("ascii") + b"\0")
    return h.hexdigest()


def compute_dist_output_hash(dist_root: Path) -> str:
    if not dist_root.is_dir():
        return ""
    entries: list[bytes] = []
    for h_name in DIST_HARNESSES:
        h_dir = dist_root / h_name
        if not h_dir.is_dir():
            return ""
        for dp, dirs, files in os.walk(h_dir, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            cur = Path(dp)
            for d in list(dirs):
                p = cur / d
                if p.is_symlink():
                    dirs.remove(d)
                    rel = p.relative_to(dist_root).as_posix().encode("utf-8", errors="surrogateescape")
                    tgt = os.readlink(p).encode("utf-8", errors="surrogateescape")
                    entries.append(b"L " + rel + b" -> " + tgt + b"\n")
            for name in sorted(files):
                if name in IGNORED_NAMES or name.endswith(".pyc"):
                    continue
                p = cur / name
                rel = p.relative_to(dist_root).as_posix().encode("utf-8", errors="surrogateescape")
                if p.is_symlink():
                    tgt = os.readlink(p).encode("utf-8", errors="surrogateescape")
                    entries.append(b"L " + rel + b" -> " + tgt + b"\n")
                elif p.is_file():
                    mode_bit = b"X" if (p.stat().st_mode & stat.S_IXUSR) else b"F"
                    digest = hashlib.sha256(p.read_bytes()).hexdigest().encode("ascii")
                    entries.append(mode_bit + b" " + digest + b"  " + rel + b"\n")
    entries.sort()
    return hashlib.sha256(b"".join(entries)).hexdigest()


def read_build_stamp(dist_root: Path) -> tuple[str, str]:
    stamp_file = dist_root / ".build-stamp"
    if not stamp_file.is_file() or stamp_file.is_symlink():
        return "", ""
    try:
        lines = [ln.strip() for ln in stamp_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return "", ""
    in_stamp = lines[0] if len(lines) >= 1 else ""
    out_stamp = lines[1] if len(lines) >= 2 else ""
    return in_stamp, out_stamp


def is_dist_fresh_and_intact(root: Path = ROOT, dist_root: Path | None = None) -> bool:
    droot = dist_root if dist_root is not None else (root / "dist")
    if not droot.is_dir() or droot.is_symlink():
        return False
    if not all((droot / h).is_dir() for h in DIST_HARNESSES):
        return False
    in_stamp, out_stamp = read_build_stamp(droot)
    if not in_stamp or not out_stamp:
        return False
    if in_stamp != compute_build_stamp(root):
        return False
    return out_stamp == compute_dist_output_hash(droot)


def build_dist(root: Path = ROOT, dist_root: Path | None = None) -> Path:
    cfg = load_jstack_json(root)
    up_pstack = root / "upstream/pstack"
    up_matt = root / "upstream/matt"
    route_src = root / "skills/route"
    for req in (up_pstack, up_matt, route_src):
        if not req.is_dir():
            raise CoreError(f"缺少目录：{req}")

    pstack_ver = str(cfg["sources"]["pstack"]["version"])
    matt_ver = str(cfg["sources"]["matt"]["version"])
    pstack_picks = parse_source_picks(cfg, "pstack")
    matt_picks = parse_source_picks(cfg, "matt")
    pstack_mf_path = up_pstack / ".claude-plugin/plugin.json"
    pstack_claude_mf = (
        json.loads(pstack_mf_path.read_text(encoding="utf-8"))
        if pstack_mf_path.is_file()
        else {
            "name": "pstack",
            "version": pstack_ver,
            "description": "Lauren Tan (poteto) 的 pstack 排错、重构、设计与审查技能集。",
            "author": {"name": "Lauren Tan"},
            "homepage": "https://github.com/cursor/plugins",
            "repository": "https://github.com/cursor/plugins",
            "license": "MIT",
        }
    )

    out_root = dist_root if dist_root is not None else (root / "dist")
    tmp_parent = out_root.parent
    tmp_parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".dist-build-", dir=tmp_parent))
    try:
        for h in DIST_HARNESSES:
            hdir = stage / h
            p_dst = hdir / "pstack"
            m_dst = hdir / "matt"
            j_dst = hdir / "jstack"
            copy_picked_source(up_pstack, pstack_picks, p_dst, "pstack")
            copy_picked_source(up_matt, matt_picks, m_dst, "matt")
            copy_clean_tree(route_src, j_dst / "skills/route")
            matt_skills = matt_skill_relpaths(m_dst)

            agents_dir = p_dst / "agents"
            if agents_dir.is_dir():
                for af in sorted(agents_dir.glob("*.md")):
                    orig = af.read_text(encoding="utf-8")
                    conv = transform_agent_markdown(orig, h)
                    if conv != orig:
                        atomic_write_text(af, conv)

            if h in ("claude-code", "codex", "omp"):
                _write_json(hdir / ".claude-plugin/marketplace.json", _marketplace_manifest())
                if not (p_dst / ".claude-plugin/plugin.json").is_file():
                    _write_json(p_dst / ".claude-plugin/plugin.json", pstack_claude_mf)
                _write_json(m_dst / ".claude-plugin/plugin.json", _claude_manifest_matt(matt_ver, matt_skills))
                _write_json(j_dst / ".claude-plugin/plugin.json", _claude_manifest_jstack(JSTACK_VERSION))
            elif h == "cursor":
                _write_json(p_dst / ".cursor-plugin/plugin.json", _cursor_manifest_pstack(pstack_claude_mf))
                _write_json(m_dst / ".cursor-plugin/plugin.json", _cursor_manifest_matt(matt_ver, matt_skills))
                _write_json(j_dst / ".cursor-plugin/plugin.json", _cursor_manifest_jstack(JSTACK_VERSION))
            elif h == "pi":
                _write_json(p_dst / "package.json", _pi_package_manifest("pstack", pstack_ver))
                _write_json(m_dst / "package.json", _pi_package_manifest("matt", matt_ver))
                _write_json(j_dst / "package.json", _pi_package_manifest("jstack", JSTACK_VERSION))

        out_hash = compute_dist_output_hash(stage)
        atomic_write_text(stage / ".build-stamp", f"{compute_build_stamp(root)}\n{out_hash}\n")

        backup: Path | None = None
        if out_root.exists() or out_root.is_symlink():
            if out_root.is_symlink() or out_root.is_file():
                out_root.unlink()
            else:
                backup = Path(tempfile.mkdtemp(prefix=".dist-old-", dir=tmp_parent))
                backup.rmdir()
                os.replace(out_root, backup)
        os.replace(stage, out_root)
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
    except BaseException:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        raise
    return out_root


def cmd_build(root: Path = ROOT) -> int:
    changed = sync_route_workflow_table(root)
    dist_dir = build_dist(root)
    note = "（已更新 skills/route/SKILL.md 技能索引）" if changed else "（skills/route/SKILL.md 技能索引已是最新）"
    print(f"✓ 已生成 {dist_dir.relative_to(root)} {note}")
    return 0


# ---- Parsing helpers for check & upgrade ----
def _toggle_fence(line: str, in_fence: tuple[str, int] | None) -> tuple[tuple[str, int] | None, bool]:
    mf = FENCE_RE.match(line)
    if not mf:
        return in_fence, False
    tok, rest = mf.group(1), mf.group(2)
    if in_fence is None:
        if tok[0] == "`" and "`" in rest:
            return None, False
        return (tok[0], len(tok)), True
    if tok[0] == in_fence[0] and len(tok) >= in_fence[1] and not rest.strip():
        return None, True
    return in_fence, False


def extract_table_left_columns(md_text: str) -> list[str]:
    cols: list[str] = []
    lines = md_text.splitlines()
    in_fence: tuple[str, int] | None = None
    for i, ln in enumerate(lines):
        in_fence, is_delim = _toggle_fence(ln, in_fence)
        if is_delim or in_fence is not None:
            continue
        if not ln.startswith("|") or re.match(r"^\|\s*:?---", ln):
            continue
        if i + 1 < len(lines) and re.match(r"^\|\s*:?---", lines[i + 1]):
            continue
        parts = ln.split("|")
        if len(parts) >= 3:
            cell = parts[1].strip()
            if cell:
                cols.append(cell)
    return cols


def extract_markdown_links(text: str) -> list[tuple[int, str]]:
    targets: list[tuple[int, str]] = []
    in_fence: tuple[str, int] | None = None
    for lineno, line in enumerate(text.splitlines(), 1):
        in_fence, is_delim = _toggle_fence(line, in_fence)
        if is_delim or in_fence is not None:
            continue
        clean = INLINE_CODE_RE.sub("", line)
        found = False
        for m in INLINE_LINK_RE.finditer(clean):
            tgt = (m.group(1) or m.group(2) or "").strip()
            if tgt:
                targets.append((lineno, tgt))
                found = True
        if not found:
            mr = REF_LINK_RE.match(clean)
            if mr:
                targets.append((lineno, mr.group(1).strip()))
    return targets


def find_skill_names_in_dir(skills_root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    if not skills_root.is_dir():
        return out
    for sm in sorted(skills_root.rglob("SKILL.md")):
        if sm.is_file():
            out[sm.parent.name] = sm
    return out


def check_relative_links_in_tree(tree_root: Path, label: str) -> list[str]:
    errs: list[str] = []
    if not tree_root.is_dir():
        return [f"{label} 目录不存在：{tree_root}"]
    root_resolved = tree_root.resolve()
    for md in sorted(tree_root.rglob("*.md")):
        if any(part in IGNORED_DIRS for part in md.parts):
            continue
        rel_md = md.relative_to(tree_root).as_posix()
        text = md.read_text(encoding="utf-8", errors="replace")
        for lineno, raw_target in extract_markdown_links(text):
            if raw_target.startswith("#") or SCHEME_RE.match(raw_target):
                continue
            path_part = unquote(raw_target.split("#", 1)[0].split("?", 1)[0])
            if not path_part:
                continue
            if Path(path_part).is_absolute():
                errs.append(f"{label}/{rel_md}:{lineno} 使用了绝对路径链接：{raw_target}")
                continue
            cand = (md.parent / path_part).resolve(strict=False)
            try:
                cand.relative_to(root_resolved)
            except ValueError:
                errs.append(f"{label}/{rel_md}:{lineno} 相对链接越出 {label}：{raw_target}")
                continue
            if not cand.exists():
                errs.append(f"{label}/{rel_md}:{lineno} 相对链接目标不存在：{raw_target}")
    return errs


def compare_dirs_exact(src_dir: Path, dst_dir: Path, label: str) -> list[str]:
    errs: list[str] = []
    if not src_dir.is_dir():
        return [f"{label} 源目录缺失：{src_dir}"]
    if not dst_dir.is_dir():
        return [f"{label} 目标目录缺失：{dst_dir}"]

    def collect(base: Path) -> dict[str, Path]:
        out: dict[str, Path] = {}
        for dp, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            cur = Path(dp)
            for name in sorted(files):
                if name in IGNORED_NAMES or name.endswith(".pyc"):
                    continue
                p = cur / name
                out[p.relative_to(base).as_posix()] = p
        return out

    sf, df = collect(src_dir), collect(dst_dir)
    for k in sorted(set(sf) - set(df)):
        errs.append(f"{label} 缺失文件：{k}")
    for k in sorted(set(df) - set(sf)):
        errs.append(f"{label} 多出文件：{k}")
    for k in sorted(set(sf) & set(df)):
        a, b = sf[k], df[k]
        if a.is_symlink() != b.is_symlink():
            errs.append(f"{label} 文件类型不一致：{k}")
        elif a.is_symlink():
            if os.readlink(a) != os.readlink(b):
                errs.append(f"{label} 符号链接目标不一致：{k}")
        else:
            if a.read_bytes() != b.read_bytes():
                errs.append(f"{label} 文件内容与上游不一致：{k}")
            elif bool(a.stat().st_mode & stat.S_IXUSR) != bool(b.stat().st_mode & stat.S_IXUSR):
                errs.append(f"{label} 可执行权限位与上游不一致：{k}")
    return errs


# ---- 9 Offline Check Gates ----
def cmd_check(root: Path = ROOT) -> int:
    cfg = load_jstack_json(root)
    sources = cfg.get("sources") or {}
    rc = 0

    def ok(msg: str) -> None:
        print(f"✓ {msg}")

    def fail(msg: str, details: list[str] | None = None) -> None:
        nonlocal rc
        rc = 1
        print(f"✗ {msg}")
        for d in (details or [])[:20]:
            print(f"  {d}")

    # 1. upstream/ tree matches jstack.json
    tree_errs: list[str] = []
    computed_trees: dict[str, str] = {}
    for name in ("pstack", "matt"):
        scfg = sources.get(name) or {}
        vdir = root / "upstream" / name
        want_tree = str(scfg.get("tree") or "")
        if not vdir.is_dir():
            tree_errs.append(f"缺少目录 upstream/{name}")
            continue
        actual_tree = tree_hash(vdir)
        computed_trees[f"upstream/{name}"] = actual_tree
        if not want_tree or actual_tree != want_tree:
            tree_errs.append(f"upstream/{name} 内容与 jstack.json 的 tree 不一致（期望 {want_tree[:12] or '空'}，实际 {actual_tree[:12]}）：可能被手改过")
    if (root / "patches").exists():
        tree_errs.append("仓库内仍存在 patches/ 目录（禁止补丁）")
    if tree_errs:
        fail("检查 1（upstream 完整性与零补丁）未通过：", tree_errs)
    else:
        ok("检查 1：upstream/pstack 与 upstream/matt 与 jstack.json tree 逐字节一致，且无 patches/")

    # 2. pick paths exist in upstream, no unpicked residue in upstream, >=1 skill per source, & no duplicate skill names
    pick_errs: list[str] = []
    skill_owners: dict[str, list[str]] = {"route": ["jstack:skills/route/SKILL.md"]}
    for name in ("pstack", "matt"):
        vdir = root / "upstream" / name
        try:
            picks = parse_source_picks(cfg, name)
        except CoreError as exc:
            pick_errs.append(str(exc))
            continue
        for p in picks:
            if p == "*":
                if not any(vdir.iterdir()) if vdir.is_dir() else True:
                    pick_errs.append(f"{name} pick '*' 目录为空或不存在")
                continue
            if not (vdir / p).exists():
                pick_errs.append(f"{name} 的 pick 路径在 upstream/{name} 中不存在：{p}（请运行 ./jstack upgrade {name} <锁定提交>）")
        extras = _unexpected_unpicked_paths(vdir, picks, name)
        if extras:
            preview = ", ".join(extras[:5]) + (" ..." if len(extras) > 5 else "")
            pick_errs.append(f"upstream/{name} 存在未在 pick 中列出的多余文件（共 {len(extras)} 个，如 {preview}；请运行 ./jstack upgrade {name} <锁定提交> 同步）")
        sroot = vdir / "skills"
        src_skill_count = 0
        if sroot.is_dir():
            for sm in sorted(sroot.rglob("SKILL.md")):
                rel_sm = sm.relative_to(vdir).as_posix()
                if picks != ["*"] and not any(rel_sm == p or rel_sm.startswith(p + "/") for p in picks):
                    continue
                src_skill_count += 1
                sname = sm.parent.name
                skill_owners.setdefault(sname, []).append(f"{name}:{rel_sm}")
        if src_skill_count == 0:
            pick_errs.append(f"{name} 的 pick 未收录任何技能（SKILL.md）")
    for sname, owners in sorted(skill_owners.items()):
        if len(owners) > 1:
            pick_errs.append(f"技能重名 {sname!r}：{', '.join(owners)}")
    if pick_errs:
        fail("检查 2（pick 路径与技能重名）未通过：", pick_errs)
    else:
        ok(f"检查 2：pick 路径齐全，{len(skill_owners)} 个技能零重名")

    # 3. workflow referenced files exist
    wf_errs: list[str] = []
    try:
        workflow = workflow_entries(cfg)
    except CoreError as exc:
        fail("检查 3（技能索引格式）未通过：", [str(exc)])
        return rc
    for idx, (task, src, rel) in enumerate(workflow, 1):
        if not (root / "upstream" / src / rel).is_file():
            wf_errs.append(f"workflow 第 {idx} 行（{task}）指向的文件不存在：{src}:{rel}")
    if wf_errs:
        fail("检查 3（workflow 引用文件存在性）未通过：", wf_errs)
    else:
        ok("检查 3：workflow 引用的全部上游技能入口均存在")

    # 4. route workflow table matches jstack.json
    route_path = root / "skills/route/SKILL.md"
    if not route_path.is_file():
        fail("检查 4（route 技能索引同步）未通过：", ["缺少 skills/route/SKILL.md"])
        route_text = ""
    else:
        route_text = route_path.read_text(encoding="utf-8")
        actual_tbl = extract_route_workflow_table(route_text)
        expected_tbl = render_workflow_table(workflow)
        if actual_tbl is None:
            fail("检查 4（route 技能索引同步）未通过：", ["skills/route/SKILL.md 缺少 <!-- workflow:start --> / <!-- workflow:end --> 标记"])
        elif actual_tbl != expected_tbl:
            diff_notes: list[str] = ["skills/route/SKILL.md 中的技能索引与 jstack.json 不一致（请勿手改，运行 ./jstack build）："]
            a_lines, e_lines = actual_tbl.splitlines(), expected_tbl.splitlines()
            for i in range(max(len(a_lines), len(e_lines))):
                al = a_lines[i] if i < len(a_lines) else "<缺失>"
                el = e_lines[i] if i < len(e_lines) else "<多余>"
                if al != el:
                    diff_notes.append(f"第 {i + 1} 行 实际: {al}")
                    diff_notes.append(f"第 {i + 1} 行 应为: {el}")
                    break
            fail("检查 4（route 技能索引同步）未通过：", diff_notes)
        else:
            ok("检查 4：skills/route/SKILL.md 技能索引与 jstack.json 完全一致")

    # 5. The repository owns source selection and the index only.
    extra_keys = sorted(set(cfg) - {"sources", "workflow"})
    if extra_keys:
        fail("检查 5（配置范围）未通过：", [f"jstack.json 只管理来源和技能索引，多出：{', '.join(extra_keys)}"])
    else:
        ok("检查 5：jstack.json 仅包含 sources 与 workflow")

    # 6. No broken relative links in collected skills & route
    link_errs: list[str] = []
    link_errs.extend(check_relative_links_in_tree(root / "upstream/pstack", "upstream/pstack"))
    link_errs.extend(check_relative_links_in_tree(root / "upstream/matt", "upstream/matt"))
    link_errs.extend(check_relative_links_in_tree(root / "skills/route", "skills/route"))
    if link_errs:
        fail("检查 6（相对链接完整性）未通过：", link_errs)
    else:
        ok("检查 6：收录技能与 route 内无断掉或越界的相对链接")

    # 7. Upstream docs/harness/claude-code.md left-column rows exist in every skills/route/harness/*.md (except claude-code.md, cursor.md, generic.md)
    up_cc_path = root / "upstream/pstack/docs/harness/claude-code.md"
    harness_dir = root / "skills/route/harness"
    adapter_errs: list[str] = []
    if not up_cc_path.is_file():
        adapter_errs.append("缺少 upstream/pstack/docs/harness/claude-code.md")
    elif not harness_dir.is_dir():
        adapter_errs.append("缺少 skills/route/harness 目录")
    else:
        want_rows = extract_table_left_columns(up_cc_path.read_text(encoding="utf-8"))
        if not want_rows:
            adapter_errs.append("未能从 upstream/pstack/docs/harness/claude-code.md 提取对照表左列")
        for h in ADAPTER_HARNESSES:
            hf = harness_dir / f"{h}.md"
            if not hf.is_file():
                adapter_errs.append(f"缺少宿主对照表：skills/route/harness/{h}.md")
                continue
            if hf.name in ADAPTER_CHECK_EXEMPT:
                continue
            got_rows = set(extract_table_left_columns(hf.read_text(encoding="utf-8")))
            for wr in want_rows:
                if wr not in got_rows:
                    adapter_errs.append(f"skills/route/harness/{hf.name} 缺少上游对照表行：{wr}")
    if adapter_errs:
        fail("检查 7（宿主对照表行覆盖）未通过：", adapter_errs)
    else:
        ok("检查 7：各宿主对照表完整覆盖上游 claude-code.md 全部映射行")

    # 8. dist/ skills & docs byte-identical to picked upstream/, route & manifests byte-identical to build, agents/ body byte-identical
    dist_dir = root / "dist"
    cur_in_stamp = compute_build_stamp(root, computed_trees)
    in_stamp, out_stamp = read_build_stamp(dist_dir)
    just_built = False
    if not dist_dir.is_dir() or (not pick_errs and in_stamp != cur_in_stamp):
        try:
            build_dist(root, dist_dir)
            just_built = True
            in_stamp, out_stamp = read_build_stamp(dist_dir)
        except CoreError as exc:
            fail("检查 8（dist 构建）未通过：", [str(exc)])
            dist_dir = root / ".nonexistent-dist"
    dist_errs: list[str] = []
    if dist_dir.is_dir():
        extra_top = sorted(
            p.name for p in dist_dir.iterdir()
            if p.name not in (*DIST_HARNESSES, ".build-stamp") and p.name not in IGNORED_NAMES
        )
        fast_ok = (
            not pick_errs
            and not extra_top
            and all((dist_dir / h).is_dir() for h in DIST_HARNESSES)
            and bool(in_stamp and out_stamp)
            and in_stamp == cur_in_stamp
            and (just_built or out_stamp == compute_dist_output_hash(dist_dir))
        )
        if not fast_ok:
            with tempfile.TemporaryDirectory(prefix="jstack-chk8-") as td8:
                exp_root = Path(td8)
                exp_p = exp_root / "pstack"
                exp_m = exp_root / "matt"
                exp_dist = exp_root / "exp-dist"
                try:
                    copy_picked_source(root / "upstream/pstack", parse_source_picks(cfg, "pstack"), exp_p, "pstack")
                    copy_picked_source(root / "upstream/matt", parse_source_picks(cfg, "matt"), exp_m, "matt")
                    build_dist(root, exp_dist)
                except CoreError as exc:
                    dist_errs.append(str(exc))
                else:
                    up_agents: dict[str, str] = {}
                    up_agents_dir = exp_p / "agents"
                    if up_agents_dir.is_dir():
                        for af in sorted(up_agents_dir.glob("*.md")):
                            _, body = split_frontmatter(af.read_text(encoding="utf-8"))
                            up_agents[af.name] = body

                    for et in extra_top:
                        dist_errs.append(f"dist 存在多余顶层项：{et}")

                    for h in DIST_HARNESSES:
                        hd = dist_dir / h
                        if not hd.is_dir():
                            dist_errs.append(f"dist 缺少宿主目录：dist/{h}")
                            continue
                        if (exp_p / "skills").is_dir():
                            dist_errs.extend(compare_dirs_exact(exp_p / "skills", hd / "pstack/skills", f"dist/{h}/pstack/skills"))
                        if (exp_p / "docs").is_dir():
                            dist_errs.extend(compare_dirs_exact(exp_p / "docs", hd / "pstack/docs", f"dist/{h}/pstack/docs"))
                        if (exp_m / "skills").is_dir():
                            dist_errs.extend(compare_dirs_exact(exp_m / "skills", hd / "matt/skills", f"dist/{h}/matt/skills"))
                        if (root / "skills/route").is_dir():
                            dist_errs.extend(compare_dirs_exact(root / "skills/route", hd / "jstack/skills/route", f"dist/{h}/jstack/skills/route"))
                        da_dir = hd / "pstack/agents"
                        if up_agents:
                            if not da_dir.is_dir():
                                dist_errs.append(f"dist/{h}/pstack/agents 目录缺失")
                            else:
                                got_names = sorted(p.name for p in da_dir.glob("*.md"))
                                if got_names != sorted(up_agents):
                                    dist_errs.append(f"dist/{h}/pstack/agents 文件列表与上游不一致：{got_names} != {sorted(up_agents)}")
                                for aname, want_body in up_agents.items():
                                    ap = da_dir / aname
                                    if ap.is_file():
                                        _, got_body = split_frontmatter(ap.read_text(encoding="utf-8"))
                                        if got_body != want_body:
                                            dist_errs.append(f"dist/{h}/pstack/agents/{aname} 正文与上游不一致")
                        dist_errs.extend(compare_dirs_exact(exp_dist / h, hd, f"dist/{h}"))
                    # Deduplicate while preserving order
                    dist_errs = list(dict.fromkeys(dist_errs))
    if dist_errs:
        fail("检查 8（dist 与上游/route 逐字节一致及构建完整性）未通过：", dist_errs)
    elif dist_dir.is_dir():
        ok("检查 8：dist/ 各宿主 skills/、docs/、route/、清单与构建源逐字节一致，agents/ 正文一致")

    # 9. route <= ROUTE_MAX_LINES
    if not route_path.is_file():
        fail("检查 9（route 行数门禁）未通过：", ["缺少 skills/route/SKILL.md"])
    else:
        n_lines = len(route_text.splitlines())
        if n_lines > ROUTE_MAX_LINES:
            fail("检查 9（route 行数门禁）未通过：", [f"skills/route/SKILL.md 共 {n_lines} 行，超过上限 {ROUTE_MAX_LINES} 行"])
        else:
            ok(f"检查 9：skills/route/SKILL.md 行数符合上限（{n_lines} / {ROUTE_MAX_LINES} 行）")

    return rc


# ---- Upgrade Command with Script & External-Op Audit ----
def _github_compare_url(repo_url: str, old_sha: str, new_sha: str) -> str:
    m = re.match(r"^https?://github\.com/([^/]+/[^/.]+?)(?:\.git)?/?$", repo_url.strip())
    if m and old_sha and new_sha:
        return f"https://github.com/{m.group(1)}/compare/{old_sha}...{new_sha}"
    return f"{repo_url} ({old_sha[:7]}...{new_sha[:7]})"


def _read_upstream_version(checkout_subroot: Path) -> str:
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", "package.json"):
        p = checkout_subroot / rel
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
                    return data["version"]
            except (OSError, ValueError):
                pass
    raise CoreError(f"上游目录缺少有效版本号（plugin.json / package.json）：{checkout_subroot}")


def _collect_rel_files_meta(base: Path) -> dict[str, tuple[bytes, bool]]:
    out: dict[str, tuple[bytes, bool]] = {}
    if not base.is_dir():
        return out
    for dp, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        cur = Path(dp)
        for name in sorted(files):
            if name in IGNORED_NAMES or name.endswith(".pyc"):
                continue
            p = cur / name
            if p.is_file() and not p.is_symlink():
                out[p.relative_to(base).as_posix()] = (p.read_bytes(), bool(p.stat().st_mode & stat.S_IXUSR))
    return out


def _is_script_file(rel: str, data: bytes, is_exec: bool) -> bool:
    if Path(rel).suffix.lower() in SCRIPT_SUFFIXES:
        return True
    if is_exec or data.startswith(b"#!"):
        return True
    return False


def _find_added_external_ops(old_files: dict[str, tuple[bytes, bool]], new_files: dict[str, tuple[bytes, bool]], changed_rels: list[str]) -> list[tuple[str, int, str]]:
    hits: list[tuple[str, int, str]] = []
    for rel in changed_rels:
        new_bytes = new_files[rel][0]
        if b"\x00" in new_bytes[:4096]:
            continue
        new_lines = new_bytes.decode("utf-8", errors="replace").splitlines()
        old_bytes = old_files[rel][0] if rel in old_files else b""
        old_lines = old_bytes.decode("utf-8", errors="replace").splitlines()
        sm = difflib.SequenceMatcher(None, old_lines, new_lines)
        for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
            if tag in ("insert", "replace"):
                for j in range(j1, j2):
                    line = new_lines[j]
                    if EXTERNAL_OP_RE.search(line):
                        hits.append((rel, j + 1, line.strip()))
    return hits


def _stage_upgrade_one(
    root: Path,
    cfg: dict[str, Any],
    source: str,
    ref_override: str | None,
    stage_parent: Path,
) -> dict[str, Any]:
    sources = cfg.get("sources") or {}
    if source not in ("pstack", "matt") or source not in sources:
        raise CoreError(f"未知上游源：{source}（可选：pstack, matt）")
    scfg = sources[source]
    repo_url = str(scfg["repo"])
    sub_path = str(scfg.get("path") or ".")
    target_ref = ref_override or str(scfg.get("ref") or "main")
    old_sha = str(scfg.get("sha") or "")
    old_ver = str(scfg.get("version") or "")
    old_tree = str(scfg.get("tree") or "")
    picks = parse_source_picks(cfg, source)
    vendor_dir = root / "upstream" / source

    old_skills = set(find_skill_names_in_dir(vendor_dir / "skills").keys())
    old_files = _collect_rel_files_meta(vendor_dir)
    old_cc_rows = (
        extract_table_left_columns((vendor_dir / "docs/harness/claude-code.md").read_text(encoding="utf-8"))
        if (vendor_dir / "docs/harness/claude-code.md").is_file()
        else []
    )

    tmp = stage_parent / f"work-{source}"
    clone_dir = tmp / "repo"
    clone_dir.mkdir(parents=True)
    print(f"拉取 {source} ({repo_url} @ {target_ref}) ...", file=sys.stderr)
    subprocess.run(["git", "init", "-q", str(clone_dir)], check=True)
    subprocess.run(["git", "-C", str(clone_dir), "remote", "add", "origin", repo_url], check=True)
    if sub_path != ".":
        subprocess.run(["git", "-C", str(clone_dir), "sparse-checkout", "set", sub_path], check=True)
    fetch = subprocess.run(
        ["git", "-C", str(clone_dir), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", target_ref],
        capture_output=True, text=True, check=False,
    )
    if fetch.returncode != 0:
        fetch2 = subprocess.run(["git", "-C", str(clone_dir), "fetch", "-q", "origin"], capture_output=True, text=True, check=False)
        if fetch2.returncode != 0:
            raise CoreError(f"拉取 {repo_url} ({target_ref}) 失败：{(fetch.stderr or fetch2.stderr).strip()}")
        co = subprocess.run(["git", "-C", str(clone_dir), "-c", "advice.detachedHead=false", "checkout", "-q", target_ref], capture_output=True, text=True, check=False)
        if co.returncode != 0:
            raise CoreError(f"检出 {target_ref} 失败：{co.stderr.strip()}")
    else:
        subprocess.run(["git", "-C", str(clone_dir), "-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"], check=True)

    new_sha = subprocess.check_output(["git", "-C", str(clone_dir), "rev-parse", "HEAD"], text=True).strip()
    sub_root = clone_dir if sub_path == "." else (clone_dir / sub_path)
    if not sub_root.is_dir():
        raise CoreError(f"上游 {new_sha[:7]} 缺少路径：{sub_path}")
    new_ver = _read_upstream_version(sub_root)
    upstream_all_skills = set(find_skill_names_in_dir(sub_root / "skills").keys())

    stage_dir = stage_parent / f"picked-{source}"
    norm_picks = [normalize_pick_entry(str(p), source) for p in picks]
    if norm_picks == ["*"]:
        copy_clean_tree(sub_root, stage_dir)
        if (stage_dir / ".git").exists():
            shutil.rmtree(stage_dir / ".git")
    else:
        stage_dir.mkdir(parents=True, exist_ok=True)
        for p in norm_picks:
            sp = sub_root / p
            if not sp.exists():
                raise CoreError(f"上游 {source} ({new_sha[:7]}) 中缺少 pick 路径：{p}")
            dp = stage_dir / p
            if sp.is_dir():
                copy_clean_tree(sp, dp)
            else:
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sp, dp)

    shutil.rmtree(clone_dir, ignore_errors=True)

    new_tree = tree_hash(stage_dir)
    new_skills = set(find_skill_names_in_dir(stage_dir / "skills").keys())
    new_files = _collect_rel_files_meta(stage_dir)
    new_cc_rows = (
        extract_table_left_columns((stage_dir / "docs/harness/claude-code.md").read_text(encoding="utf-8"))
        if (stage_dir / "docs/harness/claude-code.md").is_file()
        else []
    )

    if new_sha == old_sha and new_ver == old_ver and new_tree == old_tree and vendor_dir.is_dir() and tree_hash(vendor_dir) == new_tree:
        summary = f"## 升级 `{source}`\n\n上游没有变化（当前已是 `{new_ver}` @ `{new_sha[:7]}`）。\n"
        return {
            "source": source,
            "changed": False,
            "summary": summary,
            "stage_dir": stage_dir,
            "vendor_dir": vendor_dir,
            "sha": new_sha,
            "version": new_ver,
            "tree": new_tree,
        }

    added_skills = sorted(new_skills - old_skills)
    removed_skills = sorted(old_skills - new_skills)
    unpicked_upstream_skills = sorted(upstream_all_skills - new_skills) if picks != ["*"] else []

    added_files = sorted(set(new_files) - set(old_files))
    removed_files = sorted(set(old_files) - set(new_files))
    modified_files = sorted(k for k in (set(new_files) & set(old_files)) if new_files[k] != old_files[k])

    touched_rels = sorted(set(added_files) | set(modified_files))
    changed_scripts = [rel for rel in touched_rels if _is_script_file(rel, new_files[rel][0], new_files[rel][1])]
    ext_op_hits = _find_added_external_ops(old_files, new_files, touched_rels)

    added_cc_rows = [r for r in new_cc_rows if r not in set(old_cc_rows)]
    compare_link = _github_compare_url(repo_url, old_sha, new_sha)

    lines = [
        f"## 升级 `{source}` 到 `{new_ver}`（`{new_sha[:7]}`）",
        "",
        "### 新增或改动的脚本",
        "",
    ]
    if changed_scripts:
        for s in changed_scripts:
            lines.append(f"- `{s}`")
    else:
        lines.append("- 无")

    lines.extend(["", "### 新增行里的对外操作", ""])
    if ext_op_hits:
        for rel, lineno, snippet in ext_op_hits:
            lines.append(f"- `{rel}:{lineno}`：`{snippet}`")
    else:
        lines.append("- 无")

    lines.extend([
        "",
        "### 版本与对比",
        "",
        f"- **版本和提交变化**：`{old_ver}`（`{old_sha[:7] if old_sha else '无'}`） → `{new_ver}`（`{new_sha[:7]}`）",
        f"- **上游对比链接**：{compare_link}",
        "",
        "### 新增和删除的技能",
        "",
        f"- 新增收录技能：{', '.join(f'`{s}`' for s in added_skills) if added_skills else '无'}",
        f"- 删除收录技能：{', '.join(f'`{s}`' for s in removed_skills) if removed_skills else '无'}",
    ])
    if unpicked_upstream_skills:
        lines.append(f"- 上游未收录技能（供参考，共 {len(unpicked_upstream_skills)} 个）：{', '.join(f'`{s}`' for s in unpicked_upstream_skills)}")

    lines.extend(["", "### 选中技能里变化的文件", ""])
    if not (added_files or modified_files or removed_files):
        lines.append("- 无文件变化（仅上游仓库其它路径提交推进）")
    else:
        for f in added_files:
            lines.append(f"- 新增：`{f}`")
        for f in modified_files:
            lines.append(f"- 修改：`{f}`")
        for f in removed_files:
            lines.append(f"- 删除：`{f}`")

    lines.extend(["", "### 上游对照表新增的行", ""])
    if added_cc_rows:
        for r in added_cc_rows:
            lines.append(f"- {r}")
    else:
        lines.append("- 无")

    return {
        "source": source,
        "changed": True,
        "summary": "\n".join(lines) + "\n",
        "stage_dir": stage_dir,
        "vendor_dir": vendor_dir,
        "sha": new_sha,
        "version": new_ver,
        "tree": new_tree,
    }


def cmd_upgrade(root: Path, argv: list[str]) -> int:
    if len(argv) > 2:
        raise CoreError("用法：./jstack upgrade [pstack|matt] [提交]")
    if argv and argv[0] not in ("pstack", "matt"):
        raise CoreError(f"未知上游源：{argv[0]}（可选：pstack, matt）")

    targets = [argv[0]] if argv else ["pstack", "matt"]
    ref_override = argv[1] if len(argv) == 2 else None

    cfg = load_jstack_json(root)
    jstack_json_path = root / "jstack.json"
    orig_jstack_json = jstack_json_path.read_text(encoding="utf-8")
    upstream_parent = root / "upstream"
    upstream_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="jstack-up-", dir=upstream_parent) as td:
        stage_parent = Path(td)
        staged = [_stage_upgrade_one(root, cfg, src, ref_override, stage_parent) for src in targets]
        changed_items = [item for item in staged if item["changed"]]

        if changed_items:
            backups: list[tuple[Path, Path | None]] = []
            try:
                for item in changed_items:
                    src = item["source"]
                    vdir = item["vendor_dir"]
                    bak: Path | None = None
                    if vdir.exists() or vdir.is_symlink():
                        bak = stage_parent / f"bak-{src}"
                        os.replace(vdir, bak)
                    backups.append((vdir, bak))
                    os.replace(item["stage_dir"], vdir)
                    cfg["sources"][src]["sha"] = item["sha"]
                    cfg["sources"][src]["version"] = item["version"]
                    cfg["sources"][src]["tree"] = item["tree"]
                _write_json(jstack_json_path, cfg)
            except BaseException:
                for vdir, bak in reversed(backups):
                    if vdir.exists() or vdir.is_symlink():
                        if vdir.is_symlink() or vdir.is_file():
                            vdir.unlink()
                        else:
                            shutil.rmtree(vdir, ignore_errors=True)
                    if bak is not None and (bak.exists() or bak.is_symlink()):
                        os.replace(bak, vdir)
                atomic_write_text(jstack_json_path, orig_jstack_json)
                raise

    if any(item["changed"] for item in staged) and (root / "dist").is_dir():
        build_dist(root)

    print("\n\n".join(item["summary"].rstrip() for item in staged))
    return 0


def _flatten_unittest_suite(suite: unittest.TestSuite) -> list[unittest.TestCase]:
    leaves: list[unittest.TestCase] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            leaves.extend(_flatten_unittest_suite(item))
        else:
            leaves.append(item)
    return leaves


def _unittest_priority(test_id: str) -> tuple[int, str]:
    order = (
        "test_all_seven_harnesses_",
        "test_update_version_rollback_",
        "test_multi_harness_update_",
        "test_marketplace_staging_",
        "test_smoke_",
        "test_all_nine_check_gates_",
        "test_pick_normalization_",
        "test_personal_install.",
        "test_upgrade_check.",
    )
    for idx, marker in enumerate(order):
        if marker in test_id:
            return (idx, test_id)
    return (len(order), test_id)


def cmd_unittest(root: Path, argv: list[str]) -> int:
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        raise CoreError(f"缺少测试目录：{tests_dir}")
    tests_str = str(tests_dir)
    if tests_str not in sys.path:
        sys.path.insert(0, tests_str)

    if len(argv) == 2 and argv[0] == "--single":
        test_id = argv[1]
        suite = unittest.defaultTestLoader.loadTestsFromNames([test_id])
        res = unittest.TextTestRunner(verbosity=0).run(suite)
        return 0 if (res.wasSuccessful() and res.testsRun > 0) else 1
    if argv:
        raise CoreError(f"unittest 参数无效：{' '.join(argv)}")

    suite = unittest.defaultTestLoader.discover(tests_str, pattern="test_*.py", top_level_dir=tests_str)
    leaf_tests = _flatten_unittest_suite(suite)
    if any(type(tc).__name__ == "_FailedTest" for tc in leaf_tests):
        unittest.TextTestRunner(verbosity=2).run(suite)
        return 1
    if not leaf_tests:
        raise CoreError(f"未在 {tests_dir} 发现任何测试")

    raw_jobs_str = os.environ.get("JSTACK_TEST_JOBS")
    if raw_jobs_str:
        raw_jobs = int(raw_jobs_str)
    elif sys.platform == "darwin" and platform.machine() == "x86_64":
        raw_jobs = min(os.cpu_count() or 3, 3)
    else:
        raw_jobs = min(os.cpu_count() or 4, 6)
    jobs = max(1, min(len(leaf_tests), raw_jobs))
    if jobs == 1:
        res = unittest.TextTestRunner(verbosity=1).run(suite)
        return 0 if res.wasSuccessful() else 1

    if (
        (root / "jstack.json").is_file()
        and (root / "upstream/pstack").is_dir()
        and (root / "upstream/matt").is_dir()
        and not is_dist_fresh_and_intact(root)
    ):
        build_dist(root)

    test_ids = sorted((tc.id() for tc in leaf_tests), key=_unittest_priority)
    script_path = str(Path(__file__).resolve())
    worker_env = {k: v for k, v in os.environ.items() if k != "JSTACK_ROOT"}
    worker_env["PYTHONDONTWRITEBYTECODE"] = "1"
    failures: list[tuple[str, int, str]] = []

    def run_one(tid: str) -> tuple[str, int, str]:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", script_path, "unittest", "--single", tid],
            cwd=root,
            env=worker_env,
            capture_output=True,
            text=True,
            check=False,
        )
        return tid, proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futs = [pool.submit(run_one, tid) for tid in test_ids]
        for fut in as_completed(futs):
            tid, rc, out = fut.result()
            if rc != 0:
                failures.append((tid, rc, out))

    if failures:
        failures.sort(key=lambda item: item[0])
        for tid, rc, out in failures:
            print(f"=== FAILED {tid} (exit {rc}) ===")
            print(out.rstrip())
        return 1

    print(f"Ran {len(test_ids)} tests across {jobs} workers\n\nOK")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("用法：jstack_core.py <build|check|upgrade|unittest> ...", file=sys.stderr)
        return 2
    cmd, rest = args[0], args[1:]
    try:
        if cmd == "build":
            if rest:
                raise CoreError(f"build 不接受额外参数：{' '.join(rest)}")
            return cmd_build(ROOT)
        if cmd == "check":
            if rest:
                raise CoreError(f"check 不接受额外参数：{' '.join(rest)}")
            return cmd_check(ROOT)
        if cmd == "upgrade":
            return cmd_upgrade(ROOT, rest)
        if cmd == "unittest":
            return cmd_unittest(ROOT, rest)
        raise CoreError(f"未知子命令：{cmd}")
    except CoreError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 141
    except OSError as exc:
        print(f"jstack: 文件系统操作失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
