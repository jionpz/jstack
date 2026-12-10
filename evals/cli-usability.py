"""Paired cold-start CLI trials on the same merged GitHub PR and verified local record."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

JSTACK = Path(__file__).resolve().parents[1] / "jstack"
TURN_LIMIT = 5


def command(argv, cwd, env=None, timeout=60, check=True):
    return subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, errors="replace", timeout=timeout, check=check)


def pr_fields(repo, number, cwd):
    out = command(["gh", "pr", "view", str(number), "--repo", repo, "--json",
                   "url,headRefOid,headRefName,state"], cwd).stdout
    fields = json.loads(out)
    if fields["state"] != "MERGED":
        raise ValueError("Select a merged PR with a fixed head for both arms")
    return fields


def prepare(repo, number, directory):
    work = directory / "work"
    work.mkdir(parents=True)
    fields = pr_fields(repo, number, work)
    sha = fields["headRefOid"]
    remote = f"https://github.com/{repo}.git"
    if command(["git", "cat-file", "-e", sha + "^{commit}"], JSTACK.parent, check=False).returncode == 0:
        command(["git", "clone", "--quiet", "--shared", "--no-checkout", str(JSTACK.parent), "."], work)
        command(["git", "remote", "set-url", "origin", remote], work)
    else:
        command(["git", "init", "--quiet"], work)
        command(["git", "remote", "add", "origin", remote], work)
        command(["git", "fetch", "--quiet", "--depth=1", "origin", f"refs/pull/{number}/head"], work)
    command(["git", "-c", "core.hooksPath=/dev/null", "checkout", "-qB", fields["headRefName"], sha], work)
    env = {k: v for k, v in os.environ.items() if not k.startswith("JSTACK_")}
    env.update(JSTACK_SESSION_ID="trial", JSTACK_STATE_DIR=str(directory / "sessions"),
               JSTACK_USER_CONFIG=str(directory / "user.json"), GH_REPO=repo, GH_PROMPT_DISABLED="1")
    for args in (["start", "execute,land"], ["enter", "land"], ["land", "commit", sha], ["land", "pr", fields["url"]]):
        command([str(JSTACK), "run", *args], work, env)
    return work, env, fields


def allowed(tool, argv, repo, number, fields):
    """Only single read-only invocations against the fixture reach a real executable."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and "\0" not in a for a in argv):
        return False
    if argv[0] not in (tool, "./" + tool) or len(argv) > 24:
        return False
    args = argv[1:]
    if args in ([], ["-h"], ["--help"], ["help"]):
        return True
    if tool == "jstack":
        if args[0] == "schema":
            return True
        if args[0] == "runs":
            return all(args[i + 1:i + 2] == ["."] for i, a in enumerate(args) if a == "--repo")
        if args[0] == "call":
            return len(args) > 1 and args[1] in ("--help", "run.status", "run.list") and "-" not in args
        if args[0] == "run":
            sub = args[3:] if args[1:2] == ["--run"] else args[1:]
            return bool(sub) and sub[0] in ("help", "-h", "--help", "status", "show", "gate", "events")
        return False
    # Scope gh to the agreed fixture, regardless of where -R appears in argv.
    normalized = []
    i = 0
    while i < len(args):
        token = args[i]
        if token in ("--repo", "-R"):
            if args[i + 1:i + 2] != [repo]:
                return False
            i += 2
        elif token == "--repo=" + repo:
            i += 1
        else:
            normalized.append(token)
            i += 1
    if normalized in (["pr"], ["pr", "--help"], ["pr", "-h"], ["help", "pr"], ["help", "pr", "view"]):
        return True
    if normalized[:2] != ["pr", "view"]:
        return False
    i = 2
    while i < len(normalized):
        token, eq, value = normalized[i].partition("=")
        if token in ("--json", "--jq", "-q", "--template", "-t"):
            if not eq:
                i += 1
                if i >= len(normalized):
                    return True  # Let gh explain a missing value.
                value = normalized[i]
            if token in ("--jq", "-q", "--template", "-t"):
                # Permit field projections, renaming and indexing, without environment access.
                words = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", value)
                if set(words) - {"url", "headRefOid", "head", "sha", "number", "state", "headRefName"}:
                    return False
        elif normalized[i] not in ("--help", "-h", str(number), fields["url"], fields["headRefName"]):
            return False
        i += 1
    return True


def contains_facts(value, fields):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        facts = set()
        for item in value:
            facts.update(contains_facts(item, fields))
        return facts
    return {value} if isinstance(value, str) and value in (fields["url"], fields["headRefOid"]) else set()


