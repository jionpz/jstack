#!/usr/bin/env python3
"""Out-of-tree contract lock, NUL-delimited scope checks, and single-track tree receipts."""
from __future__ import annotations

import argparse, calendar, fcntl, hashlib, hmac, json, os, re, secrets, shlex, shutil, signal, stat, subprocess, sys, tempfile, time
from pathlib import Path
from typing import Iterable

_ROUTE_DIR = str(Path(__file__).resolve().parent)
if _ROUTE_DIR not in sys.path:
    sys.path.insert(0, _ROUTE_DIR)
import config  # noqa: E402

NO_COMMAND, STOP_WAIT_SECONDS, OUTPUT_TAIL_BYTES, STALE_HINT_SECONDS = 10, 4, 2048, 86400
PENDING = "验证命令仍在运行。请运行 stage.sh verify 等待结果，完成前保留当前阶段记录。"
HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$")
ZERO_OIDS = {"0" * 40, "0" * 64}
LIST_KEYS = {"allowed_globs", "allowedGlobs", "forbidden_globs", "forbiddenGlobs", "required_checks", "requiredChecks"}
ALLOWED_CONTRACT_KEYS = LIST_KEYS | {"contract_version", "mode", "created_at", "base_commit", "baseCommit"}
BEGIN_MARKER, END_MARKER = "# BEGIN jstack:pre-push", "# END jstack:pre-push"


class ContractError(Exception):
    """Raised when contract parsing, scope enforcement, or receipt verification fails."""


