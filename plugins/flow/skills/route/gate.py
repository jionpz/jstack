"""Pure single-process gate evaluator for jstack route sessions."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_ROUTE_DIR = str(Path(__file__).resolve().parent)
if _ROUTE_DIR not in sys.path:
    sys.path.insert(0, _ROUTE_DIR)
import contract
import verify


HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$")
PR_URL_RE = re.compile(r"^https://[^ ]+")


def _git(repo: Path, *args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
    except OSError:
        return 1, ""
    return proc.returncode, proc.stdout.strip()


def parse_state(state_path: Path) -> dict[str, object]:
    """Parse a plain-text session state file into structured fields."""
    raw = state_path.read_text(encoding="utf-8", errors="replace")
    lines = (raw[:-1] if raw.endswith("\n") else raw).split("\n") if raw else []
    path_raw = ""
    stage = ""
    repo = ""
    verify_repo = ""
    start_tree = ""
    verify_required = False
    trees: dict[str, str] = {}
    evidence_stages: set[str] = set()
    review_complete = False
    review_findings: list[str] = []
    seen_findings: set[str] = set()
    review_resolutions: set[str] = set()
    land_commit = ""
    land_prs: list[str] = []
    asks: list[str] = []

    for line in lines:
        if not path_raw and line.startswith("path "):
            path_raw = line[5:]
        elif not stage and line.startswith("stage "):
            stage = line[6:]
        elif not repo and line.startswith("repo "):
            repo = line[5:]
        elif not verify_repo and line.startswith("verify_repo "):
            verify_repo = line[12:]
        elif not start_tree and line.startswith("start_tree "):
            start_tree = line[11:]
        elif line == "verify_required yes":
            verify_required = True
        elif line.startswith("tree "):
            parts = line.split(" ", 2)
            if len(parts) == 3 and parts[2]:
                trees[parts[1]] = parts[2]
        elif line.startswith("evidence "):
            match = re.match(r"^evidence (\S+) ([^ ])", line)
            if match:
                evidence_stages.add(match.group(1))
        elif re.match(r"^review complete [^ ]", line):
            review_complete = True
        elif line.startswith("review finding "):
            fields = line.split()
            if len(fields) >= 3 and fields[2] not in seen_findings:
                seen_findings.add(fields[2])
                review_findings.append(fields[2])
        elif line.startswith("review resolution "):
            fields = line.split()
            if len(fields) >= 3:
                review_resolutions.add(fields[2])
        elif line.startswith("land commit "):
            land_commit = line[12:]
        elif line.startswith("land pr "):
            land_prs.append(line[8:])
        elif re.match(r"^ask [^ ]", line):
            asks.append(line[4:])

    return {
        "path": [item for item in path_raw.split(",") if item] if path_raw else [],
        "stage": stage,
        "repo": repo,
        "verify_repo": verify_repo,
        "start_tree": start_tree,
        "verify_required": verify_required,
        "trees": trees,
        "evidence_stages": evidence_stages,
        "review_complete": review_complete,
        "review_findings": review_findings,
        "review_resolutions": review_resolutions,
        "land_commit": land_commit,
        "land_prs": land_prs,
        "asks": asks,
    }


def _find_repo_root(start_dir: Path) -> Path | None:
    cur = start_dir
    while True:
        if (cur / ".jstack/config.json").is_file() or (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return None
        cur = cur.parent


def _run_verify(
    state_path: Path, state: dict[str, object], mode: str, fallback_repo: Path
) -> tuple[int, str]:
    verify_repo = str(state["verify_repo"] or state["repo"] or "")
    verify_required = bool(state["verify_required"])
    has_receipt = state_path.with_name(state_path.name + ".verify.json").is_file()

    if verify_repo:
        repo_dir = Path(verify_repo)
        if not repo_dir.is_dir():
            return 1, f"无法找到任务启动时的验证仓库：{verify_repo}"
        cfg = repo_dir / ".jstack/config.json"
    else:
        found = _find_repo_root(fallback_repo)
        if found is None:
            if not verify_required and not has_receipt:
                return verify.NO_COMMAND, ""
            repo_dir = fallback_repo.resolve()
        else:
            repo_dir = found.resolve()
        cfg = repo_dir / ".jstack/config.json"

    if not cfg.is_file() and not verify_required and not has_receipt:
        return verify.NO_COMMAND, ""

    try:
        resolved_repo = repo_dir.resolve()
        resolved_state = state_path.resolve()
        if verify.verification_request(resolved_repo, resolved_state) is None:
            return verify.NO_COMMAND, ""
        if mode == "stop":
            with tempfile.TemporaryFile() as feedback:
                worker = subprocess.Popen(
                    [sys.executable, "-IB", verify.__file__, "worker", str(resolved_repo), str(resolved_state)],
                    stdin=subprocess.DEVNULL,
                    stdout=feedback,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                try:
                    rc = worker.wait(timeout=verify.STOP_WAIT_SECONDS)
                except subprocess.TimeoutExpired:
                    return 1, verify.PENDING
                feedback.seek(0)
                return rc, feedback.read().decode("utf-8", errors="replace")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = verify.verify(resolved_repo, resolved_state, mode)
        return rc, buf.getvalue()
    except (AttributeError, OSError, ValueError, subprocess.SubprocessError) as error:
        return 1, f"无法完成配置的验证命令：{error}"


def _current_tree(repo_dir: Path) -> str:
    if not repo_dir.is_dir():
        return ""
    rc, inside = _git(repo_dir, "rev-parse", "--is-inside-work-tree")
    if rc != 0 or inside != "true":
        return ""
    try:
        return verify.tree(repo_dir.resolve(), warn_non_regular=False)
    except (OSError, subprocess.SubprocessError):
        return ""


def evaluate_gate(
    state_path: Path, *, mode: str = "wait", fallback_repo: Path | None = None
) -> dict[str, object]:
    """Evaluate all gate obligations for a session state file."""
    if not state_path.is_file():
        return {
            "ok": True,
            "missing": [],
            "stage": None,
            "path": [],
            "changed": False,
            "paused": False,
            "asks": [],
        }

    state = parse_state(state_path)
    path = state["path"]
    stage = str(state["stage"] or "")
    asks = list(state["asks"])  # type: ignore[arg-type]
    assert isinstance(path, list)

    if not path or not stage:
        return {
            "ok": False,
            "missing": ["阶段状态缺少 path/stage"],
            "stage": stage or None,
            "path": path,
            "changed": False,
            "paused": bool(asks),
            "asks": asks,
        }

    fb = fallback_repo if fallback_repo is not None else Path.cwd()
    repo_str = str(state["repo"] or "")
    repo_dir = Path(repo_str) if repo_str else fb
    trees: dict[str, str] = state["trees"]  # type: ignore[assignment]
    start_tree = str(state["start_tree"] or "")

    current_tree = ""
    if start_tree or "verify" in trees or "review" in trees:
        current_tree = _current_tree(repo_dir)

    lock_data: dict[str, object] | None = None
    contract_err = ""
    is_git_rc, is_git_out = _git(repo_dir, "rev-parse", "--is-inside-work-tree")
    if is_git_rc == 0 and is_git_out == "true":
        try:
            lock_data = contract.enforce_contract(repo_dir, state_path.parent)
        except contract.ContractError as exc:
            contract_err = str(exc)

    changed = bool(start_tree and current_tree and start_tree != current_tree)
    if not changed and not contract_err:
        if "execute" not in path or stage not in path or path.index(stage) < path.index("execute"):
            return {
                "ok": True,
                "missing": [],
                "stage": stage,
                "path": path,
                "changed": False,
                "paused": bool(asks),
                "asks": asks,
            }

    missing: list[str] = []
    if contract_err:
        missing.append(contract_err)
    evidence_stages: set[str] = state["evidence_stages"]  # type: ignore[assignment]

    if "verify" in path:
        v_rc, v_out = _run_verify(state_path, state, mode, fb)
        if v_rc == 0:
            if lock_data is not None:
                try:
                    contract.check_receipt(repo_dir, pre_push=False, sessions_dir=state_path.parent)
                except contract.ContractError as exc:
                    missing.append(str(exc))
        elif v_rc == verify.NO_COMMAND:
            if lock_data and lock_data.get("requiredChecks"):
                try:
                    contract.check_receipt(repo_dir, pre_push=False, sessions_dir=state_path.parent)
                except contract.ContractError as exc:
                    missing.append(str(exc))
            recorded_verify = trees.get("verify", "")
            if recorded_verify and current_tree and recorded_verify != current_tree:
                missing.append("verify 证据已过期：记录验证后代码有改动，重新 enter verify 并记录 evidence")
            if "verify" not in evidence_stages:
                missing.append('verify 缺少本阶段的验证结果：先 enter verify，再 evidence "<命令> -> <结果>"')
        else:
            lines = [line for line in v_out.splitlines() if line]
            missing.extend(lines or ["配置的验证命令未能完成"])

    if "review" in path:
        recorded_review = trees.get("review", "")
        if recorded_review and current_tree and recorded_review != current_tree:
            missing.append("review 结论已过期：审查后代码有改动，重新 enter review 并记录 review complete")
        if not state["review_complete"]:
            missing.append('review 缺少审查结论：先 enter review，再 review complete "<结论>"')
        resolved: set[str] = state["review_resolutions"]  # type: ignore[assignment]
        for finding_id in state["review_findings"]:  # type: ignore[attr-defined]
            if finding_id not in resolved:
                missing.append(f"review 发现 {finding_id} 尚未用 review resolution 记录 fixed/dismissed 及原因")

    if "land" in path:
        land_commit = str(state["land_commit"] or "")
        valid_hex = bool(HEX_SHA_RE.fullmatch(land_commit))
        if not valid_hex:
            missing.append("land 缺少完整 commit SHA（40 或 64 位十六进制）：先 enter land，再 land commit <SHA>")
        else:
            cat_rc, cat_type = _git(repo_dir, "cat-file", "-t", land_commit)
            rev_rc, resolved_sha = _git(repo_dir, "rev-parse", "--verify", land_commit)
            anc_rc, _ = _git(repo_dir, "merge-base", "--is-ancestor", land_commit, "HEAD")
            if cat_rc != 0 or cat_type != "commit":
                missing.append(f"land commit {land_commit} 在任务仓库 {repo_dir} 里不是提交对象，先用 git log 核对")
            elif rev_rc != 0 or land_commit.lower() != resolved_sha:
                missing.append(f"land commit {land_commit} 不是完整对象 id（可能是分支名或短前缀），先在 land 阶段重记")
            elif anc_rc != 0:
                missing.append(f"land commit {land_commit} 不在当前 HEAD 的历史里，不能作为本次落地凭据")

        rem_rc, remotes = _git(repo_dir, "remote")
        if rem_rc == 0 and remotes:
            prs: list[str] = state["land_prs"]  # type: ignore[assignment]
            if not any(PR_URL_RE.match(pr) for pr in prs):
                missing.append("land 缺少 PR URL：仓库有 remote，须在 land 阶段记录 land pr <URL>")
            head_rc, head_sha = _git(repo_dir, "rev-parse", "HEAD")
            if valid_hex and (head_rc != 0 or head_sha != land_commit.lower()):
                missing.append(f"land commit {land_commit} 与当前 HEAD 不一致：PR 记录后又有提交，重新 land")

    if "archive" in path:
        if "archive" not in evidence_stages:
            missing.append('archive 缺少归档记录：先 enter archive，按 flow:archive 做完后 evidence "<做了什么>"')

    return {
        "ok": not missing,
        "missing": missing,
        "stage": stage,
        "path": path,
        "changed": changed,
        "paused": bool(asks),
        "asks": asks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gate.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    cp = sub.add_parser("check")
    cp.add_argument("state_file", type=Path)
    cp.add_argument("--mode", default="wait", choices=("wait", "stop", "retry"))
    cp.add_argument("--repo", default="")
    cp.add_argument("--json", action="store_true")
    cp.add_argument("--exit-status", action="store_true")

    args = parser.parse_args(argv)
    fallback = Path(args.repo) if args.repo else Path.cwd()
    result = evaluate_gate(args.state_file, mode=args.mode, fallback_repo=fallback)

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif result["missing"]:
        for line in result["missing"]:  # type: ignore[attr-defined]
            print(line)
    elif args.exit_status:
        print("jstack: 门禁已满足")

    if args.exit_status:
        return 0 if result["ok"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
