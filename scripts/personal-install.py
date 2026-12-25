#!/usr/bin/env python3
"""JStack v6 personal installer, updater, and uninstaller across 6 harnesses + self-contained generic export."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from jstack_core import (
    CoreError,
    DIST_HARNESSES,
    JSTACK_VERSION,
    build_dist,
    is_dist_fresh_and_intact,
    load_jstack_json,
    sync_route_workflow_table,
)

ROOT = Path(os.environ["JSTACK_ROOT"]).resolve() if os.environ.get("JSTACK_ROOT") else Path(__file__).resolve().parent.parent
MARKETPLACE = "jstack"
ALL_PLUGINS = ("pstack", "matt", "jstack")
LEGACY_V5_PLUGINS = ("flow", "spec")
SUPPORTED_HARNESSES = ("claude-code", "codex", "pi", "omp", "cursor", "opencode", "generic")
MODEL_TIERS = ("deep", "main", "light", "other")
MODEL_RULE_MARKER = "# managed by jstack"
IGNORED_NAMES = {".DS_Store"}
IGNORED_DIRS = {"node_modules", "__pycache__"}
REMOVED_FLAGS = {
    "--plugins", "--scope", "--all", "--repo", "--local-only", "--entry-mode",
    "--vendor-mode", "--harnesses", "--dry-run",
    "--with-pi-recommended", "--no-pi-recommended",
}

INSTALL_HINT = '提示：可在宿主的全局说明里加一句“改代码、写需求、评审、开 PR 之前，先读 `route` 技能”。'

USAGE = """用法：
  jstack install --harness <claude-code|codex|pi|omp|cursor|opencode|generic> [--dest <目录>]
  jstack update [版本]
  jstack uninstall --harness <claude-code|codex|pi|omp|cursor|opencode|generic> [--dest <目录>]

说明：
  - install 把该宿主记进 ~/.config/jstack/config.json，装入 pstack、matt、jstack（内含 route）。
  - generic 通过 --dest <目录> 导出自包含的 <目录>/route/（含相对路径 here.md 与 upstream/）。
  - update 不带参数更新到最新 main，带版本/提交可退回，按 config.json 重装已列出的宿主。
  - uninstall 只删 jstack 安装且未被用户改动的文件，并从 config.json 去掉该宿主。
