#!/usr/bin/env python3
"""Out-of-tree contract lock, NUL-delimited scope checks, and pure tree-hash receipts."""

from __future__ import annotations

import argparse
import calendar
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterable

_ROUTE_DIR = str(Path(__file__).resolve().parent)
if _ROUTE_DIR not in sys.path:
    sys.path.insert(0, _ROUTE_DIR)
import verify


HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$")
ZERO_OIDS = {"0" * 40, "0" * 64}
ALLOWED_CONTRACT_KEYS = {
    "contract_version",
    "mode",
    "created_at",
    "base_commit",
    "baseCommit",
    "allowed_globs",
    "allowedGlobs",
    "forbidden_globs",
    "forbiddenGlobs",
    "required_checks",
    "requiredChecks",
}
LIST_KEYS = {
    "allowed_globs",
    "allowedGlobs",
    "forbidden_globs",
    "forbiddenGlobs",
    "required_checks",
    "requiredChecks",
}
SCALAR_KEYS = ALLOWED_CONTRACT_KEYS - LIST_KEYS
BEGIN_MARKER = "# BEGIN jstack:pre-push"
END_MARKER = "# END jstack:pre-push"
STALE_HINT_SECONDS = 86400


class ContractError(Exception):
    """Raised when contract parsing, scope enforcement, or receipt verification fails."""


def sessions_directory(sessions_dir: Path | None = None) -> Path:
    if sessions_dir is not None:
        return sessions_dir.resolve()
    raw = os.environ.get("JSTACK_STATE_DIR")
    if raw:
        return Path(raw).resolve()
    xdg = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return (Path(xdg) / "jstack/sessions").resolve()


def state_root_dir(sessions_dir: Path | None = None) -> Path:
    sdir = sessions_directory(sessions_dir)
    return sdir.parent if sdir.parent != sdir else sdir


def _run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", *args],
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise ContractError(f"无法执行 git：{exc}") from None
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ContractError(f"git {' '.join(args)} 失败：{detail or proc.returncode}")
    return proc


def resolve_worktree_root(repo: Path | str | None = None) -> Path:
    base = Path(repo or os.environ.get("JSTACK_REPO") or os.getcwd())
    if not base.is_dir():
        raise ContractError(f"任务仓库不存在：{base}")
    proc = _run_git(base.resolve(), "rev-parse", "--show-toplevel")
    return Path(os.fsdecode(proc.stdout.rstrip(b"\r\n"))).resolve()


def resolve_git_common_dir(worktree_root: Path) -> Path:
    proc = _run_git(worktree_root, "rev-parse", "--git-common-dir")
    raw = Path(os.fsdecode(proc.stdout.rstrip(b"\r\n")))
    return raw.resolve() if raw.is_absolute() else (worktree_root / raw).resolve()


def worktree_id(worktree_root: Path) -> str:
    return hashlib.sha256(os.fsencode(str(worktree_root.resolve()))).hexdigest()[:24]


def contract_lock_path(worktree_root: Path, sessions_dir: Path | None = None) -> Path:
    return state_root_dir(sessions_dir) / "contracts" / f"{worktree_id(worktree_root)}.json"


def receipt_directory(worktree_root: Path, sessions_dir: Path | None = None) -> Path:
    return state_root_dir(sessions_dir) / "receipts" / worktree_id(worktree_root)


def _atomic_write_text(target: Path, text: str, *, mode: int = 0o600) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _hmac_secret(root: Path) -> bytes:
    root.mkdir(parents=True, exist_ok=True)
    key_path = root / ".hmac-key"
    lock_path = root / ".hmac-key.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            if key_path.is_file():
                secret = key_path.read_text(encoding="utf-8").strip()
                if secret:
                    return secret.encode("ascii")
            secret = secrets.token_hex(32)
            _atomic_write_text(key_path, secret + "\n", mode=0o600)
            return secret.encode("ascii")
    finally:
        pass


