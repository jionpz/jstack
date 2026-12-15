#!/usr/bin/env python3
"""Publish an archived flow run summary to its ticket and pull request."""
from __future__ import annotations
import argparse, json, os, re, stat, subprocess, sys
from pathlib import Path
from urllib.parse import urlsplit
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path: sys.path.insert(0, _HERE)
import config
START = re.compile(r"^<!-- jstack-report (\S+) ([A-Za-z0-9._-]+) -->\r?$", re.M)
END = re.compile(r"^<!-- /jstack-report -->\r?$", re.M)
def _repo_root(d: Path) -> Path: return config.worktree_root(d) or d.resolve()
def _looks_like_remote(v: str) -> bool:
    if "://" in v or re.match(r"^(?:[^@/]+@)?\[[^\]]+\]:", v): return True
    return False if re.match(r"^[A-Za-z]:[\\/]", v) else bool(re.match(r"^(?:[^@/\s]+@)?[^/:\s]+:", v))
def _load_run(path: Path, run_id: str):
    try: lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError: return None
    for line in reversed(lines):
        try: row = json.loads(line)
        except (TypeError, ValueError): continue
        if isinstance(row, dict) and row.get("run_id") == run_id: return row
    return None
def _local_ticket(root: Path, cfg: dict[str, object], value: str) -> Path:
    ticket = (root / value).resolve()
    if not ticket.is_relative_to(root): raise ValueError("本地 ticket 须位于仓库内")
    rel, configured = ticket.relative_to(root), cfg.get("local_dir")
    if configured:
        d = (root / str(configured)).resolve()
        if not d.is_relative_to(root): raise ValueError("tracker.local_dir 必须位于仓库内")
        allowed = ticket.is_relative_to(d)
    else:
        allowed = ticket.is_relative_to((root / "docs/agents/tickets").resolve()) or (rel.parts[:1] == (".scratch",) and len(rel.parts) >= 4 and rel.parts[-2] == "issues")
    if not allowed or ticket.suffix != ".md":
        raise ValueError("本地 ticket 须为 docs/agents/tickets 或 .scratch/<slug>/issues 下的 Markdown 路径" + ("（或 tracker.local_dir 下）" if configured else ""))
    if not ticket.is_file(): raise ValueError(f"本地 ticket 不存在：{value}")
    return ticket
def _section_for(orig: str, row: dict[str, object], summary: str) -> str:
    starts, ends = list(START.finditer(orig)), list(END.finditer(orig))
    ver = (str(row.get("ended_at") or row.get("started_at") or ""), str(row["run_id"]))
    sec = f"<!-- jstack-report {ver[0]} {ver[1]} -->\n{summary}\n<!-- /jstack-report -->"
    if not starts and not ends: return orig + ("\n\n" if orig else "") + sec + "\n"
    if len(starts) != 1 or len(ends) != 1 or starts[0].end() >= ends[0].start(): raise ValueError("已有运行摘要的边界不完整")
    if (starts[0].group(1), starts[0].group(2)) >= ver: return orig
    return orig[: starts[0].start()] + sec + orig[ends[0].end() - int(ends[0].group(0).endswith("\r")):]
def _gh(host: str, method: str, endpoint: str, body: str | None = None, paginate: bool = False):
    cmd = ["gh", "api", "--hostname", host, "-X", method, endpoint] + (["--paginate", "--slurp"] if paginate else []) + (["--input", "-"] if body is not None else [])
    res = subprocess.run(cmd, input=json.dumps({"body": body}) if body is not None else "", capture_output=True, text=True, timeout=30, check=False)
    if res.returncode != 0:
        raise ValueError(f"GitHub {method} {endpoint} 失败（gh 退出码 {res.returncode}）" + (f"：{res.stderr.strip()}" if res.stderr.strip() else ""))
    return json.loads(res.stdout) if res.stdout.strip() else None
