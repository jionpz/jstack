#!/usr/bin/env python3
"""JStack v5 pure personal plugin installer and uninstaller."""
from __future__ import annotations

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

ROOT = Path(__file__).resolve().parent.parent
MARKETPLACE = "jstack"
ALL_PLUGINS = ("flow", "spec", "pstack")
SUPPORTED_HARNESSES = ("claude-code", "pi", "omp", "cursor", "codex")
PI_AGENTS = ("poteto-agent", "comment-sicko")
IGNORED_NAMES = {".DS_Store"}
IGNORED_DIRS = {"node_modules", "__pycache__"}
REMOVED_FLAGS = {
    "--scope", "--all", "--repo", "--local-only", "--entry-mode",
    "--vendor-mode", "--harnesses", "--dry-run",
    "--with-pi-recommended", "--no-pi-recommended",
}

USAGE = """用法：
  jstack install --harness <claude-code|pi|omp|cursor|codex> [--plugins flow[,spec,pstack]]
  jstack uninstall --harness <claude-code|pi|omp|cursor|codex> --plugins <flow[,spec,pstack]>

说明：
  - install 省略 --plugins 时默认仅安装 flow。
  - uninstall 必须显式指定 --plugins，且只移除可证明由 JStack 独占管理且未被用户改动的内容。
  - 不改动业务仓库、模型配置、权限设置、用户全局指令或其他宿主。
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


def remove_if_empty(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            path.rmdir()
    except OSError:
        pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def scan_tree_files(dir_path: Path, *, ignore_node_modules: bool = True) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for dp, dirs, files in os.walk(dir_path, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and (not ignore_node_modules or d != "node_modules"))
        cur = Path(dp)
        orig_dirs = list(dirs)
        for d in orig_dirs:
            p = cur / d
            if p.is_symlink():
                dirs.remove(d)
                rel = p.relative_to(dir_path).as_posix()
                result[rel] = {"kind": "symlink", "target": os.readlink(p)}
        visible_files = [name for name in sorted(files) if name not in IGNORED_NAMES and not name.endswith(".pyc")]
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


def verify_dir_matches(dir_path: Path, expected: dict[str, dict[str, Any]], *, ignore_node_modules: bool = True) -> list[str]:
    if dir_path.is_symlink():
        return [f"目标路径是符号链接：{dir_path}"]
    if not dir_path.is_dir():
        return [f"目标路径不是普通目录：{dir_path}"]
    return diff_trees(scan_tree_files(dir_path, ignore_node_modules=ignore_node_modules), expected)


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


def source_dir_for(harness: str, plugin: str) -> Path:
    name = "pstack-cursor" if harness == "cursor" and plugin == "pstack" else plugin
    return ROOT / "plugins" / name


def manifest_for(plugin_dir: Path, *, prefer_cursor: bool = False) -> tuple[Path, dict[str, Any]]:
    rels = (".cursor-plugin/plugin.json", ".claude-plugin/plugin.json") if prefer_cursor else (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json")
    for rel in rels:
        p = plugin_dir / rel
        data = read_json(p)
        if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
            return p, data
    raise InstallError(f"缺少有效的插件清单：{plugin_dir}")


def ensure_built_sources(harness: str, plugins: list[str]) -> None:
    missing = []
    for p in plugins:
        sdir = source_dir_for(harness, p)
        rel = ".cursor-plugin/plugin.json" if harness == "cursor" else ".claude-plugin/plugin.json"
        if not (sdir / rel).is_file():
            missing.append(p)
    if missing:
        proc = subprocess.run([str(ROOT / "jstack"), "build"], cwd=ROOT, text=True, capture_output=True, check=False)
        if proc.returncode != 0:
            raise InstallError(f"构建缺失插件失败（{', '.join(missing)}）：{proc.stderr.strip() or proc.stdout.strip()}")
    for p in plugins:
        sdir = source_dir_for(harness, p)
        rel = ".cursor-plugin/plugin.json" if harness == "cursor" else ".claude-plugin/plugin.json"
        if not (sdir / rel).is_file():
            raise InstallError(f"构建后仍缺少 {sdir / rel}")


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


def load_receipt(path: Path) -> dict[str, Any] | None:
    data = read_json(path)
    return data if isinstance(data, dict) and isinstance(data.get("files"), dict) else None


def check_target_ownership(target: Path, receipt: dict[str, Any] | None, fallback_src: Path | None, label: str, *, ignore_node_modules: bool = True) -> tuple[bool, list[str]]:
    if target.parent.is_symlink():
        return False, [f"{label} 的父目录是符号链接，拒绝写入或删除：{target.parent}"]
    if target.is_symlink():
        return False, [f"{label} 是符号链接，拒绝覆盖或删除：{target}"]
    if not target.exists():
        return True, []
    if not target.is_dir():
        return False, [f"{label} 不是普通目录：{target}"]
    if receipt is not None:
        diffs = verify_dir_matches(target, receipt["files"], ignore_node_modules=ignore_node_modules)
        return len(diffs) == 0, [f"{label}：{d}" for d in diffs]
    if fallback_src is not None and fallback_src.is_dir():
        diffs = diff_trees(scan_tree_files(target, ignore_node_modules=ignore_node_modules), scan_tree_files(fallback_src, ignore_node_modules=ignore_node_modules))
        if not diffs:
            return True, []
    return False, [f"{label} 已存在且无法证明由 JStack 独占管理（无匹配回执且与当前构建树不同）：{target}"]


def cursor_plugins_dir() -> Path:
    if env_dir := os.environ.get("CURSOR_PLUGINS_DIR"):
        return Path(env_dir)
    cursor_home = Path(os.environ.get("CURSOR_HOME") or Path.home() / ".cursor")
    return cursor_home / "plugins"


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


def render_pi_agent(src: Path, name: str) -> bytes:
    raw = src.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)
    fm_count = 0
    out: list[str] = []
    marker = f"\n<!-- generated by jstack install; source: plugins/pstack/agents/{name}.md -->\n"
    for line in lines:
        if line.strip() == "---":
            fm_count += 1
            out.append(line)
            if fm_count == 2:
                out.append(marker)
            continue
        if fm_count == 1 and name == "poteto-agent" and line.rstrip("\r\n") == "background: true":
            ending = line[len(line.rstrip("\r\n")):]
            out.append(f"run_in_background: true{ending}")
            continue
        out.append(line)
    text = "".join(out)
    if name == "poteto-agent" and not re.search(r"^run_in_background:\s*true$", text, re.M):
        raise InstallError("poteto-agent 的 background 字段未能转为 run_in_background，请检查上游 frontmatter")
    return text.encode("utf-8")


def pi_expected_package_json(plugin: str, version: str) -> bytes:
    obj = {
        "name": f"jstack-{plugin}",
        "version": version,
        "license": "MIT",
        "pi": {"skills": ["./skills"]},
    }
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def pi_settings_packages(agent_dir: Path) -> tuple[bool, list[str]]:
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


# ---- Cursor ----
def cursor_install(plugins: list[str]) -> None:
    pdir = cursor_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    plans = []
    for p in plugins:
        sdir = source_dir_for("cursor", p)
        _, mf = manifest_for(sdir, prefer_cursor=True)
        ver = mf["version"]
        target = pdir / "local" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        ignore_nm = (p == "pstack")
        ok, errs = check_target_ownership(target, receipt, sdir, f"Cursor {p}", ignore_node_modules=ignore_nm)
        if not ok:
            raise InstallError("；".join(errs))
        plans.append((p, sdir, ver, target, rpath, receipt, ignore_nm))

    for p, sdir, ver, target, rpath, receipt, ignore_nm in plans:
        src_files = scan_tree_files(sdir, ignore_node_modules=ignore_nm)
        if target.is_dir() and not diff_trees(scan_tree_files(target, ignore_node_modules=ignore_nm), src_files):
            if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                write_receipt(rpath, {"harness": "cursor", "plugin": p, "version": ver, "install_path": str(target), "files": src_files})
            print(f"✓ Cursor {p} 已是当前版本 {ver}（无变化）")
            continue
        replace_dir_atomic(sdir, target)
        write_receipt(rpath, {"harness": "cursor", "plugin": p, "version": ver, "install_path": str(target), "files": src_files})
        action = "已更新" if receipt is not None else "已安装"
        print(f"✓ Cursor {p} {action}至 {target}（{ver}）")


def cursor_uninstall(plugins: list[str]) -> None:
    pdir = cursor_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    plans = []
    for p in plugins:
        target = pdir / "local" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        sdir = source_dir_for("cursor", p) if (source_dir_for("cursor", p)).is_dir() else None
        if not target.exists() and not target.is_symlink():
            plans.append((p, target, rpath, False))
            continue
        ok, errs = check_target_ownership(target, receipt, sdir, f"Cursor {p}", ignore_node_modules=(p == "pstack"))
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
    remove_if_empty(receipts_dir)


# ---- Pi ----
def pi_check_agent_ownership(agent_dir: Path, receipt: dict[str, Any] | None) -> None:
    recorded = (receipt or {}).get("agent_files") or {}
    for name in PI_AGENTS:
        ap = agent_dir / "agents" / f"{name}.md"
        if not ap.exists() and not ap.is_symlink():
            continue
        if ap.is_symlink() or not ap.is_file():
            raise InstallError(f"Pi agent 不是普通文件，拒绝覆盖或删除：{ap}")
        actual_sha = sha256_bytes(ap.read_bytes())
        expected_sha = recorded.get(name)
        if expected_sha and actual_sha != expected_sha:
            raise InstallError(f"Pi agent 已被用户修改，停止操作：{ap}")
        if not expected_sha:
            text = ap.read_text(encoding="utf-8", errors="ignore")
            if "generated by jstack install" not in text:
                raise InstallError(f"Pi agent 已存在且不是 JStack 生成的，停止操作：{ap}")


def pi_install(plugins: list[str]) -> None:
    if not shutil.which("pi"):
        raise InstallError("需要 Pi CLI（pi）")
    agent_dir = pi_agent_dir()
    receipts_dir = agent_dir / "jstack/.receipts"
    # Pre-validate settings.json & ownership for every requested plugin before mutating.
    pi_settings_packages(agent_dir)
    plans = []
    for p in plugins:
        sdir = source_dir_for("pi", p)
        _, mf = manifest_for(sdir)
        ver = mf["version"]
        pkg_dir = agent_dir / "jstack" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        pkg_bytes = pi_expected_package_json(p, ver)
        ok, errs = check_target_ownership(pkg_dir, receipt, None, f"Pi {p}")
        if not ok:
            raise InstallError("；".join(errs))
        if p == "pstack":
            pi_check_agent_ownership(agent_dir, receipt)
        expected_files = scan_tree_files(sdir)
        expected_files["package.json"] = {"kind": "file", "sha256": sha256_bytes(pkg_bytes), "executable": False}
        agent_payloads: dict[str, bytes] = {}
        if p == "pstack":
            for name in PI_AGENTS:
                src_a = sdir / "agents" / f"{name}.md"
                if not src_a.is_file():
                    raise InstallError(f"缺少 {src_a}，先运行 ./jstack build")
                agent_payloads[name] = render_pi_agent(src_a, name)
        plans.append((p, sdir, ver, pkg_dir, pkg_bytes, rpath, receipt, expected_files, agent_payloads))

    env_extra = {"PI_CODING_AGENT_DIR": str(agent_dir)}
    settings_path = agent_dir / "settings.json"
    for p, sdir, ver, pkg_dir, pkg_bytes, rpath, receipt, expected_files, agent_payloads in plans:
        agents_ok = all(
            (agent_dir / "agents" / f"{n}.md").is_file() and not (agent_dir / "agents" / f"{n}.md").is_symlink()
            and sha256_bytes((agent_dir / "agents" / f"{n}.md").read_bytes()) == sha256_bytes(b)
            for n, b in agent_payloads.items()
        )
        registered = pi_settings_has_pkg(agent_dir, pkg_dir)
        tree_ok = pkg_dir.is_dir() and not diff_trees(scan_tree_files(pkg_dir), expected_files)
        if tree_ok and agents_ok and registered and receipt is not None and receipt.get("version") == ver:
            print(f"✓ Pi {p} 已是当前版本 {ver}（无变化）")
            continue

        orig_mode = stat.S_IMODE(settings_path.stat().st_mode) if settings_path.is_file() and not settings_path.is_symlink() else None
        if not tree_ok:
            replace_dir_atomic(sdir, pkg_dir, extra_files={"package.json": pkg_bytes})
        agent_hashes: dict[str, str] = {}
        for name, payload in agent_payloads.items():
            ap = agent_dir / "agents" / f"{name}.md"
            if not (ap.is_file() and not ap.is_symlink() and ap.read_bytes() == payload):
                atomic_write_bytes(ap, payload, mode=0o644)
            agent_hashes[name] = sha256_bytes(payload)
        if not registered:
            run_cli(["pi", "install", str(pkg_dir), "--no-approve"], env_extra=env_extra)
            if orig_mode is not None and settings_path.is_file() and not settings_path.is_symlink():
                settings_path.chmod(orig_mode)
        write_receipt(rpath, {
            "harness": "pi",
            "plugin": p,
            "version": ver,
            "install_path": str(pkg_dir),
            "files": expected_files,
            "agent_files": agent_hashes,
        })
        action = "已更新" if receipt is not None else "已安装"
        print(f"✓ Pi {p} {action}至 {pkg_dir}（{ver}）")


def pi_uninstall(plugins: list[str]) -> None:
    agent_dir = pi_agent_dir()
    receipts_dir = agent_dir / "jstack/.receipts"
    pi_settings_packages(agent_dir)
    plans = []
    any_registered = False
    for p in plugins:
        pkg_dir = agent_dir / "jstack" / p
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        registered = pi_settings_has_pkg(agent_dir, pkg_dir)
        any_registered = any_registered or registered
        if pkg_dir.exists() or pkg_dir.is_symlink():
            if receipt is None:
                raise InstallError(f"Pi {p} 缺少 JStack 归属回执，无法确认是否包含用户改动，停止卸载：{pkg_dir}")
            ok, errs = check_target_ownership(pkg_dir, receipt, None, f"Pi {p}")
            if not ok:
                raise InstallError("；".join(errs))
        if p == "pstack":
            pi_check_agent_ownership(agent_dir, receipt)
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
        if p == "pstack":
            for name in PI_AGENTS:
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


def read_json_text(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def claude_is_disabled(cfg_dir: Path, plugin_id: str) -> bool:
    settings = read_json(cfg_dir / "settings.json")
    if isinstance(settings, dict) and isinstance(settings.get("enabledPlugins"), dict):
        return settings["enabledPlugins"].get(plugin_id) is False
    return False


def claude_install(plugins: list[str]) -> None:
    if not shutil.which("claude"):
        raise InstallError("需要 Claude Code CLI（claude）")
    cfg_dir = claude_config_dir()
    env_extra = {"CLAUDE_CONFIG_DIR": str(cfg_dir)}
    receipts_dir = cfg_dir / "plugins/.jstack-receipts"
    all_entries = claude_all_entries(cfg_dir, env_extra)
    entries = [e for e in all_entries if e["scope"] == "user"]
    by_id = {e["id"]: e for e in entries}

    # Check conflicts & ownership across all requested plugins before mutating.
    plans = []
    for p in plugins:
        pid = f"{p}@{MARKETPLACE}"
        conflicts = [
            e["id"] for e in entries
            if e["id"] != pid and (
                e["id"].startswith(f"{p}@")
                or (p == "spec" and e["id"].startswith("mattpocock-skills@"))
            )
        ]
        if conflicts:
            raise InstallError(f"Claude Code 用户级已安装冲突插件 {', '.join(conflicts)}，请先卸载后再安装 {pid}")
        sdir = source_dir_for("claude-code", p)
        _, mf = manifest_for(sdir)
        ver = mf["version"]
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        if existing and existing.get("installPath"):
            ep = Path(existing["installPath"])
            if ep.exists() or ep.is_symlink():
                ok, errs = check_target_ownership(ep, receipt, sdir, f"Claude Code {p}")
                if not ok:
                    raise InstallError("；".join(errs))
        plans.append((p, pid, sdir, ver, rpath, receipt, existing))

    need_marketplace = False
    for p, pid, sdir, ver, rpath, receipt, existing in plans:
        if existing and existing.get("version") == ver:
            ep = Path(existing["installPath"]) if existing.get("installPath") else None
            if ep and ep.is_dir() and not diff_trees(scan_tree_files(ep), scan_tree_files(sdir)):
                continue
        need_marketplace = True

    if need_marketplace:
        cfg_dir.mkdir(parents=True, exist_ok=True)
        mp_proc = run_cli(["claude", "plugin", "marketplace", "list", "--json"], env_extra=env_extra, check_ok=True)
        mps = read_json_text(mp_proc.stdout)
        if not isinstance(mps, list):
            raise InstallError("Claude Code marketplace list --json 返回无效 JSON")
        existing_mp = next((m for m in mps if isinstance(m, dict) and m.get("name") == MARKETPLACE), None)
        if existing_mp is not None:
            raw_loc = str(existing_mp.get("path") or existing_mp.get("installLocation") or "")
            same_source = bool(raw_loc and Path(raw_loc).resolve(strict=False) == ROOT.resolve(strict=False))
            if same_source:
                run_cli(["claude", "plugin", "marketplace", "update", MARKETPLACE], env_extra=env_extra)
            else:
                requested_ids = {f"{p}@{MARKETPLACE}" for p in plugins}
                unlisted = sorted({
                    f"{e['id']} ({e['scope']})"
                    for e in all_entries
                    if e["id"].endswith(f"@{MARKETPLACE}") and (e["scope"] != "user" or e["id"] not in requested_ids)
                })
                if unlisted:
                    raise InstallError(
                        f"marketplace {MARKETPLACE} 当前指向 {raw_loc or '其他来源'}；"
                        f"切换到 {ROOT} 会连带移除未列出的插件（{', '.join(unlisted)}）。请显式传入全部已装插件或先在原目录升级。"
                    )
                run_cli(["claude", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra)
                run_cli(["claude", "plugin", "marketplace", "add", str(ROOT), "--scope", "user"], env_extra=env_extra)
                existing_ids_after = {e["id"] for e in claude_user_entries(cfg_dir, env_extra)}
                plans = [(p, pid, sdir, ver, rpath, receipt, (ex if pid in existing_ids_after else None)) for p, pid, sdir, ver, rpath, receipt, ex in plans]
        else:
            run_cli(["claude", "plugin", "marketplace", "add", str(ROOT), "--scope", "user"], env_extra=env_extra)

    for p, pid, sdir, ver, rpath, receipt, existing in plans:
        src_files = scan_tree_files(sdir)
        disabled = claude_is_disabled(cfg_dir, pid)
        if existing and existing.get("version") == ver and not disabled:
            ep = Path(existing["installPath"]) if existing.get("installPath") else None
            if ep and ep.is_dir() and not diff_trees(scan_tree_files(ep), src_files):
                if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                    write_receipt(rpath, {"harness": "claude-code", "plugin": p, "version": ver, "install_path": str(ep), "files": src_files})
                print(f"✓ Claude Code {p} 已是当前版本 {ver}（无变化）")
                continue

        if existing:
            if existing.get("version") == ver and disabled:
                run_cli(["claude", "plugin", "enable", pid, "--scope", "user"], env_extra=env_extra)
            else:
                run_cli(["claude", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
                run_cli(["claude", "plugin", "install", pid, "--scope", "user"], env_extra=env_extra)
        else:
            run_cli(["claude", "plugin", "install", pid, "--scope", "user"], env_extra=env_extra)

        after = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}.get(pid)
        if not after or after.get("version") != ver:
            actual_v = after.get("version") if after else "缺失"
            raise InstallError(f"Claude Code {pid} 安装后版本为 {actual_v}，预期 {ver}")
        ip = Path(after["installPath"]) if after.get("installPath") else sdir
        files = scan_tree_files(ip) if ip.is_dir() else src_files
        write_receipt(rpath, {"harness": "claude-code", "plugin": p, "version": ver, "install_path": str(ip), "files": files})
        action = "已更新" if existing else "已安装"
        print(f"✓ Claude Code {p} {action}（{ver}）")


def claude_uninstall(plugins: list[str]) -> None:
    if not shutil.which("claude"):
        raise InstallError("需要 Claude Code CLI（claude）")
    cfg_dir = claude_config_dir()
    env_extra = {"CLAUDE_CONFIG_DIR": str(cfg_dir)}
    receipts_dir = cfg_dir / "plugins/.jstack-receipts"
    by_id = {e["id"]: e for e in claude_user_entries(cfg_dir, env_extra)}

    plans = []
    for p in plugins:
        pid = f"{p}@{MARKETPLACE}"
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        if existing and existing.get("installPath"):
            ep = Path(existing["installPath"])
            sdir = source_dir_for("claude-code", p) if source_dir_for("claude-code", p).is_dir() else None
            if ep.exists() or ep.is_symlink():
                ok, errs = check_target_ownership(ep, receipt, sdir, f"Claude Code {p}")
                if not ok:
                    raise InstallError("；".join(errs))
        plans.append((p, pid, rpath, existing))

    for p, pid, rpath, existing in plans:
        if existing:
            run_cli(["claude", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
            print(f"✓ 已卸载 Claude Code {p}")
        else:
            print(f"- Claude Code 未安装 {p}，无需卸载")
        if rpath.exists():
            rpath.unlink()
    remove_if_empty(receipts_dir)


# ---- OMP ----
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


def omp_install(plugins: list[str]) -> None:
    if not shutil.which("omp"):
        raise InstallError("需要 OMP CLI（omp）")
    pdir = omp_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    env_extra = {"OMP_PLUGINS_DIR": str(pdir)}
    by_id = omp_user_entries(env_extra)

    plans = []
    for p in plugins:
        pid = f"{p}@{MARKETPLACE}"
        sdir = source_dir_for("omp", p)
        _, mf = manifest_for(sdir)
        ver = mf["version"]
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        if existing and existing.get("installPath"):
            ep = Path(existing["installPath"])
            if ep.exists() or ep.is_symlink():
                ok, errs = check_target_ownership(ep, receipt, sdir, f"OMP {p}")
                if not ok:
                    raise InstallError("；".join(errs))
        plans.append((p, pid, sdir, ver, rpath, receipt, existing))

    need_mp = any(
        not (existing and existing.get("version") == ver and existing.get("installPath") and Path(existing["installPath"]).is_dir() and not diff_trees(scan_tree_files(Path(existing["installPath"])), scan_tree_files(sdir)))
        for _, _, sdir, ver, _, _, existing in plans
    )
    if need_mp:
        mp_list = run_cli(["omp", "plugin", "marketplace", "list"], env_extra=env_extra, check_ok=False)
        mp_match = re.search(rf"^\s*{MARKETPLACE}\s+(.+?)\s*$", mp_list.stdout, re.M)
        if mp_match:
            if Path(mp_match.group(1)).resolve(strict=False) != ROOT.resolve(strict=False):
                run_cli(["omp", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra)
                run_cli(["omp", "plugin", "marketplace", "add", str(ROOT)], env_extra=env_extra)
                unlisted = sorted(pid for pid in by_id if pid.endswith(f"@{MARKETPLACE}") and pid not in {f"{p}@{MARKETPLACE}" for p in plugins})
                if unlisted:
                    print(f"! OMP marketplace {MARKETPLACE} 来源已切换至 {ROOT}（原有已装插件保持不变：{', '.join(unlisted)}）")
        else:
            run_cli(["omp", "plugin", "marketplace", "add", str(ROOT)], env_extra=env_extra)

    for p, pid, sdir, ver, rpath, receipt, existing in plans:
        src_files = scan_tree_files(sdir)
        if existing and existing.get("version") == ver and existing.get("installPath"):
            ep = Path(existing["installPath"])
            if ep.is_dir() and not diff_trees(scan_tree_files(ep), src_files):
                if receipt is None or receipt.get("version") != ver or receipt.get("files") != src_files:
                    write_receipt(rpath, {"harness": "omp", "plugin": p, "version": ver, "install_path": str(ep), "files": src_files})
                print(f"✓ OMP {p} 已是当前版本 {ver}（无变化）")
                continue

        if existing:
            run_cli(["omp", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
        run_cli(["omp", "plugin", "install", pid, "--scope", "user"], env_extra=env_extra)

        after = omp_user_entries(env_extra).get(pid)
        if not after or after.get("version") != ver:
            actual_v = after.get("version") if after else "缺失"
            raise InstallError(f"OMP {pid} 安装后版本为 {actual_v}，预期 {ver}")
        ip = Path(after["installPath"]) if after.get("installPath") else sdir
        files = scan_tree_files(ip) if ip.is_dir() else src_files
        write_receipt(rpath, {"harness": "omp", "plugin": p, "version": ver, "install_path": str(ip), "files": files})
        action = "已更新" if existing else "已安装"
        print(f"✓ OMP {p} {action}（{ver}）")


def omp_uninstall(plugins: list[str]) -> None:
    if not shutil.which("omp"):
        raise InstallError("需要 OMP CLI（omp）")
    pdir = omp_plugins_dir()
    receipts_dir = pdir / ".jstack-receipts"
    env_extra = {"OMP_PLUGINS_DIR": str(pdir)}
    by_id = omp_user_entries(env_extra)

    plans = []
    for p in plugins:
        pid = f"{p}@{MARKETPLACE}"
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = by_id.get(pid)
        if existing and existing.get("installPath"):
            ep = Path(existing["installPath"])
            sdir = source_dir_for("omp", p) if source_dir_for("omp", p).is_dir() else None
            if ep.exists() or ep.is_symlink():
                ok, errs = check_target_ownership(ep, receipt, sdir, f"OMP {p}")
                if not ok:
                    raise InstallError("；".join(errs))
        plans.append((p, pid, rpath, existing))

    for p, pid, rpath, existing in plans:
        if existing:
            run_cli(["omp", "plugin", "uninstall", pid, "--scope", "user"], env_extra=env_extra)
            print(f"✓ 已卸载 OMP {p}")
        else:
            print(f"- OMP 未安装 {p}，无需卸载")
        if rpath.exists():
            rpath.unlink()
    remove_if_empty(receipts_dir)


# ---- Codex ----
def codex_installed_entries(codex_home: Path, env_extra: dict[str, str]) -> dict[str, dict[str, Any]]:
    if not codex_home.is_dir():
        return {}
    proc = run_cli(["codex", "plugin", "list", "--marketplace", MARKETPLACE, "--json"], env_extra=env_extra, check_ok=True)
    data = read_json_text(proc.stdout)
    if not isinstance(data, dict) or not isinstance(data.get("installed"), list):
        raise InstallError("Codex plugin list --json 返回无效 JSON")
    out: dict[str, dict[str, Any]] = {}
    for it in data["installed"]:
        if isinstance(it, dict) and isinstance(it.get("pluginId"), str):
            out[it["pluginId"]] = it
    return out


def codex_cache_dirs(codex_home: Path, plugin: str) -> list[Path]:
    base = codex_home / "plugins/cache" / MARKETPLACE / plugin
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.is_dir() or p.is_symlink())


def codex_install(plugins: list[str]) -> None:
    if not shutil.which("codex"):
        raise InstallError("需要 Codex CLI（codex）")
    codex_home = codex_home_dir()
    codex_home.mkdir(parents=True, exist_ok=True)
    env_extra = {"CODEX_HOME": str(codex_home)}
    receipts_dir = codex_home / "plugins/.jstack-receipts"
    installed = codex_installed_entries(codex_home, env_extra)

    plans = []
    for p in plugins:
        pid = f"{p}@{MARKETPLACE}"
        sdir = source_dir_for("codex", p)
        _, mf = manifest_for(sdir)
        ver = mf["version"]
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = installed.get(pid)
        cdirs = codex_cache_dirs(codex_home, p)
        for cd in cdirs:
            ok, errs = check_target_ownership(cd, receipt, sdir, f"Codex {p}")
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, sdir, ver, rpath, receipt, existing, cdirs))

    need_mp = False
    for p, pid, sdir, ver, rpath, receipt, existing, cdirs in plans:
        src_files = scan_tree_files(sdir)
        active = bool(existing and existing.get("installed") is not False and existing.get("enabled") is not False)
        single_ok = (
            len(cdirs) == 1 and not cdirs[0].is_symlink()
            and (read_json(cdirs[0] / ".claude-plugin/plugin.json") or {}).get("version") == ver
            and not diff_trees(scan_tree_files(cdirs[0]), src_files)
        )
        if not (active and single_ok):
            need_mp = True

    if need_mp:
        mp_proc = run_cli(["codex", "plugin", "marketplace", "list", "--json"], env_extra=env_extra, check_ok=False)
        mp_data = read_json_text(mp_proc.stdout) if mp_proc.returncode == 0 else None
        mps = mp_data.get("marketplaces", []) if isinstance(mp_data, dict) else []
        existing_mp = next((m for m in (mps if isinstance(mps, list) else []) if isinstance(m, dict) and m.get("name") == MARKETPLACE), None)
        if existing_mp is not None:
            raw_loc = str(existing_mp.get("root") or ((existing_mp.get("marketplaceSource") or {}).get("source") if isinstance(existing_mp.get("marketplaceSource"), dict) else "") or "")
            if not raw_loc or Path(raw_loc).resolve(strict=False) != ROOT.resolve(strict=False):
                requested_ids = {f"{p}@{MARKETPLACE}" for p in plugins}
                unlisted = sorted(pid for pid in installed if pid.endswith(f"@{MARKETPLACE}") and pid not in requested_ids)
                if unlisted:
                    raise InstallError(
                        f"marketplace {MARKETPLACE} 当前指向 {raw_loc or '其他来源'}；"
                        f"切换到 {ROOT} 会连带移除未列出的插件（{', '.join(unlisted)}）。请显式传入全部已装插件或先在原目录升级。"
                    )
                run_cli(["codex", "plugin", "marketplace", "remove", MARKETPLACE], env_extra=env_extra)
                run_cli(["codex", "plugin", "marketplace", "add", str(ROOT), "--json"], env_extra=env_extra)
                installed_after = codex_installed_entries(codex_home, env_extra)
                plans = [(p, pid, sdir, ver, rpath, receipt, (ex if pid in installed_after else None), cdirs) for p, pid, sdir, ver, rpath, receipt, ex, cdirs in plans]
        else:
            run_cli(["codex", "plugin", "marketplace", "add", str(ROOT), "--json"], env_extra=env_extra)

    for p, pid, sdir, ver, rpath, receipt, existing, cdirs in plans:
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
            print(f"✓ Codex {p} 已是当前版本 {ver}（无变化）")
            continue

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
            raise InstallError(f"Codex {p} 缓存未发现构建版本 {ver}")
        files = scan_tree_files(matched[0])
        write_receipt(rpath, {"harness": "codex", "plugin": p, "version": ver, "install_path": str(matched[0]), "files": files})
        action = "已更新" if (existing or cdirs) else "已安装"
        print(f"✓ Codex {p} {action}（{ver}）")


def codex_uninstall(plugins: list[str]) -> None:
    codex_home = codex_home_dir()
    if not codex_home.is_dir():
        for p in plugins:
            print(f"- Codex 未安装 {p}，无需卸载")
        return
    if not shutil.which("codex"):
        raise InstallError("需要 Codex CLI（codex）")
    env_extra = {"CODEX_HOME": str(codex_home)}
    receipts_dir = codex_home / "plugins/.jstack-receipts"
    installed = codex_installed_entries(codex_home, env_extra)
    plans = []
    any_registered = False
    for p in plugins:
        pid = f"{p}@{MARKETPLACE}"
        rpath = receipts_dir / f"{p}.json"
        receipt = load_receipt(rpath)
        existing = installed.get(pid)
        any_registered = any_registered or bool(existing)
        cdirs = codex_cache_dirs(codex_home, p)
        sdir = source_dir_for("codex", p) if source_dir_for("codex", p).is_dir() else None
        for cd in cdirs:
            ok, errs = check_target_ownership(cd, receipt, sdir, f"Codex {p}")
            if not ok:
                raise InstallError("；".join(errs))
        plans.append((p, pid, rpath, existing, cdirs))

    if any_registered and not shutil.which("codex"):
        raise InstallError("需要 Codex CLI（codex）")

    for p, pid, rpath, existing, cdirs in plans:
        removed_any = False
        if existing:
            run_cli(["codex", "plugin", "remove", pid, "--json"], env_extra=env_extra)
            removed_any = True
        for cd in codex_cache_dirs(codex_home, p):
            if cd.is_dir() and not cd.is_symlink():
                shutil.rmtree(cd)
                removed_any = True
        remove_if_empty(codex_home / "plugins/cache" / MARKETPLACE / p)
        if rpath.exists():
            rpath.unlink()
        if removed_any or cdirs:
            print(f"✓ 已卸载 Codex {p}")
        else:
            print(f"- Codex 未安装 {p}，无需卸载")
    remove_if_empty(receipts_dir)


def parse_args(argv: list[str]) -> tuple[str, str, list[str]]:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        raise SystemExit(0)
    action = argv[0]
    if action not in ("install", "uninstall"):
        raise InstallError(f"未知操作：{action}\n{USAGE}", code=2)

    rest = argv[1:]
    if any(a in ("-h", "--help") for a in rest):
        print(USAGE, end="")
        raise SystemExit(0)

    harness: str | None = None
    plugins_raw: str | None = None
    i = 0
    while i < len(rest):
        tok = rest[i]
        flag = tok.split("=", 1)[0]
        if flag in REMOVED_FLAGS:
            raise InstallError(f"v5 已移除参数 {flag}；仅支持个人插件按宿主安装/卸载。\n{USAGE}", code=2)
        if tok == "--harness":
            if i + 1 >= len(rest):
                raise InstallError("--harness 后必须指定宿主名称", code=2)
            harness = rest[i + 1]
            i += 2
        elif tok.startswith("--harness="):
            harness = tok.split("=", 1)[1]
            i += 1
        elif tok == "--plugins":
            if i + 1 >= len(rest):
                raise InstallError("--plugins 后必须指定逗号分隔的插件名", code=2)
            plugins_raw = rest[i + 1]
            i += 2
        elif tok.startswith("--plugins="):
            plugins_raw = tok.split("=", 1)[1]
            i += 1
        else:
            raise InstallError(f"未知参数：{tok}\n{USAGE}", code=2)

    if not harness:
        raise InstallError(f"{action} 需要显式指定 --harness\n{USAGE}", code=2)
    if harness == "opencode":
        raise InstallError("opencode 不支持 JStack 个人插件安装；项目侧请直接维护根 AGENTS.md（详见 docs/harness.md），不修改项目文件", code=1)
    if harness not in SUPPORTED_HARNESSES:
        raise InstallError(f"不支持的宿主：{harness}（可选：{', '.join(SUPPORTED_HARNESSES)}）", code=1)

    if plugins_raw is None:
        if action == "uninstall":
            raise InstallError(f"uninstall 需要显式指定 --plugins\n{USAGE}", code=2)
        plugins = ["flow"]
    else:
        raw_items = [x.strip() for x in plugins_raw.split(",")]
        if not raw_items or any(not x for x in raw_items):
            raise InstallError(f"--plugins 列表无效：{plugins_raw!r}（可选：{', '.join(ALL_PLUGINS)}）", code=2)
        plugins = []
        for item in raw_items:
            if item not in ALL_PLUGINS:
                raise InstallError(f"未知插件：{item}（可选：{', '.join(ALL_PLUGINS)}）", code=2)
            if item not in plugins:
                plugins.append(item)
    return action, harness, plugins


def main(argv: list[str] | None = None) -> int:
    try:
        action, harness, plugins = parse_args(sys.argv[1:] if argv is None else argv)
        if action == "install":
            ensure_built_sources(harness, plugins)
            dispatch = {
                "cursor": cursor_install,
                "pi": pi_install,
                "claude-code": claude_install,
                "omp": omp_install,
                "codex": codex_install,
            }
            dispatch[harness](plugins)
        else:
            dispatch = {
                "cursor": cursor_uninstall,
                "pi": pi_uninstall,
                "claude-code": claude_uninstall,
                "omp": omp_uninstall,
                "codex": codex_uninstall,
            }
            dispatch[harness](plugins)
        return 0
    except InstallError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
