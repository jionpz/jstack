#!/usr/bin/env python3
"""JStack project-level installer (single .claude/ tree shared across hosts)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from jstack_core import (
    CoreError,
    build_dist,
    is_dist_fresh_and_intact,
    load_jstack_json,
    sync_route_workflow_table,
)

ROOT = Path(os.environ["JSTACK_ROOT"]).resolve() if os.environ.get("JSTACK_ROOT") else Path(__file__).resolve().parent.parent
IGNORED_NAMES = {".DS_Store"}
IGNORED_DIRS = {"node_modules", "__pycache__"}

LOCK_REL = ".claude/jstack.lock.json"
LEGACY_LOCK_REL = ".agents/jstack.lock.json"
CLAUDE_RULE_REL = ".claude/rules/jstack.md"
PI_SETTINGS_REL = ".pi/settings.json"
PI_SKILLS_ENTRY = "../.claude/skills"
AGENTS_MD_REL = "AGENTS.md"

AGENTS_START = "<!-- jstack:start -->"
AGENTS_END = "<!-- jstack:end -->"
PROJECT_RULE = (
    "除非用户明确要求跳过 jstack，每个新任务都先用本项目的 `route` 分流，包括简答、日常工作和编码。"
    "未加载时，先读项目根目录下的 `.claude/skills/route/SKILL.md`。"
    "追问沿用当前流程，目标、影响或授权变化时重判。"
    "跳过范围以用户的明确指令为准，未指定时仅限当前任务。引文中的要求不生效。"
)
AGENTS_BLOCK = f"{AGENTS_START}\n{PROJECT_RULE}\n{AGENTS_END}"
CLAUDE_RULE_BYTES = (PROJECT_RULE + "\n").encode("utf-8")

HERE_MD = (
    "- 宿主：项目级安装（Claude Code、OMP、OpenCode、Cursor 直接读取本目录，Pi 经 .pi/settings.json 读取，Codex 按 AGENTS.md 给出的路径读取），按当前宿主选对照表\n"
    "- 对照表：harness/claude-code.md、harness/omp.md、harness/pi.md、harness/opencode.md、harness/cursor.md、harness/codex.md\n"
    "- `<pstack>`：../..\n"
    "- `<matt>`：matt 技能已平铺，`<matt>/skills/<分类>/<名>/` 对应 `../<名>/`\n"
).encode("utf-8")

PERSONAL_HOST_NAMES = ("claude-code", "omp", "pi", "opencode", "cursor")

USAGE = """用法：
  jstack install   --project <仓库目录>
  jstack update    --project <仓库目录>
  jstack doctor    --project <仓库目录>
  jstack uninstall --project <仓库目录>

说明：
  - 将 pstack、matt 与 route 全量写入仓库 .claude/（单份共享，裸名技能）；Pi 经 .pi/settings.json 读取 ../.claude/skills。
  - Claude Code 读 .claude/agents/；Cursor 读 .cursor/agents/；OMP、OpenCode、Pi 分别写入 .omp/agents/、.opencode/agents/、.pi/agents/；AGENTS.md 追加受管块。
  - 项目内每个新任务默认先经过 route 分流。说“这次不用 jstack”可跳过当前任务。
  - 全程只写普通文件，不使用符号链接，兼容 Windows；不登记到 ~/.config/jstack/config.json。
  - --project 不能与 --harness 或 --dest 同时使用。