def sessions_directory(sessions_dir: Path | None = None) -> Path:
    if sessions_dir is not None:
        return sessions_dir.resolve()
    raw = os.environ.get("JSTACK_STATE_DIR")
    return Path(raw).resolve() if raw else (Path(os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")) / "jstack/sessions").resolve()


def state_root_dir(sessions_dir: Path | None = None) -> Path:
    sdir = sessions_directory(sessions_dir)
    return sdir.parent if sdir.parent != sdir else sdir


def _run_git(repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(["git", "--no-optional-locks", *args], cwd=repo, env=env, input=stdin if stdin is not None else b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    except OSError as exc:
        raise ContractError(f"无法执行 git：{exc}") from None
    if check and proc.returncode != 0:
        raise ContractError(f"git {' '.join(args)} 失败：{proc.stderr.decode('utf-8', errors='replace').strip() or proc.returncode}")
    return proc


def resolve_worktree_root(repo: Path | str | None = None) -> Path:
    base = Path(repo or os.environ.get("JSTACK_REPO") or os.getcwd())
    if not base.is_dir():
        raise ContractError(f"任务仓库不存在：{base}")
    return Path(os.fsdecode(_run_git(base.resolve(), "rev-parse", "--show-toplevel").stdout.rstrip(b"\r\n"))).resolve()


def resolve_git_common_dir(worktree_root: Path) -> Path:
    raw = Path(os.fsdecode(_run_git(worktree_root, "rev-parse", "--git-common-dir").stdout.rstrip(b"\r\n")))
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
        try: os.unlink(tmp_name)
        except OSError: pass
        raise


def _hmac_secret(root: Path) -> bytes:
    root.mkdir(parents=True, exist_ok=True)
    key_path, lock_path = root / ".hmac-key", root / ".hmac-key.lock"
    with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o600), "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        if key_path.is_file():
            secret = key_path.read_text(encoding="utf-8").strip()
            if secret:
                return secret.encode("ascii")
        secret = secrets.token_hex(32)
        _atomic_write_text(key_path, secret + "\n", mode=0o600)
        return secret.encode("ascii")


def _sign_payload(payload: dict[str, object], root: Path) -> str:
    canonical = json.dumps({k: v for k, v in payload.items() if k != "hmac"}, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(_hmac_secret(root), canonical, hashlib.sha256).hexdigest()


def _verify_signed(payload: dict[str, object], root: Path) -> bool:
    sig = payload.get("hmac")
    return isinstance(sig, str) and bool(sig) and hmac.compare_digest(sig, _sign_payload(payload, root))


def _require_main_session() -> None:
    if os.environ.get("JSTACK_SUBAGENT_ID"):
        raise ContractError("子代理不能修改契约锁或 Git 门禁配置；请交给主会话")


def tree(repo: Path | str, *, warn_non_regular: bool = True) -> str:
    """Content id of the working tree, uncommitted changes included (read-only on user index)."""
    repo_p = Path(repo)
    index = os.fsdecode(_run_git(repo_p, "rev-parse", "--git-path", "index").stdout).strip()
    if index and not os.path.isabs(index):
        index = os.path.join(repo_p, index)
    has_index = bool(index) and Path(index).is_file()
    with tempfile.TemporaryDirectory(prefix="jstack-tree-") as scratch:
        target = Path(scratch) / "index"
        if has_index:
            shutil.copyfile(index, target)
        env = {**os.environ, "GIT_INDEX_FILE": str(target)}
        if has_index and _run_git(repo_p, "rev-parse", "--verify", "HEAD", check=False).returncode == 0:
            absent: list[bytes] = []
            sp = _run_git(repo_p, "config", "--bool", "core.sparseCheckout", check=False, env=env)
            if sp.returncode == 0 and sp.stdout.strip() == b"true":
                info = os.fsdecode(_run_git(repo_p, "rev-parse", "--git-path", "info/sparse-checkout", env=env).stdout).strip()
                info_p = Path(info) if os.path.isabs(info) else repo_p / info
                try: patterns = [ln for ln in info_p.read_text(encoding="utf-8").splitlines() if ln]
                except OSError: patterns = []
                cones = {ln.lstrip("/") for ln in patterns if ln.startswith("/") and ln.endswith("/")}
                root_files = "/*" in patterns
                if cones or root_files:
                    def in_cone(p: bytes) -> bool:
                        parts = os.fsdecode(p).split("/")
                        return root_files if len(parts) == 1 else all("/".join(parts[:i]) + "/" in cones for i in range(1, len(parts)))
                    tracked = [e for e in _run_git(repo_p, "ls-tree", "-r", "-z", "--name-only", "HEAD", env=env).stdout.split(b"\0") if e]
                    absent = sorted(p for p in tracked if not os.path.lexists(repo_p / os.fsdecode(p)) and not in_cone(p))
            _run_git(repo_p, "read-tree", "HEAD", env=env)
            if absent:
                _run_git(repo_p, "update-index", "--skip-worktree", "-z", "--stdin", env=env, stdin=b"\0".join(absent) + b"\0")
        skip_paths: list[str] = []
        changed_tracked = _run_git(repo_p, "diff-files", "--name-only", "-z", env=env).stdout.split(b"\0")
        untracked = _run_git(repo_p, "ls-files", "--others", "--exclude-standard", "-z", env=env).stdout.split(b"\0")
        for raw_name, is_untracked in (*((n, False) for n in changed_tracked if n), *((n, True) for n in untracked if n)):
            text_name = os.fsdecode(raw_name)
            try: mode = os.lstat(repo_p / text_name).st_mode
            except OSError: continue
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode)):
                skip_paths.append(text_name)
                if warn_non_regular: print(f"jstack verify: {'跳过非常规未跟踪路径' if is_untracked else '跳过非常规路径'} {text_name}", file=sys.stderr)
            elif is_untracked and stat.S_ISDIR(mode):
                skip_paths.append(text_name.rstrip("/") or text_name)
                if warn_non_regular: print(f"jstack verify: 跳过非常规未跟踪路径 {text_name}", file=sys.stderr)
        add_args = ["add", "-A", "--sparse"] + (["--", ".", *(f":(exclude,literal){p}" for p in skip_paths)] if skip_paths else [])
        _run_git(repo_p, *add_args, env=env)
        return os.fsdecode(_run_git(repo_p, "write-tree", env=env).stdout).strip()


def run_command(repo: Path, command: str, timeout: float) -> tuple[int, bool, int, str]:
    start, timed_out = time.monotonic(), False
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(["bash", "-c", command], cwd=repo, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            status = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try: os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            proc.wait()
            status = 124
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - OUTPUT_TAIL_BYTES))
        tail = output.read(OUTPUT_TAIL_BYTES).decode("utf-8", errors="replace")
    return status, timed_out, round((time.monotonic() - start) * 1000), tail


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    return val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'") else val


def _validate_glob_list(key: str, val: object) -> list[str]:
    if not isinstance(val, list) or not all(isinstance(item, str) and item.strip() for item in val):
        raise ContractError(f"契约字段 {key} 必须是非空字符串数组")
    return [item.strip() for item in val]


def parse_contract_file(contract_path: Path, worktree_root: Path) -> tuple[dict[str, object], str, str]:
    """Fail-closed parser for workspace JSON or Markdown-frontmatter contract files."""
    raw_path = contract_path if contract_path.is_absolute() else (worktree_root / contract_path)
    if raw_path.is_symlink(): raise ContractError(f"契约文件不能是符号链接：{contract_path}")
    if not raw_path.is_file(): raise ContractError(f"契约文件不存在：{contract_path}")
    resolved = raw_path.resolve()
    try: rel_path = resolved.relative_to(worktree_root.resolve()).as_posix()
    except ValueError: raise ContractError(f"契约文件必须位于仓库内：{contract_path}") from None
    content = resolved.read_bytes()
    digest, text = hashlib.sha256(content).hexdigest(), content.decode("utf-8")

    if resolved.suffix.lower() == ".json":
        try: parsed = json.loads(text)
        except json.JSONDecodeError as exc: raise ContractError(f"契约 JSON 格式错误：{exc}") from None
        if not isinstance(parsed, dict): raise ContractError("契约 JSON 顶层必须是对象")
    else:
        lines = text.splitlines()
        if not lines or lines[0].strip() != "---": raise ContractError("Markdown 契约必须以 --- YAML frontmatter 开头")
        end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end_idx is None: raise ContractError("Markdown 契约缺少闭合 --- frontmatter 分隔符")
        parsed, idx, fm_lines = {}, 0, lines[1:end_idx]
        while idx < len(fm_lines):
            line = fm_lines[idx]
            if not line.strip() or line.strip().startswith("#"): idx += 1; continue
            if line[0].isspace(): raise ContractError(f"契约 frontmatter 出现意外缩进行：{line}")
            if ":" not in line: raise ContractError(f"契约 frontmatter 语法无效：{line}")
            key, rest = (p.strip() for p in line.split(":", 1))
            if key not in ALLOWED_CONTRACT_KEYS: raise ContractError(f"契约包含未知字段：{key}")
            if key in parsed: raise ContractError(f"契约字段重复：{key}")
            if not rest:
                if key not in LIST_KEYS: raise ContractError(f"契约标量字段 {key} 不能为空")
                items: list[str] = []
                idx += 1
                while idx < len(fm_lines):
                    sub = fm_lines[idx]
                    if not sub.strip() or sub.strip().startswith("#"): idx += 1; continue
                    if not sub[0].isspace(): break
                    m = re.match(r"^\s+-\s+(.+)$", sub)
                    if not m or not _strip_quotes(m.group(1)): raise ContractError(f"契约列表项格式无效：{sub}")
                    items.append(_strip_quotes(m.group(1))); idx += 1
                parsed[key] = items
                continue
            if key in LIST_KEYS:
                if not rest.startswith("["): raise ContractError(f"契约列表字段 {key} 必须使用 YAML 列表或 JSON 数组")
                try: parsed[key] = _validate_glob_list(key, json.loads(rest))
                except json.JSONDecodeError as exc: raise ContractError(f"契约字段 {key} JSON 数组解析失败：{exc}") from None
            else:
                if rest.startswith(("[", "{")): raise ContractError(f"契约标量字段 {key} 不能是复合结构")
                parsed[key] = _strip_quotes(rest)
            idx += 1

    unknown = set(parsed) - ALLOWED_CONTRACT_KEYS
    if unknown: raise ContractError(f"契约包含未知字段：{', '.join(sorted(unknown))}")
    def _pair(snake: str, camel: str) -> object:
        if snake in parsed and camel in parsed: raise ContractError(f"契约同时声明了 {snake} 和 {camel}")
        return parsed.get(snake, parsed.get(camel))
    allowed = _validate_glob_list("allowed_globs", _pair("allowed_globs", "allowedGlobs") or [])
    forbidden = _validate_glob_list("forbidden_globs", _pair("forbidden_globs", "forbiddenGlobs") or [])
    checks = _validate_glob_list("required_checks", _pair("required_checks", "requiredChecks") or [])
    raw_base, base_override = _pair("base_commit", "baseCommit"), ""
    if raw_base is not None:
        if not isinstance(raw_base, str) or not HEX_SHA_RE.fullmatch(raw_base.strip()): raise ContractError("契约 base_commit 必须是完整 40 或 64 位提交 SHA")
        base_override = raw_base.strip()
    return {"allowedGlobs": allowed, "forbiddenGlobs": forbidden, "requiredChecks": checks, "baseOverride": base_override}, rel_path, digest


def compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a path glob into a segment-aware anchored regex (* does not cross /)."""
    pat = pattern.strip()
    while pat.startswith("./"): pat = pat[2:]
    if not pat: raise ContractError("glob 模式不能为空")
    out, i, n = ["^"], 0, len(pat)
    while i < n:
        if pat[i : i + 2] == "**":
            prev_slash, at_end, next_slash = i > 0 and pat[i - 1] == "/", i + 2 == n, i + 2 < n and pat[i + 2] == "/"
            if prev_slash and next_slash: out.pop(); out.append("(?:/|/.+/)"); i += 3; continue
            if i == 0 and next_slash: out.append("(?:.+/)?"); i += 3; continue
            if prev_slash and at_end: out.pop(); out.append("(?:/.*)"); i += 2; continue
            out.append(".*"); i += 2
        elif pat[i] == "*": out.append("[^/]*"); i += 1
        elif pat[i] == "?": out.append("[^/]"); i += 1
        else: out.append(re.escape(pat[i])); i += 1
    out.append("$")
    return re.compile("".join(out))


def _changed_files_union(worktree_root: Path, base_commit: str) -> set[str]:
    paths: set[str] = set()
    has_head = _run_git(worktree_root, "rev-parse", "--verify", "HEAD", check=False).returncode == 0
    if base_commit:
        cur_tree = tree(worktree_root, warn_non_regular=False)
        cmds: list[tuple[str, ...]] = [
            ("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base_commit),
            ("diff", "--no-renames", "--no-ext-diff", "--name-only", "--cached", "-z", base_commit),
            ("diff-tree", "-r", "--no-renames", "--name-only", "-z", base_commit, cur_tree),
            ("ls-files", "--others", "--exclude-standard", "-z"),
        ]
        if has_head: cmds.append(("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base_commit, "HEAD"))
    else:
        cmds = [("ls-files", "-z"), ("ls-files", "--others", "--exclude-standard", "-z")]
        if has_head: cmds.append(("ls-tree", "-r", "--name-only", "-z", "HEAD"))
    for args in cmds:
        for entry in _run_git(worktree_root, *args).stdout.split(b"\0"):
            if entry: paths.add(os.fsdecode(entry))
    return paths


def _ensure_scratch_excluded(worktree_root: Path, rel_path: str) -> None:
    for prefix in (".jstack/scratch/", ".jstack/run/"):
        if not rel_path.startswith(prefix): continue
        tracked = _run_git(worktree_root, "ls-files", "-z", "--", prefix.rstrip("/"), check=False)
        if tracked.returncode == 0 and tracked.stdout: return
        exclude_path = resolve_git_common_dir(worktree_root) / "info" / "exclude"
        existing = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.exists() else ""
        lines = existing.splitlines()
        if prefix in lines or prefix.rstrip("/") in lines: return
        sep = "" if (not existing or existing.endswith("\n")) else "\n"
        _atomic_write_text(exclude_path, f"{existing}{sep}{prefix}\n", mode=0o644)
        return


def lock_contract(repo: Path | str | None, contract_file: Path | str, *, base_commit: str | None = None, sessions_dir: Path | None = None) -> tuple[Path, dict[str, object]]:
    _require_main_session()
    worktree_root = resolve_worktree_root(repo)
    parsed, rel_path, digest = parse_contract_file(Path(contract_file), worktree_root)
    if base_commit:
        if not HEX_SHA_RE.fullmatch(base_commit): raise ContractError("--base 必须是完整 40 或 64 位提交 SHA")
        resolved_base = base_commit
    elif parsed["baseOverride"]:
        resolved_base = str(parsed["baseOverride"])
    else:
        head = _run_git(worktree_root, "rev-parse", "--verify", "HEAD", check=False)
        resolved_base = os.fsdecode(head.stdout.strip()) if head.returncode == 0 else ""
    if resolved_base:
        cat = _run_git(worktree_root, "cat-file", "-t", resolved_base, check=False)
        if cat.returncode != 0 or cat.stdout.strip() != b"commit": raise ContractError(f"基线提交不存在于当前仓库：{resolved_base}")
    for pat in [*parsed["allowedGlobs"], *parsed["forbiddenGlobs"]]: compile_glob(pat)  # type: ignore[misc]
    root = state_root_dir(sessions_dir)
    payload: dict[str, object] = {
        "schemaVersion": 2, "lockId": f"lock-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}",
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repoRoot": str(worktree_root),
        "baseCommit": resolved_base, "allowedGlobs": parsed["allowedGlobs"], "forbiddenGlobs": parsed["forbiddenGlobs"],
        "requiredChecks": parsed["requiredChecks"], "contractSourceRel": rel_path, "contractDigest": digest,
    }
    payload["hmac"] = _sign_payload(payload, root)
    lock_file = contract_lock_path(worktree_root, sessions_dir)
    _atomic_write_text(lock_file, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    _ensure_scratch_excluded(worktree_root, rel_path)
    return lock_file, payload


def unlock_contract(repo: Path | str | None, *, sessions_dir: Path | None = None) -> bool:
    _require_main_session()
    lock_file = contract_lock_path(resolve_worktree_root(repo), sessions_dir)
    if lock_file.is_file(): lock_file.unlink(); return True
    return False


def enforce_contract(repo: Path | str | None, sessions_dir: Path | None = None) -> dict[str, object] | None:
    """Validate out-of-tree contract signature, source file integrity, and 3-way -z file scope."""
    worktree_root = resolve_worktree_root(repo)
    root, lock_file = state_root_dir(sessions_dir), contract_lock_path(worktree_root, sessions_dir)
    if not lock_file.is_file(): return None
    try: lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): raise ContractError("CONTRACT_TAMPERED: 仓外契约锁文件损坏") from None
    if not isinstance(lock_data, dict) or not _verify_signed(lock_data, root):
        raise ContractError("CONTRACT_TAMPERED: 仓外契约锁签名校验失败")
    source_rel, expected_digest = lock_data.get("contractSourceRel"), lock_data.get("contractDigest")
    if isinstance(source_rel, str) and source_rel:
        src_path = worktree_root / source_rel
        if src_path.is_symlink() or not src_path.is_file(): raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件缺失或被替换：{source_rel}")
        try: src_path.resolve().relative_to(worktree_root)
        except ValueError: raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件越界：{source_rel}") from None
        if hashlib.sha256(src_path.read_bytes()).hexdigest() != expected_digest: raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件锁定后被修改：{source_rel}")
    allowed_re, forbidden_re = [compile_glob(p) for p in (lock_data.get("allowedGlobs") or [])], [compile_glob(p) for p in (lock_data.get("forbiddenGlobs") or [])]
    for rel in sorted(_changed_files_union(worktree_root, str(lock_data.get("baseCommit") or ""))):
        if rel == source_rel and rel.startswith(".jstack/"): continue
        if any(rx.match(rel) for rx in forbidden_re): raise ContractError(f"SCOPE_VIOLATION: 路径 {rel} 命中 forbidden_globs")
        if not rel.startswith(".jstack/") and allowed_re and not any(rx.match(rel) for rx in allowed_re): raise ContractError(f"SCOPE_VIOLATION: 路径 {rel} 超出 allowed_globs 允许范围")
    return lock_data


def _mandatory_commands(worktree_root: Path, lock_data: dict[str, object] | None, extra_commands: Iterable[str] = ()) -> tuple[list[tuple[str, float]], set[str], bool]:
    cmds, seen, required_set, timeout_s = [], set(), set(), 600.0
    try: cfg = config.verify_settings(worktree_root)
    except ValueError as exc: raise ContractError(str(exc)) from None
    if cfg is not None:
        cmd, timeout_s = cfg; cmds.append((cmd, timeout_s)); seen.add(cmd); required_set.add(cmd)
    if lock_data is not None:
        for req_cmd in lock_data.get("requiredChecks") or []:  # type: ignore[union-attr]
            if isinstance(req_cmd, str) and req_cmd.strip():
                required_set.add(req_cmd)
                if req_cmd not in seen: cmds.append((req_cmd, timeout_s)); seen.add(req_cmd)
    for extra in extra_commands:
        if extra.strip() and extra not in seen: cmds.append((extra, timeout_s)); seen.add(extra)
    return cmds, required_set, cfg is not None


def _issue_receipt(worktree_root: Path, records: list[dict[str, object]], tree_sha: str, lock_data: dict[str, object] | None, sessions_dir: Path | None) -> tuple[Path, dict[str, object]]:
    root, rdir = state_root_dir(sessions_dir), receipt_directory(worktree_root, sessions_dir)
    payload: dict[str, object] = {
        "schemaVersion": 2, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repoRoot": str(worktree_root),
        "treeSha": tree_sha, "contractLockId": lock_data.get("lockId") if lock_data else None, "commands": records,
    }
    payload["hmac"] = _sign_payload(payload, root)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(rdir / f"{tree_sha}.json", serialized, mode=0o600)
    latest_file = rdir / "latest.json"
    _atomic_write_text(latest_file, serialized, mode=0o600)
    (rdir / "last-fail.json").unlink(missing_ok=True)
    return latest_file, payload


def _check_verify_cache(rdir: Path, root: Path, pre_tree: str, expected_lock_id: object, cmd_names: list[str]) -> tuple[int, str, dict[str, object] | None] | None:
    latest_path, fail_path = rdir / "latest.json", rdir / "last-fail.json"
    if latest_path.is_file():
        try: cached = json.loads(latest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): cached = None
        if isinstance(cached, dict) and cached.get("treeSha") == pre_tree:
            if not _verify_signed(cached, root): raise ContractError("验证回执 HMAC 签名无效（疑似被篡改）")
            passed = {it.get("cmd") for it in (cached.get("commands") or []) if isinstance(it, dict) and it.get("exitCode") == 0}
            if cached.get("contractLockId") == expected_lock_id and set(cmd_names) <= passed:
                return 0, f"jstack: 已签发 tree receipt ({pre_tree[:12]}) -> {latest_path}", cached
    if fail_path.is_file():
        try: fcached = json.loads(fail_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): fcached = None
        if isinstance(fcached, dict) and fcached.get("treeSha") == pre_tree and fcached.get("contractLockId") == expected_lock_id and fcached.get("cmds") == cmd_names:
            return 1, str(fcached.get("message") or "验证命令失败"), None
    return None


def run_verify(repo: Path | str | None, *, extra_commands: Iterable[str] = (), sessions_dir: Path | None = None, mode: str = "wait", verify_required: bool = False) -> tuple[int, str, dict[str, object] | None]:
    """Single-track verification runner: executes required checks and issues tree receipt."""
    worktree_root = resolve_worktree_root(repo)
    root, rdir = state_root_dir(sessions_dir), receipt_directory(worktree_root, sessions_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    with (rdir / ".verify.lock").open("ab") as lock_file:
        try: fcntl.flock(lock_file, fcntl.LOCK_EX | (fcntl.LOCK_NB if mode == "worker" else 0))
        except BlockingIOError: return 1, PENDING, None
        lock_data = enforce_contract(worktree_root, sessions_dir)
        cmds, _, has_cfg = _mandatory_commands(worktree_root, lock_data, extra_commands)
        if verify_required and not has_cfg: raise ContractError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
        if not cmds: return NO_COMMAND, "", None
        pre_tree, expected_lock_id, cmd_names = tree(worktree_root, warn_non_regular=True), lock_data.get("lockId") if lock_data else None, [c for c, _ in cmds]
        if mode != "retry":
            hit = _check_verify_cache(rdir, root, pre_tree, expected_lock_id, cmd_names)
            if hit is not None: return hit
        records: list[dict[str, object]] = []
        for cmd, timeout_s in cmds:
            status, timed_out, duration_ms, tail = run_command(worktree_root, cmd, timeout_s)
            if status != 0:
                detail = "超时" if timed_out else f"退出码 {status}"
                clean_tail = re.sub(r"[\x00-\x1f\x7f]", " ", tail).strip()
                msg = f"验证命令失败（{detail}）：{cmd}" + (f"\n{clean_tail}" if clean_tail else "")
                fail_doc = {"treeSha": pre_tree, "contractLockId": expected_lock_id, "cmds": cmd_names, "cmd": cmd, "exitCode": status, "timedOut": timed_out, "durationMs": duration_ms, "outputTail": tail, "message": msg}
                _atomic_write_text(rdir / "last-fail.json", json.dumps(fail_doc, ensure_ascii=False) + "\n", mode=0o600)
                return 1, msg, None
            records.append({"cmd": cmd, "exitCode": 0, "durationMs": duration_ms, "outputTail": "\n".join(tail.splitlines()[-15:])})
        enforce_contract(worktree_root, sessions_dir)
        post_tree = tree(worktree_root, warn_non_regular=False)
        if post_tree != pre_tree: raise ContractError("验证期间 Git 工作区发生变化，请在当前版本重新验证")
        rpath, receipt = _issue_receipt(worktree_root, records, post_tree, lock_data, sessions_dir)
        return 0, f"jstack: 已签发 tree receipt ({post_tree[:12]}) -> {rpath}", receipt


def run_verify_stop(repo: Path | str | None, *, sessions_dir: Path | None = None, verify_required: bool = False) -> tuple[int, str]:
    """Run verify for Stop hook with a 4-second timeout before detaching background worker."""
    worktree_root = resolve_worktree_root(repo)
    root, lock_data = state_root_dir(sessions_dir), enforce_contract(worktree_root, sessions_dir)
    cmds, _, has_cfg = _mandatory_commands(worktree_root, lock_data)
    if verify_required and not has_cfg: raise ContractError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
    if not cmds: return NO_COMMAND, ""
    rdir = receipt_directory(worktree_root, sessions_dir)
    if (rdir / "latest.json").is_file() or (rdir / "last-fail.json").is_file():
        hit = _check_verify_cache(rdir, root, tree(worktree_root, warn_non_regular=False), lock_data.get("lockId") if lock_data else None, [c for c, _ in cmds])
        if hit is not None: return hit[0], hit[1]
    cmd = [sys.executable, "-IB", __file__, "_verify-worker", "--repo", str(worktree_root)]
    if sessions_dir is not None: cmd.extend(["--sessions-dir", str(sessions_dir)])
    if verify_required: cmd.append("--verify-required")
    with tempfile.TemporaryFile() as feedback:
        worker = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=feedback, stderr=subprocess.STDOUT, start_new_session=True)
        try: rc = worker.wait(timeout=STOP_WAIT_SECONDS)
        except subprocess.TimeoutExpired: return 1, PENDING
        feedback.seek(0)
        return rc, feedback.read().decode("utf-8", errors="replace")


def verify_and_issue(repo: Path | str | None, extra_commands: list[str] | None = None, *, sessions_dir: Path | None = None) -> tuple[Path, dict[str, object]]:
    rc, msg, receipt = run_verify(repo, extra_commands=extra_commands or [], sessions_dir=sessions_dir, mode="retry")
    if rc == NO_COMMAND: raise ContractError("未配置 verify.command 或契约 required_checks，也未在 -- 后传入验证命令")
    if rc != 0 or receipt is None: raise ContractError(msg or "验证命令失败")
    return receipt_directory(resolve_worktree_root(repo), sessions_dir) / "latest.json", receipt


def check_receipt(repo: Path | str | None, *, pre_push: bool = False, stdin_lines: Iterable[str] | None = None, sessions_dir: Path | None = None) -> dict[str, object] | None:
    worktree_root = resolve_worktree_root(repo)
    root, lock_data = state_root_dir(sessions_dir), enforce_contract(worktree_root, sessions_dir)
    _, required_cmds, _ = _mandatory_commands(worktree_root, lock_data)
    pushed_shas: list[str] = []
    if pre_push:
        for line in list(sys.stdin if stdin_lines is None else stdin_lines):
            parts = line.strip().split()
            if len(parts) == 4 and parts[1] not in ZERO_OIDS and not parts[0].startswith("refs/tags/") and not parts[2].startswith("refs/tags/"):
                pushed_shas.append(parts[1])
        if not pushed_shas: return None
    latest_path = receipt_directory(worktree_root, sessions_dir) / "latest.json"
    if not latest_path.is_file(): raise ContractError("缺少树哈希验证回执；请先运行 `jstack verify`")
    try: receipt = json.loads(latest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): raise ContractError("验证回执文件损坏") from None
    if not isinstance(receipt, dict) or not _verify_signed(receipt, root): raise ContractError("验证回执 HMAC 签名无效（疑似被篡改）")
    receipt_tree = str(receipt.get("treeSha") or "")
    if not receipt_tree: raise ContractError("验证回执缺少 treeSha")
    passed = {it.get("cmd") for it in (receipt.get("commands") or []) if isinstance(it, dict) and it.get("exitCode") == 0 and isinstance(it.get("cmd"), str)}
    missing_cmds = sorted(required_cmds - passed)
    if missing_cmds: raise ContractError(f"验证回执缺少必检命令：{', '.join(missing_cmds)}")
    current_tree = tree(worktree_root, warn_non_regular=False)
    if current_tree != receipt_tree:
        raise ContractError(f"工作区内容在最后一次验证后已变动（receipt={receipt_tree[:12]} != current={current_tree[:12]}）；请重跑 `jstack verify`")
    for sha in pushed_shas:
        pushed_tree = os.fsdecode(_run_git(worktree_root, "rev-parse", f"{sha}^{{tree}}").stdout).strip()
        if pushed_tree != receipt_tree:
            raise ContractError(f"待推送提交 {sha[:12]} 的树摘要（{pushed_tree[:12]}）与已验证工作树（{receipt_tree[:12]}）不一致；请先提交最新改动或重新验证")
    ts_str = receipt.get("timestamp")
    if isinstance(ts_str, str) and ts_str:
        try:
            if time.time() - float(calendar.timegm(time.strptime(ts_str, "%Y-%m-%dT%H:%M:%SZ"))) > STALE_HINT_SECONDS:
                print("jstack: 提示——当前 tree receipt 生成已超过 24 小时（内容树哈希仍匹配）", file=sys.stderr)
        except ValueError: pass
    return receipt


def _pre_push_hook(repo: Path | str | None, action: str) -> str:
    hook_path = resolve_git_common_dir(resolve_worktree_root(repo)) / "hooks" / "pre-push"
    if action == "status":
        if not hook_path.exists(): return "uninstalled"
        cur = hook_path.read_text(encoding="utf-8", errors="replace")
        return "installed" if (BEGIN_MARKER in cur and END_MARKER in cur) else "unmanaged"
    _require_main_session()
    if hook_path.is_symlink(): raise ContractError(f"pre-push hook 不能是符号链接：{hook_path}")
    if action == "uninstall":
        if not hook_path.exists(): return "jstack: 未安装 pre-push 门禁"
        cur = hook_path.read_text(encoding="utf-8", errors="replace")
        if BEGIN_MARKER not in cur or END_MARKER not in cur: raise ContractError(f"pre-push hook 非 jstack 管理，拒绝移除：{hook_path}")
        hook_path.unlink()
        return "jstack: 已卸载 jstack pre-push 门禁"
    quoted = str(Path(__file__).resolve()).replace("'", "'\"'\"'")
    expected = (
        f"#!/usr/bin/env bash\nset -eu\n{BEGIN_MARKER}\nwt_root=$(git rev-parse --show-toplevel)\n"
        'vendor_script="$wt_root/.jstack/vendor/plugins/flow/skills/route/contract.py"\n'
        f"fallback_script='{quoted}'\n"
        'if [ -f "$vendor_script" ]; then\n  exec python3 -sEB "$vendor_script" check-receipt --repo "$wt_root" --pre-push\nfi\n'
        'exec python3 -sEB "$fallback_script" check-receipt --repo "$wt_root" --pre-push\n' + END_MARKER + "\n"
    )
    if hook_path.exists():
        cur = hook_path.read_text(encoding="utf-8", errors="replace")
        if BEGIN_MARKER not in cur or END_MARKER not in cur: raise ContractError(f"已存在非 jstack 管理的 pre-push hook：{hook_path}；请先备份或手动集成")
        if cur == expected: os.chmod(hook_path, 0o755); return f"jstack: 已安装 pre-push 门禁 -> {hook_path}"
    _atomic_write_text(hook_path, expected, mode=0o755)
    return f"jstack: 已安装 pre-push 门禁 -> {hook_path}"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="contract.py", description="jstack 仓外契约锁与树哈希回执门禁")
    sub = parser.add_subparsers(dest="top", required=True)
    pc = sub.add_parser("contract", help="管理仓外契约锁与范围校验")
    csub = pc.add_subparsers(dest="action", required=True)
    p_lock = csub.add_parser("lock"); p_lock.add_argument("contract_file"); p_lock.add_argument("--repo", default=""); p_lock.add_argument("--base", default="")
    csub.add_parser("unlock").add_argument("--repo", default="")
    p_cs = csub.add_parser("status"); p_cs.add_argument("--repo", default=""); p_cs.add_argument("--json", action="store_true")
    csub.add_parser("check").add_argument("--repo", default="")
    pv = sub.add_parser("verify"); pv.add_argument("--repo", default=""); pv.add_argument("--retry", action="store_true"); pv.add_argument("cmd", nargs=argparse.REMAINDER)
    pcr = sub.add_parser("check-receipt"); pcr.add_argument("--repo", default=""); pcr.add_argument("--pre-push", action="store_true")
    pp = sub.add_parser("pre-push"); psub = pp.add_subparsers(dest="action", required=True)
    for act in ("install", "uninstall", "status"): psub.add_parser(act).add_argument("--repo", default="")
    sub.add_parser("tree").add_argument("repo")
    pw = sub.add_parser("_verify-worker"); pw.add_argument("--repo", required=True); pw.add_argument("--sessions-dir", default=""); pw.add_argument("--verify-required", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.top == "contract":
            repo = args.repo or None
            if args.action == "lock": lf, p = lock_contract(repo, args.contract_file, base_commit=args.base or None); print(f"jstack: 已锁定仓外契约 {p['lockId']} -> {lf}")
            elif args.action == "unlock": print("jstack: 已移除仓外契约锁" if unlock_contract(repo) else "jstack: 当前工作树没有契约锁")
            elif args.action == "status":
                lp = contract_lock_path(resolve_worktree_root(repo))
                if not lp.is_file(): print(json.dumps({"locked": False}, ensure_ascii=False) if args.json else "none")
                else: data = json.loads(lp.read_text(encoding="utf-8")); print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else f"{data['lockId']} ({lp})")
            elif args.action == "check":
                data = enforce_contract(repo); print(f"jstack: 契约范围校验通过（{data['lockId']}）" if data else "jstack: 当前工作树无契约锁")
        elif args.top == "verify":
            raw_cmd = list(args.cmd[1:] if args.cmd and args.cmd[0] == "--" else args.cmd)
            extra = [raw_cmd[0] if len(raw_cmd) == 1 else shlex.join(raw_cmd)] if raw_cmd else []
            rc, msg, _ = run_verify(args.repo or None, extra_commands=extra, mode="retry" if args.retry else "wait")
            if rc == NO_COMMAND: raise ContractError("未配置 verify.command 或契约 required_checks，也未在 -- 后传入验证命令")
            if rc != 0: raise ContractError(msg or "验证命令失败")
            print(msg)
        elif args.top == "_verify-worker":
            rc, msg, _ = run_verify(args.repo, sessions_dir=Path(args.sessions_dir) if args.sessions_dir else None, mode="worker", verify_required=args.verify_required)
            if msg and rc != 0: print(msg)
            return rc
        elif args.top == "tree": print(tree(Path(args.repo).resolve()))
        elif args.top == "check-receipt":
            res = check_receipt(args.repo or None, pre_push=args.pre_push)
            print("jstack: pre-push 门禁放行（无分支树变更）" if res is None else f"jstack: tree receipt 校验通过 ({str(res['treeSha'])[:12]})")
        elif args.top == "pre-push": print(_pre_push_hook(args.repo or None, args.action))
        return 0
    except ContractError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
