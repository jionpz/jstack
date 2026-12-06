from __future__ import annotations
import hashlib, json, os, stat, subprocess, sys
from pathlib import Path
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import config
DIFF = ("diff", "--no-renames", "--no-ext-diff", "--no-textconv", "-z")
_paths = lambda raw: {os.fsdecode(n) for n in raw.split(b"\0") if n}
def worktree_paths(root: str, head: str) -> set[str]:
    rev = (head,) if head else ()
    return _paths(config.git_bytes(root, *DIFF, "--name-only", *rev, "--", check=True)[1] + config.git_bytes(root, "ls-files", "--others", "--exclude-standard", "-z", "--", check=True)[1])
def staged_files(root: str) -> dict[str, list[str]]:
    entries = [e for e in config.git_bytes(root, *DIFF, "--cached", "--raw", "--no-abbrev", "--", check=True)[1].split(b"\0") if e]
    staged, i = {}, 0
    while i < len(entries):
        meta = entries[i].decode("utf-8", errors="replace")
        parts = meta.split()
        if i + 1 < len(entries):
            staged[os.fsdecode(entries[i + 1])] = [parts[1], parts[3]] if len(parts) == 5 else ["unmerged", meta]
            i += 2
        else:
            staged[meta] = ["unmerged", meta]; i += 1
    unmerged: dict[str, list[str]] = {}
    for entry in config.git_bytes(root, "ls-files", "--unmerged", "-z", "--", check=True)[1].split(b"\0"):
        if entry:
            meta, name = entry.decode("utf-8", errors="replace").split("\t", 1)
            unmerged.setdefault(name, []).append(meta)
    for name, metas in unmerged.items(): staged[name] = ["unmerged", ",".join(sorted(metas))]
    return staged
def head_commit(root: str) -> str:
    return config.git(root, "rev-parse", "--verify", "--quiet", "HEAD")[1]
def committed_paths(root: str, base: str, head: str) -> set[str]:
    if base == head: return set()
    if not base or not head: return _paths(config.git_bytes(root, "ls-tree", "-r", "--name-only", "-z", base or head, check=True)[1])
    return _paths(config.git_bytes(root, *DIFF, "--name-only", base, head, "--", check=True)[1])
def fingerprint(root: str, name: str):
    target = Path(root, name)
    if not target.parent.resolve().is_relative_to(Path(root)): return None
    try: mode = target.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError): return None
    if stat.S_ISLNK(mode): return ["symlink", os.readlink(target)]
    if stat.S_ISDIR(mode) and (target / ".git").exists(): return ["submodule", config.git_bytes(target, "rev-parse", "HEAD", check=True)[1].decode().strip()]
    if not stat.S_ISREG(mode): return ["mode", stat.S_IFMT(mode)]
    digest = hashlib.sha256()
    with target.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""): digest.update(chunk)
    return ["file", bool(mode & stat.S_IXUSR), digest.hexdigest()]
def capture(root: str) -> dict[str, object]:
    head, staged = head_commit(root), staged_files(root)
    return {"root": root, "head": head, "files": {n: fingerprint(root, n) for n in worktree_paths(root, head) | staged.keys()}, "staged": staged}
def _module(name: str) -> str | None:
    p = name.split("/")
    if len(p) == 1 or p[0] in {"docs", "test", "tests", "fixtures", "examples"}: return None
    return "/".join(p[:2]) if len(p) > 2 and p[0] in {"src", "lib", "packages", "apps", "services"} else p[0]
def _boundary(name: str) -> bool:
    p = name.lower().split("/")
    return p[0] in {".jstack", ".github"} or p[-1] in {"openapi.json", "openapi.yaml", "openapi.yml"} or bool(set(p[:-1]) & {"api", "public", "schema", "schemas", "hooks", "permissions"})
def recheck(root: str, state: str | dict[str, object]) -> str:
    b = state.get("scope_baseline") if isinstance(state, dict) else (config.load_state(Path(state)) or {}).get("scope_baseline")
    if not isinstance(b, dict) or b.get("root") != root:
        raise ValueError("当前 checkout 与执行前的范围基线不同" if isinstance(b, dict) else "缺少范围基线")
    head, staged, old_s, old_f = head_commit(root), staged_files(root), b["staged"], b["files"]
    files = {n for n in worktree_paths(root, head) | staged.keys() | old_f.keys() if n not in old_f or old_f[n] != fingerprint(root, n)}
    files |= {n for n in staged.keys() | old_s.keys() if staged.get(n) != old_s.get(n)} | committed_paths(root, b["head"], head)
    mods = {g for g in map(_module, files) if g is not None}
    return "改动触及接口、门禁或项目治理路径" if any(map(_boundary, files)) else (f"改动横跨 {len(mods)} 个目录模块" if len(mods) > 1 else (f"改动涉及 {len(files)} 个文件" if len(files) > 3 else ""))
def main() -> None:
    action, directory, *args = sys.argv[1:]
    root = os.path.realpath(os.fsdecode(config.git_bytes(directory, "rev-parse", "--show-toplevel", check=True)[1].removesuffix(b"\n")))
    if action == "capture": print(json.dumps(capture(root), sort_keys=True))
    elif msg := recheck(root, args[0]): print(msg)
if __name__ == "__main__":
    try: main()
    except (OSError, subprocess.CalledProcessError, ValueError, StopIteration) as exc: sys.exit(f"jstack: 无法复核实际改动范围：{exc}")