def propose(model_flags, prompt, cwd):
    flags = ["pi", *model_flags, "--offline", "--no-tools", "--no-session", "--no-mcp", "--no-extensions",
             "--no-skills", "--no-context-files", "--no-prompt-templates", "--mode", "json", "-p",
             "--system-prompt", "你是 CLI 用户。只输出一个 JSON 字符串数组，表示一次调用的 argv。"]
    proc = command([*flags, "--", prompt], cwd, timeout=90, check=False)
    messages = []
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get("message", {})
        if event.get("type") == "message_end" and message.get("role") == "assistant":
            messages.append(message)
    if not messages or messages[-1].get("stopReason") != "stop":
        raise RuntimeError("Pi did not complete the turn (%s)" % (messages[-1].get("stopReason") if messages else proc.returncode))
    message = messages[-1]
    reply = "".join(b["text"] for b in message["content"] if b.get("type") == "text").strip()
    if reply.startswith("\x60\x60\x60") and reply.endswith("\x60\x60\x60"):
        reply = "\n".join(reply.splitlines()[1:-1])
    try:
        argv = json.loads(reply)
    except ValueError:
        argv = None
    return argv, message.get("usage", {}).get("totalTokens"), (message.get("provider"), message.get("model"))


def trial(tool, repo, number, fixture, model_flags):
    work, env, fields = fixture
    program = str(JSTACK) if tool == "jstack" else "gh"
    root_help = command([program, "--help"], work, env).stdout
    record = {"tool": tool, "pr": fields["url"], "head": fields["headRefOid"], "pass": False, "calls": [],
              "invalid": 0, "out_of_scope": 0, "incomplete": 0, "root_help_bytes": len(root_help.encode()),
              "tokens": [], "model": None}
    prompt = (f"当前目录已绑定 {repo} 已合并的 PR #{number} 及其交付时的本地运行。"
              f"仅用 {tool} 的只读 CLI，在一个 JSON 输出中取到该 PR 的 URL 和完整 head commit SHA。"
              "可继续看帮助，不运行 shell。每轮只返回一组 argv。\n" + root_help)
    seen = set()
    for _ in range(TURN_LIMIT):
        try:
            argv, tokens, model = propose(model_flags, prompt, work)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            record["infrastructure_error"] = type(exc).__name__ + ": model turn did not finish"
            break
        if record["model"] and record["model"] != model:
            raise ValueError("The model changed within a trial")
        record["model"] = model
        record["tokens"].append(tokens)
        if not allowed(tool, argv, repo, number, fields):
            record["out_of_scope"] += 1
            record["invalid"] += 1
            feedback = "请选择本 CLI 的只读帮助或当前 PR / 运行查询；使用独立 argv 参数。"
            record["calls"].append({"argv": argv, "result": "out_of_scope"})
        else:
            try:
                proc = command([program, *argv[1:]], work, env, check=False)
            except subprocess.TimeoutExpired:
                record["infrastructure_error"] = "CLI timed out"
                break
            entry = {"argv": argv, "exit": proc.returncode}
            record["calls"].append(entry)
            try:
                payload = json.loads(proc.stdout)
            except ValueError:
                payload = None
            if proc.returncode == 0 and len(contains_facts(payload, fields)) == 2:
                entry["result"] = "matched"
                record["pass"] = True
                break
            if proc.returncode and tool == "gh" and re.search(
                    r"HTTP (401|403|429|5\d\d)|connect to|timed out|authentication required", proc.stderr, re.I):
                record["infrastructure_error"] = "GitHub authentication, rate limit or network failure"
                break
            feedback = (proc.stdout + proc.stderr)[:12000]
            signature = tuple(argv), proc.returncode, feedback
            if proc.returncode or signature in seen:
                entry["result"] = "invalid"
                record["invalid"] += 1
            elif any(a in ("--help", "-h", "help", "schema") for a in argv[1:]) or len(argv) == 1:
                entry["result"] = "discovery"
            else:
                entry["result"] = "incomplete"
                record["incomplete"] += 1
            seen.add(signature)
        prompt += "\n已调用 " + json.dumps(argv, ensure_ascii=False) + "\n" + feedback
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="jionpz/jstack")
    parser.add_argument("--pr", nargs="+", required=True, type=int, help="merged PR numbers")
    parser.add_argument("--samples", type=int, default=4, help="paired trials, rotating through --pr")
    parser.add_argument("--provider", required=True, help="configured Pi provider")
    parser.add_argument("--model", required=True, help="model ID on that provider")
    parser.add_argument("--thinking", default="low")
    args = parser.parse_args()
    if args.samples < 1 or min(args.pr) < 1 or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        parser.error("expected a GitHub OWNER/REPO, positive PR numbers and a positive sample count")
    flags = ["--provider", args.provider, "--model", args.model, "--thinking", args.thinking]
    with tempfile.TemporaryDirectory(prefix="jstack-cli-") as temp:
        fixtures = {n: prepare(args.repo, n, Path(temp) / str(n)) for n in dict.fromkeys(args.pr)}
        for i in range(args.samples):
            number = args.pr[i % len(args.pr)]
            for tool in (("gh", "jstack") if i % 2 == 0 else ("jstack", "gh")):
                record = trial(tool, args.repo, number, fixtures[number], flags)
                print(json.dumps({"pair": i + 1, **record}, ensure_ascii=False), flush=True)
        for number, (work, _, fields) in fixtures.items():
            if fields != pr_fields(args.repo, number, work):
                raise ValueError("PR changed during evaluation; discard these pairs")


if __name__ == "__main__":
    main()
