"""Run and cache the repository's configured verification command."""

import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path


NO_COMMAND = 10
PENDING = "验证命令仍在运行。请运行 stage.sh verify 等待结果，完成前保留当前阶段记录。"
STOP_WAIT_SECONDS = 4
OUTPUT_TAIL_BYTES = 2048


def settings(repo):
    try:
        config = json.loads((repo / ".jstack/config.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    verify = config.get("verify") or {}
    command = verify.get("command")
    if command is None or command == "":
        return None
    if not isinstance(command, str) or not command.strip():
        raise ValueError("verify.command 必须是非空命令")
    timeout = verify.get("timeout_s")
    if timeout is None:
        timeout = 600
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("verify.timeout_s 必须是正数")
    if config.get("must_stop_enabled") is True and any(item.get("regex") for item in config.get("must_stop") or []):
        if os.environ.get("JSTACK_NO_JQ") or shutil.which("jq") is None:
            raise ValueError("验证命令需要 jq 才能检查仓库的 must-stop 模式")
    return command, timeout


def verification_request(repo, state):
    request = settings(repo)
    if request is None and (
        state.with_name(state.name + ".verify.json").is_file()
        or "verify_required yes" in state.read_text(encoding="utf-8").splitlines()
    ):
        raise ValueError("当前任务要求验证命令，请恢复 verify.command 后重新验证")
    return request


def snapshot(repo, command, timeout):
    def git(*args, check=True):
        return subprocess.run(
            ["git", "--no-optional-locks", *args], cwd=repo, check=check,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ).stdout

    commit = git("rev-parse", "--verify", "HEAD", check=False).strip().decode("ascii")
    status = git("status", "--porcelain=v1", "-z", "--untracked-files=all")
    digest = hashlib.sha256()

    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    add(json.dumps([str(repo), command, timeout, commit]).encode("utf-8"))
    add(status)
    add(git("ls-files", "--stage", "-z"))
    add(git("diff", "--binary", "--no-ext-diff", "--no-textconv"))
    # status 和 diff 都看不到 assume-unchanged / skip-worktree 标记掩盖的改动，再按工作树内容快照补一笔。
    add(os.fsencode(tree(repo)))
    for name in git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if not name:
            continue
        add(name)
        path = repo / os.fsdecode(name)
        mode = path.lstat().st_mode
        add(str(mode).encode("ascii"))
        if stat.S_ISLNK(mode):
            add(os.fsencode(os.readlink(path)))
        elif stat.S_ISREG(mode):
            content = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    content.update(block)
            add(content.digest())
        else:
            raise ValueError(f"无法核对未跟踪路径 {os.fsdecode(name)}")
    return digest.hexdigest(), commit or None, bool(status)


def tree(repo):
    """Content id of the working tree, uncommitted changes included.

    Rebuilds a temporary index from HEAD (file-level entries, no stat cache), marks the paths
    that sparse checkout leaves absent as skip-worktree so they are not mistaken for deletions,
    then runs `git add -A --sparse` against that copy and prints `git write-tree`. The result
    describes the working tree, not the index: staged-then-reverted content does not count, and
    committing the same content keeps the id. The user's index is never written.
    """
    def git(*args, env=None, stdin=None):
        return subprocess.run(
            ["git", "--no-optional-locks", *args], cwd=repo, env=env, check=True,
            input=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ).stdout

    index = os.fsdecode(git("rev-parse", "--git-path", "index")).strip()
    if index and not os.path.isabs(index):
        index = os.path.join(repo, index)
    has_index = bool(index) and Path(index).is_file()
    with tempfile.TemporaryDirectory(prefix="jstack-tree-") as scratch:
        target = Path(scratch) / "index"
        if has_index:
            shutil.copyfile(index, target)
        env = {**os.environ, "GIT_INDEX_FILE": str(target)}
        # -z 必须排在 --stdin 前面：update-index 读到 --stdin 时立刻按当时的设置读输入。

        def update(flag, paths):
            if paths:
                git("update-index", flag, "-z", "--stdin", env=env, stdin=b"\0".join(paths) + b"\0")

        # 原索引里哪些路径是稀疏检出没出来的：`ls-files -v` 两个标记同设时只显示小写，
        # 所以先清 assume-unchanged 再查一次，只剩下 skip-worktree 的条目才显示 S。
        entries = [entry for entry in git("ls-files", "-v", "-z", env=env).split(b"\0") if entry]
        assumed = [entry[2:] for entry in entries if entry[:1].isalpha() and entry[:1].islower()]
        update("--no-assume-unchanged", assumed)
        entries = [entry for entry in git("ls-files", "-v", "-z", env=env).split(b"\0") if entry]
        skipped = {entry[2:] for entry in entries if entry[:1] == b"S"}
        absent = sorted(path for path in skipped if not os.path.lexists(os.path.join(repo, os.fsdecode(path))))
        if has_index:
            head = subprocess.run(["git", "--no-optional-locks", "rev-parse", "--verify", "HEAD"],
                                  cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
            if head.returncode == 0:
                # HEAD 重建：条目是完整文件级记录（稀疏索引的目录项随之展开），也没有 stat 缓存，
                # 后面的 add 会按磁盘内容重新哈希；等长改写再恢复 mtime 也藏不住。
                git("read-tree", "HEAD", env=env)
                # 没检出的路径标回 skip-worktree，add 就不会把它记成删除；扩缩容稀疏检出都不改快照。
                update("--skip-worktree", absent)
        # --sparse：稀疏检出外观测不到的未跟踪文件也要能加进来，否则 add 直接报错、快照整条失败。
        git("add", "-A", "--sparse", env=env)
        return os.fsdecode(git("write-tree", env=env)).strip()


def run_command(repo, command, timeout):
    plugin = Path(__file__).resolve().parents[2]
    event = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                        "tool_input": {"command": command}})
    guard_result = subprocess.run(
        ["bash", str(plugin / "hooks/guard.sh")], input=event, text=True, stdout=subprocess.PIPE,
        cwd=repo, env={**os.environ, "JSTACK_REPO": str(repo), "CLAUDE_PLUGIN_ROOT": str(plugin)},
        check=True,
    )
    if guard_result.stdout.strip():
        raise ValueError("验证命令命中 must-stop，未执行")
    start = time.monotonic()
    timed_out = False
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            ["bash", "-c", command], cwd=repo, stdin=subprocess.DEVNULL, stdout=output,
            stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            status = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            status = 124
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - OUTPUT_TAIL_BYTES))
        tail = output.read(OUTPUT_TAIL_BYTES).decode("utf-8", errors="replace")
    return status, timed_out, round((time.monotonic() - start) * 1000), tail


