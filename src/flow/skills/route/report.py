#!/usr/bin/env python3
"""Publish an archived flow run summary to its ticket and pull request."""

import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


START = re.compile(r"^<!-- jstack-report (\S+) ([A-Za-z0-9._-]+) -->\r?$", re.M)
END = re.compile(r"^<!-- /jstack-report -->\r?$", re.M)


def git(directory, *args):
    result = subprocess.run(
        ["git", "-C", str(directory), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def repo_root(directory):
    root = git(directory, "rev-parse", "--show-toplevel")
    return Path(root or directory).resolve()


def remote_id(directory):
    value = git(directory, "config", "--get", "remote.origin.url")
    # 两侧的斜杠和 .git 后缀都不算仓库标识的一部分：https://host/owner/repo/ 与 host:owner/repo.git 是同一个仓库。
    if "://" in value:
        try:
            parsed = urlsplit(value)
            host, path = parsed.hostname, parsed.path.strip("/")
        except ValueError:
            return None
    else:
        match = re.fullmatch(r"(?:[^@/]+@)?([A-Za-z\d.-]+):([^?#]+)", value)
        host, path = match.groups() if match else (None, "")
        path = path.strip("/")
    if not host or not re.fullmatch(r"[A-Za-z\d_.-]+(?:/[A-Za-z\d_.-]+)+", path):
        return None
    return f"{host.lower()}/{path.removesuffix('.git')}"


def looks_like_remote(value):
    """True for a forge address that is not a plain filesystem path.

    `scheme://…` and scp-style `[user@]host:path` are forge addresses even when remote_id cannot
    parse them (one path segment, a query string). A drive letter is not a host, and a bare
    relative or absolute path has no host part at all.
    """
    if "://" in value:
        return True
    if re.match(r"^[A-Za-z]:[\\/]", value):
        return False
    if re.match(r"^(?:[^@/]+@)?\[[^\]]+\]:", value):
        # 方括号里的 IPv6 主机：git@[2001:db8::1]:owner/repo。
        return True
    # 主机名里允许下划线：不少内网 forge 用 `internal_forge` 这种别名。
    # 主机名不限 ASCII：非 ASCII 的 host:path 同样是 forge 地址，认不出时要报错，不能落成本地路径。
    return bool(re.match(r"^(?:[^@/\s]+@)?[^/:\s]+:", value))


def state_directory():
    value = os.environ.get("JSTACK_STATE_DIR")
    if not value:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        value = base / "jstack/sessions"
    return Path(value).expanduser()


def load_run(path, run_id):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict) and row.get("run_id") == run_id:
            return row
    return None


def same_repository(row, directory):
    value = row.get("repo")
    if not isinstance(value, str) or not value or value == "-":
        return False
    candidate = Path(value).expanduser()
    if candidate.is_absolute() and candidate.resolve() == repo_root(directory):
        return True
    current = remote_id(directory)
    return bool(current and current.casefold() == value.casefold())


def tracker_config(root):
    path = root / ".jstack/config.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError(".jstack/config.json 必须是 JSON 对象")
    tracker = value.get("tracker") or {}
    if not isinstance(tracker, dict):
        raise ValueError("tracker 配置必须是 JSON 对象")
    return tracker


DEFAULT_LOCAL_DIRS = ("docs/agents/tickets", ".scratch/<slug>/issues")


def local_ticket(root, config, value):
    ticket = (root / value).resolve()
    if not ticket.is_relative_to(root):
        raise ValueError("本地 ticket 须位于仓库内")
    relative = ticket.relative_to(root)
    configured = config.get("local_dir")
    if configured:
        directory = (root / configured).resolve()
        if not directory.is_relative_to(root):
            raise ValueError("tracker.local_dir 必须位于仓库内")
        allowed = ticket.is_relative_to(directory)
    else:
        # 未配置时认两处：本仓原来的默认 docs/agents/tickets，以及上游 spec:to-tickets 写的
        # .scratch/<feature-slug>/issues/<NN>-<slug>.md。jstack 适配上游，不改上游。
        allowed = ticket.is_relative_to((root / "docs/agents/tickets").resolve()) or (
            relative.parts[:1] == (".scratch",)
            and len(relative.parts) >= 4
            and relative.parts[-2] == "issues"
        )
    if not allowed or ticket.suffix != ".md":
        raise ValueError(
            f"本地 ticket 须为 {' 或 '.join(DEFAULT_LOCAL_DIRS)} 下的 Markdown 路径"
            + ("（或 tracker.local_dir 下）" if configured else "")
        )
    if not ticket.is_file():
        raise ValueError(f"本地 ticket 不存在：{value}")
    return ticket


def neutralise_markers(text):
    return text.replace("<!-- jstack-", "&lt;!-- jstack-").replace(
        "<!-- /jstack-", "&lt;!-- /jstack-"
    )


def render(row):
    verification = [
        item.removeprefix("verify ")
        for item in row.get("evidence") or []
        if isinstance(item, str) and item.startswith("verify ")
    ]
    checks = "\n".join(f"- {item}" for item in verification) or "- 本次无验证记录"
    defaults = "\n".join(f"- {item}" for item in row.get("defaults") or []) or "- 无"
    excerpt = str(row.get("report") or "").strip("\n")
    if not excerpt:
        raise ValueError("运行记录里没有摘要")
    text = (
        f"## 运行摘要\n\n{excerpt}\n\n"
        f"## 验证\n\n{checks}\n\n"
        f"## 默认决定\n\n{defaults}"
    )
    return neutralise_markers(text)


def section_for(original, row, summary):
    starts, ends = list(START.finditer(original)), list(END.finditer(original))
    version = (
        str(row.get("ended_at") or row.get("started_at") or ""),
        str(row["run_id"]),
    )
    section = (
        f"<!-- jstack-report {version[0]} {version[1]} -->\n"
        f"{summary}\n<!-- /jstack-report -->"
    )
    if not starts and not ends:
        return original + ("\n\n" if original else "") + section + "\n"
    if len(starts) != 1 or len(ends) != 1 or starts[0].end() >= ends[0].start():
        raise ValueError("已有运行摘要的边界不完整")
    start, end = starts[0], ends[0]
    if (start.group(1), start.group(2)) >= version:
        return original
    suffix_offset = end.end() - int(end.group(0).endswith("\r"))
    return original[: start.start()] + section + original[suffix_offset:]


def replace_text(path, text, mode):
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=".jstack-report-",
        delete=False,
    ) as output:
        temporary = Path(output.name)
        try:
            os.fchmod(output.fileno(), mode)
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def gh(host, method, endpoint, body=None, paginate=False):
    command = ["gh", "api", "--hostname", host, "-X", method, endpoint]
    if paginate:
        command.extend(("--paginate", "--slurp"))
    if body is not None:
        command.extend(("--input", "-"))
    result = subprocess.run(
        command,
        input=json.dumps({"body": body}) if body is not None else "",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip()
        raise ValueError(
            f"GitHub {method} {endpoint} 失败（gh 退出码 {result.returncode}）"
            + (f"：{detail}" if detail else "")
        )
    return json.loads(result.stdout) if result.stdout.strip() else None


def issue_report(host, slug, number, row, summary):
    endpoint = f"repos/{slug}/issues/{number}/comments"
    marker = f"<!-- jstack-run {row['run_id']} -->"
    pages = gh(host, "GET", endpoint, paginate=True) or []
    if isinstance(pages, dict):
        pages = [pages]
    for page in pages:
        if not isinstance(page, list):
            continue
        for comment in page:
            body = comment.get("body") if isinstance(comment, dict) else None
            if isinstance(body, str) and body.startswith(marker + "\n"):
                return
    gh(host, "POST", endpoint, f"{marker}\n{summary}")


def pr_report(host, slug, number, row, summary):
    endpoint = f"repos/{slug}/pulls/{number}"
    current = gh(host, "GET", endpoint)
    body = current.get("body") if isinstance(current, dict) else ""
    updated = section_for(body or "", row, summary)
    if updated != (body or ""):
        gh(host, "PATCH", endpoint, updated)


def publish(state_dir, run_id, explicit=None, environ=None):
    path = state_dir.parent / "runs.jsonl"
    row = load_run(path, run_id)
    if not row or row.get("status") != "completed" or not row.get("report"):
        raise ValueError("没有可发布的已完成运行摘要")
    # 仓库以运行记录里的为准：从别的目录重试也发回任务仓。显式 --repo 指向别处才拒绝；
    # 环境变量 JSTACK_REPO 只是调用环境的线索（harness 可能把它固定成当前目录），不拿它和记录比。
    recorded = row.get("repo")
    if isinstance(recorded, str) and recorded not in ("", "-") and Path(recorded).is_absolute():
        recorded_root = Path(recorded).resolve()
        # --repo 给任务仓的子目录也算同一个仓库：两边都按 git 根比。
        if explicit is not None and repo_root(Path(explicit)) != recorded_root:
            raise ValueError("运行摘要属于另一个仓库")
        directory = recorded_root
    else:
        directory = Path(explicit or environ or os.getcwd()).resolve()
    if not same_repository(row, directory):
        raise ValueError("运行摘要属于另一个仓库")

    ticket = row.get("ticket")
    tickets = [ticket] if row.get("ticket_explicit") and ticket not in (None, "", "-") else []
    prs = [item for item in row.get("prs") or [] if isinstance(item, str)]
    if not tickets and not prs:
        print("jstack: 运行摘要已留在本地")
        return

    root = repo_root(directory)
    config = tracker_config(root)
    origin_url = git(root, "config", "--get", "remote.origin.url")
    remote = remote_id(root)
    host = slug = None
    if remote:
        host, slug = remote.split("/", 1)
    tracker_type = config.get("type")
    if not tracker_type:
        # 主机名来自 origin，不比字面量：GitHub Enterprise 也是 GitHub。认不出的远端显式报错，不静默落成本地。
        if remote is not None and host == "github.com":
            tracker_type = "github"
        elif remote is not None:
            raise ValueError(
                f"远端 {host} 没有对应的 tracker：在 .jstack/config.json 的 tracker.type 里指定 github 或 local"
            )
        elif origin_url:
            if looks_like_remote(origin_url):
                # 带 scheme 或 host:path 的是 forge 地址，只是形状认不出（例如只有一段路径、带查询串）；
                # 不能当成没有 tracker 而静默落成本地 ticket。
                raise ValueError(
                    f"认不出远端地址 {origin_url}：在 .jstack/config.json 的 tracker.type 里指定 github 或 local"
                )
            # origin 是本地路径这类没有 forge 的地址：没有可发布的 tracker，只能写本地 ticket。
            tracker_type = "local"
        elif git(root, "remote").split():
            names = ", ".join(git(root, "remote").split())
            raise ValueError(
                f"认不出远端：没有 origin（现有远端：{names}）。"
                "在 .jstack/config.json 的 tracker.type 里指定 github 或 local"
            )
        else:
            tracker_type = "local"
    local_files, issue_numbers, pull_requests = [], [], []

    if tracker_type == "local":
        local_files = [local_ticket(root, config, value) for value in tickets]
    elif tracker_type == "github":
        if not remote:
            raise ValueError("tracker.type=github 需要 GitHub remote")
        for value in tickets:
            if not re.fullmatch(r"#[1-9][0-9]*", value):
                raise ValueError("GitHub issue 须使用本仓库的 #编号")
            issue_numbers.append(value[1:])
    elif tracker_type == "gitlab":
        raise ValueError("tracker.type=gitlab 暂不支持：glab 适配未实现，请先用 local")
    else:
        raise ValueError(f"不支持的 tracker 类型：{tracker_type}")

    if prs and not remote:
        raise ValueError("报告只发往当前仓库的 GitHub PR")
    if remote:
        for url in prs:
            parsed = urlsplit(url)
            parts = parsed.path.strip("/").split("/")
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.hostname.casefold() != host.casefold()
                or len(parts) != 4
                or parts[2] != "pull"
                or not parts[3].isdigit()
                or f"{parts[0]}/{parts[1]}".casefold() != slug.casefold()
            ):
                raise ValueError("报告只发往当前仓库的 GitHub PR")
            pull_requests.append(parts[3])

    summary = render(row)
    with locked(path.with_name("report.lock")):
        for ticket_path in dict.fromkeys(local_files):
            current = ticket_path.read_text(encoding="utf-8")
            updated = section_for(current, row, summary)
            if updated != current:
                replace_text(ticket_path, updated, stat.S_IMODE(ticket_path.stat().st_mode))
        if remote:
            for number in dict.fromkeys(issue_numbers):
                issue_report(host, slug, number, row, summary)
            for number in dict.fromkeys(pull_requests):
                pr_report(host, slug, number, row, summary)
    print("jstack: 运行摘要已写入 tracker")


def main():
    if os.environ.get("JSTACK_SUBAGENT_ID"):
        sys.exit("jstack: 子代理不能发布运行摘要")
    parser = argparse.ArgumentParser(prog="./jstack report")
    parser.add_argument("run_id")
    parser.add_argument("--repo", help="任务仓库目录；默认用运行记录里的 repo")
    args = parser.parse_args()
    try:
        publish(state_directory(), args.run_id, explicit=args.repo, environ=os.environ.get("JSTACK_REPO"))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"jstack: 发布运行摘要失败：{error}")


if __name__ == "__main__":
    main()
