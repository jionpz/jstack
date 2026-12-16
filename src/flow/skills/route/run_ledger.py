#!/usr/bin/env python3
"""Event-sourced JSONL ledger and JSON session state CLI for jstack."""
from __future__ import annotations

import hashlib, json, os, re, secrets, subprocess, sys, time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path: sys.path.insert(0, _HERE)
import config, contract, gate, recheck, report, stage_table

SESSION_ENV_ORDER = config.SESSION_ENV_ORDER
FINDING_ID_RE, HEX_SHA_RE = re.compile(r"^[A-Za-z0-9_-]+$"), re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$")
PR_URL_RE = re.compile(r"^https://[^/]+/.+/(pull|merge_requests)/[0-9]+")
VALID_SIZES, MUTABLE_SIZES, STALE_SECONDS = ("-", "XS", "S", "M", "L", "XL", "Question"), ("XS", "S", "M", "L", "XL", "Question"), 7 * 86400
SUBAGENT_RUN_COMMANDS = {"evidence", "review", "finding", "resolution", "land", "pr", "default", "decision", "ask"}
MUTATING_COMMANDS = SUBAGENT_RUN_COMMANDS | {"start", "enter", "size", "verify", "answer", "end", "resume", "pending", "settled"}
RECHECK_STAGES = ("verify", "review", "land", "archive")
VERIFY_ESCALATE_AT = 2

class LedgerError(Exception):
    def __init__(self, msg: str, code: int = 1, *, kind: str = "LEDGER_ERROR") -> None:
        super().__init__(msg); self.code, self.kind = code, kind
class UsageError(Exception): pass