def receipt_result(record):
    if record["workspace_changed"]:
        print("验证期间 Git 工作区变化，请在当前版本重新验证。")
        return 1
    if record["exit_code"] == 0:
        return 0
    detail = "超时" if record["timed_out"] else f"退出码 {record['exit_code']}"
    tail = re.sub(r"[\x00-\x1f\x7f]", " ", record["output_tail"]).strip()
    print(f"验证命令失败（{detail}）。{tail}")
    return 1


def verify(repo, state, mode):
    receipt = state.with_name(state.name + ".verify.json")
    lock = state.with_name(state.name + ".verify.lock")
    with lock.open("ab") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | (fcntl.LOCK_NB if mode == "worker" else 0))
        except BlockingIOError:
            print(PENDING)
            return 1

        if not state.is_file():
            raise ValueError("阶段记录已清除")
        request = verification_request(repo, state)
        if request is None:
            return NO_COMMAND
        key, commit, dirty = snapshot(repo, *request)
        if mode != "retry" and receipt.is_file():
            record = json.loads(receipt.read_text(encoding="utf-8"))
            if record.get("key") == key and not record.get("workspace_changed"):
                return receipt_result(record)
        status, timed_out, duration_ms, tail = run_command(repo, *request)
        changed = settings(repo) != request or snapshot(repo, *request)[0] != key
        record = {
            "key": key, "commit": commit, "dirty": dirty, "duration_ms": duration_ms,
            "exit_code": status, "timed_out": timed_out, "output_tail": tail if status else "",
            "workspace_changed": changed,
        }
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=receipt.parent,
                                         prefix=receipt.name + ".", delete=False) as output:
            json.dump(record, output, ensure_ascii=False)
            output.write("\n")
        os.replace(output.name, receipt)
        return receipt_result(record)


def main():
    argv = sys.argv[1:]
    try:
        if argv and argv[0] == "tree":
            if len(argv) != 2:
                raise ValueError("用法：verify.py tree <仓库目录>")
            print(tree(Path(argv[1]).resolve()))
            return 0
        mode, root, state_path = argv
        repo, state = Path(root).resolve(), Path(state_path).resolve()
        if mode == "configured":
            return 0 if settings(repo) is not None else NO_COMMAND
        if verification_request(repo, state) is None:
            return NO_COMMAND
        if mode != "stop":
            return verify(repo, state, mode)
        with tempfile.TemporaryFile() as feedback:
            worker = subprocess.Popen(
                [sys.executable, "-I", __file__, "worker", str(repo), str(state)],
                stdin=subprocess.DEVNULL, stdout=feedback, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                status = worker.wait(timeout=STOP_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                print(PENDING)
                return 1
            feedback.seek(0)
            sys.stdout.write(feedback.read().decode("utf-8", errors="replace"))
            return status
    except (AttributeError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"无法完成配置的验证命令：{error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
