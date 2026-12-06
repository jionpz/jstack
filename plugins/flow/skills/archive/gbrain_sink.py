#!/usr/bin/env python3
"""Optional gbrain archive sink with two-level opt-in config (default false)."""
from __future__ import annotations
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
_ROUTE = str(Path(__file__).resolve().parents[1] / "route")
if _ROUTE not in sys.path:
    sys.path.insert(0, _ROUTE)
import config
def _degraded(slug: str, text: str, reason: str) -> int:
    print(f"jstack: memory.gbrain=true 但 gbrain 写回失败（{reason}）；按降级规则打印待保存页面 {slug}：")
    if text: sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0
def _write_page(slug: str, text: str, repo: Path | None, ucfg: Path) -> int:
    enabled, source = config.resolve_memory_gbrain(repo, ucfg)
    if not enabled:
        print(f"jstack: memory.gbrain=false（来源 {source}），已跳过 gbrain 写回：{slug}")
        return 0
    gbin = shutil.which("gbrain")
    if not gbin: return _degraded(slug, text, "PATH 中未找到 gbrain CLI")
    rev = ""
    try:
        got = subprocess.run([gbin, "get", "--json", slug], capture_output=True, text=True, check=False)
        if got.returncode == 0 and got.stdout.strip():
            p = json.loads(got.stdout)
            if isinstance(p, dict) and isinstance(p.get("revision"), str): rev = p["revision"]
    except (OSError, ValueError): pass
    tmp: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as tf:
            tf.write(text); tmp = tf.name
        cmd = [gbin, "put", slug, "--file", tmp] + (["--expected-revision", rev] if rev else [])
        put = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if put.returncode != 0:
            return _degraded(slug, text, (put.stderr or put.stdout or f"exit {put.returncode}").strip().splitlines()[0])
    except OSError as exc: return _degraded(slug, text, str(exc))
    finally:
        if tmp:
            try: os.unlink(tmp)
            except OSError: pass
    print(f"jstack: 已写回 gbrain：{slug}"); return 0
def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] in ("-h", "--help"):
        print("用法：gbrain_sink.py status [--repo <dir>] [--json] | write --slug <slug> (--file <path> | --stdin) [--repo <dir>]"); return 0
    sub, rest, repo_arg, args, i = raw[0], raw[1:], "", [], 0
    while i < len(rest):
        if rest[i] == "--repo":
            if i + 1 >= len(rest) or not rest[i + 1]: raise ValueError("--repo 后面要跟仓库路径")
            repo_arg, i = rest[i + 1], i + 2
        else: args.append(rest[i]); i += 1
    if repo_arg and not Path(repo_arg).is_dir(): raise ValueError(f"仓库路径不存在：{repo_arg}")
    repo = (config.find_repo_root(repo_arg) or Path(repo_arg).resolve()) if repo_arg else config.find_repo_root()
    ucfg = config.user_config_path()
    if sub == "status":
        as_json = False
        for t in args:
            if t == "--json": as_json = True
            else: raise ValueError(f"未知参数：{t}")
        enabled, source = config.resolve_memory_gbrain(repo, ucfg)
        print(json.dumps({"enabled": enabled, "source": source}, ensure_ascii=False) if as_json else ("enabled" if enabled else "disabled"))
        return 0
    if sub == "write":
        slug = file_path = ""; use_stdin, i = False, 0
        while i < len(args):
            t = args[i]
            if t in ("--slug", "--file"):
                if i + 1 >= len(args) or not args[i + 1]: raise ValueError(f"{t} 后面要跟{'页面 slug' if t == '--slug' else '文件路径'}")
                if t == "--slug": slug = args[i + 1]
                else: file_path = args[i + 1]
                i += 2
            elif t == "--stdin": use_stdin, i = True, i + 1
            else: raise ValueError(f"未知参数：{t}")
        if not slug: raise ValueError("write 需要 --slug")
        if bool(file_path) == use_stdin: raise ValueError("write 需要精确指定 --file 或 --stdin 之一")
        return _write_page(slug, sys.stdin.read() if use_stdin else Path(file_path).read_text(encoding="utf-8"), repo, ucfg)
    raise ValueError(f"未知子命令：{sub}")
if __name__ == "__main__":
    try: raise SystemExit(main())
    except (OSError, ValueError) as exc: print(f"jstack: {exc}", file=sys.stderr); raise SystemExit(1)
