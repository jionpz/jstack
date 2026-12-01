from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import patch
from urllib.error import HTTPError


ROOT = Path(__file__).resolve().parents[1]
UPDATES = runpy.run_path(str(ROOT / "scripts/updates.py"))


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], stderr=subprocess.PIPE, text=True,
    ).strip()


def commit(repo, name):
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-m", name)
    return git(repo, "rev-parse", "HEAD")


class Response(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())


def exercise(workspace):
    source, project = workspace / "installer", workspace / "project with spaces"
    source.mkdir()
    project.mkdir()
    git(source, "init", "-q")
    git(project, "init", "-q")
    old = commit(source, "before release")
    stable = commit(source, "stable release")
    ahead = commit(source, "after release")
    git(source, "checkout", "--detach", old)
    diverged = commit(source, "other history")
    lock = project / ".jstack/lock.json"
    lock.parent.mkdir()

    def query(request, timeout):
        url = request.full_url
        assert timeout == 4
        endpoints = {
            "/releases/latest": {"tag_name": "v0.2.0", "draft": False, "prerelease": False},
            "/git/ref/tags/v0.2.0": {"object": {"type": "tag", "sha": "1" * 40}},
            "/git/tags/" + "1" * 40: {"object": {"type": "commit", "sha": stable}},
        }
        assert url.startswith(UPDATES["API"])
        return Response(endpoints[url[len(UPDATES["API"]):]])

    def project_lock(sha):
        lock.write_text(json.dumps({"version": 1, "jstack": {"version": "0.1.0", "commit": sha}}))

    def status():
        output = io.StringIO()
        with redirect_stdout(output):
            UPDATES["check"](source, project, True)
        return json.loads(output.getvalue())

    with patch("urllib.request.OpenerDirector.open", side_effect=query):
        for installed, expected in ((old[:7], "available"), (stable[:7], "current"), (ahead, "ahead"), (diverged, "diverged"), ("0" * 40, "unknown")):
            project_lock(installed)
            result = status()
            assert result["status"] == expected, result
            assert result["release"]["commit"] == stable, result
        project_lock(old)
        assert status()["status"] == "available"

    failure = HTTPError(UPDATES["API"] + "/releases/latest", 404, "Not Found", {}, None)
    with patch("urllib.request.OpenerDirector.open", side_effect=failure):
        result = status()
    assert result["status"] == "unknown" and "还没有" in result["reason"], result
    with patch("urllib.request.OpenerDirector.open", side_effect=TimeoutError):
        result = status()
    assert result["status"] == "unknown" and result["release"] is None, result
    throttled = HTTPError(UPDATES["API"] + "/releases/latest", 403, "rate limit exceeded", {}, None)
    response = subprocess.CompletedProcess([], 1, 'HTTP/2.0 404 Not Found\n\n{"message":"Not Found"}', "")
    with patch("urllib.request.OpenerDirector.open", side_effect=throttled), patch("subprocess.run", return_value=response) as gh:
        result = status()
    assert result["status"] == "unknown" and "还没有" in result["reason"], result
    assert gh.call_args.args[0] == ["gh", "api", "--hostname", "github.com", "--include", "repos/jionpz/jstack/releases/latest"]


def cli():
    calls = []
    with patch.object(sys, "argv", ["updates.py", "--repo", str(ROOT)]), patch.dict(
        UPDATES["main"].__globals__, {"check": lambda source, repo, json_output: calls.append((source, repo, json_output))}
    ):
        UPDATES["main"]()
    assert calls == [(ROOT, ROOT, False)], calls
    help_text = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/updates.py"), "--help"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "usage: jstack doctor --updates" in help_text, help_text


cli()
with tempfile.TemporaryDirectory() as directory:
    workspace = Path(directory).resolve()
    with patch.dict(os.environ, {"XDG_CACHE_HOME": str(workspace / "cache"), "JSTACK_STATE_DIR": str(workspace / "sessions")}):
        exercise(workspace)
print("升级检查：CLI、旧 lock、相同、领先、分叉、无记录、离线通过")