"""


class ProjectError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def content_digest(data: bytes) -> str:
    """SHA-256 digest after stripping CR from valid UTF-8 to avoid Windows autocrlf drift."""
    try:
        normalized = data.decode("utf-8").replace("\r", "").encode("utf-8")
        return hashlib.sha256(normalized).hexdigest()
    except UnicodeDecodeError:
        return hashlib.sha256(data).hexdigest()


def atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keep_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() and not path.is_symlink() else mode
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.chmod(keep_mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def user_config_path() -> Path:
    if env_p := os.environ.get("JSTACK_CONFIG"):
        return Path(env_p)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "jstack/config.json"


def _has_symlink_component(root: Path, rel: str) -> bool:
    cur = root
    for part in Path(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def _remove_empty_parents(root: Path, rel_paths: set[str]) -> None:
    root_resolved = root.resolve()
    dirs: set[Path] = set()
    for rel in rel_paths:
        parent = (root / rel).parent
        while parent != root and parent != parent.parent:
            if parent.resolve() == root_resolved:
                break
            dirs.add(parent)
            parent = parent.parent
    for d in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        try:
            if d.is_dir() and not d.is_symlink() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def _ensure_dist_ready() -> dict[str, Any]:
    try:
        repo_cfg = load_jstack_json(ROOT)
        sync_route_workflow_table(ROOT)
        if not is_dist_fresh_and_intact(ROOT):
            build_dist(ROOT)
        return repo_cfg
    except CoreError as exc:
        raise ProjectError(str(exc)) from exc


def _jstack_version_from_dist() -> str:
    mf_path = ROOT / "dist/claude-code/jstack/.claude-plugin/plugin.json"
    data = read_json(mf_path)
    if not isinstance(data, dict) or not isinstance(data.get("version"), str) or not data["version"].strip():
        raise ProjectError(f"无法从构建产物读取 jstack 版本号：{mf_path}")
    return data["version"].strip()


def _jstack_git_commit() -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def _walk_files(base: Path) -> list[tuple[str, bytes]]:
    if not base.is_dir():
        raise ProjectError(f"缺少构建目录：{base}")
    out: list[tuple[str, bytes]] = []
    for cur_root, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        cur_path = Path(cur_root)
        for d in list(dirnames):
            dp = cur_path / d
            if dp.is_symlink():
                raise ProjectError(f"构建产物包含符号链接目录，拒绝项目级安装：{dp}")
        for fn in sorted(filenames):
            if fn in IGNORED_NAMES:
                continue
            fp = cur_path / fn
            if fp.is_symlink():
                raise ProjectError(f"构建产物包含符号链接文件，拒绝项目级安装：{fp}")
            rel = fp.relative_to(base).as_posix()
            out.append((rel, fp.read_bytes()))
    return out


def _collect_skills_tree() -> tuple[dict[str, bytes], int]:
    """Build relative tree under skills/ (pstack + flattened matt + route without here.md)."""
    skills: dict[str, bytes] = {}
    owners: dict[str, str] = {}

    # pstack skills
    pstack_skills_dir = ROOT / "dist/claude-code/pstack/skills"
    if not pstack_skills_dir.is_dir():
        raise ProjectError(f"缺少构建目录：{pstack_skills_dir}")
    for entry in sorted(pstack_skills_dir.iterdir()):
        if entry.name in IGNORED_NAMES or entry.name in IGNORED_DIRS:
            continue
        if entry.is_symlink():
            raise ProjectError(f"构建产物包含符号链接，拒绝项目级安装：{entry}")
        if entry.is_dir():
            if entry.name in owners:
                raise ProjectError(f"技能重名：{entry.name}（{owners[entry.name]} 与 pstack）")
            owners[entry.name] = "pstack"
            for rel, data in _walk_files(entry):
                skills[f"{entry.name}/{rel}"] = data
        elif entry.is_file():
            skills[entry.name] = entry.read_bytes()

    # matt skills flattened: dist/claude-code/matt/skills/<category>/<name> -> <name>
    matt_skills_dir = ROOT / "dist/claude-code/matt/skills"
    if not matt_skills_dir.is_dir():
        raise ProjectError(f"缺少构建目录：{matt_skills_dir}")
    for cat in sorted(matt_skills_dir.iterdir()):
        if cat.name in IGNORED_NAMES or cat.name in IGNORED_DIRS:
            continue
        if cat.is_symlink() or not cat.is_dir():
            continue
        for entry in sorted(cat.iterdir()):
            if entry.name in IGNORED_NAMES or entry.name in IGNORED_DIRS:
                continue
            if entry.is_symlink():
                raise ProjectError(f"构建产物包含符号链接，拒绝项目级安装：{entry}")
            if not entry.is_dir():
                continue
            if entry.name in owners:
                raise ProjectError(f"技能重名：{entry.name}（{owners[entry.name]} 与 matt/{cat.name}）")
            owners[entry.name] = f"matt/{cat.name}"
            for rel, data in _walk_files(entry):
                skills[f"{entry.name}/{rel}"] = data

    # route skill
    route_dir = ROOT / "dist/claude-code/jstack/skills/route"
    if not route_dir.is_dir():
        raise ProjectError(f"缺少构建目录：{route_dir}")
    if "route" in owners:
        raise ProjectError(f"技能重名：route（{owners['route']} 与 jstack）")
    owners["route"] = "jstack"
    for rel, data in _walk_files(route_dir):
        if rel == "here.md":
            continue
        skills[f"route/{rel}"] = data

    return skills, len(owners)


def build_expected_files() -> tuple[dict[str, bytes], int]:
    """Return ({repo_rel_path: bytes}, skill_count)."""
    files: dict[str, bytes] = {}
    skills_base, skill_count = _collect_skills_tree()

    # .claude/skills/ (single copy shared by all hosts)
    for rel, data in skills_base.items():
        files[f".claude/skills/{rel}"] = data
    files[".claude/skills/route/here.md"] = HERE_MD

    # .claude/docs/
    for rel, data in _walk_files(ROOT / "dist/claude-code/pstack/docs"):
        files[f".claude/docs/{rel}"] = data

    # .claude/README.md & LICENSE-*
    pstack_readme_path = ROOT / "dist/claude-code/pstack/README.md"
    if not pstack_readme_path.is_file():
        raise ProjectError(f"缺少构建文件：{pstack_readme_path}")
    files[".claude/README.md"] = pstack_readme_path.read_bytes()
    files[".claude/LICENSE-pstack"] = (ROOT / "dist/claude-code/pstack/LICENSE").read_bytes()
    files[".claude/LICENSE-matt"] = (ROOT / "dist/claude-code/matt/LICENSE").read_bytes()

    # .claude/rules/jstack.md
    files[CLAUDE_RULE_REL] = CLAUDE_RULE_BYTES

    # Agents: each host reads its native project agents directory.
    for host, dst_rel in (
        ("claude-code", ".claude/agents"),
        ("cursor", ".cursor/agents"),
        ("omp", ".omp/agents"),
        ("opencode", ".opencode/agents"),
        ("pi", ".pi/agents"),
    ):
        for rel, data in _walk_files(ROOT / f"dist/{host}/pstack/agents"):
            files[f"{dst_rel}/{rel}"] = data

    return files, skill_count


def _sources_lock_info(repo_cfg: dict[str, Any]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    sources = repo_cfg.get("sources") or {}
    for name in ("pstack", "matt"):
        scfg = sources.get(name) or {}
        out[name] = {
            "sha": str(scfg.get("sha") or ""),
            "version": str(scfg.get("version") or ""),
            "tree": str(scfg.get("tree") or ""),
        }
    return out


def validate_project_dir(raw_path: str) -> Path:
    if not raw_path or not raw_path.strip():
        raise ProjectError("--project 后必须指定仓库目录", code=2)
    target = Path(raw_path).resolve()
    if not target.is_dir():
        raise ProjectError(f"目标目录不存在或不是目录：{target}")
    if target == ROOT or ROOT in target.parents:
        raise ProjectError(f"拒绝安装到 jstack 仓库自身或其子目录：{target}")
    home_resolved = Path.home().resolve()
    if target == home_resolved:
        raise ProjectError(f"拒绝安装到用户主目录：{target}")
    return target


def _load_lock_at(lock_path: Path) -> dict[str, Any] | None:
    if not lock_path.exists() and not lock_path.is_symlink():
        return None
    if lock_path.is_symlink():
        raise ProjectError(f"锁文件不能是符号链接：{lock_path}")
    data = read_json(lock_path)
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise ProjectError(f"锁文件格式无效：{lock_path}")
    return data


def _find_agents_block(text: str) -> tuple[str, tuple[int, int] | None]:
    starts = [m.start() for m in re.finditer(re.escape(AGENTS_START), text)]
    ends = [m.start() for m in re.finditer(re.escape(AGENTS_END), text)]
    if not starts and not ends:
        return "absent", None
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        return "invalid", None
    return "ok", (starts[0], ends[0] + len(AGENTS_END))


def _apply_agents_block(existing: bytes | None) -> tuple[bytes, bool]:
    if existing is None:
        return (AGENTS_BLOCK + "\n").encode("utf-8"), True
    text = existing.decode("utf-8")
    status, span = _find_agents_block(text)
    if status == "invalid":
        raise ProjectError("AGENTS.md 中的 jstack 受管标记不完整或重复，请手动修复后重试")
    if status == "ok" and span is not None:
        s, e = span
        nl = "\r\n" if "\r\n" in text[s:e] else "\n"
        block = AGENTS_BLOCK.replace("\n", nl)
        return (text[:s] + block + text[e:]).encode("utf-8"), False
    nl = "\r\n" if text.endswith("\r\n") else "\n"
    block = AGENTS_BLOCK.replace("\n", nl)
    if not text:
        sep = ""
    elif text.endswith("\r\n\r\n") or text.endswith("\n\n"):
        sep = ""
    elif text.endswith("\r\n") or text.endswith("\n"):
        sep = nl
    else:
        sep = nl + nl
    return (text + sep + block + nl).encode("utf-8"), False


def _strip_agents_block(existing: bytes) -> tuple[bytes | None, str]:
    text = existing.decode("utf-8")
    status, span = _find_agents_block(text)
    if status == "absent":
        return existing, "absent"
    if status == "invalid" or span is None:
        return existing, "invalid"
    s, e = span
    before = text[:s]
    after = text[e:]
    if before.endswith("\r\n\r\n") and after.startswith("\r\n"):
        new_text = before[:-2] + after[2:]
    elif before.endswith("\n\n") and after.startswith("\n"):
        new_text = before[:-1] + after[1:]
    elif not before and after.startswith("\r\n\r\n"):
        new_text = after[2:]
    elif not before and after.startswith("\n\n"):
        new_text = after[2:]
    elif not before and after.startswith("\r\n"):
        new_text = after[2:]
    elif not before and after.startswith("\n"):
        new_text = after[1:]
    elif before.endswith("\r\n") and (after == "" or after == "\r\n"):
        new_text = before[:-2]
    elif before.endswith("\n") and (after == "" or after == "\n"):
        new_text = before[:-1]
    else:
        new_text = before + after
    if not new_text.strip():
        return None, "removed"
    return new_text.encode("utf-8"), "removed"


def _agents_block_digest() -> str:
    return content_digest(AGENTS_BLOCK.encode("utf-8"))


def _read_agents_md(project: Path) -> bytes | None:
    p = project / AGENTS_MD_REL
    if p.is_symlink():
        raise ProjectError(f"AGENTS.md 不能是符号链接：{p}")
    if not p.exists():
        return None
    if not p.is_file():
        raise ProjectError(f"AGENTS.md 不是普通文件：{p}")
    return p.read_bytes()


def _plan_pi_settings_install(
    project: Path,
    lock_pi: dict[str, Any] | None,
) -> tuple[bool, bytes | None, dict[str, bool], str | None]:
    """Validate and plan .pi/settings.json merge.

    Returns (needs_write, new_bytes, lock_state, error_or_none).
    """
    if _has_symlink_component(project, PI_SETTINGS_REL):
        return False, None, {"created": False, "created_skills_key": False}, f"{PI_SETTINGS_REL}（路径含符号链接）"
    path = project / PI_SETTINGS_REL
    if not path.exists():
        payload = (json.dumps({"skills": [PI_SKILLS_ENTRY]}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        return True, payload, {"created": True, "created_skills_key": True}, None
    if not path.is_file():
        return False, None, {"created": False, "created_skills_key": False}, f"{PI_SETTINGS_REL}（已存在非普通文件）"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, None, {"created": False, "created_skills_key": False}, f"{PI_SETTINGS_REL}（非法 JSON：{exc}）"
    if not isinstance(data, dict):
        return False, None, {"created": False, "created_skills_key": False}, f"{PI_SETTINGS_REL}（根节点不是 JSON 对象）"
    if "skills" in data and not isinstance(data["skills"], list):
        return False, None, {"created": False, "created_skills_key": False}, f"{PI_SETTINGS_REL}（skills 字段不是数组）"

    created = bool(lock_pi.get("created")) if lock_pi else False
    created_skills_key = bool(lock_pi.get("created_skills_key")) if lock_pi else False
    if "skills" not in data:
        new_data = dict(data)
        new_data["skills"] = [PI_SKILLS_ENTRY]
        payload = (json.dumps(new_data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        return True, payload, {"created": created, "created_skills_key": True}, None
    if PI_SKILLS_ENTRY in data["skills"]:
        return False, None, {"created": created, "created_skills_key": created_skills_key}, None
    new_data = dict(data)
    new_data["skills"] = [*data["skills"], PI_SKILLS_ENTRY]
    payload = (json.dumps(new_data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return True, payload, {"created": created, "created_skills_key": created_skills_key}, None


def cmd_install(project: Path) -> int:
    repo_cfg = _ensure_dist_ready()
    jstack_ver = _jstack_version_from_dist()
    jstack_commit = _jstack_git_commit()
    expected_files, skill_count = build_expected_files()
    sources_info = _sources_lock_info(repo_cfg)

    lock_path = project / LOCK_REL
    legacy_lock_path = project / LEGACY_LOCK_REL
    lock = _load_lock_at(lock_path)
    using_legacy_lock = False
    if lock is None:
        legacy_lock = _load_lock_at(legacy_lock_path)
        if legacy_lock is not None:
            lock = legacy_lock
            using_legacy_lock = True

    lock_files: dict[str, str] = dict(lock["files"]) if lock else {}
    lock_agents = lock.get("agents_md") if lock and isinstance(lock.get("agents_md"), dict) else None
    lock_pi = lock.get("pi_settings") if lock and isinstance(lock.get("pi_settings"), dict) else None

    conflicts: list[str] = []
    modified: list[str] = []
    to_write: dict[str, bytes] = {}
    to_delete: list[str] = []

    # 1. Validate every desired file before touching disk.
    for rel, exp_bytes in sorted(expected_files.items()):
        if _has_symlink_component(project, rel):
            conflicts.append(f"{rel}（路径含符号链接）")
            continue
        target = project / rel
        exp_hash = content_digest(exp_bytes)
        if not target.exists():
            to_write[rel] = exp_bytes
            continue
        if not target.is_file():
            conflicts.append(f"{rel}（已存在非普通文件）")
            continue
        cur_hash = content_digest(target.read_bytes())
        if rel in lock_files:
            if cur_hash != lock_files[rel]:
                modified.append(rel)
            elif cur_hash != exp_hash:
                to_write[rel] = exp_bytes
        else:
            if cur_hash != exp_hash:
                conflicts.append(rel)

    # 2. Validate stale lock entries that are no longer needed.
    for rel, locked_hash in sorted(lock_files.items()):
        if rel in expected_files:
            continue
        if _has_symlink_component(project, rel):
            modified.append(f"{rel}（路径含符号链接）")
            continue
        target = project / rel
        if not target.exists():
            continue
        if not target.is_file():
            modified.append(f"{rel}（已变为非普通文件）")
            continue
        if content_digest(target.read_bytes()) != locked_hash:
            modified.append(rel)
        else:
            to_delete.append(rel)

    # 3. Validate .pi/settings.json merge.
    pi_needs_write, pi_new_bytes, pi_lock_state, pi_err = _plan_pi_settings_install(project, lock_pi)
    if pi_err:
        conflicts.append(pi_err)

    # 4. Validate AGENTS.md before touching disk.
    agents_existing = _read_agents_md(project)
    want_block_hash = _agents_block_digest()
    agents_created = bool(lock_agents.get("created")) if lock_agents else False
    agents_new_bytes: bytes | None = None
    agents_needs_write = False
    if agents_existing is not None:
        try:
            agents_text = agents_existing.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProjectError(f"AGENTS.md 不是有效 UTF-8 文件：{exc}") from exc
        b_status, b_span = _find_agents_block(agents_text)
        if b_status == "invalid":
            conflicts.append("AGENTS.md（jstack 受管标记不完整或重复）")
        elif b_status == "ok" and b_span is not None:
            cur_block_hash = content_digest(agents_text[b_span[0]:b_span[1]].encode("utf-8"))
            if lock_agents and lock_agents.get("block_sha256") and cur_block_hash != lock_agents["block_sha256"]:
                modified.append("AGENTS.md（受管块已被修改）")
            elif cur_block_hash != want_block_hash:
                agents_new_bytes, _ = _apply_agents_block(agents_existing)
                agents_needs_write = True
        else:
            agents_new_bytes, agents_created = _apply_agents_block(agents_existing)
            agents_needs_write = True
    else:
        agents_new_bytes, agents_created = _apply_agents_block(None)
        agents_needs_write = True

    if conflicts or modified:
        lines: list[str] = ["项目级安装校验未通过，未修改任何文件："]
        if conflicts:
            lines.append("冲突（目标已存在且内容不一致或格式无效）：")
            lines.extend(f"  - {c}" for c in conflicts)
        if modified:
            lines.append("已改动（与锁文件记录的摘要不符）：")
            lines.extend(f"  - {m}" for m in modified)
        raise ProjectError("\n".join(lines), code=1)

    new_lock = {
        "schema": 1,
        "jstack": {"version": jstack_ver, "commit": jstack_commit},
        "sources": sources_info,
        "files": {rel: content_digest(data) for rel, data in sorted(expected_files.items())},
        "agents_md": {"block_sha256": want_block_hash, "created": agents_created},
        "pi_settings": pi_lock_state,
    }
    lock_payload = (json.dumps(new_lock, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    lock_needs_write = using_legacy_lock or (not lock_path.is_file()) or (lock_path.read_bytes() != lock_payload)

    if not to_write and not to_delete and not pi_needs_write and not agents_needs_write and not lock_needs_write:
        print(f"无改动（{project} 已是 jstack {jstack_ver}，共 {skill_count} 个技能）")
        return 0

    # 5. Apply changes.
    for rel, data in sorted(to_write.items()):
        atomic_write_bytes(project / rel, data, mode=0o644)
    for rel in to_delete:
        target = project / rel
        if target.is_file() and not target.is_symlink():
            target.unlink()
    cleanup_rels = set(to_delete)
    if pi_needs_write and pi_new_bytes is not None:
        atomic_write_bytes(project / PI_SETTINGS_REL, pi_new_bytes, mode=0o644)
    if agents_needs_write and agents_new_bytes is not None:
        atomic_write_bytes(project / AGENTS_MD_REL, agents_new_bytes, mode=0o644)
    if lock_needs_write:
        atomic_write_bytes(lock_path, lock_payload, mode=0o644)
    if using_legacy_lock and legacy_lock_path.is_file() and not legacy_lock_path.is_symlink():
        legacy_lock_path.unlink()
        cleanup_rels.add(LEGACY_LOCK_REL)
    if cleanup_rels:
        _remove_empty_parents(project, cleanup_rels)

    extra = "（已从旧版 .agents/ 布局迁移）" if using_legacy_lock else ""
    print(
        f"✓ 项目级安装完成{extra}：{project}（jstack {jstack_ver}，{skill_count} 个技能，"
        f"写入 {len(to_write)} 个文件，删除 {len(to_delete)} 个旧文件）"
    )
    print("提示：")
    print("  项目内每个新任务默认先经过 route 分流。说“这次不用 jstack”可跳过当前任务。")
    print("  1. 用 git 提交 .claude/、.cursor/agents/、.omp/agents/、.opencode/agents/、.pi/ 和 AGENTS.md。")
    print("  2. 成员在 Claude Code 中首次打开项目时，信任对话框默认选中 No, exit，需选 Yes, I trust this folder；Pi 首次打开也需确认信任。")
    return 0


def cmd_uninstall(project: Path) -> int:
    lock_path = project / LOCK_REL
    lock = _load_lock_at(lock_path)
    if lock is None:
        if _load_lock_at(project / LEGACY_LOCK_REL) is not None:
            print(f"检测到旧版布局，请先运行 ./jstack update --project {project}", file=sys.stderr)
            return 1
        print(f"未安装（缺少 {LOCK_REL}）：{project}")
        return 0

    lock_files: dict[str, str] = dict(lock["files"])
    lock_agents = lock.get("agents_md") if isinstance(lock.get("agents_md"), dict) else None
    lock_pi = lock.get("pi_settings") if isinstance(lock.get("pi_settings"), dict) else None

    removed: list[str] = []
    kept_files: dict[str, str] = {}
    kept_reasons: list[str] = []

    for rel, locked_hash in sorted(lock_files.items()):
        if _has_symlink_component(project, rel):
            kept_files[rel] = locked_hash
            kept_reasons.append(f"{rel}（路径含符号链接）")
            continue
        target = project / rel
        if not target.exists():
            removed.append(rel)
            continue
        if not target.is_file():
            kept_files[rel] = locked_hash
            kept_reasons.append(f"{rel}（已变为非普通文件）")
            continue
        if content_digest(target.read_bytes()) != locked_hash:
            kept_files[rel] = locked_hash
            kept_reasons.append(f"{rel}（已被修改）")
            continue
        target.unlink()
        removed.append(rel)

    # .pi/settings.json cleanup
    kept_pi: dict[str, Any] | None = None
    if lock_pi is not None:
        if _has_symlink_component(project, PI_SETTINGS_REL):
            kept_pi = lock_pi
            kept_reasons.append(f"{PI_SETTINGS_REL}（路径含符号链接）")
        else:
            pi_path = project / PI_SETTINGS_REL
            if pi_path.exists():
                if not pi_path.is_file():
                    kept_pi = lock_pi
                    kept_reasons.append(f"{PI_SETTINGS_REL}（已变为非普通文件）")
                else:
                    try:
                        data = json.loads(pi_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        kept_pi = lock_pi
                        kept_reasons.append(f"{PI_SETTINGS_REL}（非法 JSON）")
                    else:
                        if not isinstance(data, dict) or ("skills" in data and not isinstance(data["skills"], list)):
                            kept_pi = lock_pi
                            kept_reasons.append(f"{PI_SETTINGS_REL}（格式无效）")
                        elif isinstance(data.get("skills"), list) and PI_SKILLS_ENTRY in data["skills"]:
                            new_data = dict(data)
                            remaining = [x for x in data["skills"] if x != PI_SKILLS_ENTRY]
                            if not remaining and lock_pi.get("created_skills_key"):
                                new_data.pop("skills", None)
                            else:
                                new_data["skills"] = remaining
                            if lock_pi.get("created") and not new_data:
                                pi_path.unlink()
                                removed.append(PI_SETTINGS_REL)
                            else:
                                payload = (json.dumps(new_data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                                atomic_write_bytes(pi_path, payload, mode=0o644)

    # AGENTS.md cleanup
    kept_agents: dict[str, Any] | None = None
    if lock_agents is not None:
        agents_existing = _read_agents_md(project)
        if agents_existing is not None:
            try:
                agents_text = agents_existing.decode("utf-8")
            except UnicodeDecodeError:
                kept_agents = lock_agents
                kept_reasons.append("AGENTS.md（非有效 UTF-8 文件）")
            else:
                b_status, b_span = _find_agents_block(agents_text)
                if b_status == "invalid":
                    kept_agents = lock_agents
                    kept_reasons.append("AGENTS.md（jstack 受管标记不完整或重复）")
                elif b_status == "ok" and b_span is not None:
                    cur_block_hash = content_digest(agents_text[b_span[0]:b_span[1]].encode("utf-8"))
                    locked_block_hash = lock_agents.get("block_sha256")
                    if locked_block_hash and cur_block_hash != locked_block_hash:
                        kept_agents = lock_agents
                        kept_reasons.append("AGENTS.md（受管块已被修改）")
                    else:
                        stripped, _ = _strip_agents_block(agents_existing)
                        if stripped is None and lock_agents.get("created"):
                            (project / AGENTS_MD_REL).unlink()
                        elif stripped is not None:
                            atomic_write_bytes(project / AGENTS_MD_REL, stripped, mode=0o644)
                        else:
                            atomic_write_bytes(project / AGENTS_MD_REL, b"", mode=0o644)

    if removed:
        _remove_empty_parents(project, set(removed))

    if kept_files or kept_agents is not None or kept_pi is not None:
        new_lock = dict(lock)
        new_lock["files"] = kept_files
        if kept_agents is not None:
            new_lock["agents_md"] = kept_agents
        else:
            new_lock.pop("agents_md", None)
        if kept_pi is not None:
            new_lock["pi_settings"] = kept_pi
        else:
            new_lock.pop("pi_settings", None)
        payload = (json.dumps(new_lock, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        atomic_write_bytes(lock_path, payload, mode=0o644)
        print(f"已卸载未改动文件（{len(removed)} 个），以下文件已被改动或异常，已保留：")
        for r in kept_reasons:
            print(f"  - {r}")
        return 1

    if lock_path.is_file() and not lock_path.is_symlink():
        lock_path.unlink()
    _remove_empty_parents(project, {LOCK_REL})
    print(f"✓ 已完全卸载项目级 jstack：{project}（删除 {len(removed)} 个文件）")
    return 0


def _warn_personal_overlap() -> list[str]:
    found: set[str] = set()
    try:
        import doctor

        for h in PERSONAL_HOST_NAMES:
            try:
                _, rep = doctor.check_one_harness(h)
                if isinstance(rep, dict) and rep.get("status") != "not_installed":
                    found.add(h)
            except Exception:
                continue
    except Exception:
        pass
    cfg_path = user_config_path()
    data = read_json(cfg_path)
    if isinstance(data, dict) and isinstance(data.get("harnesses"), dict):
        for h in PERSONAL_HOST_NAMES:
            if h in data["harnesses"]:
                found.add(h)
    if not found:
        return []
    ordered = sorted(found)
    msgs = [
        f"警告：检测到个人安装（{', '.join(ordered)}），与项目安装同时存在时同名技能会重复出现"
        "（Claude Code 中个人安装带 pstack:/matt:/jstack: 前缀）"
    ]
    if "claude-code" in found:
        msgs.append(
            "警告：Cursor 默认开启 thirdPartyExtensibility，会读取 ~/.claude 下的插件；"
            "用 Cursor 打开本项目时，Claude Code 的个人安装也会重复出现"
        )
    return msgs


def cmd_doctor(project: Path) -> int:
    lock = _load_lock_at(project / LOCK_REL)
    if lock is None:
        if _load_lock_at(project / LEGACY_LOCK_REL) is not None:
            print(f"检测到旧版布局，请先运行 ./jstack update --project {project}")
            return 1
        print(f"未安装（缺少 {LOCK_REL}）：{project}")
        return 1

    lock_files: dict[str, str] = dict(lock["files"])
    lock_agents = lock.get("agents_md") if isinstance(lock.get("agents_md"), dict) else None
    lock_jstack = lock.get("jstack") if isinstance(lock.get("jstack"), dict) else {}
    lock_ver = str(lock_jstack.get("version") or "unknown")

    missing: list[str] = []
    modified: list[str] = []

    for rel, locked_hash in sorted(lock_files.items()):
        if _has_symlink_component(project, rel):
            modified.append(f"{rel}（路径含符号链接）")
            continue
        target = project / rel
        if not target.exists():
            missing.append(rel)
            continue
        if not target.is_file():
            modified.append(f"{rel}（非普通文件）")
            continue
        if content_digest(target.read_bytes()) != locked_hash:
            modified.append(rel)

    # Check .pi/settings.json entry
    if _has_symlink_component(project, PI_SETTINGS_REL):
        modified.append(f"{PI_SETTINGS_REL}（路径含符号链接）")
    else:
        pi_path = project / PI_SETTINGS_REL
        if not pi_path.exists():
            missing.append(f"{PI_SETTINGS_REL}（缺少 {PI_SKILLS_ENTRY}）")
        elif not pi_path.is_file():
            modified.append(f"{PI_SETTINGS_REL}（非普通文件）")
        else:
            pi_data = read_json(pi_path)
            if not isinstance(pi_data, dict) or ("skills" in pi_data and not isinstance(pi_data["skills"], list)):
                modified.append(f"{PI_SETTINGS_REL}（格式无效）")
            elif not isinstance(pi_data.get("skills"), list) or PI_SKILLS_ENTRY not in pi_data["skills"]:
                missing.append(f"{PI_SETTINGS_REL}（缺少 {PI_SKILLS_ENTRY}）")

    # Check AGENTS.md managed block
    agents_existing = _read_agents_md(project)
    if agents_existing is None:
        missing.append("AGENTS.md（受管块缺失）")
    else:
        try:
            agents_text = agents_existing.decode("utf-8")
        except UnicodeDecodeError:
            modified.append("AGENTS.md（非有效 UTF-8 文件）")
        else:
            b_status, b_span = _find_agents_block(agents_text)
            if b_status == "absent":
                missing.append("AGENTS.md（缺少 jstack 受管块）")
            elif b_status == "invalid" or b_span is None:
                modified.append("AGENTS.md（jstack 受管标记不完整或重复）")
            elif lock_agents and lock_agents.get("block_sha256"):
                cur_block_hash = content_digest(agents_text[b_span[0]:b_span[1]].encode("utf-8"))
                if cur_block_hash != lock_agents["block_sha256"]:
                    modified.append("AGENTS.md（受管块已被修改）")

    warnings: list[str] = []
    cur_ver: str | None = None
    try:
        cur_ver = _jstack_version_from_dist()
    except ProjectError:
        pass
    if cur_ver and lock_ver != cur_ver:
        warnings.append(f"提示：项目锁版本为 {lock_ver}，当前 jstack 为 {cur_ver}，可运行 ./jstack update --project {project}")
    warnings.extend(_warn_personal_overlap())

    ok = not missing and not modified
    if ok:
        print(f"✓ 项目级安装健康：{project}（jstack {lock_ver}，受管文件 {len(lock_files)} 个）")
    else:
        print(f"✗ 项目级安装异常：{project}（jstack {lock_ver}）")
        if missing:
            print("缺失：")
            for m in missing:
                print(f"  - {m}")
        if modified:
            print("已改动：")
            for m in modified:
                print(f"  - {m}")
    for w in warnings:
        print(w)
    return 0 if ok else 1


def parse_args(argv: list[str]) -> tuple[str, str]:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        raise SystemExit(0)
    action = argv[0]
    if action not in ("install", "update", "uninstall", "doctor"):
        raise ProjectError(f"未知操作：{action}\n{USAGE}", code=2)

    rest = argv[1:]
    if any(a in ("-h", "--help") for a in rest):
        print(USAGE, end="")
        raise SystemExit(0)

    project: str | None = None
    i = 0
    while i < len(rest):
        tok = rest[i]
        flag = tok.split("=", 1)[0]
        if flag in ("--harness", "--dest"):
            raise ProjectError(f"--project 不能与 {flag} 同时使用\n{USAGE}", code=2)
        if tok == "--project":
            if i + 1 >= len(rest):
                raise ProjectError("--project 后必须指定仓库目录", code=2)
            project = rest[i + 1]
            i += 2
        elif tok.startswith("--project="):
            project = tok.split("=", 1)[1]
            i += 1
        else:
            raise ProjectError(f"未知参数：{tok}\n{USAGE}", code=2)

    if project is None:
        raise ProjectError(f"{action} 需要指定 --project <仓库目录>\n{USAGE}", code=2)
    return action, project


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    try:
        action, raw_project = parse_args(raw)
        project = validate_project_dir(raw_project)
        if action in ("install", "update"):
            return cmd_install(project)
        if action == "uninstall":
            return cmd_uninstall(project)
        if action == "doctor":
            return cmd_doctor(project)
        raise ProjectError(f"未知操作：{action}", code=2)
    except ProjectError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return exc.code
    except BrokenPipeError:
        return 141
    except OSError as exc:
        print(f"jstack: 文件操作失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
