#!/usr/bin/env python3
"""Event-sourced JSONL ledger and CLI for jstack workflow runs."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import config
import contract
import gate
import recheck
import report
import resume
import stage_table


SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
FINDING_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$")
PR_URL_RE = re.compile(r"^https://[^/]+/.+/(pull|merge_requests)/[0-9]+")
VALID_SIZES = ("-", "XS", "S", "M", "L", "XL", "Question")
MUTABLE_SIZES = ("XS", "S", "M", "L", "XL", "Question")
STALE_SECONDS = 7 * 86400

SESSION_ENV_ORDER = (
    "JSTACK_SESSION_ID",
    "PI_SESSION_ID",
    "CLAUDE_CODE_SESSION_ID",
    "CURSOR_CONVERSATION_ID",
    "CODEX_SESSION_ID",
)

SUBAGENT_RUN_COMMANDS = {
    "evidence",
    "review",
    "finding",
    "resolution",
    "land",
    "pr",
    "default",
    "decision",
    "ask",
}
SUBAGENT_READ_COMMANDS = {"show", "gate", "status", "events"}
MUTATING_COMMANDS = {
    "start",
    "enter",
    "size",
    "evidence",
    "verify",
    "review",
    "finding",
    "resolution",
    "land",
    "pr",
    "default",
    "decision",
    "ask",
    "_clear-ask",
    "end",
    "resume",
    "pending",
    "settled",
}


class LedgerError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


class UsageError(Exception):
    pass


def _utc_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_id(value: str) -> bool:
    return bool(value and value not in (".", "..") and SAFE_ID_RE.fullmatch(value))


def _collapse_ws(args: list[str]) -> str:
    joined = " ".join(args)
    return re.sub(r"[\r\n]", " ", joined).strip()


def _posix_cksum(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if (crc & 0x80000000) else ((crc << 1) & 0xFFFFFFFF)
    n = len(data)
    while n:
        crc ^= (n & 0xFF) << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if (crc & 0x80000000) else ((crc << 1) & 0xFFFFFFFF)
        n >>= 8
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def _git(repo: Path | str, *args: str) -> tuple[int, str]:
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


def state_directory() -> Path:
    raw = os.environ.get("JSTACK_STATE_DIR")
    if raw:
        return Path(raw)
    xdg = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(xdg) / "jstack/sessions"


def _run_root(state_dir: Path) -> Path:
    return state_dir.parent / "runs"


def _events_dir(state_dir: Path) -> Path:
    return _run_root(state_dir) / "events"


def _done_dir(state_dir: Path) -> Path:
    return _run_root(state_dir) / "done"


def _active_dir(state_dir: Path) -> Path:
    return _run_root(state_dir) / "active"


def _runs_jsonl(state_dir: Path) -> Path:
    return state_dir.parent / "runs.jsonl"


def _normalize_repo(path_str: str) -> Path:
    target = Path(path_str)
    if not target.is_dir():
        raise LedgerError(f"任务仓库不存在：{path_str}")
    phys = target.resolve()
    rc, top = _git(phys, "rev-parse", "--show-toplevel")
    if rc == 0 and top:
        return Path(top).resolve()
    return phys


def _find_repo_root(start: str) -> Path | None:
    cur = Path(start)
    if not cur.exists():
        return None
    while True:
        if (cur / ".jstack/config.json").is_file() or (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return None
        cur = cur.parent


def _repo_config_json(repo: Path) -> dict[str, object]:
    cfg = repo / ".jstack/config.json"
    if not cfg.is_file():
        return {}
    try:
        loaded = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _stages_path_for(repo: Path | None, default_stages: Path) -> Path:
    override = os.environ.get("JSTACK_STAGES_FILE")
    if override:
        return Path(override)
    if repo is None:
        env_repo = os.environ.get("JSTACK_REPO") or os.getcwd()
        repo = _find_repo_root(env_repo)
    if repo is not None:
        cfg = _repo_config_json(repo)
        sf = cfg.get("stages_file")
        if isinstance(sf, str) and sf:
            p = Path(sf)
            return p if p.is_absolute() else repo / p
    return default_stages


def _pending_file(state_dir: Path, repo: Path | None) -> Path:
    base = str(repo) if repo is not None else (os.environ.get("JSTACK_REPO") or os.getcwd())
    rc, common = _git(base, "rev-parse", "--path-format=absolute", "--git-common-dir")
    key_input = common if rc == 0 and common else base
    return state_dir.parent / "pending" / str(_posix_cksum(key_input.encode("utf-8")))


@contextlib.contextmanager
def _locked(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
    except BaseException:
        raise


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(text)
            tmp.flush()
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
    os.replace(tmp_path, path)


def _read_lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text:
        return []
    if text.endswith("\n"):
        text = text[:-1]
    return text.split("\n")


def _first_val(lines: list[str], key: str) -> str:
    prefix = f"{key} "
    for line in lines:
        if line.startswith(prefix):
            return line[len(prefix) :]
    return ""


def _last_val(lines: list[str], key: str) -> str:
    prefix = f"{key} "
    val = ""
    for line in lines:
        if line.startswith(prefix):
            val = line[len(prefix) :]
    return val


def _list_vals(lines: list[str], key: str) -> list[str]:
    prefix = f"{key} "
    return [re.sub(r"[\r\n\t]", " ", line[len(prefix) :]) for line in lines if line.startswith(prefix)]


def _tree_id(repo: Path) -> str:
    if not repo.is_dir():
        return ""
    rc, inside = _git(repo, "rev-parse", "--is-inside-work-tree")
    if rc != 0 or inside != "true":
        return ""
    try:
        return contract.tree(repo.resolve(), warn_non_regular=False)
    except (OSError, contract.ContractError, subprocess.SubprocessError):
        return ""


def _record_tree(lines: list[str], stage: str, repo: Path) -> list[str]:
    sha = _tree_id(repo)
    if not sha:
        return lines
    prefix = f"tree {stage} "
    filtered = [line for line in lines if not line.startswith(prefix)]
    filtered.append(f"{prefix}{sha}")
    return filtered


def _event_file(state_dir: Path, run_id: str) -> Path:
    return _events_dir(state_dir) / f"{run_id}.jsonl"


def _done_file(state_dir: Path, run_id: str) -> Path:
    return _done_dir(state_dir) / f"{run_id}.jsonl"


def _append_event(
    state_dir: Path,
    run_id: str,
    sid: str,
    event_name: str,
    payload: dict[str, object],
    *,
    tree_sha: str | None = None,
    actor: str | None = None,
) -> None:
    if not run_id or not _safe_id(run_id):
        return
    ev_path = _event_file(state_dir, run_id)
    ev_path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, object] = {
        "ts": _utc_iso(),
        "event": event_name,
        "run_id": run_id,
        "session": sid,
        "tree": tree_sha or None,
    }
    if actor:
        record["actor"] = actor
    record.update(payload)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    lock_path = _events_dir(state_dir) / f"{run_id}.lock"
    with _locked(lock_path):
        with ev_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()


def _build_run_record(
    state_file: Path, status: str, ended: str, report_text: str | None = None
) -> dict[str, object]:
    lines = _read_lines(state_file)
    run_id = _first_val(lines, "run") or "-"
    started = _first_val(lines, "started") or "-"
    started_epoch = _first_val(lines, "started_epoch")
    repo = _first_val(lines, "repo") or "-"
    ticket = _last_val(lines, "ticket") or "-"
    ticket_explicit = _first_val(lines, "ticket_explicit") in ("1", "true")
    size = _first_val(lines, "size") or "-"
    asks_raw = _first_val(lines, "asks")
    asks = int(asks_raw) if asks_raw.isdigit() else 0
    needs_human = asks > 0 or any(line.startswith("ask ") for line in lines)
    duration: int | None = None
    if started_epoch.isdigit():
        duration = int(time.time()) - int(started_epoch)

    head = ""
    if repo != "-" and Path(repo).is_dir():
        rc, out = _git(repo, "rev-parse", "HEAD")
        if rc == 0:
            head = out

    premium_raw = os.environ.get("JSTACK_PREMIUM_TOKENS", "")
    premium: int | None = int(premium_raw) if premium_raw.isdigit() else None

    return {
        "run_id": run_id,
        "status": status,
        "started_at": started,
        "ended_at": ended,
        "duration_s": duration,
        "repo": repo,
        "ticket": ticket,
        "ticket_explicit": ticket_explicit,
        "current_ticket": ticket,
        "tickets": _list_vals(lines, "ticket"),
        "session": state_file.name,
        "worktree": repo,
        "size": size,
        "path": _first_val(lines, "path"),
        "stage": _first_val(lines, "stage"),
        "asks": asks,
        "needs_human": needs_human,
        "evidence": _list_vals(lines, "evidence"),
        "defaults": _list_vals(lines, "default"),
        "prs": _list_vals(lines, "land pr"),
        "report": report_text if status == "completed" else None,
        "base": _first_val(lines, "base") or "-",
        "head": head or "-",
        "premium_tokens": premium,
    }


def _write_active_snapshot(state_file: Path, state_dir: Path) -> None:
    if not _safe_id(state_file.name):
        return
    try:
        row = _build_run_record(state_file, "unfinished", "")
        active = _active_dir(state_dir) / f"{state_file.name}.json"
        _atomic_write(active, json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        pass


def _unlink_session_sidecars(state_dir: Path, sid: str) -> None:
    for suffix in ("", ".lock", ".prompt"):
        (state_dir / f"{sid}{suffix}").unlink(missing_ok=True)
    lock_d = state_dir / f"{sid}.lock.d"
    if lock_d.is_dir():
        for child in lock_d.iterdir():
            child.unlink(missing_ok=True)
        try:
            lock_d.rmdir()
        except OSError:
            pass


def _remove_event_for_run(state_dir: Path, run_id: str) -> None:
    if run_id and _safe_id(run_id):
        _event_file(state_dir, run_id).unlink(missing_ok=True)
        (_events_dir(state_dir) / f"{run_id}.lock").unlink(missing_ok=True)


def _cleanup_stale(state_dir: Path) -> None:
    now = time.time()
    cutoff = now - STALE_SECONDS
    cleaned = 0
    active_dir = _active_dir(state_dir)
    active_runs: set[str] = set()

    if state_dir.is_dir():
        for entry in sorted(state_dir.iterdir()):
            name = entry.name
            if entry.is_dir() and name.endswith(".lock.d"):
                try:
                    if entry.stat().st_mtime < cutoff:
                        for child in entry.iterdir():
                            child.unlink(missing_ok=True)
                        entry.rmdir()
                except OSError:
                    pass
                continue
            if not entry.is_file():
                continue
            if name.endswith((".lock", ".prompt")):
                try:
                    if entry.stat().st_mtime < cutoff:
                        entry.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            run_id = _first_val(_read_lines(entry), "run")
            if mtime < cutoff:
                _unlink_session_sidecars(state_dir, name)
                (active_dir / f"{name}.json").unlink(missing_ok=True)
                _remove_event_for_run(state_dir, run_id)
                cleaned += 1
            elif run_id:
                active_runs.add(run_id)

    if active_dir.is_dir():
        for active in sorted(active_dir.glob("*.json")):
            sid = active.stem
            sess = state_dir / sid
            stale_active = False
            try:
                stale_active = active.stat().st_mtime < cutoff
            except OSError:
                stale_active = True
            if not sess.is_file() or stale_active:
                run_id = ""
                try:
                    data = json.loads(active.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("run_id"), str):
                        run_id = data["run_id"]
                except (OSError, ValueError):
                    pass
                active.unlink(missing_ok=True)
                _unlink_session_sidecars(state_dir, sid)
                _remove_event_for_run(state_dir, run_id)
                cleaned += 1

    ev_dir = _events_dir(state_dir)
    if ev_dir.is_dir():
        for ev in sorted(ev_dir.glob("*.jsonl")):
            run_id = ev.stem
            if run_id in active_runs:
                continue
            try:
                if ev.stat().st_mtime < cutoff or not _done_file(state_dir, run_id).is_file():
                    _remove_event_for_run(state_dir, run_id)
            except OSError:
                pass

    if cleaned:
        print(f"jstack: 已清理 {cleaned} 条过期或孤儿运行记录")


def _print_usage(commands_file: Path, code: int) -> int:
    out_stream = sys.stdout if code == 0 else sys.stderr
    lines: list[str] = []
    if commands_file.is_file():
        first = True
        for raw in commands_file.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = raw.split("\t", 2)
            if len(parts) < 3 or not parts[0] or parts[0].startswith("#"):
                continue
            _, syntax, summary = parts
            if first:
                lines.append(f"用法：stage.sh {syntax}")
                lines.append(f"      {summary}")
                first = False
            else:
                lines.append(f"      stage.sh {syntax}  {summary}")
    else:
        lines.append(f"用法：stage.sh <子命令> [...]（缺少 {commands_file}）")
    for line in lines:
        print(line, file=out_stream)
    return code


def _resolve_session_from_env(explicit_session: str | None) -> str | None:
    if explicit_session:
        return explicit_session
    for name in SESSION_ENV_ORDER:
        val = os.environ.get(name, "")
        if val:
            return val
    return None


def _find_session_by_run(state_dir: Path, run_id: str) -> Path | None:
    if not state_dir.is_dir():
        return None
    for entry in sorted(state_dir.iterdir()):
        if not entry.is_file() or entry.name.endswith(".lock"):
            continue
        if _first_val(_read_lines(entry), "run") == run_id:
            return entry
    return None


def _need_state(state_file: Path) -> list[str]:
    if not state_file.is_file():
        raise LedgerError("还没有阶段记录，先运行 stage.sh start <阶段>,<阶段>,...")
    return _read_lines(state_file)


def _known_stages(stages_file: Path) -> list[str]:
    if not stages_file.is_file():
        raise LedgerError(f"找不到阶段表 {stages_file}")
    try:
        rows = stage_table.parse_stage_table(
            stages_file.read_text(encoding="utf-8"), require_tool_profile=False
        )
    except (stage_table.StageTableError, OSError) as err:
        raise LedgerError(f"阶段表 {stages_file} 解析失败：{err}") from None
    known = list(rows.keys())
    if not known:
        raise LedgerError(f"阶段表 {stages_file} 里没有解析出任何阶段")
    if "execute" not in known:
        raise LedgerError(f"阶段表 {stages_file} 缺少 execute 阶段")
    return known


def _cmd_start(
    args: list[str],
    state_file: Path,
    state_dir: Path,
    default_stages: Path,
) -> int:
    size = os.environ.get("JSTACK_SIZE") or "-"
    ticket = os.environ.get("JSTACK_TICKET") or ""
    ticket_explicit = 1 if ticket else 0
    repo_opt = ""

    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "--size":
            if idx + 1 >= len(args) or not args[idx + 1]:
                raise UsageError()
            size = args[idx + 1]
            idx += 2
        elif tok == "--ticket":
            if idx + 1 >= len(args) or not args[idx + 1]:
                raise UsageError()
            ticket = args[idx + 1]
            ticket_explicit = 1
            idx += 2
        elif tok == "--repo":
            if idx + 1 >= len(args) or not args[idx + 1]:
                raise UsageError()
            repo_opt = args[idx + 1]
            idx += 2
        elif tok.startswith("-"):
            raise UsageError()
        else:
            break

    rest = args[idx:]
    recheck_size = len(rest) == 2 and rest[1] == "--recheck-size"
    if not ((len(rest) == 1 or recheck_size) and rest[0]):
        raise UsageError()
    path_str = rest[0]
    if size not in VALID_SIZES:
        raise LedgerError(f"未知任务规模：{size}（可用：XS、S、M、L、XL、Question）")

    normalized_opt: Path | None = None
    if repo_opt:
        normalized_opt = _normalize_repo(repo_opt)

    with _locked(state_file.with_name(state_file.name + ".lock")):
        if state_file.is_file():
            lines = _read_lines(state_file)
            recorded_repo = _first_val(lines, "repo")
            if _first_val(lines, "path") == path_str:
                if normalized_opt is not None and str(normalized_opt) != recorded_repo:
                    raise LedgerError(f"本会话的任务仓库已记为 {recorded_repo}，不能用 --repo 换成 {normalized_opt}")
                print("jstack: 此路径已经启动，保留当前阶段与证据")
                return 0
            raise LedgerError("本会话已有未结束的阶段记录；先 stage.sh show，完成或处理原任务，不能 start 覆盖")

        raw_repo = str(normalized_opt) if normalized_opt is not None else (os.environ.get("JSTACK_REPO") or os.getcwd())
        repo = _normalize_repo(raw_repo)
        stages_file = _stages_path_for(repo, default_stages)
        pending_path = _pending_file(state_dir, repo)
        _, branch = _git(repo, "branch", "--show-current")
        known = _known_stages(stages_file)

        stages_list = path_str.split(",")
        bad = [s if s else "（空）" for s in stages_list if s not in known]
        if bad:
            raise LedgerError(f"不是 stages.md 里的阶段：{', '.join(bad)}。可用的阶段：{' '.join(known)}")

        baseline = ""
        if recheck_size:
            if "review" not in known:
                raise LedgerError("配置的阶段表里没有可追加的 review")
            if ",execute,verify,land," not in f",{path_str},":
                raise LedgerError("--recheck-size 需要 execute,verify,land 连续相邻的短路径")
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    recheck.capture(os.path.realpath(str(repo)))
                baseline = buf.getvalue().strip()
            except Exception as err:
                raise LedgerError(f"无法记录改动范围基线：{err}") from None

        state_dir.mkdir(parents=True, exist_ok=True)
        _cleanup_stale(state_dir)

        if not ticket and branch:
            match = re.search(r"[Ii]ssue-([0-9]+)", branch)
            if match:
                ticket = f"#{match.group(1)}"
                ticket_explicit = 1
        if not ticket:
            ticket = branch or "-"
        ticket = re.sub(r"[\r\n]", " ", ticket)

        now = time.time()
        started = _utc_iso(now)
        started_epoch = int(now)
        run_id = f"{datetime.fromtimestamp(now, tz=timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{state_file.name}"
        _, base_sha = _git(repo, "rev-parse", "HEAD")
        verify_repo = _find_repo_root(str(repo)) or repo
        start_tree = _tree_id(repo)
        first_stage = stages_list[0]

        lines = [
            f"path {path_str}",
            f"stage {first_stage}",
            f"started {started}",
            f"started_epoch {started_epoch}",
            f"run {run_id}",
            f"repo {repo}",
            f"ticket {ticket}",
            f"ticket_explicit {ticket_explicit}",
            f"size {size}",
            "asks 0",
            f"base {base_sha or '-'}",
        ]
        if start_tree:
            lines.append(f"start_tree {start_tree}")
        if baseline:
            lines.append(f"scope-baseline {baseline}")
        if verify_repo != repo:
            lines.append(f"verify_repo {verify_repo}")
        if (verify_repo / ".jstack/config.json").is_file():
            try:
                if config.verify_settings(verify_repo) is not None:
                    lines.append("verify_required yes")
            except ValueError:
                lines.append("verify_required yes")

        _atomic_write(state_file, "\n".join(lines) + "\n")
        state_file.with_name(state_file.name + ".prompt").unlink(missing_ok=True)
        _append_event(
            state_dir,
            run_id,
            state_file.name,
            "start",
            {"size": size, "path": path_str, "stage": first_stage, "repo": str(repo), "ticket": ticket},
            tree_sha=start_tree,
        )
        _write_active_snapshot(state_file, state_dir)

        print(f"jstack: 阶段路径 {path_str.replace(',', ' → ')}，当前阶段 {first_stage}")
        if pending_path.is_file() and pending_path.stat().st_size > 0:
            pending_lines = _read_lines(pending_path)
            print(
                f"jstack: 本仓库有 {len(pending_lines)} 条合并后归档待补。逐条查 PR 状态："
                "已合并就按 archive 的“合并后”一段做完并运行 stage.sh settled <PR URL>；没合并就留着，不要自己合并"
            )
            for pline in pending_lines:
                print(f"  {pline}")
    return 0


def _cmd_enter(args: list[str], state_file: Path, state_dir: Path) -> int:
    if not args or not args[0]:
        raise UsageError()
    stage_name = args[0]
    rest = args[1:]
    ticket = ""
    idx = 0
    while idx < len(rest):
        if rest[idx] == "--ticket":
            if idx + 1 >= len(rest) or not rest[idx + 1]:
                raise UsageError()
            ticket = rest[idx + 1]
            idx += 2
        else:
            raise UsageError()

    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        run_id = _first_val(lines, "run")
        path_str = _first_val(lines, "path")
        repo_str = _first_val(lines, "repo") or os.environ.get("JSTACK_REPO") or os.getcwd()
        repo = Path(repo_str)
        baseline = _first_val(lines, "scope-baseline")

        if stage_name in ("verify", "land") and baseline and ",review," not in f",{path_str},":
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    recheck.recheck(os.path.realpath(str(repo)), str(state_file))
                reason = buf.getvalue().strip()
            except Exception as err:
                raise LedgerError(f"未完成范围复核：{err}") from None
            if reason:
                path_str = path_str.replace("verify,land", "verify,review,land", 1)
                lines = [f"path {path_str}"] + [ln for ln in lines if not ln.startswith("path ")]
                _atomic_write(state_file, "\n".join(lines) + "\n")
                print(f"jstack: 范围复核追加 review（{reason}）")

        if f",{stage_name}," not in f",{path_str},":
            raise LedgerError(f"阶段 {stage_name} 不在路径 {path_str} 上")

        if stage_name == "land" and baseline and ",review," in f",{path_str},":
            res = gate.evaluate_gate(state_file, mode="wait", fallback_repo=repo)
            rev_missing = [m for m in res["missing"] if str(m).startswith("review ")]  # type: ignore[index]
            if rev_missing:
                _write_active_snapshot(state_file, state_dir)
                raise LedgerError("\n".join(rev_missing))

        if ticket:
            ticket = re.sub(r"[\r\n]", " ", ticket)
            updated: list[str] = []
            explicit_done = False
            for line in lines:
                if line == f"ticket {ticket}":
                    continue
                if line.startswith("ticket_explicit "):
                    if not explicit_done:
                        updated.append("ticket_explicit 1")
                        explicit_done = True
                    continue
                updated.append(line)
            if not explicit_done:
                updated.append("ticket_explicit 1")
            updated.append(f"ticket {ticket}")
            lines = updated

        next_lines: list[str] = []
        for line in lines:
            if line.startswith("stage "):
                next_lines.append(f"stage {stage_name}")
            elif line.startswith("ask "):
                continue
            elif stage_name == "execute" and line.startswith(("evidence ", "review ", "land ", "tree ")):
                next_lines.append(f"prior {line}")
            else:
                next_lines.append(line)
        next_lines.append(f"visited {stage_name}")

        _atomic_write(state_file, "\n".join(next_lines) + "\n")
        state_file.with_name(state_file.name + ".prompt").unlink(missing_ok=True)
        _append_event(
            state_dir,
            run_id,
            state_file.name,
            "enter",
            {"stage": stage_name, "path": path_str, **({"ticket": ticket} if ticket else {})},
            tree_sha=_tree_id(repo),
        )
        _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 当前阶段 {stage_name}")
    return 0


def _cmd_size(args: list[str], state_file: Path, state_dir: Path) -> int:
    if len(args) != 1 or not args[0]:
        raise UsageError()
    new_size = args[0]
    if new_size not in MUTABLE_SIZES:
        raise LedgerError(f"未知任务规模：{new_size}（可用：XS、S、M、L、XL、Question）")
    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        updated: list[str] = []
        done = False
        for line in lines:
            if line.startswith("size "):
                if not done:
                    updated.append(f"size {new_size}")
                    done = True
                continue
            updated.append(line)
        if not done:
            updated.append(f"size {new_size}")
        _atomic_write(state_file, "\n".join(updated) + "\n")
        _append_event(state_dir, run_id, state_file.name, "size", {"size": new_size}, tree_sha=_tree_id(repo))
        _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 任务规模 {new_size}")
    return 0


def _cmd_evidence(args: list[str], state_file: Path, state_dir: Path, actor: str | None) -> int:
    text = _collapse_ws(args)
    if not text:
        raise LedgerError('证据不能为空，写成 "<命令> -> <结果>"')
    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        stage = _first_val(lines, "stage")
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        lines.append(f"evidence {stage} {text}")
        sha = _tree_id(repo)
        if stage == "verify" and sha:
            lines = [ln for ln in lines if not ln.startswith("tree verify ")] + [f"tree verify {sha}"]
        _atomic_write(state_file, "\n".join(lines) + "\n")
        _append_event(
            state_dir,
            run_id,
            state_file.name,
            "evidence",
            {"stage": stage, "text": text},
            tree_sha=sha,
            actor=actor,
        )
        _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 已记录 {stage} 阶段证据：{text}")
    return 0


def _cmd_verify(args: list[str], state_file: Path) -> int:
    mode, extra, idx = "wait", [], 0
    while idx < len(args):
        if args[idx] == "--retry":
            mode = "retry"
            idx += 1
        elif args[idx] == "--":
            raw_cmd = args[idx + 1 :]
            if raw_cmd:
                import shlex  # noqa: PLC0415
                extra = [raw_cmd[0] if len(raw_cmd) == 1 else shlex.join(raw_cmd)]
            break
        else:
            raise UsageError()
    lines = _need_state(state_file)
    path_str = _first_val(lines, "path")
    if ",verify," not in f",{path_str},":
        raise LedgerError("当前路径不含 verify")
    verify_repo_str = _first_val(lines, "verify_repo") or _first_val(lines, "repo")
    repo_dir = Path(verify_repo_str) if verify_repo_str else (config.find_repo_root() or Path.cwd())
    if not repo_dir.is_dir():
        raise LedgerError(f"无法找到任务启动时的验证仓库：{repo_dir}")
    resolved_repo = repo_dir.resolve()
    verify_required = "verify_required yes" in lines
    try:
        has_cfg = config.verify_settings(resolved_repo) is not None
    except ValueError:
        has_cfg = True
    if has_cfg and not verify_required:
        with _locked(state_file.with_name(state_file.name + ".lock")):
            cur_lines = _read_lines(state_file)
            if cur_lines and "verify_required yes" not in cur_lines:
                cur_lines.append("verify_required yes")
                _atomic_write(state_file, "\n".join(cur_lines) + "\n")
        verify_required = True
    try:
        rc, msg, _ = contract.run_verify(
            resolved_repo, extra_commands=extra, sessions_dir=state_file.parent.resolve(), mode=mode, verify_required=verify_required
        )
    except (AttributeError, OSError, ValueError, contract.ContractError, subprocess.SubprocessError) as err:
        raise LedgerError(f"无法完成配置的验证命令：{err}") from None
    if rc == 0:
        print(msg or "jstack: 配置的验证命令通过")
        return 0
    if rc == contract.NO_COMMAND:
        raise LedgerError("仓库没有配置 verify.command")
    raise LedgerError(msg.strip() or "配置的验证命令未能完成")


def _cmd_review(args: list[str], state_file: Path, state_dir: Path, actor: str | None) -> int:
    if len(args) < 2:
        raise UsageError()
    kind, rest = args[0], args[1:]
    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        if _first_val(lines, "stage") != "review":
            raise LedgerError("先 enter review 再记录审查")
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        finding_id = ""
        action = ""
        if kind in ("finding", "resolution"):
            if len(rest) < 2:
                raise UsageError()
            finding_id, rest = rest[0], rest[1:]
            if not FINDING_ID_RE.fullmatch(finding_id):
                raise LedgerError("review finding ID 只能包含字母、数字、下划线和短横线")
            exists = any(ln.startswith(f"review finding {finding_id} ") for ln in lines)
            if kind == "finding":
                if exists:
                    raise LedgerError(f"review finding ID 已存在：{finding_id}")
            else:
                if not exists:
                    raise LedgerError(f"review finding 不存在：{finding_id}")
                if not rest:
                    raise UsageError()
                action, rest = rest[0], rest[1:]
                if action not in ("fixed", "dismissed"):
                    raise LedgerError("review resolution 必须是 fixed 或 dismissed")
        elif kind != "complete":
            raise UsageError()

        text = _collapse_ws(rest)
        if not text:
            raise LedgerError("review 结论或处置原因不能为空")

        if kind == "finding":
            entry = f"review finding {finding_id} {text}"
            ev_name, payload = "finding", {"id": finding_id, "text": text}
        elif kind == "resolution":
            entry = f"review resolution {finding_id} {action} {text}"
            ev_name, payload = "resolution", {"id": finding_id, "action": action, "text": text}
        else:
            entry = f"review complete {text}"
            ev_name, payload = "review_complete", {"text": text}

        lines.append(entry)
        sha = _tree_id(repo)
        if kind == "complete" and sha:
            lines = [ln for ln in lines if not ln.startswith("tree review ")] + [f"tree review {sha}"]
        _atomic_write(state_file, "\n".join(lines) + "\n")
        _append_event(state_dir, run_id, state_file.name, ev_name, payload, tree_sha=sha, actor=actor)
        _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 已记录 {entry}")
    return 0


def _cmd_land(args: list[str], state_file: Path, state_dir: Path, actor: str | None) -> int:
    if len(args) != 2:
        raise UsageError()
    kind, value = args
    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        if _first_val(lines, "stage") != "land":
            raise LedgerError("先 enter land 再记录落地凭据")
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.environ.get("JSTACK_REPO") or os.getcwd())
        if kind == "commit":
            if not value or not re.fullmatch(r"[0-9a-fA-F]+", value):
                raise LedgerError("commit 必须是十六进制 SHA")
            if not HEX_SHA_RE.fullmatch(value):
                raise LedgerError("commit 要写完整的提交 SHA（40 或 64 位十六进制），用 git rev-parse HEAD 取")
            cat_rc, obj_type = _git(repo, "cat-file", "-t", value)
            if cat_rc != 0:
                raise LedgerError(f"commit {value} 在任务仓库 {repo} 里不存在，先用 git log 核对")
            if obj_type != "commit":
                raise LedgerError(f"commit 必须是提交对象，{value} 是 {obj_type}")
            lower = value.lower()
            rev_rc, resolved = _git(repo, "rev-parse", "--verify", lower)
            if rev_rc != 0 or resolved != lower:
                raise LedgerError("commit 要写完整的提交 SHA，用 git rev-parse HEAD 取")
            anc_rc, _ = _git(repo, "merge-base", "--is-ancestor", lower, "HEAD")
            if anc_rc != 0:
                raise LedgerError(f"commit {value} 不在当前 HEAD 的历史里，无法作为本次落地凭据")
            ev_name, payload = "commit", {"commit": value}
        elif kind == "pr":
            if not PR_URL_RE.match(value):
                raise LedgerError("PR URL 应指向 pull 或 merge_requests")
            land_commit = _last_val(lines, "land commit")
            if not land_commit:
                raise LedgerError("先记录 land commit 再记录 PR URL")
            head_rc, head_sha = _git(repo, "rev-parse", "HEAD")
            if head_rc != 0 or not head_sha:
                raise LedgerError("无法读取当前 HEAD")
            if head_sha != land_commit.lower():
                raise LedgerError(
                    f"当前 HEAD {head_sha} 与 land commit {land_commit} 不一致；先提交并重记 land commit，或恢复到该提交"
                )
            num = value.rsplit("/", 1)[-1]
            pr_ref = f"refs/pull/{num}/head" if "/pull/" in value else f"refs/merge-requests/{num}/head"
            rem_rc, remotes_raw = _git(repo, "remote")
            remotes = [r for r in remotes_raw.splitlines() if r]
            if rem_rc != 0 or not remotes:
                raise LedgerError("仓库没有 remote，无法核实 PR head")
            remote = "origin" if "origin" in remotes else remotes[0]
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
            try:
                ls = subprocess.run(
                    ["git", "-C", str(repo), "ls-remote", remote, pr_ref],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    check=False,
                )
            except OSError:
                ls = None
            pr_head = ls.stdout.splitlines()[0].split()[0] if ls and ls.returncode == 0 and ls.stdout.strip() else ""
            if not pr_head:
                raise LedgerError(f"无法读取 {pr_ref}：PR 不存在、没有权限或网络不可用；核实后再记录")
            if pr_head != land_commit.lower():
                raise LedgerError(
                    f"PR head {pr_head} 与 land commit {land_commit} 不一致；先推送并确认 PR 指向当前提交"
                )
            ev_name, payload = "pr", {"url": value}
        else:
            raise UsageError()

        lines.append(f"land {kind} {value}")
        _atomic_write(state_file, "\n".join(lines) + "\n")
        _append_event(state_dir, run_id, state_file.name, ev_name, payload, tree_sha=_tree_id(repo), actor=actor)
        _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 已记录 land {kind}：{value}")
    return 0


def _cmd_default(args: list[str], state_file: Path, state_dir: Path, actor: str | None) -> int:
    text = _collapse_ws(args)
    if not text:
        raise LedgerError('默认决定不能为空，写成 "<决定> -> <理由>"')
    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        lines.append(f"default {text}")
        _atomic_write(state_file, "\n".join(lines) + "\n")
        _append_event(
            state_dir, run_id, state_file.name, "decision", {"text": text}, tree_sha=_tree_id(repo), actor=actor
        )
        _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 已记录默认决定：{text}")
    return 0


def _cmd_ask(args: list[str], state_file: Path, state_dir: Path, actor: str | None) -> int:
    if not args:
        raise UsageError()
    with _locked(state_file.with_name(state_file.name + ".lock")):
        lines = _need_state(state_file)
        text = _collapse_ws(args)
        if "?" not in text and "？" not in text:
            raise LedgerError("ask 必须包含一条具体问句（? 或 ？）")
        if not re.search(r"\w", text):
            raise LedgerError("ask 必须包含一条具体问句，不能只有标点")
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        if f"ask {text}" not in lines:
            asks_raw = _first_val(lines, "asks")
            asks = (int(asks_raw) if asks_raw.isdigit() else 0) + 1
            updated: list[str] = []
            done = False
            for line in lines:
                if line.startswith("asks "):
                    if not done:
                        updated.append(f"asks {asks}")
                        done = True
                    continue
                updated.append(line)
            if not done:
                updated.append(f"asks {asks}")
            updated.append(f"ask {text}")
            _atomic_write(state_file, "\n".join(updated) + "\n")
            _append_event(
                state_dir, run_id, state_file.name, "ask", {"question": text}, tree_sha=_tree_id(repo), actor=actor
            )
            _write_active_snapshot(state_file, state_dir)
        print(f"jstack: 已排队问题：{text}")
    return 0


def _cmd_clear_ask(state_file: Path, state_dir: Path) -> int:
    if not state_file.is_file():
        return 0
    with _locked(state_file.with_name(state_file.name + ".lock")):
        if not state_file.is_file():
            return 0
        lines = _read_lines(state_file)
        kept = [ln for ln in lines if not ln.startswith("ask ")]
        if len(kept) == len(lines):
            return 0
        run_id = _first_val(lines, "run")
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        _atomic_write(state_file, "\n".join(kept) + "\n")
        _append_event(state_dir, run_id, state_file.name, "clear_ask", {}, tree_sha=_tree_id(repo))
        _write_active_snapshot(state_file, state_dir)
    return 0


def _cmd_end(args: list[str], state_file: Path, state_dir: Path) -> int:
    report_file = ""
    idx = 0
    while idx < len(args):
        if args[idx] == "--report-file":
            if idx + 1 >= len(args) or not args[idx + 1]:
                raise UsageError()
            report_file = args[idx + 1]
            idx += 2
        else:
            raise UsageError()

    lock_path = state_file.with_name(state_file.name + ".lock")
    run_id = "-"
    has_report = False
    with _locked(lock_path):
        lines = _need_state(state_file)
        fallback_repo = Path(os.environ.get("JSTACK_REPO") or os.getcwd())
        res = gate.evaluate_gate(state_file, mode="wait", fallback_repo=fallback_repo)
        if not res["ok"]:
            missing_text = "\n".join(str(m) for m in res["missing"])  # type: ignore[index]
            raise LedgerError(f"阶段未完成，不能清除记录：{missing_text}")

        report_text: str | None = None
        if report_file == "-":
            report_text = sys.stdin.read()
            if not report_text:
                raise LedgerError("运行摘要不能为空")
            has_report = True
        elif report_file:
            rp = Path(report_file)
            if not rp.is_file():
                raise LedgerError(f"运行摘要文件不存在：{report_file}")
            report_text = rp.read_text(encoding="utf-8", errors="replace")
            if not report_text:
                raise LedgerError("运行摘要不能为空")
            has_report = True

        run_id = _first_val(lines, "run") or "-"
        repo = Path(_first_val(lines, "repo") or os.getcwd())
        sha = _tree_id(repo)
        _append_event(state_dir, run_id, state_file.name, "end", {"has_report": has_report}, tree_sha=sha)

        row = _build_run_record(state_file, "completed", _utc_iso(), report_text)
        runs_log = _runs_jsonl(state_dir)
        runs_log.parent.mkdir(parents=True, exist_ok=True)
        with _locked(runs_log.with_suffix(".jsonl.lock")):
            with runs_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                fh.flush()

        ev = _event_file(state_dir, run_id)
        if ev.is_file():
            done = _done_file(state_dir, run_id)
            done.parent.mkdir(parents=True, exist_ok=True)
            os.replace(ev, done)
            (_events_dir(state_dir) / f"{run_id}.lock").unlink(missing_ok=True)

        (_active_dir(state_dir) / f"{state_file.name}.json").unlink(missing_ok=True)
        for suffix in ("", ".lock", ".prompt"):
            state_file.with_name(state_file.name + suffix).unlink(missing_ok=True)
    lock_path.unlink(missing_ok=True)

    print(f"jstack: 已清除阶段记录（run {run_id}）")
    if has_report:
        try:
            report.publish(state_dir, run_id)
        except (OSError, ValueError, subprocess.SubprocessError) as err:
            print(f"jstack: 发布失败：{err}", file=sys.stderr)
            raise LedgerError(f"本地记录已保存；运行 ./jstack report {run_id} 重试发布") from None
    return 0


def _cmd_show(args: list[str], state_file: Path) -> int:
    if args:
        raise UsageError()
    if not state_file.is_file():
        print("none")
        return 0
    for line in _read_lines(state_file):
        if not line.startswith("scope-baseline "):
            print(line)
    repo_str = _first_val(_read_lines(state_file), "verify_repo") or _first_val(_read_lines(state_file), "repo")
    if repo_str and Path(repo_str).is_dir():
        try:
            rdir = contract.receipt_directory(contract.resolve_worktree_root(repo_str), state_file.parent)
            rfile = rdir / "latest.json" if (rdir / "latest.json").is_file() else (rdir / "last-fail.json")
            if rfile.is_file() and rfile.stat().st_size > 0:
                print(f"verify receipt {rfile.read_text(encoding='utf-8', errors='replace').rstrip()}")
        except (OSError, contract.ContractError):
            pass
    return 0


def _cmd_gate(args: list[str], state_file: Path) -> int:
    as_json = False
    for tok in args:
        if tok == "--json":
            as_json = True
        else:
            raise UsageError()
    _need_state(state_file)
    fallback = Path(os.environ.get("JSTACK_REPO") or os.getcwd())
    res = gate.evaluate_gate(state_file, mode="wait", fallback_repo=fallback)
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    elif res["missing"]:
        for m in res["missing"]:  # type: ignore[attr-defined]
            print(m)
    else:
        print("jstack: 门禁已满足")
    return 0 if res["ok"] else 1


def _cmd_status(args: list[str], state_file: Path) -> int:
    as_json = False
    for tok in args:
        if tok == "--json":
            as_json = True
        else:
            raise UsageError()
    if not state_file.is_file():
        if as_json:
            print(json.dumps({"active": False}, ensure_ascii=False))
        else:
            print("none")
        return 0
    lines = _read_lines(state_file)
    fallback = Path(os.environ.get("JSTACK_REPO") or os.getcwd())
    res = gate.evaluate_gate(state_file, mode="wait", fallback_repo=fallback)
    payload = {
        "active": True,
        "run_id": _first_val(lines, "run"),
        "session": state_file.name,
        "repo": _first_val(lines, "repo"),
        "size": _first_val(lines, "size"),
        "stage": res["stage"],
        "path": res["path"],
        "ok": res["ok"],
        "missing": res["missing"],
        "paused": res["paused"],
        "asks": res["asks"],
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        arrow = " → ".join(res["path"]) if isinstance(res["path"], list) else ""
        print(f"run: {payload['run_id']} ({payload['session']})")
        print(f"stage: {payload['stage']} ({arrow})")
        print(f"gate: {'ok' if payload['ok'] else len(payload['missing'])} missing")
        for m in res["missing"]:  # type: ignore[attr-defined]
            print(f"  - {m}")
        for q in res["asks"]:  # type: ignore[attr-defined]
            print(f"ask: {q}")
    return 0


def _cmd_events(args: list[str], state_dir: Path, run_opt: str, state_file: Path | None) -> int:
    target_run = run_opt
    idx = 0
    while idx < len(args):
        if args[idx] == "--run":
            if idx + 1 >= len(args) or not args[idx + 1]:
                raise UsageError()
            target_run = args[idx + 1]
            idx += 2
        else:
            raise UsageError()
    if not target_run and state_file is not None and state_file.is_file():
        target_run = _first_val(_read_lines(state_file), "run")
    if not target_run or not _safe_id(target_run):
        raise LedgerError("需要有效的 --run <run-id> 或活动会话")
    for cand in (_event_file(state_dir, target_run), _done_file(state_dir, target_run)):
        if cand.is_file():
            sys.stdout.write(cand.read_text(encoding="utf-8"))
            return 0
    raise LedgerError(f"找不到运行事件日志：{target_run}")


def _cmd_resume(args: list[str], state_file: Path, state_dir: Path) -> int:
    repo_opt = ""
    rest = list(args)
    if rest and rest[0] == "--repo":
        if len(rest) < 2 or not rest[1]:
            raise UsageError()
        repo_opt = str(_normalize_repo(rest[1]))
        rest = rest[2:]
    repo_val = repo_opt or os.environ.get("JSTACK_REPO") or os.getcwd()
    try:
        if len(rest) == 2 and rest[0] == "--ticket" and rest[1]:
            resume.find(state_dir, repo_val, rest[1])
            return 0
        if len(rest) == 5 and rest[0] and rest[1] == "--from-session" and rest[2] and rest[3] == "--ticket" and rest[4]:
            old_sid = rest[2]
            if not _safe_id(old_sid):
                raise LedgerError("旧会话 ID 不能用作文件名")
            run_id, ticket = rest[0], rest[4]
            with _locked(state_file.with_name(state_file.name + ".lock")):
                resume.take_over(state_dir, run_id, old_sid, ticket, state_file.name, repo_val)
                lines = _read_lines(state_file)
                new_stage = _first_val(lines, "stage")
                repo = Path(_first_val(lines, "repo") or repo_val)
                _append_event(
                    state_dir,
                    run_id,
                    state_file.name,
                    "resume",
                    {"from_session": old_sid, "ticket": ticket, "stage": new_stage},
                    tree_sha=_tree_id(repo),
                )
                _write_active_snapshot(state_file, state_dir)
            return 0
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise LedgerError(f"续跑失败：{err}") from None
    raise UsageError()


def _cmd_pending(args: list[str], state_dir: Path, state_file: Path | None) -> int:
    repo: Path | None = None
    if state_file is not None and state_file.is_file():
        r = _first_val(_read_lines(state_file), "repo")
        if r:
            repo = Path(r)
    pending_path = _pending_file(state_dir, repo)
    if not args:
        if pending_path.is_file() and pending_path.stat().st_size > 0:
            sys.stdout.write(pending_path.read_text(encoding="utf-8", errors="replace"))
        else:
            print("none")
        return 0

    text = _collapse_ws(args)
    if not text:
        raise LedgerError('待补不能为空，写成 "<PR URL> <还剩什么>"')
    url = text.split(" ", 1)[0]
    with _locked(pending_path.with_suffix(".lock")):
        existing = _read_lines(pending_path) if pending_path.is_file() else []
        kept = [ln for ln in existing if ln.split(" ", 1)[0] != url]
        kept.append(text)
        _atomic_write(pending_path, "\n".join(kept) + "\n")
    print(f"jstack: 已记录合并后归档待补：{text}")
    return 0


def _cmd_settled(args: list[str], state_dir: Path, state_file: Path | None) -> int:
    if len(args) != 1 or not args[0]:
        raise UsageError()
    url = args[0]
    repo: Path | None = None
    if state_file is not None and state_file.is_file():
        r = _first_val(_read_lines(state_file), "repo")
        if r:
            repo = Path(r)
    pending_path = _pending_file(state_dir, repo)
    with _locked(pending_path.with_suffix(".lock")):
        if not pending_path.is_file() or pending_path.stat().st_size == 0:
            raise LedgerError(f"待补清单里没有 {url}")
        existing = _read_lines(pending_path)
        if not any(ln.split(" ", 1)[0] == url for ln in existing):
            raise LedgerError(f"待补清单里没有 {url}")
        kept = [ln for ln in existing if ln.split(" ", 1)[0] != url]
        if kept:
            _atomic_write(pending_path, "\n".join(kept) + "\n")
        else:
            pending_path.unlink(missing_ok=True)
    print(f"jstack: 已清掉待补：{url}")
    return 0


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    commands_file = here / "commands.txt"
    default_stages = here / "stages.md"
    raw = list(sys.argv[1:] if argv is None else argv)

    explicit_session: str | None = None
    explicit_run = ""
    while raw and raw[0] in ("--commands", "--session", "--run"):
        flag = raw.pop(0)
        if not raw:
            return _print_usage(commands_file, 2)
        val = raw.pop(0)
        if flag == "--commands":
            commands_file = Path(val)
        elif flag == "--session":
            explicit_session = val
        elif flag == "--run":
            explicit_run = val

    if not raw:
        cmd = ""
        rest: list[str] = []
    else:
        cmd, rest = raw[0], raw[1:]

    if cmd in ("-h", "--help", "help"):
        return _print_usage(commands_file, 2 if rest else 0)

    state_dir = state_directory()
    actor = os.environ.get("JSTACK_SUBAGENT_ID") or None

    try:
        if cmd in ("contract", "pre-push", "receipt", "check-receipt"):
            if not explicit_run and not os.environ.get("JSTACK_REPO"):
                sid = _resolve_session_from_env(explicit_session)
                if sid and _safe_id(sid):
                    cand = state_dir / sid
                    if cand.is_file():
                        recorded_repo = _first_val(_read_lines(cand), "repo")
                        if recorded_repo:
                            os.environ["JSTACK_REPO"] = recorded_repo
            contract_cmd = "verify" if cmd == "receipt" else cmd
            return contract.main([contract_cmd, *rest])

        if cmd == "events" and (explicit_run or "--run" in rest):
            return _cmd_events(rest, state_dir, explicit_run, None)

        state_file: Path | None = None
        if explicit_run:
            if not _safe_id(explicit_run):
                raise LedgerError(f"运行 ID 不能用作文件名：{explicit_run}")
            state_file = _find_session_by_run(state_dir, explicit_run)
            if state_file is None:
                raise LedgerError(f"找不到活动运行：{explicit_run}")
            if actor and cmd in MUTATING_COMMANDS and cmd not in SUBAGENT_RUN_COMMANDS:
                raise LedgerError("子代理不能执行该生命周期命令；请交给主会话")
        else:
            sid = _resolve_session_from_env(explicit_session)
            if not sid:
                print("jstack: 这个 harness 没有会话 id，阶段门禁不生效")
                return 0
            if not _safe_id(sid):
                print(f"jstack: 会话 id {sid} 不能用作文件名，阶段门禁不生效")
                return 0
            state_file = state_dir / sid
            if actor and cmd in MUTATING_COMMANDS:
                raise LedgerError("子代理不能修改主会话阶段记录；请将结果交给主会话")

        assert state_file is not None
        if cmd != "start" and state_file.is_file() and not os.environ.get("JSTACK_REPO"):
            recorded_repo = _first_val(_read_lines(state_file), "repo")
            if recorded_repo:
                os.environ["JSTACK_REPO"] = recorded_repo

        if cmd == "start":
            return _cmd_start(rest, state_file, state_dir, default_stages)
        if cmd == "enter":
            return _cmd_enter(rest, state_file, state_dir)
        if cmd == "size":
            return _cmd_size(rest, state_file, state_dir)
        if cmd == "evidence":
            return _cmd_evidence(rest, state_file, state_dir, actor)
        if cmd == "verify":
            return _cmd_verify(rest, state_file)
        if cmd == "review":
            return _cmd_review(rest, state_file, state_dir, actor)
        if cmd == "finding":
            return _cmd_review(["finding", *rest], state_file, state_dir, actor)
        if cmd == "resolution":
            return _cmd_review(["resolution", *rest], state_file, state_dir, actor)
        if cmd == "land":
            return _cmd_land(rest, state_file, state_dir, actor)
        if cmd == "pr":
            return _cmd_land(["pr", *rest], state_file, state_dir, actor)
        if cmd in ("default", "decision"):
            return _cmd_default(rest, state_file, state_dir, actor)
        if cmd == "ask":
            return _cmd_ask(rest, state_file, state_dir, actor)
        if cmd == "_clear-ask":
            return _cmd_clear_ask(state_file, state_dir)
        if cmd == "end":
            return _cmd_end(rest, state_file, state_dir)
        if cmd == "show":
            return _cmd_show(rest, state_file)
        if cmd == "gate":
            return _cmd_gate(rest, state_file)
        if cmd == "status":
            return _cmd_status(rest, state_file)
        if cmd == "events":
            return _cmd_events(rest, state_dir, explicit_run, state_file)
        if cmd == "resume":
            return _cmd_resume(rest, state_file, state_dir)
        if cmd == "pending":
            return _cmd_pending(rest, state_dir, state_file)
        if cmd == "settled":
            return _cmd_settled(rest, state_dir, state_file)
        return _print_usage(commands_file, 2)
    except UsageError:
        return _print_usage(commands_file, 2)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except LedgerError as error:
        print(f"jstack: {error}", file=sys.stderr)
        raise SystemExit(error.code)
