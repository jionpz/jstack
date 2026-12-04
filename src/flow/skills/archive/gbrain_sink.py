#!/usr/bin/env python3
"""Optional gbrain archive sink with two-level opt-in config (default false)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _find_repo_root(explicit: str = "") -> Path | None:
    if explicit:
        p = Path(explicit)
        if not p.is_dir():
            raise ValueError(f"仓库路径不存在：{explicit}")
        return _find_repo_root_from(p.resolve()) or p.resolve()
    env_repo = os.environ.get("JSTACK_REPO", "").strip()
    if env_repo:
        p = Path(env_repo)
        return _find_repo_root_from(p.resolve()) or p.resolve() if p.is_dir() else None
    return _find_repo_root_from(Path.cwd().resolve())


def _find_repo_root_from(start: Path) -> Path | None:
    cur = start
    while True:
        if (cur / ".jstack/config.json").is_file() or (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return None
        cur = cur.parent


def _user_config_path() -> Path:
    override = os.environ.get("JSTACK_USER_CONFIG", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".jstack/config.json"


def _read_memory_gbrain(path: Path, label: str) -> bool | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} {path} 不是合法的 JSON（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} {path} 不是合法的 JSON 对象")
    memory = data.get("memory")
    if memory is None:
        return None
    if not isinstance(memory, dict):
        raise ValueError(f"{label} {path} 的 memory 必须是对象")
    gbrain = memory.get("gbrain")
    if gbrain is None:
        return None
    if not isinstance(gbrain, bool):
        raise ValueError(f"{label} {path} 的 memory.gbrain 必须是布尔值")
    return gbrain


def resolve_memory_gbrain(repo: Path | None, user_cfg: Path) -> tuple[bool, str]:
    user_val = _read_memory_gbrain(user_cfg, "用户级配置")
    repo_val = _read_memory_gbrain(repo / ".jstack/config.json", "仓库级配置") if repo is not None else None
    if repo_val is not None:
        return repo_val, "repo"
    if user_val is not None:
        return user_val, "user"
    return False, "default"


def _degraded_print(slug: str, text: str, reason: str) -> int:
    print(f"jstack: memory.gbrain=true 但 gbrain 写回失败（{reason}）；按降级规则打印待保存页面 {slug}：")
    if text:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def _write_gbrain_page(slug: str, text: str, repo: Path | None, user_cfg: Path) -> int:
    enabled, source = resolve_memory_gbrain(repo, user_cfg)
    if not enabled:
        print(f"jstack: memory.gbrain=false（来源 {source}），已跳过 gbrain 写回：{slug}")
        return 0

    gbrain_bin = shutil.which("gbrain")
    if not gbrain_bin:
        return _degraded_print(slug, text, "PATH 中未找到 gbrain CLI")

    expected_rev = ""
    try:
        get_proc = subprocess.run(
            [gbrain_bin, "get", "--json", slug],
            capture_output=True,
            text=True,
            check=False,
        )
        if get_proc.returncode == 0 and get_proc.stdout.strip():
            payload = json.loads(get_proc.stdout)
            if isinstance(payload, dict) and isinstance(payload.get("revision"), str):
                expected_rev = payload["revision"]
    except (OSError, ValueError):
        expected_rev = ""

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as tf:
            tf.write(text)
            tmp_path = tf.name
        cmd = [gbrain_bin, "put", slug, "--file", tmp_path]
        if expected_rev:
            cmd.extend(["--expected-revision", expected_rev])
        put_proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if put_proc.returncode != 0:
            detail = (put_proc.stderr or put_proc.stdout or f"exit {put_proc.returncode}").strip().splitlines()[0]
            return _degraded_print(slug, text, detail)
    except OSError as exc:
        return _degraded_print(slug, text, str(exc))
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    print(f"jstack: 已写回 gbrain：{slug}")
    return 0


def _parse_repo_flag(args: list[str]) -> tuple[str, list[str]]:
    repo = ""
    rest: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--repo":
            if i + 1 >= len(args) or not args[i + 1]:
                raise ValueError("--repo 后面要跟仓库路径")
            repo = args[i + 1]
            i += 2
        else:
            rest.append(args[i])
            i += 1
    return repo, rest


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] in ("-h", "--help"):
        print("用法：gbrain_sink.py status [--repo <dir>] [--json] | write --slug <slug> (--file <path> | --stdin) [--repo <dir>]")
        return 0

    sub = raw[0]
    repo_arg, args = _parse_repo_flag(raw[1:])
    repo = _find_repo_root(repo_arg)
    user_cfg = _user_config_path()

    if sub == "status":
        as_json = False
        for tok in args:
            if tok == "--json":
                as_json = True
            else:
                raise ValueError(f"未知参数：{tok}")
        enabled, source = resolve_memory_gbrain(repo, user_cfg)
        if as_json:
            print(json.dumps({"enabled": enabled, "source": source}, ensure_ascii=False))
        else:
            print("enabled" if enabled else "disabled")
        return 0

    if sub == "write":
        slug = ""
        file_path = ""
        use_stdin = False
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--slug":
                if i + 1 >= len(args) or not args[i + 1]:
                    raise ValueError("--slug 后面要跟页面 slug")
                slug = args[i + 1]
                i += 2
            elif tok == "--file":
                if i + 1 >= len(args) or not args[i + 1]:
                    raise ValueError("--file 后面要跟文件路径")
                file_path = args[i + 1]
                i += 2
            elif tok == "--stdin":
                use_stdin = True
                i += 1
            else:
                raise ValueError(f"未知参数：{tok}")
        if not slug:
            raise ValueError("write 需要 --slug")
        if bool(file_path) == use_stdin:
            raise ValueError("write 需要精确指定 --file 或 --stdin 之一")
        text = sys.stdin.read() if use_stdin else Path(file_path).read_text(encoding="utf-8")
        return _write_gbrain_page(slug, text, repo, user_cfg)

    raise ValueError(f"未知子命令：{sub}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        raise SystemExit(1)
