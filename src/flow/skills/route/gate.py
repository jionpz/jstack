#!/usr/bin/env python3
"""Gate evaluator for jstack stage state (JSON session format)."""
from __future__ import annotations
import argparse, hashlib, json, re, subprocess, sys
from pathlib import Path
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path: sys.path.insert(0, _HERE)
import config, contract, stage_table
VERIFY_ESCALATE_AT = 2
HEX_SHA_RE = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
PR_URL_RE = re.compile(r"^https?://.+/(?:pull|merge_requests)/[0-9]+$")
def review_basis(data: dict[str, object], repo: Path, sdir: Path, def_stages: Path | None = None, *, current_tree: str = "") -> str | None:
    tk, base, wroot = str(data.get("ticket") or ""), str(data.get("base") or ""), config.worktree_root(repo)
    if data.get("worktree_rebound") or not data.get("ticket_explicit") or data.get("ticket_inferred") or tk in ("", "-") or not HEX_SHA_RE.fullmatch(base) or not wroot: return None
    if any(not str(data.get(k) or (data.get("repo") if k == "worktree" else "")).strip() or Path(str(data.get(k) or data.get("repo"))).expanduser().resolve() != wroot for k in ("repo", "worktree")): return None
    rc_b, btree = config.git(wroot, "rev-parse", "--verify", base + "^{tree}")
    if rc_b != 0 or not btree or config.validate_repo_config(wroot): return None
    try:
        ctree, head_sha, cfg_p = current_tree or contract.tree(wroot, warn_non_regular=False), config.git(wroot, "rev-parse", "--verify", "HEAD")[1], wroot / ".jstack/config.json"
        if not ctree or cfg_p.is_symlink() or any((wroot / d).is_symlink() for d in (".claude", ".cursor")): return None
        import report, stage_table  # noqa: PLC0415
        sha, has_crit = (lambda p: hashlib.sha256(p.read_bytes()).hexdigest()), (lambda ls: any((s := ln.strip()) and not s.startswith("#") for ln in ls))
        lock, crit, cfg_sha = contract.enforce_contract(wroot, sdir), [], (sha(cfg_p) if cfg_p.is_file() else "")
        if lock and (lb := str(lock.get("baseCommit") or "")) and (not HEX_SHA_RE.fullmatch(lb) or config.git(wroot, "rev-parse", "--verify", lb + "^{tree}")[0] != 0): return None
        if lock and (srel := str(lock.get("contractSourceRel") or "")).lower().endswith(".md"):
            ls = (wroot / srel).read_text(encoding="utf-8").splitlines()
            if (ei := next((i for i in range(1, len(ls)) if ls[i].strip() == "---"), None)) is not None and has_crit(ls[ei + 1 :]): crit.append(["contract", contract.policy_id(lock), lock.get("contractDigest")])
        if ((tcfg := config.tracker_settings(wroot)).get("type") or ("github" if config.remote_id(wroot) else "local")) == "local":
            try: tp = report._local_ticket(wroot, tcfg, tk)
            except ValueError: tp = None
            if tp and not tp.is_symlink() and tp.resolve().is_relative_to(wroot) and has_crit((body := re.sub(r"(?ms)^<!-- jstack-report [^\r\n]*-->\r?\n.*?^<!-- /jstack-report -->\r?\n?", "", tp.read_text(encoding="utf-8"))).splitlines()): crit.append(["ticket", tp.relative_to(wroot).as_posix(), hashlib.sha256(body.encode("utf-8")).hexdigest()])
        dst = def_stages or (Path(__file__).resolve().parent / "stages.md"); sf = config.stages_path_for(wroot, dst)
        if not crit or sf.is_symlink() or not sf.is_file() or "review" not in (rows := stage_table.parse_stage_table(sf.read_text(encoding="utf-8"), require_tool_profile=False)): return None
        rrow, provs, rules = rows["review"], [], []
        for tok in (t for t in (rrow.get("providers") or ()) if str(t).startswith("local:")):
            if (info := stage_table.resolve_provider(str(tok), repo_root=wroot))["status"] != "ok" or not info.get("path") or Path(str(info["path"])).is_symlink(): return None
            provs.append([str(tok), sha(Path(str(info["path"])))])
        if (rsk := dst.parent.parent / "review/SKILL.md").is_file() and not rsk.is_symlink(): provs.append(["flow:review", sha(rsk)])
        for cp in (cp for rp in (wroot / "AGENTS.md", wroot / "CLAUDE.md", wroot / ".claude/rules", wroot / ".cursor/rules") for cp in (sorted(rp.rglob("*")) if rp.is_dir() and not rp.is_symlink() else ([rp] if rp.exists() or rp.is_symlink() else []))):
            if cp.is_symlink() or not cp.resolve().is_relative_to(wroot): return None
            if cp.is_file(): rules.append([cp.relative_to(wroot).as_posix(), sha(cp)])
        return hashlib.sha256(json.dumps([str(wroot), data.get("run_id"), tk, data.get("size"), base, btree, head_sha, ctree, lock.get("baseCommit") if lock else None, contract.policy_id(lock) if lock else None, crit, cfg_sha, sha(sf), rrow.get("gate"), rrow.get("providers"), rrow.get("tool_profile"), rrow.get("tier"), provs, rules, data.get("scope_baseline")], sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    except (OSError, ValueError, contract.ContractError, stage_table.StageTableError, subprocess.SubprocessError): return None
def _verify_repo(data: dict[str, object], fallback: Path) -> tuple[Path | None, bool, str]:
    vrepo, vreq = str(data.get("verify_repo") or data.get("repo") or ""), bool(data.get("verify_required"))
    if vrepo:
        rdir = Path(vrepo)
        return (rdir.resolve(), vreq, "") if rdir.is_dir() else (None, vreq, f"无法找到任务启动时的验证仓库：{vrepo}")
    found = config.find_repo_root(fallback)
    return (fallback.resolve(), vreq, "") if found is None and vreq else ((found.resolve(), vreq, "") if found else (None, vreq, ""))
def _run_verify(state_path: Path, rdir: Path | None, vreq: bool, mode: str, needed: bool, binding: str) -> tuple[int, str]:
    if rdir is None or not needed: return contract.NO_COMMAND, ""
    try:
        sdir = state_path.parent.resolve()
        return contract.run_verify(rdir, sessions_dir=sdir, mode=mode, verify_required=vreq, binding=binding)[:2]
    except (AttributeError, OSError, ValueError, contract.ContractError, subprocess.SubprocessError) as exc:
        return 1, f"无法完成配置的验证命令：{exc}"
def _needs_receipt_check(rdir: Path | None, vreq: bool, lock_data: dict[str, object] | None) -> bool:
    if vreq or (lock_data and lock_data.get("requiredChecks")): return True
    if rdir is None or not (rdir / ".jstack/config.json").is_file(): return False
    try: return config.verify_settings(rdir) is not None
    except ValueError: return True
def _compute_recovery(ok: bool, path: list[str], stage: str, paused: bool, evidence_status: str, codes: list[str], missing: list[str], has_receipt: bool, open_findings: tuple[str, ...] = ()) -> tuple[list[str], dict[str, object]]:
    if paused: return [], {"kind": "human_decision", "hint": '仅在用户明确答复后逐条运行 stage.sh answer "<原问题>" "<决定>"', "commands": []}
    if evidence_status == "running": return ["stage.sh verify"], {"kind": "external_wait", "hint": "验证命令正在运行，等待完成", "commands": ["stage.sh verify"]}
    hard = {"STATE_CORRUPT", "TREE_HASH_FAILED", "CONTRACT_TAMPERED", "SCOPE_VIOLATION", "VERIFY_CONFIG_ERROR", "VERIFY_REQUIRED_MISSING_COMMAND", "RECEIPT_CORRUPT", "RECEIPT_BAD_SIGNATURE"}
    if any(c in hard for c in codes): return ["stage.sh show"], {"kind": "human_decision", "hint": missing[0] if missing else "状态或契约异常，需人工核查", "commands": ["stage.sh show"]}
    if "EXTRA_CHECK_FAILED" in codes:
        cmds = ["stage.sh verify --retry -- <命令>"]
        return cmds, {"kind": "auto_recover", "hint": "重新执行失败的追加检查", "commands": cmds}
    if evidence_status == "failed":
        cmds = ["stage.sh enter execute", "stage.sh verify --retry"]
        return cmds, {"kind": "auto_recover", "hint": "验证失败：修复代码后回 execute，或瞬态失败重试 verify --retry", "commands": cmds}
    if not ok:
        cmds: list[str] = []
        if "verify" in path and evidence_status in ("stale", "unverified"):
            cmds.extend(["stage.sh verify"] if has_receipt else ["stage.sh enter verify", 'stage.sh evidence "<命令> -> <结果>"'])
            if not has_receipt: stage = "verify"
        if open_findings or "REVIEW_MISSING" in codes or "REVIEW_STALE" in codes:
            if stage != "review": cmds.append("stage.sh enter review")
            stage = "review"
            cmds.extend(f'stage.sh review resolution {fid} <处置> "<依据>"' for fid in open_findings)
            if "REVIEW_MISSING" in codes or "REVIEW_STALE" in codes: cmds.append('stage.sh review complete "<结论>"')
        if any(c.startswith("LAND_") for c in codes):
            if stage != "land": cmds.append("stage.sh enter land")
            if any(c.startswith("LAND_") and c != "LAND_PR_MISSING" for c in codes): cmds.append("stage.sh land commit <SHA>")
            if "LAND_PR_MISSING" in codes: cmds.append("stage.sh land pr <URL>")
        if "ARCHIVE_EVIDENCE_MISSING" in codes: cmds.extend(["stage.sh enter archive", 'stage.sh evidence "<做了什么>"'])
        cmds = list(dict.fromkeys(cmds)) or ["stage.sh show"]
        return cmds, {"kind": "auto_recover", "hint": missing[0] if missing else "补齐当前路径未完成的门禁产出", "commands": cmds}
    nxt = path[path.index(stage) + 1] if stage in path and path.index(stage) + 1 < len(path) else ""
    legal = ([f"stage.sh enter {nxt}"] if nxt else []) + ["stage.sh end --report-file -"]
    return legal, {"kind": "none", "hint": "", "commands": legal}
def _projection(ok: bool, missing: list[str], stage: str | None, path: list[str], changed: bool, asks: list[str], *, evidence_status: str, codes: list[str], ci_status: str, legal_next: list[str], recovery: dict[str, object], tree_error: str | None = None, current_tree: str = "") -> dict[str, object]:
    return {
        "ok": ok and not asks, "missing": [*asks, *missing], "stage": stage, "path": path, "changed": changed, "paused": bool(asks), "asks": asks,
        "projection_version": "1.0", "evidence_status": evidence_status, "reason_codes": list(dict.fromkeys(codes)),
        "ci_status": ci_status, "legal_next": legal_next, "recovery": recovery, "tree_error": tree_error, "current_tree": current_tree or None,
    }
def evaluate_gate(state_path: Path, *, mode: str = "wait", fallback_repo: Path | None = None) -> dict[str, object]:
    """Evaluate all gate obligations for a JSON session state file."""
    if not state_path.is_file():
        return _projection(True, [], None, [], False, [], evidence_status="unknown", codes=["NO_ACTIVE_RUN"], ci_status="unobserved", legal_next=["stage.sh start <阶段>,<阶段>,..."], recovery={"kind": "none", "hint": "", "commands": []})
    data = config.load_state(state_path)
    if data is None:
        return _projection(False, ["阶段状态格式损坏"], None, [], False, [], evidence_status="unknown", codes=["STATE_CORRUPT"], ci_status="unobserved", legal_next=["stage.sh show"], recovery={"kind": "human_decision", "hint": "阶段状态文件损坏；备份后清理或重新启动任务", "commands": []})
    return evaluate_snapshot(state_path, data, mode=mode, fallback_repo=fallback_repo)
def evaluate_snapshot(state_path: Path, data: dict, *, mode: str, fallback_repo: Path | None = None) -> dict[str, object]:
    if config.resume_incomplete(state_path, data):
        hint = config.RESUME_INCOMPLETE
        return dict(_projection(False, [hint], None, [], False, [], evidence_status="unknown", codes=["RESUME_INCOMPLETE"], ci_status="unobserved", legal_next=[], recovery={"kind": "auto_recover", "hint": hint, "commands": []}), blockers=[{"code": "RESUME_INCOMPLETE", "message": hint}])
    path = [str(s) for s in (data.get("path") or [])] if isinstance(data.get("path"), list) else []
    stage = str(data.get("stage") or "")
    asks = [str(a) for a in (data.get("ask") or [])] if isinstance(data.get("ask"), list) else []
    if not path or stage not in path:
        return _projection(False, ["阶段状态缺少 path/stage"], stage or None, path, False, asks, evidence_status="unknown", codes=["STATE_CORRUPT"], ci_status="unobserved", legal_next=[], recovery={"kind": "human_decision", "hint": "阶段状态缺少 path/stage", "commands": []})
    fb = fallback_repo if fallback_repo is not None else Path.cwd()
    repo_dir = Path(str(data.get("repo") or "")) if data.get("repo") else fb
    trees = dict(data["trees"]) if isinstance(data.get("trees"), dict) else {}
    start_tree = str(trees.get("start") or data.get("start_tree") or "")
    wroot = config.worktree_root(repo_dir) if repo_dir.is_dir() else None
    is_git, current_tree, tree_error = wroot is not None, "", None
    if wroot is not None:
        try: current_tree = contract.tree(wroot, warn_non_regular=False)
        except (OSError, contract.ContractError, subprocess.SubprocessError) as exc: tree_error = str(exc)
    elif start_tree or data.get("worktree_rebound"):
        tree_error = f"任务仓库不是有效 Git 工作树：{repo_dir}"
    blockers = [{"code": "NEEDS_HUMAN_ASK", "message": q} for q in asks]
    missing: list[str] = []
    codes = ["NEEDS_HUMAN_ASK"] if asks else []
    def block(code: str, hint: str, **details: str) -> None:
        missing.append(hint); codes.append(code); blockers.append({"code": code, "message": hint, **details})
    lock_data, contract_err, binding = None, "", ""
    if is_git:
        try:
            lock_data = contract.enforce_contract(repo_dir, state_path.parent)
            contract.check_rebound_policy(data, repo_dir, lock_data)
            binding = contract.rebound_receipt_binding(data)
        except contract.ContractError as exc:
            contract_err = str(exc); prefix = contract_err.partition(":")[0]
            block(prefix if prefix in ("SCOPE_VIOLATION", "VERIFY_CONFIG_ERROR") else "CONTRACT_TAMPERED", contract_err)
    changed = bool(start_tree and current_tree and start_tree != current_tree)
    if tree_error: block("TREE_HASH_FAILED", f"无法计算工作树摘要：{tree_error}")
    ev_stages = {str(e["stage"]) for e in (data.get("evidence") or []) if isinstance(e, dict) and e.get("stage")}  # type: ignore[union-attr]
    evidence_status, has_receipt = ("unknown" if tree_error else "valid"), False
    if "verify" in path:
        rdir, vreq, verr = _verify_repo(data, fb)
        has_receipt = _needs_receipt_check(rdir, vreq, lock_data) or bool(data.get("explicit_check"))
        if contract_err: evidence_status = "failed"
        elif verr: evidence_status = "failed"; block("VERIFY_CONFIG_ERROR", verr)
        elif mode == "readonly":
            if has_receipt and rdir is not None:
                same_wt = is_git and rdir == repo_dir.resolve()
                res = contract.inspect_receipt(rdir, pre_push=False, sessions_dir=state_path.parent, verify_required=vreq, check_running=True, binding=binding, _tree=(current_tree or None) if same_wt and current_tree else None, _lock=lock_data if same_wt and not contract_err else None)
                evidence_status = {"valid": "valid", "running": "running", "failed": "failed", "stale": "stale", "unverified": "unverified"}.get(str(res["state"]), "unknown")
                if not res["ok"]: block(str(res["reason_code"]), str(res["message"]))
                else:
                    if res["reason_code"] != "RECEIPT_VALID": codes.append(str(res["reason_code"]))
                    if binding:
                        try: contract.check_task_receipt_policy(data, res["receipt"])
                        except contract.ContractError as exc: evidence_status = "stale"; block("RECEIPT_POLICY_MISMATCH", str(exc))
            else:
                if trees.get("verify") and current_tree and trees["verify"] != current_tree:
                    evidence_status = "stale"; block("VERIFY_EVIDENCE_STALE", "verify 证据已过期：记录验证后代码有改动，重新 enter verify 并记录 evidence")
                if "verify" not in ev_stages:
                    block("VERIFY_EVIDENCE_MISSING", 'verify 缺少本阶段的验证结果：先 enter verify，再 evidence "<命令> -> <结果>"')
                    if evidence_status == "valid": evidence_status = "unverified"
        else:
            v_rc, v_out = _run_verify(state_path, rdir, vreq, mode, has_receipt, binding)
            if v_rc == 0:
                if binding or lock_data is not None:
                    try:
                        receipt = contract.check_receipt(rdir if binding else repo_dir, sessions_dir=state_path.parent, binding=binding, verify_required=bool(binding and vreq))
                        if binding:
                            contract.check_task_receipt_policy(data, receipt)
                            if receipt and receipt.get("treeSha") != current_tree: raise contract.ContractError("门禁检查期间工作树已变化，请重新检查")
                    except contract.ContractError as exc: evidence_status = "stale"; block("RECEIPT_INVALID", str(exc))
            elif v_rc == contract.NO_COMMAND:
                if binding and has_receipt:
                    evidence_status = "stale"; block("RECEIPT_INVALID", "验证义务在门禁检查期间发生变化，请重新检查")
                elif lock_data and lock_data.get("requiredChecks"):
                    try: contract.check_receipt(repo_dir, sessions_dir=state_path.parent)
                    except contract.ContractError as exc: evidence_status = "unverified"; block("RECEIPT_MISSING", str(exc))
                if trees.get("verify") and current_tree and trees["verify"] != current_tree:
                    evidence_status = "stale"; block("VERIFY_EVIDENCE_STALE", "verify 证据已过期：记录验证后代码有改动，重新 enter verify 并记录 evidence")
                if "verify" not in ev_stages:
                    block("VERIFY_EVIDENCE_MISSING", 'verify 缺少本阶段的验证结果：先 enter verify，再 evidence "<命令> -> <结果>"')
                    if evidence_status == "valid": evidence_status = "unverified"
            else:
                evidence_status = "failed"
                for line in [ln for ln in v_out.splitlines() if ln] or ["配置的验证命令未能完成"]:
                    block("VERIFY_FAILED", line)
        failures = data.get("failed_checks") or {}
        if not isinstance(failures, dict):
            block("STATE_CORRUPT", "追加检查记录格式错误")
        elif current_tree and current_tree in failures.values():
            evidence_status = "failed"
            block("EXTRA_CHECK_FAILED", "当前版本仍有失败的追加检查，请对原命令执行 verify --retry -- <命令>")
    if "review" in path:
        rev = data.get("review") if isinstance(data.get("review"), dict) else {}
        if (trees.get("review") and current_tree and trees["review"] != current_tree) or (rev.get("complete") and rev.get("reused") and (not is_git or review_basis(data, repo_dir, state_path.parent, current_tree=current_tree) != rev.get("basis"))):
            block("REVIEW_STALE", "review 结论已过期：审查后代码或评审依据有改动，重新 enter review 并记录 review complete")
        if not rev.get("complete"): block("REVIEW_MISSING", 'review 缺少审查结论：先 enter review，再 review complete "<结论>"')
        resolutions = rev.get("resolutions") if isinstance(rev.get("resolutions"), dict) else {}
        for fid, finding in (rev.get("findings") if isinstance(rev.get("findings"), dict) else {}).items():
            if fid not in resolutions: block("REVIEW_FINDING_OPEN", f"review 发现 {fid} 尚未用 review resolution 记录 fixed/dismissed 及原因", finding_id=fid, message=str(finding))
    ci_status = "unobserved"
    if "land" in path:
        land = data.get("land") if isinstance(data.get("land"), dict) else {}
        lc = str(land.get("commit") or ""); valid_hex = bool(HEX_SHA_RE.fullmatch(lc))
        if not valid_hex: block("LAND_COMMIT_MISSING", "land 缺少完整 commit SHA（40 或 64 位十六进制）：先 enter land，再 land commit <SHA>")
        else:
            cat_rc, cat_type = config.git(repo_dir, "cat-file", "-t", lc)
            rev_rc, resolved = config.git(repo_dir, "rev-parse", "--verify", lc)
            anc_rc, _ = config.git(repo_dir, "merge-base", "--is-ancestor", lc, "HEAD")
            if cat_rc != 0 or cat_type != "commit": block("LAND_COMMIT_INVALID", f"land commit {lc} 在任务仓库 {repo_dir} 里不是提交对象，先用 git log 核对")
            elif rev_rc != 0 or lc.lower() != resolved: block("LAND_COMMIT_INVALID", f"land commit {lc} 不是完整对象 id（可能是分支名或短前缀），先在 land 阶段重记")
            elif anc_rc != 0: block("LAND_COMMIT_INVALID", f"land commit {lc} 不在当前 HEAD 的历史里，不能作为本次落地凭据")
        rem_rc, remotes = config.git(repo_dir, "remote")
        if rem_rc == 0 and remotes:
            prs = land.get("prs") if isinstance(land.get("prs"), list) else []
            if not any(PR_URL_RE.match(str(pr)) for pr in prs): block("LAND_PR_MISSING", "land 缺少 PR URL：仓库有 remote，须在 land 阶段记录 land pr <URL>")
            else: codes.append("REMOTE_CI_UNOBSERVED")
            hrc, hsha = config.git(repo_dir, "rev-parse", "HEAD")
            if valid_hex and (hrc != 0 or hsha != lc.lower()): block("LAND_HEAD_DRIFT", f"land commit {lc} 与当前 HEAD 不一致：PR 记录后又有提交，重新 land")
    if "archive" in path and "archive" not in ev_stages:
        block("ARCHIVE_EVIDENCE_MISSING", 'archive 缺少归档记录：先 enter archive，按 flow:archive 做完后 evidence "<做了什么>"')
    if not missing and state_path.is_file() and config.load_state(state_path) != data:
        evidence_status = "stale"; block("VERIFY_STATE_CHANGED", "门禁检查期间任务状态已变化，请在当前绑定重新检查")
    ok = not missing
    open_findings = tuple(b["finding_id"] for b in blockers if "finding_id" in b)
    legal, rec = _compute_recovery(ok, path, stage, bool(asks), evidence_status, codes, missing, has_receipt, open_findings)
    if rec["kind"] == "auto_recover" and (esc := verify_escalation(data.get("verify_streak"), repo_dir)): rec["hint"] = f"{esc} {rec['hint']}"
    return dict(_projection(ok, missing, stage, path, changed, asks, evidence_status=evidence_status, codes=codes, ci_status=ci_status, legal_next=legal, recovery=rec, tree_error=tree_error, current_tree=current_tree), blockers=blockers)
def verify_escalation(streak: object, repo: Path | None) -> str:
    """Deterministic hand-off after repeated verify failures; the method comes from the effective stage table."""
    if not isinstance(streak, int) or streak < VERIFY_ESCALATE_AT: return ""
    method = stage_table.stage_method_path("investigate", Path(__file__), repo)
    where = f"按调查方法 {method} " if method else ""
    return f"验证已连续失败 {streak} 次。停止同法重试，先{where}定位根因，换证据或方法后再改。"
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gate.py"); cp = p.add_subparsers(dest="cmd", required=True).add_parser("check")
    cp.add_argument("state_file", type=Path); cp.add_argument("--mode", default="wait", choices=("readonly", "wait", "retry"))
    cp.add_argument("--repo", default=""); cp.add_argument("--json", action="store_true"); cp.add_argument("--exit-status", action="store_true")
    args = p.parse_args(argv); res = evaluate_gate(args.state_file, mode=args.mode, fallback_repo=Path(args.repo) if args.repo else Path.cwd())
    if args.json: print(json.dumps(res, ensure_ascii=False))
    elif res["missing"]:
        for ln in res["missing"]: print(ln)  # type: ignore[attr-defined]
    elif args.exit_status: print("jstack: 门禁已满足")
    return (0 if res["ok"] else 1) if args.exit_status else 0
if __name__ == "__main__": raise SystemExit(main())
