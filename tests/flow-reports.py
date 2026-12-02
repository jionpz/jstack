"""Integration contract for publishing archived flow reports."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT / "plugins/flow/skills/route/stage.sh"
CLI = ROOT / "jstack"
REPORT = (
    "## 目标\n整理运行报告。\n\n"
    "## 状态\nPR-ready。\n\n"
    "## 改动\n归档并发布报告。\n\n"
    "## 需要你处理\n无。\n"
)
PR_URL = "https://github.com/example/repo/pull/7"


FAKE_GH = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
import sys

args = sys.argv[1:]
method = "GET"
if "-X" in args:
    method = args[args.index("-X") + 1]
host = args[args.index("--hostname") + 1] if "--hostname" in args else ""
endpoint = ""
skip_value = False
for item in args[1:]:
    if skip_value:
        skip_value = False
        continue
    if item in {"--hostname", "-X", "--method", "--input"}:
        skip_value = True
    elif not item.startswith("-"):
        endpoint = item
        break
request_body = sys.stdin.read() if "--input" in args else ""
log = Path(os.environ["GH_FIXTURE_LOG"])
requests = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

archived = False
run_id = os.environ.get("GH_FIXTURE_RUN_ID", "")
if run_id:
    result = subprocess.run(
        [os.environ["GH_FIXTURE_CLI"], "runs", "--json"],
        cwd=os.environ["GH_FIXTURE_REPO"],
        env=os.environ.copy(),
        text=True,
        capture_output=True,
    )
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            row = json.loads(line)
            if row.get("run_id") == run_id and isinstance(row.get("report"), str):
                archived = True
                break

failure = os.environ.get("GH_FIXTURE_FAIL_MATCH", "")
failed = bool(
    failure
    and failure in endpoint
    and method == os.environ.get("GH_FIXTURE_FAIL_METHOD", "POST")
)
entry = {
    "method": method,
    "host": host,
    "endpoint": endpoint,
    "argv": args,
    "input": request_body,
    "archived_before_publish": archived,
    "failed": failed,
}
with log.open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(entry, ensure_ascii=False) + "\n")

if failed:
    print("fixture GitHub failure", file=sys.stderr)
    raise SystemExit(1)

if endpoint == "/user" and method == "GET":
    response = {"login": "fixture"}
elif endpoint.endswith("repos/example/repo/issues/60/comments") and method == "GET":
    response = [
        {"body": json.loads(item["input"]).get("body", "")}
        for item in requests
        if item["method"] == "POST" and item["endpoint"].endswith("repos/example/repo/issues/60/comments")
    ]
elif endpoint.endswith("repos/example/repo/pulls/7") and method == "GET":
    patches = [
        item for item in requests
        if item["method"] == "PATCH" and item["endpoint"].endswith("repos/example/repo/pulls/7")
    ]
    response = {
        "title": "Fixture pull request",
        "body": json.loads(patches[-1]["input"]).get("body", "")
        if patches else "Existing PR description.\n",
    }
elif endpoint.endswith("repos/example/repo/pulls/7") and method == "PATCH":
    response = json.loads(request_body)
elif endpoint.endswith("repos/example/repo/issues/60/comments") and method == "POST":
    response = {"id": 600, "body": json.loads(request_body).get("body", "")}
else:
    response = []

if "--slurp" in args:
    response = [response]
print(json.dumps(response, ensure_ascii=False))
'''


class FlowReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.state_home = self.base / "state-home"
        self.state_dir = self.state_home / "jstack" / "sessions"
        self.bin_dir = self.base / "bin"
        self.home.mkdir()
        self.state_dir.mkdir(parents=True)
        self.bin_dir.mkdir()
        self.gh_log = self.base / "gh-requests.jsonl"
        fake_gh = self.bin_dir / "gh"
        fake_gh.write_text(FAKE_GH, encoding="utf-8")
        fake_gh.chmod(0o755)
        self.repo = self.make_repo("target", github=True)
        self.env = os.environ.copy()
        self.env.update(
            {
                "HOME": str(self.home),
                "XDG_STATE_HOME": str(self.state_home),
                "JSTACK_STATE_DIR": str(self.state_dir),
                "PATH": f"{self.bin_dir}{os.pathsep}{self.env.get('PATH', '')}",
                "GH_FIXTURE_LOG": str(self.gh_log),
                "GH_FIXTURE_CLI": str(CLI),
                "GH_FIXTURE_REPO": str(self.repo),
            }
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_repo(self, name: str, *, github: bool) -> Path:
        repo = self.base / name
        repo.mkdir()
        (repo / ".jstack").mkdir()
        (repo / "docs/agents/tickets").mkdir(parents=True)
        config = (
            {"tracker": {"type": "github"}}
            if github
            else {
                "tracker": {
                    "type": "local",
                    "local_dir": "docs/agents/tickets",
                }
            }
        )
        (repo / ".jstack/config.json").write_text(json.dumps(config), encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Fixture"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.email", "fixture@example.invalid"],
            check=True,
        )
        if github:
            owner_repo = "other" if name == "other" else "repo"
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "remote",
                    "add",
                    "origin",
                    f"https://github.com/example/{owner_repo}.git",
                ],
                check=True,
            )
        (repo / "README.md").write_text("fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "fixture"], check=True)
        wrapper = repo / "jstack"
        wrapper.write_text(
            "#!/usr/bin/env bash\n"
            f'exec "{CLI}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        return repo

    def command(
        self,
        argv: list[str],
        *,
        repo: Path | None = None,
        extra_env: dict[str, str] | None = None,
        input_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = self.env.copy()
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            argv,
            cwd=repo or self.repo,
            env=env,
            input=input_text,
            text=True,
            capture_output=True,
            check=False,
        )

    def stage(
        self,
        session: str,
        *args: str,
        repo: Path | None = None,
        extra_env: dict[str, str] | None = None,
        input_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {"JSTACK_SESSION_ID": session}
        if extra_env:
            env.update(extra_env)
        return self.command(
            ["/bin/bash", str(STAGE), *args],
            repo=repo,
            extra_env=env,
            input_text=input_text,
        )

    def cli(
        self,
        *args: str,
        repo: Path | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return self.command(["./jstack", *args], repo=repo, extra_env=extra_env)

    def start_run(
        self,
        session: str,
        *,
        ticket: str | None = None,
        with_pr: bool = False,
        repo: Path | None = None,
        pr_url: str = PR_URL,
    ) -> str:
        target = repo or self.repo
        path = "execute,verify,land" if with_pr else "execute,verify"
        args = ["start", "--size", "M"]
        if ticket:
            args.extend(("--ticket", ticket))
        args.append(path)
        result = self.stage(session, *args, repo=target)
        self.assertEqual(result.returncode, 0, result.stderr)
        for args in (
            ("default", "choose stable scope -> requested"),
            ("enter", "verify"),
            ("evidence", "./check -> passed"),
        ):
            result = self.stage(session, *args, repo=target)
            self.assertEqual(result.returncode, 0, result.stderr)
        if with_pr:
            head = subprocess.check_output(
                ["git", "-C", str(target), "rev-parse", "HEAD"], text=True
            ).strip()
            # 本地裸仓冒充 PR 的 head ref，避免测试联网；insteadOf 把 fixture 的 https remote 指到它。
            bare = target.parent / f"{target.name}.remote.git"
            if not bare.exists():
                subprocess.run(
                    ["git", "clone", "-q", "--bare", str(target), str(bare)],
                    check=True,
                )
            subprocess.run(
                ["git", "-C", str(bare), "update-ref", "refs/pull/7/head", head],
                check=True,
            )
            remote_url = subprocess.check_output(
                ["git", "-C", str(target), "remote", "get-url", "origin"],
                text=True,
            ).strip()
            subprocess.run(
                [
                    "git", "-C", str(target), "config",
                    f"url.file://{bare}.insteadOf", remote_url,
                ],
                check=True,
            )
            for args in (
                ("enter", "land"),
                ("land", "commit", head),
                ("land", "pr", pr_url),
            ):
                result = self.stage(session, *args, repo=target)
                self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.run_rows(repo=target)
        matching = [
            row
            for row in rows
            if row["status"] == "unfinished"
            and (ticket is None or row.get("ticket") == ticket)
        ]
        self.assertEqual(len(matching), 1, rows)
        return str(matching[0]["run_id"])

    def run_rows(self, repo: Path | None = None) -> list[dict[str, object]]:
        result = self.cli("runs", "--json", "--repo", str(repo or self.repo))
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def request_rows(self) -> list[dict[str, object]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text(encoding="utf-8").splitlines()]

    def publish(
        self,
        session: str,
        run_id: str,
        *,
        report: str = REPORT,
        repo: Path | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {"GH_FIXTURE_RUN_ID": run_id}
        if extra_env:
            env.update(extra_env)
        return self.stage(
            session,
            "end",
            "--report-file",
            "-",
            repo=repo,
            extra_env=env,
            input_text=report,
        )

    def row(self, run_id: str, repo: Path | None = None) -> dict[str, object]:
        return next(item for item in self.run_rows(repo=repo) if item["run_id"] == run_id)

    def test_end_archives_then_publishes_ticket_and_pr(self) -> None:
        session = "report-normal"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        result = self.publish(session, run_id)
        self.assertEqual(result.returncode, 0, result.stderr)

        row = self.row(run_id)
        self.assertEqual(row["report"], REPORT)
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["prs"], [PR_URL])
        requests = self.request_rows()
        self.assertTrue(requests)
        self.assertTrue(all(item["archived_before_publish"] for item in requests))
        post = next(
            item
            for item in requests
            if item["method"] == "POST"
            and item["endpoint"].endswith("repos/example/repo/issues/60/comments")
        )
        issue_body = json.loads(post["input"])["body"]
        for text in ("## 运行摘要", "## 验证", "## 默认决定", run_id):
            self.assertIn(text, issue_body)
        patch = next(
            item
            for item in requests
            if item["method"] == "PATCH"
            and item["endpoint"].endswith("repos/example/repo/pulls/7")
        )
        body = json.loads(patch["input"])["body"]
        for text in (
            "Existing PR description.",
            "## 目标",
            "## 状态",
            "## 改动",
            "## 需要你处理",
            "## 验证",
            "## 默认决定",
            "./check -> passed",
            "choose stable scope -> requested",
        ):
            self.assertIn(text, body)
        self.assertFalse(any(item["endpoint"].endswith("/user") for item in requests))

    def test_same_run_retry_does_not_duplicate_report(self) -> None:
        session = "report-retry"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        first = self.publish(session, run_id)
        self.assertEqual(first.returncode, 0, first.stderr)
        retry = self.cli("report", run_id, extra_env={"GH_FIXTURE_RUN_ID": run_id})
        self.assertEqual(retry.returncode, 0, retry.stderr)

        requests = self.request_rows()
        posts = [
            item
            for item in requests
            if item["method"] == "POST"
            and item["endpoint"].endswith("repos/example/repo/issues/60/comments")
        ]
        self.assertEqual(len(posts), 1)
        patches = [
            item
            for item in requests
            if item["method"] == "PATCH"
            and item["endpoint"].endswith("repos/example/repo/pulls/7")
        ]
        body = json.loads(patches[-1]["input"])["body"]
        self.assertEqual(body.count("## 验证"), 1)
        self.assertEqual(body.count("## 默认决定"), 1)

    def test_publish_failure_keeps_archived_report_for_retry(self) -> None:
        session = "report-failure"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        failed = self.publish(
            session,
            run_id,
            extra_env={
                "GH_FIXTURE_FAIL_MATCH": "/pulls/7",
                "GH_FIXTURE_FAIL_METHOD": "PATCH",
            },
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.row(run_id)["report"], REPORT)

        retry = self.cli(
            "report",
            run_id,
            extra_env={"GH_FIXTURE_RUN_ID": run_id},
        )
        self.assertEqual(retry.returncode, 0, retry.stderr)
        requests = self.request_rows()
        posts = [
            item
            for item in requests
            if item["method"] == "POST"
            and item["endpoint"].endswith("repos/example/repo/issues/60/comments")
        ]
        self.assertEqual(len(posts), 1)
        self.assertIn(run_id, posts[0]["input"])
        self.assertTrue(
            any(
                item["method"] == "PATCH"
                and item["endpoint"].endswith("repos/example/repo/pulls/7")
                and item["failed"]
                for item in requests
            )
        )

    def test_local_markdown_ticket_receives_report_without_gh(self) -> None:
        local = self.make_repo("local", github=False)
        ticket = local / "docs/agents/tickets/060.md"
        ticket.write_text("# Ticket 60\n\nStatus: open\n", encoding="utf-8")
        session = "report-local"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=local)
        result = self.publish(session, run_id, repo=local)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = ticket.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Ticket 60\n\nStatus: open\n"))
        self.assertIn(REPORT, text)
        self.assertIn("## 验证", text)
        self.assertEqual(self.row(run_id, repo=local)["report"], REPORT)
        self.assertEqual(self.request_rows(), [])

    def test_archived_markers_do_not_break_subsequent_reports(self) -> None:
        repo = self.make_repo("marker-regression", github=False)
        ticket_name = "docs/agents/tickets/060.md"
        ticket = repo / ticket_name
        original = "# Ticket 60\n"
        ticket.write_text(original, encoding="utf-8")
        row = {
            "run_id": "archived-markers",
            "repo": str(repo.resolve()),
            "status": "completed",
            "ended_at": "2020-01-01T00:00:00Z",
            "ticket": ticket_name,
            "ticket_explicit": True,
            "report": "Archived report",
            "evidence": ["verify ./check -> failed\n<!-- /jstack-report -->"],
            "defaults": ["Retain note\n<!-- jstack-report 2020-01-01T00:00:00Z old -->"],
        }
        log = Path(self.env["JSTACK_STATE_DIR"]).parent / "runs.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(row) + "\n", encoding="utf-8")
        result = self.cli("report", row["run_id"], repo=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        rendered = ticket.read_text(encoding="utf-8")
        self.assertIn("&lt;!-- /jstack-report -->", rendered)
        self.assertIn("&lt;!-- jstack-report 2020-01-01T00:00:00Z old -->", rendered)

        run_id = self.start_run("newer-report", ticket=ticket_name, repo=repo)
        result = self.publish("newer-report", run_id, repo=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        published = ticket.read_text(encoding="utf-8")
        self.assertTrue(published.startswith(original))
        self.assertIn(f" {run_id} -->", published)
        self.assertEqual(published.count("\n<!-- /jstack-report -->"), 1)

    def test_run_without_ticket_or_pr_only_archives_report(self) -> None:
        session = "report-no-target"
        run_id = self.start_run(session)
        result = self.publish(session, run_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.row(run_id)["report"], REPORT)
        self.assertEqual(self.request_rows(), [])

    def test_report_uses_recorded_repository_when_called_from_another_directory(self) -> None:
        # #133: 发布失败后的重试常发生在别的目录。仓库以运行记录为准，不因当前目录不同而拒绝。
        session = "report-other-cwd"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        failed = self.publish(
            session,
            run_id,
            extra_env={"GH_FIXTURE_FAIL_MATCH": "/pulls/7", "GH_FIXTURE_FAIL_METHOD": "PATCH"},
        )
        self.assertNotEqual(failed.returncode, 0)
        before = len(self.request_rows())
        other = self.make_repo("other", github=True)
        retry = self.cli(
            "report",
            run_id,
            repo=other,
            extra_env={"GH_FIXTURE_RUN_ID": run_id, "JSTACK_REPO": ""},
        )
        self.assertEqual(retry.returncode, 0, retry.stderr)
        # 假 gh 把失败那次 PATCH 的正文也当成已写入，所以重试只读不写；读的仍是记录仓库的 host 和 slug。
        requests = self.request_rows()[before:]
        self.assertTrue(requests)
        self.assertEqual(
            sorted((row["method"], row["host"], row["endpoint"]) for row in requests),
            [
                ("GET", "github.com", "repos/example/repo/issues/60/comments"),
                ("GET", "github.com", "repos/example/repo/pulls/7"),
            ],
        )

    def test_report_rejects_explicit_repo_flag_that_differs_from_the_run(self) -> None:
        session = "report-wrong-repo"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        first = self.publish(session, run_id)
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.request_rows()
        other = self.make_repo("other", github=True)
        result = self.cli(
            "report",
            run_id,
            "--repo",
            str(other),
            repo=other,
            extra_env={"GH_FIXTURE_RUN_ID": run_id, "JSTACK_REPO": ""},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("另一个仓库", result.stderr)
        self.assertEqual(self.request_rows(), before)

    def test_report_ignores_repository_environment_variable_when_run_recorded_one(self) -> None:
        # 环境变量 JSTACK_REPO 只是调用环境的线索（harness 可能把它固定导出成当前目录）：
        # 运行记录里有仓库时以记录为准，不因它指向别处而拒绝。
        session = "report-env-repo"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        first = self.publish(session, run_id)
        self.assertEqual(first.returncode, 0, first.stderr)
        before = len(self.request_rows())
        other = self.make_repo("other", github=True)
        result = self.cli(
            "report",
            run_id,
            repo=other,
            extra_env={"GH_FIXTURE_RUN_ID": run_id, "JSTACK_REPO": str(other)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        requests = self.request_rows()[before:]
        self.assertTrue(requests)
        self.assertTrue(all(row["host"] == "github.com" for row in requests))
        self.assertTrue(
            all(row["endpoint"].startswith("repos/example/repo/") for row in requests)
        )

    def test_github_enterprise_remote_publishes_through_its_own_host(self) -> None:
        # #134: 是不是 GitHub 看 remote 主机名是否配置为 github，不比 "github.com/" 字面量。
        enterprise = self.make_repo("enterprise", github=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(enterprise),
                "remote",
                "set-url",
                "origin",
                "https://ghe.example.test/example/repo.git",
            ],
            check=True,
        )
        session = "report-ghe"
        run_id = self.start_run(
            session,
            ticket="#60",
            with_pr=True,
            repo=enterprise,
            pr_url="https://ghe.example.test/example/repo/pull/7",
        )
        result = self.publish(session, run_id, repo=enterprise)
        self.assertEqual(result.returncode, 0, result.stderr)
        requests = self.request_rows()
        self.assertTrue(all(row["host"] == "ghe.example.test" for row in requests))
        self.assertEqual(
            sorted((row["method"], row["endpoint"]) for row in requests if row["method"] != "GET"),
            [
                ("PATCH", "repos/example/repo/pulls/7"),
                ("POST", "repos/example/repo/issues/60/comments"),
            ],
        )

    def test_remote_url_with_trailing_slash_is_the_same_repository(self) -> None:
        # https://host/owner/repo/ 与 host:owner/repo.git 是同一个仓库，尾斜杠不能让它变成“认不出的远端”。
        repo = self.make_repo("trailing-slash", github=True)
        subprocess.run(
            [
                "git", "-C", str(repo), "remote", "set-url", "origin",
                "https://ghe.example.test/example/repo/",
            ],
            check=True,
        )
        session = "report-trailing-slash"
        run_id = self.start_run(session, ticket="#60", repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        writes = [row for row in self.request_rows() if row["method"] != "GET"]
        self.assertEqual(
            [(row["method"], row["endpoint"], row["host"]) for row in writes],
            [("POST", "repos/example/repo/issues/60/comments", "ghe.example.test")],
        )
        # 未配 tracker.type 且主机不是 GitHub：要明确报错，不能因为尾斜杠静默写本地 ticket。
        other = self.make_repo("trailing-slash-untyped", github=True)
        subprocess.run(
            [
                "git", "-C", str(other), "remote", "set-url", "origin",
                "https://git.example.test/example/repo/",
            ],
            check=True,
        )
        (other / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        ticket = other / "docs/agents/tickets/060.md"
        original = "# Ticket 60\n\nStatus: open\n"
        ticket.write_text(original, encoding="utf-8")
        session = "report-trailing-slash-untyped"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=other)
        result = self.publish(session, run_id, repo=other)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("没有对应的 tracker", result.stderr)
        self.assertEqual(ticket.read_text(encoding="utf-8"), original)

    def test_report_accepts_a_subdirectory_of_the_recorded_repository(self) -> None:
        # --repo 给任务仓的子目录也算同一个仓库：两边都按 git 根比。
        session = "report-subdir-flag"
        run_id = self.start_run(session, ticket="#60", with_pr=True)
        first = self.publish(session, run_id)
        self.assertEqual(first.returncode, 0, first.stderr)
        result = self.cli(
            "report",
            run_id,
            "--repo",
            str(self.repo / "docs"),
            extra_env={"GH_FIXTURE_RUN_ID": run_id, "JSTACK_REPO": ""},
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_url_origin_with_an_unknown_shape_is_rejected(self) -> None:
        # 带 scheme 的 forge 地址即使形状认不出（只有一段路径），也不能当成“没有 tracker”而静默写本地 ticket。
        repo = self.make_repo("one-segment", github=True)
        subprocess.run(
            [
                "git", "-C", str(repo), "remote", "set-url", "origin",
                "https://forge.example.com/repo.git",
            ],
            check=True,
        )
        (repo / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        ticket = repo / "docs/agents/tickets/060.md"
        original = "# Ticket 60\n\nStatus: open\n"
        ticket.write_text(original, encoding="utf-8")
        session = "report-one-segment"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("认不出远端地址", result.stderr)
        self.assertEqual(ticket.read_text(encoding="utf-8"), original)

        # scp 形状的单段路径（git@host:repo.git）同样是认不出的 forge 地址，不能静默落成本地。
        scp = self.make_repo("one-segment-scp", github=True)
        subprocess.run(
            [
                "git", "-C", str(scp), "remote", "set-url", "origin",
                "git@forge.example.com:repo.git",
            ],
            check=True,
        )
        (scp / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        scp_ticket = scp / "docs/agents/tickets/060.md"
        scp_ticket.write_text(original, encoding="utf-8")
        session = "report-one-segment-scp"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=scp)
        result = self.publish(session, run_id, repo=scp)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("认不出远端地址", result.stderr)
        self.assertEqual(scp_ticket.read_text(encoding="utf-8"), original)

        # 内网别名的主机名带下划线（internal_forge）也算 forge 地址。
        alias = self.make_repo("one-segment-alias", github=True)
        subprocess.run(
            [
                "git", "-C", str(alias), "remote", "set-url", "origin",
                "git@internal_forge:owner/repo",
            ],
            check=True,
        )
        (alias / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        alias_ticket = alias / "docs/agents/tickets/060.md"
        alias_ticket.write_text(original, encoding="utf-8")
        session = "report-one-segment-alias"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=alias)
        result = self.publish(session, run_id, repo=alias)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("认不出远端地址", result.stderr)
        self.assertEqual(alias_ticket.read_text(encoding="utf-8"), original)

        # 主机名不是 ASCII（git@代码.example.com:owner/repo.git）同样不能当成本地路径。
        unicode = self.make_repo("one-segment-unicode", github=True)
        subprocess.run(
            [
                "git", "-C", str(unicode), "remote", "set-url", "origin",
                "git@代码.example.com:owner/repo.git",
            ],
            check=True,
        )
        (unicode / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        unicode_ticket = unicode / "docs/agents/tickets/060.md"
        unicode_ticket.write_text(original, encoding="utf-8")
        session = "report-one-segment-unicode"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=unicode)
        result = self.publish(session, run_id, repo=unicode)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("认不出远端地址", result.stderr)
        self.assertEqual(unicode_ticket.read_text(encoding="utf-8"), original)

    def test_pull_request_on_another_host_is_rejected_without_requests(self) -> None:
        enterprise = self.make_repo("cross-host", github=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(enterprise),
                "remote",
                "set-url",
                "origin",
                "https://ghe.example.test/example/repo.git",
            ],
            check=True,
        )
        session = "report-cross-host"
        run_id = self.start_run(session, with_pr=True, repo=enterprise)
        result = self.publish(session, run_id, repo=enterprise)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("报告只发往当前仓库", result.stderr)
        self.assertEqual(self.row(run_id, repo=enterprise)["report"], REPORT)
        retry = self.cli(
            "report",
            run_id,
            repo=enterprise,
            extra_env={"GH_FIXTURE_RUN_ID": run_id, "JSTACK_REPO": str(enterprise)},
        )
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn("报告只发往当前仓库", retry.stderr)
        self.assertEqual(self.request_rows(), [])

    def test_unrecognized_remote_needs_an_explicit_tracker_type(self) -> None:
        # #134: 认不出的远端不静默落成本地 ticket；tracker.type 指定 github 就按 GitHub 走。
        repo = self.make_repo("untracked-host", github=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "remote",
                "set-url",
                "origin",
                "https://git.example.test/example/repo.git",
            ],
            check=True,
        )
        (repo / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        session = "report-unknown-host"
        run_id = self.start_run(session, ticket="#60", repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("没有对应的 tracker", result.stderr)
        self.assertEqual(self.request_rows(), [])
        retry_env = {"GH_FIXTURE_RUN_ID": run_id, "JSTACK_REPO": str(repo)}
        (repo / ".jstack/config.json").write_text(
            json.dumps({"tracker": {"type": "gitlab"}}), encoding="utf-8"
        )
        retry = self.cli("report", run_id, repo=repo, extra_env=retry_env)
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn("暂不支持", retry.stderr)
        self.assertEqual(self.request_rows(), [])
        (repo / ".jstack/config.json").write_text(
            json.dumps({"tracker": {"type": "github"}}), encoding="utf-8"
        )
        retry = self.cli("report", run_id, repo=repo, extra_env=retry_env)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        writes = [row for row in self.request_rows() if row["method"] != "GET"]
        self.assertEqual(
            [(row["method"], row["endpoint"], row["host"]) for row in writes],
            [("POST", "repos/example/repo/issues/60/comments", "git.example.test")],
        )

    def test_remote_without_origin_is_rejected_instead_of_writing_local_ticket(self) -> None:
        # 只有名叫 upstream 的远端、又没配 tracker.type 时不能静默写本地 ticket。
        repo = self.make_repo("no-origin", github=True)
        subprocess.run(
            ["git", "-C", str(repo), "remote", "rename", "origin", "upstream"],
            check=True,
        )
        (repo / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        ticket = repo / "docs/agents/tickets/060.md"
        original = "# Ticket 60\n\nStatus: open\n"
        ticket.write_text(original, encoding="utf-8")
        session = "report-no-origin"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("认不出远端", result.stderr)
        self.assertIn("upstream", result.stderr)
        self.assertEqual(ticket.read_text(encoding="utf-8"), original)
        self.assertEqual(self.request_rows(), [])
        self.assertEqual(self.row(run_id, repo=repo)["report"], REPORT)

    def test_local_path_origin_publishes_to_local_ticket_without_tracker_type(self) -> None:
        # origin 是本地路径这类没有 forge 的地址时没有可用的 tracker，写本地 ticket，不需要显式配置。
        repo = self.make_repo("path-origin", github=False)
        (repo / ".jstack/config.json").write_text("{}\n", encoding="utf-8")
        bare = self.base / "path-origin.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(bare)], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "remote", "add", "origin", str(bare)],
            check=True,
        )
        ticket = repo / "docs/agents/tickets/060.md"
        ticket.write_text("# Ticket 60\n\nStatus: open\n", encoding="utf-8")
        session = "report-path-origin"
        run_id = self.start_run(session, ticket="docs/agents/tickets/060.md", repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(REPORT, ticket.read_text(encoding="utf-8"))
        self.assertEqual(self.request_rows(), [])

    def test_scratch_issue_ticket_receives_report_when_local_dir_is_unset(self) -> None:
        # #137.1: 未配 tracker.local_dir 时，上游 spec:to-tickets 写的 .scratch/<slug>/issues/ 也认；两处之外仍拒绝。
        repo = self.make_repo("scratch", github=False)
        (repo / ".jstack/config.json").write_text(
            json.dumps({"tracker": {"type": "local"}}), encoding="utf-8"
        )
        name = ".scratch/phase-ledger/issues/138-rewrite-ledger.md"
        ticket = repo / name
        ticket.parent.mkdir(parents=True)
        ticket.write_text("# 138 rewrite ledger\n\nStatus: open\n", encoding="utf-8")
        session = "report-scratch"
        run_id = self.start_run(session, ticket=name, repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = ticket.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 138 rewrite ledger\n\nStatus: open\n"))
        self.assertIn(REPORT, text)
        self.assertEqual(self.request_rows(), [])

        stray = repo / "notes/plan.md"
        stray.parent.mkdir()
        stray.write_text("not a ticket\n", encoding="utf-8")
        session = "report-stray"
        run_id = self.start_run(session, ticket="notes/plan.md", repo=repo)
        result = self.publish(session, run_id, repo=repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(stray.read_text(encoding="utf-8"), "not a ticket\n")


if __name__ == "__main__":
    unittest.main()
