import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


REPOSITORY = "jionpz/jstack"
API = f"https://api.github.com/repos/{REPOSITORY}"
VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
SHA = re.compile(r"[0-9a-f]{40}")
CACHE_TTL = 24 * 60 * 60


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, timeout=5, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    )


def json_object(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"{path.name} 必须是对象")
    return document


def installed_commit(repo):
    document = json_object(repo / ".jstack/lock.json")
    identity = document.get("jstack")
    candidate = identity.get("commit") if isinstance(identity, dict) else None
    if not isinstance(candidate, str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", candidate):
        raise ValueError("lock 没有可识别的 JStack 来源提交")
    return candidate.lower()


def official_json(path):
    from urllib.error import HTTPError
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class RejectRedirects(HTTPRedirectHandler):
        def redirect_request(self, request, response, code, message, headers, url):
            return None

    request = Request(f"{API}/{path}", headers={"Accept": "application/vnd.github+json"})
    try:
        with build_opener(RejectRedirects()).open(request, timeout=4) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code not in (403, 429):
            raise
    try:
        response = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "--include", f"repos/{REPOSITORY}/{path}"],
            capture_output=True, text=True, timeout=8,
        )
    except FileNotFoundError as error:
        raise ValueError("GitHub 匿名请求受限，可登录 gh 后重试") from error
    headers, _, body = response.stdout.partition("\n\n")
    if headers.startswith(("HTTP/2.0 404 ", "HTTP/1.1 404 ")):
        raise HTTPError(request.full_url, 404, "Not Found", {}, None)
    if response.returncode:
        raise ValueError("GitHub 匿名请求受限，gh 查询也失败")
    return json.loads(body)


def stable_release():
    from urllib.error import HTTPError

    try:
        release = official_json("releases/latest")
    except HTTPError as error:
        if error.code == 404:
            raise ValueError("官方仓库还没有可用的稳定 Release") from error
        raise
    tag = release.get("tag_name")
    if release.get("draft") or release.get("prerelease") or not isinstance(tag, str) or not VERSION.fullmatch(tag):
        raise ValueError("官方 Release 没有有效的稳定版 tag")
    entry = official_json(f"git/ref/tags/{tag}").get("object", {})
    for _ in range(4):
        sha = entry.get("sha")
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            break
        if entry.get("type") == "commit":
            return {"tag": tag, "commit": sha, "url": f"https://github.com/{REPOSITORY}/releases/tag/{tag}"}
        if entry.get("type") != "tag":
            break
        entry = official_json(f"git/tags/{sha}").get("object", {})
    raise ValueError("无法把官方 tag 解析为提交")


def compare(source, installed, release):
    target = release["commit"]
    if installed == target:
        return "current"
    resolved = git(source, "rev-parse", f"--disambiguate={installed}")
    objects = resolved.stdout.splitlines()
    if len(objects) != 1 or git(source, "cat-file", "-t", objects[0]).stdout.strip() != "commit":
        raise ValueError("本地 JStack 历史无法唯一识别安装提交")
    current = objects[0]
    if current == target:
        return "current"
    if git(source, "cat-file", "-t", target).stdout.strip() != "commit":
        raise ValueError("本地 JStack checkout 缺少发布提交，请先更新安装源")
    forward = git(source, "merge-base", "--is-ancestor", current, target)
    if forward.returncode == 0:
        return "available"
    reverse = git(source, "merge-base", "--is-ancestor", target, current)
    if reverse.returncode == 0:
        return "ahead"
    if forward.returncode == reverse.returncode == 1 and git(source, "rev-parse", "--is-shallow-repository").stdout.strip() == "false":
        return "diverged"
    raise ValueError("本地 JStack 历史不足以确认版本关系")


def cache_path(repo):
    key = hashlib.sha256(os.fsencode(repo)).hexdigest()
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "jstack" / "updates" / f"{key}.json"


def save_result(repo, result):
    path = cache_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            json.dump(result, stream, ensure_ascii=False)
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def check(source, repo, json_output):
    result = {"status": "unknown", "installed": None, "release": None, "checked_at": int(time.time())}
    try:
        result["installed"] = installed_commit(repo)
        result["release"] = stable_release()
        result["status"] = compare(source, result["installed"], result["release"])
    except FileNotFoundError:
        result["reason"] = "找不到项目 lock 或 Git 命令"
    except (OSError, subprocess.TimeoutExpired):
        result["reason"] = "无法获取官方稳定发布或读取本地 Git 历史"
    except (AttributeError, TypeError, ValueError) as error:
        result["reason"] = str(error)
    try:
        save_result(repo, result)
    except OSError:
        print("jstack: 无法保存本机升级检查结果", file=sys.stderr)

    if json_output:
        print(json.dumps(result, ensure_ascii=False))
    elif result["status"] == "unknown":
        print(f"无法确认 JStack 是否可升级：{result['reason']}")
    else:
        labels = {"available": "有稳定版可用", "current": "已是当前稳定版", "ahead": "安装提交领先于稳定版", "diverged": "安装提交与稳定版分叉"}
        release = result["release"]
        print(f"{labels[result['status']]}：已安装 {result['installed'][:12]}，稳定版 {release['tag']}。")
        if result["status"] == "available":
            print(f"发布说明：{release['url']}")
            print(f"从 {release['tag']} 的 checkout 运行 ./jstack refresh --dry-run --repo <项目路径>。")


def notice(repo, session_file):
    try:
        path = cache_path(repo)
        result = json_object(path)
        if result.get("status") != "available" or not 0 <= time.time() - result["checked_at"] < CACHE_TTL:
            return
        release = result["release"]
        tag = release["tag"]
        installed = installed_commit(repo)
        if not isinstance(tag, str) or not VERSION.fullmatch(tag) or installed != result["installed"]:
            return
        session_file.parent.mkdir(parents=True, exist_ok=True)
        marker = session_file.with_name(f"{session_file.name}.update-{path.stem}-{tag}")
        with marker.open("x"):
            pass
    except (OSError, TypeError, KeyError, ValueError):
        return
    print(f"jstack: 项目可升级到 {tag}。请在回复中简短提示用户，由项目维护者决定是否从该 tag 运行 refresh。")
    print(f"发布说明：https://github.com/{REPOSITORY}/releases/tag/{tag}")


def main():
    parser = argparse.ArgumentParser(prog="jstack updates")
    commands = parser.add_subparsers(dest="action", required=True)
    checker = commands.add_parser("check", prog="jstack updates")
    checker.add_argument("--repo", type=Path)
    checker.add_argument("--json", action="store_true")
    reader = commands.add_parser("notice")
    reader.add_argument("repo", type=Path)
    reader.add_argument("session_file", type=Path)
    args = parser.parse_args()
    if args.action == "notice":
        notice(args.repo.resolve(), args.session_file)
        return
    repo = args.repo
    if repo is None:
        repo = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").stdout.strip() or Path.cwd())
    check(Path(__file__).resolve().parents[3], repo.resolve(), args.json)


if __name__ == "__main__":
    main()
