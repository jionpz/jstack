#!/usr/bin/env python3
"""Out-of-tree contract lock, NUL-delimited scope checks, and single-track tree receipts."""
from __future__ import annotations

import argparse, calendar, fcntl, hashlib, hmac, json, os, re, secrets, shlex, shutil, signal, stat, subprocess, sys, tempfile, time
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
class ContractError(Exception): pass
def sessions_directory(sessions_dir: Path | None = None) -> Path:
    return (sessions_dir if sessions_dir is not None else config.state_directory()).resolve()
def state_root_dir(sessions_dir: Path | None = None) -> Path:
    sdir = sessions_directory(sessions_dir)
    return sdir.parent if sdir.parent != sdir else sdir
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
def _hmac_secret(root: Path) -> bytes:
    with config.locked(root / ".hmac-key.lock"):
        kp = root / ".hmac-key"
        if kp.is_file() and (sec := kp.read_text(encoding="utf-8").strip()): return sec.encode("ascii")
        sec = secrets.token_hex(32); config.atomic_write(kp, sec + "\n", mode=0o600); return sec.encode("ascii")
def _sign_payload(payload: dict[str, object], root: Path) -> str:
    return hmac.new(_hmac_secret(root), json.dumps({k: v for k, v in payload.items() if k != "hmac"}, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8"), hashlib.sha256).hexdigest()
def _verify_signed(payload: dict[str, object], root: Path) -> bool:
    sig = payload.get("hmac"); return isinstance(sig, str) and bool(sig) and hmac.compare_digest(sig, _sign_payload(payload, root))
def _require_main_session() -> None:
    if os.environ.get("JSTACK_SUBAGENT_ID"): raise ContractError("子代理不能修改契约锁或 Git 门禁配置；请交给主会话")
def tree(repo: Path | str, *, warn_non_regular: bool = True) -> str:
    """Content id of the working tree, uncommitted changes included (read-only on user index)."""
    repo_p = Path(repo)
    index = os.fsdecode(_run_git(repo_p, "rev-parse", "--git-path", "index").stdout).strip()
    if index and not os.path.isabs(index): index = os.path.join(repo_p, index)
    has_index = bool(index) and Path(index).is_file()
    with tempfile.TemporaryDirectory(prefix="jstack-tree-") as scratch:
        target = Path(scratch) / "index"
        if has_index: shutil.copyfile(index, target)
        env = {**os.environ, "GIT_INDEX_FILE": str(target)}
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
        return os.fsdecode(_run_git(repo_p, "write-tree", env=env).stdout).strip()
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
    if base:
        cmds: list[tuple[str, ...]] = [("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base), ("diff", "--no-renames", "--no-ext-diff", "--name-only", "--cached", "-z", base), ("diff-tree", "-r", "--no-renames", "--name-only", "-z", base, tree(wroot, warn_non_regular=False)), ("ls-files", "--others", "--exclude-standard", "-z")]
        if has_head: cmds.append(("diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", base, "HEAD"))
    else:
        cmds = [("ls-files", "-z"), ("ls-files", "--others", "--exclude-standard", "-z")] + ([("ls-tree", "-r", "--name-only", "-z", "HEAD")] if has_head else [])
    return {os.fsdecode(e) for args in cmds for e in _run_git(wroot, *args).stdout.split(b"\0") if e}
def lock_contract(repo: Path | str | None, contract_file: Path | str, *, base_commit: str | None = None, sessions_dir: Path | None = None) -> tuple[Path, dict[str, object]]:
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
    lf = contract_lock_path(wroot, sessions_dir); config.atomic_write(lf, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600)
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
def unlock_contract(repo: Path | str | None, *, sessions_dir: Path | None = None) -> bool:
    _require_main_session(); lf = contract_lock_path(resolve_worktree_root(repo), sessions_dir)
    if lf.is_file(): lf.unlink(); return True
    return False
def enforce_contract(repo: Path | str | None, sessions_dir: Path | None = None) -> dict[str, object] | None:
    wroot = resolve_worktree_root(repo); root, lf = state_root_dir(sessions_dir), contract_lock_path(wroot, sessions_dir)
    if not lf.is_file(): return None
    try: data = json.loads(lf.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): raise ContractError("CONTRACT_TAMPERED: 仓外契约锁文件损坏") from None
    if not isinstance(data, dict) or not _verify_signed(data, root): raise ContractError("CONTRACT_TAMPERED: 仓外契约锁签名校验失败")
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
def _mandatory_commands(wroot: Path, lock_data: dict[str, object] | None, extra: Iterable[str] = ()) -> tuple[list[tuple[str, float]], set[str], bool]:
    try: cfg = config.verify_settings(wroot)
    except ValueError as exc: raise ContractError(str(exc)) from None
    cmds, seen, req, tmo = ([cfg], {cfg[0]}, {cfg[0]}, cfg[1]) if cfg else ([], set(), set(), 600.0)
    for rc in (lock_data.get("requiredChecks") or [] if lock_data else []):  # type: ignore[union-attr]
        if isinstance(rc, str) and rc.strip():
            req.add(rc)
            if rc not in seen: cmds.append((rc, tmo)); seen.add(rc)
    for ex in extra:
        if ex.strip() and ex not in seen: cmds.append((ex, tmo)); seen.add(ex)
    return cmds, req, cfg is not None
def _check_verify_cache(rdir: Path, root: Path, pre: str, lid: object, cnames: list[str]):
    lp, fp = rdir / "latest.json", rdir / "last-fail.json"
    if lp.is_file():
        try: c = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): c = None
        if isinstance(c, dict) and c.get("treeSha") == pre:
            if not _verify_signed(c, root): raise ContractError("验证回执 HMAC 签名无效（疑似被篡改）")
            if c.get("contractLockId") == lid and set(cnames) <= {it.get("cmd") for it in (c.get("commands") or []) if isinstance(it, dict) and it.get("exitCode") == 0}:
                return 0, f"jstack: 已签发 tree receipt ({pre[:12]}) -> {lp}", c
    if fp.is_file():
        try: fc = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): fc = None
        if isinstance(fc, dict) and fc.get("treeSha") == pre and fc.get("contractLockId") == lid and fc.get("cmds") == cnames:
            return 1, str(fc.get("message") or "验证命令失败"), None
    return None
def run_verify(repo: Path | str | None, *, extra_commands: Iterable[str] = (), sessions_dir: Path | None = None, mode: str = "wait", verify_required: bool = False) -> tuple[int, str, dict[str, object] | None]:
    wroot = resolve_worktree_root(repo); root, rdir = state_root_dir(sessions_dir), receipt_directory(wroot, sessions_dir); rdir.mkdir(parents=True, exist_ok=True)
    with (rdir / ".verify.lock").open("ab") as lf:
        try: fcntl.flock(lf, fcntl.LOCK_EX | (fcntl.LOCK_NB if mode == "worker" else 0))
        except BlockingIOError: return 1, PENDING, None
        ldata = enforce_contract(wroot, sessions_dir); cmds, _, has_cfg = _mandatory_commands(wroot, ldata, extra_commands)
        if verify_required and not has_cfg: raise ContractError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
        if not cmds: return NO_COMMAND, "", None
        pre, lid, cnames = tree(wroot, warn_non_regular=True), ldata.get("lockId") if ldata else None, [c for c, _ in cmds]
        if mode != "retry" and (hit := _check_verify_cache(rdir, root, pre, lid, cnames)) is not None: return hit
        recs = []
        for cmd, tmo in cmds:
            st, to, ms, tail = run_command(wroot, cmd, tmo)
            if st != 0:
                ctail = re.sub(r"[\x00-\x1f\x7f]", " ", tail).strip()
                msg = f"验证命令失败（{'超时' if to else f'退出码 {st}'}）：{cmd}" + (f"\n{ctail}" if ctail else "")
                config.atomic_write(rdir / "last-fail.json", json.dumps({"treeSha": pre, "contractLockId": lid, "cmds": cnames, "cmd": cmd, "exitCode": st, "timedOut": to, "durationMs": ms, "outputTail": tail, "message": msg}, ensure_ascii=False) + "\n", mode=0o600)
                return 1, msg, None
            recs.append({"cmd": cmd, "exitCode": 0, "durationMs": ms, "outputTail": "\n".join(tail.splitlines()[-15:])})
        enforce_contract(wroot, sessions_dir)
        if (post := tree(wroot, warn_non_regular=False)) != pre: raise ContractError("验证期间 Git 工作区发生变化，请在当前版本重新验证")
        pay: dict[str, object] = {"schemaVersion": 2, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repoRoot": str(wroot), "treeSha": post, "contractLockId": lid, "commands": recs}
        pay["hmac"] = _sign_payload(pay, root); ser = json.dumps(pay, ensure_ascii=False, indent=2) + "\n"
        config.atomic_write(rdir / f"{post}.json", ser, mode=0o600); config.atomic_write(rdir / "latest.json", ser, mode=0o600); (rdir / "last-fail.json").unlink(missing_ok=True)
        return 0, f"jstack: 已签发 tree receipt ({post[:12]}) -> {rdir / 'latest.json'}", pay
def run_verify_stop(repo: Path | str | None, *, sessions_dir: Path | None = None, verify_required: bool = False) -> tuple[int, str]:
    wroot = resolve_worktree_root(repo); root, ldata = state_root_dir(sessions_dir), enforce_contract(wroot, sessions_dir)
    cmds, _, has_cfg = _mandatory_commands(wroot, ldata)
    if verify_required and not has_cfg: raise ContractError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
    if not cmds: return NO_COMMAND, ""
    rdir = receipt_directory(wroot, sessions_dir)
    if ((rdir / "latest.json").is_file() or (rdir / "last-fail.json").is_file()) and (hit := _check_verify_cache(rdir, root, tree(wroot, warn_non_regular=False), ldata.get("lockId") if ldata else None, [c for c, _ in cmds])) is not None:
        return hit[0], hit[1]
    cmd = [sys.executable, "-IB", __file__, "_verify-worker", "--repo", str(wroot)] + (["--sessions-dir", str(sessions_dir)] if sessions_dir else []) + (["--verify-required"] if verify_required else [])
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
def check_receipt(repo: Path | str | None, *, pre_push: bool = False, stdin_lines: Iterable[str] | None = None, sessions_dir: Path | None = None) -> dict[str, object] | None:
    wroot = resolve_worktree_root(repo); root, ldata = state_root_dir(sessions_dir), enforce_contract(wroot, sessions_dir)
    _, req_cmds, _ = _mandatory_commands(wroot, ldata); pushed = []
    if pre_push:
        for line in list(sys.stdin if stdin_lines is None else stdin_lines):
            p = line.strip().split()
            if len(p) == 4 and p[1] not in ZERO_OIDS and not p[0].startswith("refs/tags/") and not p[2].startswith("refs/tags/"): pushed.append(p[1])
        if not pushed: return None
    lp = receipt_directory(wroot, sessions_dir) / "latest.json"
    if not lp.is_file(): raise ContractError("缺少树哈希验证回执；请先运行 `jstack verify`")
    try: r = json.loads(lp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): raise ContractError("验证回执文件损坏") from None
    if not isinstance(r, dict) or not _verify_signed(r, root): raise ContractError("验证回执 HMAC 签名无效（疑似被篡改）")
    if not (rtree := str(r.get("treeSha") or "")): raise ContractError("验证回执缺少 treeSha")
    if miss := sorted(req_cmds - {it.get("cmd") for it in (r.get("commands") or []) if isinstance(it, dict) and it.get("exitCode") == 0 and isinstance(it.get("cmd"), str)}):
        raise ContractError(f"验证回执缺少必检命令：{', '.join(miss)}")
    if (ctree := tree(wroot, warn_non_regular=False)) != rtree:
        raise ContractError(f"工作区内容在最后一次验证后已变动（receipt={rtree[:12]} != current={ctree[:12]}）；请重跑 `jstack verify`")
    for sha in pushed:
        if (ptree := os.fsdecode(_run_git(wroot, "rev-parse", f"{sha}^{{tree}}").stdout).strip()) != rtree:
            raise ContractError(f"待推送提交 {sha[:12]} 的树摘要（{ptree[:12]}）与已验证工作树（{rtree[:12]}）不一致；请先提交最新改动或重新验证")
    if isinstance(ts := r.get("timestamp"), str) and ts:
        try:
            if time.time() - float(calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))) > STALE_HINT_SECONDS:
                print("jstack: 提示——当前 tree receipt 生成已超过 24 小时（内容树哈希仍匹配）", file=sys.stderr)
        except ValueError: pass
    return r
def _pre_push_hook(repo: Path | str | None, action: str) -> str:
    hp = resolve_git_common_dir(resolve_worktree_root(repo)) / "hooks/pre-push"
    if action == "status":
        if not hp.exists(): return "uninstalled"
        c = hp.read_text(encoding="utf-8", errors="replace"); return "installed" if (BEGIN_MARKER in c and END_MARKER in c) else "unmanaged"
    _require_main_session()
    if hp.is_symlink(): raise ContractError(f"pre-push hook 不能是符号链接：{hp}")
    if action == "uninstall":
        if not hp.exists(): return "jstack: 未安装 pre-push 门禁"
        if BEGIN_MARKER not in (c := hp.read_text(encoding="utf-8", errors="replace")) or END_MARKER not in c: raise ContractError(f"pre-push hook 非 jstack 管理，拒绝移除：{hp}")
        hp.unlink(); return "jstack: 已卸载 jstack pre-push 门禁"
    quoted = str(Path(__file__).resolve()).replace("'", "'\"'\"'")
    exp = f"#!/usr/bin/env bash\nset -eu\n{BEGIN_MARKER}\nwt_root=$(git rev-parse --show-toplevel)\nvendor_script=\"$wt_root/.jstack/vendor/plugins/flow/skills/route/contract.py\"\nfallback_script='{quoted}'\nif [ -f \"$vendor_script\" ]; then\n  exec python3 -sEB \"$vendor_script\" check-receipt --repo \"$wt_root\" --pre-push\nfi\nexec python3 -sEB \"$fallback_script\" check-receipt --repo \"$wt_root\" --pre-push\n{END_MARKER}\n"
    if hp.exists():
        c = hp.read_text(encoding="utf-8", errors="replace")
        if BEGIN_MARKER not in c or END_MARKER not in c: raise ContractError(f"已存在非 jstack 管理的 pre-push hook：{hp}；请先备份或手动集成")
        if c == exp: os.chmod(hp, 0o755); return f"jstack: 已安装 pre-push 门禁 -> {hp}"
    config.atomic_write(hp, exp, mode=0o755); return f"jstack: 已安装 pre-push 门禁 -> {hp}"
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="contract.py", description="jstack 仓外契约锁与树哈希回执门禁"); sub = p.add_subparsers(dest="top", required=True)
    csub = sub.add_parser("contract", help="管理仓外契约锁与范围校验").add_subparsers(dest="action", required=True)
    pl = csub.add_parser("lock"); pl.add_argument("contract_file"); pl.add_argument("--repo", default=""); pl.add_argument("--base", default="")
    for act in ("unlock", "check"): csub.add_parser(act).add_argument("--repo", default="")
    pcs = csub.add_parser("status"); pcs.add_argument("--repo", default=""); pcs.add_argument("--json", action="store_true")
    pv = sub.add_parser("verify"); pv.add_argument("--repo", default=""); pv.add_argument("--retry", action="store_true"); pv.add_argument("cmd", nargs=argparse.REMAINDER)
    pcr = sub.add_parser("check-receipt"); pcr.add_argument("--repo", default=""); pcr.add_argument("--pre-push", action="store_true")
    psub = sub.add_parser("pre-push").add_subparsers(dest="action", required=True)
    for act in ("install", "uninstall", "status"): psub.add_parser(act).add_argument("--repo", default="")
    sub.add_parser("tree").add_argument("repo")
    pw = sub.add_parser("_verify-worker"); pw.add_argument("--repo", required=True); pw.add_argument("--sessions-dir", default=""); pw.add_argument("--verify-required", action="store_true")
    args = p.parse_args(argv)
    try:
        if args.top == "contract":
            repo = args.repo or None
            if args.action == "lock": lf, pay = lock_contract(repo, args.contract_file, base_commit=args.base or None); print(f"jstack: 已锁定仓外契约 {pay['lockId']} -> {lf}")
            elif args.action == "unlock": print("jstack: 已移除仓外契约锁" if unlock_contract(repo) else "jstack: 当前工作树没有契约锁")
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
            rc, msg, _ = run_verify(args.repo, sessions_dir=Path(args.sessions_dir) if args.sessions_dir else None, mode="worker", verify_required=args.verify_required)
            if msg and rc != 0: print(msg)
            return rc
        elif args.top == "tree": print(tree(Path(args.repo).resolve()))
        elif args.top == "check-receipt": res = check_receipt(args.repo or None, pre_push=args.pre_push); print("jstack: pre-push 门禁放行（无分支树变更）" if res is None else f"jstack: tree receipt 校验通过 ({str(res['treeSha'])[:12]})")
        elif args.top == "pre-push": print(_pre_push_hook(args.repo or None, args.action))
        return 0
    except ContractError as exc: print(f"jstack: {exc}", file=sys.stderr); return 1
if __name__ == "__main__":
    raise SystemExit(main())