"""


class InstallError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_json_strict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InstallError(f"无法读取 JSON 文件 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise InstallError(f"配置文件不是 JSON 对象：{path}")
    return data


def read_json_text(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def atomic_write_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keep_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() and not path.is_symlink() else mode
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if keep_mode is not None:
            tmp.chmod(keep_mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def write_receipt(path: Path, data: dict[str, Any]) -> None:
    payload = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    atomic_write_bytes(path, payload, mode=0o644)


def load_receipt(path: Path) -> dict[str, Any] | None:
    data = read_json(path)
    return data if isinstance(data, dict) and isinstance(data.get("files"), dict) else None


def remove_if_empty(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            path.rmdir()
    except OSError:
        pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- Paths & User Config ----
def user_config_path() -> Path:
    if env_p := os.environ.get("JSTACK_CONFIG"):
        return Path(env_p)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "jstack/config.json"


def cursor_home_dir() -> Path:
    if env_p := os.environ.get("CURSOR_HOME"):
        return Path(env_p)
    if env_pdir := os.environ.get("CURSOR_PLUGINS_DIR"):
        return Path(env_pdir).parent
    return Path.home() / ".cursor"


def cursor_plugins_dir() -> Path:
    if env_dir := os.environ.get("CURSOR_PLUGINS_DIR"):
        return Path(env_dir)
    return cursor_home_dir() / "plugins"


def pi_agent_dir() -> Path:
    val = os.environ.get("PI_CODING_AGENT_DIR") or os.environ.get("PI_AGENT_DIR")
    return Path(val) if val else Path.home() / ".pi/agent"


def claude_config_dir() -> Path:
    val = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(val) if val else Path.home() / ".claude"


def omp_plugins_dir() -> Path:
    val = os.environ.get("OMP_PLUGINS_DIR")
    return Path(val) if val else Path.home() / ".omp/plugins"


def codex_home_dir() -> Path:
    val = os.environ.get("CODEX_HOME")
    return Path(val) if val else Path.home() / ".codex"


def verify_opencode_v2() -> None:
    oc_bin = shutil.which("opencode")
    if not oc_bin:
        raise InstallError("需要 OpenCode 2 CLI（opencode），未在 PATH 中找到")
    try:
        proc = subprocess.run([oc_bin, "--version"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallError(f"无法检查 opencode 版本：{exc}") from exc
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    m = re.search(r"\bv?(\d+)\.(\d+)(?:\.\d+)?\b", out)
    if not m:
        raise InstallError(f"无法识别 opencode 版本号（输出：{out or f'exit {proc.returncode}'}）")
    major = int(m.group(1))
    if major < 2:
        raise InstallError(f"检测到 OpenCode {m.group(0)}（1.x 不支持）；请先升级到 OpenCode 2 后再安装")


def opencode_config_dir() -> Path:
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
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "opencode"


def default_user_config() -> dict[str, Any]:
    return {
        "harnesses": {},
        "matt": {"tracker": "github", "domain_docs": "single"},
        "self_merge": [],
    }


def load_or_init_user_config(*, create_if_missing: bool) -> dict[str, Any]:
    cpath = user_config_path()
    if cpath.is_symlink():
        raise InstallError(f"配置文件是符号链接，拒绝读写：{cpath}")
    if cpath.exists():
        cfg = read_json_strict(cpath)
    else:
        cfg = default_user_config()
        if create_if_missing:
            save_user_config(cfg)
    harnesses = cfg.get("harnesses")
    if harnesses is None:
        cfg["harnesses"] = {}
    elif not isinstance(harnesses, dict):
        raise InstallError(f"{cpath} 中的 harnesses 必须是 JSON 对象")
    matt = cfg.get("matt")
    if matt is None:
        cfg["matt"] = {"tracker": "github", "domain_docs": "single"}
    elif not isinstance(matt, dict):
        raise InstallError(f"{cpath} 中的 matt 必须是 JSON 对象")
    else:
        cfg["matt"].setdefault("tracker", "github")
        cfg["matt"].setdefault("domain_docs", "single")
    sm = cfg.get("self_merge")
    if sm is None:
        cfg["self_merge"] = []
    elif not isinstance(sm, list) or any(not isinstance(x, str) for x in sm):
        raise InstallError(f"{cpath} 中的 self_merge 必须是字符串数组")
    return cfg


def save_user_config(cfg: dict[str, Any]) -> None:
    cpath = user_config_path()
    if cpath.is_symlink():
        raise InstallError(f"配置文件是符号链接，拒绝写入：{cpath}")
    payload = (json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(cpath, payload, mode=0o644)


# ---- Models, pstack_roles, pstack-models.{md,mdc}, and here.md ----
def compute_role_models(repo_cfg: dict[str, Any], harness_cfg: dict[str, Any]) -> list[tuple[str, str]]:
    pstack_roles = repo_cfg.get("pstack_roles") or {}
    tiers: dict[str, str] = {}
    for t in MODEL_TIERS:
        raw = harness_cfg.get(t)
        if raw is not None and not isinstance(raw, str):
            raise InstallError(f"config.json 模型档位 {t} 必须是字符串")
        tiers[t] = (raw or "").strip()

    resolved: list[tuple[str, str]] = []
    for role, slots in pstack_roles.items():
        vals: list[str] = []
        for slot in slots:
            if slot == "other":
                if tiers["other"]:
                    vals.append(tiers["other"])
            else:
                vals.append(tiers.get(slot) or "inherit-parent")
        if not vals:
            vals = ["inherit-parent"]
        resolved.append((role, ", ".join(vals)))
    return resolved


def render_model_rule_file(harness: str, role_models: list[tuple[str, str]]) -> bytes:
    lines: list[str] = []
    if harness == "cursor":
        lines.extend([
            "---",
            "description: pstack per-role model choices (overrides skill defaults)",
            "alwaysApply: true",
            "---",
        ])
    lines.extend([
        "# pstack model configuration. One line per role. Delete a line to fall back to the skill default.",
        f"{MODEL_RULE_MARKER} — 修改 ~/.config/jstack/config.json 后运行 ./jstack update 更新。",
        "# defaults: 3",
        "# budget: large (xhigh)",
    ])
    for role, val in role_models:
        lines.append(f"{role}: {val}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def model_rule_target(harness: str) -> Path | None:
    if harness == "claude-code":
        return claude_config_dir() / "rules/pstack-models.md"
    if harness == "cursor":
        return cursor_home_dir() / "rules/pstack-models.mdc"
    return None


def sync_model_rule(harness: str, role_models: list[tuple[str, str]], receipt: dict[str, Any] | None) -> str | None:
    target = model_rule_target(harness)
    if target is None:
        return None
    wanted = render_model_rule_file(harness, role_models)
    wanted_sha = sha256_bytes(wanted)
    recorded_sha = (receipt or {}).get("model_rule_sha256")

    if target.is_symlink():
        print(f"! {target} 是符号链接，未覆盖；请自行核对模型配置。")
        return "user-owned"

    if target.exists():
        actual = target.read_bytes()
        actual_sha = sha256_bytes(actual)
        actual_text = actual.decode("utf-8", errors="replace")
        if recorded_sha == "user-owned":
            is_jstack_owned = False
        elif isinstance(recorded_sha, str) and len(recorded_sha) == 64:
            is_jstack_owned = (actual_sha == recorded_sha)
        else:
            is_jstack_owned = (receipt is None and MODEL_RULE_MARKER in actual_text)
        if not is_jstack_owned:
            wanted_text = wanted.decode("utf-8")
            diff = "".join(difflib.unified_diff(
                actual_text.splitlines(keepends=True),
                wanted_text.splitlines(keepends=True),
                fromfile=f"{target} (现有文件)",
                tofile=f"{target} (jstack 建议值)",
            ))
            print(f"! {target} 已存在且非 jstack 独占写入，保留原文件不覆盖；差异如下：")
            if diff.strip():
                print(diff.rstrip())
            return "user-owned"
        if actual == wanted:
            return wanted_sha

    atomic_write_bytes(target, wanted, mode=0o644)
    return wanted_sha


def remove_model_rule_if_owned(harness: str, receipt: dict[str, Any] | None) -> None:
    target = model_rule_target(harness)
    if target is None or not target.exists() or target.is_symlink():
        return
    recorded_sha = (receipt or {}).get("model_rule_sha256")
    if not isinstance(recorded_sha, str) or len(recorded_sha) != 64:
        return
    if sha256_bytes(target.read_bytes()) == recorded_sha:
        target.unlink()
        remove_if_empty(target.parent)


def render_here_md(
    harness: str,
    pstack_ref: str,
    matt_ref: str,
    role_models: list[tuple[str, str]],
    matt_cfg: dict[str, Any],
    self_merge: list[str],
) -> bytes:
    adapter_rel = f"harness/{harness}.md"
    tracker = str(matt_cfg.get("tracker") or "github").strip() or "github"
    domain_docs = str(matt_cfg.get("domain_docs") or "single").strip() or "single"
    clean_sm = [x.strip() for x in self_merge if x.strip()]
    sm_str = f"{', '.join(clean_sm)}（没列的都要用户点名）" if clean_sm else "无（都要用户点名）"
    lines = [
        f"- 宿主：{harness}",
        f"- 对照表：{adapter_rel}",
        f"- `<pstack>`：{pstack_ref}",
        f"- `<matt>`：{matt_ref}",
        "- 模型：",
    ]
    for role, val in role_models:
        lines.append(f"  - {role}: {val}")
    lines.append(f"- 可以自己合：{sm_str}")
    lines.append(f"- matt 在新仓的默认答案：任务系统 {tracker}，领域文档 {domain_docs}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _has_any_skill_md(base_dir: Path) -> bool:
    sroot = base_dir / "skills"
    return base_dir.is_dir() and sroot.is_dir() and any(p.is_file() for p in sroot.rglob("SKILL.md"))


def verify_here_paths_exist(route_dir: Path, harness: str, pstack_dir: Path, matt_dir: Path) -> None:
    here_file = route_dir / "here.md"
    adapter_file = route_dir / "harness" / f"{harness}.md"
    p_expect_skills = _has_any_skill_md(ROOT / "dist/claude-code/pstack")
    m_expect_skills = _has_any_skill_md(ROOT / "dist/claude-code/matt")
    checks = [
        (here_file, here_file.is_file()),
        (adapter_file, adapter_file.is_file()),
        (pstack_dir, _has_any_skill_md(pstack_dir) if p_expect_skills else pstack_dir.is_dir()),
        (matt_dir, _has_any_skill_md(matt_dir) if m_expect_skills else matt_dir.is_dir()),
    ]
    missing = [str(p) for p, ok in checks if not ok]
    if missing:
        raise InstallError(f"{harness} 安装后路径校验失败，缺失：{', '.join(missing)}")


# ---- Tree Scanning & Ownership ----
def scan_tree_files(
    dir_path: Path,
    *,
    ignore_node_modules: bool = True,
    ignore_rel_paths: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    skip_rels = {p.strip("/") for p in (ignore_rel_paths or set()) if p.strip("/")}
    result: dict[str, dict[str, Any]] = {}
    for dp, dirs, files in os.walk(dir_path, followlinks=False):
        cur = Path(dp)
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            if d == "__pycache__" or d in IGNORED_NAMES or (ignore_node_modules and d == "node_modules"):
                continue
            rel_d = (cur / d).relative_to(dir_path).as_posix()
            if rel_d in skip_rels:
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs
        orig_dirs = list(dirs)
        for d in orig_dirs:
            p = cur / d
            if p.is_symlink():
                dirs.remove(d)
                rel = p.relative_to(dir_path).as_posix()
                result[rel] = {"kind": "symlink", "target": os.readlink(p)}
        visible_files: list[str] = []
        for name in sorted(files):
            if name in IGNORED_NAMES or name.endswith(".pyc"):
                continue
            rel_f = (cur / name).relative_to(dir_path).as_posix()
            if rel_f in skip_rels:
                continue
            visible_files.append(name)
        if cur != dir_path and not visible_files and not orig_dirs:
            rel = cur.relative_to(dir_path).as_posix()
            result[rel] = {"kind": "empty_dir"}
        for name in visible_files:
            p = cur / name
            rel = p.relative_to(dir_path).as_posix()
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                result[rel] = {"kind": "symlink", "target": os.readlink(p)}
            elif stat.S_ISREG(st.st_mode):
                result[rel] = {
                    "kind": "file",
                    "sha256": sha256_bytes(p.read_bytes()),
                    "executable": bool(st.st_mode & stat.S_IXUSR),
                }
            else:
                result[rel] = {"kind": "other"}
    return result


def diff_trees(actual: dict[str, dict[str, Any]], expected: dict[str, dict[str, Any]]) -> list[str]:
    diffs: list[str] = []
    for k in sorted(set(expected) - set(actual)):
        diffs.append(f"缺失文件：{k}")
    for k in sorted(set(actual) - set(expected)):
        diffs.append(f"发现额外文件：{k}")
    for k in sorted(set(actual) & set(expected)):
        if actual[k] != expected[k]:
            diffs.append(f"内容或属性已改动：{k}")
    return diffs


def verify_dir_matches(
    dir_path: Path,
    expected: dict[str, dict[str, Any]],
    *,
    ignore_node_modules: bool = True,
    ignore_rel_paths: set[str] | None = None,
) -> list[str]:
    if dir_path.is_symlink():
        return [f"目标路径是符号链接：{dir_path}"]
    if not dir_path.is_dir():
        return [f"目标路径不是普通目录：{dir_path}"]
    return diff_trees(scan_tree_files(dir_path, ignore_node_modules=ignore_node_modules, ignore_rel_paths=ignore_rel_paths), expected)


def _is_jstack_generated_here_md(path: Path, harness: str) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    lines = text.splitlines()
    if len(lines) < 7:
        return False
    if lines[0] != f"- 宿主：{harness}":
        return False
    if lines[1] != f"- 对照表：harness/{harness}.md":
        return False
    if not lines[2].startswith("- `<pstack>`：") or not lines[3].startswith("- `<matt>`："):
        return False
    if lines[4] != "- 模型：":
        return False
    if not lines[-2].startswith("- 可以自己合："):
        return False
    if not lines[-1].startswith("- matt 在新仓的默认答案："):
        return False
    return all(ln.startswith("  - ") and ": " in ln for ln in lines[5:-2])


def check_target_ownership(
    target: Path,
    receipt: dict[str, Any] | None,
    fallback_src: Path | None,
    label: str,
    *,
    ignore_node_modules: bool = True,
    ignore_rel_paths: set[str] | None = None,
    fallback_here: tuple[str, str] | None = None,
) -> tuple[bool, list[str]]:
    if target.parent.is_symlink():
        return False, [f"{label} 的父目录是符号链接，拒绝写入或删除：{target.parent}"]
    if target.is_symlink():
        return False, [f"{label} 是符号链接，拒绝覆盖或删除：{target}"]
    if not target.exists():
        return True, []
    if not target.is_dir():
        return False, [f"{label} 不是普通目录：{target}"]
    receipt_errs: list[str] = []
    if receipt is not None:
        diffs = verify_dir_matches(target, receipt["files"], ignore_node_modules=ignore_node_modules, ignore_rel_paths=ignore_rel_paths)
        if not diffs:
            return True, []
        receipt_errs = [f"{label}：{d}" for d in diffs]
    if fallback_src is not None and fallback_src.is_dir():
        fb_ign = set(ignore_rel_paths or set())
        if fallback_here is not None:
            h_name, here_rel = fallback_here
            if _is_jstack_generated_here_md(target / here_rel, h_name):
                fb_ign.add(here_rel)
        diffs = diff_trees(
            scan_tree_files(target, ignore_node_modules=ignore_node_modules, ignore_rel_paths=fb_ign),
            scan_tree_files(fallback_src, ignore_node_modules=ignore_node_modules),
        )
        if not diffs:
            return True, []
    if receipt_errs:
        return False, receipt_errs
    return False, [f"{label} 已存在且无法证明由 JStack 独占管理（无匹配回执且与构建树不同）：{target}"]


def copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for dp, dirs, files in os.walk(src, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        cur = Path(dp)
        rel_dir = cur.relative_to(src)
        target_dir = dst / rel_dir if rel_dir != Path(".") else dst
        target_dir.mkdir(parents=True, exist_ok=True)
        for d in list(dirs):
            p = cur / d
            if p.is_symlink():
                dirs.remove(d)
                (target_dir / d).symlink_to(os.readlink(p))
        for name in sorted(files):
            if name in IGNORED_NAMES or name.endswith(".pyc"):
                continue
            sp = cur / name
            tp = target_dir / name
            if sp.is_symlink():
                tp.symlink_to(os.readlink(sp))
            else:
                shutil.copy2(sp, tp)


def replace_dir_atomic(src_tree: Path, target: Path, *, extra_files: dict[str, bytes] | None = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}.new-", dir=target.parent))
    backup: Path | None = None
    try:
        copy_tree(src_tree, tmp_dir)
        for rel, data in (extra_files or {}).items():
            fp = tmp_dir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(data)
        if target.exists():
            backup = Path(tempfile.mkdtemp(prefix=f".{target.name}.bak-", dir=target.parent))
            backup.rmdir()
            os.replace(target, backup)
        os.replace(tmp_dir, target)
    except BaseException:
        if backup is not None and backup.exists() and not target.exists():
            os.replace(backup, target)
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    else:
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def dist_harness_name(harness: str) -> str:
    return "opencode" if harness == "generic" else harness


def ensure_dist_ready() -> dict[str, Any]:
    try:
        repo_cfg = load_jstack_json(ROOT)
        sync_route_workflow_table(ROOT)
        if not is_dist_fresh_and_intact(ROOT):
            build_dist(ROOT)
        return repo_cfg
    except CoreError as exc:
        raise InstallError(str(exc)) from exc


def dist_plugin_dir(harness: str, plugin: str) -> Path:
    return ROOT / "dist" / dist_harness_name(harness) / plugin


def plugin_version(repo_cfg: dict[str, Any], plugin: str) -> str:
    if plugin == "jstack":
        return JSTACK_VERSION
    return str(repo_cfg["sources"][plugin]["version"])


def run_cli(argv: list[str], *, env_extra: dict[str, str] | None = None, check_ok: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    try:
        proc = subprocess.run(argv, env=env, text=True, capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallError(f"执行命令失败（{' '.join(argv)}）：{exc}") from exc
    if check_ok and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise InstallError(f"命令失败（{' '.join(argv)}）：{detail or f'exit {proc.returncode}'}")
    return proc


def _here_file_entry(here_bytes: bytes) -> dict[str, Any]:
    return {"kind": "file", "sha256": sha256_bytes(here_bytes), "executable": False}


def _available_agent_names(dist_pstack_dir: Path | None) -> tuple[str, ...]:
    if dist_pstack_dir is not None and (dist_pstack_dir / "agents").is_dir():
        found = tuple(sorted(p.stem for p in (dist_pstack_dir / "agents").glob("*.md") if p.is_file()))
        return found
    return ()


def _check_custom_agent_ownership(
    agents_dir: Path,
    receipt: dict[str, Any] | None,
    dist_pstack_dir: Path | None,
    label: str,
    *,
    recorded_only: bool = False,
) -> None:
    recorded = (receipt or {}).get("agent_files") or {}
    if recorded_only:
        names = sorted(recorded.keys())
    else:
        names = sorted(set(recorded.keys()) | set(_available_agent_names(dist_pstack_dir)))
    for name in names:
        ap = agents_dir / f"{name}.md"
        if not ap.exists() and not ap.is_symlink():
            continue
        if ap.is_symlink() or not ap.is_file():
            raise InstallError(f"{label} agent 不是普通文件，拒绝覆盖或删除：{ap}")
        actual_sha = sha256_bytes(ap.read_bytes())
        expected_sha = recorded.get(name)
        if expected_sha:
            if actual_sha != expected_sha:
                raise InstallError(f"{label} agent 已被用户修改，停止操作：{ap}")
        else:
            dist_agent = (dist_pstack_dir / "agents" / f"{name}.md") if dist_pstack_dir else None
            if not (dist_agent and dist_agent.is_file() and sha256_bytes(dist_agent.read_bytes()) == actual_sha):
                raise InstallError(f"{label} agent 已存在且无法证明由 JStack 生成，停止操作：{ap}")


# ---- Cursor ----
def cursor_sync(repo_cfg: dict[str, Any], role_models: list[tuple[str, str]], matt_cfg: dict[str, Any], self_merge: list[str]) -> bool:
    pdir = cursor_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    for leg in LEGACY_V5_PLUGINS:
        if (pdir / "local" / leg).exists() or (receipts_dir / f"{leg}.json").exists():
            raise InstallError(f"检测到旧版 v5 Cursor 插件 {leg}，请先用旧版卸载后再安装 v6：{pdir / 'local' / leg}")

    plans = []
    for p in ALL_PLUGINS:
        sdir = dist_plugin_dir("cursor", p)
        ver = plugin_version(repo_cfg, p)
        target = pdir / "local" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        ignore_nm = (p == "pstack")
        ok, errs = check_target_ownership(
            target, receipt, sdir, f"Cursor {p}",
            ignore_node_modules=ignore_nm,
            fallback_here=("cursor", "skills/route/here.md") if p == "jstack" else None,
        )
        if not ok:
            raise InstallError("；".join(errs))
        plans.append((p, sdir, ver, target, rpath, receipt, ignore_nm))

    fresh_any = False
    for p, sdir, ver, target, rpath, receipt, ignore_nm in plans[:2]:
        src_files = scan_tree_files(sdir, ignore_node_modules=ignore_nm)
        if target.is_dir() and not diff_trees(scan_tree_files(target, ignore_node_modules=ignore_nm), src_files):
            if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                write_receipt(rpath, {"harness": "cursor", "plugin": p, "version": ver, "install_path": str(target), "files": src_files})
            print(f"✓ Cursor {p} 已是当前版本 {ver}（无变化）")
        else:
            replace_dir_atomic(sdir, target)
            write_receipt(rpath, {"harness": "cursor", "plugin": p, "version": ver, "install_path": str(target), "files": src_files})
            action = "已更新" if receipt is not None else "已安装"
            fresh_any = fresh_any or (receipt is None)
            print(f"✓ Cursor {p} {action}至 {target}（{ver}）")

    _, j_sdir, j_ver, j_target, j_rpath, j_receipt, _ = plans[2]
    pstack_target = pdir / "local/pstack"
    matt_target = pdir / "local/matt"
    here_bytes = render_here_md(
        "cursor",
        str(pstack_target.resolve(strict=False)),
        str(matt_target.resolve(strict=False)),
        role_models, matt_cfg, self_merge,
    )
    expected_j_files = scan_tree_files(j_sdir)
    expected_j_files["skills/route/here.md"] = _here_file_entry(here_bytes)
    rule_sha = sync_model_rule("cursor", role_models, j_receipt)

    if j_target.is_dir() and not diff_trees(scan_tree_files(j_target), expected_j_files):
        if j_receipt is None or j_receipt.get("version") != j_ver or j_receipt.get("files") != expected_j_files or j_receipt.get("model_rule_sha256") != rule_sha:
            write_receipt(j_rpath, {"harness": "cursor", "plugin": "jstack", "version": j_ver, "install_path": str(j_target), "files": expected_j_files, "model_rule_sha256": rule_sha})
        print(f"✓ Cursor jstack 已是当前版本 {j_ver}（无变化）")
    else:
        base_only = scan_tree_files(j_sdir)
        actual_no_here = scan_tree_files(j_target, ignore_rel_paths={"skills/route/here.md"}) if j_target.is_dir() else None
        if actual_no_here is not None and not diff_trees(actual_no_here, base_only):
            atomic_write_bytes(j_target / "skills/route/here.md", here_bytes, mode=0o644)
        else:
            replace_dir_atomic(j_sdir, j_target, extra_files={"skills/route/here.md": here_bytes})
        write_receipt(j_rpath, {"harness": "cursor", "plugin": "jstack", "version": j_ver, "install_path": str(j_target), "files": expected_j_files, "model_rule_sha256": rule_sha})
        action = "已更新" if j_receipt is not None else "已安装"
        fresh_any = fresh_any or (j_receipt is None)
        print(f"✓ Cursor jstack {action}至 {j_target}（{j_ver}）")

    verify_here_paths_exist(j_target / "skills/route", "cursor", pstack_target, matt_target)
    return fresh_any


def cursor_uninstall() -> None:
    pdir = cursor_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    plans = []
    j_receipt = load_receipt(receipts_dir / "jstack.json")
    for p in reversed(ALL_PLUGINS):
        target = pdir / "local" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        sdir = dist_plugin_dir("cursor", p) if dist_plugin_dir("cursor", p).is_dir() else None
        if not target.exists() and not target.is_symlink():
            plans.append((p, target, rpath, False))
            continue
        ok, errs = check_target_ownership(
            target, receipt, sdir, f"Cursor {p}",
            ignore_node_modules=(p == "pstack"),
            fallback_here=("cursor", "skills/route/here.md") if p == "jstack" else None,
        )
        if not ok:
            raise InstallError("；".join(errs))
        plans.append((p, target, rpath, True))

    for p, target, rpath, existed in plans:
        if existed:
            shutil.rmtree(target)
            print(f"✓ 已卸载 Cursor {p}（{target}）")
        else:
            print(f"- Cursor 未安装 {p}，无需卸载")
        if rpath.exists():
            rpath.unlink()
    remove_model_rule_if_owned("cursor", j_receipt)
    remove_if_empty(pdir / "local")
    remove_if_empty(receipts_dir)


# ---- OpenCode 2 ----
def opencode_sync(repo_cfg: dict[str, Any], role_models: list[tuple[str, str]], matt_cfg: dict[str, Any], self_merge: list[str]) -> bool:
    verify_opencode_v2()
    oc_cfg = opencode_config_dir()
    if oc_cfg.is_symlink():
        raise InstallError(f"OpenCode 配置目录是符号链接，拒绝写入：{oc_cfg}")

    jstack_base = oc_cfg / "jstack"
    receipts_dir = jstack_base / ".receipts"
    skills_dir = oc_cfg / "skills"
    agents_dir = oc_cfg / "agents"

    pstack_sdir = dist_plugin_dir("opencode", "pstack")
    matt_sdir = dist_plugin_dir("opencode", "matt")
    route_sdir = dist_plugin_dir("opencode", "jstack") / "skills/route"

    pstack_target = jstack_base / "pstack"
    matt_target = jstack_base / "matt"
    route_target = skills_dir / "route"

    p_receipt = load_receipt(receipts_dir / "pstack.json")
    m_receipt = load_receipt(receipts_dir / "matt.json")
    r_receipt = load_receipt(receipts_dir / "jstack.json")

    for target, rec, sdir, lbl, ign_nm, fb_h in (
        (pstack_target, p_receipt, pstack_sdir, "OpenCode pstack", True, None),
        (matt_target, m_receipt, matt_sdir, "OpenCode matt", False, None),
        (route_target, r_receipt, route_sdir, "OpenCode jstack", False, ("opencode", "here.md")),
    ):
        ok, errs = check_target_ownership(target, rec, sdir, lbl, ignore_node_modules=ign_nm, fallback_here=fb_h)
        if not ok:
            raise InstallError("；".join(errs))
    _check_custom_agent_ownership(agents_dir, p_receipt, pstack_sdir, "OpenCode")

    fresh_any = False

    # 1. pstack + agents/*.md
    p_ver = plugin_version(repo_cfg, "pstack")
    p_src_files = scan_tree_files(pstack_sdir, ignore_node_modules=True)
    agent_payloads = {name: (pstack_sdir / "agents" / f"{name}.md").read_bytes() for name in _available_agent_names(pstack_sdir)}
    recorded_oc_agents = dict((p_receipt or {}).get("agent_files") or {})
    stale_oc_agents = sorted(set(recorded_oc_agents.keys()) - set(agent_payloads.keys()))
    agents_ok = (
        not stale_oc_agents
        and (p_receipt is None or set(recorded_oc_agents.keys()) == set(agent_payloads.keys()))
        and all(
            (agents_dir / f"{n}.md").is_file()
            and not (agents_dir / f"{n}.md").is_symlink()
            and (agents_dir / f"{n}.md").read_bytes() == b
            for n, b in agent_payloads.items()
        )
    )
    p_tree_ok = pstack_target.is_dir() and not diff_trees(scan_tree_files(pstack_target, ignore_node_modules=True), p_src_files)

    if p_tree_ok and agents_ok and p_receipt is not None and p_receipt.get("version") == p_ver:
        print(f"✓ OpenCode pstack 已是当前版本 {p_ver}（无变化）")
    else:
        if not p_tree_ok:
            replace_dir_atomic(pstack_sdir, pstack_target)
        agent_hashes: dict[str, str] = {}
        for name, payload in agent_payloads.items():
            ap = agents_dir / f"{name}.md"
            if not (ap.is_file() and not ap.is_symlink() and ap.read_bytes() == payload):
                atomic_write_bytes(ap, payload, mode=0o644)
            agent_hashes[name] = sha256_bytes(payload)
        for old_name in stale_oc_agents:
            ap_old = agents_dir / f"{old_name}.md"
            if ap_old.is_file() and not ap_old.is_symlink():
                ap_old.unlink()
        remove_if_empty(agents_dir)
        write_receipt(receipts_dir / "pstack.json", {
            "harness": "opencode",
            "plugin": "pstack",
            "version": p_ver,
            "install_path": str(pstack_target),
            "files": p_src_files,
            "agent_files": agent_hashes,
        })
        action = "已更新" if p_receipt is not None else "已安装"
        fresh_any = fresh_any or (p_receipt is None)
        print(f"✓ OpenCode pstack {action}至 {pstack_target}（{p_ver}）")

    # 2. matt -> jstack/matt
    m_ver = plugin_version(repo_cfg, "matt")
    m_src_files = scan_tree_files(matt_sdir)
    if matt_target.is_dir() and not diff_trees(scan_tree_files(matt_target), m_src_files):
        if m_receipt is None or m_receipt.get("version") != m_ver or m_receipt.get("files") != m_src_files:
            write_receipt(receipts_dir / "matt.json", {"harness": "opencode", "plugin": "matt", "version": m_ver, "install_path": str(matt_target), "files": m_src_files})
        print(f"✓ OpenCode matt 已是当前版本 {m_ver}（无变化）")
    else:
        replace_dir_atomic(matt_sdir, matt_target)
        write_receipt(receipts_dir / "matt.json", {"harness": "opencode", "plugin": "matt", "version": m_ver, "install_path": str(matt_target), "files": m_src_files})
        action = "已更新" if m_receipt is not None else "已安装"
        fresh_any = fresh_any or (m_receipt is None)
        print(f"✓ OpenCode matt {action}至 {matt_target}（{m_ver}）")

    # 3. route -> skills/route + here.md
    r_ver = JSTACK_VERSION
    here_bytes = render_here_md(
        "opencode",
        str(pstack_target.resolve(strict=False)),
        str(matt_target.resolve(strict=False)),
        role_models, matt_cfg, self_merge,
    )
    expected_r_files = scan_tree_files(route_sdir)
    expected_r_files["here.md"] = _here_file_entry(here_bytes)

    if route_target.is_dir() and not diff_trees(scan_tree_files(route_target), expected_r_files):
        if r_receipt is None or r_receipt.get("version") != r_ver or r_receipt.get("files") != expected_r_files:
            write_receipt(receipts_dir / "jstack.json", {"harness": "opencode", "plugin": "jstack", "version": r_ver, "install_path": str(route_target), "files": expected_r_files})
        print(f"✓ OpenCode jstack 已是当前版本 {r_ver}（无变化）")
    else:
        base_only = scan_tree_files(route_sdir)
        actual_no_here = scan_tree_files(route_target, ignore_rel_paths={"here.md"}) if route_target.is_dir() else None
        if actual_no_here is not None and not diff_trees(actual_no_here, base_only):
            atomic_write_bytes(route_target / "here.md", here_bytes, mode=0o644)
        else:
            replace_dir_atomic(route_sdir, route_target, extra_files={"here.md": here_bytes})
        write_receipt(receipts_dir / "jstack.json", {"harness": "opencode", "plugin": "jstack", "version": r_ver, "install_path": str(route_target), "files": expected_r_files})
        action = "已更新" if r_receipt is not None else "已安装"
        fresh_any = fresh_any or (r_receipt is None)
        print(f"✓ OpenCode jstack {action}至 {route_target}（{r_ver}）")

    verify_here_paths_exist(route_target, "opencode", pstack_target, matt_target)
    return fresh_any


def opencode_uninstall() -> None:
    oc_cfg = opencode_config_dir()
    jstack_base = oc_cfg / "jstack"
    receipts_dir = jstack_base / ".receipts"
    skills_dir = oc_cfg / "skills"
    agents_dir = oc_cfg / "agents"

    items = [
        ("jstack", skills_dir / "route", dist_plugin_dir("opencode", "jstack") / "skills/route", False),
        ("matt", jstack_base / "matt", dist_plugin_dir("opencode", "matt"), False),
        ("pstack", jstack_base / "pstack", dist_plugin_dir("opencode", "pstack"), True),
    ]
    plans = []
    p_receipt = load_receipt(receipts_dir / "pstack.json")
    p_sdir = dist_plugin_dir("opencode", "pstack") if dist_plugin_dir("opencode", "pstack").is_dir() else None
    for p, target, sdir, ign_nm in items:
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        fallback = sdir if sdir.is_dir() else None
        if not target.exists() and not target.is_symlink():
            plans.append((p, target, rpath, receipt, False))
            continue
        ok, errs = check_target_ownership(
            target, receipt, fallback, f"OpenCode {p}",
            ignore_node_modules=ign_nm,
            fallback_here=("opencode", "here.md") if p == "jstack" else None,
        )
        if not ok:
            raise InstallError("；".join(errs))
        plans.append((p, target, rpath, receipt, True))

    if p_receipt and p_receipt.get("agent_files"):
        _check_custom_agent_ownership(agents_dir, p_receipt, p_sdir, "OpenCode", recorded_only=True)

    for p, target, rpath, receipt, existed in plans:
        removed_any = False
        if existed:
            shutil.rmtree(target)
            removed_any = True
        if p == "pstack" and receipt and receipt.get("agent_files"):
            for name in list((receipt.get("agent_files") or {}).keys()):
                ap = agents_dir / f"{name}.md"
                if ap.is_file() and not ap.is_symlink():
                    ap.unlink()
                    removed_any = True
            remove_if_empty(agents_dir)
        if rpath.exists():
            rpath.unlink()
        if removed_any:
            print(f"✓ 已卸载 OpenCode {p}")
        else:
            print(f"- OpenCode 未安装 {p}，无需卸载")

    remove_if_empty(receipts_dir)
    remove_if_empty(jstack_base)
    remove_if_empty(skills_dir)


# ---- Generic Self-Contained Export (<dest>/route/ + <dest>/route/upstream/{pstack,matt}) ----
def resolve_generic_dest(dest_override: str | None, user_cfg: dict[str, Any] | None) -> Path:
    if dest_override is not None:
        if not dest_override.strip():
            raise InstallError("--dest 目录路径不能为空", code=2)
        return Path(dest_override).expanduser().resolve(strict=False)
    if user_cfg:
        g = (user_cfg.get("harnesses") or {}).get("generic")
        if isinstance(g, dict) and isinstance(g.get("dest"), str) and g["dest"].strip():
            return Path(g["dest"]).expanduser().resolve(strict=False)
    raise InstallError("generic 宿主需要通过 --dest <目录> 指定导出目标目录", code=2)


def _check_generic_upstream_clean(upstream_base: Path, label_h: str) -> None:
    if not upstream_base.exists() and not upstream_base.is_symlink():
        return
    if upstream_base.is_symlink() or not upstream_base.is_dir():
        raise InstallError(f"{label_h} route/upstream 不是普通目录，拒绝覆盖或删除：{upstream_base}")
    extras = sorted(p.name for p in upstream_base.iterdir() if p.name not in ("pstack", "matt") and p.name not in IGNORED_NAMES)
    if extras:
        raise InstallError(f"{label_h} route/upstream 下存在用户额外文件或目录（{', '.join(extras)}），停止操作：{upstream_base}")


def generic_sync(
    dest_dir: Path,
    repo_cfg: dict[str, Any],
    role_models: list[tuple[str, str]],
    matt_cfg: dict[str, Any],
    self_merge: list[str],
) -> bool:
    label_h = f"Generic ({dest_dir})"
    if dest_dir.is_symlink():
        raise InstallError(f"{label_h} 目标目录是符号链接，拒绝写入：{dest_dir}")

    receipts_dir = dest_dir / ".jstack-receipts"
    route_target = dest_dir / "route"
    upstream_base = route_target / "upstream"
    pstack_target = upstream_base / "pstack"
    matt_target = upstream_base / "matt"

    # Use picked dist/cursor/pstack minus .cursor-plugin? Even cleaner: dist/claude-code/pstack keeps untouched upstream agents/ & respects pick, and dist/generic/matt respects pick without extra manifest!
    pstack_sdir = ROOT / "dist/claude-code/pstack"
    matt_sdir = dist_plugin_dir("generic", "matt")
    route_sdir = dist_plugin_dir("generic", "jstack") / "skills/route"

    p_receipt = load_receipt(receipts_dir / "pstack.json")
    m_receipt = load_receipt(receipts_dir / "matt.json")
    r_receipt = load_receipt(receipts_dir / "jstack.json")

    _check_generic_upstream_clean(upstream_base, label_h)

    ok_r, errs_r = check_target_ownership(
        route_target, r_receipt, route_sdir, f"{label_h} jstack",
        ignore_rel_paths={"upstream"}, fallback_here=("generic", "here.md"),
    )
    if not ok_r:
        raise InstallError("；".join(errs_r))
    ok_p, errs_p = check_target_ownership(pstack_target, p_receipt, pstack_sdir, f"{label_h} pstack", ignore_node_modules=True)
    if not ok_p:
        raise InstallError("；".join(errs_p))
    ok_m, errs_m = check_target_ownership(matt_target, m_receipt, matt_sdir, f"{label_h} matt")
    if not ok_m:
        raise InstallError("；".join(errs_m))

    fresh_any = False
    here_bytes = render_here_md("generic", "upstream/pstack", "upstream/matt", role_models, matt_cfg, self_merge)
    expected_r_files = scan_tree_files(route_sdir)
    expected_r_files["here.md"] = _here_file_entry(here_bytes)

    # Sync route base files first without disturbing route/upstream if already present
    r_ver = JSTACK_VERSION
    if route_target.is_dir() and not diff_trees(scan_tree_files(route_target, ignore_rel_paths={"upstream"}), expected_r_files):
        if r_receipt is None or r_receipt.get("version") != r_ver or r_receipt.get("files") != expected_r_files:
            write_receipt(receipts_dir / "jstack.json", {"harness": "generic", "plugin": "jstack", "version": r_ver, "install_path": str(route_target), "files": expected_r_files})
        r_status_msg = f"✓ {label_h} jstack 已是当前版本 {r_ver}（无变化）"
    else:
        route_target.mkdir(parents=True, exist_ok=True)
        # Sync files inside route_target while preserving route_target/upstream
        for item in list(route_target.iterdir()):
            if item.name == "upstream":
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
        for item in sorted(route_sdir.iterdir()):
            dst_item = route_target / item.name
            if item.is_dir():
                copy_tree(item, dst_item)
            else:
                shutil.copy2(item, dst_item)
        atomic_write_bytes(route_target / "here.md", here_bytes, mode=0o644)
        write_receipt(receipts_dir / "jstack.json", {"harness": "generic", "plugin": "jstack", "version": r_ver, "install_path": str(route_target), "files": expected_r_files})
        action = "已更新" if r_receipt is not None else "已安装"
        fresh_any = fresh_any or (r_receipt is None)
        r_status_msg = f"✓ {label_h} jstack {action}至 {route_target}（{r_ver}）"

    for p, sdir, target, rec, ign_nm in (
        ("pstack", pstack_sdir, pstack_target, p_receipt, True),
        ("matt", matt_sdir, matt_target, m_receipt, False),
    ):
        ver = plugin_version(repo_cfg, p)
        src_files = scan_tree_files(sdir, ignore_node_modules=ign_nm)
        if target.is_dir() and not diff_trees(scan_tree_files(target, ignore_node_modules=ign_nm), src_files):
            if rec is None or rec.get("version") != ver or rec.get("files") != src_files:
                write_receipt(receipts_dir / f"{p}.json", {"harness": "generic", "plugin": p, "version": ver, "install_path": str(target), "files": src_files})
            print(f"✓ {label_h} {p} 已是当前版本 {ver}（无变化）")
        else:
            replace_dir_atomic(sdir, target)
            write_receipt(receipts_dir / f"{p}.json", {"harness": "generic", "plugin": p, "version": ver, "install_path": str(target), "files": src_files})
            action = "已更新" if rec is not None else "已安装"
            fresh_any = fresh_any or (rec is None)
            print(f"✓ {label_h} {p} {action}至 {target}（{ver}）")

    print(r_status_msg)
    verify_here_paths_exist(route_target, "generic", pstack_target, matt_target)
    return fresh_any


def generic_uninstall(dest_dir: Path) -> None:
    label_h = f"Generic ({dest_dir})"
    if not dest_dir.exists() and not dest_dir.is_symlink():
        for p in reversed(ALL_PLUGINS):
            print(f"- {label_h} 未安装 {p}，无需卸载")
        return

    receipts_dir = dest_dir / ".jstack-receipts"
    route_target = dest_dir / "route"
    upstream_base = route_target / "upstream"
    pstack_target = upstream_base / "pstack"
    matt_target = upstream_base / "matt"

    p_receipt = load_receipt(receipts_dir / "pstack.json")
    m_receipt = load_receipt(receipts_dir / "matt.json")
    r_receipt = load_receipt(receipts_dir / "jstack.json")

    _check_generic_upstream_clean(upstream_base, label_h)
    if route_target.exists() or route_target.is_symlink():
        r_fb = dist_plugin_dir("generic", "jstack") / "skills/route"
        ok, errs = check_target_ownership(
            route_target, r_receipt, r_fb if r_fb.is_dir() else None, f"{label_h} jstack",
            ignore_rel_paths={"upstream"}, fallback_here=("generic", "here.md"),
        )
        if not ok:
            raise InstallError("；".join(errs))
    if matt_target.exists() or matt_target.is_symlink():
        m_fb = dist_plugin_dir("generic", "matt")
        ok, errs = check_target_ownership(matt_target, m_receipt, m_fb if m_fb.is_dir() else (ROOT / "upstream/matt"), f"{label_h} matt")
        if not ok:
            raise InstallError("；".join(errs))
    if pstack_target.exists() or pstack_target.is_symlink():
        p_fb = ROOT / "dist/claude-code/pstack"
        ok, errs = check_target_ownership(pstack_target, p_receipt, p_fb if p_fb.is_dir() else (ROOT / "upstream/pstack"), f"{label_h} pstack", ignore_node_modules=True)
        if not ok:
            raise InstallError("；".join(errs))

    for p, target in (("pstack", pstack_target), ("matt", matt_target)):
        rpath = receipts_dir / f"{p}.json"
        if target.is_dir():
            shutil.rmtree(target)
            print(f"✓ 已卸载 {label_h} {p}（{target}）")
        else:
            print(f"- {label_h} 未安装 {p}，无需卸载")
        if rpath.exists():
            rpath.unlink()

    remove_if_empty(route_target / "upstream")
    j_rpath = receipts_dir / "jstack.json"
    if route_target.is_dir():
        shutil.rmtree(route_target)
        print(f"✓ 已卸载 {label_h} jstack（{route_target}）")
    else:
        print(f"- {label_h} 未安装 jstack，无需卸载")
    if j_rpath.exists():
        j_rpath.unlink()
    remove_if_empty(receipts_dir)
    remove_if_empty(dest_dir)


# ---- Pi ----
def pi_settings_packages(agent_dir: Path) -> tuple[bool, list[Any]]:
    cfg = agent_dir / "settings.json"
    if not cfg.exists() and not cfg.is_symlink():
        return False, []
    data = read_json_strict(cfg)
    pkgs = data.get("packages", [])
    if not isinstance(pkgs, list):
        raise InstallError(f"{cfg} 中的 packages 字段不是数组")
    return True, pkgs


def pi_settings_has_pkg(agent_dir: Path, pkg_dir: Path) -> bool:
    _, pkgs = pi_settings_packages(agent_dir)
    target = pkg_dir.resolve(strict=False)
    for entry in pkgs:
        raw = entry if isinstance(entry, str) else (entry.get("source") if isinstance(entry, dict) and isinstance(entry.get("source"), str) else "")
        if raw and not raw.startswith(("npm:", "git:", "http://", "https://", "ssh://")):
            cand = Path(raw) if Path(raw).is_absolute() else (agent_dir / raw)
            if cand.resolve(strict=False) == target:
                return True
    return False


def pi_sync(repo_cfg: dict[str, Any], role_models: list[tuple[str, str]], matt_cfg: dict[str, Any], self_merge: list[str]) -> bool:
    if not shutil.which("pi"):
        raise InstallError("需要 Pi CLI（pi）")
    agent_dir = pi_agent_dir()
    receipts_dir = agent_dir / "jstack/.receipts"
    for leg in LEGACY_V5_PLUGINS:
        if (agent_dir / "jstack" / leg).exists() or (receipts_dir / f"{leg}.json").exists():
            raise InstallError(f"检测到旧版 v5 Pi 插件 {leg}，请先用旧版卸载后再安装 v6：{agent_dir / 'jstack' / leg}")
    pi_settings_packages(agent_dir)

    plans = []
    for p in ALL_PLUGINS:
        sdir = dist_plugin_dir("pi", p)
        ver = plugin_version(repo_cfg, p)
        pkg_dir = agent_dir / "jstack" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        ok, errs = check_target_ownership(
            pkg_dir, receipt, sdir, f"Pi {p}",
            fallback_here=("pi", "skills/route/here.md") if p == "jstack" else None,
        )
        if not ok:
            raise InstallError("；".join(errs))
        if p == "pstack":
            _check_custom_agent_ownership(agent_dir / "agents", receipt, sdir, "Pi")
        plans.append((p, sdir, ver, pkg_dir, rpath, receipt))

    env_extra = {"PI_CODING_AGENT_DIR": str(agent_dir)}
    settings_path = agent_dir / "settings.json"
    orig_settings_bytes = settings_path.read_bytes() if (settings_path.is_file() and not settings_path.is_symlink()) else None
    orig_settings_mode = stat.S_IMODE(settings_path.stat().st_mode) if orig_settings_bytes is not None else None
    fresh_any = False

    with tempfile.TemporaryDirectory(prefix="jstack-pi-tx-") as tx_tmp:
        tx_dir = Path(tx_tmp)
        prev_pkg_existed: dict[str, bool] = {}
        prev_rec_bytes: dict[str, bytes | None] = {}
        prev_registered: dict[str, bool] = {}
        for p, _sdir, _ver, pkg_dir, rpath, _receipt in plans:
            existed = pkg_dir.is_dir() and not pkg_dir.is_symlink()
            prev_pkg_existed[p] = existed
            if existed:
                copy_tree(pkg_dir, tx_dir / "pkgs" / p)
            prev_rec_bytes[p] = rpath.read_bytes() if (rpath.is_file() and not rpath.is_symlink()) else None
            prev_registered[p] = pi_settings_has_pkg(agent_dir, pkg_dir)

        pstack_sdir_plan, pstack_rec_plan = plans[0][1], plans[0][5]
        tracked_agent_names = sorted(set((pstack_rec_plan or {}).get("agent_files") or {}) | set(_available_agent_names(pstack_sdir_plan)))
        prev_agents: dict[str, bytes | None] = {}
        for aname in tracked_agent_names:
            ap = agent_dir / "agents" / f"{aname}.md"
            prev_agents[aname] = ap.read_bytes() if (ap.is_file() and not ap.is_symlink()) else None
        had_agents_dir = (agent_dir / "agents").exists()

        written_pkg_files: dict[str, dict[str, dict[str, Any]]] = {}
        written_agent_shas: dict[str, str] = {}
        removed_stale_agents: list[str] = []

        try:
            for p, sdir, ver, pkg_dir, rpath, receipt in plans[:2]:
                expected_files = scan_tree_files(sdir)
                agent_payloads: dict[str, bytes] = {}
                if p == "pstack":
                    for name in _available_agent_names(sdir):
                        agent_payloads[name] = (sdir / "agents" / f"{name}.md").read_bytes()
                recorded_pi_agents = dict((receipt or {}).get("agent_files") or {}) if p == "pstack" else {}
                stale_pi_agents = sorted(set(recorded_pi_agents.keys()) - set(agent_payloads.keys()))
                agents_ok = (
                    not stale_pi_agents
                    and (receipt is None or p != "pstack" or set(recorded_pi_agents.keys()) == set(agent_payloads.keys()))
                    and all(
                        (agent_dir / "agents" / f"{n}.md").is_file()
                        and not (agent_dir / "agents" / f"{n}.md").is_symlink()
                        and (agent_dir / "agents" / f"{n}.md").read_bytes() == b
                        for n, b in agent_payloads.items()
                    )
                )
                registered = pi_settings_has_pkg(agent_dir, pkg_dir)
                tree_ok = pkg_dir.is_dir() and not diff_trees(scan_tree_files(pkg_dir), expected_files)
                if tree_ok and agents_ok and registered and receipt is not None and receipt.get("version") == ver:
                    print(f"✓ Pi {p} 已是当前版本 {ver}（无变化）")
                    continue

                orig_mode = stat.S_IMODE(settings_path.stat().st_mode) if settings_path.is_file() and not settings_path.is_symlink() else None
                if not tree_ok:
                    replace_dir_atomic(sdir, pkg_dir)
                written_pkg_files[p] = expected_files
                agent_hashes: dict[str, str] = {}
                for name, payload in agent_payloads.items():
                    ap = agent_dir / "agents" / f"{name}.md"
                    if not (ap.is_file() and not ap.is_symlink() and ap.read_bytes() == payload):
                        atomic_write_bytes(ap, payload, mode=0o644)
                    sha = sha256_bytes(payload)
                    agent_hashes[name] = sha
                    written_agent_shas[name] = sha
                for old_name in stale_pi_agents:
                    ap_old = agent_dir / "agents" / f"{old_name}.md"
                    if ap_old.is_file() and not ap_old.is_symlink():
                        ap_old.unlink()
                        removed_stale_agents.append(old_name)
                if p == "pstack":
                    remove_if_empty(agent_dir / "agents")
                write_receipt(rpath, {
                    "harness": "pi",
                    "plugin": p,
                    "version": ver,
                    "install_path": str(pkg_dir),
                    "files": expected_files,
                    "agent_files": agent_hashes,
                })
                if not registered:
                    run_cli(["pi", "install", str(pkg_dir), "--no-approve"], env_extra=env_extra)
                    if orig_mode is not None and settings_path.is_file() and not settings_path.is_symlink():
                        settings_path.chmod(orig_mode)
                action = "已更新" if receipt is not None else "已安装"
                fresh_any = fresh_any or (receipt is None)
                print(f"✓ Pi {p} {action}至 {pkg_dir}（{ver}）")

            _, j_sdir, j_ver, j_pkg_dir, j_rpath, j_receipt = plans[2]
            pstack_pkg = agent_dir / "jstack/pstack"
            matt_pkg = agent_dir / "jstack/matt"
            here_bytes = render_here_md(
                "pi",
                str(pstack_pkg.resolve(strict=False)),
                str(matt_pkg.resolve(strict=False)),
                role_models, matt_cfg, self_merge,
            )
            expected_j_files = scan_tree_files(j_sdir)
            expected_j_files["skills/route/here.md"] = _here_file_entry(here_bytes)
            j_registered = pi_settings_has_pkg(agent_dir, j_pkg_dir)
            j_tree_ok = j_pkg_dir.is_dir() and not diff_trees(scan_tree_files(j_pkg_dir), expected_j_files)

            if j_tree_ok and j_registered and j_receipt is not None and j_receipt.get("version") == j_ver:
                print(f"✓ Pi jstack 已是当前版本 {j_ver}（无变化）")
            else:
                orig_mode = stat.S_IMODE(settings_path.stat().st_mode) if settings_path.is_file() and not settings_path.is_symlink() else None
                base_only = scan_tree_files(j_sdir)
                actual_no_here = scan_tree_files(j_pkg_dir, ignore_rel_paths={"skills/route/here.md"}) if j_pkg_dir.is_dir() else None
                if actual_no_here is not None and not diff_trees(actual_no_here, base_only):
                    atomic_write_bytes(j_pkg_dir / "skills/route/here.md", here_bytes, mode=0o644)
                else:
                    replace_dir_atomic(j_sdir, j_pkg_dir, extra_files={"skills/route/here.md": here_bytes})
                written_pkg_files["jstack"] = expected_j_files
                write_receipt(j_rpath, {
                    "harness": "pi",
                    "plugin": "jstack",
                    "version": j_ver,
                    "install_path": str(j_pkg_dir),
                    "files": expected_j_files,
                    "agent_files": {},
                })
                if not j_registered:
                    run_cli(["pi", "install", str(j_pkg_dir), "--no-approve"], env_extra=env_extra)
                    if orig_mode is not None and settings_path.is_file() and not settings_path.is_symlink():
                        settings_path.chmod(orig_mode)
                action = "已更新" if j_receipt is not None else "已安装"
                fresh_any = fresh_any or (j_receipt is None)
                print(f"✓ Pi jstack {action}至 {j_pkg_dir}（{j_ver}）")

            verify_here_paths_exist(j_pkg_dir / "skills/route", "pi", pstack_pkg, matt_pkg)
        except BaseException:
            # 1. Restore settings.json directly from pre-sync snapshot (safe even if `pi install` wrote corrupt JSON)
            if orig_settings_bytes is None:
                if settings_path.is_file() or settings_path.is_symlink():
                    try:
                        settings_path.unlink()
                    except OSError:
                        pass
            else:
                try:
                    atomic_write_bytes(settings_path, orig_settings_bytes, mode=orig_settings_mode)
                except OSError:
                    pass

            # 2. Roll back newly written or updated package directories (only if unmodified since written)
            for p, _sdir, _ver, pkg_dir, rpath, _receipt in reversed(plans):
                if p not in written_pkg_files:
                    continue
                if pkg_dir.exists() and verify_dir_matches(pkg_dir, written_pkg_files[p]):
                    continue
                if prev_pkg_existed[p]:
                    replace_dir_atomic(tx_dir / "pkgs" / p, pkg_dir)
                    if prev_rec_bytes[p] is not None:
                        atomic_write_bytes(rpath, prev_rec_bytes[p], mode=0o644)
                    elif rpath.exists():
                        rpath.unlink()
                else:
                    if pkg_dir.is_dir() and not pkg_dir.is_symlink():
                        shutil.rmtree(pkg_dir)
                    if rpath.exists():
                        rpath.unlink()

            # 3. Roll back agent files (only if unmodified since written)
            for aname, w_sha in written_agent_shas.items():
                ap = agent_dir / "agents" / f"{aname}.md"
                if ap.is_file() and not ap.is_symlink() and sha256_bytes(ap.read_bytes()) == w_sha:
                    old_b = prev_agents.get(aname)
                    if old_b is not None:
                        atomic_write_bytes(ap, old_b, mode=0o644)
                    else:
                        ap.unlink()
            for old_name in removed_stale_agents:
                ap_old = agent_dir / "agents" / f"{old_name}.md"
                old_b = prev_agents.get(old_name)
                if old_b is not None and not ap_old.exists():
                    atomic_write_bytes(ap_old, old_b, mode=0o644)
            if not had_agents_dir:
                remove_if_empty(agent_dir / "agents")
            remove_if_empty(receipts_dir)
            remove_if_empty(agent_dir / "jstack")
            raise

    return fresh_any


def pi_uninstall() -> None:
    agent_dir = pi_agent_dir()
    receipts_dir = agent_dir / "jstack/.receipts"
    pi_settings_packages(agent_dir)
    plans = []
    any_registered = False
    for p in reversed(ALL_PLUGINS):
        pkg_dir = agent_dir / "jstack" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        registered = pi_settings_has_pkg(agent_dir, pkg_dir)
        any_registered = any_registered or registered
        if pkg_dir.exists() or pkg_dir.is_symlink():
            p_sdir = dist_plugin_dir("pi", p)
            fb_sdir = p_sdir if p_sdir.is_dir() else None
            if receipt is None and fb_sdir is None:
                raise InstallError(f"Pi {p} 缺少 JStack 归属回执，无法确认是否包含用户改动，停止卸载：{pkg_dir}")
            ok, errs = check_target_ownership(
                pkg_dir, receipt, fb_sdir, f"Pi {p}",
                fallback_here=("pi", "skills/route/here.md") if p == "jstack" else None,
            )
            if not ok:
                raise InstallError("；".join(errs))
        if p == "pstack":
            sdir = dist_plugin_dir("pi", "pstack") if dist_plugin_dir("pi", "pstack").is_dir() else None
            _check_custom_agent_ownership(agent_dir / "agents", receipt, sdir, "Pi", recorded_only=True)
        plans.append((p, pkg_dir, rpath, receipt, registered))

    if any_registered and not shutil.which("pi"):
        raise InstallError("需要 Pi CLI（pi）以从 settings.json 移除已注册插件")

    env_extra = {"PI_CODING_AGENT_DIR": str(agent_dir)}
    settings_path = agent_dir / "settings.json"
    for p, pkg_dir, rpath, receipt, registered in plans:
        removed_any = False
        if registered:
            orig_mode = stat.S_IMODE(settings_path.stat().st_mode) if settings_path.is_file() and not settings_path.is_symlink() else None
            run_cli(["pi", "remove", str(pkg_dir), "--no-approve"], env_extra=env_extra)
            if orig_mode is not None and settings_path.is_file() and not settings_path.is_symlink():
                settings_path.chmod(orig_mode)
            removed_any = True
        if pkg_dir.is_dir():
            shutil.rmtree(pkg_dir)
            removed_any = True
        if p == "pstack" and receipt and receipt.get("agent_files"):
            for name in list((receipt.get("agent_files") or {}).keys()):
                ap = agent_dir / "agents" / f"{name}.md"
                if ap.is_file() and not ap.is_symlink():
                    ap.unlink()
                    removed_any = True
            remove_if_empty(agent_dir / "agents")
        if rpath.exists():
            rpath.unlink()
        if removed_any:
            print(f"✓ 已卸载 Pi {p}")
        else:
            print(f"- Pi 未安装 {p}，无需卸载")
    remove_if_empty(receipts_dir)
    remove_if_empty(agent_dir / "jstack")


# ---- Claude Code ----
def claude_all_entries(cfg_dir: Path, env_extra: dict[str, str]) -> list[dict[str, Any]]:
    inst_path = cfg_dir / "plugins/installed_plugins.json"
    entries: list[dict[str, Any]] = []
    if inst_path.exists() or inst_path.is_symlink():
        inst = read_json_strict(inst_path)
        plugins_map = inst.get("plugins")
        if not isinstance(plugins_map, dict):
            raise InstallError(f"Claude Code 插件记录结构无效：{inst_path}")
        for pid, items in plugins_map.items():
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict):
                    entries.append({
                        "id": str(pid),
                        "scope": str(it.get("scope") or ""),
                        "version": str(it.get("version") or ""),
                        "installPath": str(it.get("installPath") or ""),
                    })
        return entries
    proc = run_cli(["claude", "plugin", "list", "--json"], env_extra=env_extra, check_ok=True)
    items = read_json_text(proc.stdout)
    if not isinstance(items, list):
        raise InstallError("Claude Code plugin list --json 返回无效 JSON")
    for it in items:
        if isinstance(it, dict):
            entries.append({
                "id": str(it.get("id") or ""),
                "scope": str(it.get("scope") or ""),
                "version": str(it.get("version") or ""),
                "installPath": str(it.get("installPath") or ""),
            })
    return entries


def claude_user_entries(cfg_dir: Path, env_extra: dict[str, str]) -> list[dict[str, Any]]:
    return [e for e in claude_all_entries(cfg_dir, env_extra) if e["scope"] == "user"]


def claude_is_disabled(cfg_dir: Path, plugin_id: str) -> bool:
    settings = read_json(cfg_dir / "settings.json")
    if isinstance(settings, dict) and isinstance(settings.get("enabledPlugins"), dict):
        return settings["enabledPlugins"].get(plugin_id) is False
    return False


def _is_claude_orphaned_cache_dir(path: Path) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    marker = path / ".orphaned_at"
    if marker.is_symlink() or not marker.is_file():
        return False
    try:
        raw = marker.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return False
    return bool(re.fullmatch(r"\d{10,16}", raw))


def claude_cache_dirs(cfg_dir: Path, plugin: str) -> list[Path]:
    base = cfg_dir / "plugins/cache" / MARKETPLACE / plugin
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        return [base]
    if not base.is_dir():
        return []
    return sorted(
        p for p in base.iterdir()
        if (p.exists() or p.is_symlink()) and not _is_claude_orphaned_cache_dir(p)
    )


def claude_targets_for_plugin(cfg_dir: Path, plugin: str, existing: dict[str, Any] | None) -> list[Path]:
    out = list(claude_cache_dirs(cfg_dir, plugin))
    seen = {p.resolve(strict=False) for p in out}
    if existing and existing.get("installPath"):
        ep = Path(existing["installPath"])
        if (ep.exists() or ep.is_symlink()) and ep.resolve(strict=False) not in seen:
            out.append(ep)
    return out


def claude_sync(repo_cfg: dict[str, Any], role_models: list[tuple[str, str]], matt_cfg: dict[str, Any], self_merge: list[str]) -> bool:
    if not shutil.which("claude"):
        raise InstallError("需要 Claude Code CLI（claude）")
    cfg_dir = claude_config_dir()
    dist_src = ROOT / "dist/claude-code"
    mp_root = cfg_dir / "plugins/.jstack-marketplace"
    env_extra = {"CLAUDE_CONFIG_DIR": str(cfg_dir)}
    receipts_dir = cfg_dir / "plugins/.jstack-receipts"
    all_entries = claude_all_entries(cfg_dir, env_extra)
    entries = [e for e in all_entries if e["scope"] == "user"]
    by_id = {e["id"]: e for e in entries}

    for leg in LEGACY_V5_PLUGINS:
        if f"{leg}@{MARKETPLACE}" in by_id or (receipts_dir / f"{leg}.json").exists():
            raise InstallError(f"检测到旧版 v5 Claude Code 插件 {leg}@{MARKETPLACE}，请先用旧版卸载后再安装 v6")

    plans = []
    for p in ALL_PLUGINS:
        pid = f"{p}@{MARKETPLACE}"
        conflicts = [
            e["id"] for e in entries
            if e["id"] != pid and (
                e["id"].startswith(f"{p}@")
                or (p == "matt" and e["id"].startswith(("mattpocock-skills@", "spec@")))
            )
        ]
        if conflicts:
            raise InstallError(f"Claude Code 用户级已安装冲突插件 {', '.join(conflicts)}，请先卸载后再安装 {pid}")
        sdir = dist_plugin_dir("claude-code", p)
        ver = plugin_version(repo_cfg, p)
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        fb_here = ("claude-code", "skills/route/here.md") if p == "jstack" else None
        for tgt in claude_targets_for_plugin(cfg_dir, p, existing):
            ok, errs = check_target_ownership(tgt, receipt, sdir, f"Claude Code {p}", fallback_here=fb_here)
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, sdir, ver, rpath, receipt, existing))

    def _sync_local_mp_stage() -> None:
        existing_here = (mp_root / "jstack/skills/route/here.md").read_bytes() if (mp_root / "jstack/skills/route/here.md").is_file() else None
        replace_dir_atomic(dist_src, mp_root)
        if existing_here is not None:
            atomic_write_bytes(mp_root / "jstack/skills/route/here.md", existing_here, mode=0o644)

    def _ensure_claude_marketplace() -> None:
        cfg_dir.mkdir(parents=True, exist_ok=True)
        _sync_local_mp_stage()
        mp_proc = run_cli(["claude", "plugin", "marketplace", "list", "--json"], env_extra=env_extra, check_ok=True)
        mps = read_json_text(mp_proc.stdout)
        if not isinstance(mps, list):
            raise InstallError("Claude Code marketplace list --json 返回无效 JSON")
        existing_mp = next((m for m in mps if isinstance(m, dict) and m.get("name") == MARKETPLACE), None)
        if existing_mp is not None:
            raw_loc = str(existing_mp.get("path") or existing_mp.get("installLocation") or "")
            same_source = bool(raw_loc and Path(raw_loc).resolve(strict=False) == mp_root.resolve(strict=False))
            if same_source:
                run_cli(["claude", "plugin", "marketplace", "update", MARKETPLACE], env_extra=env_extra)
            else:
                run_cli(["claude", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra)
                run_cli(["claude", "plugin", "marketplace", "add", str(mp_root), "--scope", "user"], env_extra=env_extra)
        else:
            run_cli(["claude", "plugin", "marketplace", "add", str(mp_root), "--scope", "user"], env_extra=env_extra)

    mp_ready = False
    fresh_any = False
    installed_paths: dict[str, Path] = {}

    for p, pid, sdir, ver, rpath, receipt, existing in plans[:2]:
        src_files = scan_tree_files(sdir)
        disabled = claude_is_disabled(cfg_dir, pid)
        ep = Path(existing["installPath"]) if (existing and existing.get("installPath")) else None
        cdirs = claude_cache_dirs(cfg_dir, p)
        single_ok = bool(ep and ep.is_dir() and len(cdirs) == 1 and cdirs[0].resolve(strict=False) == ep.resolve(strict=False))
        if existing and existing.get("version") == ver and not disabled and single_ok and not diff_trees(scan_tree_files(ep), src_files):
            if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                write_receipt(rpath, {"harness": "claude-code", "plugin": p, "version": ver, "install_path": str(ep), "files": src_files})
            installed_paths[p] = ep
            print(f"✓ Claude Code {p} 已是当前版本 {ver}（无变化）")
            continue

        if not mp_ready:
            _ensure_claude_marketplace()
            mp_ready = True
            existing = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}.get(pid)

        if existing:
            run_cli(["claude", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
            if existing.get("installPath") and Path(existing["installPath"]).is_dir() and not Path(existing["installPath"]).is_symlink():
                shutil.rmtree(Path(existing["installPath"]))
        for cd in claude_targets_for_plugin(cfg_dir, p, existing):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        run_cli(["claude", "plugin", "install", pid, "--scope", "user"], env_extra=env_extra)
        if claude_is_disabled(cfg_dir, pid):
            run_cli(["claude", "plugin", "enable", pid, "--scope", "user"], env_extra=env_extra)

        after = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}.get(pid)
        if not after or after.get("version") != ver or not after.get("installPath"):
            actual_v = after.get("version") if after else "缺失"
            raise InstallError(f"Claude Code {pid} 安装后版本为 {actual_v}，预期 {ver}")
        ip = Path(after["installPath"])
        files = scan_tree_files(ip)
        write_receipt(rpath, {"harness": "claude-code", "plugin": p, "version": ver, "install_path": str(ip), "files": files})
        installed_paths[p] = ip
        action = "已更新" if receipt is not None else "已安装"
        fresh_any = fresh_any or (receipt is None)
        print(f"✓ Claude Code {p} {action}（{ver}）")

    _, j_pid, j_sdir, j_ver, j_rpath, j_receipt, _ = plans[2]
    j_existing = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}.get(j_pid)
    here_bytes = render_here_md(
        "claude-code",
        str(installed_paths["pstack"].resolve(strict=False)),
        str(installed_paths["matt"].resolve(strict=False)),
        role_models, matt_cfg, self_merge,
    )
    expected_j_files = scan_tree_files(j_sdir)
    expected_j_files["skills/route/here.md"] = _here_file_entry(here_bytes)
    rule_sha = sync_model_rule("claude-code", role_models, j_receipt)

    j_disabled = claude_is_disabled(cfg_dir, j_pid)
    j_ep = Path(j_existing["installPath"]) if (j_existing and j_existing.get("installPath")) else None
    j_cdirs = claude_cache_dirs(cfg_dir, "jstack")
    j_single_ok = bool(j_ep and j_ep.is_dir() and len(j_cdirs) == 1 and j_cdirs[0].resolve(strict=False) == j_ep.resolve(strict=False))
    mp_here = mp_root / "jstack/skills/route/here.md"

    if (
        j_existing and j_existing.get("version") == j_ver and not j_disabled
        and j_single_ok and not diff_trees(scan_tree_files(j_ep), expected_j_files)
        and mp_here.is_file() and mp_here.read_bytes() == here_bytes
    ):
        if j_receipt is None or j_receipt.get("version") != j_ver or j_receipt.get("files") != expected_j_files or j_receipt.get("model_rule_sha256") != rule_sha:
            write_receipt(j_rpath, {"harness": "claude-code", "plugin": "jstack", "version": j_ver, "install_path": str(j_ep), "files": expected_j_files, "model_rule_sha256": rule_sha})
        j_ip = j_ep
        print(f"✓ Claude Code jstack 已是当前版本 {j_ver}（无变化）")
    elif j_existing and j_existing.get("version") == j_ver and not j_disabled and j_single_ok and not diff_trees(scan_tree_files(j_ep, ignore_rel_paths={"skills/route/here.md"}), scan_tree_files(j_sdir)):
        atomic_write_bytes(j_ep / "skills/route/here.md", here_bytes, mode=0o644)
        if (mp_root / "jstack/skills/route").is_dir():
            atomic_write_bytes(mp_here, here_bytes, mode=0o644)
        write_receipt(j_rpath, {"harness": "claude-code", "plugin": "jstack", "version": j_ver, "install_path": str(j_ep), "files": expected_j_files, "model_rule_sha256": rule_sha})
        j_ip = j_ep
        print(f"✓ Claude Code jstack 已更新（{j_ver}）")
    else:
        if not mp_ready:
            _ensure_claude_marketplace()
            mp_ready = True
            j_existing = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}.get(j_pid)
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)
        if j_existing:
            run_cli(["claude", "plugin", "uninstall", j_pid, "--scope", "user"], env_extra=env_extra)
            if j_existing.get("installPath") and Path(j_existing["installPath"]).is_dir() and not Path(j_existing["installPath"]).is_symlink():
                shutil.rmtree(Path(j_existing["installPath"]))
        for cd in claude_targets_for_plugin(cfg_dir, "jstack", j_existing):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        run_cli(["claude", "plugin", "install", j_pid, "--scope", "user"], env_extra=env_extra)
        if claude_is_disabled(cfg_dir, j_pid):
            run_cli(["claude", "plugin", "enable", j_pid, "--scope", "user"], env_extra=env_extra)
        j_after = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}.get(j_pid)
        if not j_after or j_after.get("version") != j_ver or not j_after.get("installPath"):
            actual_v = j_after.get("version") if j_after else "缺失"
            raise InstallError(f"Claude Code {j_pid} 安装后版本为 {actual_v}，预期 {j_ver}")
        j_ip = Path(j_after["installPath"])
        atomic_write_bytes(j_ip / "skills/route/here.md", here_bytes, mode=0o644)
        files = scan_tree_files(j_ip)
        write_receipt(j_rpath, {"harness": "claude-code", "plugin": "jstack", "version": j_ver, "install_path": str(j_ip), "files": files, "model_rule_sha256": rule_sha})
        action = "已更新" if j_receipt is not None else "已安装"
        fresh_any = fresh_any or (j_receipt is None)
        print(f"✓ Claude Code jstack {action}（{j_ver}）")

    verify_here_paths_exist(j_ip / "skills/route", "claude-code", installed_paths["pstack"], installed_paths["matt"])
    return fresh_any


def claude_uninstall() -> None:
    if not shutil.which("claude"):
        raise InstallError("需要 Claude Code CLI（claude）")
    cfg_dir = claude_config_dir()
    env_extra = {"CLAUDE_CONFIG_DIR": str(cfg_dir)}
    receipts_dir = cfg_dir / "plugins/.jstack-receipts"
    by_id = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}
    j_receipt = load_receipt(receipts_dir / "jstack.json")

    plans = []
    for p in reversed(ALL_PLUGINS):
        pid = f"{p}@{MARKETPLACE}"
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        sdir = dist_plugin_dir("claude-code", p) if dist_plugin_dir("claude-code", p).is_dir() else None
        fb_here = ("claude-code", "skills/route/here.md") if p == "jstack" else None
        targets = claude_targets_for_plugin(cfg_dir, p, existing)
        for tgt in targets:
            ok, errs = check_target_ownership(tgt, receipt, sdir, f"Claude Code {p}", fallback_here=fb_here)
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, rpath, existing, targets))

    removed_by_plugin: dict[str, bool] = {}
    for p, pid, _rpath, existing, targets in plans:
        did_cli = False
        if existing:
            run_cli(["claude", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
            did_cli = True
        removed_by_plugin[p] = did_cli or bool(targets)

    after_by_id = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}
    still_active = [f"{p}@{MARKETPLACE}" for p in ALL_PLUGINS if f"{p}@{MARKETPLACE}" in after_by_id]
    if still_active:
        raise InstallError(f"Claude Code 卸载校验失败，宿主配置中仍保留已登记的插件：{', '.join(still_active)}")

    for p, _pid, rpath, existing, targets in plans:
        for cd in set(targets) | set(claude_targets_for_plugin(cfg_dir, p, existing)):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        remove_if_empty(cfg_dir / "plugins/cache" / MARKETPLACE / p)
        if rpath.exists():
            rpath.unlink()
        if removed_by_plugin[p]:
            print(f"✓ 已卸载 Claude Code {p}")
        else:
            print(f"- Claude Code 未安装 {p}，无需卸载")
    remove_if_empty(cfg_dir / "plugins/cache" / MARKETPLACE)
    remove_if_empty(cfg_dir / "plugins/cache")
    mp_stage = cfg_dir / "plugins/.jstack-marketplace"
    remaining_jstack = [e for e in claude_all_entries(cfg_dir, env_extra) if e["id"].endswith(f"@{MARKETPLACE}")]
    if not remaining_jstack:
        run_cli(["claude", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra, check_ok=False)
        if mp_stage.is_dir() and not mp_stage.is_symlink():
            shutil.rmtree(mp_stage, ignore_errors=True)
    remove_model_rule_if_owned("claude-code", j_receipt)
    remove_if_empty(receipts_dir)


# ---- OMP ----
def omp_cache_dirs(pdir: Path, plugin: str) -> list[Path]:
    base = pdir / "cache/plugins"
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        return [base]
    if not base.is_dir():
        return []
    prefix = f"{MARKETPLACE}___{plugin}___"
    return sorted(p for p in base.iterdir() if p.name.startswith(prefix) and (p.exists() or p.is_symlink()))


def omp_targets_for_plugin(pdir: Path, plugin: str, existing: dict[str, str] | None) -> list[Path]:
    out = list(omp_cache_dirs(pdir, plugin))
    seen = {p.resolve(strict=False) for p in out}
    if existing and existing.get("installPath"):
        ep = Path(existing["installPath"])
        if (ep.exists() or ep.is_symlink()) and ep.resolve(strict=False) not in seen:
            out.append(ep)
    return out


def omp_user_entries(env_extra: dict[str, str] | None = None) -> dict[str, dict[str, str]]:
    proc = run_cli(["omp", "plugin", "list", "--json"], env_extra=env_extra, check_ok=False)
    if proc.returncode != 0:
        raise InstallError(f"读取 OMP 插件列表失败：{(proc.stderr or proc.stdout).strip()}")
    data = read_json_text(proc.stdout)
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict) or not isinstance(data.get("marketplace"), list):
        raise InstallError("OMP 插件列表 JSON 结构无效")
    out: dict[str, dict[str, str]] = {}
    for it in data["marketplace"]:
        if not isinstance(it, dict):
            continue
        pid = str(it.get("id") or "")
        entries = it.get("entries")
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, dict) and e.get("scope") == "user":
                    out[pid] = {"version": str(e.get("version") or ""), "installPath": str(e.get("installPath") or "")}
                    break
        elif it.get("scope") == "user":
            out[pid] = {"version": str(it.get("version") or ""), "installPath": str(it.get("installPath") or "")}
    return out


def _omp_is_disabled(pdir: Path, plugin: str) -> bool:
    lock_p = pdir / "omp-plugins.lock.json"
    if not lock_p.exists() and not lock_p.is_symlink():
        return False
    lock_data = read_json_strict(lock_p)
    pmap = lock_data.get("plugins")
    if pmap is not None and not isinstance(pmap, dict):
        raise InstallError(f"OMP 插件锁文件结构无效：{lock_p}")
    entry = (pmap or {}).get(plugin)
    return isinstance(entry, dict) and entry.get("enabled") is False


def _omp_runtime_link_ok(pdir: Path, plugin: str, expected_ip: Path) -> bool:
    nm_dir = pdir / "node_modules"
    lock_p = pdir / "omp-plugins.lock.json"
    link_p = nm_dir / plugin
    if link_p.exists() or link_p.is_symlink():
        return link_p.exists() and link_p.resolve(strict=False) == expected_ip.resolve(strict=False)
    if lock_p.exists() or nm_dir.is_dir():
        return False
    return True


def omp_sync(repo_cfg: dict[str, Any], role_models: list[tuple[str, str]], matt_cfg: dict[str, Any], self_merge: list[str]) -> bool:
    if not shutil.which("omp"):
        raise InstallError("需要 OMP CLI（omp）")
    pdir = omp_plugins_dir()
    dist_src = ROOT / "dist/omp"
    mp_root = pdir / ".jstack-marketplace"
    receipts_dir = pdir / ".jstack-receipts"
    env_extra = {"OMP_PLUGINS_DIR": str(pdir)}
    by_id = omp_user_entries(env_extra)

    for leg in LEGACY_V5_PLUGINS:
        if f"{leg}@{MARKETPLACE}" in by_id or (receipts_dir / f"{leg}.json").exists():
            raise InstallError(f"检测到旧版 v5 OMP 插件 {leg}@{MARKETPLACE}，请先用旧版卸载后再安装 v6")

    plans = []
    for p in ALL_PLUGINS:
        pid = f"{p}@{MARKETPLACE}"
        sdir = dist_plugin_dir("omp", p)
        ver = plugin_version(repo_cfg, p)
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        fb_here = ("omp", "skills/route/here.md") if p == "jstack" else None
        for tgt in omp_targets_for_plugin(pdir, p, existing):
            ok, errs = check_target_ownership(tgt, receipt, sdir, f"OMP {p}", fallback_here=fb_here)
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, sdir, ver, rpath, receipt, existing))

    def _sync_omp_mp_stage() -> None:
        existing_here = (mp_root / "jstack/skills/route/here.md").read_bytes() if (mp_root / "jstack/skills/route/here.md").is_file() else None
        replace_dir_atomic(dist_src, mp_root)
        if existing_here is not None:
            atomic_write_bytes(mp_root / "jstack/skills/route/here.md", existing_here, mode=0o644)

    def _omp_current_mp_source() -> Path | None:
        mp_list = run_cli(["omp", "plugin", "marketplace", "list"], env_extra=env_extra, check_ok=False)
        mp_match = re.search(rf"^\s*{MARKETPLACE}\s+(.+?)\s*$", mp_list.stdout, re.M)
        return Path(mp_match.group(1).strip()) if mp_match else None

    def _ensure_omp_marketplace() -> None:
        pdir.mkdir(parents=True, exist_ok=True)
        _sync_omp_mp_stage()
        cur_mp = _omp_current_mp_source()
        if cur_mp is not None:
            if cur_mp.resolve(strict=False) != mp_root.resolve(strict=False):
                run_cli(["omp", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra)
                run_cli(["omp", "plugin", "marketplace", "add", str(mp_root)], env_extra=env_extra)
            else:
                run_cli(["omp", "plugin", "marketplace", "update", MARKETPLACE], env_extra=env_extra, check_ok=False)
        else:
            run_cli(["omp", "plugin", "marketplace", "add", str(mp_root)], env_extra=env_extra)

    mp_ready = False
    fresh_any = False
    installed_paths: dict[str, Path] = {}

    for p, pid, sdir, ver, rpath, receipt, existing in plans[:2]:
        src_files = scan_tree_files(sdir)
        ep = Path(existing["installPath"]) if (existing and existing.get("installPath")) else None
        cdirs = omp_cache_dirs(pdir, p)
        single_ok = bool(ep and ep.is_dir() and len(cdirs) == 1 and cdirs[0].resolve(strict=False) == ep.resolve(strict=False))
        disabled = _omp_is_disabled(pdir, p)
        link_ok = bool(ep and _omp_runtime_link_ok(pdir, p, ep))
        if existing and existing.get("version") == ver and not disabled and link_ok and single_ok and not diff_trees(scan_tree_files(ep), src_files):
            if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                write_receipt(rpath, {"harness": "omp", "plugin": p, "version": ver, "install_path": str(ep), "files": src_files})
            installed_paths[p] = ep
            print(f"✓ OMP {p} 已是当前版本 {ver}（无变化）")
            continue

        if not mp_ready:
            _ensure_omp_marketplace()
            mp_ready = True
            existing = omp_user_entries(env_extra).get(pid)

        if existing:
            run_cli(["omp", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
        for cd in omp_targets_for_plugin(pdir, p, existing):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        run_cli(["omp", "plugin", "install", pid, "--scope", "user"], env_extra=env_extra)
        if _omp_is_disabled(pdir, p):
            run_cli(["omp", "plugin", "enable", p], env_extra=env_extra)
        after = omp_user_entries(env_extra).get(pid)
        if not after or after.get("version") != ver or not after.get("installPath"):
            actual_v = after.get("version") if after else "缺失"
            raise InstallError(f"OMP {pid} 安装后版本为 {actual_v}，预期 {ver}")
        ip = Path(after["installPath"])
        if not _omp_runtime_link_ok(pdir, p, ip):
            raise InstallError(f"OMP {pid} 安装后运行时链接损坏：{pdir / 'node_modules' / p}")
        files = scan_tree_files(ip)
        write_receipt(rpath, {"harness": "omp", "plugin": p, "version": ver, "install_path": str(ip), "files": files})
        installed_paths[p] = ip
        action = "已更新" if receipt is not None else "已安装"
        fresh_any = fresh_any or (receipt is None)
        print(f"✓ OMP {p} {action}（{ver}）")

    _, j_pid, j_sdir, j_ver, j_rpath, j_receipt, _ = plans[2]
    j_existing = omp_user_entries(env_extra).get(j_pid)
    here_bytes = render_here_md(
        "omp",
        str(installed_paths["pstack"].resolve(strict=False)),
        str(installed_paths["matt"].resolve(strict=False)),
        role_models, matt_cfg, self_merge,
    )
    expected_j_files = scan_tree_files(j_sdir)
    expected_j_files["skills/route/here.md"] = _here_file_entry(here_bytes)
    j_ep = Path(j_existing["installPath"]) if (j_existing and j_existing.get("installPath")) else None
    j_cdirs = omp_cache_dirs(pdir, "jstack")
    j_single_ok = bool(j_ep and j_ep.is_dir() and len(j_cdirs) == 1 and j_cdirs[0].resolve(strict=False) == j_ep.resolve(strict=False))
    j_disabled = _omp_is_disabled(pdir, "jstack")
    j_link_ok = bool(j_ep and _omp_runtime_link_ok(pdir, "jstack", j_ep))
    mp_here = mp_root / "jstack/skills/route/here.md"

    if j_existing and j_existing.get("version") == j_ver and not j_disabled and j_link_ok and j_single_ok and not diff_trees(scan_tree_files(j_ep), expected_j_files):
        if j_receipt is None or j_receipt.get("version") != j_ver or j_receipt.get("files") != expected_j_files:
            write_receipt(j_rpath, {"harness": "omp", "plugin": "jstack", "version": j_ver, "install_path": str(j_ep), "files": expected_j_files})
        j_ip = j_ep
        print(f"✓ OMP jstack 已是当前版本 {j_ver}（无变化）")
    elif j_existing and j_existing.get("version") == j_ver and not j_disabled and j_link_ok and j_single_ok and not diff_trees(scan_tree_files(j_ep, ignore_rel_paths={"skills/route/here.md"}), scan_tree_files(j_sdir)):
        atomic_write_bytes(j_ep / "skills/route/here.md", here_bytes, mode=0o644)
        if (mp_root / "jstack/skills/route").is_dir():
            atomic_write_bytes(mp_here, here_bytes, mode=0o644)
        write_receipt(j_rpath, {"harness": "omp", "plugin": "jstack", "version": j_ver, "install_path": str(j_ep), "files": expected_j_files})
        j_ip = j_ep
        print(f"✓ OMP jstack 已更新（{j_ver}）")
    else:
        if not mp_ready:
            _ensure_omp_marketplace()
            mp_ready = True
            j_existing = omp_user_entries(env_extra).get(j_pid)
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)
        if j_existing:
            run_cli(["omp", "plugin", "uninstall", j_pid, "--scope", "user"], env_extra=env_extra)
        for cd in omp_targets_for_plugin(pdir, "jstack", j_existing):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        run_cli(["omp", "plugin", "install", j_pid, "--scope", "user"], env_extra=env_extra)
        if _omp_is_disabled(pdir, "jstack"):
            run_cli(["omp", "plugin", "enable", "jstack"], env_extra=env_extra)
        j_after = omp_user_entries(env_extra).get(j_pid)
        if not j_after or j_after.get("version") != j_ver or not j_after.get("installPath"):
            actual_v = j_after.get("version") if j_after else "缺失"
            raise InstallError(f"OMP {j_pid} 安装后版本为 {actual_v}，预期 {j_ver}")
        j_ip = Path(j_after["installPath"])
        if not _omp_runtime_link_ok(pdir, "jstack", j_ip):
            raise InstallError(f"OMP {j_pid} 安装后运行时链接损坏：{pdir / 'node_modules/jstack'}")
        atomic_write_bytes(j_ip / "skills/route/here.md", here_bytes, mode=0o644)
        files = scan_tree_files(j_ip)
        write_receipt(j_rpath, {"harness": "omp", "plugin": "jstack", "version": j_ver, "install_path": str(j_ip), "files": files})
        action = "已更新" if j_receipt is not None else "已安装"
        fresh_any = fresh_any or (j_receipt is None)
        print(f"✓ OMP jstack {action}（{j_ver}）")

    cur_omp_mp = _omp_current_mp_source()
    if not mp_ready and (cur_omp_mp is None or cur_omp_mp.resolve(strict=False) != mp_root.resolve(strict=False) or not (mp_root / ".claude-plugin/marketplace.json").is_file()):
        _ensure_omp_marketplace()
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)
    elif (mp_root / "jstack/skills/route").is_dir() and (not mp_here.is_file() or mp_here.read_bytes() != here_bytes):
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)

    verify_here_paths_exist(j_ip / "skills/route", "omp", installed_paths["pstack"], installed_paths["matt"])
    return fresh_any


def omp_uninstall() -> None:
    if not shutil.which("omp"):
        raise InstallError("需要 OMP CLI（omp）")
    pdir = omp_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    env_extra = {"OMP_PLUGINS_DIR": str(pdir)}
    by_id = omp_user_entries(env_extra)

    plans = []
    for p in reversed(ALL_PLUGINS):
        pid = f"{p}@{MARKETPLACE}"
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        sdir = dist_plugin_dir("omp", p) if dist_plugin_dir("omp", p).is_dir() else None
        fb_here = ("omp", "skills/route/here.md") if p == "jstack" else None
        targets = omp_targets_for_plugin(pdir, p, existing)
        for tgt in targets:
            ok, errs = check_target_ownership(tgt, receipt, sdir, f"OMP {p}", fallback_here=fb_here)
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, rpath, existing, targets))

    removed_by_plugin: dict[str, bool] = {}
    for p, pid, _rpath, existing, targets in plans:
        did_cli = False
        if existing:
            run_cli(["omp", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
            did_cli = True
        removed_by_plugin[p] = did_cli or bool(targets)

    after_by_id = omp_user_entries(env_extra)
    still_active = [f"{p}@{MARKETPLACE}" for p in ALL_PLUGINS if f"{p}@{MARKETPLACE}" in after_by_id]
    if still_active:
        raise InstallError(f"OMP 卸载校验失败，宿主配置中仍保留已登记的插件：{', '.join(still_active)}")

    for p, _pid, rpath, existing, _targets in plans:
        for cd in omp_targets_for_plugin(pdir, p, existing):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        lnk = pdir / "node_modules" / p
        if lnk.is_symlink() and not lnk.exists():
            lnk.unlink()
        if rpath.exists():
            rpath.unlink()
        if removed_by_plugin[p]:
            print(f"✓ 已卸载 OMP {p}")
        else:
            print(f"- OMP 未安装 {p}，无需卸载")
    remove_if_empty(pdir / "node_modules")
    remove_if_empty(pdir / "cache/plugins")
    remaining_omp = [k for k in after_by_id if k.endswith(f"@{MARKETPLACE}")]
    if not remaining_omp:
        run_cli(["omp", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra, check_ok=False)
        mp_stage = pdir / ".jstack-marketplace"
        if mp_stage.is_dir() and not mp_stage.is_symlink():
            shutil.rmtree(mp_stage, ignore_errors=True)
        remove_if_empty(pdir / "cache/marketplaces")
        remove_if_empty(pdir / "cache")
    remove_if_empty(receipts_dir)


# ---- Codex ----
_TOML_PLUGIN_SECTION_RE = re.compile(r'^\[\s*plugins\s*\.\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_.@-]+))\s*\]\s*$')
_TOML_MP_JSTACK_SECTION_RE = re.compile(r'^\[\s*marketplaces\s*\.\s*(?:"jstack"|\'jstack\'|jstack)\s*\]\s*$')
_TOML_SOURCE_RE = re.compile(r'^source\s*=\s*(?:"((?:[^"\\]|\\.)*)"|\'([^\']*)\')\s*$')
_TOML_SECTION_RE = re.compile(r"^\[.*\]\s*$")
_TOML_ENABLED_RE = re.compile(r"^enabled\s*=\s*(true|false)\s*$", re.I)


def _strip_toml_comment(line: str) -> str:
    in_q: str | None = None
    esc = False
    for idx, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if in_q == '"' and ch == "\\":
            esc = True
            continue
        if ch in ('"', "'"):
            if in_q is None:
                in_q = ch
            elif in_q == ch:
                in_q = None
        elif ch == "#" and in_q is None:
            return line[:idx]
    return line


def _codex_config_toml_plugins(codex_home: Path) -> dict[str, bool]:
    cfg_p = codex_home / "config.toml"
    if not cfg_p.is_file() or cfg_p.is_symlink():
        return {}
    try:
        raw = cfg_p.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallError(f"无法读取 Codex 配置文件 {cfg_p}：{exc}") from exc
    states: dict[str, bool] = {}
    cur_pid: str | None = None
    for raw_ln in raw.splitlines():
        ln = _strip_toml_comment(raw_ln).strip()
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


def _codex_configured_jstack_mp_source(codex_home: Path) -> Path | None:
    cfg_p = codex_home / "config.toml"
    if cfg_p.is_file() and not cfg_p.is_symlink():
        try:
            raw = cfg_p.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        in_mp = False
        for raw_ln in raw.splitlines():
            ln = _strip_toml_comment(raw_ln).strip()
            if not ln:
                continue
            if _TOML_MP_JSTACK_SECTION_RE.match(ln):
                in_mp = True
                continue
            if _TOML_SECTION_RE.match(ln):
                in_mp = False
                continue
            if in_mp:
                m_src = _TOML_SOURCE_RE.match(ln)
                if m_src:
                    if m_src.group(1) is not None:
                        val = read_json_text(f'"{m_src.group(1)}"')
                        sval = val if isinstance(val, str) else m_src.group(1)
                    else:
                        sval = m_src.group(2) or ""
                    if sval:
                        return Path(sval)
    mp_json = codex_home / "mp.json"
    if mp_json.is_file() and not mp_json.is_symlink():
        mp_obj = read_json(mp_json)
        if isinstance(mp_obj, dict) and isinstance(mp_obj.get("source"), str) and mp_obj["source"]:
            return Path(mp_obj["source"])
    return None


def _stage_codex_marketplace(codex_home: Path) -> Path:
    mp_stage = codex_home / "plugins/.jstack-marketplace"
    dist_src = ROOT / "dist/codex"
    if not (dist_src / ".claude-plugin/marketplace.json").is_file() or not is_dist_fresh_and_intact(ROOT):
        try:
            build_dist(ROOT)
        except CoreError as exc:
            raise InstallError(str(exc)) from exc
    existing_here = (mp_stage / "jstack/skills/route/here.md").read_bytes() if (mp_stage / "jstack/skills/route/here.md").is_file() else None
    replace_dir_atomic(dist_src, mp_stage)
    if existing_here is not None:
        atomic_write_bytes(mp_stage / "jstack/skills/route/here.md", existing_here, mode=0o644)
    return mp_stage


def _heal_codex_marketplace_if_missing(codex_home: Path, env_extra: dict[str, str]) -> None:
    cur_src = _codex_configured_jstack_mp_source(codex_home)
    if cur_src is not None and not (cur_src / ".claude-plugin/marketplace.json").is_file():
        mp_stage = _stage_codex_marketplace(codex_home)
        run_cli(["codex", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra, check_ok=False)
        run_cli(["codex", "plugin", "marketplace", "add", str(mp_stage), "--json"], env_extra=env_extra)


def codex_installed_entries(codex_home: Path, env_extra: dict[str, str]) -> dict[str, dict[str, Any]]:
    if not codex_home.is_dir():
        return {}
    proc = run_cli(["codex", "plugin", "list", "--marketplace", MARKETPLACE, "--json"], env_extra=env_extra, check_ok=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise InstallError(f"读取 Codex 插件列表失败：{detail or f'exit {proc.returncode}'}")
    data = read_json_text(proc.stdout)
    if not isinstance(data, dict) or not isinstance(data.get("installed"), list):
        raise InstallError("Codex 插件列表 JSON 结构无效")
    out: dict[str, dict[str, Any]] = {}
    for it in data["installed"]:
        if isinstance(it, dict) and isinstance(it.get("pluginId"), str):
            out[it["pluginId"]] = it
    return out


def codex_cache_dirs(codex_home: Path, plugin: str) -> list[Path]:
    base = codex_home / "plugins/cache" / MARKETPLACE / plugin
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        return [base]
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.exists() or p.is_symlink())


def codex_sync(repo_cfg: dict[str, Any], role_models: list[tuple[str, str]], matt_cfg: dict[str, Any], self_merge: list[str]) -> bool:
    if not shutil.which("codex"):
        raise InstallError("需要 Codex CLI（codex）")
    codex_home = codex_home_dir()
    codex_home.mkdir(parents=True, exist_ok=True)
    mp_root = codex_home / "plugins/.jstack-marketplace"
    env_extra = {"CODEX_HOME": str(codex_home)}
    receipts_dir = codex_home / "plugins/.jstack-receipts"
    _heal_codex_marketplace_if_missing(codex_home, env_extra)
    installed = codex_installed_entries(codex_home, env_extra)

    for leg in LEGACY_V5_PLUGINS:
        if f"{leg}@{MARKETPLACE}" in installed or (receipts_dir / f"{leg}.json").exists():
            raise InstallError(f"检测到旧版 v5 Codex 插件 {leg}@{MARKETPLACE}，请先用旧版卸载后再安装 v6")

    plans = []
    for p in ALL_PLUGINS:
        pid = f"{p}@{MARKETPLACE}"
        sdir = dist_plugin_dir("codex", p)
        ver = plugin_version(repo_cfg, p)
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = installed.get(pid)
        cdirs = codex_cache_dirs(codex_home, p)
        fb_here = ("codex", "skills/route/here.md") if p == "jstack" else None
        for cd in cdirs:
            ok, errs = check_target_ownership(cd, receipt, sdir, f"Codex {p}", fallback_here=fb_here)
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, sdir, ver, rpath, receipt, existing, cdirs))

    def _ensure_codex_marketplace() -> None:
        _stage_codex_marketplace(codex_home)
        mp_proc = run_cli(["codex", "plugin", "marketplace", "list", "--json"], env_extra=env_extra, check_ok=False)
        if mp_proc.returncode != 0:
            detail = (mp_proc.stderr or mp_proc.stdout).strip()
            raise InstallError(f"读取 Codex marketplace 列表失败：{detail or f'exit {mp_proc.returncode}'}")
        mp_data = read_json_text(mp_proc.stdout)
        if not isinstance(mp_data, dict) or not isinstance(mp_data.get("marketplaces"), list):
            raise InstallError("Codex marketplace 列表 JSON 结构无效")
        mps = mp_data["marketplaces"]
        existing_mp = next((m for m in mps if isinstance(m, dict) and m.get("name") == MARKETPLACE), None)
        if existing_mp is not None:
            raw_loc = str(existing_mp.get("root") or ((existing_mp.get("marketplaceSource") or {}).get("source") if isinstance(existing_mp.get("marketplaceSource"), dict) else "") or "")
            if not raw_loc or Path(raw_loc).resolve(strict=False) != mp_root.resolve(strict=False):
                run_cli(["codex", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra)
                run_cli(["codex", "plugin", "marketplace", "add", str(mp_root), "--json"], env_extra=env_extra)
        else:
            run_cli(["codex", "plugin", "marketplace", "add", str(mp_root), "--json"], env_extra=env_extra)

    mp_ready = False
    fresh_any = False
    installed_paths: dict[str, Path] = {}

    for p, pid, sdir, ver, rpath, receipt, existing, cdirs in plans[:2]:
        src_files = scan_tree_files(sdir)
        active = bool(existing and existing.get("installed") is not False and existing.get("enabled") is not False)
        single_ok = (
            len(cdirs) == 1 and not cdirs[0].is_symlink()
            and (read_json(cdirs[0] / ".claude-plugin/plugin.json") or {}).get("version") == ver
            and not diff_trees(scan_tree_files(cdirs[0]), src_files)
        )
        if active and single_ok:
            if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                write_receipt(rpath, {"harness": "codex", "plugin": p, "version": ver, "install_path": str(cdirs[0]), "files": src_files})
            installed_paths[p] = cdirs[0]
            print(f"✓ Codex {p} 已是当前版本 {ver}（无变化）")
            continue

        if not mp_ready:
            _ensure_codex_marketplace()
            mp_ready = True
            existing = codex_installed_entries(codex_home, env_extra).get(pid)

        if existing:
            run_cli(["codex", "plugin", "remove", pid, "--json"], env_extra=env_extra, check_ok=True)
        for cd in codex_cache_dirs(codex_home, p):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        run_cli(["codex", "plugin", "add", pid, "--json"], env_extra=env_extra)
        matched = [
            cd for cd in codex_cache_dirs(codex_home, p)
            if not cd.is_symlink() and (read_json(cd / ".claude-plugin/plugin.json") or {}).get("version") == ver
        ]
        if not matched:
            raise InstallError(f"Codex {p} 缓存未发现版本 {ver}")
        ip = matched[0]
        files = scan_tree_files(ip)
        write_receipt(rpath, {"harness": "codex", "plugin": p, "version": ver, "install_path": str(ip), "files": files})
        installed_paths[p] = ip
        action = "已更新" if receipt is not None else "已安装"
        fresh_any = fresh_any or (receipt is None)
        print(f"✓ Codex {p} {action}（{ver}）")

    _, j_pid, j_sdir, j_ver, j_rpath, j_receipt, _, _ = plans[2]
    j_existing = codex_installed_entries(codex_home, env_extra).get(j_pid)
    j_cdirs = codex_cache_dirs(codex_home, "jstack")
    here_bytes = render_here_md(
        "codex",
        str(installed_paths["pstack"].resolve(strict=False)),
        str(installed_paths["matt"].resolve(strict=False)),
        role_models, matt_cfg, self_merge,
    )
    expected_j_files = scan_tree_files(j_sdir)
    expected_j_files["skills/route/here.md"] = _here_file_entry(here_bytes)
    j_active = bool(j_existing and j_existing.get("installed") is not False and j_existing.get("enabled") is not False)
    mp_here = mp_root / "jstack/skills/route/here.md"

    if (
        j_active and len(j_cdirs) == 1 and not j_cdirs[0].is_symlink()
        and (read_json(j_cdirs[0] / ".claude-plugin/plugin.json") or {}).get("version") == j_ver
        and not diff_trees(scan_tree_files(j_cdirs[0]), expected_j_files)
    ):
        if j_receipt is None or j_receipt.get("version") != j_ver or j_receipt.get("files") != expected_j_files:
            write_receipt(j_rpath, {"harness": "codex", "plugin": "jstack", "version": j_ver, "install_path": str(j_cdirs[0]), "files": expected_j_files})
        j_ip = j_cdirs[0]
        print(f"✓ Codex jstack 已是当前版本 {j_ver}（无变化）")
    elif (
        j_active and len(j_cdirs) == 1 and not j_cdirs[0].is_symlink()
        and (read_json(j_cdirs[0] / ".claude-plugin/plugin.json") or {}).get("version") == j_ver
        and not diff_trees(scan_tree_files(j_cdirs[0], ignore_rel_paths={"skills/route/here.md"}), scan_tree_files(j_sdir))
    ):
        atomic_write_bytes(j_cdirs[0] / "skills/route/here.md", here_bytes, mode=0o644)
        if (mp_root / "jstack/skills/route").is_dir():
            atomic_write_bytes(mp_here, here_bytes, mode=0o644)
        write_receipt(j_rpath, {"harness": "codex", "plugin": "jstack", "version": j_ver, "install_path": str(j_cdirs[0]), "files": expected_j_files})
        j_ip = j_cdirs[0]
        print(f"✓ Codex jstack 已更新（{j_ver}）")
    else:
        if not mp_ready:
            _ensure_codex_marketplace()
            mp_ready = True
            j_existing = codex_installed_entries(codex_home, env_extra).get(j_pid)
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)
        if j_existing:
            run_cli(["codex", "plugin", "remove", j_pid, "--json"], env_extra=env_extra, check_ok=True)
        for cd in codex_cache_dirs(codex_home, "jstack"):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        run_cli(["codex", "plugin", "add", j_pid, "--json"], env_extra=env_extra)
        matched = [
            cd for cd in codex_cache_dirs(codex_home, "jstack")
            if not cd.is_symlink() and (read_json(cd / ".claude-plugin/plugin.json") or {}).get("version") == j_ver
        ]
        if not matched:
            raise InstallError(f"Codex jstack 缓存未发现版本 {j_ver}")
        j_ip = matched[0]
        atomic_write_bytes(j_ip / "skills/route/here.md", here_bytes, mode=0o644)
        files = scan_tree_files(j_ip)
        write_receipt(j_rpath, {"harness": "codex", "plugin": "jstack", "version": j_ver, "install_path": str(j_ip), "files": files})
        action = "已更新" if j_receipt is not None else "已安装"
        fresh_any = fresh_any or (j_receipt is None)
        print(f"✓ Codex jstack {action}（{j_ver}）")

    cur_codex_mp = _codex_configured_jstack_mp_source(codex_home)
    if not mp_ready and (cur_codex_mp is None or cur_codex_mp.resolve(strict=False) != mp_root.resolve(strict=False) or not (mp_root / ".claude-plugin/marketplace.json").is_file()):
        _ensure_codex_marketplace()
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)
    elif (mp_root / "jstack/skills/route").is_dir() and (not mp_here.is_file() or mp_here.read_bytes() != here_bytes):
        atomic_write_bytes(mp_here, here_bytes, mode=0o644)

    verify_here_paths_exist(j_ip / "skills/route", "codex", installed_paths["pstack"], installed_paths["matt"])
    return fresh_any


def codex_uninstall() -> None:
    codex_home = codex_home_dir()
    if not codex_home.is_dir():
        for p in reversed(ALL_PLUGINS):
            print(f"- Codex 未安装 {p}，无需卸载")
        return
    if not shutil.which("codex"):
        raise InstallError("需要 Codex CLI（codex）")
    env_extra = {"CODEX_HOME": str(codex_home)}
    receipts_dir = codex_home / "plugins/.jstack-receipts"
    _heal_codex_marketplace_if_missing(codex_home, env_extra)
    installed = codex_installed_entries(codex_home, env_extra)
    toml_plugins = _codex_config_toml_plugins(codex_home)
    plans = []
    for p in reversed(ALL_PLUGINS):
        pid = f"{p}@{MARKETPLACE}"
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = installed.get(pid)
        in_toml = pid in toml_plugins
        cdirs = codex_cache_dirs(codex_home, p)
        sdir = dist_plugin_dir("codex", p) if dist_plugin_dir("codex", p).is_dir() else None
        fb_here = ("codex", "skills/route/here.md") if p == "jstack" else None
        for cd in cdirs:
            ok, errs = check_target_ownership(cd, receipt, sdir, f"Codex {p}", fallback_here=fb_here)
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, rpath, existing, in_toml, cdirs))

    removed_by_plugin: dict[str, bool] = {}
    for p, pid, _rpath, existing, in_toml, cdirs in plans:
        did_cli = False
        if existing or in_toml:
            run_cli(["codex", "plugin", "remove", pid, "--json"], env_extra=env_extra)
            did_cli = True
        removed_by_plugin[p] = did_cli or bool(cdirs)

    after_installed = codex_installed_entries(codex_home, env_extra)
    after_toml = _codex_config_toml_plugins(codex_home)
    still_active = [
        f"{p}@{MARKETPLACE}"
        for p in ALL_PLUGINS
        if f"{p}@{MARKETPLACE}" in after_installed or after_toml.get(f"{p}@{MARKETPLACE}") is True
    ]
    if still_active:
        raise InstallError(f"Codex 卸载校验失败，宿主配置中仍保留已登记或启用的插件：{', '.join(still_active)}")

    for p, _pid, rpath, _existing, _in_toml, _cdirs in plans:
        for cd in codex_cache_dirs(codex_home, p):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
        remove_if_empty(codex_home / "plugins/cache" / MARKETPLACE / p)
        if rpath.exists():
            rpath.unlink()
        if removed_by_plugin[p]:
            print(f"✓ 已卸载 Codex {p}")
        else:
            print(f"- Codex 未安装 {p}，无需卸载")
    legacy_ids = {f"{leg}@{MARKETPLACE}" for leg in LEGACY_V5_PLUGINS}
    mp_stage = codex_home / "plugins/.jstack-marketplace"
    if not any(k.endswith(f"@{MARKETPLACE}") for k in after_installed) and not any(
        k.endswith(f"@{MARKETPLACE}") and k not in legacy_ids for k in after_toml
    ):
        run_cli(["codex", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra, check_ok=False)
        if mp_stage.is_dir() and not mp_stage.is_symlink():
            shutil.rmtree(mp_stage, ignore_errors=True)
    remove_if_empty(codex_home / "plugins/cache" / MARKETPLACE)
    remove_if_empty(codex_home / "plugins/cache")
    remove_if_empty(receipts_dir)
    remove_if_empty(codex_home / "plugins")


# ---- Multi-Harness Update Preflight & Transactional Rollback ----
def preflight_harness_for_update(harness: str, repo_cfg: dict[str, Any], user_cfg: dict[str, Any]) -> None:
    if harness not in SUPPORTED_HARNESSES:
        raise InstallError(f"config.json 中包含未知宿主：{harness}")
    h_cfg = (user_cfg.get("harnesses") or {}).get(harness)
    if not isinstance(h_cfg, dict):
        raise InstallError(f"config.json 中 harnesses.{harness} 必须是 JSON 对象")
    compute_role_models(repo_cfg, h_cfg)

    def _opt_sdir(h_name: str, p_name: str) -> Path | None:
        sd = dist_plugin_dir(h_name, p_name)
        return sd if sd.is_dir() else None

    if harness == "cursor":
        pdir = cursor_plugins_dir()
        rdir = pdir / ".jstack-receipts"
        for leg in LEGACY_V5_PLUGINS:
            if (pdir / "local" / leg).exists() or (rdir / f"{leg}.json").exists():
                raise InstallError(f"检测到旧版 v5 Cursor 插件 {leg}，请先用旧版卸载后再安装 v6：{pdir / 'local' / leg}")
        for p in ALL_PLUGINS:
            ok, errs = check_target_ownership(
                pdir / "local" / p, load_receipt(rdir / f"{p}.json"),
                _opt_sdir("cursor", p), f"Cursor {p}",
                ignore_node_modules=(p == "pstack"),
                fallback_here=("cursor", "skills/route/here.md") if p == "jstack" else None,
            )
            if not ok:
                raise InstallError("；".join(errs))
        return

    if harness == "opencode":
        verify_opencode_v2()
        oc_cfg = opencode_config_dir()
        if oc_cfg.is_symlink():
            raise InstallError(f"OpenCode 配置目录是符号链接，拒绝写入：{oc_cfg}")
        rdir = oc_cfg / "jstack/.receipts"
        p_rec = load_receipt(rdir / "pstack.json")
        m_rec = load_receipt(rdir / "matt.json")
        r_rec = load_receipt(rdir / "jstack.json")
        j_sdir = _opt_sdir("opencode", "jstack")
        r_sdir = (j_sdir / "skills/route") if (j_sdir and (j_sdir / "skills/route").is_dir()) else None
        for tgt, rec, sd, lbl, ign, fb_h in (
            (oc_cfg / "jstack/pstack", p_rec, _opt_sdir("opencode", "pstack"), "OpenCode pstack", True, None),
            (oc_cfg / "jstack/matt", m_rec, _opt_sdir("opencode", "matt"), "OpenCode matt", False, None),
            (oc_cfg / "skills/route", r_rec, r_sdir, "OpenCode jstack", False, ("opencode", "here.md")),
        ):
            ok, errs = check_target_ownership(tgt, rec, sd, lbl, ignore_node_modules=ign, fallback_here=fb_h)
            if not ok:
                raise InstallError("；".join(errs))
        _check_custom_agent_ownership(oc_cfg / "agents", p_rec, _opt_sdir("opencode", "pstack"), "OpenCode")
        return

    if harness == "generic":
        dest_dir = resolve_generic_dest(None, user_cfg)
        label_h = f"Generic ({dest_dir})"
        if dest_dir.is_symlink():
            raise InstallError(f"{label_h} 目标目录是符号链接，拒绝写入：{dest_dir}")
        rdir = dest_dir / ".jstack-receipts"
        route_tgt = dest_dir / "route"
        up_base = route_tgt / "upstream"
        _check_generic_upstream_clean(up_base, label_h)
        j_sdir = _opt_sdir("generic", "jstack")
        r_sdir = (j_sdir / "skills/route") if (j_sdir and (j_sdir / "skills/route").is_dir()) else None
        p_sdir = (ROOT / "dist/claude-code/pstack") if (ROOT / "dist/claude-code/pstack").is_dir() else None
        for tgt, rec, sd, lbl, ign_nm, ign_rel, fb_h in (
            (route_tgt, load_receipt(rdir / "jstack.json"), r_sdir, f"{label_h} jstack", True, {"upstream"}, ("generic", "here.md")),
            (up_base / "pstack", load_receipt(rdir / "pstack.json"), p_sdir, f"{label_h} pstack", True, None, None),
            (up_base / "matt", load_receipt(rdir / "matt.json"), _opt_sdir("generic", "matt"), f"{label_h} matt", False, None, None),
        ):
            ok, errs = check_target_ownership(tgt, rec, sd, lbl, ignore_node_modules=ign_nm, ignore_rel_paths=ign_rel, fallback_here=fb_h)
            if not ok:
                raise InstallError("；".join(errs))
        return

    if harness == "pi":
        if not shutil.which("pi"):
            raise InstallError("需要 Pi CLI（pi）")
        agent_dir = pi_agent_dir()
        rdir = agent_dir / "jstack/.receipts"
        for leg in LEGACY_V5_PLUGINS:
            if (agent_dir / "jstack" / leg).exists() or (rdir / f"{leg}.json").exists():
                raise InstallError(f"检测到旧版 v5 Pi 插件 {leg}，请先用旧版卸载后再安装 v6：{agent_dir / 'jstack' / leg}")
        pi_settings_packages(agent_dir)
        for p in ALL_PLUGINS:
            rec = load_receipt(rdir / f"{p}.json")
            ok, errs = check_target_ownership(
                agent_dir / "jstack" / p, rec, _opt_sdir("pi", p), f"Pi {p}",
                fallback_here=("pi", "skills/route/here.md") if p == "jstack" else None,
            )
            if not ok:
                raise InstallError("；".join(errs))
            if p == "pstack":
                _check_custom_agent_ownership(agent_dir / "agents", rec, _opt_sdir("pi", "pstack"), "Pi")
        return

    if harness == "claude-code":
        if not shutil.which("claude"):
            raise InstallError("需要 Claude Code CLI（claude）")
        cfg_dir = claude_config_dir()
        st_p = cfg_dir / "settings.json"
        if st_p.exists() or st_p.is_symlink():
            st_obj = read_json_strict(st_p)
            if st_obj.get("enabledPlugins") is not None and not isinstance(st_obj.get("enabledPlugins"), dict):
                raise InstallError(f"Claude Code settings.json 中 enabledPlugins 必须是对象：{st_p}")
        env_extra = {"CLAUDE_CONFIG_DIR": str(cfg_dir)}
        rdir = cfg_dir / "plugins/.jstack-receipts"
        entries = [e for e in claude_all_entries(cfg_dir, env_extra) if e["scope"] == "user"]
        by_id = {e["id"]: e for e in entries}
        for leg in LEGACY_V5_PLUGINS:
            if f"{leg}@{MARKETPLACE}" in by_id or (rdir / f"{leg}.json").exists():
                raise InstallError(f"检测到旧版 v5 Claude Code 插件 {leg}@{MARKETPLACE}，请先用旧版卸载后再安装 v6")
        for p in ALL_PLUGINS:
            pid = f"{p}@{MARKETPLACE}"
            conflicts = [
                e["id"] for e in entries
                if e["id"] != pid and (
                    e["id"].startswith(f"{p}@")
                    or (p == "matt" and e["id"].startswith(("mattpocock-skills@", "spec@")))
                )
            ]
            if conflicts:
                raise InstallError(f"Claude Code 用户级已安装冲突插件 {', '.join(conflicts)}，请先卸载后再安装 {pid}")
            ex = by_id.get(pid)
            rec = load_receipt(rdir / f"{p}.json")
            fb_here = ("claude-code", "skills/route/here.md") if p == "jstack" else None
            for tgt in claude_targets_for_plugin(cfg_dir, p, ex):
                ok, errs = check_target_ownership(tgt, rec, _opt_sdir("claude-code", p), f"Claude Code {p}", fallback_here=fb_here)
                if not ok:
                    raise InstallError("；".join(errs))
        return

    if harness == "omp":
        if not shutil.which("omp"):
            raise InstallError("需要 OMP CLI（omp）")
        pdir = omp_plugins_dir()
        rdir = pdir / ".jstack-receipts"
        by_id = omp_user_entries({"OMP_PLUGINS_DIR": str(pdir)})
        for leg in LEGACY_V5_PLUGINS:
            if f"{leg}@{MARKETPLACE}" in by_id or (rdir / f"{leg}.json").exists():
                raise InstallError(f"检测到旧版 v5 OMP 插件 {leg}@{MARKETPLACE}，请先用旧版卸载后再安装 v6")
        for p in ALL_PLUGINS:
            _omp_is_disabled(pdir, p)
            ex = by_id.get(f"{p}@{MARKETPLACE}")
            rec = load_receipt(rdir / f"{p}.json")
            fb_here = ("omp", "skills/route/here.md") if p == "jstack" else None
            for tgt in omp_targets_for_plugin(pdir, p, ex):
                ok, errs = check_target_ownership(tgt, rec, _opt_sdir("omp", p), f"OMP {p}", fallback_here=fb_here)
                if not ok:
                    raise InstallError("；".join(errs))
        return

    if harness == "codex":
        if not shutil.which("codex"):
            raise InstallError("需要 Codex CLI（codex）")
        codex_home = codex_home_dir()
        rdir = codex_home / "plugins/.jstack-receipts"
        toml_plugins: dict[str, bool] = {}
        if codex_home.is_dir():
            toml_plugins = _codex_config_toml_plugins(codex_home)
            cur_mp = _codex_configured_jstack_mp_source(codex_home)
            if cur_mp is not None and not (cur_mp / ".claude-plugin/marketplace.json").is_file():
                # Read-only preflight: verify CLI binary works without mutating CODEX_HOME before snapshot;
                # `codex_sync` will stage `$CODEX_HOME/plugins/.jstack-marketplace` inside the transaction.
                run_cli(["codex", "--version"], env_extra={"CODEX_HOME": str(codex_home)})
                installed = {}
            else:
                installed = codex_installed_entries(codex_home, {"CODEX_HOME": str(codex_home)})
        else:
            installed = {}
        for leg in LEGACY_V5_PLUGINS:
            if f"{leg}@{MARKETPLACE}" in installed or (rdir / f"{leg}.json").exists():
                raise InstallError(f"检测到旧版 v5 Codex 插件 {leg}@{MARKETPLACE}，请先用旧版卸载后再安装 v6")
        for p in ALL_PLUGINS:
            rec = load_receipt(rdir / f"{p}.json")
            fb_here = ("codex", "skills/route/here.md") if p == "jstack" else None
            for cd in codex_cache_dirs(codex_home, p):
                ok, errs = check_target_ownership(cd, rec, _opt_sdir("codex", p), f"Codex {p}", fallback_here=fb_here)
                if not ok:
                    raise InstallError("；".join(errs))
        return


def _save_backup_item(target: Path, slot_dir: Path) -> dict[str, Any]:
    missing_ancs: list[str] = []
    cur_anc = target.parent
    while str(cur_anc) not in ("", "/", ".") and cur_anc != cur_anc.parent:
        if not cur_anc.exists() and not cur_anc.is_symlink():
            missing_ancs.append(str(cur_anc))
        else:
            break
        cur_anc = cur_anc.parent

    if target.is_symlink():
        return {"path": str(target), "kind": "symlink", "link": os.readlink(target), "missing_ancs": missing_ancs}
    if not target.exists():
        return {"path": str(target), "kind": "none", "missing_ancs": missing_ancs}
    st = target.lstat()
    if stat.S_ISREG(st.st_mode):
        slot_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, slot_dir / "payload")
        return {"path": str(target), "kind": "file", "mode": stat.S_IMODE(st.st_mode), "missing_ancs": missing_ancs}
    if stat.S_ISDIR(st.st_mode):
        copy_tree(target, slot_dir / "payload")
        return {"path": str(target), "kind": "dir", "missing_ancs": missing_ancs}
    return {"path": str(target), "kind": "other", "missing_ancs": missing_ancs}


def _restore_backup_item(meta: dict[str, Any], slot_dir: Path) -> None:
    target = Path(meta["path"])
    kind = meta["kind"]
    if kind == "none":
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        for anc in meta.get("missing_ancs") or []:
            remove_if_empty(Path(anc))
        return
    if kind == "symlink":
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(meta["link"])
        return
    if kind == "file":
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        data = (slot_dir / "payload").read_bytes()
        atomic_write_bytes(target, data, mode=meta.get("mode") or 0o644)
        return
    if kind == "dir":
        if target.is_symlink() or target.is_file():
            target.unlink()
        replace_dir_atomic(slot_dir / "payload", target)


def _snapshot_harness_for_tx(harness: str, user_cfg: dict[str, Any], h_slot: Path) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}

    def add(p: Path) -> None:
        idx = len(items)
        info = _save_backup_item(p, h_slot / f"item-{idx}")
        info["slot"] = f"item-{idx}"
        items.append(info)

    if harness == "cursor":
        pdir = cursor_plugins_dir()
        for p in ALL_PLUGINS:
            add(pdir / "local" / p)
        add(pdir / ".jstack-receipts")
        add(cursor_home_dir() / "rules/pstack-models.mdc")
    elif harness == "opencode":
        oc_cfg = opencode_config_dir()
        add(oc_cfg / "jstack")
        add(oc_cfg / "skills/route")
        ag_dir = oc_cfg / "agents"
        extra["agents_dir"] = str(ag_dir)
        extra["pre_agents"] = sorted(x.name for x in ag_dir.iterdir()) if ag_dir.is_dir() else None
        p_rec = load_receipt(oc_cfg / "jstack/.receipts/pstack.json")
        sdir = dist_plugin_dir("opencode", "pstack")
        for aname in sorted(set((p_rec or {}).get("agent_files") or {}) | set(_available_agent_names(sdir if sdir.is_dir() else None))):
            add(ag_dir / f"{aname}.md")
    elif harness == "generic":
        ddir = resolve_generic_dest(None, user_cfg)
        add(ddir / "route")
        add(ddir / ".jstack-receipts")
    elif harness == "pi":
        agent_dir = pi_agent_dir()
        add(agent_dir / "jstack")
        add(agent_dir / "settings.json")
        ag_dir = agent_dir / "agents"
        extra["agents_dir"] = str(ag_dir)
        extra["pre_agents"] = sorted(x.name for x in ag_dir.iterdir()) if ag_dir.is_dir() else None
        p_rec = load_receipt(agent_dir / "jstack/.receipts/pstack.json")
        sdir = dist_plugin_dir("pi", "pstack")
        for aname in sorted(set((p_rec or {}).get("agent_files") or {}) | set(_available_agent_names(sdir if sdir.is_dir() else None))):
            add(ag_dir / f"{aname}.md")
    elif harness == "claude-code":
        cfg_dir = claude_config_dir()
        add(cfg_dir / "plugins/installed_plugins.json")
        add(cfg_dir / "plugins/known_marketplaces.json")
        add(cfg_dir / "plugins/cache" / MARKETPLACE)
        add(cfg_dir / "plugins/.jstack-marketplace")
        add(cfg_dir / "plugins/.jstack-receipts")
        add(cfg_dir / "settings.json")
        add(cfg_dir / "rules/pstack-models.md")
    elif harness == "omp":
        pdir = omp_plugins_dir()
        extra["omp_pdir"] = str(pdir)
        top_files = sorted(x.name for x in pdir.iterdir() if x.is_file() or x.is_symlink()) if pdir.is_dir() else None
        extra["pre_top_files"] = top_files
        for fn in top_files or []:
            add(pdir / fn)
        add(pdir / ".jstack-marketplace")
        add(pdir / ".jstack-receipts")
        for p in ALL_PLUGINS:
            add(pdir / "node_modules" / p)
        add(pdir / "cache/marketplaces" / MARKETPLACE)
        seen_mp_files: set[Path] = set()
        for mp_cand in (pdir.parent / "marketplaces.json", Path.home() / ".omp/marketplaces.json"):
            rp = mp_cand.resolve(strict=False)
            if rp not in seen_mp_files:
                seen_mp_files.add(rp)
                add(mp_cand)
        c_root = pdir / "cache/plugins"
        j_caches = sorted(x.name for x in c_root.iterdir() if x.name.startswith(f"{MARKETPLACE}___")) if c_root.is_dir() else None
        extra["pre_jstack_caches"] = j_caches
        for cn in j_caches or []:
            add(c_root / cn)
    elif harness == "codex":
        ch = codex_home_dir()
        add(ch / "config.toml")
        add(ch / "mp.json")
        add(ch / "installed.json")
        p_root = ch / "plugins"
        extra["codex_plugins_dir"] = str(p_root)
        p_files = sorted(x.name for x in p_root.iterdir() if x.is_file() or x.is_symlink()) if p_root.is_dir() else None
        extra["pre_plugin_files"] = p_files
        for fn in p_files or []:
            add(p_root / fn)
        add(ch / "plugins/cache" / MARKETPLACE)
        add(ch / "plugins/.jstack-marketplace")
        add(ch / "plugins/.jstack-receipts")

    return {"harness": harness, "items": items, "extra": extra}


def _restore_harness_from_tx(h_meta: dict[str, Any], h_slot: Path) -> None:
    harness = h_meta["harness"]
    extra = h_meta.get("extra") or {}

    if harness in ("opencode", "pi") and extra.get("agents_dir"):
        ag_dir = Path(extra["agents_dir"])
        pre_ag = extra.get("pre_agents")
        if ag_dir.is_dir():
            allowed = set(pre_ag or [])
            for child in list(ag_dir.iterdir()):
                if child.suffix == ".md" and child.name not in allowed and (child.is_file() or child.is_symlink()):
                    child.unlink()

    if harness == "omp" and extra.get("omp_pdir"):
        pdir = Path(extra["omp_pdir"])
        c_root = pdir / "cache/plugins"
        if c_root.is_dir():
            allowed_c = set(extra.get("pre_jstack_caches") or [])
            for child in list(c_root.iterdir()):
                if child.name.startswith(f"{MARKETPLACE}___") and child.name not in allowed_c:
                    if child.is_symlink() or child.is_file():
                        child.unlink()
                    elif child.is_dir():
                        shutil.rmtree(child)
        if pdir.is_dir():
            allowed_f = set(extra.get("pre_top_files") or [])
            for child in list(pdir.iterdir()):
                if (child.is_file() or child.is_symlink()) and child.name not in allowed_f:
                    child.unlink()

    if harness == "codex" and extra.get("codex_plugins_dir"):
        p_root = Path(extra["codex_plugins_dir"])
        if p_root.is_dir():
            allowed_pf = set(extra.get("pre_plugin_files") or [])
            for child in list(p_root.iterdir()):
                if (child.is_file() or child.is_symlink()) and child.name not in allowed_pf:
                    child.unlink()

    for item in reversed(h_meta["items"]):
        _restore_backup_item(item, h_slot / item["slot"])

    if harness in ("opencode", "pi") and extra.get("agents_dir") and extra.get("pre_agents") is None:
        remove_if_empty(Path(extra["agents_dir"]))
    if harness == "omp" and extra.get("omp_pdir"):
        pdir = Path(extra["omp_pdir"])
        remove_if_empty(pdir / "node_modules")
        remove_if_empty(pdir / "cache/marketplaces")
        if extra.get("pre_jstack_caches") is None:
            remove_if_empty(pdir / "cache/plugins")
        remove_if_empty(pdir / "cache")
        if extra.get("pre_top_files") is None:
            remove_if_empty(pdir)
    if harness == "codex" and extra.get("codex_plugins_dir") and extra.get("pre_plugin_files") is None:
        p_root = Path(extra["codex_plugins_dir"])
        remove_if_empty(p_root / "cache")
        remove_if_empty(p_root)


def prepare_update_transaction(tx_dir: Path) -> list[str]:
    user_cfg = load_or_init_user_config(create_if_missing=False)
    harnesses_map = user_cfg.get("harnesses") or {}
    harnesses = list(harnesses_map.keys())
    had_dist = (ROOT / "dist").exists()
    if harnesses:
        try:
            repo_cfg = load_jstack_json(ROOT)
            if not is_dist_fresh_and_intact(ROOT):
                build_dist(ROOT)
        except CoreError as exc:
            raise InstallError(str(exc)) from exc
        for h in harnesses:
            preflight_harness_for_update(h, repo_cfg, user_cfg)

    tx_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {"harnesses": harnesses, "had_dist": had_dist, "snapshots": {}}
    for h in harnesses:
        manifest["snapshots"][h] = _snapshot_harness_for_tx(h, user_cfg, tx_dir / h)
    write_receipt(tx_dir / "manifest.json", {"files": {}, **manifest})
    return harnesses


def restore_update_transaction(tx_dir: Path, *, old_ref: str = "", touched: list[str] | None = None) -> int:
    m_data = read_json(tx_dir / "manifest.json")
    if not isinstance(m_data, dict) or not isinstance(m_data.get("harnesses"), list):
        return 0
    if m_data.get("had_dist") is False:
        if (ROOT / "dist").is_dir() and not (ROOT / "dist").is_symlink():
            shutil.rmtree(ROOT / "dist", ignore_errors=True)
    elif (ROOT / "dist").is_dir() and not is_dist_fresh_and_intact(ROOT):
        try:
            build_dist(ROOT)
        except (CoreError, OSError):
            pass
    all_h: list[str] = list(m_data["harnesses"])
    if not all_h:
        return 0
    prog = read_json(tx_dir / "progress.json") if (tx_dir / "progress.json").is_file() else None
    if touched is not None:
        to_restore = [h for h in all_h if h in set(touched)]
    elif isinstance(prog, dict) and isinstance(prog.get("touched"), list):
        to_restore = [h for h in all_h if h in set(prog["touched"])]
    else:
        to_restore = list(all_h)
    untouched = [h for h in all_h if h not in set(to_restore)]

    rolled_ok: list[str] = []
    rolled_fail: list[str] = []
    snaps = m_data.get("snapshots") or {}
    for h in reversed(to_restore):
        if h not in snaps:
            continue
        try:
            _restore_harness_from_tx(snaps[h], tx_dir / h)
            rolled_ok.append(h)
        except OSError as exc:
            rolled_fail.append(f"{h} ({exc})")
    rolled_ok.reverse()
    rolled_fail.reverse()

    parts: list[str] = []
    if rolled_ok:
        parts.append(f"已回滚宿主：{', '.join(rolled_ok)}")
    if untouched:
        parts.append(f"未变更宿主：{', '.join(untouched)}")
    if rolled_fail:
        parts.append(f"回滚失败宿主：{', '.join(rolled_fail)}")
    if old_ref:
        parts.append(f"恢复命令：./jstack update {old_ref}")
    if parts:
        print(f"jstack: 更新中止（{'；'.join(parts)}）", file=sys.stderr)
    return 1 if rolled_fail else 0


# ---- Dispatch & CLI ----
def sync_harness(harness: str, repo_cfg: dict[str, Any], user_cfg: dict[str, Any], dest_override: str | None = None) -> bool:
    h_cfg = (user_cfg.get("harnesses") or {}).get(harness)
    if not isinstance(h_cfg, dict):
        raise InstallError(f"config.json 中 harnesses.{harness} 必须是 JSON 对象")
    role_models = compute_role_models(repo_cfg, h_cfg)
    matt_cfg = user_cfg.get("matt") or {"tracker": "github", "domain_docs": "single"}
    self_merge = list(user_cfg.get("self_merge") or [])

    if harness == "cursor":
        return cursor_sync(repo_cfg, role_models, matt_cfg, self_merge)
    if harness == "pi":
        return pi_sync(repo_cfg, role_models, matt_cfg, self_merge)
    if harness == "claude-code":
        return claude_sync(repo_cfg, role_models, matt_cfg, self_merge)
    if harness == "omp":
        return omp_sync(repo_cfg, role_models, matt_cfg, self_merge)
    if harness == "codex":
        return codex_sync(repo_cfg, role_models, matt_cfg, self_merge)
    if harness == "opencode":
        return opencode_sync(repo_cfg, role_models, matt_cfg, self_merge)
    if harness == "generic":
        ddir = resolve_generic_dest(dest_override, user_cfg)
        return generic_sync(ddir, repo_cfg, role_models, matt_cfg, self_merge)
    raise InstallError(f"不支持的宿主：{harness}")


def parse_args(argv: list[str]) -> tuple[str, str | None, str | None]:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        raise SystemExit(0)
    action = argv[0]
    if action not in ("install", "update", "uninstall"):
        raise InstallError(f"未知操作：{action}\n{USAGE}", code=2)

    rest = argv[1:]
    if any(a in ("-h", "--help") for a in rest):
        print(USAGE, end="")
        raise SystemExit(0)

    harness: str | None = None
    dest: str | None = None
    i = 0
    while i < len(rest):
        tok = rest[i]
        flag = tok.split("=", 1)[0]
        if flag in REMOVED_FLAGS:
            raise InstallError(f"v6 已移除参数 {flag}。\n{USAGE}", code=2)
        if tok == "--harness":
            if i + 1 >= len(rest):
                raise InstallError("--harness 后必须指定宿主名称", code=2)
            harness = rest[i + 1]
            i += 2
        elif tok.startswith("--harness="):
            harness = tok.split("=", 1)[1]
            i += 1
        elif tok == "--dest":
            if i + 1 >= len(rest):
                raise InstallError("--dest 后必须指定目标目录", code=2)
            dest = rest[i + 1]
            i += 2
        elif tok.startswith("--dest="):
            dest = tok.split("=", 1)[1]
            i += 1
        else:
            raise InstallError(f"未知参数：{tok}\n{USAGE}", code=2)

    if action == "update":
        if harness is not None or dest is not None:
            raise InstallError(f"update 不接受 --harness 或 --dest，直接按 config.json 更新列出的宿主。\n{USAGE}", code=2)
        return action, None, None

    if not harness:
        raise InstallError(f"{action} 需要显式指定 --harness\n{USAGE}", code=2)
    if harness not in SUPPORTED_HARNESSES:
        raise InstallError(f"不支持的宿主：{harness}（可选：{', '.join(SUPPORTED_HARNESSES)}）", code=1)
    if dest is not None:
        if harness != "generic":
            raise InstallError(f"--dest 仅用于 --harness generic（当前宿主为 {harness}）", code=2)
        if not dest.strip():
            raise InstallError("--dest 目录路径不能为空", code=2)
    return action, harness, dest


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else argv
    try:
        if raw_argv[:1] == ["--prepare-update"]:
            if len(raw_argv) != 2:
                raise InstallError("用法：personal-install.py --prepare-update <tx_dir>", code=2)
            prepare_update_transaction(Path(raw_argv[1]))
            return 0
        if raw_argv[:1] == ["--restore-update"]:
            if len(raw_argv) not in (2, 4) or (len(raw_argv) == 4 and raw_argv[2] != "--old-ref"):
                raise InstallError("用法：personal-install.py --restore-update <tx_dir> [--old-ref <ref>]", code=2)
            ref = raw_argv[3] if len(raw_argv) == 4 else ""
            return restore_update_transaction(Path(raw_argv[1]), old_ref=ref)

        action, harness, dest = parse_args(raw_argv)
        if action == "install":
            assert harness is not None
            # Pre-validate CLI / version requirements BEFORE touching config.json or disk!
            if harness == "opencode":
                verify_opencode_v2()
            elif harness == "pi" and not shutil.which("pi"):
                raise InstallError("需要 Pi CLI（pi）")
            elif harness == "claude-code" and not shutil.which("claude"):
                raise InstallError("需要 Claude Code CLI（claude）")
            elif harness == "omp" and not shutil.which("omp"):
                raise InstallError("需要 OMP CLI（omp）")
            elif harness == "codex" and not shutil.which("codex"):
                raise InstallError("需要 Codex CLI（codex）")

            user_cfg = load_or_init_user_config(create_if_missing=False)
            resolved_dest: Path | None = None
            if harness == "generic":
                resolved_dest = resolve_generic_dest(dest, user_cfg)

            harnesses_map = user_cfg.setdefault("harnesses", {})
            entry = harnesses_map.get(harness)
            if entry is None:
                entry = {}
                harnesses_map[harness] = entry
            elif not isinstance(entry, dict):
                raise InstallError(f"config.json 中 harnesses.{harness} 必须是对象")
            if harness == "generic" and resolved_dest is not None:
                entry["dest"] = str(resolved_dest)

            repo_cfg = ensure_dist_ready()
            fresh = sync_harness(harness, repo_cfg, user_cfg, dest_override=dest)
            save_user_config(user_cfg)
            if fresh:
                print(INSTALL_HINT)
            return 0

        if action == "update":
            user_cfg = load_or_init_user_config(create_if_missing=False)
            harnesses_map = user_cfg.get("harnesses") or {}
            if not harnesses_map:
                print("- config.json 中尚未登记任何宿主；先运行 ./jstack install --harness <名>")
                return 0
            ext_tx_raw = os.environ.get("JSTACK_UPDATE_TX_DIR") or ""
            ext_tx_dir = Path(ext_tx_raw) if ext_tx_raw else None
            if ext_tx_dir is not None:
                repo_cfg = ensure_dist_ready()
                harnesses = list(harnesses_map.keys())
                for h in harnesses:
                    preflight_harness_for_update(h, repo_cfg, user_cfg)
                touched: list[str] = []
                for h in harnesses:
                    touched.append(h)
                    write_receipt(ext_tx_dir / "progress.json", {"files": {}, "touched": touched})
                    sync_harness(h, repo_cfg, user_cfg)
                return 0

            with tempfile.TemporaryDirectory(prefix="jstack-upd-tx-") as td_tx:
                tx_path = Path(td_tx)
                harnesses = prepare_update_transaction(tx_path)
                repo_cfg = ensure_dist_ready()
                touched_local: list[str] = []
                try:
                    for h in harnesses:
                        touched_local.append(h)
                        sync_harness(h, repo_cfg, user_cfg)
                except BaseException:
                    restore_update_transaction(tx_path, touched=touched_local)
                    raise
            return 0

        # uninstall
        assert harness is not None
        user_cfg = load_or_init_user_config(create_if_missing=False) if user_config_path().exists() else None
        ddir_resolved: Path | None = None
        if harness == "cursor":
            cursor_uninstall()
        elif harness == "pi":
            pi_uninstall()
        elif harness == "claude-code":
            claude_uninstall()
        elif harness == "omp":
            omp_uninstall()
        elif harness == "codex":
            codex_uninstall()
        elif harness == "opencode":
            opencode_uninstall()
        elif harness == "generic":
            ddir_resolved = resolve_generic_dest(dest, user_cfg)
            generic_uninstall(ddir_resolved)

        should_unregister = True
        if harness == "generic" and ddir_resolved is not None:
            reg_raw = (((user_cfg or {}).get("harnesses") or {}).get("generic") or {}).get("dest")
            if isinstance(reg_raw, str) and reg_raw.strip():
                reg_path = Path(reg_raw).expanduser().resolve(strict=False)
                should_unregister = (ddir_resolved == reg_path)
            elif dest is not None:
                should_unregister = False

        if should_unregister and user_cfg is not None and harness in (user_cfg.get("harnesses") or {}):
            del user_cfg["harnesses"][harness]
            save_user_config(user_cfg)
        return 0
    except InstallError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return exc.code
    except BrokenPipeError:
        return 141
    except OSError as exc:
        print(f"jstack: 文件系统操作失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
