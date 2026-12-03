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
    repo = ""
    decision = ""
    limit_raw = "20"
    json_mode = False
    show = ""
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            print(USAGE)
            raise SystemExit(0)
        if arg == "--repo":
            if i + 1 >= len(argv) or not argv[i + 1]:
                die("--repo 后面要跟目录")
            repo = argv[i + 1]
            i += 2
        elif arg == "--decision":
            if i + 1 >= len(argv) or not argv[i + 1]:
                die("--decision 后面要跟搜索文字")
            decision = argv[i + 1]
            i += 2
        elif arg == "--limit":
            if i + 1 >= len(argv) or not argv[i + 1]:
                die("--limit 后面要跟正整数")
            limit_raw = argv[i + 1]
            i += 2
        elif arg.startswith("--limit="):
            limit_raw = arg.split("=", 1)[1]
            i += 1
        elif arg == "--json":
            json_mode = True
            i += 1
        elif arg == "--show":
            if i + 1 >= len(argv) or not argv[i + 1]:
                die("--show 后面要跟 run id")
            show = argv[i + 1]
            i += 2
        else:
            die(f"未知参数：{arg}（{USAGE}）")
    if not limit_raw.isdigit() or int(limit_raw) <= 0:
        die("--limit 需要正整数")
    return repo, decision, int(limit_raw), json_mode, show


def resolve_repo(repo: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", repo, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        proc = None
    target = proc.stdout.strip() if proc is not None and proc.returncode == 0 and proc.stdout.strip() else repo
    if not Path(target).is_dir():
        die(f"找不到仓库：{repo}")
    resolved = os.path.realpath(target)
    if not Path(resolved).is_dir():
        die(f"找不到仓库：{repo}")
    return resolved


def collect_files() -> list[Path]:
    state = os.environ.get("JSTACK_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state"),
        "jstack",
        "sessions",
    )
    root = Path(os.path.dirname(state.rstrip("/")))
    files: list[Path] = []
    log = root / "runs.jsonl"
    if log.is_file():
        files.append(log)
    active = root / "runs" / "active"
    if active.is_dir():
        files.extend(p for p in sorted(active.glob("*.json")) if p.is_file())
    return files


def load_records(files: list[Path]) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    records: list[dict[str, Any]] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            die("运行记录格式损坏")
        idx = 0
        length = len(text)
        while idx < length:
            while idx < length and text[idx].isspace():
                idx += 1
            if idx >= length:
                break
            try:
                obj, next_idx = decoder.raw_decode(text, idx)
            except json.JSONDecodeError:
                die("运行记录格式损坏")
            if not isinstance(obj, dict):
                die("运行记录格式损坏")
            records.append(obj)
            idx = next_idx
    return records


def format_table(records: list[dict[str, Any]]) -> str:
    headers = ["ENDED", "STATUS", "SIZE", "REPO", "TICKET", "PATH", "EVID", "DEFAULTS", "ASKS", "DURATION", "RUN"]
    rows: list[list[str]] = [headers]
    for r in records:
        ended = str(r.get("ended_at") or "unfinished")
        status = "" if r.get("status") is None else str(r["status"])
        size = "" if r.get("size") is None else str(r["size"])
        repo_val = "" if r.get("repo") is None else str(r["repo"])
        repo_name = repo_val.split("/")[-1]
        ticket = "" if r.get("ticket") is None else str(r["ticket"])
        path = ("" if r.get("path") is None else str(r["path"])).replace(",", "→")
        evidence = r.get("evidence") or []
        defaults = r.get("defaults") or []
        evid = str(len(evidence))
        defaults_count = str(len(defaults))
        asks = "" if r.get("asks") is None else str(r["asks"])
        duration = str(r["duration_s"]) if r.get("duration_s") is not None else "-"
        run_id = "" if r.get("run_id") is None else str(r["run_id"])
        rows.append([ended, status, size, repo_name, ticket, path, evid, defaults_count, asks, duration, run_id])

    widths = [max(len(row[col]) for row in rows) for col in range(len(headers))]
    lines: list[str] = []
    for row in rows:
        padded = [row[col].ljust(widths[col]) if col < len(headers) - 1 else row[col] for col in range(len(headers))]
        lines.append("  ".join(padded).rstrip())
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    repo, decision, limit, json_mode, show = parse_args(sys.argv[1:] if argv is None else argv)
    files = collect_files()
    if not files:
        print("没有运行记录")
        return 0

    resolved_repo = resolve_repo(repo) if repo else ""
    records = load_records(files)

    filtered: list[dict[str, Any]] = []
    for rec in records:
        if resolved_repo and rec.get("repo") != resolved_repo:
            continue
        if decision:
            defaults = rec.get("defaults")
            if not isinstance(defaults, list) or not any(isinstance(item, str) and decision in item for item in defaults):
                continue
        filtered.append(rec)

    filtered.sort(key=lambda r: str(r.get("started_at") or ""))
    filtered.reverse()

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
        return 0

    print(format_table(limited))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
