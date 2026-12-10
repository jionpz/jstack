#!/usr/bin/env python3
"""Out-of-tree contract lock, NUL-delimited scope checks, and single-track tree receipts."""
from __future__ import annotations

import argparse, calendar, fcntl, hashlib, hmac, json, os, re, secrets, shlex, shutil, signal, stat, subprocess, sys, tempfile, time
from contextlib import nullcontext
from pathlib import Path
from typing import Iterable

_ROUTE_DIR = str(Path(__file__).resolve().parent)
if _ROUTE_DIR not in sys.path: sys.path.insert(0, _ROUTE_DIR)
import config  # noqa: E402

NO_COMMAND, STOP_WAIT_SECONDS, OUTPUT_TAIL_BYTES, STALE_HINT_SECONDS = 10, 4, 2048, 86400
PENDING = "验证命令仍在运行。请运行 stage.sh verify 等待结果，完成前保留当前阶段记录。"
HEX_SHA_RE, ZERO_OIDS = re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$"), {"0" * 40, "0" * 64}
LIST_KEYS = {"allowed_globs", "allowedGlobs", "forbidden_globs", "forbiddenGlobs", "required_checks", "requiredChecks"}
ALLOWED_CONTRACT_KEYS = LIST_KEYS | {"contract_version", "mode", "created_at", "base_commit", "baseCommit"}
BEGIN_MARKER, END_MARKER = "# BEGIN jstack:pre-push", "# END jstack:pre-push"
MANAGED_HOOK_TAG = "# jstack-managed-hook"
POSIX_SHEBANG_RE = re.compile(r"^#!\s*(?:/usr/bin/env(?:\s+-[A-Za-z]+)*\s+(?:ba)?sh|(?:/bin|/usr/bin)/(?:ba)?sh)(?:\s+.*)?$")
TREE_BOUNDARIES = ("canonical_git_tree_only", "ignored_files_excluded", "git_filters_apply", "sparse_cone_unmaterialized_from_head", "submodules_tracked_by_gitlink", "non_regular_files_skipped", "concurrent_mutation_detected_post_run", "external_env_not_hashed")
class ContractError(Exception): pass
sessions_directory = lambda sessions_dir=None: (sessions_dir if sessions_dir is not None else config.state_directory()).resolve()
state_root_dir = lambda sessions_dir=None: (sdir.parent if (sdir := sessions_directory(sessions_dir)).parent != sdir else sdir)
def _run_git(repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try: proc = subprocess.run(["git", "--no-optional-locks", *args], cwd=repo, env=env, input=stdin or b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    except OSError as exc: raise ContractError(f"无法执行 git：{exc}") from None
    if check and proc.returncode != 0: raise ContractError(f"git {' '.join(args)} 失败：{proc.stderr.decode('utf-8', errors='replace').strip() or proc.returncode}")
    return proc
def resolve_worktree_root(repo: Path | str | None = None) -> Path:
    base = Path(repo or os.environ.get("JSTACK_REPO") or os.getcwd())
    if not base.is_dir(): raise ContractError(f"任务仓库不存在：{base}")
    return Path(os.fsdecode(_run_git(base.resolve(), "rev-parse", "--show-toplevel").stdout.rstrip(b"\r\n"))).resolve()
def resolve_git_common_dir(wroot: Path) -> Path:
    raw = Path(os.fsdecode(_run_git(wroot, "rev-parse", "--git-common-dir").stdout.rstrip(b"\r\n")))
    return raw.resolve() if raw.is_absolute() else (wroot / raw).resolve()
worktree_id = lambda wroot: hashlib.sha256(os.fsencode(str(wroot.resolve()))).hexdigest()[:24]
contract_lock_path = lambda wroot, sdir=None: state_root_dir(sdir) / "contracts" / f"{worktree_id(wroot)}.json"
receipt_directory = lambda wroot, sdir=None: state_root_dir(sdir) / "receipts" / worktree_id(wroot)
def _hmac_secret(root: Path, *, create: bool = True) -> bytes | None:
    kp = root / ".hmac-key"
    if not create:
        try: return sec.encode("ascii") if (sec := kp.read_text(encoding="utf-8").strip() if kp.is_file() else "") else None
        except OSError: return None
    with config.locked(root / ".hmac-key.lock"):
        if kp.is_file() and (sec := kp.read_text(encoding="utf-8").strip()): return sec.encode("ascii")
        sec = secrets.token_hex(32); config.atomic_write(kp, sec + "\n", mode=0o600); return sec.encode("ascii")
def _sign_payload(payload: dict[str, object], root: Path) -> str:
    sec = _hmac_secret(root, create=True); assert sec is not None
    return hmac.new(sec, json.dumps({k: v for k, v in payload.items() if k != "hmac"}, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8"), hashlib.sha256).hexdigest()
def _verify_signed(payload: dict[str, object], root: Path) -> bool:
    sig, sec = payload.get("hmac"), _hmac_secret(root, create=False)
    if not isinstance(sig, str) or not re.fullmatch(r"[0-9a-f]{64}", sig) or sec is None: return False
    expected = hmac.new(sec, json.dumps({k: v for k, v in payload.items() if k != "hmac"}, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)
def _require_main_session() -> None:
    if os.environ.get("JSTACK_SUBAGENT_ID"): raise ContractError("子代理不能修改契约锁或 Git 门禁配置；请交给主会话")
def _compute_tree(repo_p: Path, scratch: Path, *, warn_non_regular: bool = True) -> tuple[str, dict[str, str]]:
    index = os.fsdecode(_run_git(repo_p, "rev-parse", "--git-path", "index").stdout).strip()
    if index and not os.path.isabs(index): index = os.path.join(repo_p, index)
    has_index = bool(index) and Path(index).is_file()
    target, scratch_obj = scratch / "index", scratch / "objects"
    scratch_obj.mkdir(exist_ok=True)
    if has_index: shutil.copyfile(index, target)
    real_obj = resolve_git_common_dir(repo_p) / "objects"
    alts = [p for p in (os.environ.get("GIT_OBJECT_DIRECTORY"), str(real_obj), os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")) if p]
    env = {**os.environ, "GIT_INDEX_FILE": str(target), "GIT_OBJECT_DIRECTORY": str(scratch_obj), "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.pathsep.join(alts)}
    if has_index and _run_git(repo_p, "rev-parse", "--verify", "HEAD", check=False).returncode == 0:
        absent: list[bytes] = []
        if _run_git(repo_p, "config", "--bool", "core.sparseCheckout", check=False, env=env).stdout.strip() == b"true":
            info = os.fsdecode(_run_git(repo_p, "rev-parse", "--git-path", "info/sparse-checkout", env=env).stdout).strip()
            info_p = Path(info) if os.path.isabs(info) else repo_p / info
            try: pats = [ln for ln in info_p.read_text(encoding="utf-8").splitlines() if ln]
            except OSError: pats = []
            cones, root_f = {ln.lstrip("/") for ln in pats if ln.startswith("/") and ln.endswith("/")}, "/*" in pats
            if cones or root_f:
                in_cone = lambda p: (parts := os.fsdecode(p).split("/")) and (root_f if len(parts) == 1 else all("/".join(parts[:i]) + "/" in cones for i in range(1, len(parts))))
                absent = sorted(p for p in _run_git(repo_p, "ls-tree", "-r", "-z", "--name-only", "HEAD", env=env).stdout.split(b"\0") if p and not os.path.lexists(repo_p / os.fsdecode(p)) and not in_cone(p))
        _run_git(repo_p, "read-tree", "HEAD", env=env)
        if absent: _run_git(repo_p, "update-index", "--skip-worktree", "-z", "--stdin", env=env, stdin=b"\0".join(absent) + b"\0")
    skip: list[str] = []
    changed_t = _run_git(repo_p, "diff-files", "--name-only", "-z", env=env).stdout.split(b"\0")
    untracked = _run_git(repo_p, "ls-files", "--others", "--exclude-standard", "-z", env=env).stdout.split(b"\0")
    for raw_n, is_u in (*((n, False) for n in changed_t if n), *((n, True) for n in untracked if n)):
        txt = os.fsdecode(raw_n)
        try: mode = os.lstat(repo_p / txt).st_mode
        except OSError: continue
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode)) or (is_u and stat.S_ISDIR(mode)):
            skip.append((txt.rstrip("/") or txt) if is_u and stat.S_ISDIR(mode) else txt)
            if warn_non_regular: print(f"jstack verify: {'跳过非常规未跟踪路径' if is_u else '跳过非常规路径'} {txt}", file=sys.stderr)
    add_args = ["add", "-A", "--sparse"] + (["--", ".", *(f":(exclude,literal){p}" for p in skip)] if skip else [])
    _run_git(repo_p, *add_args, env=env)
    if skip:
        _run_git(repo_p, "rm", "--cached", "--ignore-unmatch", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", env=env, stdin=b"\0".join(os.fsencode(p) for p in skip) + b"\0")
    return os.fsdecode(_run_git(repo_p, "write-tree", env=env).stdout).strip(), env
def tree(repo: Path | str, *, warn_non_regular: bool = True) -> str:
    """Content id of the working tree, uncommitted changes included (read-only on user index & objects)."""
    repo_p = Path(repo)
    with tempfile.TemporaryDirectory(prefix="jstack-tree-") as scratch:
        return _compute_tree(repo_p, Path(scratch), warn_non_regular=warn_non_regular)[0]
def run_command(repo: Path, command: str, timeout: float) -> tuple[int, bool, int, str]:
    start, timed_out = time.monotonic(), False
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(["bash", "-c", command], cwd=repo, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try: status = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try: os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            proc.wait(); status = 124
        output.seek(max(0, output.seek(0, os.SEEK_END) - OUTPUT_TAIL_BYTES))
        return status, timed_out, round((time.monotonic() - start) * 1000), output.read(OUTPUT_TAIL_BYTES).decode("utf-8", errors="replace")
def _strip_quotes(raw: str) -> str:
    val = raw.strip(); return val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'") else val
def _validate_glob_list(key: str, val: object) -> list[str]:
    if not isinstance(val, list) or not all(isinstance(i, str) and i.strip() for i in val): raise ContractError(f"契约字段 {key} 必须是非空字符串数组")
    return [i.strip() for i in val]
def parse_contract_file(contract_path: Path, wroot: Path) -> tuple[dict[str, object], str, str]:
    raw_p = contract_path if contract_path.is_absolute() else (wroot / contract_path)
    if raw_p.is_symlink(): raise ContractError(f"契约文件不能是符号链接：{contract_path}")
    if not raw_p.is_file(): raise ContractError(f"契约文件不存在：{contract_path}")
    resolved = raw_p.resolve()
    try: rel_path = resolved.relative_to(wroot.resolve()).as_posix()
    except ValueError: raise ContractError(f"契约文件必须位于仓库内：{contract_path}") from None
    content = resolved.read_bytes(); digest, text = hashlib.sha256(content).hexdigest(), content.decode("utf-8")
    if resolved.suffix.lower() == ".json":
        try: parsed = json.loads(text)
        except json.JSONDecodeError as exc: raise ContractError(f"契约 JSON 格式错误：{exc}") from None
        if not isinstance(parsed, dict): raise ContractError("契约 JSON 顶层必须是对象")
    else:
        lines = text.splitlines()
        if not lines or lines[0].strip() != "---": raise ContractError("Markdown 契约必须以 --- YAML frontmatter 开头")
        if (end_idx := next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)) is None: raise ContractError("Markdown 契约缺少闭合 --- frontmatter 分隔符")
        parsed, idx, fm = {}, 0, lines[1:end_idx]
        while idx < len(fm):
            line = fm[idx]
            if not line.strip() or line.strip().startswith("#"): idx += 1; continue
            if line[0].isspace(): raise ContractError(f"契约 frontmatter 出现意外缩进行：{line}")
            if ":" not in line: raise ContractError(f"契约 frontmatter 语法无效：{line}")
            key, rest = (p.strip() for p in line.split(":", 1))
            if key not in ALLOWED_CONTRACT_KEYS: raise ContractError(f"契约包含未知字段：{key}")
            if key in parsed: raise ContractError(f"契约字段重复：{key}")
            if not rest:
                if key not in LIST_KEYS: raise ContractError(f"契约标量字段 {key} 不能为空")
                items, idx = [], idx + 1
                while idx < len(fm):
                    sub = fm[idx]
                    if not sub.strip() or sub.strip().startswith("#"): idx += 1; continue
                    if not sub[0].isspace(): break
                    if not (m := re.match(r"^\s+-\s+(.+)$", sub)) or not _strip_quotes(m.group(1)): raise ContractError(f"契约列表项格式无效：{sub}")
                    items.append(_strip_quotes(m.group(1))); idx += 1
                parsed[key] = items; continue
            if key in LIST_KEYS:
                if not rest.startswith("["): raise ContractError(f"契约列表字段 {key} 必须使用 YAML 列表或 JSON 数组")
                try: parsed[key] = _validate_glob_list(key, json.loads(rest))
                except json.JSONDecodeError as exc: raise ContractError(f"契约字段 {key} JSON 数组解析失败：{exc}") from None
            else:
                if rest.startswith(("[", "{")): raise ContractError(f"契约标量字段 {key} 不能是复合结构")
                parsed[key] = _strip_quotes(rest)
            idx += 1
    if unknown := set(parsed) - ALLOWED_CONTRACT_KEYS: raise ContractError(f"契约包含未知字段：{', '.join(sorted(unknown))}")
    def _pair(sn: str, cm: str):
        if sn in parsed and cm in parsed: raise ContractError(f"契约同时声明了 {sn} 和 {cm}")
        return parsed.get(sn, parsed.get(cm))
    raw_base, base_ov = _pair("base_commit", "baseCommit"), ""
    if raw_base is not None:
        if not isinstance(raw_base, str) or not HEX_SHA_RE.fullmatch(raw_base.strip()): raise ContractError("契约 base_commit 必须是完整 40 或 64 位提交 SHA")
        base_ov = raw_base.strip()
    return {k: _validate_glob_list(sn, _pair(sn, k) or []) for k, sn in (("allowedGlobs", "allowed_globs"), ("forbiddenGlobs", "forbidden_globs"), ("requiredChecks", "required_checks"))} | {"baseOverride": base_ov}, rel_path, digest
def compile_glob(pattern: str) -> re.Pattern[str]:
    pat = pattern.strip()
    while pat.startswith("./"): pat = pat[2:]
    if not pat: raise ContractError("glob 模式不能为空")
    out, i, n = ["^"], 0, len(pat)
    while i < n:
        if pat[i : i + 2] == "**":
            ps, end, ns = i > 0 and pat[i - 1] == "/", i + 2 == n, i + 2 < n and pat[i + 2] == "/"
            if ps and ns: out.pop(); out.append("(?:/|/.+/)"); i += 3; continue
            if i == 0 and ns: out.append("(?:.+/)?"); i += 3; continue
            if ps and end: out.pop(); out.append("(?:/.*)"); i += 2; continue
            out.append(".*"); i += 2
        elif pat[i] in ("*", "?"): out.append("[^/]*" if pat[i] == "*" else "[^/]"); i += 1
        else: out.append(re.escape(pat[i])); i += 1
    return re.compile("".join(out) + "$")
def _changed_files_union(wroot: Path, base: str) -> set[str]:
    has_head = _run_git(wroot, "rev-parse", "--verify", "HEAD", check=False).returncode == 0
    if not base:
        cmds = [("ls-files", "-z"), ("ls-files", "--others", "--exclude-standard", "-z")] + ([("ls-tree", "-r", "--name-only", "-z", "HEAD")] if has_head else [])
        return {os.fsdecode(e) for args in cmds for e in _run_git(wroot, *args).stdout.split(b"\0") if e}
    with tempfile.TemporaryDirectory(prefix="jstack-union-") as scratch:
        tsha, tenv = _compute_tree(wroot, Path(scratch), warn_non_regular=False)
        cmds: list[tuple[str, ...]] = [("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base), ("diff", "--no-renames", "--no-ext-diff", "--name-only", "--cached", "-z", base), ("diff-tree", "-r", "--no-renames", "--name-only", "-z", base, tsha), ("ls-files", "--others", "--exclude-standard", "-z")]
        if has_head: cmds.append(("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base, "HEAD"))
        return {os.fsdecode(e) for args in cmds for e in _run_git(wroot, *args, env=tenv).stdout.split(b"\0") if e}
def policy_id(lock: dict[str, object] | None) -> str | None:
    if not lock: return None
    fields = ("baseCommit", "contractSourceRel", "contractDigest", "allowedGlobs", "forbiddenGlobs", "requiredChecks")
    return hashlib.sha256(json.dumps([lock.get(k) for k in fields], ensure_ascii=True).encode()).hexdigest()
def check_rebound_policy(data: dict[str, object], repo: Path, lock: dict[str, object] | None) -> None:
    if not data.get("worktree_rebound"): return
    if any(Path(str(data.get(key) or repo)).resolve() != repo.resolve() for key in ("repo", "worktree", "verify_repo")):
        raise ContractError("VERIFY_CONFIG_ERROR: 验证目录与任务当前绑定的工作树不符")
    if data.get("contract_policy") and data["contract_policy"] != policy_id(lock):
        raise ContractError("CONTRACT_TAMPERED: 目标工作树的契约锁已变更或缺失")
    if data.get("verify_policy"):
        try: settings = config.verify_settings(repo)
        except ValueError as exc: raise ContractError(f"VERIFY_CONFIG_ERROR: {exc}") from None
        if not settings or config.verify_command_id(settings) != data["verify_policy"] or settings[1] != data.get("verify_timeout"):
            raise ContractError("VERIFY_CONFIG_ERROR: 目标工作树的 verify.command 或 timeout_s 与原任务不符")
def check_task_receipt_policy(data: dict[str, object], receipt: dict[str, object] | None) -> None:
    if (not receipt or (data.get("verify_policy") and (receipt.get("verifyCommandId"), receipt.get("verifyTimeout")) != (data["verify_policy"], data.get("verify_timeout")))
            or (data.get("contract_policy") and receipt.get("contractPolicyId") != data["contract_policy"])):
        raise ContractError("VERIFY_CONFIG_ERROR: 回执未证明使用了原任务的验证策略")
def _update_contract_lock(wroot: Path, payload: dict[str, object] | None, sdir: Path | None, session_id: str | None) -> tuple[Path, bool]:
    sid = session_id if session_id is not None else next((os.environ[k] for k in config.SESSION_ENV_ORDER if os.environ.get(k)), "")
    sf, path = (sessions_directory(sdir) / sid if config.safe_id(sid) else None), contract_lock_path(wroot, sdir)
    # Session before worktree: serialize action against takeover and other worktree lock writers.
    with (config.locked(sf.with_name(sf.name + ".lock")) if sf is not None else nullcontext()), config.locked(path.with_suffix(".lock")):
        d = config.load_state(sf) if sf is not None else None
        if not d or d.get("repo") != str(wroot):
            if session_id is not None: raise ContractError("指定会话没有绑定到此工作树的活动任务")
        else:
            if config.resume_incomplete(sf, d): raise ContractError(config.RESUME_INCOMPLETE)
            pin = d.get("contract_policy"); existing = None if pin else policy_id(load_contract_lock(wroot, sdir)); candidate = policy_id(payload)
            if payload is not None and (pin or existing) and candidate != (pin or existing): raise ContractError("不能替换当前任务的原始契约策略")
            if not pin and (existing or candidate):
                # A failed publication leaves a pin, not an unpinned lock. Retry the same policy.
                d["contract_policy"] = existing or candidate
                config.atomic_write(sf, json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n")
        if payload is not None: config.atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600)
        else:
            try: path.unlink()
            except FileNotFoundError: return path, False
        return path, True
def lock_contract(repo: Path | str | None, contract_file: Path | str, *, base_commit: str | None = None,
                  sessions_dir: Path | None = None, session_id: str | None = None) -> tuple[Path, dict[str, object]]:
    _require_main_session(); wroot = resolve_worktree_root(repo); parsed, rel, digest = parse_contract_file(Path(contract_file), wroot)
    if base_commit:
        if not HEX_SHA_RE.fullmatch(base_commit): raise ContractError("--base 必须是完整 40 或 64 位提交 SHA")
        rbase = base_commit
    elif parsed["baseOverride"]: rbase = str(parsed["baseOverride"])
    else: rbase = os.fsdecode(h.stdout.strip()) if (h := _run_git(wroot, "rev-parse", "--verify", "HEAD", check=False)).returncode == 0 else ""
    if rbase:
        cat = _run_git(wroot, "cat-file", "-t", rbase, check=False)
        if cat.returncode != 0 or cat.stdout.strip() != b"commit": raise ContractError(f"基线提交不存在于当前仓库：{rbase}")
    for pat in [*parsed["allowedGlobs"], *parsed["forbiddenGlobs"]]: compile_glob(pat)  # type: ignore[misc]
    payload: dict[str, object] = {"schemaVersion": 2, "lockId": f"lock-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}", "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repoRoot": str(wroot), "baseCommit": rbase, "allowedGlobs": parsed["allowedGlobs"], "forbiddenGlobs": parsed["forbiddenGlobs"], "requiredChecks": parsed["requiredChecks"], "contractSourceRel": rel, "contractDigest": digest}
    payload["hmac"] = _sign_payload(payload, state_root_dir(sessions_dir))
    lf, _ = _update_contract_lock(wroot, payload, sessions_dir, session_id)
    for prefix in (".jstack/scratch/", ".jstack/run/"):
        if rel.startswith(prefix):
            tr = _run_git(wroot, "ls-files", "-z", "--", prefix.rstrip("/"), check=False)
            if not (tr.returncode == 0 and tr.stdout):
                ep = resolve_git_common_dir(wroot) / "info/exclude"
                ex = ep.read_text(encoding="utf-8", errors="replace") if ep.exists() else ""
                if prefix not in ex.splitlines() and prefix.rstrip("/") not in ex.splitlines():
                    config.atomic_write(ep, f"{ex}{'' if (not ex or ex.endswith(chr(10))) else chr(10)}{prefix}\n", mode=0o644)
            break
    return lf, payload
def unlock_contract(repo: Path | str | None, *, sessions_dir: Path | None = None, session_id: str | None = None) -> bool:
    _require_main_session()
    return _update_contract_lock(resolve_worktree_root(repo), None, sessions_dir, session_id)[1]
def load_contract_lock(wroot: Path, sessions_dir: Path | None = None) -> dict[str, object] | None:
    root, lf = state_root_dir(sessions_dir), contract_lock_path(wroot, sessions_dir)
    status, data = _read_json_doc(lf)
    if status == "missing": return None
    if data is None: raise ContractError("CONTRACT_TAMPERED: 仓外契约锁文件损坏")
    if not _verify_signed(data, root): raise ContractError("CONTRACT_TAMPERED: 仓外契约锁签名校验失败")
    if data.get("repoRoot") != str(wroot): raise ContractError("CONTRACT_TAMPERED: 仓外契约锁来自其他工作树")
    return data
def enforce_contract(repo: Path | str | None, sessions_dir: Path | None = None) -> dict[str, object] | None:
    wroot = resolve_worktree_root(repo)
    if (data := load_contract_lock(wroot, sessions_dir)) is None: return None
    srel, exp = data.get("contractSourceRel"), data.get("contractDigest")
    if isinstance(srel, str) and srel:
        sp = wroot / srel
        if sp.is_symlink() or not sp.is_file(): raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件缺失或被替换：{srel}")
        try: sp.resolve().relative_to(wroot)
        except ValueError: raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件越界：{srel}") from None
        if hashlib.sha256(sp.read_bytes()).hexdigest() != exp: raise ContractError(f"CONTRACT_TAMPERED: 工作区契约文件锁定后被修改：{srel}")
    alw, frb = [compile_glob(p) for p in (data.get("allowedGlobs") or [])], [compile_glob(p) for p in (data.get("forbiddenGlobs") or [])]
    for rel in sorted(_changed_files_union(wroot, str(data.get("baseCommit") or ""))):
        if rel == srel and rel.startswith(".jstack/"): continue
        if any(rx.match(rel) for rx in frb): raise ContractError(f"SCOPE_VIOLATION: 路径 {rel} 命中 forbidden_globs")
        if not rel.startswith(".jstack/") and alw and not any(rx.match(rel) for rx in alw): raise ContractError(f"SCOPE_VIOLATION: 路径 {rel} 超出 allowed_globs 允许范围")
    return data
def _mandatory_commands(wroot: Path, lock_data: dict[str, object] | None, extra: Iterable[str] = ()) -> tuple[list[tuple[str, float]], set[str], str | None]:
    try: cfg = config.verify_settings(wroot)
    except ValueError as exc: raise ContractError(str(exc)) from None
    cmds, seen, req, tmo = ([cfg], {cfg[0]}, {cfg[0]}, cfg[1]) if cfg else ([], set(), set(), 600.0)
    for rc in (lock_data.get("requiredChecks") or [] if lock_data else []):  # type: ignore[union-attr]
        if isinstance(rc, str) and rc.strip():
            req.add(rc)
            if rc not in seen: cmds.append((rc, tmo)); seen.add(rc)
    for ex in extra:
        if ex.strip() and ex not in seen: cmds.append((ex, tmo)); seen.add(ex)
    return cmds, req, config.verify_command_id(cfg)
def _verify_provenance(command_id: str | None, lock: dict[str, object] | None, cmds: list[tuple[str, float]]) -> dict[str, object]:
    return {"verifyCommandId": command_id, "verifyTimeout": cmds[0][1] if command_id else None, "contractPolicyId": policy_id(lock)}
def _read_json_doc(path: Path) -> tuple[str, dict[str, object] | None]:
    try: mode = path.lstat().st_mode
    except FileNotFoundError: return "missing", None
    except OSError: return "corrupt", None
    if not stat.S_ISREG(mode): return "corrupt", None
    try: doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return "corrupt", None
    return ("ok", doc) if isinstance(doc, dict) else ("corrupt", None)
_binding_id = re.compile(r"[0-9a-f]{32}").fullmatch
_observation_dir = lambda wroot, sdir: state_root_dir(sdir) / "verify-observations" / worktree_id(wroot)
def _read_observation(wroot: Path, sdir: Path | None, key: str) -> dict[str, object] | None:
    status, doc = _read_json_doc(_observation_dir(wroot, sdir) / f"{key}.json")
    if status == "missing": return None
    if not doc or doc.get("repoRoot") != str(wroot) or doc.get("key") != key or not _verify_signed(doc, state_root_dir(sdir)): raise ContractError("无法确认仓外验证命令观察记录")
    return doc
def _write_observation(wroot: Path, sdir: Path | None, key: str, **fields: object) -> None:
    payload = {"repoRoot": str(wroot), "key": key, **fields}; payload["hmac"] = _sign_payload(payload, state_root_dir(sdir))
    config.atomic_write(_observation_dir(wroot, sdir) / f"{key}.json", json.dumps(payload) + "\n", mode=0o600)
def verify_observation(wroot: Path, sdir: Path | None, binding: str = "") -> str | None:
    if binding and not _binding_id(binding): raise ContractError("无效的任务验证标识")
    if (doc := _read_observation(wroot, sdir, binding or "configured")) is None: return None
    token = doc.get("observationId")
    if not isinstance(token, str) or not _binding_id(token): raise ContractError("无效的验证命令观察标识")
    return token
def _record_verify_observation(wroot: Path, sdir: Path | None, command_id: str, binding: str) -> None:
    if binding and not _binding_id(binding): raise ContractError("无效的任务验证标识")
    _write_observation(wroot, sdir, binding or "configured", observationId=secrets.token_hex(16), verifyCommandId=command_id)
def _trusted_receipt_hint(doc: dict[str, object], wroot: Path, root: Path) -> bool:
    return doc.get("repoRoot") == str(wroot) and _verify_signed(doc, root)
def _failure_path(rdir: Path, binding: str, tree_id: str, lock_id: object) -> Path:
    if not binding: return rdir / "last-fail.json"
    if not _binding_id(binding): raise ContractError("无效的任务验证标识")
    return rdir / f"failure-{binding}-{hashlib.sha256(json.dumps([tree_id, lock_id]).encode()).hexdigest()}.json"
_issued_before = lambda issued, bound_ns: type(bound_ns) is int and type(issued) is int and 0 < issued < bound_ns
def _hint_scope(doc: dict[str, object]) -> tuple[str, str]:
    owner, policy = doc.get("runBinding"), doc.get("contractPolicyId", False)
    owner = owner if isinstance(owner, str) and _binding_id(owner) else ""
    if doc.get("schemaVersion") == 2 and HEX_SHA_RE.fullmatch(str(doc.get("treeSha") or "")) and doc.get("verifyCommandId", False) is None:
        if isinstance(policy, str) and doc.get("contractLockId"): return owner, policy
        if policy is None and doc.get("contractLockId", False) is None: return owner, "unlocked"
    return owner, ""
_legacy_key = lambda owner: f"legacy-{owner}" if owner else "legacy"
def _legacy_hints(wroot: Path, sdir: Path | None, owner: str) -> dict[str, int]:
    if (doc := _read_observation(wroot, sdir, _legacy_key(owner))) is None: return {}
    hints = doc.get("byPolicy", {"": doc.get("issuedNs")})
    if not isinstance(hints, dict) or any(type(ns) is not int or ns < 0 for ns in hints.values()): raise ContractError("无效的历史验证观察时间")
    return hints
def _retain_legacy_hints(wroot: Path, sdir: Path | None, *paths: Path) -> None:
    pending: dict[str, dict[str, int]] = {}
    for path in dict.fromkeys(paths):
        status, doc = _read_json_doc(path)
        if status == "missing": continue
        trusted = doc is not None and _trusted_receipt_hint(doc, wroot, state_root_dir(sdir))
        owner, policy = _hint_scope(doc) if trusted else ("", "")
        if not trusted and (match := re.fullmatch(r"failure-([0-9a-f]{32})-[0-9a-f]{64}\.json", path.name)): owner = match[1]
        stamp = doc.get("issuedNs") if trusted else None
        if type(stamp) is not int or stamp <= 0: stamp = 0
        if owner not in pending: pending[owner] = _legacy_hints(wroot, sdir, owner)
        row = pending[owner]; prior = row.get(policy, stamp); row[policy] = max(stamp, prior) if stamp and prior else 0
    for owner, row in pending.items(): _write_observation(wroot, sdir, _legacy_key(owner), byPolicy=row)
def has_unattributed_verify_receipts(wroot: Path, sdir: Path, contract_policy: str | None, bound_ns: object, binding: str) -> bool:
    """Check receipt hints for an unknown command; they are not gate evidence."""
    rdir, root, retained = receipt_directory(wroot, sdir), state_root_dir(sdir), (contract_policy or "unlocked")
    history, scoped = (p for p in rdir.glob("*.json") if HEX_SHA_RE.fullmatch(p.stem)), (rdir.glob(f"failure-{binding}-*.json") if _binding_id(binding) else ())
    for path in [rdir / "latest.json", rdir / "last-fail.json", *history, *scoped]:
        status, doc = _read_json_doc(path)
        if status == "missing": continue
        if not doc or not _trusted_receipt_hint(doc, wroot, root): return True
        owner, policy = _hint_scope(doc)
        if (not owner or owner == binding) and policy != retained and not _issued_before(doc.get("issuedNs"), bound_ns): return True
    return any(policy != retained and not _issued_before(stamp, bound_ns) for owner in (("", binding) if binding else ("",)) for policy, stamp in _legacy_hints(wroot, sdir, owner).items())
def rebound_receipt_binding(data: dict[str, object]) -> str:
    if not data.get("worktree_rebound"): return ""
    binding = data.get("verify_binding")
    if not isinstance(binding, str) or not _binding_id(binding): raise ContractError("VERIFY_CONFIG_ERROR: 缺少换绑后的任务验证标识")
    return binding

def _doc_ns(doc: dict[str, object] | None, path: Path) -> int:
    if isinstance(doc, dict) and isinstance(doc.get("issuedNs"), int): return int(doc["issuedNs"])
    try: return path.stat().st_mtime_ns
    except OSError: return 0
def _parse_pre_push_lines(stdin_lines: Iterable[str] | None) -> list[tuple[str, str]]:
    pushed: list[tuple[str, str]] = []
    for line in list(sys.stdin if stdin_lines is None else stdin_lines):
        if len(p := line.strip().split()) != 4: continue
        lref, lsha, rref, rsha = p
        if lsha in ZERO_OIDS or lref.startswith("refs/tags/") or rref.startswith("refs/tags/") or (rsha not in ZERO_OIDS and lsha == rsha): continue
        pushed.append((lref, lsha))
    return pushed
def _verify_running(rdir: Path) -> bool:
    lp = rdir / ".verify.lock"
    if not lp.is_file(): return False
    try: fd = os.open(lp, os.O_RDONLY)
    except OSError: return False
    try: fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB); fcntl.flock(fd, fcntl.LOCK_UN); return False
    except BlockingIOError: return True
    finally: os.close(fd)
def _inspect_result(ok: bool, state: str, reason: str, message: str = "", *, receipt: dict[str, object] | None = None, stale_24h: bool = False, current_tree: str = "") -> dict[str, object]:
    return {"ok": ok, "state": state, "reason_code": reason, "message": message, "receipt": receipt, "stale_24h": stale_24h, "treeSha": current_tree or None, "tree_boundaries": list(TREE_BOUNDARIES)}
def inspect_receipt(repo: Path | str | None, *, pre_push: bool = False, stdin_lines: Iterable[str] | None = None, sessions_dir: Path | None = None, extra_commands: Iterable[str] = (), verify_required: bool = False, check_running: bool = False, binding: str = "", _tree: str | None = None, _lock: dict[str, object] | None = None, _include_failure: bool = False) -> dict[str, object]:
    try: wroot = resolve_worktree_root(repo)
    except ContractError as exc: return _inspect_result(False, "unknown", "NON_GIT_REPO", str(exc))
    root, rdir = state_root_dir(sessions_dir), receipt_directory(wroot, sessions_dir)
    if pre_push: binding, verify_required = "", False
    if _lock is not None: ldata = _lock
    else:
        try: ldata = enforce_contract(wroot, sessions_dir)
        except ContractError as exc: msg = str(exc); return _inspect_result(False, "failed", "SCOPE_VIOLATION" if "SCOPE_VIOLATION" in msg else "CONTRACT_TAMPERED", msg)
    try: cmds, req_cmds, command_id = _mandatory_commands(wroot, ldata, extra_commands)
    except ContractError as exc: return _inspect_result(False, "failed", "VERIFY_CONFIG_ERROR", str(exc))
    if verify_required and command_id is None: return _inspect_result(False, "failed", "VERIFY_REQUIRED_MISSING_COMMAND", "当前任务要求验证命令，请恢复 verify.command 后重新验证")
    pushed: list[tuple[str, str]] = []
    if pre_push:
        pushed = _parse_pre_push_lines(stdin_lines)
        if not pushed: return _inspect_result(True, "skipped", "PRE_PUSH_NO_BRANCH_CHANGES", "jstack: pre-push 门禁放行（无分支树变更）")
    if check_running and _verify_running(rdir): return _inspect_result(False, "running", "VERIFY_RUNNING", PENDING)
    try: ctree = _tree if _tree is not None else tree(wroot, warn_non_regular=False)
    except (ContractError, OSError) as exc: return _inspect_result(False, "unknown", "TREE_HASH_FAILED", f"无法计算工作树摘要：{exc}")
    lid = ldata.get("lockId") if ldata else None
    lp, fp = rdir / "latest.json", _failure_path(rdir, binding, ctree, lid)
    (lstat, ldoc), (fstat, fdoc) = _read_json_doc(lp), _read_json_doc(fp)
    if lstat == "corrupt": return _inspect_result(False, "corrupt", "RECEIPT_CORRUPT", "验证回执文件损坏", current_tree=ctree)
    if ldoc is not None and not _verify_signed(ldoc, root): return _inspect_result(False, "corrupt", "RECEIPT_BAD_SIGNATURE", "验证回执 HMAC 签名无效（疑似被篡改）", current_tree=ctree)
    if fstat == "corrupt": return _inspect_result(False, "corrupt", "RECEIPT_CORRUPT", "验证失败记录文件损坏", current_tree=ctree)
    if fdoc is not None and (binding or "hmac" in fdoc) and not _verify_signed(fdoc, root): return _inspect_result(False, "corrupt", "RECEIPT_BAD_SIGNATURE", "验证失败记录 HMAC 签名无效（疑似被篡改）", current_tree=ctree)
    need_cmds = req_cmds | {c for c, _ in cmds if extra_commands}
    if fdoc is not None:
        same_scope = fdoc.get("treeSha") == ctree and fdoc.get("contractLockId") == lid
        if binding and not (same_scope and fdoc.get("runBinding") == binding and fdoc.get("repoRoot") == str(wroot)):
            return _inspect_result(False, "corrupt", "RECEIPT_CORRUPT", "验证失败记录与任务绑定、工作树或契约不符", current_tree=ctree)
        if same_scope and fdoc.get("repoRoot") in (None, "", str(wroot)) and (binding or not extra_commands or fdoc.get("cmds") == [c for c, _ in cmds]):
            same_success = ldoc is not None and ldoc.get("treeSha") == ctree and ldoc.get("contractLockId") == lid and (not binding or ldoc.get("runBinding") == binding)
            if not same_success or _doc_ns(fdoc, fp) >= _doc_ns(ldoc, lp):
                result = _inspect_result(False, "failed", "RECEIPT_SUPERSEDED_BY_FAILURE" if same_success else "VERIFY_FAILED", str(fdoc.get("message") or "验证命令失败"), current_tree=ctree)
                if _include_failure: result["failure"] = fdoc
                return result
    if ldoc is None: return _inspect_result(False, "unverified", "RECEIPT_MISSING", "缺少树哈希验证回执；请先运行 `jstack verify`", current_tree=ctree)
    if ldoc.get("schemaVersion") != 2: return _inspect_result(False, "stale", "RECEIPT_SCHEMA_UNSUPPORTED", f"不支持的验证回执版本：{ldoc.get('schemaVersion')}", current_tree=ctree)
    if str(ldoc.get("repoRoot") or "") != str(wroot): return _inspect_result(False, "stale", "RECEIPT_WORKTREE_MISMATCH", "验证回执来自其他工作树，请在当前工作树重新验证", current_tree=ctree)
    if ldoc.get("contractLockId") != lid: return _inspect_result(False, "stale", "RECEIPT_LOCK_MISMATCH", "契约锁状态已变更，请重新运行 `jstack verify`", current_tree=ctree)
    if not (rtree := str(ldoc.get("treeSha") or "")): return _inspect_result(False, "corrupt", "RECEIPT_CORRUPT", "验证回执缺少 treeSha", current_tree=ctree)
    if binding and ldoc.get("runBinding") != binding: return _inspect_result(False, "stale", "RECEIPT_BINDING_MISMATCH", "回执不属于本次任务换绑；请运行 stage.sh verify", current_tree=ctree)
    if binding and any(k not in ldoc or ldoc[k] != v for k, v in _verify_provenance(command_id, ldata, cmds).items()): return _inspect_result(False, "stale", "RECEIPT_POLICY_MISMATCH", "验证配置已变化；请运行 stage.sh verify", current_tree=ctree)
    passed = {it.get("cmd") for it in (ldoc.get("commands") or []) if isinstance(it, dict) and it.get("exitCode") == 0 and isinstance(it.get("cmd"), str)}
    if miss := sorted(need_cmds - passed): return _inspect_result(False, "stale", "RECEIPT_COMMANDS_MISSING", f"验证回执缺少必检命令：{', '.join(miss)}", current_tree=ctree)
    if ctree != rtree: return _inspect_result(False, "stale", "RECEIPT_TREE_DRIFT", f"工作区内容在最后一次验证后已变动（receipt={rtree[:12]} != current={ctree[:12]}）；请重跑 `jstack verify`", current_tree=ctree)
    for lref, sha in pushed:
        p = _run_git(wroot, "rev-parse", f"{sha}^{{tree}}", check=False); ptree = os.fsdecode(p.stdout).strip() if p.returncode == 0 else ""
        if p.returncode != 0 or ptree != rtree:
            return _inspect_result(False, "stale", "PUSH_TREE_MISMATCH", f"待推送 {lref} ({sha[:12]}) 的树摘要（{ptree[:12] or '缺失'}）与已验证工作树（{rtree[:12]}）不一致；请先提交最新改动或重新验证", current_tree=ctree)
    stale_24h = False
    if isinstance(ts := ldoc.get("timestamp"), str) and ts:
        try: stale_24h = time.time() - float(calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))) > STALE_HINT_SECONDS
        except ValueError: pass
    return _inspect_result(True, "valid", "RECEIPT_VALID", f"jstack: 已签发 tree receipt ({rtree[:12]}) -> {lp}", receipt=ldoc, stale_24h=stale_24h, current_tree=ctree)
def _check_verify_cache(repo: Path, pre: str, ldata: dict[str, object] | None, extra: Iterable[str], sessions_dir: Path | None, *, cnames: list[str], provenance: dict[str, object], binding: str):
    matches = lambda doc: isinstance(doc, dict) and (not binding or doc.get("runBinding") == binding) and all(k in doc and doc[k] == v for k, v in provenance.items())
    res = inspect_receipt(repo, sessions_dir=sessions_dir, extra_commands=extra, binding=binding, _tree=pre, _lock=ldata, _include_failure=True)
    if res["reason_code"] in ("RECEIPT_CORRUPT", "RECEIPT_BAD_SIGNATURE"): raise ContractError(str(res["message"]))
    if res["ok"] and matches(res["receipt"]): return 0, str(res["message"]), res["receipt"]
    if isinstance(fdoc := res.get("failure"), dict) and matches(fdoc) and fdoc.get("cmds") == cnames and "hmac" in fdoc: return 1, str(res["message"]), None
    return None
def run_verify(repo: Path | str | None, *, extra_commands: Iterable[str] = (), sessions_dir: Path | None = None, mode: str = "wait", verify_required: bool = False, binding: str = "", _expected: dict[str, object] | None = None) -> tuple[int, str, dict[str, object] | None]:
    wroot = resolve_worktree_root(repo); root, rdir = state_root_dir(sessions_dir), receipt_directory(wroot, sessions_dir); rdir.mkdir(parents=True, exist_ok=True)
    with (rdir / ".verify.lock").open("ab") as lf:
        try: fcntl.flock(lf, fcntl.LOCK_EX | (fcntl.LOCK_NB if mode == "worker" else 0))
        except BlockingIOError: return 1, PENDING, None
        ldata = enforce_contract(wroot, sessions_dir); cmds, _, command_id = _mandatory_commands(wroot, ldata, extra_commands)
        if verify_required and command_id is None: raise ContractError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
        provenance = _verify_provenance(command_id, ldata, cmds)
        if _expected is not None and provenance != _expected: raise ContractError("VERIFY_CONFIG_ERROR: 验证配置在开始验证时已变化，请重试")
        if command_id is not None: _record_verify_observation(wroot, sessions_dir, command_id, binding)
        if not cmds: return NO_COMMAND, "", None
        pre, lid, cnames = tree(wroot, warn_non_regular=True), ldata.get("lockId") if ldata else None, [c for c, _ in cmds]
        if mode != "retry" and (hit := _check_verify_cache(wroot, pre, ldata, extra_commands, sessions_dir, cnames=cnames, provenance=provenance, binding=binding)) is not None: return hit
        recs, attempt = [], {**provenance, **({"runBinding": binding} if binding else {})}
        latest, failure, archived, task_failure = rdir / "latest.json", rdir / "last-fail.json", rdir / f"{pre}.json", _failure_path(rdir, binding, pre, lid)
        prev_ns = max(_doc_ns(_read_json_doc(path)[1], path) for path in {latest, failure, task_failure})
        for cmd, tmo in cmds:
            st, to, ms, tail = run_command(wroot, cmd, tmo)
            if st != 0:
                ctail = re.sub(r"[\x00-\x1f\x7f]", " ", tail).strip()
                msg = f"验证命令失败（{'超时' if to else f'退出码 {st}'}）：{cmd}" + (f"\n{ctail}" if ctail else "")
                fpay: dict[str, object] = {"schemaVersion": 2, "issuedNs": max(time.time_ns(), prev_ns + 1), "repoRoot": str(wroot), "treeSha": pre, "contractLockId": lid, "cmds": cnames, "cmd": cmd, "exitCode": st, "timedOut": to, "durationMs": ms, "outputTail": tail, "message": msg, **attempt}
                fpay["hmac"] = _sign_payload(fpay, root); _retain_legacy_hints(wroot, sessions_dir, failure, task_failure); serialized = json.dumps(fpay, ensure_ascii=False) + "\n"
                if binding: config.atomic_write(task_failure, serialized, mode=0o600)
                config.atomic_write(failure, serialized, mode=0o600); return 1, msg, None
            recs.append({"cmd": cmd, "exitCode": 0, "durationMs": ms, "outputTail": "\n".join(tail.splitlines()[-15:])})
        post_ldata = enforce_contract(wroot, sessions_dir)
        if (post_ldata.get("lockId") if post_ldata else None) != lid: raise ContractError("验证期间契约锁发生变化，请在当前契约下重新验证")
        if (post := tree(wroot, warn_non_regular=False)) != pre: raise ContractError("验证期间 Git 工作区发生变化，请在当前版本重新验证")
        pay: dict[str, object] = {"schemaVersion": 2, "issuedNs": max(time.time_ns(), prev_ns + 1), "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repoRoot": str(wroot), "treeSha": post, "contractLockId": lid, "commands": recs, **attempt}
        pay["hmac"] = _sign_payload(pay, root); ser = json.dumps(pay, ensure_ascii=False, indent=2) + "\n"
        _retain_legacy_hints(wroot, sessions_dir, latest, failure, archived, task_failure)
        config.atomic_write(archived, ser, mode=0o600); config.atomic_write(latest, ser, mode=0o600); failure.unlink(missing_ok=True)
        if binding: task_failure.unlink(missing_ok=True)
        return 0, f"jstack: 已签发 tree receipt ({post[:12]}) -> {rdir / 'latest.json'}", pay
def run_verify_stop(repo: Path | str | None, *, sessions_dir: Path | None = None, verify_required: bool = False, binding: str = "") -> tuple[int, str]:
    wroot = resolve_worktree_root(repo); ldata = enforce_contract(wroot, sessions_dir); cmds, _, command_id = _mandatory_commands(wroot, ldata)
    if verify_required and command_id is None: raise ContractError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
    if command_id is not None: _record_verify_observation(wroot, sessions_dir, command_id, binding)
    if not cmds: return NO_COMMAND, ""
    rdir = receipt_directory(wroot, sessions_dir)
    if binding or (rdir / "latest.json").exists() or (rdir / "last-fail.json").exists():
        if (hit := _check_verify_cache(wroot, tree(wroot, warn_non_regular=False), ldata, (), sessions_dir, cnames=[c for c, _ in cmds], provenance=_verify_provenance(command_id, ldata, cmds), binding=binding)) is not None: return hit[0], hit[1]
    cmd = [sys.executable, "-IB", __file__, "_verify-worker", "--repo", str(wroot)] + (["--sessions-dir", str(sessions_dir)] if sessions_dir else []) + (["--verify-required"] if verify_required else []) + (["--receipt-binding", binding] if binding else [])
    with tempfile.TemporaryFile() as fb:
        w = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=fb, stderr=subprocess.STDOUT, start_new_session=True)
        try: rc = w.wait(timeout=STOP_WAIT_SECONDS)
        except subprocess.TimeoutExpired: return 1, PENDING
        fb.seek(0); return rc, fb.read().decode("utf-8", errors="replace")
def verify_and_issue(repo: Path | str | None, extra_commands: list[str] | None = None, *, sessions_dir: Path | None = None) -> tuple[Path, dict[str, object]]:
    rc, msg, r = run_verify(repo, extra_commands=extra_commands or [], sessions_dir=sessions_dir, mode="retry")
    if rc == NO_COMMAND: raise ContractError("未配置 verify.command 或契约 required_checks，也未在 -- 后传入验证命令")
    if rc != 0 or r is None: raise ContractError(msg or "验证命令失败")
    return receipt_directory(resolve_worktree_root(repo), sessions_dir) / "latest.json", r
def check_receipt(repo: Path | str | None, *, pre_push: bool = False, stdin_lines: Iterable[str] | None = None, sessions_dir: Path | None = None, binding: str = "", verify_required: bool = False) -> dict[str, object] | None:
    res = inspect_receipt(repo, pre_push=pre_push, stdin_lines=stdin_lines, sessions_dir=sessions_dir, binding=binding, verify_required=verify_required)
    if not res["ok"]: raise ContractError(str(res["message"]))
    if res.get("stale_24h"): print("jstack: 提示——当前 tree receipt 生成已超过 24 小时（内容树哈希仍匹配）", file=sys.stderr)
    return None if res["state"] == "skipped" else res["receipt"]  # type: ignore[return-value]
def _resolve_pre_push_hook_path(wroot: Path) -> tuple[Path, str]:
    p = _run_git(wroot, "config", "--show-scope", "--path", "--get", "core.hooksPath", check=False)
    if p.returncode == 0 and p.stdout.strip():
        raw = os.fsdecode(p.stdout).strip()
        scope, val = raw.split("\t", 1) if "\t" in raw else ("local", raw)
        hp = Path(val)
        return (hp if hp.is_absolute() else (wroot / hp)).resolve(strict=False) / "pre-push", scope
    return resolve_git_common_dir(wroot) / "hooks/pre-push", "default"
def _hook_snippet(*, standalone: bool) -> str:
    quoted = str(Path(__file__).resolve()).replace("'", "'\"'\"'")
    if standalone: return f"#!/usr/bin/env bash\n{MANAGED_HOOK_TAG}\nset -eu\n{BEGIN_MARKER}\nwt_root=$(git rev-parse --show-toplevel)\nvendor_script=\"$wt_root/.jstack/vendor/plugins/flow/skills/route/contract.py\"\nfallback_script='{quoted}'\nif [ -f \"$vendor_script\" ]; then\n  exec python3 -sEB \"$vendor_script\" check-receipt --repo \"$wt_root\" --pre-push\nfi\nexec python3 -sEB \"$fallback_script\" check-receipt --repo \"$wt_root\" --pre-push\n{END_MARKER}\n"
    return (f"{BEGIN_MARKER}\n_jstack_wt=$(git rev-parse --show-toplevel) || exit 1\n_jstack_vs=\"$_jstack_wt/.jstack/vendor/plugins/flow/skills/route/contract.py\"\n_jstack_fs='{quoted}'\n_jstack_in=$(mktemp \"${{TMPDIR:-/tmp}}/jstack-prepush.XXXXXX\") || exit 1\ncat >\"$_jstack_in\" || {{ rm -f \"$_jstack_in\"; exit 1; }}\n_jstack_rc=0\nif [ -f \"$_jstack_vs\" ]; then\n  python3 -sEB \"$_jstack_vs\" check-receipt --repo \"$_jstack_wt\" --pre-push <\"$_jstack_in\" || _jstack_rc=$?\nelse\n  python3 -sEB \"$_jstack_fs\" check-receipt --repo \"$_jstack_wt\" --pre-push <\"$_jstack_in\" || _jstack_rc=$?\nfi\nif [ \"$_jstack_rc\" -ne 0 ]; then rm -f \"$_jstack_in\"; exit \"$_jstack_rc\"; fi\nexec <\"$_jstack_in\"; rm -f \"$_jstack_in\"\nunset _jstack_wt _jstack_vs _jstack_fs _jstack_in _jstack_rc\n{END_MARKER}\n")
_strip_hook_block = lambda text: re.sub(r"(?ms)^" + re.escape(BEGIN_MARKER) + r"\r?\n.*?^" + re.escape(END_MARKER) + r"\r?\n?", "", text, count=1)
def _pre_push_hook(repo: Path | str | None, action: str) -> str:
    wroot = resolve_worktree_root(repo); hp, scope = _resolve_pre_push_hook_path(wroot)
    if action == "status":
        if scope in ("global", "system") or not hp.exists(): return "unmanaged" if scope in ("global", "system") else "uninstalled"
        if hp.is_symlink(): return "unmanaged"
        c = hp.read_text(encoding="utf-8", errors="replace"); return "installed" if (BEGIN_MARKER in c and END_MARKER in c) else "unmanaged"
    _require_main_session()
    if scope in ("global", "system"): raise ContractError(f"检测到 {scope} 级 core.hooksPath（{hp}），jstack 拒绝修改全局 Git hooks 配置")
    if hp.is_symlink(): raise ContractError(f"pre-push hook 不能是符号链接：{hp}")
    if action == "uninstall":
        if not hp.exists(): return "jstack: 未安装 pre-push 门禁"
        c = hp.read_text(encoding="utf-8", errors="replace")
        if BEGIN_MARKER not in c or END_MARKER not in c: raise ContractError(f"pre-push hook 非 jstack 管理，拒绝移除：{hp}")
        rem = _strip_hook_block(c)
        if not rem.strip() or MANAGED_HOOK_TAG in rem.splitlines(): hp.unlink()
        else: config.atomic_write(hp, rem, mode=stat.S_IMODE(hp.stat().st_mode))
        return "jstack: 已卸载 jstack pre-push 门禁"
    if hp.exists():
        try: c = hp.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError): raise ContractError(f"已存在非 jstack 管理的 pre-push hook：{hp}；无法安全组合，保持原状") from None
        has_b, has_e = BEGIN_MARKER in c, END_MARKER in c
        if has_b != has_e: raise ContractError(f"pre-push hook 的 jstack 标记不完整：{hp}")
        orig_mode = stat.S_IMODE(hp.stat().st_mode) | 0o755
        if has_b:
            exp = _hook_snippet(standalone=True) if MANAGED_HOOK_TAG in c.splitlines() else re.sub(r"(?ms)^" + re.escape(BEGIN_MARKER) + r"\r?\n.*?^" + re.escape(END_MARKER) + r"\r?\n?", lambda _m: _hook_snippet(standalone=False), c, count=1)
            if c == exp: os.chmod(hp, orig_mode); return f"jstack: 已安装 pre-push 门禁 -> {hp}"
            config.atomic_write(hp, exp, mode=orig_mode); return f"jstack: 已安装 pre-push 门禁 -> {hp}"
        first, sep, rest = c.partition("\n")
        if not POSIX_SHEBANG_RE.fullmatch(first.rstrip("\r")): raise ContractError(f"已存在非 jstack 管理的 pre-push hook：{hp}；仅支持 POSIX sh/bash hook 安全组合")
        config.atomic_write(hp, first + (sep or "\n") + _hook_snippet(standalone=False) + rest, mode=orig_mode); return f"jstack: 已与已有 pre-push hook 安全组合 -> {hp}"
    config.atomic_write(hp, _hook_snippet(standalone=True), mode=0o755); return f"jstack: 已安装 pre-push 门禁 -> {hp}"
def main(argv: list[str] | None = None, *, session_id: str | None = None, bound_run: dict[str, object] | None = None) -> int:
    p = argparse.ArgumentParser(prog="contract.py", description="jstack 仓外契约锁与树哈希回执门禁"); sub = p.add_subparsers(dest="top", required=True)
    csub = sub.add_parser("contract", help="管理仓外契约锁与范围校验").add_subparsers(dest="action", required=True)
    pl = csub.add_parser("lock"); pl.add_argument("contract_file"); pl.add_argument("--repo", default=""); pl.add_argument("--base", default="")
    for act in ("unlock", "check"): csub.add_parser(act).add_argument("--repo", default="")
    pcs = csub.add_parser("status"); pcs.add_argument("--repo", default=""); pcs.add_argument("--json", action="store_true")
    pv = sub.add_parser("verify"); pv.add_argument("--repo", default=""); pv.add_argument("--retry", action="store_true"); pv.add_argument("cmd", nargs=argparse.REMAINDER)
    pcr = sub.add_parser("check-receipt"); pcr.add_argument("--repo", default=""); pcr.add_argument("--pre-push", action="store_true"); pcr.add_argument("--json", action="store_true")
    psub = sub.add_parser("pre-push").add_subparsers(dest="action", required=True)
    for act in ("install", "uninstall", "status"): psub.add_parser(act).add_argument("--repo", default="")
    sub.add_parser("tree").add_argument("repo")
    pw = sub.add_parser("_verify-worker"); pw.add_argument("--repo", required=True); pw.add_argument("--sessions-dir", default=""); pw.add_argument("--verify-required", action="store_true"); pw.add_argument("--receipt-binding", default="")
    args = p.parse_args(argv)
    try:
        if args.top == "contract":
            repo = args.repo or None
            if args.action == "lock": lf, pay = lock_contract(repo, args.contract_file, base_commit=args.base or None, session_id=session_id); print(f"jstack: 已锁定仓外契约 {pay['lockId']} -> {lf}")
            elif args.action == "unlock": print("jstack: 已移除仓外契约锁" if unlock_contract(repo, session_id=session_id) else "jstack: 当前工作树没有契约锁")
            elif args.action == "status":
                lp = contract_lock_path(resolve_worktree_root(repo))
                if not lp.is_file(): print(json.dumps({"locked": False}, ensure_ascii=False) if args.json else "none")
                else: data = json.loads(lp.read_text(encoding="utf-8")); print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else f"{data['lockId']} ({lp})")
            elif args.action == "check": print(f"jstack: 契约范围校验通过（{d['lockId']}）" if (d := enforce_contract(repo)) else "jstack: 当前工作树无契约锁")
        elif args.top == "verify":
            rcmd = list(args.cmd[1:] if args.cmd and args.cmd[0] == "--" else args.cmd)
            rc, msg, _ = run_verify(args.repo or None, extra_commands=[rcmd[0] if len(rcmd) == 1 else shlex.join(rcmd)] if rcmd else [], mode="retry" if args.retry else "wait")
            if rc == NO_COMMAND: raise ContractError("未配置 verify.command 或契约 required_checks，也未在 -- 后传入验证命令")
            if rc != 0: raise ContractError(msg or "验证命令失败")
            print(msg)
        elif args.top == "_verify-worker":
            rc, msg, _ = run_verify(args.repo, sessions_dir=Path(args.sessions_dir) if args.sessions_dir else None, mode="worker", verify_required=args.verify_required, binding=args.receipt_binding)
            if msg and rc != 0: print(msg)
            return rc
        elif args.top == "tree": print(tree(Path(args.repo).resolve()))
        elif args.top == "check-receipt":
            repo, binding, required = args.repo or None, "", False
            if bound_run and not args.pre_push:
                bound = resolve_worktree_root(str(bound_run.get("verify_repo") or bound_run["repo"]))
                if repo and resolve_worktree_root(repo) != bound: raise ContractError("请在任务当前绑定的工作树核对回执")
                repo, binding, required = bound, rebound_receipt_binding(bound_run), bool(bound_run.get("verify_required"))
                if binding: check_rebound_policy(bound_run, bound, load_contract_lock(bound))
            if args.json:
                res = inspect_receipt(repo, pre_push=args.pre_push, check_running=True, binding=binding, verify_required=required)
                if binding and res["ok"]:
                    try: check_task_receipt_policy(bound_run, res["receipt"])
                    except ContractError as exc: res = _inspect_result(False, "stale", "RECEIPT_POLICY_MISMATCH", str(exc), current_tree=str(res["treeSha"] or ""))
                print(json.dumps(res, ensure_ascii=False)); return 0 if res["ok"] else 1
            res = check_receipt(repo, pre_push=args.pre_push, binding=binding, verify_required=required)
            if binding: check_task_receipt_policy(bound_run, res)
            print("jstack: pre-push 门禁放行（无分支树变更）" if res is None else f"jstack: tree receipt 校验通过 ({str(res['treeSha'])[:12]})")
        elif args.top == "pre-push": print(_pre_push_hook(args.repo or None, args.action))
        return 0
    except ContractError as exc: print(f"jstack: {exc}", file=sys.stderr); return 1
if __name__ == "__main__": raise SystemExit(main())
