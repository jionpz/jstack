#!/usr/bin/env python3
"""Gate evaluator for jstack stage state (JSON session format)."""
from __future__ import annotations
import argparse, json, re, subprocess, sys
from pathlib import Path
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path: sys.path.insert(0, _HERE)
import config, contract
HEX_SHA_RE = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
PR_URL_RE = re.compile(r"^https?://.+/(?:pull|merge_requests)/[0-9]+$")
def _run_verify(state_path: Path, data: dict[str, object], mode: str, fallback: Path) -> tuple[int, str]:
    vrepo, vreq = str(data.get("verify_repo") or data.get("repo") or ""), bool(data.get("verify_required"))
    if vrepo:
        rdir = Path(vrepo)
        if not rdir.is_dir(): return 1, f"无法找到任务启动时的验证仓库：{vrepo}"
    else:
        found = config.find_repo_root(fallback)
        if found is None:
            if not vreq: return contract.NO_COMMAND, ""
            rdir = fallback.resolve()
        else: rdir = found.resolve()
    if not (rdir / ".jstack/config.json").is_file() and not vreq: return contract.NO_COMMAND, ""
    try:
        res, sdir = rdir.resolve(), state_path.parent.resolve()
        if mode == "stop": return contract.run_verify_stop(res, sessions_dir=sdir, verify_required=vreq)
        return contract.run_verify(res, sessions_dir=sdir, mode=mode, verify_required=vreq)[:2]
    except (AttributeError, OSError, ValueError, contract.ContractError, subprocess.SubprocessError) as err:
        return 1, f"无法完成配置的验证命令：{err}"