def _sign_payload(payload: dict[str, object], root: Path) -> str:
    unsigned = {k: v for k, v in payload.items() if k != "hmac"}
    canonical = json.dumps(unsigned, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(_hmac_secret(root), canonical, hashlib.sha256).hexdigest()


def _verify_signed(payload: dict[str, object], root: Path) -> bool:
    sig = payload.get("hmac")
    if not isinstance(sig, str) or not sig:
        return False
    expected = _sign_payload(payload, root)
    return hmac.compare_digest(sig, expected)


def _require_main_session() -> None:
    if os.environ.get("JSTACK_SUBAGENT_ID"):
        raise ContractError("子代理不能修改契约锁或 Git 门禁配置；请交给主会话")


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        return val[1:-1]
    return val


def _validate_glob_list(key: str, val: object) -> list[str]:
    if not isinstance(val, list) or not all(isinstance(item, str) and item.strip() for item in val):
        raise ContractError(f"契约字段 {key} 必须是非空字符串数组")
    return [item.strip() for item in val]


def parse_contract_file(contract_path: Path, worktree_root: Path) -> tuple[dict[str, object], str, str]:
    """Fail-closed parser for workspace JSON or Markdown-frontmatter contract files."""
    raw_path = contract_path if contract_path.is_absolute() else (worktree_root / contract_path)
    if raw_path.is_symlink():
        raise ContractError(f"契约文件不能是符号链接：{contract_path}")
    if not raw_path.is_file():
        raise ContractError(f"契约文件不存在：{contract_path}")
    resolved = raw_path.resolve()
    try:
        rel_path = resolved.relative_to(worktree_root.resolve()).as_posix()
    except ValueError:
        raise ContractError(f"契约文件必须位于仓库内：{contract_path}") from None

    content = resolved.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    text = content.decode("utf-8")

    if resolved.suffix.lower() == ".json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ContractError(f"契约 JSON 格式错误：{exc}") from None
        if not isinstance(parsed, dict):
            raise ContractError("契约 JSON 顶层必须是对象")
    else:
        lines = text.splitlines()
        if not lines or lines[0].strip() != "---":
            raise ContractError("Markdown 契约必须以 --- YAML frontmatter 开头")
        end_idx = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
        if end_idx is None:
            raise ContractError("Markdown 契约缺少闭合 --- frontmatter 分隔符")
        parsed = {}
        idx = 1
        fm_lines = lines[1:end_idx]
        while idx - 1 < len(fm_lines):
            line = fm_lines[idx - 1]
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                idx += 1
                continue
            if line[0].isspace():
                raise ContractError(f"契约 frontmatter 出现意外缩进行：{line}")
            if ":" not in line:
                raise ContractError(f"契约 frontmatter 语法无效：{line}")
            key, rest = line.split(":", 1)
            key = key.strip()
            if key not in ALLOWED_CONTRACT_KEYS:
                raise ContractError(f"契约包含未知字段：{key}")
            if key in parsed:
                raise ContractError(f"契约字段重复：{key}")
            val_raw = rest.strip()
            if not val_raw:
                if key not in LIST_KEYS:
                    raise ContractError(f"契约标量字段 {key} 不能为空")
                items: list[str] = []
                idx += 1
                while idx - 1 < len(fm_lines):
                    sub = fm_lines[idx - 1]
                    sub_stripped = sub.strip()
                    if not sub_stripped or sub_stripped.startswith("#"):
                        idx += 1
                        continue
                    if not sub[0].isspace():
                        break
                    m = re.match(r"^\s+-\s+(.+)$", sub)
                    if not m:
                        raise ContractError(f"契约列表项格式无效：{sub}")
                    item = _strip_quotes(m.group(1))
                    if not item:
                        raise ContractError(f"契约字段 {key} 包含空条目")
                    items.append(item)
                    idx += 1
                parsed[key] = items
                continue
            if key in LIST_KEYS:
                if val_raw.startswith("["):
                    try:
                        parsed[key] = _validate_glob_list(key, json.loads(val_raw))
                    except json.JSONDecodeError as exc:
                        raise ContractError(f"契约字段 {key} JSON 数组解析失败：{exc}") from None
                else:
                    raise ContractError(f"契约列表字段 {key} 必须使用 YAML 列表或 JSON 数组")
            else:
                if val_raw.startswith("[") or val_raw.startswith("{"):
                    raise ContractError(f"契约标量字段 {key} 不能是复合结构")
                parsed[key] = _strip_quotes(val_raw)
            idx += 1

    unknown = set(parsed) - ALLOWED_CONTRACT_KEYS
    if unknown:
        raise ContractError(f"契约包含未知字段：{', '.join(sorted(unknown))}")

    def _merge_list(snake: str, camel: str) -> list[str]:
        if snake in parsed and camel in parsed:
            raise ContractError(f"契约同时声明了 {snake} 和 {camel}")
        if snake in parsed:
            return _validate_glob_list(snake, parsed[snake])
        if camel in parsed:
            return _validate_glob_list(camel, parsed[camel])
        return []

    allowed = _merge_list("allowed_globs", "allowedGlobs")
    forbidden = _merge_list("forbidden_globs", "forbiddenGlobs")
    checks = _merge_list("required_checks", "requiredChecks")

    base_override = ""
    if "base_commit" in parsed and "baseCommit" in parsed:
        raise ContractError("契约同时声明了 base_commit 和 baseCommit")
    raw_base = parsed.get("base_commit", parsed.get("baseCommit"))
    if raw_base is not None:
        if not isinstance(raw_base, str) or not HEX_SHA_RE.fullmatch(raw_base.strip()):
            raise ContractError("契约 base_commit 必须是完整 40 或 64 位提交 SHA")
        base_override = raw_base.strip()

    normalized: dict[str, object] = {
        "allowedGlobs": allowed,
        "forbiddenGlobs": forbidden,
        "requiredChecks": checks,
        "baseOverride": base_override,
    }
    return normalized, rel_path, digest


def compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a path glob into a segment-aware anchored regex (* does not cross /)."""
    pat = pattern.strip()
    while pat.startswith("./"):
        pat = pat[2:]
    if not pat:
        raise ContractError("glob 模式不能为空")
    out = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat[i : i + 2] == "**":
            at_start = i == 0
            prev_slash = i > 0 and pat[i - 1] == "/"
            at_end = i + 2 == n
            next_slash = i + 2 < n and pat[i + 2] == "/"
            if prev_slash and next_slash:
                out.pop()
                out.append("(?:/|/.+/)")
                i += 3
                continue
            if at_start and next_slash:
                out.append("(?:.+/)?")
                i += 3
                continue
            if prev_slash and at_end:
                out.pop()
                out.append("(?:/.*)")
                i += 2
                continue
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _changed_files_union(worktree_root: Path, base_commit: str) -> set[str]:
    paths: set[str] = set()
    head_proc = _run_git(worktree_root, "rev-parse", "--verify", "HEAD", check=False)
    has_head = head_proc.returncode == 0

    if base_commit:
        current_tree = verify.tree(worktree_root, warn_non_regular=False)
        cmds: list[tuple[str, ...]] = [
            ("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base_commit),
            ("diff", "--no-renames", "--no-ext-diff", "--name-only", "--cached", "-z", base_commit),
            ("diff-tree", "-r", "--no-renames", "--name-only", "-z", base_commit, current_tree),
            ("ls-files", "--others", "--exclude-standard", "-z"),
        ]
        if has_head:
            cmds.append(("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base_commit, "HEAD"))
    else:
        cmds = [
            ("ls-files", "-z"),
            ("ls-files", "--others", "--exclude-standard", "-z"),
        ]
        if has_head:
            cmds.append(("ls-tree", "-r", "--name-only", "-z", "HEAD"))

    for args in cmds:
        out = _run_git(worktree_root, *args).stdout
        for entry in out.split(b"\0"):
            if entry:
                paths.add(os.fsdecode(entry))
    return paths


def _ensure_scratch_excluded(worktree_root: Path, rel_path: str) -> None:
    """Keep untracked jstack scratch/run contract drafts out of git write-tree snapshots."""
    for prefix in (".jstack/scratch/", ".jstack/run/"):
        if not rel_path.startswith(prefix):
            continue
        tracked = _run_git(worktree_root, "ls-files", "-z", "--", prefix.rstrip("/"), check=False)
        if tracked.returncode == 0 and tracked.stdout:
            return
        exclude_path = resolve_git_common_dir(worktree_root) / "info" / "exclude"
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.exists() else ""
        lines = existing.splitlines()
        if prefix in lines or prefix.rstrip("/") in lines:
            return
        sep = "" if (not existing or existing.endswith("\n")) else "\n"
        _atomic_write_text(exclude_path, f"{existing}{sep}{prefix}\n", mode=0o644)
        return


def lock_contract(
    repo: Path | str | None,
    contract_file: Path | str,
    *,
    base_commit: str | None = None,
    sessions_dir: Path | None = None,
) -> tuple[Path, dict[str, object]]:
    _require_main_session()
    worktree_root = resolve_worktree_root(repo)
    parsed, rel_path, digest = parse_contract_file(Path(contract_file), worktree_root)

    if base_commit:
        if not HEX_SHA_RE.fullmatch(base_commit):
            raise ContractError("--base 必须是完整 40 或 64 位提交 SHA")
        resolved_base = base_commit
    elif parsed["baseOverride"]:
        resolved_base = str(parsed["baseOverride"])
    else:
        head = _run_git(worktree_root, "rev-parse", "--verify", "HEAD", check=False)
        resolved_base = os.fsdecode(head.stdout.strip()) if head.returncode == 0 else ""

    if resolved_base:
        cat = _run_git(worktree_root, "cat-file", "-t", resolved_base, check=False)
        if cat.returncode != 0 or cat.stdout.strip() != b"commit":
            raise ContractError(f"基线提交不存在于当前仓库：{resolved_base}")

    for pat in [*parsed["allowedGlobs"], *parsed["forbiddenGlobs"]]:  # type: ignore[misc]
        compile_glob(pat)

    root = state_root_dir(sessions_dir)
    payload: dict[str, object] = {
        "schemaVersion": 2,
        "lockId": f"lock-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}",
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repoRoot": str(worktree_root),
        "baseCommit": resolved_base,
        "allowedGlobs": parsed["allowedGlobs"],
        "forbiddenGlobs": parsed["forbiddenGlobs"],
        "requiredChecks": parsed["requiredChecks"],
        "contractSourceRel": rel_path,
        "contractDigest": digest,
    }
    payload["hmac"] = _sign_payload(payload, root)
    lock_file = contract_lock_path(worktree_root, sessions_dir)
    _atomic_write_text(lock_file, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    _ensure_scratch_excluded(worktree_root, rel_path)
    return lock_file, payload


def unlock_contract(repo: Path | str | None, *, sessions_dir: Path | None = None) -> bool:
    _require_main_session()
    worktree_root = resolve_worktree_root(repo)
    lock_file = contract_lock_path(worktree_root, sessions_dir)
    if lock_file.is_file():
        lock_file.unlink()
        return True
    return False


def enforce_contract(repo: Path | str | None, sessions_dir: Path | None = None) -> dict[str, object] | None:
    """Validate out-of-tree contract signature, source file integrity, and 3-way -z file scope."""
    worktree_root = resolve_worktree_root(repo)
    root = state_root_dir(sessions_dir)
    lock_file = contract_lock_path(worktree_root, sessions_dir)
    if not lock_file.is_file():
        return None
    try:
        lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ContractError("CONTRACT_TAMPERED: 仓外契约锁文件损坏") from None
    if not isinstance(lock_data, dict) or not _verify_signed(lock_data, root):
        raise ContractError("CONTRACT_TAMPERED: 仓外契约锁签名校验失败")

    source_rel = lock_data.get("contractSourceRel")
    expected_digest = lock_data.get("contractDigest")
    if isinstance(source_rel, str) and source_rel:
        src_path = worktree_root / source_rel
        if src_path.is_symlink() or not src_path.is_file():
            raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件缺失或被替换：{source_rel}")
        try:
            src_path.resolve().relative_to(worktree_root)
        except ValueError:
            raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件越界：{source_rel}") from None
        actual_digest = hashlib.sha256(src_path.read_bytes()).hexdigest()
        if actual_digest != expected_digest:
            raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件锁定后被修改：{source_rel}")

    allowed_raw = lock_data.get("allowedGlobs") or []
    forbidden_raw = lock_data.get("forbiddenGlobs") or []
    allowed_re = [compile_glob(p) for p in allowed_raw]
    forbidden_re = [compile_glob(p) for p in forbidden_raw]

    base_commit = str(lock_data.get("baseCommit") or "")
    changed = _changed_files_union(worktree_root, base_commit)

    for rel in sorted(changed):
        if rel == source_rel and rel.startswith(".jstack/"):
            continue
        if any(rx.match(rel) for rx in forbidden_re):
            raise ContractError(f"SCOPE_VIOLATION: 路径 {rel} 命中 forbidden_globs")
        if rel.startswith(".jstack/"):
            continue
        if allowed_re and not any(rx.match(rel) for rx in allowed_re):
            raise ContractError(f"SCOPE_VIOLATION: 路径 {rel} 超出 allowed_globs 允许范围")
    return lock_data


def _mandatory_commands(
    worktree_root: Path,
    lock_data: dict[str, object] | None,
    extra_commands: Iterable[str] = (),
) -> tuple[list[tuple[str, float]], set[str]]:
    cmds: list[tuple[str, float]] = []
    seen: set[str] = set()
    required_set: set[str] = set()
    timeout_s = 600.0

    try:
        cfg = verify.settings(worktree_root)
    except ValueError as exc:
        raise ContractError(str(exc)) from None
    if cfg is not None:
        cmd, timeout_s = cfg
        cmds.append((cmd, float(timeout_s)))
        seen.add(cmd)
        required_set.add(cmd)

    if lock_data is not None:
        for req_cmd in lock_data.get("requiredChecks") or []:  # type: ignore[union-attr]
            if isinstance(req_cmd, str) and req_cmd.strip():
                required_set.add(req_cmd)
                if req_cmd not in seen:
                    cmds.append((req_cmd, float(timeout_s)))
                    seen.add(req_cmd)

    for extra in extra_commands:
        if extra.strip() and extra not in seen:
            cmds.append((extra, float(timeout_s)))
            seen.add(extra)

    return cmds, required_set


def issue_receipt_from_records(
    repo: Path | str,
    records: list[dict[str, object]],
    *,
    tree_sha: str | None = None,
    lock_data: dict[str, object] | None = None,
    sessions_dir: Path | None = None,
) -> Path:
    worktree_root = resolve_worktree_root(repo)
    root = state_root_dir(sessions_dir)
    resolved_tree = tree_sha or verify.tree(worktree_root, warn_non_regular=False)
    payload: dict[str, object] = {
        "schemaVersion": 2,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repoRoot": str(worktree_root),
        "treeSha": resolved_tree,
        "contractLockId": lock_data.get("lockId") if lock_data else None,
        "commands": records,
    }
    payload["hmac"] = _sign_payload(payload, root)
    rdir = receipt_directory(worktree_root, sessions_dir)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tree_file = rdir / f"{resolved_tree}.json"
    latest_file = rdir / "latest.json"
    _atomic_write_text(tree_file, serialized, mode=0o600)
    _atomic_write_text(latest_file, serialized, mode=0o600)
    return latest_file


def verify_and_issue(
    repo: Path | str | None,
    extra_commands: list[str] | None = None,
    *,
    sessions_dir: Path | None = None,
) -> tuple[Path, dict[str, object]]:
    worktree_root = resolve_worktree_root(repo)
    lock_data = enforce_contract(worktree_root, sessions_dir)
    cmds, _ = _mandatory_commands(worktree_root, lock_data, extra_commands or [])
    if not cmds:
        raise ContractError("未配置 verify.command 或契约 required_checks，也未在 -- 后传入验证命令")

    pre_tree = verify.tree(worktree_root, warn_non_regular=False)
    records: list[dict[str, object]] = []
    for cmd, timeout_s in cmds:
        status, timed_out, duration_ms, tail = verify.run_command(worktree_root, cmd, timeout_s)
        if status != 0:
            detail = "超时" if timed_out else f"退出码 {status}"
            clean_tail = tail.strip()
            msg = f"验证命令失败（{detail}）：{cmd}"
            if clean_tail:
                msg = f"{msg}\n{clean_tail}"
            raise ContractError(msg)
        records.append(
            {
                "cmd": cmd,
                "exitCode": 0,
                "durationMs": duration_ms,
                "outputTail": "\n".join(tail.splitlines()[-15:]),
            }
        )

    enforce_contract(worktree_root, sessions_dir)
    post_tree = verify.tree(worktree_root, warn_non_regular=False)
    if post_tree != pre_tree:
        raise ContractError("验证期间 Git 工作区发生变化，请在当前版本重新验证")

    receipt_path = issue_receipt_from_records(
        worktree_root,
        records,
        tree_sha=post_tree,
        lock_data=lock_data,
        sessions_dir=sessions_dir,
    )
    return receipt_path, json.loads(receipt_path.read_text(encoding="utf-8"))


def _parse_receipt_timestamp(ts: object) -> float | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return float(calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return None


def check_receipt(
    repo: Path | str | None,
    *,
    pre_push: bool = False,
    stdin_lines: Iterable[str] | None = None,
    sessions_dir: Path | None = None,
) -> dict[str, object] | None:
    worktree_root = resolve_worktree_root(repo)
    root = state_root_dir(sessions_dir)
    lock_data = enforce_contract(worktree_root, sessions_dir)
    _, required_cmds = _mandatory_commands(worktree_root, lock_data)

    pushed_shas: list[str] = []
    if pre_push:
        raw_lines = list(sys.stdin if stdin_lines is None else stdin_lines)
        for line in raw_lines:
            parts = line.strip().split()
            if len(parts) != 4:
                continue
            local_ref, local_sha, remote_ref, _remote_sha = parts
            if local_sha in ZERO_OIDS:
                continue
            if local_ref.startswith("refs/tags/") or remote_ref.startswith("refs/tags/"):
                continue
            pushed_shas.append(local_sha)
        if not pushed_shas:
            return None

    rdir = receipt_directory(worktree_root, sessions_dir)
    latest_path = rdir / "latest.json"
    if not latest_path.is_file():
        raise ContractError("缺少树哈希验证回执；请先运行 `jstack verify`")
    try:
        receipt = json.loads(latest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ContractError("验证回执文件损坏") from None
    if not isinstance(receipt, dict) or not _verify_signed(receipt, root):
        raise ContractError("验证回执 HMAC 签名无效（疑似被篡改）")

    receipt_tree = str(receipt.get("treeSha") or "")
    if not receipt_tree:
        raise ContractError("验证回执缺少 treeSha")

    passed_cmds = {
        item.get("cmd")
        for item in (receipt.get("commands") or [])
        if isinstance(item, dict) and item.get("exitCode") == 0 and isinstance(item.get("cmd"), str)
    }
    missing_cmds = sorted(required_cmds - passed_cmds)
    if missing_cmds:
        raise ContractError(f"验证回执缺少必检命令：{', '.join(missing_cmds)}")

    current_tree = verify.tree(worktree_root, warn_non_regular=False)
    if current_tree != receipt_tree:
        raise ContractError(
            f"工作区内容在最后一次验证后已变动（receipt={receipt_tree[:12]} != current={current_tree[:12]}）；请重跑 `jstack verify`"
        )

    for local_sha in pushed_shas:
        pushed_tree = os.fsdecode(_run_git(worktree_root, "rev-parse", f"{local_sha}^{{tree}}").stdout).strip()
        if pushed_tree != receipt_tree:
            raise ContractError(
                f"待推送提交 {local_sha[:12]} 的树摘要（{pushed_tree[:12]}）与已验证工作树（{receipt_tree[:12]}）不一致；请先提交最新改动或重新验证"
            )

    ts_epoch = _parse_receipt_timestamp(receipt.get("timestamp"))
    if ts_epoch is not None and (time.time() - ts_epoch) > STALE_HINT_SECONDS:
        print("jstack: 提示——当前 tree receipt 生成已超过 24 小时（内容树哈希仍匹配）", file=sys.stderr)

    return receipt


def _pre_push_block(contract_script: Path) -> str:
    quoted = str(contract_script).replace("'", "'\"'\"'")
    return (
        f"{BEGIN_MARKER}\n"
        "wt_root=$(git rev-parse --show-toplevel)\n"
        'vendor_script="$wt_root/.jstack/vendor/plugins/flow/skills/route/contract.py"\n'
        f"fallback_script='{quoted}'\n"
        'if [ -f "$vendor_script" ]; then\n'
        '  exec python3 -sEB "$vendor_script" check-receipt --repo "$wt_root" --pre-push\n'
        "fi\n"
        'exec python3 -sEB "$fallback_script" check-receipt --repo "$wt_root" --pre-push\n'
        f"{END_MARKER}\n"
    )


def install_pre_push(repo: Path | str | None) -> Path:
    _require_main_session()
    worktree_root = resolve_worktree_root(repo)
    common_dir = resolve_git_common_dir(worktree_root)
    hook_path = common_dir / "hooks" / "pre-push"
    block = _pre_push_block(Path(__file__).resolve())
    expected = "#!/usr/bin/env bash\nset -eu\n" + block

    if hook_path.is_symlink():
        raise ContractError(f"pre-push hook 不能是符号链接：{hook_path}")
    if hook_path.exists():
        current = hook_path.read_text(encoding="utf-8", errors="replace")
        if BEGIN_MARKER not in current or END_MARKER not in current:
            raise ContractError(f"已存在非 jstack 管理的 pre-push hook：{hook_path}；请先备份或手动集成")
        if current == expected:
            os.chmod(hook_path, 0o755)
            return hook_path

    _atomic_write_text(hook_path, expected, mode=0o755)
    return hook_path


def uninstall_pre_push(repo: Path | str | None) -> bool:
    _require_main_session()
    worktree_root = resolve_worktree_root(repo)
    common_dir = resolve_git_common_dir(worktree_root)
    hook_path = common_dir / "hooks" / "pre-push"
    if not hook_path.exists():
        return False
    if hook_path.is_symlink():
        raise ContractError(f"pre-push hook 不能是符号链接：{hook_path}")
    current = hook_path.read_text(encoding="utf-8", errors="replace")
    if BEGIN_MARKER not in current or END_MARKER not in current:
        raise ContractError(f"pre-push hook 非 jstack 管理，拒绝移除：{hook_path}")
    hook_path.unlink()
    return True


def pre_push_status(repo: Path | str | None) -> str:
    worktree_root = resolve_worktree_root(repo)
    common_dir = resolve_git_common_dir(worktree_root)
    hook_path = common_dir / "hooks" / "pre-push"
    if not hook_path.exists():
        return "uninstalled"
    current = hook_path.read_text(encoding="utf-8", errors="replace")
    if BEGIN_MARKER in current and END_MARKER in current:
        return "installed"
    return "unmanaged"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="contract.py", description="jstack 仓外契约锁与树哈希回执门禁")
    sub = parser.add_subparsers(dest="top", required=True)

    pc = sub.add_parser("contract", help="管理仓外契约锁与范围校验")
    csub = pc.add_subparsers(dest="action", required=True)

    p_lock = csub.add_parser("lock", help="从契约文件冻结仓外契约锁")
    p_lock.add_argument("contract_file", help="契约文件路径（Markdown frontmatter 或 JSON）")
    p_lock.add_argument("--repo", default="", help="目标 Git 仓库目录")
    p_lock.add_argument("--base", default="", help="覆盖基线 commit SHA")

    p_unlock = csub.add_parser("unlock", help="移除当前工作树的仓外契约锁")
    p_unlock.add_argument("--repo", default="", help="目标 Git 仓库目录")

    p_cstatus = csub.add_parser("status", help="查看当前仓外契约锁（只读）")
    p_cstatus.add_argument("--repo", default="", help="目标 Git 仓库目录")
    p_cstatus.add_argument("--json", action="store_true")

    p_ccheck = csub.add_parser("check", help="校验契约完整性和三路范围边界（只读）")
    p_ccheck.add_argument("--repo", default="", help="目标 Git 仓库目录")

    pv = sub.add_parser("verify", help="执行配置/锁定必检命令并签发纯树哈希回执")
    pv.add_argument("--repo", default="", help="目标 Git 仓库目录")
    pv.add_argument("cmd", nargs=argparse.REMAINDER, help="可选追加命令（-- <cmd>）")

    pcr = sub.add_parser("check-receipt", help="核对树哈希回执与（可选）pre-push 提交树")
    pcr.add_argument("--repo", default="", help="目标 Git 仓库目录")
    pcr.add_argument("--pre-push", action="store_true", help="按 Git pre-push stdin 校验推送提交树")

    pp = sub.add_parser("pre-push", help="管理仓库 Git pre-push 物理门禁")
    psub = pp.add_subparsers(dest="action", required=True)
    for name in ("install", "uninstall", "status"):
        p_act = psub.add_parser(name)
        p_act.add_argument("--repo", default="", help="目标 Git 仓库目录")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.top == "contract":
            repo = args.repo or None
            if args.action == "lock":
                lock_file, payload = lock_contract(repo, args.contract_file, base_commit=args.base or None)
                print(f"jstack: 已锁定仓外契约 {payload['lockId']} -> {lock_file}")
                return 0
            if args.action == "unlock":
                removed = unlock_contract(repo)
                print("jstack: 已移除仓外契约锁" if removed else "jstack: 当前工作树没有契约锁")
                return 0
            if args.action == "status":
                wt = resolve_worktree_root(repo)
                lp = contract_lock_path(wt)
                if not lp.is_file():
                    print(json.dumps({"locked": False}, ensure_ascii=False) if args.json else "none")
                    return 0
                data = json.loads(lp.read_text(encoding="utf-8"))
                print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else f"{data['lockId']} ({lp})")
                return 0
            if args.action == "check":
                data = enforce_contract(repo)
                print(f"jstack: 契约范围校验通过（{data['lockId']}）" if data else "jstack: 当前工作树无契约锁")
                return 0

        if args.top == "verify":
            raw_cmd = list(args.cmd)
            if raw_cmd and raw_cmd[0] == "--":
                raw_cmd = raw_cmd[1:]
            extra = [raw_cmd[0] if len(raw_cmd) == 1 else shlex.join(raw_cmd)] if raw_cmd else []
            rpath, receipt = verify_and_issue(args.repo or None, extra)
            print(f"jstack: 已签发 tree receipt ({str(receipt['treeSha'])[:12]}) -> {rpath}")
            return 0

        if args.top == "check-receipt":
            res = check_receipt(args.repo or None, pre_push=args.pre_push)
            if res is None:
                print("jstack: pre-push 门禁放行（无分支树变更）")
            else:
                print(f"jstack: tree receipt 校验通过 ({str(res['treeSha'])[:12]})")
            return 0

        if args.top == "pre-push":
            repo = args.repo or None
            if args.action == "install":
                hp = install_pre_push(repo)
                print(f"jstack: 已安装 pre-push 门禁 -> {hp}")
                return 0
            if args.action == "uninstall":
                removed = uninstall_pre_push(repo)
                print("jstack: 已卸载 jstack pre-push 门禁" if removed else "jstack: 未安装 pre-push 门禁")
                return 0
            if args.action == "status":
                print(pre_push_status(repo))
                return 0
    except ContractError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
