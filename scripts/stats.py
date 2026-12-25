#!/usr/bin/env python3
"""JStack v6 read-only weekly workflow effectiveness metrics (git rework + PR review + needs-human)."""
from __future__ import annotations

import json
import re
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

USAGE = """用法：
  jstack stats [--weeks N] [--json]

说明：
  - 在业务 Git 仓库中只读现算，默认统计最近 8 周，不存数据，不输出人名。
  - 统计列：合入数、返工率（有复核 / 无复核；无 gh 时出总返工率）、一次过、平均轮数、问人。
  - 最近 7 天合入的提交尚未满观察窗口，标为「未满 7 天」；某周本地 Git 历史或 GitHub 查询未取全时标为「数据不全」。
"""

FIX_SUBJECT_RE = re.compile(r"^(?:(?:hot)?fix(?:\([^)]*\))?[!:]?(?:\s|$)|修复)", re.I)
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
PORCELAIN_SHA_RE = re.compile(r"^([0-9a-f]{40}) \d+ \d+")
REVIEW_LINE_RE = re.compile(r"^ {0,3}(?:[-*+][ \t]+)?`*\*{0,2}复核\*{0,2}`*[：:]\s*(.+?)[`*\s]*$", re.M)
FENCE_LINE_RE = re.compile(r"^[ \t>]*(?:[-*+][ \t]+)?[ \t]*(`{3,}|~{3,})(.*)$")
ROUNDS_RE = re.compile(r"(\d+)\s*轮")
PR_NUM_SUBJECT_RE = re.compile(r"\(#(\d+)\)\s*$")
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
ROOT_DOC_STEMS = {"license", "copying", "changelog", "changes", "notice", "authors"}
INCOMPLETE_LABEL = "数据不全"
PR_SEARCH_LIMIT = 1000

ISSUES_TIMELINE_GQL = """
query($owner: String!, $name: String!, $since: DateTime!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issues(first: 100, after: $cursor, filterBy: {since: $since}, orderBy: {field: UPDATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        timelineItems(first: 100, itemTypes: [LABELED_EVENT, UNLABELED_EVENT, CLOSED_EVENT]) {
          pageInfo { hasNextPage endCursor }
          nodes {
            __typename
            ... on LabeledEvent { createdAt label { name } }
            ... on UnlabeledEvent { createdAt label { name } }
            ... on ClosedEvent { createdAt }
          }
        }
      }
    }
  }
}
""".strip()