def evaluate_gate(state_path: Path, *, mode: str = "wait", fallback_repo: Path | None = None) -> dict[str, object]:
    """Evaluate all gate obligations for a JSON session state file."""
    data = config.load_state(state_path)
    if data is None: return {"ok": True, "missing": [], "stage": None, "path": [], "changed": False, "paused": False, "asks": []}
    path = [str(s) for s in (data.get("path") or [])] if isinstance(data.get("path"), list) else []
    stage = str(data.get("stage") or "")
    asks = [str(a) for a in (data.get("ask") or [])] if isinstance(data.get("ask"), list) else []
    if not path or not stage:
        return {"ok": False, "missing": ["阶段状态缺少 path/stage"], "stage": stage or None, "path": path, "changed": False, "paused": bool(asks), "asks": asks}
    fb = fallback_repo if fallback_repo is not None else Path.cwd()
    repo_dir = Path(str(data.get("repo") or "")) if data.get("repo") else fb
    trees = dict(data["trees"]) if isinstance(data.get("trees"), dict) else {}
    start_tree = str(trees.get("start") or data.get("start_tree") or "")
    is_git = repo_dir.is_dir() and config.git(repo_dir, "rev-parse", "--is-inside-work-tree") == (0, "true")
    try: current_tree = contract.tree(repo_dir.resolve(), warn_non_regular=False) if is_git else ""
    except (OSError, contract.ContractError, subprocess.SubprocessError): current_tree = ""
    lock_data, contract_err = None, ""
    if is_git:
        try: lock_data = contract.enforce_contract(repo_dir, state_path.parent)
        except contract.ContractError as exc: contract_err = str(exc)
    changed = bool(start_tree and current_tree and start_tree != current_tree)
    if not changed and not contract_err and ("execute" not in path or stage not in path or path.index(stage) < path.index("execute")):
        return {"ok": True, "missing": [], "stage": stage, "path": path, "changed": False, "paused": bool(asks), "asks": asks}
    missing: list[str] = [contract_err] if contract_err else []
    ev_stages = {str(e["stage"]) for e in (data.get("evidence") or []) if isinstance(e, dict) and e.get("stage")}  # type: ignore[union-attr]
    if "verify" in path:
        v_rc, v_out = _run_verify(state_path, data, mode, fb)
        if v_rc == 0:
            if lock_data is not None:
                try: contract.check_receipt(repo_dir, pre_push=False, sessions_dir=state_path.parent)
                except contract.ContractError as exc: missing.append(str(exc))
        elif v_rc == contract.NO_COMMAND:
            if lock_data and lock_data.get("requiredChecks"):
                try: contract.check_receipt(repo_dir, pre_push=False, sessions_dir=state_path.parent)
                except contract.ContractError as exc: missing.append(str(exc))
            if trees.get("verify") and current_tree and trees["verify"] != current_tree:
                missing.append("verify 证据已过期：记录验证后代码有改动，重新 enter verify 并记录 evidence")
            if "verify" not in ev_stages:
                missing.append('verify 缺少本阶段的验证结果：先 enter verify，再 evidence "<命令> -> <结果>"')
        else: missing.extend([ln for ln in v_out.splitlines() if ln] or ["配置的验证命令未能完成"])
    if "review" in path:
        if trees.get("review") and current_tree and trees["review"] != current_tree:
            missing.append("review 结论已过期：审查后代码有改动，重新 enter review 并记录 review complete")
        rev = data.get("review") if isinstance(data.get("review"), dict) else {}
        if not rev.get("complete"): missing.append('review 缺少审查结论：先 enter review，再 review complete "<结论>"')
        resolutions = rev.get("resolutions") if isinstance(rev.get("resolutions"), dict) else {}
        for fid in (rev.get("findings") if isinstance(rev.get("findings"), dict) else {}):
            if fid not in resolutions: missing.append(f"review 发现 {fid} 尚未用 review resolution 记录 fixed/dismissed 及原因")
    if "land" in path:
        land = data.get("land") if isinstance(data.get("land"), dict) else {}
        lc = str(land.get("commit") or "")
        valid_hex = bool(HEX_SHA_RE.fullmatch(lc))
        if not valid_hex: missing.append("land 缺少完整 commit SHA（40 或 64 位十六进制）：先 enter land，再 land commit <SHA>")
        else:
            cat_rc, cat_type = config.git(repo_dir, "cat-file", "-t", lc)
            rev_rc, resolved = config.git(repo_dir, "rev-parse", "--verify", lc)
            anc_rc, _ = config.git(repo_dir, "merge-base", "--is-ancestor", lc, "HEAD")
            if cat_rc != 0 or cat_type != "commit": missing.append(f"land commit {lc} 在任务仓库 {repo_dir} 里不是提交对象，先用 git log 核对")
            elif rev_rc != 0 or lc.lower() != resolved: missing.append(f"land commit {lc} 不是完整对象 id（可能是分支名或短前缀），先在 land 阶段重记")
            elif anc_rc != 0: missing.append(f"land commit {lc} 不在当前 HEAD 的历史里，不能作为本次落地凭据")
        rem_rc, remotes = config.git(repo_dir, "remote")
        if rem_rc == 0 and remotes:
            prs = land.get("prs") if isinstance(land.get("prs"), list) else []
            if not any(PR_URL_RE.match(str(pr)) for pr in prs): missing.append("land 缺少 PR URL：仓库有 remote，须在 land 阶段记录 land pr <URL>")
            hrc, hsha = config.git(repo_dir, "rev-parse", "HEAD")
            if valid_hex and (hrc != 0 or hsha != lc.lower()): missing.append(f"land commit {lc} 与当前 HEAD 不一致：PR 记录后又有提交，重新 land")
    if "archive" in path and "archive" not in ev_stages:
        missing.append('archive 缺少归档记录：先 enter archive，按 flow:archive 做完后 evidence "<做了什么>"')
    return {"ok": not missing, "missing": missing, "stage": stage, "path": path, "changed": changed, "paused": bool(asks), "asks": asks}
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gate.py")
    cp = p.add_subparsers(dest="cmd", required=True).add_parser("check")
    cp.add_argument("state_file", type=Path)
    cp.add_argument("--mode", default="wait", choices=("wait", "stop", "retry"))
    cp.add_argument("--repo", default=""); cp.add_argument("--json", action="store_true"); cp.add_argument("--exit-status", action="store_true")
    args = p.parse_args(argv)
    res = evaluate_gate(args.state_file, mode=args.mode, fallback_repo=Path(args.repo) if args.repo else Path.cwd())
    if args.json: print(json.dumps(res, ensure_ascii=False))
    elif res["missing"]:
        for ln in res["missing"]: print(ln)  # type: ignore[attr-defined]
    elif args.exit_status: print("jstack: 门禁已满足")
    return (0 if res["ok"] else 1) if args.exit_status else 0
if __name__ == "__main__":
    raise SystemExit(main())