def publish(state_dir: Path, run_id: str, explicit: str | None = None, environ: str | None = None, *, write_tracked: bool = False) -> None:
    path = state_dir.parent / "runs.jsonl"
    row = _load_run(path, run_id)
    if not row or row.get("status") != "completed" or not row.get("report"): raise ValueError("没有可发布的已完成运行摘要")
    rec = row.get("repo")
    if isinstance(rec, str) and rec not in ("", "-") and Path(rec).is_absolute():
        if explicit is not None and _repo_root(Path(explicit)) != Path(rec).resolve(): raise ValueError("运行摘要属于另一个仓库")
        directory = Path(rec).resolve()
    else: directory = Path(explicit or environ or os.getcwd()).resolve()
    if not config.same_repository(rec, directory): raise ValueError("运行摘要属于另一个仓库")
    # Legacy archives have one known target, not every alias in "tickets".
    parts = row.get("ticket_results") or {row.get("ticket"): {**row, "explicit": row.get("ticket_explicit")}}
    eligible = {k: v for k, v in parts.items() if not v.get("worktree") or v["worktree"] == rec}
    if len(eligible) != len(parts): print("jstack: 其他工作树的 ticket 结果仅保存在本地归档")
    parts = eligible
    tickets = [k for k, v in parts.items() if v.get("explicit") and k not in (None, "", "-")]
    prs = {p for v in parts.values() for p in v.get("prs") or [] if isinstance(p, str)}
    if not tickets and not prs: print("jstack: 运行摘要已留在本地"); return
    root = _repo_root(directory)
    cfg, origin_url, remote = config.tracker_settings(root), config.git(root, "config", "--get", "remote.origin.url")[1], config.remote_id(root)
    host, slug = remote.split("/", 1) if remote else (None, None)
    tt = cfg.get("type")
    if not tt:
        if remote is not None and host == "github.com": tt = "github"
        elif remote is not None: raise ValueError(f"远端 {host} 没有对应的 tracker：在 .jstack/config.json 的 tracker.type 里指定 github 或 local")
        elif origin_url and _looks_like_remote(origin_url): raise ValueError(f"认不出远端地址 {origin_url}：在 .jstack/config.json 的 tracker.type 里指定 github 或 local")
        elif not origin_url and config.git(root, "remote")[1].split():
            raise ValueError(f"认不出远端：没有 origin（现有远端：{', '.join(config.git(root, 'remote')[1].split())}）。在 .jstack/config.json 的 tracker.type 里指定 github 或 local")
        else: tt = "local"
    local_files, issues, pull_reqs = {}, [], {}
    if tt == "local": local_files = {_local_ticket(root, cfg, str(v)): v for v in tickets}
    elif tt == "github":
        if not remote: raise ValueError("tracker.type=github 需要 GitHub remote")
        for v in tickets:
            if not re.fullmatch(r"#[1-9][0-9]*", str(v)): raise ValueError("GitHub issue 须使用本仓库的 #编号")
            issues.append(str(v)[1:])
    elif tt == "gitlab": raise ValueError("tracker.type=gitlab 暂不支持：glab 适配未实现，请先用 local")
    else: raise ValueError(f"不支持的 tracker 类型：{tt}")
    if prs and not remote: raise ValueError("报告只发往当前仓库的 GitHub PR")
    if remote and host and slug:
        for url in prs:
            p, segments = urlsplit(url), urlsplit(url).path.strip("/").split("/")
            if p.scheme != "https" or not p.hostname or p.hostname.casefold() != host.casefold() or len(segments) != 4 or segments[2] != "pull" or not segments[3].isdigit() or f"{segments[0]}/{segments[1]}".casefold() != slug.casefold():
                raise ValueError("报告只发往当前仓库的 GitHub PR")
            pull_reqs[segments[3]] = url
    excerpt = str(row.get("report") or "").strip("\n")
    if not excerpt: raise ValueError("运行记录里没有摘要")
    defs = "\n".join(f"- {i}" for i in (row.get("defaults") or [])) or "- 无"
    def summary(ref=None, pr=None):
        checks = []
        for key, part in parts.items():
            if (pr and pr not in part["prs"]) or (not pr and key != ref): continue
            label = f"[{key}] " if len(parts) > 1 else ""
            checks.extend(f"- {label}{i.removeprefix('verify ')}" for i in part.get("evidence") or [] if isinstance(i, str) and i.startswith("verify "))
        proof = "\n".join(checks) or "- 本次无验证记录"
        return f"## 运行摘要\n\n{excerpt}\n\n## 验证\n\n{proof}\n\n## 默认决定\n\n{defs}".replace("<!-- jstack-", "&lt;!-- jstack-").replace("<!-- /jstack-", "&lt;!-- /jstack-")
    deferred = []
    with config.locked(path.with_name("report.lock")):
        for tp, ref in local_files.items():
            if not write_tracked and config.git(root, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", str(tp.relative_to(root)))[0] != 1:
                deferred.append(ref)
                continue
            cur = tp.read_text(encoding="utf-8")
            upd = _section_for(cur, row, summary(ref))
            if upd != cur: config.atomic_write(tp, upd, mode=stat.S_IMODE(tp.stat().st_mode))
        if remote and host and slug:
            for num in dict.fromkeys(issues):
                ep, marker = f"repos/{slug}/issues/{num}/comments", f"<!-- jstack-run {row['run_id']} -->"
                pgs = _gh(host, "GET", ep, paginate=True) or []
                if isinstance(pgs, dict): pgs = [pgs]
                if not any(isinstance(c, dict) and isinstance(c.get("body"), str) and c["body"].startswith(marker + "\n") for pg in pgs if isinstance(pg, list) for c in pg):
                    _gh(host, "POST", ep, f"{marker}\n{summary('#' + num)}")
            for num, url in pull_reqs.items():
                ep = f"repos/{slug}/pulls/{num}"
                cur = _gh(host, "GET", ep)
                body = (cur.get("body") if isinstance(cur, dict) else "") or ""
                if (upd := _section_for(body, row, summary(pr=url))) != body: _gh(host, "PATCH", ep, upd)
    if deferred:
        print(f"jstack: 摘要已归档；未改动已跟踪的 ticket：{', '.join(deferred)}。要写入工作树，请运行 ./jstack report {run_id}")
    else: print("jstack: 运行摘要已写入 tracker")
def main() -> int:
    if os.environ.get("JSTACK_SUBAGENT_ID"): sys.exit("jstack: 子代理不能发布运行摘要")
    ap = argparse.ArgumentParser(prog="./jstack report"); ap.add_argument("run_id"); ap.add_argument("--repo", help="任务仓库目录；默认用运行记录里的 repo")
    try: publish(config.state_directory(), (args := ap.parse_args()).run_id, explicit=args.repo, environ=os.environ.get("JSTACK_REPO"), write_tracked=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc: sys.exit(f"jstack: 发布运行摘要失败：{exc}")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