SINGLE_ISSUE_TIMELINE_GQL = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      timelineItems(first: 100, after: $cursor, itemTypes: [LABELED_EVENT, UNLABELED_EVENT, CLOSED_EVENT]) {
        pageInfo { hasNextPage endCursor }
        nodes {
          __typename
          ... on LabeledEvent { createdAt label { name } }
          ... on UnlabeledEvent { createdAt label { name } }
          ... on ClosedEvent { createdAt }
        }
      }
    }
  }
}
""".strip()


def _iso_utc(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strip_fenced_code_blocks(md_text: str) -> str:
    out: list[str] = []
    in_fence: tuple[str, int] | None = None
    for ln in md_text.splitlines():
        m = FENCE_LINE_RE.match(ln)
        if m:
            tok, rest = m.group(1), m.group(2)
            if in_fence is None:
                if not (tok[0] == "`" and "`" in rest):
                    in_fence = (tok[0], len(tok))
                    continue
            elif tok[0] == in_fence[0] and len(tok) >= in_fence[1] and not rest.strip():
                in_fence = None
                continue
        if in_fence is None:
            out.append(ln)
    return "\n".join(out)


def _extract_review_verdict(rval: str) -> str:
    segs = [s.strip().strip("`* ") for s in re.split(r"[，,]", rval) if s.strip()]
    if len(segs) >= 2:
        return segs[1].upper()
    return ""


def is_excluded_non_code_path(rel_path: str) -> bool:
    """Exclude docs, tests, lockfiles, generated/vendor files, and migrations per Section 7."""
    p = rel_path.strip().lstrip("./")
    low = p.lower()
    parts = [seg for seg in low.split("/") if seg]
    name = parts[-1] if parts else low
    stem = name.rsplit(".", 1)[0] if "." in name else name
    ext = ("." + name.rsplit(".", 1)[1]) if "." in name else ""

    # Docs
    if low.endswith((".md", ".mdx", ".rst", ".txt", ".adoc")):
        return True
    if stem in ROOT_DOC_STEMS and ext in ("", ".md", ".txt", ".rst", ".adoc"):
        return True
    if any(seg in ("docs", "doc") for seg in parts[:-1]):
        return True

    # Tests
    if any(seg in ("test", "tests", "__tests__", "__mocks__", "evals", "fixtures", "fixture", "testdata") for seg in parts[:-1]):
        return True
    if name.startswith("test_") or re.search(r"(?:_test|\.test|\.spec)\.[a-z0-9]+$", name):
        return True

    # Lockfiles
    if name in (
        "lock.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
        "cargo.lock", "poetry.lock", "uv.lock", "pipfile.lock", "gemfile.lock",
        "composer.lock", "go.sum", "flake.lock",
    ) or low.endswith((".lock", ".lock.json", "-lock.json")):
        return True

    # Generated / vendor / snapshots
    if any(seg in ("dist", "build", "out", "vendor", "third_party", "node_modules", "upstream", "__snapshots__", "snapshots", "generated") for seg in parts[:-1]):
        return True
    if re.search(r"(?:(?:\.min\.js|\.min\.css|\.pb\.go|_pb2\.py|\.snap|\.generated)$|\.generated\.[^/]+$)", low):
        return True

    # Migrations
    if any(seg in ("migrations", "migration", "alembic") for seg in parts[:-1]):
        return True
    if "db/migrate/" in low or "prisma/migrations/" in low:
        return True

    return False


def _run_git(cwd: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), "-c", "core.quotePath=false", *args], capture_output=True, text=True, check=False)


def _detect_default_ref(cwd: Path) -> str:
    sym = _run_git(cwd, ["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"])
    if sym.returncode == 0 and sym.stdout.strip():
        remote_ref = sym.stdout.strip()
        if _run_git(cwd, ["rev-parse", "--verify", "-q", remote_ref]).returncode == 0:
            return remote_ref
    for remote_cand in ("origin/main", "origin/master"):
        if _run_git(cwd, ["rev-parse", "--verify", "-q", f"refs/remotes/{remote_cand}"]).returncode == 0:
            return remote_cand
    for cand in ("main", "master", "HEAD"):
        if _run_git(cwd, ["rev-parse", "--verify", "-q", cand]).returncode == 0:
            return cand
    return "HEAD"


def _parse_iso_ts(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        s = raw.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return None


def _read_shallow_shas(repo_root: Path) -> tuple[bool, set[str]]:
    sh_proc = _run_git(repo_root, ["rev-parse", "--is-shallow-repository"])
    is_shallow = (sh_proc.returncode == 0 and sh_proc.stdout.strip() == "true")
    if not is_shallow:
        return False, set()
    shas: set[str] = set()
    gp = _run_git(repo_root, ["rev-parse", "--git-path", "shallow"])
    if gp.returncode == 0 and gp.stdout.strip():
        sp = Path(gp.stdout.strip())
        if not sp.is_absolute():
            sp = repo_root / sp
        if sp.is_file():
            try:
                for ln in sp.read_text(encoding="utf-8", errors="replace").splitlines():
                    tok = ln.strip()
                    if len(tok) == 40:
                        shas.add(tok)
            except OSError:
                pass
    return True, shas


def compute_rework_map(
    cwd: Path,
    first_parent_commits: list[tuple[str, int, str]],
    *,
    shallow_shas: set[str] | None = None,
    is_shallow: bool = False,
) -> tuple[dict[str, list[dict[str, Any]]], list[tuple[str, int, int]], list[str]]:
    """Return (reworked_map, failed_fix_windows, failure_reasons)."""
    fp_ts = {sha: ts for sha, ts, _ in first_parent_commits}
    reworked: dict[str, list[dict[str, Any]]] = {}
    failed_windows: list[tuple[str, int, int]] = []
    reasons: list[str] = []
    sh_set = shallow_shas or set()

    def _add_reason(msg: str) -> None:
        if msg not in reasons:
            reasons.append(msg)

    for f_sha, f_ts, subj in first_parent_commits:
        if not FIX_SUBJECT_RE.match(subj.strip()):
            continue
        p_proc = _run_git(cwd, ["rev-list", "--parents", "-n", "1", f_sha])
        if p_proc.returncode != 0:
            failed_windows.append((f_sha, f_ts - 7 * 86400, f_ts))
            _add_reason("git rev-list 执行失败")
            continue
        p_toks = p_proc.stdout.strip().split()
        if len(p_toks) <= 1:
            if f_sha in sh_set or is_shallow:
                failed_windows.append((f_sha, f_ts - 7 * 86400, f_ts))
                _add_reason("浅克隆缺失修复提交的父提交")
            continue
        diff_proc = _run_git(cwd, ["diff", "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/", "-U0", "-M", f"{f_sha}^1", f_sha])
        if diff_proc.returncode != 0:
            failed_windows.append((f_sha, f_ts - 7 * 86400, f_ts))
            _add_reason("git diff 执行失败")
            continue

        file_ranges: dict[str, list[tuple[int, int]]] = {}
        cur_old_file: str | None = None
        in_hunk = False
        for ln in diff_proc.stdout.splitlines():
            if ln.startswith("diff --git "):
                cur_old_file = None
                in_hunk = False
            elif not in_hunk and ln.startswith("--- "):
                raw_old = ln[4:].strip()
                if raw_old.startswith('"') and raw_old.endswith('"'):
                    raw_old = raw_old[1:-1]
                if raw_old == "/dev/null":
                    cur_old_file = None
                else:
                    old_rel = raw_old[2:] if raw_old.startswith("a/") else raw_old
                    cur_old_file = None if is_excluded_non_code_path(old_rel) else old_rel
            elif ln.startswith("@@ "):
                in_hunk = True
                if cur_old_file is not None:
                    m = HUNK_RE.match(ln)
                    if m:
                        start = int(m.group(1))
                        count = int(m.group(2)) if m.group(2) is not None else 1
                        if count > 0:
                            file_ranges.setdefault(cur_old_file, []).append((start, count))

        for old_rel, ranges in file_ranges.items():
            l_args: list[str] = []
            for st_line, cnt in ranges:
                l_args.extend(["-L", f"{st_line},+{cnt}"])
            blame = _run_git(cwd, ["blame", "-w", "--first-parent", "--porcelain", *l_args, f"{f_sha}^1", "--", old_rel])
            if blame.returncode != 0:
                failed_windows.append((f_sha, f_ts - 7 * 86400, f_ts))
                _add_reason("git blame 执行失败")
                break
            seen_for_file: dict[str, list[int]] = {}
            for bln in blame.stdout.splitlines():
                pm = PORCELAIN_SHA_RE.match(bln)
                if not pm:
                    continue
                orig_sha = pm.group(1)
                parent_line = int(bln.split()[2])
                if orig_sha == f_sha or orig_sha not in fp_ts or orig_sha in sh_set:
                    continue
                delta = f_ts - fp_ts[orig_sha]
                if 0 <= delta <= 7 * 86400:
                    seen_for_file.setdefault(orig_sha, []).append(parent_line)
            for orig_sha, lines in seen_for_file.items():
                reworked.setdefault(orig_sha, []).append({
                    "fix_sha": f_sha,
                    "file": old_rel,
                    "old_lines": sorted(set(lines))[:10],
                })
    return reworked, failed_windows, reasons


def _sanitize_gh_reason(raw: str) -> str:
    cleaned = ANSI_ESCAPE_RE.sub("", raw or "").strip()
    first = next((ln.strip() for ln in cleaned.splitlines() if ln.strip()), "")
    if not first:
        return "gh repo view 调用失败"
    first = re.sub(r"(?i)\b(account|user|as)\s+[^\s,;)]+", r"\1 ***", first)
    first = re.sub(r"@[A-Za-z0-9_.-]+", "@***", first)
    return first[:120]


def _probe_gh_repo(cwd: Path) -> tuple[str | None, str | None, str | None]:
    """Probe GitHub repo solely via `gh repo view` (ignoring unrelated broken hosts in `gh auth status`).
    Returns (name_with_owner, hostname_if_custom, reason_if_disabled).
    """
    if not shutil.which("gh"):
        return None, None, "未安装 gh CLI"
    try:
        rv = subprocess.run(
            ["gh", "repo", "view", "--json", "nameWithOwner,url"],
            cwd=cwd, capture_output=True, text=True, timeout=15, check=False,
        )
        if rv.returncode != 0:
            # Retry minimal `--json nameWithOwner` in case a lightweight test shim checks exact args.
            rv2 = subprocess.run(
                ["gh", "repo", "view", "--json", "nameWithOwner"],
                cwd=cwd, capture_output=True, text=True, timeout=15, check=False,
            )
            if rv2.returncode != 0:
                return None, None, _sanitize_gh_reason(rv.stderr or rv.stdout or rv2.stderr or rv2.stdout)
            rv = rv2
        data = json.loads(rv.stdout)
        if not isinstance(data, dict):
            return None, None, "gh repo view 返回格式无效"
        nwo = data.get("nameWithOwner")
        if not (isinstance(nwo, str) and "/" in nwo):
            return None, None, "gh repo view 未返回有效仓库名"
        host: str | None = None
        raw_url = data.get("url")
        if isinstance(raw_url, str) and raw_url:
            parsed_host = urlparse(raw_url).hostname
            if parsed_host and parsed_host.lower() != "github.com":
                host = parsed_host
        return str(nwo), host, None
    except subprocess.TimeoutExpired:
        return None, None, "gh repo view 请求超时"
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None, "gh repo view 调用异常"


def _fetch_prs_range(
    cwd: Path,
    repo_target: str,
    q_start: int,
    q_end: int,
    *,
    limit: int = PR_SEARCH_LIMIT,
) -> tuple[bool, list[dict[str, Any]]]:
    search_q = f"merged:{_iso_utc(q_start)}..{_iso_utc(q_end)}"
    try:
        pr_proc = subprocess.run(
            [
                "gh", "pr", "list",
                "--repo", repo_target,
                "--state", "merged",
                "--search", search_q,
                "--limit", str(limit),
                "--json", "number,mergedAt,mergeCommit,body",
            ],
            cwd=cwd, capture_output=True, text=True, timeout=45, check=False,
        )
        if pr_proc.returncode != 0:
            return False, []
        raw = json.loads(pr_proc.stdout)
        if not isinstance(raw, list):
            return False, []
        items = [x for x in raw if isinstance(x, dict)]
    except (OSError, subprocess.SubprocessError, ValueError):
        return False, []

    if len(items) >= limit:
        if q_end - q_start <= 60:
            return False, []
        mid = (q_start + q_end) // 2
        ok1, part1 = _fetch_prs_range(cwd, repo_target, q_start, mid, limit=limit)
        if not ok1:
            return False, []
        ok2, part2 = _fetch_prs_range(cwd, repo_target, mid, q_end, limit=limit)
        if not ok2:
            return False, []
        dedup: dict[Any, dict[str, Any]] = {}
        for idx_item, it in enumerate([*part1, *part2]):
            key = it.get("number") if isinstance(it.get("number"), int) else f"idx:{idx_item}"
            dedup[key] = it
        return True, list(dedup.values())

    return True, items


def _append_timeline_nodes(dest: list[tuple[int, int, str]], nodes: Any) -> None:
    if not isinstance(nodes, list):
        return
    for nd in nodes:
        if not isinstance(nd, dict):
            continue
        tname = str(nd.get("__typename") or "")
        ts = _parse_iso_ts(nd.get("createdAt"))
        if ts is None:
            continue
        if tname == "LabeledEvent":
            lbl = (nd.get("label") or {}).get("name")
            if lbl == "needs-human":
                dest.append((ts, 0, "labeled"))
        elif tname == "UnlabeledEvent":
            lbl = (nd.get("label") or {}).get("name")
            if lbl == "needs-human":
                dest.append((ts, 1, "unlabeled"))
        elif tname == "ClosedEvent":
            dest.append((ts, 2, "closed"))


def _collect_gh_needs_human_graphql(
    cwd: Path,
    nwo: str,
    host: str | None,
    since_ts: int,
) -> tuple[bool, list[tuple[int, float | None]]]:
    owner, repo_name = nwo.split("/", 1)
    host_args = ["--hostname", host] if host else []
    since_iso = _iso_utc(since_ts)

    by_issue: dict[int, list[tuple[int, int, str]]] = {}
    cursor: str | None = None
    seen_cursors: set[str] = set()

    while True:
        cmd = [
            "gh", "api", "graphql", *host_args,
            "-F", f"owner={owner}",
            "-F", f"name={repo_name}",
            "-F", f"since={since_iso}",
            "-f", f"query={ISSUES_TIMELINE_GQL}",
        ]
        if cursor is not None:
            cmd.extend(["-F", f"cursor={cursor}"])
        try:
            proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=30, check=False)
            if proc.returncode != 0:
                return False, []
            payload = json.loads(proc.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            return False, []

        if not isinstance(payload, dict) or payload.get("errors"):
            return False, []
        issues_conn = (((payload.get("data") or {}).get("repository") or {}).get("issues"))
        if not isinstance(issues_conn, dict):
            return False, []

        for issue_node in (issues_conn.get("nodes") or []):
            if not isinstance(issue_node, dict):
                continue
            inum = issue_node.get("number")
            if not isinstance(inum, int):
                continue
            tl = issue_node.get("timelineItems")
            if not isinstance(tl, dict):
                return False, []
            evs = by_issue.setdefault(inum, [])
            _append_timeline_nodes(evs, tl.get("nodes"))

            tl_pi = tl.get("pageInfo") or {}
            t_has_next = bool(tl_pi.get("hasNextPage"))
            t_cursor = tl_pi.get("endCursor")
            seen_t_cursors: set[str] = set()
            while t_has_next:
                if not isinstance(t_cursor, str) or not t_cursor or t_cursor in seen_t_cursors:
                    return False, []
                seen_t_cursors.add(t_cursor)
                t_cmd = [
                    "gh", "api", "graphql", *host_args,
                    "-F", f"owner={owner}",
                    "-F", f"name={repo_name}",
                    "-F", f"number={inum}",
                    "-F", f"cursor={t_cursor}",
                    "-f", f"query={SINGLE_ISSUE_TIMELINE_GQL}",
                ]
                try:
                    t_proc = subprocess.run(t_cmd, cwd=cwd, capture_output=True, text=True, timeout=30, check=False)
                    if t_proc.returncode != 0:
                        return False, []
                    t_payload = json.loads(t_proc.stdout)
                except (OSError, subprocess.SubprocessError, ValueError):
                    return False, []
                if not isinstance(t_payload, dict) or t_payload.get("errors"):
                    return False, []
                t_tl = ((((t_payload.get("data") or {}).get("repository") or {}).get("issue") or {}).get("timelineItems"))
                if not isinstance(t_tl, dict):
                    return False, []
                _append_timeline_nodes(evs, t_tl.get("nodes"))
                t_pi2 = t_tl.get("pageInfo") or {}
                t_has_next = bool(t_pi2.get("hasNextPage"))
                t_cursor = t_pi2.get("endCursor")

        pi = issues_conn.get("pageInfo") or {}
        if not pi.get("hasNextPage"):
            break
        next_c = pi.get("endCursor")
        if not isinstance(next_c, str) or not next_c or next_c in seen_cursors:
            return False, []
        seen_cursors.add(next_c)
        cursor = next_c

    nh_events: list[tuple[int, float | None]] = []
    for _inum, evs in by_issue.items():
        evs.sort(key=lambda x: (x[0], x[1]))
        open_label_ts: int | None = None
        for ts, _ord, kind in evs:
            if kind == "labeled":
                if open_label_ts is None:
                    open_label_ts = ts
            elif kind in ("unlabeled", "closed") and open_label_ts is not None:
                if open_label_ts >= since_ts:
                    nh_events.append((open_label_ts, max(0.0, (ts - open_label_ts) / 3600.0)))
                open_label_ts = None
        if open_label_ts is not None and open_label_ts >= since_ts:
            nh_events.append((open_label_ts, None))

    return True, nh_events


def _fmt_rate(num: int, den: int) -> str:
    if den == 0:
        return "—"
    return f"{round(100 * num / den)}% ({num}/{den})"


def compute_stats(cwd: Path, weeks: int = 8) -> dict[str, Any]:
    top = _run_git(cwd, ["rev-parse", "--show-toplevel"])
    if top.returncode != 0 or not top.stdout.strip():
        raise RuntimeError(f"当前目录不是 Git 仓库：{cwd}")
    repo_root = Path(top.stdout.strip())

    now_ts = int(time.time())
    window_start = now_ts - weeks * 7 * 86400
    default_ref = _detect_default_ref(repo_root)
    is_shallow, shallow_shas = _read_shallow_shas(repo_root)
    git_incomplete_reasons: list[str] = []

    has_target_commit = (_run_git(repo_root, ["rev-parse", "--verify", "-q", f"{default_ref}^{{commit}}"]).returncode == 0)
    if not has_target_commit:
        any_rev = _run_git(repo_root, ["rev-list", "-n", "1", "--all"])
        if any_rev.returncode == 0 and not any_rev.stdout.strip():
            git_log_ok = True
            fp_commits: list[tuple[str, int, str]] = []
        else:
            git_log_ok = False
            fp_commits = []
            git_incomplete_reasons.append("git log 执行失败")
    else:
        log_proc = _run_git(repo_root, [
            "log", "--first-parent",
            f"--since={window_start - 86400}",
            "--format=%H%x09%ct%x09%s",
            default_ref,
        ])
        git_log_ok = (log_proc.returncode == 0)
        if not git_log_ok:
            fp_commits = []
            git_incomplete_reasons.append("git log 执行失败")
        else:
            parsed: list[tuple[str, int, str]] = []
            for ln in log_proc.stdout.splitlines():
                parts = ln.split("\t", 2)
                if len(parts) == 3:
                    parsed.append((parts[0], int(parts[1]), parts[2]))
            parsed.reverse()
            fp_commits = parsed

    shallow_cutoff_ts: int | None = None
    if is_shallow and git_log_ok:
        hit_ts = [ts for sha, ts, _ in fp_commits if sha in shallow_shas]
        if hit_ts:
            shallow_cutoff_ts = max(hit_ts)
        elif fp_commits and not shallow_shas:
            shallow_cutoff_ts = fp_commits[0][1]
        elif not fp_commits:
            tip_p = _run_git(repo_root, ["log", "-n", "1", "--format=%H%x09%ct", default_ref])
            if tip_p.returncode == 0 and "\t" in tip_p.stdout.strip():
                _t_sha, t_raw = tip_p.stdout.strip().split("\t", 1)
                t_val = int(t_raw)
                if t_val > window_start:
                    shallow_cutoff_ts = t_val
        if shallow_cutoff_ts is not None and shallow_cutoff_ts > window_start:
            c_day = datetime.fromtimestamp(shallow_cutoff_ts, tz=timezone.utc).strftime("%Y-%m-%d")
            git_incomplete_reasons.append(f"当前为浅克隆仓库，本地 Git 历史在 {c_day} 截断")

    rework_map, failed_fix_windows, rw_reasons = (
        compute_rework_map(repo_root, fp_commits, shallow_shas=shallow_shas, is_shallow=is_shallow)
        if git_log_ok else ({}, [], [])
    )
    for r_msg in rw_reasons:
        if r_msg not in git_incomplete_reasons:
            git_incomplete_reasons.append(r_msg)
    nwo, gh_host, gh_reason = _probe_gh_repo(repo_root)
    gh_enabled = nwo is not None

    pr_by_sha: dict[str, dict[str, Any]] = {}
    pr_by_num: dict[int, dict[str, Any]] = {}
    week_pr_ok: list[bool] = [False] * weeks
    nh_ok = False
    nh_events: list[tuple[int, float | None]] = []

    if gh_enabled and nwo is not None:
        repo_target = f"{gh_host}/{nwo}" if gh_host else nwo
        for idx in range(weeks):
            b_start = window_start + idx * 7 * 86400
            b_end = b_start + 7 * 86400
            ok_w, w_prs = _fetch_prs_range(repo_root, repo_target, b_start, b_end)
            week_pr_ok[idx] = ok_w
            if ok_w:
                for pr in w_prs:
                    mc = (pr.get("mergeCommit") or {}).get("oid")
                    if isinstance(mc, str) and mc:
                        pr_by_sha[mc] = pr
                    if isinstance(pr.get("number"), int):
                        pr_by_num[pr["number"]] = pr
        nh_ok, nh_events = _collect_gh_needs_human_graphql(repo_root, nwo, gh_host, window_start)

    def _find_pr_for_commit(sha: str, subj: str) -> dict[str, Any] | None:
        if sha in pr_by_sha:
            return pr_by_sha[sha]
        m = PR_NUM_SUBJECT_RE.search(subj.strip())
        if m:
            return pr_by_num.get(int(m.group(1)))
        return None

    rows: list[dict[str, Any]] = []
    # Build `weeks` 7-day buckets oldest -> newest; the last bucket is [now_ts - 7d, now_ts] ("未满 7 天").
    for idx in range(weeks):
        b_start = window_start + idx * 7 * 86400
        b_end = b_start + 7 * 86400
        is_immature_week = (idx == weeks - 1)
        start_str = datetime.fromtimestamp(b_start, tz=timezone.utc).strftime("%m-%d")
        end_str = datetime.fromtimestamp(b_end, tz=timezone.utc).strftime("%m-%d")
        label = f"{start_str}~{end_str}"

        w_commits = [(s, t, sub) for s, t, sub in fp_commits if b_start < t <= b_end]
        week_git_ok = git_log_ok and (shallow_cutoff_ts is None or b_start > shallow_cutoff_ts)
        week_rework_ok = week_git_ok and not any(
            (s != bad_sha and w0 <= t <= w1)
            for s, t, _ in w_commits
            for bad_sha, w0, w1 in failed_fix_windows
        )
        merged_count = len(w_commits)
        merged_out: int | None = merged_count if week_git_ok else None

        if not gh_enabled:
            if not week_git_ok:
                rework_str = INCOMPLETE_LABEL
            elif is_immature_week:
                rework_str = "未满 7 天" if merged_count > 0 else "—"
            elif not week_rework_ok:
                rework_str = INCOMPLETE_LABEL
            else:
                rw_n = sum(1 for s, _, _ in w_commits if s in rework_map)
                rework_str = _fmt_rate(rw_n, merged_count)
            rows.append({
                "week": label,
                "merged": merged_out,
                "rework": rework_str,
                "git_complete": week_git_ok,
                "rework_complete": week_rework_ok,
            })
            continue

        if not week_git_ok:
            rework_str = INCOMPLETE_LABEL
            first_pass_str = INCOMPLETE_LABEL
            avg_rounds_str = INCOMPLETE_LABEL
        elif not week_pr_ok[idx]:
            rework_str = ("未满 7 天" if merged_count > 0 else "—") if is_immature_week else INCOMPLETE_LABEL
            first_pass_str = INCOMPLETE_LABEL
            avg_rounds_str = INCOMPLETE_LABEL
        else:
            rev_total = rev_rw = ctrl_total = ctrl_rw = 0
            rounds_list: list[int] = []
            first_pass_n = 0
            reviewed_pr_n = 0
            seen_prs: set[int] = set()

            for s, _t, sub in w_commits:
                pr = _find_pr_for_commit(s, sub)
                body = _strip_fenced_code_blocks(str((pr or {}).get("body") or ""))
                rm = REVIEW_LINE_RE.search(body)
                is_rw = s in rework_map
                if rm:
                    rev_total += 1
                    if is_rw:
                        rev_rw += 1
                    pnum = (pr or {}).get("number")
                    if isinstance(pnum, int) and pnum not in seen_prs:
                        seen_prs.add(pnum)
                        rval = rm.group(1)
                        rd_m = ROUNDS_RE.search(rval)
                        if rd_m:
                            rds = int(rd_m.group(1))
                            reviewed_pr_n += 1
                            rounds_list.append(rds)
                            if rds == 1 and _extract_review_verdict(rval) in ("PASS", "PASS+NOTES"):
                                first_pass_n += 1
                else:
                    ctrl_total += 1
                    if is_rw:
                        ctrl_rw += 1

            if is_immature_week:
                rework_str = "未满 7 天" if merged_count > 0 else "—"
            elif not week_rework_ok:
                rework_str = INCOMPLETE_LABEL
            else:
                rework_str = f"有复核 {_fmt_rate(rev_rw, rev_total)} / 无复核 {_fmt_rate(ctrl_rw, ctrl_total)}"

            first_pass_str = _fmt_rate(first_pass_n, reviewed_pr_n)
            avg_rounds_str = f"{(sum(rounds_list) / len(rounds_list)):.1f}" if rounds_list else "—"

        if not nh_ok:
            nh_str = INCOMPLETE_LABEL
        else:
            w_nh = [dur for ts, dur in nh_events if b_start < ts <= b_end]
            if not w_nh:
                nh_str = "0"
            else:
                closed_durs = [d for d in w_nh if d is not None]
                if closed_durs:
                    med = statistics.median(closed_durs)
                    nh_str = f"{len(w_nh)} 次（中位 {med:.1f}h）"
                else:
                    nh_str = f"{len(w_nh)} 次（待决）"

        rows.append({
            "week": label,
            "merged": merged_out,
            "rework": rework_str,
            "first_pass": first_pass_str,
            "avg_rounds": avg_rounds_str,
            "needs_human": nh_str,
            "git_complete": week_git_ok,
            "rework_complete": week_rework_ok,
            "pr_complete": week_pr_ok[idx],
            "needs_human_complete": nh_ok,
        })

    git_complete = bool(git_log_ok and not git_incomplete_reasons and all(r["git_complete"] and r["rework_complete"] for r in rows))
    return {
        "default_ref": default_ref,
        "weeks": weeks,
        "is_shallow": is_shallow,
        "git_complete": git_complete,
        "git_incomplete_reason": "；".join(git_incomplete_reasons) if git_incomplete_reasons else None,
        "gh_enabled": gh_enabled,
        "gh_disabled_reason": gh_reason,
        "rows": rows,
        "reworked_commits": [
            {"commit": sha, "reworked_by": hits}
            for sha, hits in sorted(rework_map.items())
            if any(s == sha and t > window_start for s, t, _ in fp_commits)
        ],
    }


def render_stats_table(report: dict[str, Any]) -> str:
    rows = report["rows"]
    notes: list[str] = []
    if git_reason := report.get("git_incomplete_reason"):
        notes.append(f"注：Git 历史统计不完整（{git_reason}）")
    if not report["gh_enabled"]:
        lines = [
            "| 周（UTC） | 合入数 | 返工率 |",
            "|---|---:|---|",
        ]
        for r in rows:
            m_cell = INCOMPLETE_LABEL if r["merged"] is None else str(r["merged"])
            lines.append(f"| {r['week']} | {m_cell} | {r['rework']} |")
        if reason := report.get("gh_disabled_reason"):
            notes.append(f"注：未显示 GitHub PR / Issue 统计列（{reason}）")
        if notes:
            lines.append("\n" + "\n".join(notes))
        return "\n".join(lines)

    lines = [
        "| 周（UTC） | 合入数 | 返工率 | 一次过 | 平均轮数 | 问人 |",
        "|---|---:|---|---|---|---|",
    ]
    for r in rows:
        m_cell = INCOMPLETE_LABEL if r["merged"] is None else str(r["merged"])
        lines.append(
            f"| {r['week']} | {m_cell} | {r['rework']} | {r['first_pass']} | {r['avg_rounds']} | {r['needs_human']} |"
        )
    if notes:
        lines.append("\n" + "\n".join(notes))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(a in ("-h", "--help", "help") for a in args):
        print(USAGE, end="")
        return 0

    weeks = 8
    as_json = False
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--weeks":
            if i + 1 >= len(args):
                print("jstack: --weeks 后必须指定正整数", file=sys.stderr)
                return 2
            try:
                weeks = int(args[i + 1])
            except ValueError:
                print(f"jstack: --weeks 参数无效：{args[i + 1]}", file=sys.stderr)
                return 2
            i += 2
        elif tok.startswith("--weeks="):
            try:
                weeks = int(tok.split("=", 1)[1])
            except ValueError:
                print(f"jstack: --weeks 参数无效：{tok}", file=sys.stderr)
                return 2
            i += 1
        elif tok == "--json":
            as_json = True
            i += 1
        else:
            print(f"jstack: 未知参数：{tok}\n{USAGE}", file=sys.stderr)
            return 2

    if weeks <= 0:
        print("jstack: --weeks 必须大于 0", file=sys.stderr)
        return 2

    try:
        report = compute_stats(Path.cwd(), weeks=weeks)
    except RuntimeError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 141
    except OSError as exc:
        print(f"jstack: 文件系统操作失败：{exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_stats_table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