_utc_iso = lambda ts=None: datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
_collapse = lambda args: re.sub(r"[\r\n]", " ", " ".join(args)).strip()
_run_root = lambda sdir: sdir.parent / "runs"
_write_state = lambda sf, d: config.atomic_write(sf, json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n")
_repo_of = lambda d: Path(str(d.get("repo") or os.getcwd()))
in_worktree = lambda state, root: state.get("repo") == str(root) and (state.get("worktree") or state["repo"]) == str(root)
def _posix_cksum(data: bytes) -> int:
    crc, n = 0, len(data)
    for b in [*data]:
        crc ^= b << 24
        for _ in range(8): crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if (crc & 0x80000000) else ((crc << 1) & 0xFFFFFFFF)
    while n:
        crc ^= (n & 0xFF) << 24
        for _ in range(8): crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if (crc & 0x80000000) else ((crc << 1) & 0xFFFFFFFF)
        n >>= 8
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF
def _pending_file(sdir: Path, repo: Path | None) -> Path:
    base = str(repo) if repo is not None else (os.environ.get("JSTACK_REPO") or os.getcwd())
    rc, common = config.git(base, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return sdir.parent / "pending" / str(_posix_cksum((common if rc == 0 and common else base).encode("utf-8")))
def _normalize_repo(p: str) -> Path:
    if not Path(p).is_dir(): raise LedgerError(f"任务仓库不存在：{p}")
    phys = Path(p).resolve(); return config.worktree_root(phys) or phys
def _tree_id(repo: Path) -> str:
    if not repo.is_dir(): return ""
    try: return contract.tree(repo.resolve(), warn_non_regular=False)
    except (OSError, contract.ContractError, subprocess.SubprocessError): return ""
def _need_state(sf: Path) -> dict[str, object]:
    if not sf.is_file(): raise LedgerError("还没有阶段记录，先运行 stage.sh start <阶段>,<阶段>,...", kind="RUN_NOT_FOUND")
    if (d := config.load_state(sf)) is None: raise LedgerError("阶段状态格式损坏", kind="STATE_CORRUPT")
    if config.resume_incomplete(sf, d): raise LedgerError(config.RESUME_INCOMPLETE, kind="RESUME_INCOMPLETE")
    return d
def _session_files(sdir: Path):
    return [e for e in sorted(sdir.iterdir()) if e.is_file() and not e.name.endswith((".lock", ".prompt")) and not e.name.startswith((".", "pending."))] if sdir.is_dir() else []
def _append_event(sdir: Path, run_id: str, sid: str, ev: str, payload: dict[str, object], *, tree_sha: str | None = None, actor: str | None = None) -> None:
    if not run_id or not config.safe_id(run_id): return
    ev_dir = _run_root(sdir) / "events"; ev_dir.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _utc_iso(), "event": ev, "run_id": run_id, "session": sid, "tree": tree_sha or None, **({"actor": actor} if actor else {}), **payload}
    path, token = ev_dir / f"{run_id}.jsonl", payload.get("resume_id")
    with config.locked(ev_dir / f"{run_id}.lock"), path.open("a+b") as fh:
        seen = False
        if token:
            fh.seek(0)
            while line := fh.readline():
                complete = line.endswith(b"\n")
                if complete and b'"resume_id"' not in line: continue
                try: row = json.loads(line)
                except ValueError:
                    if not complete: fh.truncate(fh.tell() - len(line))
                    continue
                seen |= isinstance(row, dict) and row.get("resume_id") == token
                if not complete: fh.write(b"\n")
        if not seen: fh.write((json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
        fh.flush()
        if token: os.fsync(fh.fileno())
def _cleanup_stale(sdir: Path) -> None:
    cutoff, cleaned, active = time.time() - STALE_SECONDS, 0, set()
    for e in (sorted(sdir.iterdir()) if sdir.is_dir() else []):
        try: st = e.stat()
        except OSError: continue
        if e.is_dir() and e.name.endswith(".lock.d") and st.st_mtime < cutoff:
            for c in e.iterdir(): c.unlink(missing_ok=True)
            try: e.rmdir()
            except OSError: pass
        elif e.is_file() and e.name.endswith((".lock", ".prompt")) and st.st_mtime < cutoff: e.unlink(missing_ok=True)
        elif e.is_file() and not e.name.startswith((".", "pending.")):
            rid = str((config.load_state(e) or {}).get("run_id") or "")
            if st.st_mtime < cutoff:
                for sfx in ("", ".lock", ".prompt"): (sdir / f"{e.name}{sfx}").unlink(missing_ok=True)
                if (ld := sdir / f"{e.name}.lock.d").is_dir():
                    for c in ld.iterdir(): c.unlink(missing_ok=True)
                    try: ld.rmdir()
                    except OSError: pass
                if rid and config.safe_id(rid): (_run_root(sdir) / "events" / f"{rid}.jsonl").unlink(missing_ok=True); (_run_root(sdir) / "events" / f"{rid}.lock").unlink(missing_ok=True)
                cleaned += 1
            elif rid: active.add(rid)
    ev_dir, done_dir = _run_root(sdir) / "events", _run_root(sdir) / "done"
    for ev in (sorted(ev_dir.glob("*.jsonl")) if ev_dir.is_dir() else []):
        if ev.stem not in active:
            try:
                if ev.stat().st_mtime < cutoff or not (done_dir / f"{ev.stem}.jsonl").is_file(): ev.unlink(missing_ok=True); (ev_dir / f"{ev.stem}.lock").unlink(missing_ok=True)
            except OSError: pass
    if cleaned: print(f"jstack: 已清理 {cleaned} 条过期或孤儿运行记录")
def _print_usage(commands_file: Path, code: int) -> int:
    lines: list[str] = []
    if commands_file.is_file():
        for raw in commands_file.read_text(encoding="utf-8", errors="replace").splitlines():
            p = raw.split("\t", 2)
            if len(p) == 3 and p[0] and not p[0].startswith("#"):
                lines.extend([f"用法：stage.sh {p[1]}", f"      {p[2]}"] if not lines else [f"      stage.sh {p[1]}  {p[2]}"])
    else: lines.append(f"用法：stage.sh <子命令> [...]（缺少 {commands_file}）")
    print("\n".join(lines), file=sys.stdout if code == 0 else sys.stderr); return code
def _demote_prior(data: dict[str, object], *, keep_execute: bool = False, switching: bool = False, keep_review: bool = False) -> None:
    prior, ev = data.setdefault("prior", []), list(data.get("evidence") or []) if isinstance(data.get("evidence"), list) else []
    assert isinstance(prior, list)
    kept = [e for e in ev if keep_execute and isinstance(e, dict) and e.get("stage") not in RECHECK_STAGES]
    old_ev = [e for e in ev if not (keep_execute and isinstance(e, dict) and e.get("stage") not in RECHECK_STAGES)]
    rev, land, trees = (data.get(k) if isinstance(data.get(k), dict) else {} for k in ("review", "land", "trees"))
    kept_k = {"start", "review"} if keep_review else {"start"}
    old_trees, old_rev = {k: v for k, v in trees.items() if k not in kept_k and v}, ({"findings": {}, "resolutions": {}, "complete": ""} if keep_review else rev)
    # Only a ticket handoff is a reportable snapshot. Retries and resumed attempts stay historical.
    ref = data.get("ticket") if switching and data.get("ticket_explicit") and not data.get("ticket_inferred") else None
    if ref or old_ev or old_rev.get("findings") or old_rev.get("resolutions") or old_rev.get("complete") or land.get("commit") or land.get("prs") or old_trees:
        prior.append({"report_ticket": ref, "worktree": data.get("repo"), "evidence": old_ev, "review": old_rev, "land": land, "trees": old_trees})
    data.pop("explicit_check", None)
    if keep_review: rev["reused"] = True
    else: data["review"] = {"findings": {}, "resolutions": {}, "complete": ""}
    data["evidence"], data["land"], data["trees"] = kept, {"commit": "", "prs": []}, {k: trees[k] for k in kept_k if trees.get(k)}
def _mutate(sf: Path, sdir: Path, actor: str | None, fn) -> int:
    with config.locked(sf.with_name(sf.name + ".lock")):
        if (res := fn(d := _need_state(sf))) is None: return 0
        ev_name, payload, tree_sha, msg = res; _write_state(sf, d)
        _append_event(sdir, str(d.get("run_id") or ""), sf.name, ev_name, payload, tree_sha=tree_sha, actor=actor)
        if msg: print(msg)
    return 0
def _cmd_start(args: list[str], sf: Path, sdir: Path, def_stages: Path) -> int:
    size, ticket, repo_opt, idx, texp = os.environ.get("JSTACK_SIZE") or "-", os.environ.get("JSTACK_TICKET") or "", "", 0, bool(os.environ.get("JSTACK_TICKET"))
    while idx < len(args) and args[idx].startswith("-"):
        if args[idx] in ("--size", "--ticket", "--repo") and idx + 1 < len(args) and args[idx + 1]:
            if args[idx] == "--size": size = args[idx + 1]
            elif args[idx] == "--ticket": ticket, texp = args[idx + 1], True
            else: repo_opt = args[idx + 1]
            idx += 2
        else: raise UsageError()
    rest = args[idx:]; rec_sz = len(rest) == 2 and rest[1] == "--recheck-size"
    if not ((len(rest) == 1 or rec_sz) and rest[0]): raise UsageError()
    path_str = rest[0]
    if size not in VALID_SIZES: raise LedgerError(f"未知任务规模：{size}（可用：XS、S、M、L、XL、Question）")
    repo_opt = repo_opt or os.environ.get("JSTACK_REPO", "")
    norm_opt = _normalize_repo(repo_opt) if repo_opt else None
    with config.locked(sf.with_name(sf.name + ".lock")):
        if sf.is_file():
            ex = config.load_state(sf) or {}; rec_repo = str(ex.get("repo") or "")
            rec_path = ",".join(str(x) for x in ex.get("path", [])) if isinstance(ex.get("path"), list) else str(ex.get("path") or "")
            if rec_path == path_str:
                if norm_opt is not None and str(norm_opt) != rec_repo: raise LedgerError(f"本会话的任务仓库已记为 {rec_repo}，不能用 --repo 换成 {norm_opt}")
                if texp and (not ex.get("ticket_explicit") or re.sub(r"[\r\n]", " ", ticket) != ex.get("ticket")):
                    raise LedgerError("当前 ticket 不符；先 stage.sh show，切换子任务用 enter execute --ticket")
                if size != "-" and size != ex.get("size"):
                    raise LedgerError("当前任务规模不符；有意调整请用 stage.sh size")
                if rec_sz and "scope_baseline" not in ex:
                    raise LedgerError("当前任务没有 --recheck-size 基线，不能补记")
                print("jstack: 此路径已经启动，保留当前阶段与证据"); return 0
            raise LedgerError("本会话已有未结束的阶段记录；先 stage.sh show，完成或处理原任务，不能 start 覆盖")
        repo = norm_opt if norm_opt is not None else _normalize_repo(os.getcwd())
        sfile = config.stages_path_for(repo, def_stages)
        if not sfile.is_file(): raise LedgerError(f"找不到阶段表 {sfile}")
        try: known = list(stage_table.parse_stage_table(sfile.read_text(encoding="utf-8"), require_tool_profile=False).keys())
        except (stage_table.StageTableError, OSError) as err: raise LedgerError(f"阶段表 {sfile} 解析失败：{err}") from None
        if not known: raise LedgerError(f"阶段表 {sfile} 里没有解析出任何阶段")
        if "execute" not in known: raise LedgerError(f"阶段表 {sfile} 缺少 execute 阶段")
        stages_list = path_str.split(",")
        if bad := [s or "（空）" for s in stages_list if s not in known]: raise LedgerError(f"不是 stages.md 里的阶段：{', '.join(bad)}。可用的阶段：{' '.join(known)}")
        baseline = None
        if rec_sz:
            if "review" not in known: raise LedgerError("配置的阶段表里没有可追加的 review")
            if ",execute,verify,land," not in f",{path_str},": raise LedgerError("--recheck-size 需要 execute,verify,land 连续相邻的短路径")
            try: baseline = recheck.capture(os.path.realpath(str(repo)))
            except Exception as err: raise LedgerError(f"无法记录改动范围基线：{err}") from None
        sdir.mkdir(parents=True, exist_ok=True); _cleanup_stale(sdir); branch = config.git(repo, "branch", "--show-current")[1]
        supplied = texp
        if not ticket and branch and (m := re.search(r"[Ii]ssue-([0-9]+)", branch)): ticket, texp = f"#{m.group(1)}", True
        ticket, bound_ns = re.sub(r"[\r\n]", " ", ticket or branch or "-"), time.time_ns(); now = bound_ns // 1_000_000_000
        run_id = f"{datetime.fromtimestamp(now, tz=timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{sf.name}"
        if any((_run_root(sdir) / loc / f"{run_id}.jsonl").exists() for loc in ("done", "events")): run_id = f"{run_id}-{time.time_ns()}"
        vrepo, stree, first = config.find_repo_root(repo) or repo, _tree_id(repo), stages_list[0]
        verify_policy = verify_timeout = contract_policy = observation = None; capture_failed = False
        if wroot := config.worktree_root(vrepo):
            try: observation, contract_policy = contract.verify_observation(wroot, sdir), contract.policy_id(contract.load_contract_lock(wroot, sdir))
            except contract.ContractError: capture_failed = True
        try: settings = config.verify_settings(vrepo); verify_policy, verify_timeout, vreq = config.verify_command_id(settings), settings[1] if settings else None, settings is not None
        except ValueError: vreq, capture_failed = True, True
        data: dict[str, object] = {"v": 2, "run_id": run_id, "session": sf.name, "started_at": _utc_iso(now), "started_epoch": int(now), "repo": str(repo), "worktree": str(repo), "verify_repo": str(vrepo) if vrepo != repo else "", "verify_required": vreq, "base": config.git(repo, "rev-parse", "HEAD")[1] or "-", "start_tree": stree, "ticket": ticket, "ticket_explicit": texp, "tickets": [ticket], "size": size, "path": stages_list, "stage": first, "visited": [first], "asks": 0, "ask": [], "evidence": [], "review": {"findings": {}, "resolutions": {}, "complete": ""}, "land": {"commit": "", "prs": []}, "defaults": [], "trees": {"start": stree} if stree else {}, "prior": [], **({"scope_baseline": baseline} if baseline is not None else {}), "verify_policy": verify_policy, "verify_timeout": verify_timeout, "contract_policy": contract_policy, "verify_observation": observation, "verify_bound_ns": bound_ns, "policy_capture_failed": capture_failed}
        if texp and not supplied: data["ticket_inferred"] = True
        _write_state(sf, data); sf.with_name(sf.name + ".prompt").unlink(missing_ok=True)
        _append_event(sdir, run_id, sf.name, "start", {"size": size, "path": path_str, "stage": first, "repo": str(repo), "ticket": ticket}, tree_sha=stree)
        print(f"jstack: 阶段路径 {path_str.replace(',', ' → ')}，当前阶段 {first}")
        if (pp := _pending_file(sdir, repo)).is_file() and pp.stat().st_size > 0:
            pl = [ln for ln in pp.read_text(encoding="utf-8", errors="replace").splitlines() if ln]
            print(f"jstack: 本仓库有 {len(pl)} 条合并后归档待补。逐条查 PR 状态：已合并就按 archive 的“合并后”一段做完并运行 stage.sh settled <PR URL>；没合并就留着，不要自己合并\n" + "\n".join(f"  {ln}" for ln in pl))
    return 0
def _cmd_enter(args: list[str], sf: Path, sdir: Path) -> int:
    if not args or not args[0]: raise UsageError()
    sname, rest, ticket, idx = args[0], args[1:], "", 0
    while idx < len(rest):
        if rest[idx] == "--ticket" and idx + 1 < len(rest) and rest[idx + 1]: ticket, idx = rest[idx + 1], idx + 2
        else: raise UsageError()
    def _fn(d: dict[str, object]):
        plist = [str(x) for x in (d.get("path") or [])] if isinstance(d.get("path"), list) else []
        repo = Path(str(d.get("repo") or os.environ.get("JSTACK_REPO") or os.getcwd()))
        if sname in ("verify", "land") and d.get("scope_baseline") and "review" not in plist:
            try: reason = recheck.recheck(os.path.realpath(str(repo)), d)
            except Exception as err: raise LedgerError(f"未完成范围复核：{err}") from None
            if reason:
                plist = ",".join(plist).replace("verify,land", "verify,review,land", 1).split(",")
                d["path"] = plist; _write_state(sf, d); print(f"jstack: 范围复核追加 review（{reason}）")
        if sname not in plist: raise LedgerError(f"阶段 {sname} 不在路径 {','.join(plist)} 上")
        if sname == "land" and d.get("scope_baseline") and "review" in plist:
            if rm := [str(m) for m in gate.evaluate_gate(sf, mode="readonly", fallback_repo=repo)["missing"] if str(m).startswith("review ")]: raise LedgerError("\n".join(rm))  # type: ignore[attr-defined]
        tk = re.sub(r"[\r\n]", " ", ticket)
        switching = bool(tk and tk != d.get("ticket"))
        if sname == "execute" or switching: _demote_prior(d, switching=switching)
        if ticket:
            d.pop("ticket_inferred", None)
            tks = [str(t) for t in (d.get("tickets") or [])] if isinstance(d.get("tickets"), list) else []
            if switching: d.pop("failed_checks", None); d.pop("verify_streak", None)
            if tk not in tks: tks.append(tk)
            d["tickets"], d["ticket"], d["ticket_explicit"] = tks, tk, True
        d["stage"] = sname; d.setdefault("visited", []).append(sname)  # type: ignore[union-attr]
        sf.with_name(sf.name + ".prompt").unlink(missing_ok=True)
        return "enter", {"stage": sname, "path": ",".join(plist), **({"ticket": tk} if tk else {})}, _tree_id(repo), f"jstack: 当前阶段 {sname}"
    return _mutate(sf, sdir, None, _fn)
def _cmd_size(args: list[str], sf: Path, sdir: Path) -> int:
    if len(args) != 1 or not args[0]: raise UsageError()
    if args[0] not in MUTABLE_SIZES: raise LedgerError(f"未知任务规模：{args[0]}（可用：XS、S、M、L、XL、Question）")
    return _mutate(sf, sdir, None, lambda d: (d.__setitem__("size", args[0]), "size", {"size": args[0]}, _tree_id(_repo_of(d)), f"jstack: 任务规模 {args[0]}")[1:])
def _cmd_evidence(args: list[str], sf: Path, sdir: Path, actor: str | None) -> int:
    if not (text := _collapse(args)): raise LedgerError('证据不能为空，写成 "<命令> -> <结果>"')
    def _fn(d):
        st, sha = str(d.get("stage") or ""), _tree_id(_repo_of(d))
        d.setdefault("evidence", []).append({"stage": st, "text": text})
        if st == "verify" and sha: d.setdefault("trees", {})["verify"] = sha
        return "evidence", {"stage": st, "text": text}, sha, f"jstack: 已记录 {st} 阶段证据：{text}"
    return _mutate(sf, sdir, actor, _fn)
def _cmd_verify(args: list[str], sf: Path, *, receipt_alias: bool = False, run_id: str = "") -> int:
    mode, extra, idx, repo_opt, streak = "wait", [], 0, "", 0
    while idx < len(args):
        if args[idx] == "--retry": mode, idx = "retry", idx + 1
        elif receipt_alias and args[idx] == "--repo" and idx + 1 < len(args) and args[idx + 1]: repo_opt, idx = args[idx + 1], idx + 2
        elif args[idx] == "--":
            if raw := args[idx + 1 :]:
                import shlex  # noqa: PLC0415
                extra = [raw[0] if len(raw) == 1 else shlex.join(raw)]
            break
        else: raise UsageError()
    d = _need_state(sf)
    if run_id and d.get("run_id") != run_id: raise LedgerError(f"找不到活动运行：{run_id}")
    if not isinstance(d.get("path"), list) or "verify" not in d["path"]: raise LedgerError("当前路径不含 verify")
    vrepo = str(d.get("verify_repo") or d.get("repo") or "")
    rdir = Path(vrepo) if vrepo else (config.find_repo_root() or Path.cwd())
    if not rdir.is_dir(): raise LedgerError(f"无法找到任务启动时的验证仓库：{rdir}")
    resolved, vreq = rdir.resolve(), bool(d.get("verify_required"))
    wroot = config.worktree_root(resolved)
    if repo_opt and (wroot is None or config.worktree_root(repo_opt) != wroot): raise LedgerError("请在任务当前绑定的工作树验证")
    def current() -> dict[str, object]:
        state = config.load_state(sf)
        if not state or config.resume_incomplete(sf, state) or any(state.get(k) != d.get(k) for k in ("run_id", "repo", "verify_repo", "verify_binding")): raise LedgerError("验证期间任务绑定已变更，请在当前绑定重新验证")
        return state
    try:
        binding, expected = contract.rebound_receipt_binding(d), None
        if binding: contract.check_rebound_policy(d, resolved, contract.load_contract_lock(resolved, sf.parent))
        else:
            with config.locked(sf.with_name(sf.name + ".lock")):
                cur = current(); original = dict(cur)
                try:
                    try: settings = config.verify_settings(resolved)
                    except ValueError:
                        if not cur.get("verify_policy"): cur["policy_capture_failed"] = True
                        cur["verify_required"] = True; raise
                    cmd_id = config.verify_command_id(settings)
                    if settings:
                        if "verify_policy" in cur and not cur.get("verify_policy") and not cur.get("verify_required"): cur.update(verify_policy=cmd_id, verify_timeout=settings[1])
                        cur["verify_required"] = True
                    try: lock = contract.load_contract_lock(wroot, sf.parent) if wroot else None
                    except contract.ContractError:
                        if not cur.get("contract_policy"): cur["policy_capture_failed"] = True
                        raise
                    if not cur.get("contract_policy") and lock: cur["contract_policy"] = contract.policy_id(lock)
                    if resolved == wroot: expected = contract._verify_provenance(cmd_id, lock, [settings] if settings else [])
                finally:
                    if cur != original: _write_state(sf, cur)
                vreq = bool(cur.get("verify_required"))
        if extra:
            with config.locked(sf.with_name(sf.name + ".lock")):
                cur = current()
                if not cur.get("explicit_check"):
                    cur["explicit_check"] = True
                    _write_state(sf, cur)
        rc, msg, receipt = contract.run_verify(resolved, extra_commands=extra, sessions_dir=sf.parent.resolve(), mode=mode, verify_required=vreq, binding=binding, _expected=expected)
        if rc == 0:
            cur = current()
            if binding: contract.check_task_receipt_policy(cur, receipt)
        if extra and receipt and (rc == 0 or receipt.get("cmd") == extra[0]):
            with config.locked(sf.with_name(sf.name + ".lock")):
                cur = current()
                key = hashlib.sha256(extra[0].encode()).hexdigest()
                failures = cur.setdefault("failed_checks", {})
                if not isinstance(failures, dict):
                    raise LedgerError("追加检查记录格式错误", kind="STATE_CORRUPT")
                if rc == 0:
                    failures.pop(key, None)
                else:
                    failures[key] = receipt["treeSha"]
                if not failures:
                    cur.pop("failed_checks")
                _write_state(sf, cur)
        if rc != contract.NO_COMMAND:
            with config.locked(sf.with_name(sf.name + ".lock")):
                cur = current()
                if rc == 0: cur.pop("verify_streak", None)
                else: cur["verify_streak"] = streak = int(cur.get("verify_streak") or 0) + 1
                _write_state(sf, cur)
    except (AttributeError, OSError, ValueError, contract.ContractError, subprocess.SubprocessError) as err: raise LedgerError(f"无法完成配置的验证命令：{err}") from None
    if rc == 0: print(msg or "jstack: 配置的验证命令通过"); return 0
    if rc == contract.NO_COMMAND: raise LedgerError("仓库没有配置 verify.command")
    raise LedgerError((msg.strip() or "配置的验证命令未能完成") + _escalation(streak, resolved))
def _escalation(streak: int, repo: Path) -> str:
    """Deterministic hand-off after repeated failures; the method comes from the effective stage table."""
    if streak < VERIFY_ESCALATE_AT: return ""
    method = stage_table.stage_method_path("investigate", Path(__file__), repo)
    where = f"按调查方法 {method} " if method else ""
    return f"\njstack: 验证已连续失败 {streak} 次。停止同法重试，先{where}定位根因，换证据或方法后再改。"
def _resolution_logged(sdir: Path, run_id: str, fid: str, resolution: dict) -> bool:
    """A retry may follow a persisted snapshot whose event append failed."""
    log = _run_root(sdir) / "events" / f"{run_id}.jsonl"
    if not log.is_file(): return False
    last = None
    with log.open(encoding="utf-8") as events:
        for number, line in enumerate(events, 1):
            try:
                event = json.loads(line)
                if not isinstance(event, dict): raise ValueError()
            except ValueError: raise LedgerError(f"运行事件日志第 {number} 行损坏", kind="STATE_CORRUPT") from None
            if event.get("id") == fid and event.get("event") in ("finding", "resolution"): last = event
    return bool(last and last["event"] == "resolution" and all(last.get(key) == value for key, value in resolution.items()))
def _cmd_review(args: list[str], sf: Path, sdir: Path, actor: str | None, *, bound_run: tuple[str, Path] | None = None, def_stages: Path | None = None) -> int:
    if len(args) < 2: raise UsageError()
    kind, rest = args[0], args[1:]
    def _fn(d):
        if bound_run:
            run_id, root = bound_run
            if d.get("run_id") != run_id or not in_worktree(d, root): raise LedgerError("当前工作树已无此运行，请重新列出活动运行", kind="RUN_NOT_FOUND")
            if d.get("ask"): raise LedgerError("运行正在等待人工决定，请先查看待答问题", kind="NEEDS_HUMAN_ASK")
        if d.get("stage") != "review": raise LedgerError("先 enter review 再记录审查", kind="WRONG_STAGE")
        rev = d.setdefault("review", {"findings": {}, "resolutions": {}, "complete": ""})
        finds, resos, r, fid, act = rev.setdefault("findings", {}), rev.setdefault("resolutions", {}), rest, "", ""
        if kind in ("finding", "resolution"):
            if len(r) < 2: raise UsageError()
            fid, r = r[0], r[1:]
            if not FINDING_ID_RE.fullmatch(fid): raise LedgerError("review finding ID 只能包含字母、数字、下划线和短横线")
            if kind == "finding" and fid in finds: raise LedgerError(f"review finding ID 已存在：{fid}")
            if kind == "resolution":
                if fid not in finds: raise LedgerError(f"review finding 不存在：{fid}", kind="FINDING_NOT_FOUND")
                if not r: raise UsageError()
                act, r = r[0], r[1:]
                if act not in ("fixed", "dismissed"): raise LedgerError("review resolution 必须是 fixed 或 dismissed")
        elif kind != "complete": raise UsageError()
        if not (text := _collapse(r)): raise LedgerError("review 结论或处置原因不能为空")
        if kind == "finding": finds[fid], entry, ev, pay = text, f"review finding {fid} {text}", "finding", {"id": fid, "text": text}
        elif kind == "resolution":
            resolution = {"action": act, "text": text}
            if bound_run and fid in resos:
                if not isinstance(resos[fid], dict) or not {"action", "text"} <= resos[fid].keys(): raise LedgerError(f"{fid} 的处置记录损坏", kind="STATE_CORRUPT")
                if resos[fid] != resolution: raise LedgerError(f"{fid} 已有处置 {resos[fid]['action']}：{resos[fid]['text']}", kind="RESOLUTION_CONFLICT")
                if _resolution_logged(sdir, bound_run[0], fid, resolution): return None
            resos[fid], entry, ev, pay = resolution, f"review resolution {fid} {act} {text}", "resolution", {"id": fid, **resolution}
        sha = _tree_id(_repo_of(d)) if kind == "complete" else ""
        if kind == "complete":
            rev["complete"], entry, ev, pay = text, f"review complete {text}", "review_complete", {"text": text}
            rev.pop("reused", None)
            if basis := gate.review_basis(d, _repo_of(d), sdir, def_stages, current_tree=sha): rev["basis"] = basis
            else: rev.pop("basis", None)
            if sha: d.setdefault("trees", {})["review"] = sha
        return ev, pay, sha, "" if bound_run else f"jstack: 已记录 {entry}"
    return _mutate(sf, sdir, actor, _fn)
def _cmd_land(args: list[str], sf: Path, sdir: Path, actor: str | None) -> int:
    if len(args) != 2: raise UsageError()
    kind, val = args
    def _fn(d):
        if d.get("stage") != "land": raise LedgerError("先 enter land 再记录落地凭据")
        repo, land = Path(str(d.get("repo") or os.environ.get("JSTACK_REPO") or os.getcwd())), d.setdefault("land", {"commit": "", "prs": []})
        if kind == "commit":
            if not val or not re.fullmatch(r"[0-9a-fA-F]+", val): raise LedgerError("commit 必须是十六进制 SHA")
            if not HEX_SHA_RE.fullmatch(val): raise LedgerError("commit 要写完整的提交 SHA（40 或 64 位十六进制），用 git rev-parse HEAD 取")
            rc, obj = config.git(repo, "cat-file", "-t", val)
            if rc != 0: raise LedgerError(f"commit {val} 在任务仓库 {repo} 里不存在，先用 git log 核对")
            if obj != "commit": raise LedgerError(f"commit 必须是提交对象，{val} 是 {obj}")
            lower = val.lower()
            if config.git(repo, "rev-parse", "--verify", lower) != (0, lower): raise LedgerError("commit 要写完整的提交 SHA，用 git rev-parse HEAD 取")
            if config.git(repo, "merge-base", "--is-ancestor", lower, "HEAD")[0] != 0: raise LedgerError(f"commit {val} 不在当前 HEAD 的历史里，无法作为本次落地凭据")
            if str(land.get("commit") or "").lower() != lower:
                land["prs"] = []
            land["commit"], ev, pay = val, "commit", {"commit": val}
        elif kind == "pr":
            if not PR_URL_RE.match(val): raise LedgerError("PR URL 应指向 pull 或 merge_requests")
            if not (lc := str(land.get("commit") or "")): raise LedgerError("先记录 land commit 再记录 PR URL")
            hrc, hsha = config.git(repo, "rev-parse", "HEAD")
            if hrc != 0 or not hsha: raise LedgerError("无法读取当前 HEAD")
            if hsha != lc.lower(): raise LedgerError(f"当前 HEAD {hsha} 与 land commit {lc} 不一致；先提交并重记 land commit，或恢复到该提交")
            num, (rem_rc, rem_raw) = val.rsplit("/", 1)[-1], config.git(repo, "remote")
            remotes, pr_ref = rem_raw.splitlines(), (f"refs/pull/{num}/head" if "/pull/" in val else f"refs/merge-requests/{num}/head")
            if rem_rc != 0 or not remotes: raise LedgerError("仓库没有 remote，无法核实 PR head")
            try: ls = subprocess.run(["git", "-C", str(repo), "ls-remote", "origin" if "origin" in remotes else remotes[0], pr_ref], env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False)
            except OSError: ls = None
            if not (pr_head := ls.stdout.splitlines()[0].split()[0] if ls and ls.returncode == 0 and ls.stdout.strip() else ""):
                raise LedgerError(f"无法读取 {pr_ref}：PR 不存在、没有权限或网络不可用；核实后再记录")
            if pr_head != lc.lower(): raise LedgerError(f"PR head {pr_head} 与 land commit {lc} 不一致；先推送并确认 PR 指向当前提交")
            land.setdefault("prs", []).append(val); ev, pay = "pr", {"url": val}
        else: raise UsageError()
        return ev, pay, _tree_id(repo), f"jstack: 已记录 land {kind}：{val}"
    return _mutate(sf, sdir, actor, _fn)
def _cmd_default(args: list[str], sf: Path, sdir: Path, actor: str | None) -> int:
    if not (text := _collapse(args)): raise LedgerError('默认决定不能为空，写成 "<决定> -> <理由>"')
    return _mutate(sf, sdir, actor, lambda d: (d.setdefault("defaults", []).append(text), "decision", {"text": text}, _tree_id(_repo_of(d)), f"jstack: 已记录默认决定：{text}")[1:])
def _cmd_ask(args: list[str], sf: Path, sdir: Path, actor: str | None) -> int:
    if not args: raise UsageError()
    text = _collapse(args)
    if "?" not in text and "？" not in text: raise LedgerError("ask 必须包含一条具体问句（? 或 ？）")
    if not re.search(r"\w", text): raise LedgerError("ask 必须包含一条具体问句，不能只有标点")
    def _fn(d):
        asks = d.setdefault("ask", [])
        if text not in asks: asks.append(text); d["asks"] = int(d.get("asks") or 0) + 1; return "ask", {"question": text}, _tree_id(_repo_of(d)), f"jstack: 已排队问题：{text}"
        print(f"jstack: 已排队问题：{text}"); return None
    return _mutate(sf, sdir, actor, _fn)
def _cmd_answer(args: list[str], sf: Path, sdir: Path, run_id: str) -> int:
    if len(args) != 2: raise UsageError()
    question, answer = _collapse(args[:1]), _collapse(args[1:])
    if not answer: raise LedgerError("请记录用户对该问题的明确决定")
    with config.locked(sf.with_name(sf.name + ".lock")):
        d = _need_state(sf)
        rid, pending = str(d.get("run_id") or ""), d.get("ask")
        if not config.safe_id(rid) or (run_id and run_id != rid): raise LedgerError("无法确认活动运行，请先查看 stage.sh status")
        if not isinstance(pending, list) or question not in pending: raise LedgerError("未找到完全匹配的待答问题，请查看 stage.sh status")
        # Keep the question open if its decision cannot be logged.
        _append_event(sdir, rid, sf.name, "answer", {"question": question, "answer": answer}, tree_sha=_tree_id(_repo_of(d)))
        pending.remove(question)
        _write_state(sf, d)
    print(f"jstack: 已记录用户决定，剩余 {len(pending)} 个待答问题")
    return 0
def _cmd_end(args: list[str], sf: Path, sdir: Path) -> int:
    report_file, idx = "", 0
    while idx < len(args):
        if args[idx] == "--report-file" and idx + 1 < len(args) and args[idx + 1]: report_file, idx = args[idx + 1], idx + 2
        else: raise UsageError()
    lock_path, run_id, has_report = sf.with_name(sf.name + ".lock"), "-", False
    with config.locked(lock_path):
        d = _need_state(sf)
        res = gate.evaluate_gate(sf, mode="readonly", fallback_repo=Path(os.environ.get("JSTACK_REPO") or os.getcwd()))
        if not res["ok"]: raise LedgerError("阶段未完成，不能清除记录：" + "\n".join(str(m) for m in res["missing"]))  # type: ignore[index]
        report_text = (sys.stdin.read() if report_file == "-" else (Path(report_file).read_text(encoding="utf-8", errors="replace") if Path(report_file).is_file() else None)) if report_file else None
        if report_file and report_text is None: raise LedgerError(f"运行摘要文件不存在：{report_file}")
        if report_file and not report_text: raise LedgerError("运行摘要不能为空")
        has_report, run_id = bool(report_file), str(d.get("run_id") or "-")
        _append_event(sdir, run_id, sf.name, "end", {"has_report": has_report}, tree_sha=_tree_id(_repo_of(d)))
        row, runs_log = config.build_run_record(d, sf.name, "completed", _utc_iso(), report_text), (sdir.parent / "runs.jsonl")
        runs_log.parent.mkdir(parents=True, exist_ok=True)
        with config.locked(runs_log.with_suffix(".jsonl.lock")), runs_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"); fh.flush()
        ev, done = _run_root(sdir) / "events" / f"{run_id}.jsonl", _run_root(sdir) / "done" / f"{run_id}.jsonl"
        if ev.is_file(): done.parent.mkdir(parents=True, exist_ok=True); os.replace(ev, done); (_run_root(sdir) / "events" / f"{run_id}.lock").unlink(missing_ok=True)
        for sfx in ("", ".prompt"): sf.with_name(sf.name + sfx).unlink(missing_ok=True)
    print(f"jstack: 已清除阶段记录（run {run_id}）")
    if has_report:
        try: report.publish(sdir, run_id)
        except (OSError, ValueError, subprocess.SubprocessError) as err: print(f"jstack: 发布失败：{err}", file=sys.stderr); raise LedgerError(f"本地记录已保存；运行 ./jstack report {run_id} 重试发布") from None
    return 0
def _common_dir(repo: Path) -> Path | None:
    if not repo.is_dir(): return None
    rc, out = config.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(out).resolve() if rc == 0 and out else None
def _other_runs(sdir: Path, cur_sf: Path, cur_repo: Path) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []; cur_common = _common_dir(cur_repo)
    for p in _session_files(sdir):
        if p == cur_sf or not (d := config.load_state(p)) or not d.get("run_id"): continue
        other_repo = str(d.get("repo") or "")
        if (cur_common is not None and other_repo and _common_dir(Path(other_repo)) == cur_common) or config.same_repository(other_repo, cur_repo):
            rows.append({"run_id": d.get("run_id"), "session": p.name, "worktree": d.get("worktree") or other_repo, "stage": d.get("stage"), "ticket": d.get("ticket"), "started_at": d.get("started_at")})
    return sorted(rows, key=lambda r: str(r.get("started_at") or ""))
def _cmd_show_or_status(cmd: str, args: list[str], sf: Path) -> int:
    if cmd == "show":
        if args: raise UsageError()
        if not sf.is_file(): print("none"); return 0
        d = _need_state(sf); rev, land = (d.get(k) if isinstance(d.get(k), dict) else {} for k in ("review", "land"))
        out = [f"{k} {','.join(str(x) for x in v) if k == 'path' and isinstance(v, list) else v}" for k in ("path", "stage", "started_at", "run_id", "repo", "ticket", "size", "asks", "base") if (v := d.get(k)) is not None]
        out += [f"evidence {e.get('stage')} {e.get('text')}" for e in (d.get("evidence") or []) if isinstance(e, dict)] + [f"review finding {fid} {txt}" for fid, txt in (rev.get("findings") or {}).items()] + [f"review resolution {fid} {r.get('action')} {r.get('text')}" for fid, r in (rev.get("resolutions") or {}).items() if isinstance(r, dict)]
        if rev.get("complete"): out.append(f"review complete {rev['complete']}")
        if land.get("commit"): out.append(f"land commit {land['commit']}")
        out += [f"land pr {pr}" for pr in (land.get("prs") or [])] + [f"default {df}" for df in (d.get("defaults") or [])] + [f"ask {q}" for q in (d.get("ask") or [])]
        if (rstr := str(d.get("verify_repo") or d.get("repo") or "")) and Path(rstr).is_dir():
            try:
                rd = contract.receipt_directory(contract.resolve_worktree_root(rstr), sf.parent)
                if (rf := rd / "latest.json" if (rd / "latest.json").is_file() else (rd / "last-fail.json")).is_file() and rf.stat().st_size > 0: out.append(f"verify receipt {rf.read_text(encoding='utf-8', errors='replace').rstrip()}")
            except (OSError, contract.ContractError): pass
        print("\n".join(out)); return 0
    if any(tok != "--json" for tok in args): raise UsageError()
    as_json, fb = "--json" in args, Path(os.environ.get("JSTACK_REPO") or os.getcwd())
    if not sf.is_file():
        if cmd == "gate": res = gate.evaluate_gate(sf, mode="readonly", fallback_repo=fb); print(json.dumps(res, ensure_ascii=False) if as_json else "jstack: 门禁已满足"); return 0
        others = _other_runs(sf.parent, sf, fb)
        if as_json:
            wt, codes = config.worktree_root(fb) or fb, ["NO_ACTIVE_RUN", *(["OTHER_ACTIVE_RUNS"] if others else [])]
            rec = {"kind": "human_decision" if others else "none", "hint": "发现同仓库其他未结束运行，请显式 resume，不自动接管" if others else "", "commands": ["stage.sh resume --ticket <ref>"] if others else []}
            print(json.dumps({"active": False, "projection_version": "1.0", "identity": {"session": sf.name, "repo": str(fb), "worktree": str(wt)}, "evidence_status": "unknown", "reason_codes": codes, "ci_status": "unobserved", "legal_next": ["stage.sh resume --ticket <ref>"] if others else ["stage.sh start <阶段>,<阶段>,..."], "recovery": rec, "other_runs": others}, ensure_ascii=False))
        else: print("none")
        return 0
    d, res = config.load_state(sf), gate.evaluate_gate(sf, mode="readonly", fallback_repo=fb)
    if d is None:
        if cmd == "gate": print(json.dumps(res, ensure_ascii=False) if as_json else "\n".join(str(m) for m in res["missing"])); return 1  # type: ignore[attr-defined]
        if as_json:
            print(json.dumps({"active": True, "session": sf.name, "ok": False, "missing": res["missing"], "projection_version": res["projection_version"], "identity": {"session": sf.name, "repo": str(fb), "worktree": str(config.worktree_root(fb) or fb)}, "evidence_status": res["evidence_status"], "reason_codes": res["reason_codes"], "ci_status": res["ci_status"], "legal_next": res["legal_next"], "recovery": res["recovery"], "other_runs": _other_runs(sf.parent, sf, fb)}, ensure_ascii=False)); return 1
        raise LedgerError("阶段状态格式损坏")
    if cmd == "gate": print(json.dumps(res, ensure_ascii=False) if as_json else ("\n".join(str(m) for m in res["missing"]) if res["missing"] else "jstack: 门禁已满足")); return 0 if res["ok"] else 1  # type: ignore[attr-defined]
    repo_p = Path(str(d.get("repo") or fb)); others = _other_runs(sf.parent, sf, repo_p)
    ident = {"run_id": d.get("run_id"), "session": sf.name, "repo": d.get("repo"), "worktree": d.get("worktree") or d.get("repo"), "ticket": d.get("ticket"), "stage": res["stage"]}
    pay = {"active": True, "run_id": d.get("run_id"), "session": sf.name, "repo": d.get("repo"), "size": d.get("size"), "stage": res["stage"], "path": res["path"], "ok": res["ok"], "missing": res["missing"], "paused": res["paused"], "asks": res["asks"], "projection_version": res["projection_version"], "identity": ident, "evidence_status": res["evidence_status"], "reason_codes": res["reason_codes"], "ci_status": res["ci_status"], "legal_next": res["legal_next"], "recovery": res["recovery"], "tree_error": res["tree_error"], "other_runs": others}
    if as_json: print(json.dumps(pay, ensure_ascii=False))
    else:
        print(f"run: {pay['run_id']} ({pay['session']})\nstage: {pay['stage']} ({' → '.join(res['path']) if isinstance(res['path'], list) else ''})\nevidence: {res['evidence_status']} | ci: {res['ci_status']}\ngate: {'ok' if pay['ok'] else len(pay['missing'])} missing")  # type: ignore[arg-type]
        for m in res["missing"]: print(f"  - {m}")  # type: ignore[attr-defined]
        for q in res["asks"]: print(f"ask: {q}")  # type: ignore[attr-defined]
        if res["legal_next"]: print(f"next: {', '.join(res['legal_next'])}")  # type: ignore[arg-type]
        if others: print(f"other runs: {len(others)} (use resume --ticket)")
    return 0
def _cmd_events(args: list[str], sdir: Path, run_opt: str, sf: Path | None) -> int:
    trun, idx = run_opt, 0
    while idx < len(args):
        if args[idx] == "--run" and idx + 1 < len(args) and args[idx + 1]: trun, idx = args[idx + 1], idx + 2
        else: raise UsageError()
    if not trun and sf and sf.is_file(): trun = str((config.load_state(sf) or {}).get("run_id") or "")
    if not trun or not config.safe_id(trun): raise LedgerError("需要有效的 --run <run-id> 或活动会话")
    for sub in ("events", "done"):
        if (cand := _run_root(sdir) / sub / f"{trun}.jsonl").is_file(): sys.stdout.write(cand.read_text(encoding="utf-8")); return 0
    raise LedgerError(f"找不到运行事件日志：{trun}")
def _rebind_worktree(d: dict[str, object], repo_val: str, sdir: Path) -> tuple[Path, Path]:
    if any(os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")): raise ValueError("换绑时不能通过环境变量覆盖 Git 工作树、仓库或索引")
    src, bound, dst = Path(str(d.get("repo") or "")).expanduser(), Path(str(d.get("worktree") or d.get("repo") or "")).expanduser(), config.worktree_root(repo_val)
    if not src.is_absolute() or not bound.is_absolute() or config.worktree_root(src) != src.resolve() or bound.resolve() != src.resolve(): raise ValueError("原运行未绑定到可用的 Git 工作树")
    src = src.resolve()
    if dst is None or dst == src or (common := _common_dir(src)) is None or _common_dir(dst) != common: raise ValueError("换绑目标必须是同一 Git 仓库的另一棵工作树")
    base = str(d.get("base") or "")
    if not HEX_SHA_RE.fullmatch(base) or config.git(dst, "merge-base", "--is-ancestor", base, "HEAD")[0]: raise ValueError("目标工作树的 HEAD 必须包含任务原始基线提交")
    if Path(str(d.get("verify_repo") or src)).expanduser().resolve() != src: raise ValueError("原运行使用独立验证目录，不能换绑")
    if d.get("policy_capture_failed"): raise ValueError("无法确认原任务的契约或验证历史，拒绝换绑")
    source_policy, target_policy = contract.policy_id(contract.load_contract_lock(src, sdir)), contract.policy_id(contract.enforce_contract(dst, sdir))
    if any(p is not None and p != target_policy for p in (d.get("contract_policy"), source_policy)): raise ValueError("请先在目标工作树锁定相同的契约文件和原始契约基线，再换绑")
    target_observation, target_settings = contract.verify_observation(dst, sdir), config.verify_settings(dst)
    new_verify, new_timeout, old_verify, old_timeout = config.verify_command_id(target_settings), (target_settings[1] if target_settings else None), d.get("verify_policy"), d.get("verify_timeout")
    if ("verify_policy" not in d or (old_verify and "verify_timeout" not in d)) and config.git(dst, "rev-parse", base + "^{tree}") == (0, d.get("start_tree")):
        rc, raw = config.git_bytes(dst, "show", base + ":.jstack/config.json")
        if rc == 0:
            historical = config.parse_verify_settings(json.loads(raw)); recovered = config.verify_command_id(historical)
            if "verify_policy" not in d: old_verify = recovered
            if historical and old_verify == recovered: old_timeout = historical[1]
    if old_verify is None:
        retained_policy, binding = (target_policy if d.get("contract_policy") or source_policy else None), contract.rebound_receipt_binding(d)
        if (d.get("verify_required") or config.verify_settings(src) is not None or contract.verify_observation(src, sdir) != d.get("verify_observation")
                or (binding and contract.verify_observation(src, sdir, binding)) or contract.has_unattributed_verify_receipts(src, sdir, retained_policy, d.get("verify_bound_ns"), binding)):
            raise ValueError("无法确认原运行的 verify.command，拒绝换绑")
    elif old_verify != new_verify or old_timeout != new_timeout: raise ValueError("换绑不能丢失或替换原任务的 verify.command 或 timeout_s")
    if (baseline := d.get("scope_baseline")) is not None:
        if not isinstance(baseline, dict) or baseline.get("root") != str(src): raise ValueError("原工作树的范围基线不匹配")
        baseline.setdefault("origin_root", str(src)); baseline["root"] = str(dst)
    d.update(repo=str(dst), worktree=str(dst), verify_repo="", verify_required=new_verify is not None, verify_policy=new_verify, verify_timeout=new_timeout, contract_policy=target_policy, verify_observation=target_observation, worktree_rebound=True, verify_bound_ns=time.time_ns(), verify_binding=secrets.token_hex(16))
    return src, dst
def _finish_resume(src: Path, dst: Path, d: dict[str, object], pending: dict[str, object]) -> int:
    run_id, event, errors = str(d["run_id"]), pending["event"], []
    for p in (dst, src) if dst != src and not src.exists() else (dst,):
        try: p.with_name(p.name + ".prompt").unlink(missing_ok=True)
        except OSError as err: errors.append(str(err))
    try: _append_event(dst.parent, run_id, dst.name, "resume", event, tree_sha=pending["tree"])  # type: ignore[arg-type]
    except OSError as err: errors.append(str(err))
    if errors: raise OSError(f"{config.RESUME_INCOMPLETE}：{'; '.join(errors)}")
    del d["resume_pending"]; _write_state(dst, d)
    print(f"jstack: 已在 {d['ticket']} 的 {d['stage']} 阶段续跑 {run_id}"); return 0
def _can_keep_review(d: dict[str, object], wroot: Path, sdir: Path, dstages: Path, cur_tree: str) -> bool:
    rev, trees = d.get("review"), d.get("trees")
    if "review" not in (d.get("path") or []) or d.get("worktree_rebound") or d.get("ask") or d.get("failed_checks") or not isinstance(rev, dict) or not rev.get("complete") or not isinstance(rev.get("basis"), str) or not rev["basis"]: return False
    finds, resos = rev.get("findings"), rev.get("resolutions")
    if not isinstance(finds, dict) or not isinstance(resos, dict) or any(fid not in resos or not isinstance(resos[fid], dict) or resos[fid].get("action") not in ("fixed", "dismissed") or not str(resos[fid].get("text") or "").strip() for fid in finds): return False
    if not isinstance(trees, dict) or not trees.get("review") or trees["review"] != cur_tree or contract.inspect_receipt(wroot, sessions_dir=sdir, verify_required=False, _tree=cur_tree)["reason_code"] in ("VERIFY_FAILED", "RECEIPT_SUPERSEDED_BY_FAILURE", "RECEIPT_CORRUPT", "RECEIPT_BAD_SIGNATURE", "CONTRACT_TAMPERED", "SCOPE_VIOLATION", "VERIFY_CONFIG_ERROR"): return False
    return gate.review_basis(d, wroot, sdir, dstages, current_tree=cur_tree) == rev.get("basis")
def _cmd_resume(args: list[str], sf: Path, sdir: Path, dstages: Path | None = None) -> int:
    rest, repo_opt = list(args), ""
    if rest and rest[0] == "--repo":
        if len(rest) < 2 or not rest[1]: raise UsageError()
        repo_opt, rest = str(_normalize_repo(rest[1])), rest[2:]
    repo_val, rebind = (repo_opt or os.environ.get("JSTACK_REPO") or os.getcwd()), (len(rest) == 6 and rest[-1] == "--rebind-worktree")
    if rebind:
        if not repo_opt: raise LedgerError("换绑必须用 --repo 显式指定目标工作树")
        rest.pop()
    try:
        if len(rest) == 2 and rest[0] == "--ticket" and rest[1]:
            common, rows = _common_dir(Path(repo_val)), []
            with config.locked(sdir / ".locks/resume"): snapshots = [(p.name, config.load_state(p)) for p in _session_files(sdir)]
            for sid, d in snapshots:
                if not d: continue
                r = config.build_run_record(d, sid, "unfinished", "")
                if r["run_id"] != "-" and r["worktree"] and rest[1] in (r["tickets"] or [r["ticket"]]):  # type: ignore[operator]
                    if config.same_repository(r["repo"], repo_val) or (common is not None and _common_dir(Path(str(r["repo"]))) == common): rows.append(r)
            for r in sorted(rows, key=lambda x: str(x.get("started_at") or "")): print(json.dumps(r, ensure_ascii=False, separators=(",", ":")))
            return 0
        if len(rest) == 5 and rest[0] and rest[1] == "--from-session" and rest[2] and rest[3] == "--ticket" and rest[4]:
            run_id, old_sid, tk = rest[0], rest[2], rest[4]
            if not config.safe_id(old_sid): raise LedgerError("旧会话 ID 不能用作文件名")
            src, dst = sdir / old_sid, sf
            with ExitStack() as locks:
                for p in sorted({src, dst}): locks.enter_context(config.locked(p.with_name(p.name + ".lock")))
                locks.enter_context(config.locked(sdir / ".locks/resume"))
                if src == dst and not rebind: raise ValueError("续跑需要新的会话")
                request, owner = [old_sid, dst.name, run_id, tk, str(config.worktree_root(repo_val) or Path(repo_val).resolve()), rebind], (dst if dst.exists() else src)
                d = config.load_state(owner)
                if d and isinstance(pending := d.get("resume_pending"), dict):
                    if d.get("session") != dst.name or pending.get("request") != request: raise ValueError(config.RESUME_INCOMPLETE)
                    if owner != dst: os.replace(src, dst)
                    return _finish_resume(src, dst, d, pending)
                if not d or owner != src: raise ValueError("原会话已无阶段记录，或新会话已有任务")
                if config.resume_incomplete(src, d): raise ValueError(config.RESUME_INCOMPLETE)
                plist, stage = [str(x) for x in (d.get("path") or [])] if isinstance(d.get("path"), list) else [], str(d.get("stage") or "")
                if not plist or not stage: raise ValueError("阶段记录缺少 path/stage")
                if d.get("run_id") != run_id: raise ValueError("运行 ID 与原会话不符")
                if str(d.get("ticket") or "") != tk: raise ValueError("当前 ticket 与原运行不符")
                location, keep_rev, cur_tree = {}, False, ""
                if rebind: old_wt, new_wt = _rebind_worktree(d, repo_val, sdir); location = {"from_worktree": str(old_wt), "worktree": str(new_wt)}
                else:
                    if not config.same_repository(d.get("repo"), repo_val): raise ValueError("请在原运行的仓库续跑")
                    cwt, rwt = config.worktree_root(repo_val), Path(str(d.get("worktree") or d.get("repo") or "")).expanduser()
                    if not cwt or not rwt.is_absolute() or rwt.resolve() != cwt: raise ValueError("请在原运行的 Git 工作树续跑")
                    if not d.get("worktree_rebound") and not d.get("verify_required"):
                        try:
                            rd = contract.receipt_directory(contract.resolve_worktree_root(repo_val), sdir)
                            if (rd / "latest.json").is_file() or (rd / "last-fail.json").is_file(): d["verify_required"] = True
                        except contract.ContractError: pass
                    cur_tree = _tree_id(cwt) if cwt else ""
                    keep_rev = bool(cwt and cur_tree and _can_keep_review(d, cwt, sdir, dstages or (Path(__file__).resolve().parent / "stages.md"), cur_tree))
                recheck = tuple(s for s in RECHECK_STAGES if not (keep_rev and s == "review"))
                ns = next((s for s in plist if s in recheck and RECHECK_STAGES.index(s) <= RECHECK_STAGES.index(stage)), stage) if stage in RECHECK_STAGES else stage
                _demote_prior(d, keep_execute=not rebind, keep_review=keep_rev); d["stage"], d["session"] = ns, sf.name; d.setdefault("visited", []).append(ns)  # type: ignore[union-attr]
                pending = {"request": request, "event": {"from_session": old_sid, "ticket": tk, "stage": ns, **location, "resume_id": secrets.token_hex(16)}, "tree": cur_tree or _tree_id(_repo_of(d))}
                d["resume_pending"] = pending; _write_state(src, d)
                if src != dst: os.replace(src, dst)
                return _finish_resume(src, dst, d, pending)
    except (OSError, ValueError, contract.ContractError, subprocess.SubprocessError) as err: raise LedgerError(f"续跑失败：{err}") from None
    raise UsageError()
def _cmd_pending(args: list[str], sdir: Path, sf: Path | None, settled: bool) -> int:
    repo = Path(str((config.load_state(sf) or {}).get("repo") or "")) if sf and sf.is_file() else None
    pp = _pending_file(sdir, repo if repo and str(repo) else None)
    if settled:
        if len(args) != 1 or not args[0]: raise UsageError()
        with config.locked(pp.with_suffix(".lock")):
            lines = pp.read_text(encoding="utf-8", errors="replace").splitlines() if pp.is_file() else []
            if not any(ln.split(" ", 1)[0] == args[0] for ln in lines): raise LedgerError(f"待补清单里没有 {args[0]}")
            if kept := [ln for ln in lines if ln and ln.split(" ", 1)[0] != args[0]]: config.atomic_write(pp, "\n".join(kept) + "\n")
            else: pp.unlink(missing_ok=True)
        print(f"jstack: 已清掉待补：{args[0]}"); return 0
    if not args: sys.stdout.write(pp.read_text(encoding="utf-8", errors="replace") if pp.is_file() and pp.stat().st_size > 0 else "none\n"); return 0
    if not (text := _collapse(args)): raise LedgerError('待补不能为空，写成 "<PR URL> <还剩什么>"')
    url = text.split(" ", 1)[0]
    with config.locked(pp.with_suffix(".lock")):
        lines = pp.read_text(encoding="utf-8", errors="replace").splitlines() if pp.is_file() else []
        config.atomic_write(pp, "\n".join([ln for ln in lines if ln and ln.split(" ", 1)[0] != url] + [text]) + "\n")
    print(f"jstack: 已记录合并后归档待补：{text}"); return 0
def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent; cfile, dstages, raw = here / "commands.txt", here / "stages.md", list(sys.argv[1:] if argv is None else argv)
    ex_sid, ex_run = None, ""
    while raw and raw[0] in ("--commands", "--session", "--run"):
        fl = raw.pop(0)
        if not raw: return _print_usage(cfile, 2)
        val = raw.pop(0)
        if fl == "--commands": cfile = Path(val)
        elif fl == "--session": ex_sid = val
        elif config.safe_id(val): ex_run = val
        else: return _print_usage(cfile, 2)
    cmd, rest = (raw[0], raw[1:]) if raw else ("", [])
    if cmd in ("-h", "--help", "help"): return _print_usage(cfile, 2 if rest else 0)
    sdir, actor = config.state_directory(), os.environ.get("JSTACK_SUBAGENT_ID") or None
    try:
        if cmd == "events" and (ex_run or "--run" in rest): return _cmd_events(rest, sdir, ex_run, None)
        if cmd == "check-receipt" and "--pre-push" in rest: return contract.main([cmd, *rest])
        sid = ex_sid or next((os.environ[k] for k in config.SESSION_ENV_ORDER if os.environ.get(k)), "")
        if ex_run and cmd not in ("contract", "pre-push"):
            sf = next((p for p in _session_files(sdir) if (config.load_state(p) or {}).get("run_id") == ex_run), None)
            if sf is None: raise LedgerError(f"找不到活动运行：{ex_run}")
        else: sf = sdir / sid if config.safe_id(sid) and not ex_run else None
        active = config.load_state(sf) if sf is not None else None
        if ex_run and sf is not None and (not active or active.get("run_id") != ex_run): raise LedgerError(f"找不到活动运行：{ex_run}")
        if active and sf is not None and cmd not in ("resume", "gate", "status", "events") and config.resume_incomplete(sf, active): raise LedgerError(config.RESUME_INCOMPLETE)
        if cmd == "check-receipt" and active and sf is not None:
            with config.locked(sf.with_name(sf.name + ".lock")):
                current = _need_state(sf)
                if current.get("run_id") != active.get("run_id"): raise LedgerError("核对期间任务已变更，请重新核对回执")
                return contract.main([cmd, *rest], bound_run=current)
        if cmd != "start" and active and active.get("repo") and not os.environ.get("JSTACK_REPO"): os.environ["JSTACK_REPO"] = str(active["repo"])
        if cmd == "receipt" and sf is not None and (ex_run or (active and active.get("worktree_rebound"))):
            if actor: raise LedgerError("子代理不能验证任务；请将结果交给主会话")
            return _cmd_verify(rest, sf, receipt_alias=True, run_id=ex_run)
        if cmd in ("contract", "pre-push", "receipt", "check-receipt"): return contract.main(["verify" if cmd == "receipt" else cmd, *rest], session_id=ex_sid)
        if sf is None and cmd == "answer": raise LedgerError("需要活动会话或 --run <运行 ID> 才能记录答复")
        if sf is None: print(f"jstack: 会话 id {sid} 不能用作文件名，阶段门禁不生效" if sid else "jstack: 这个 harness 没有会话 id，阶段门禁不生效"); return 0
        if actor and cmd in MUTATING_COMMANDS and (not ex_run or cmd not in SUBAGENT_RUN_COMMANDS):
            raise LedgerError("子代理不能执行该生命周期命令；请交给主会话" if ex_run else "子代理不能修改主会话阶段记录；请将结果交给主会话")
        dispatch = {"start": lambda: _cmd_start(rest, sf, sdir, dstages), "enter": lambda: _cmd_enter(rest, sf, sdir), "size": lambda: _cmd_size(rest, sf, sdir), "evidence": lambda: _cmd_evidence(rest, sf, sdir, actor), "verify": lambda: _cmd_verify(rest, sf, run_id=ex_run), "review": lambda: _cmd_review(rest, sf, sdir, actor, def_stages=dstages), "finding": lambda: _cmd_review(["finding", *rest], sf, sdir, actor, def_stages=dstages), "resolution": lambda: _cmd_review(["resolution", *rest], sf, sdir, actor, def_stages=dstages), "land": lambda: _cmd_land(rest, sf, sdir, actor), "pr": lambda: _cmd_land(["pr", *rest], sf, sdir, actor), "default": lambda: _cmd_default(rest, sf, sdir, actor), "decision": lambda: _cmd_default(rest, sf, sdir, actor), "ask": lambda: _cmd_ask(rest, sf, sdir, actor), "answer": lambda: _cmd_answer(rest, sf, sdir, ex_run), "end": lambda: _cmd_end(rest, sf, sdir), "show": lambda: _cmd_show_or_status("show", rest, sf), "gate": lambda: _cmd_show_or_status("gate", rest, sf), "status": lambda: _cmd_show_or_status("status", rest, sf), "events": lambda: _cmd_events(rest, sdir, ex_run, sf), "resume": lambda: _cmd_resume(rest, sf, sdir, dstages), "pending": lambda: _cmd_pending(rest, sdir, sf, settled=False), "settled": lambda: _cmd_pending(rest, sdir, sf, settled=True)}
        return dispatch[cmd]() if cmd in dispatch else _print_usage(cfile, 2)
    except UsageError: return _print_usage(cfile, 2)
if __name__ == "__main__":
    try: raise SystemExit(main())
    except LedgerError as error: print(f"jstack: {error}", file=sys.stderr); raise SystemExit(error.code)
