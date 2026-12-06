#!/usr/bin/env python3
"""Read-only `jstack runs` CLI implemented with Python 3.9+ stdlib (no jq required)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

USAGE = "用法：./jstack runs [--repo <dir>] [--decision <text>] [--limit N] [--json] [--show <run-id>]"


def die(msg: str) -> None:
    print(f"jstack: {msg}", file=sys.stderr)
    raise SystemExit(1)


def parse_args(argv: list[str]) -> tuple[str, str, int, bool, str]:
    repo = decision = show = ""
    limit_raw, json_mode, i = "20", False, 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            print(USAGE)
            raise SystemExit(0)
        if arg in ("--repo", "--decision", "--limit", "--show"):
            if i + 1 >= len(argv) or not argv[i + 1]:
                die({"--repo": "--repo 后面要跟目录", "--decision": "--decision 后面要跟搜索文字", "--limit": "--limit 后面要跟正整数", "--show": "--show 后面要跟 run id"}[arg])
            val = argv[i + 1]
            if arg == "--repo":
                repo = val
            elif arg == "--decision":
                decision = val
            elif arg == "--limit":
                limit_raw = val
            else:
                show = val
            i += 2
        elif arg.startswith("--limit="):
            limit_raw = arg.split("=", 1)[1]
            i += 1
        elif arg == "--json":
            json_mode = True
            i += 1
        else:
            die(f"未知参数：{arg}（{USAGE}）")
    if not limit_raw.isdigit() or int(limit_raw) <= 0:
        die("--limit 需要正整数")
    return repo, decision, int(limit_raw), json_mode, show


def resolve_repo(repo: str) -> str:
    try:
        proc = subprocess.run(["git", "-C", repo, "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
    except OSError:
        proc = None
    target = proc.stdout.strip() if proc is not None and proc.returncode == 0 and proc.stdout.strip() else repo
    if not Path(target).is_dir():
        die(f"找不到仓库：{repo}")
    resolved = os.path.realpath(target)
    if not Path(resolved).is_dir():
        die(f"找不到仓库：{repo}")
    return resolved


def _session_record(data: dict[str, Any], sid: str) -> dict[str, Any]:
    if "status" in data and "evidence" in data and all(isinstance(x, str) for x in (data.get("evidence") or [])):
        return data
    ev = [f"{e['stage']} {e['text']}" for e in (data.get("evidence") or []) if isinstance(e, dict)]
    land = data.get("land") if isinstance(data.get("land"), dict) else {}
    raw_path = data.get("path")
    return {
        "run_id": data.get("run_id") or "-",
        "status": "unfinished",
        "started_at": data.get("started_at") or "-",
        "ended_at": None,
        "duration_s": None,
        "repo": data.get("repo") or "-",
        "ticket": data.get("ticket") or "-",
        "size": data.get("size") or "-",
        "path": ",".join(str(x) for x in raw_path) if isinstance(raw_path, list) else str(raw_path or ""),
        "stage": data.get("stage") or "",
        "asks": data.get("asks", 0),
        "needs_human": bool(data.get("asks") or data.get("ask")),
        "evidence": ev,
        "defaults": data.get("defaults") or [],
        "prs": land.get("prs") or [],
        "session": sid,
    }


def load_records() -> list[dict[str, Any]]:
    state_dir = Path(os.environ.get("JSTACK_STATE_DIR") or Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "jstack/sessions")
    root = state_dir.parent
    decoder = json.JSONDecoder()
    records: list[dict[str, Any]] = []
    log = root / "runs.jsonl"
    if log.is_file():
        try:
            text = log.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            die("运行记录格式损坏")
        idx, length = 0, len(text)
        while idx < length:
            while idx < length and text[idx].isspace():
                idx += 1
            if idx >= length:
                break
            try:
                obj, idx = decoder.raw_decode(text, idx)
            except json.JSONDecodeError:
                die("运行记录格式损坏")
            if not isinstance(obj, dict):
                die("运行记录格式损坏")
            records.append(obj)
    if state_dir.is_dir():
        for p in sorted(state_dir.iterdir()):
            if not p.is_file() or p.name.endswith((".lock", ".prompt")) or p.name.startswith((".", "pending.")):
                continue
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(obj, dict) and obj.get("run_id"):
                records.append(_session_record(obj, p.name))
    return records


def format_table(records: list[dict[str, Any]]) -> str:
    headers = ["ENDED", "STATUS", "SIZE", "REPO", "TICKET", "PATH", "EVID", "DEFAULTS", "ASKS", "DURATION", "RUN"]
    rows = [headers]
    for r in records:
        rows.append([
            str(r.get("ended_at") or "unfinished"),
            "" if r.get("status") is None else str(r["status"]),
            "" if r.get("size") is None else str(r["size"]),
            ("" if r.get("repo") is None else str(r["repo"])).split("/")[-1],
            "" if r.get("ticket") is None else str(r["ticket"]),
            ("" if r.get("path") is None else str(r["path"])).replace(",", "→"),
            str(len(r.get("evidence") or [])),
            str(len(r.get("defaults") or [])),
            "" if r.get("asks") is None else str(r["asks"]),
            str(r["duration_s"]) if r.get("duration_s") is not None else "-",
            "" if r.get("run_id") is None else str(r["run_id"]),
        ])
    widths = [max(len(row[c]) for row in rows) for c in range(len(headers))]
    return "\n".join("  ".join(row[c].ljust(widths[c]) if c < len(headers) - 1 else row[c] for c in range(len(headers))).rstrip() for row in rows)


def main(argv: list[str] | None = None) -> int:
    repo, decision, limit, json_mode, show = parse_args(sys.argv[1:] if argv is None else argv)
    records = load_records()
    if not records:
        print("没有运行记录")
        return 0
    resolved_repo = resolve_repo(repo) if repo else ""
    filtered = [
        r for r in records
        if (not resolved_repo or r.get("repo") == resolved_repo)
        and (not decision or (isinstance(r.get("defaults"), list) and any(isinstance(x, str) and decision in x for x in r["defaults"])))
    ]
    filtered.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
    if not filtered:
        print("没有匹配的运行记录")
        return 0
    if show:
        matches = [r for r in filtered if r.get("run_id") == show]
        if not matches:
            die(f"没有运行记录：{show}")
        for rec in matches:
            print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0
    limited = filtered[:limit]
    if json_mode:
        for rec in limited:
            print(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
    else:
        print(format_table(limited))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
