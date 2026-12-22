#!/usr/bin/env python3
"""Lightweight working-tree verification and optional Git pre-push hook."""
from __future__ import annotations

import argparse, hashlib, json, os, re, shlex, shutil, signal, stat, subprocess, sys, tempfile, time
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import _legacy_config as config  # noqa: E402

ZERO_OIDS = {"0" * 40, "0" * 64}
BEGIN_MARKER, END_MARKER = "# BEGIN jstack:pre-push", "# END jstack:pre-push"
MANAGED_TAG = "# jstack-managed-hook"
POSIX_SHEBANG_RE = re.compile(r"^#!\s*(?:/usr/bin/env(?:\s+-[A-Za-z]+)*\s+(?:ba)?sh|(?:/bin|/usr/bin)/(?:ba)?sh)(?:\s+.*)?$")


class VerifyError(Exception):
    pass


def _state_root() -> Path:
    if ov := os.environ.get("JSTACK_STATE_DIR", "").strip():
        p = Path(ov).expanduser().resolve()
        return p.parent if p.name == "sessions" else p
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    return ((Path(xdg).expanduser() if xdg else Path.home() / ".local/state") / "jstack").resolve()


def _run_git(repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(["git", "--no-optional-locks", *args], cwd=repo, env=env, input=stdin or b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    except OSError as exc:
        raise VerifyError(f"无法执行 git：{exc}") from None
    if check and proc.returncode != 0:
        raise VerifyError(f"git {' '.join(args)} 失败：{proc.stderr.decode('utf-8', errors='replace').strip() or proc.returncode}")
    return proc


def _worktree_root(repo: Path | str | None) -> Path:
    base = Path(repo or os.environ.get("JSTACK_REPO") or os.getcwd())
    if not base.is_dir():
        raise VerifyError(f"任务仓库不存在：{base}")
    return Path(os.fsdecode(_run_git(base.resolve(), "rev-parse", "--show-toplevel").stdout.rstrip(b"\r\n"))).resolve()


def _git_common_dir(wroot: Path) -> Path:
    raw = Path(os.fsdecode(_run_git(wroot, "rev-parse", "--git-common-dir").stdout.rstrip(b"\r\n")))
    return raw.resolve() if raw.is_absolute() else (wroot / raw).resolve()


def _receipt_path(wroot: Path) -> Path:
    wid = hashlib.sha256(os.fsencode(str(wroot.resolve()))).hexdigest()[:24]
    return _state_root() / "receipts" / f"{wid}.json"


def compute_tree(wroot: Path) -> str:
    """Compute canonical working-tree SHA without modifying user index or .git/objects."""
    lines = os.fsdecode(_run_git(wroot, "rev-parse", "--git-path", "index", "--git-common-dir", "--git-path", "info/sparse-checkout").stdout).splitlines()
    raw_idx, raw_common, raw_sparse = (lines + ["", "", ""])[:3]
    idx_path = Path(raw_idx) if os.path.isabs(raw_idx) else (wroot / raw_idx)
    real_obj = (Path(raw_common) if os.path.isabs(raw_common) else (wroot / raw_common)).resolve() / "objects"
    sparse_p = Path(raw_sparse) if os.path.isabs(raw_sparse) else (wroot / raw_sparse)
    with tempfile.TemporaryDirectory(prefix="jstack-tree-") as scratch:
        sp = Path(scratch)
        target_idx, scratch_obj = sp / "index", sp / "objects"
        scratch_obj.mkdir(exist_ok=True)
        has_idx = bool(raw_idx) and idx_path.is_file()
        if has_idx:
            shutil.copyfile(idx_path, target_idx)
        alts = [p for p in (os.environ.get("GIT_OBJECT_DIRECTORY"), str(real_obj), os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")) if p]
        env = {**os.environ, "GIT_INDEX_FILE": str(target_idx), "GIT_OBJECT_DIRECTORY": str(scratch_obj), "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.pathsep.join(alts)}
        if has_idx and _run_git(wroot, "read-tree", "HEAD", check=False, env=env).returncode == 0 and sparse_p.is_file():
            if _run_git(wroot, "config", "--bool", "core.sparseCheckout", check=False, env=env).stdout.strip() == b"true":
                try:
                    pats = [ln for ln in sparse_p.read_text(encoding="utf-8").splitlines() if ln]
                except OSError:
                    pats = []
                cones, root_f = {ln.lstrip("/") for ln in pats if ln.startswith("/") and ln.endswith("/")}, "/*" in pats
                if cones or root_f:
                    in_cone = lambda p: (parts := os.fsdecode(p).split("/")) and (root_f if len(parts) == 1 else all("/".join(parts[:i]) + "/" in cones for i in range(1, len(parts))))
                    if absent := sorted(p for p in _run_git(wroot, "ls-tree", "-r", "-z", "--name-only", "HEAD", env=env).stdout.split(b"\0") if p and not os.path.lexists(wroot / os.fsdecode(p)) and not in_cone(p)):
                        _run_git(wroot, "update-index", "--skip-worktree", "-z", "--stdin", env=env, stdin=b"\0".join(absent) + b"\0")
        skip: list[str] = []
        changed_t = _run_git(wroot, "diff-files", "--name-only", "-z", env=env).stdout.split(b"\0")
        untracked = _run_git(wroot, "ls-files", "--others", "--exclude-standard", "-z", env=env).stdout.split(b"\0")
        for raw_n, is_u in (*((n, False) for n in changed_t if n), *((n, True) for n in untracked if n)):
            txt = os.fsdecode(raw_n)
            try:
                mode = os.lstat(wroot / txt).st_mode
            except OSError:
                continue
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode)) or (is_u and stat.S_ISDIR(mode)):
                skip.append((txt.rstrip("/") or txt) if is_u and stat.S_ISDIR(mode) else txt)
        add_args = ["add", "-A", "--sparse"] + (["--", ".", *(f":(exclude,literal){p}" for p in skip)] if skip else [])
        _run_git(wroot, *add_args, env=env)
        if skip:
            _run_git(wroot, "rm", "--cached", "--ignore-unmatch", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", env=env, stdin=b"\0".join(os.fsencode(p) for p in skip) + b"\0")
        return os.fsdecode(_run_git(wroot, "write-tree", env=env).stdout).strip()


def _run_shell(wroot: Path, command: str, timeout: float) -> tuple[int, bool]:
    proc = subprocess.Popen(["bash", "-c", command], cwd=wroot, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        return proc.wait(timeout=timeout), False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        return 124, True


def cmd_verify(repo: Path | None, extra: list[str]) -> int:
    wroot = _worktree_root(repo)
    try:
        settings = config.verify_settings(wroot)
    except ValueError as exc:
        raise VerifyError(str(exc)) from None
    cmds: list[tuple[str, float]] = []
    if settings is not None:
        cmds.append(settings)
    if extra:
        cmds.append((shlex.join(extra) if len(extra) > 1 else extra[0], settings[1] if settings else 600.0))
    if not cmds:
        raise VerifyError("未配置 .jstack/config.json 的 verify.command，也未传入要运行的检查命令（用法：jstack verify [-- <命令>]）")
    before = compute_tree(wroot)
    rpath = _receipt_path(wroot)
    for cmd, timeout in cmds:
        rc, timed_out = _run_shell(wroot, cmd, timeout)
        if rc != 0:
            rpath.unlink(missing_ok=True)
            raise VerifyError(f"验证命令{'超时' if timed_out else f'失败（退出码 {rc}）'}：{cmd}")
    after = compute_tree(wroot)
    if after != before:
        rpath.unlink(missing_ok=True)
        raise VerifyError("验证期间工作树发生变更，已作废回执；请重新运行 jstack verify")
    payload = {
        "schemaVersion": 1,
        "repoRoot": str(wroot),
        "treeSha": after,
        "commandHash": config.verify_command_id(settings),
        "passedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    config.atomic_write(rpath, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    print(f"✓ 已签发工作树验证回执：{after[:12]}（{rpath}）")
    return 0


def _read_receipt(wroot: Path) -> dict[str, object] | None:
    p = _receipt_path(wroot)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _check_tree_receipt(wroot: Path, expected_tree: str) -> None:
    try:
        settings = config.verify_settings(wroot)
    except ValueError as exc:
        raise VerifyError(str(exc)) from None
    rec = _read_receipt(wroot)
    if rec is None or rec.get("repoRoot") != str(wroot):
        raise VerifyError("缺少当前工作树的验证回执；先运行 jstack verify")
    if rec.get("treeSha") != expected_tree:
        raise VerifyError(f"待推送树 {expected_tree[:12]} 与已验证回执 {str(rec.get('treeSha') or '')[:12]} 不一致；先运行 jstack verify")
    want_hash = config.verify_command_id(settings)
    if want_hash is not None and rec.get("commandHash") != want_hash:
        raise VerifyError("仓库 verify.command 已变化，旧回执已失效；请重新运行 jstack verify")


def cmd_check(repo: Path | None, stdin_lines: Iterable[str] | None = None) -> int:
    wroot = _worktree_root(repo)
    raw = list(stdin_lines) if stdin_lines is not None else sys.stdin.read().splitlines()
    checked = 0
    for line in raw:
        parts = line.strip().split()
        if len(parts) < 4:
            continue
        local_ref, local_sha = parts[0], parts[1]
        if local_sha in ZERO_OIDS or local_ref.startswith("refs/tags/"):
            continue
        tree_sha = os.fsdecode(_run_git(wroot, "rev-parse", "--verify", f"{local_sha}^{{tree}}").stdout).strip()
        _check_tree_receipt(wroot, tree_sha)
        checked += 1
    if not raw:
        _check_tree_receipt(wroot, compute_tree(wroot))
        print("✓ 验证回执有效（核对 1 项）")
    elif checked == 0:
        print("✓ 无需核对工作树回执（仅标签或删分支推送）")
    else:
        print(f"✓ 验证回执有效（核对 {checked} 项）")
    return 0


def _resolve_hook_path(wroot: Path) -> Path:
    common = _git_common_dir(wroot)
    hp = _run_git(wroot, "config", "--show-origin", "--path", "--get", "core.hooksPath", check=False)
    if hp.returncode == 0 and hp.stdout.rstrip(b"\r\n"):
        origin, _, raw = os.fsdecode(hp.stdout.rstrip(b"\r\n")).partition("\t")
        if origin and not origin.startswith("file:"):
            raise VerifyError(f"仓库使用非本地 core.hooksPath（{origin}），拒绝修改全局配置")
        if origin.startswith("file:"):
            raw_cfg = Path(origin[5:])
            cfg_p = (raw_cfg if raw_cfg.is_absolute() else (wroot / raw_cfg)).resolve()
            if cfg_p != (common / "config").resolve() and not cfg_p.is_relative_to(wroot):
                raise VerifyError(f"core.hooksPath 来自仓库外配置（{cfg_p}），请手动配置 pre-push")
        if not raw.strip():
            raise VerifyError("core.hooksPath 为空，拒绝自动安装 pre-push 钩子")
        hooks_dir = Path(raw) if Path(raw).is_absolute() else (wroot / raw)
    else:
        hooks_dir = common / "hooks"
    resolved = hooks_dir.resolve()
    if not (resolved.is_relative_to(wroot) or resolved.is_relative_to(common)):
        raise VerifyError(f"hooks 目标目录越出仓库边界（{resolved}），请手动配置 pre-push")
    hpath = resolved / "pre-push"
    if hpath.is_symlink() or not hpath.resolve().is_relative_to(resolved):
        raise VerifyError(f"pre-push 钩子路径越界或为符号链接（{hpath}），拒绝修改")
    return hpath


def _hook_snippet(*, standalone: bool) -> str:
    script = shlex.quote(str(Path(__file__).resolve()))
    if standalone:
        body = "\n".join([
            BEGIN_MARKER,
            f'python3 -IB {script} pre-push check --repo "$(git rev-parse --show-toplevel)" || exit $?',
            END_MARKER,
        ])
        return f"#!/bin/sh\n{MANAGED_TAG}\n{body}\n"
    # Coexist with an existing POSIX hook: run before user body (immune to user `exit 0`)
    # and replay stdin to the user hook via an unlinked temp fd (immune to stdin consumption).
    body = "\n".join([
        BEGIN_MARKER,
        '_jstack_in=$(mktemp) || exit 1',
        "trap 'rm -f \"$_jstack_in\"' EXIT HUP INT TERM",
        'cat >"$_jstack_in"',
        f'python3 -IB {script} pre-push check --repo "$(git rev-parse --show-toplevel)" <"$_jstack_in" || exit $?',
        'exec <"$_jstack_in"',
        'rm -f "$_jstack_in"',
        'trap - EXIT HUP INT TERM',
        END_MARKER,
    ])
    return body + "\n"


def cmd_pre_push(action: str, repo: Path | None) -> int:
    wroot = _worktree_root(repo)
    if action == "check":
        return cmd_check(wroot)
    hpath = _resolve_hook_path(wroot)
    text = hpath.open("r", encoding="utf-8", newline="").read() if hpath.is_file() else ""
    has_block = BEGIN_MARKER in text and END_MARKER in text
    if action == "status":
        print(f"{'installed' if has_block else 'not installed'}\t{hpath}")
        return 0
    if action == "install":
        if has_block:
            is_standalone = MANAGED_TAG in text
            block = _hook_snippet(standalone=True) if is_standalone else _hook_snippet(standalone=False)
            if is_standalone:
                config.atomic_write(hpath, block, mode=0o755)
            else:
                updated = re.sub(rf"{re.escape(BEGIN_MARKER)}.*?{re.escape(END_MARKER)}\n?", block, text, flags=re.DOTALL)
                config.atomic_write(hpath, updated, mode=0o755)
        elif not hpath.exists() or not text.strip():
            config.atomic_write(hpath, _hook_snippet(standalone=True), mode=0o755)
        else:
            lines = text.splitlines(keepends=True)
            first = lines[0].rstrip("\r\n") if lines else ""
            if not POSIX_SHEBANG_RE.match(first):
                raise VerifyError(f"现有 {hpath} 不是 POSIX sh 脚本，拒绝修改；请手动调用 jstack pre-push check")
            rest = "".join(lines[1:])
            updated = lines[0] + ("" if lines[0].endswith("\n") else "\n") + _hook_snippet(standalone=False) + rest
            config.atomic_write(hpath, updated, mode=0o755)
        print(f"✓ 已安装 pre-push 门禁：{hpath}")
        return 0
    if action == "uninstall":
        if not has_block:
            print(f"- 未安装 jstack pre-push 门禁：{hpath}")
            return 0
        cleaned = re.sub(rf"{re.escape(BEGIN_MARKER)}.*?{re.escape(END_MARKER)}\n?", "", text, flags=re.DOTALL)
        remaining = [ln for ln in cleaned.splitlines() if ln.strip() and not ln.startswith("#!") and ln.strip() != MANAGED_TAG]
        if MANAGED_TAG in text and not remaining:
            hpath.unlink(missing_ok=True)
        else:
            config.atomic_write(hpath, cleaned, mode=0o755)
        print(f"✓ 已卸载 pre-push 门禁：{hpath}")
        return 0
    raise VerifyError(f"未知 pre-push 子命令：{action}")


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] in ("-h", "--help"):
        print("用法：jstack verify [--repo <dir>] [-- <命令>...] | jstack pre-push install|uninstall|status|check [--repo <dir>]")
        return 0
    cmd, rest = raw[0], raw[1:]
    if cmd == "verify":
        extra: list[str] = []
        if "--" in rest:
            idx = rest.index("--")
            rest, extra = rest[:idx], rest[idx + 1 :]
        p = argparse.ArgumentParser(prog="jstack verify")
        p.add_argument("--repo", type=Path)
        args = p.parse_args(rest)
        return cmd_verify(args.repo, extra)
    if cmd == "pre-push":
        p = argparse.ArgumentParser(prog="jstack pre-push")
        p.add_argument("action", choices=("install", "uninstall", "status", "check"))
        p.add_argument("--repo", type=Path)
        args = p.parse_args(rest)
        return cmd_pre_push(args.action, args.repo)
    raise VerifyError(f"未知命令：{cmd}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerifyError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        raise SystemExit(1)
