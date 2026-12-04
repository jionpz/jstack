from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


HARNESSES = ("claude-code", "pi", "omp", "cursor", "codex")
ENTRY_MODES = ("minimal", "full")
VENDOR_MODES = ("cas", "committed")
NON_ROUTE_SKILL_RE = re.compile(r"\.(?:claude|agents)/skills/(?!route$)[^/]+")
VENDOR_SKILL_TARGET_RE = re.compile(
    r"\.\./\.\./\.jstack/vendor/plugins/(pstack|spec|flow)/skills/(?:engineering/|productivity/)?(?P<name>[^/]+)"
)
LOCK = ".jstack/lock.json"
VENDOR = ".jstack/vendor"
PI_SETTINGS = ".pi/settings.json"
AGENT_INSTRUCTIONS = "AGENTS.md"
CLAUDE_ROUTE_RULE = ".claude/rules/jstack-route.md"
ROUTE_SKILL = ".jstack/vendor/plugins/flow/skills/route/SKILL.md"
VENDOR_EXCLUDE_ENTRY = "/.jstack/vendor/"
ROUTE_INSTRUCTIONS = (
    "## JStack workflow\n\n"
    "For code changes, reviews, debugging, or questions about this repository, "
    f"load its `route` skill first (or read `{ROUTE_SKILL}`). "
    "If `.jstack/vendor/` is missing, run `jstack hydrate`; without `jstack`, "
    "reproduce/inspect tests, make the minimal change, verify checks, and stop at PR-ready.\n\n"
    "Skip routing for ordinary conversation or an explicit other workflow entry.\n"
).encode("utf-8")
ROUTE_BLOCK_START = b"<!-- BEGIN jstack:route -->"
ROUTE_BLOCK_END = b"<!-- END jstack:route -->"
ROUTE_MARKERS = re.compile(
    rb"^(?:\A\xef\xbb\xbf)?(?P<marker>" + ROUTE_BLOCK_START + rb"|" + ROUTE_BLOCK_END + rb")(?=\r?$)",
    re.MULTILINE,
)
INSTRUCTIONS_HEADER = re.compile(
    rb"\A(?:\xef\xbb\xbf)?(?:---[ \t]*\r?\n(?:[^\r\n]*\r?\n)*?(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z))?"
)
FIRST_TITLE = re.compile(rb"(?:[ \t]*\r?\n)* {0,3}#(?:[ \t]+[^\r\n]*)?(?:\r?\n|\Z)")
HOOKS = {".claude/settings.json", ".cursor/hooks.json", ".codex/hooks.json"}
CODEX_HOOKS = ".codex/hooks.json"
CURSOR_HOOKS = ".cursor/hooks.json"
FLOW = ".jstack/vendor/plugins/flow"
LEGACY_CODEX = re.compile(r'^"(?P<root>/[^"]+)/' + re.escape(FLOW) + r'"/hooks/(?P<script>prompt|guard|stop)\.sh$')
LEGACY_CLAUDE = re.compile(r'^"\$\{CLAUDE_PROJECT_DIR\}/' + re.escape(FLOW) + r'"/hooks/(?P<script>prompt|guard|stop)\.sh$')
ABSOLUTE_FLOW = re.compile(r'(?<![\w$}])/[^\n";]*?/\.jstack/vendor/plugins/flow')
PI_SOURCE = re.compile(r"npm:@tintinweb/pi-subagents@\d+\.\d+\.\d+(?:[-+][\w.+-]+)?")
SHA256 = re.compile(r"[0-9a-f]{64}")
HOOK_EVENTS = {
    "prompt": (("UserPromptSubmit", {}, "beforeSubmitPrompt"),),
    "stop": (("Stop", {}, "stop"),),
}
LEGACY_GUARD_TARGETS = {
    ".claude/settings.json": (
        ("PreToolUse", {"matcher": "Bash"}),
        ("PreToolUse", {"matcher": "Write|Edit|MultiEdit|NotebookEdit"}),
    ),
    ".cursor/hooks.json": (("beforeShellExecution", {}), ("preToolUse", {})),
    ".codex/hooks.json": (("PreToolUse", {"matcher": "Bash"}), ("PreToolUse", {"matcher": "apply_patch"})),
}
MISSING = object()


class ProjectError(Exception):
    pass


class TerminatedError(BaseException):
    pass


def _raise_terminated(signum, frame):
    raise TerminatedError(f"收到信号 {signum}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value, *, canonical=False):
    if canonical:
        return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def mode(path):
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return None


def checked_path(root, rel):
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts or Path(rel).as_posix() != rel:
        raise ProjectError(f"lock 路径无效：{rel}")
    parent = root
    for part in parts[:-1]:
        parent /= part
        kind = mode(parent)
        if kind is not None and not stat.S_ISDIR(kind):
            raise ProjectError(f"项目入口的父路径必须是普通目录：{parent}")
    return root / rel


def file_state(path):
    kind = mode(path)
    if kind is None:
        return None
    if stat.S_ISLNK(kind):
        return {"kind": "symlink", "target": os.readlink(path)}
    if stat.S_ISREG(kind):
        return {"kind": "file", "sha256": digest(path.read_bytes()), "executable": bool(kind & stat.S_IXUSR)}
    raise ProjectError(f"需要普通文件或入口链接：{path}")


def json_object(path, *, optional=False):
    kind = mode(path)
    if kind is None and optional:
        return {}
    if kind is None or not stat.S_ISREG(kind):
        raise ProjectError(f"需要普通 JSON 文件：{path}")

    def unique_pairs(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError(f"重复的键 {key!r}")
            fields[key] = value
        return fields

    try:
        value = json.loads(path.read_bytes(), object_pairs_hook=unique_pairs)
    except (UnicodeError, ValueError) as exc:
        raise ProjectError(f"JSON 无效：{path}（{exc}）") from exc
    if not isinstance(value, dict):
        raise ProjectError(f"需要 JSON 对象：{path}")
    return value


def record_paths(lock):
    return {path for harness in lock.get("harnesses", {}).values() for path in harness.get("records", [])}


def read_lock(repo, inventory):
    path = checked_path(repo, LOCK)
    lock = json_object(path, optional=True)
    if not lock and mode(path) is None:
        return lock
    harnesses = lock.get("harnesses", {})
    if type(lock.get("version")) is not int or lock["version"] not in (1, 2) or not isinstance(harnesses, dict):
        raise ProjectError(f"无法识别 {LOCK} 的版本或 harness 记录")
    for key in ("vendor", "plugins", "recommended"):
        if not isinstance(lock.get(key, {}), dict):
            raise ProjectError(f"{LOCK} 的 {key} 必须是对象")
    if not isinstance(lock.get("recommended", {}).get("pi", {}), dict):
        raise ProjectError(f"{LOCK} 的 recommended.pi 必须是对象")
    for name, harness in harnesses.items():
        if name not in HARNESSES or not isinstance(harness, dict) or not isinstance(harness.get("records"), list):
            raise ProjectError(f"无效的 harness 记录：{name}")
        for path in harness["records"]:
            if not isinstance(path, str):
                raise ProjectError(f"无效的 harness 路径：{path!r}")
            if lock["version"] == 2 and path not in inventory[name]:
                raise ProjectError(f"{name} 不能管理路径：{path}")
    if lock["version"] == 2:
        entry_mode = lock.get("entry_mode")
        if entry_mode is not None and entry_mode not in ENTRY_MODES:
            raise ProjectError(f"{LOCK} 的 entry_mode 无效：{entry_mode!r}")
        vendor_mode = lock.get("vendor_mode")
        if vendor_mode is not None and vendor_mode not in VENDOR_MODES:
            raise ProjectError(f"{LOCK} 的 vendor_mode 无效：{vendor_mode!r}")
        managed = lock.get("managed")
        if not isinstance(managed, dict) or set(managed) != record_paths(lock):
            raise ProjectError(f"{LOCK} 的入口记录与所有权证明不一致")
        for path, proof in managed.items():
            if path in HOOKS:
                expected = "hooks"
            elif path == PI_SETTINGS:
                expected = "package"
            elif path == AGENT_INSTRUCTIONS:
                expected = "instructions"
            else:
                expected = "symlink" if "/skills/" in path else "file"
            if not isinstance(proof, dict) or proof.get("kind") != expected:
                raise ProjectError(f"{path} 的所有权证明无效")
            validate_proof(path, proof)
        if entry_mode == "minimal":
            for path in record_paths(lock):
                if NON_ROUTE_SKILL_RE.fullmatch(path):
                    raise ProjectError(f"minimal 入口模式不能记录额外 skill：{path}")
    return lock


def vendor_snapshot(root):
    current = mode(root)
    if current is None:
        return None, {}, None
    if not stat.S_ISDIR(current):
        raise ProjectError(f"vendor 必须是普通目录：{root}")
    files = {}
    directories = []
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in list(dirs):
            path = Path(directory) / name
            if path.is_symlink():
                dirs.remove(name)
                names.append(name)
            else:
                directories.append(path.relative_to(root).as_posix())
        for name in names:
            path = Path(directory) / name
            files[path.relative_to(root).as_posix()] = file_state(path)
    legacy = bytearray()
    for path in sorted(files, key=os.fsencode):
        proof = files[path]
        if proof["kind"] == "file" and Path(path).name != ".DS_Store" and "node_modules" not in Path(path).parts[:-1]:
            filename = os.fsencode(path)
            escaped = b"\\" if b"\\" in filename or b"\n" in filename else b""
            filename = filename.replace(b"\\", b"\\\\").replace(b"\n", b"\\n")
            legacy.extend(escaped + proof["sha256"].encode() + b"  ./" + filename + b"\n")
    return fingerprint([sorted(directories), files]), files, digest(legacy)


def fingerprint(value):
    return digest(encoded(value, canonical=True))


def v1_agent_state(repo, path):
    match = re.fullmatch(r"\.claude/agents/(poteto-agent|comment-sicko)\.md", path)
    if not match:
        return None
    name = match.group(1)
    source_path = f"{VENDOR}/plugins/pstack/agents/{name}.md"
    source = checked_path(repo, source_path)
    kind = mode(source)
    if kind is None or not stat.S_ISREG(kind):
        return None
    marker = f"\n<!-- generated by jstack install --scope project; source: {source_path} -->\n".encode()
    return {"kind": "file", "sha256": digest(source.read_bytes() + marker), "executable": False}


class CasHydrateSource:
    """Marker source indicating vendor should be hydrated read-only from CAS."""

    def __init__(self, cas_dir: Path) -> None:
        self.cas_dir = cas_dir


def cas_root():
    raw = os.environ.get("JSTACK_CAS_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return (Path(xdg).expanduser() / "jstack/cas").resolve()
    return (Path.home() / ".cache/jstack/cas").resolve()


def rmtree_force(path: Path):
    """Remove a directory tree without mutating regular-file inode permissions."""
    if mode(path) is None:
        return
    if stat.S_ISLNK(mode(path)) or not stat.S_ISDIR(mode(path)):
        path.unlink()
        return
    for directory, dirs, names in os.walk(path, topdown=True, followlinks=False):
        cur = Path(directory)
        cur_mode = stat.S_IMODE(cur.lstat().st_mode)
        if (cur_mode & 0o700) != 0o700:
            cur.chmod(0o700)
        for name in list(dirs):
            sub = cur / name
            if sub.is_symlink():
                dirs.remove(name)
                names.append(name)
            else:
                sub_mode = stat.S_IMODE(sub.lstat().st_mode)
                if (sub_mode & 0o700) != 0o700:
                    sub.chmod(0o700)
    for directory, dirs, names in os.walk(path, topdown=False, followlinks=False):
        cur = Path(directory)
        for name in names:
            (cur / name).unlink()
        cur.rmdir()


def has_writable_files(root: Path) -> bool:
    if not root.is_dir():
        return False
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in list(dirs):
            sub = Path(directory) / name
            if sub.is_symlink():
                dirs.remove(name)
                names.append(name)
        for name in names:
            target = Path(directory) / name
            st = target.lstat()
            if stat.S_ISREG(st.st_mode) and (st.st_mode & 0o222):
                return True
    return False


def has_readonly_files(root: Path) -> bool:
    if not root.is_dir():
        return False
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in list(dirs):
            sub = Path(directory) / name
            if sub.is_symlink():
                dirs.remove(name)
                names.append(name)
        for name in names:
            target = Path(directory) / name
            st = target.lstat()
            if stat.S_ISREG(st.st_mode) and not (st.st_mode & stat.S_IWUSR):
                return True
    return False


def hydrate_vendor_dir(source_dir: Path, destination: Path, *, read_only: bool = True) -> str:
    """Populate destination from source_dir using hardlinks when read_only, falling back to copy."""
    force_copy = os.environ.get("JSTACK_CAS_FORCE_COPY") == "1"
    used = "copy" if (not read_only or force_copy) else "hardlink"
    destination.mkdir(parents=True, exist_ok=True)
    destination.chmod(0o755)
    for directory, dirs, names in os.walk(source_dir, followlinks=False):
        rel_dir = Path(directory).relative_to(source_dir)
        dst_dir = destination / rel_dir if rel_dir != Path(".") else destination
        dst_dir.mkdir(exist_ok=True)
        dst_dir.chmod(0o755)
        for name in list(dirs):
            sub = Path(directory) / name
            if sub.is_symlink():
                dirs.remove(name)
                names.append(name)
            else:
                (dst_dir / name).mkdir(exist_ok=True)
                (dst_dir / name).chmod(0o755)
        for name in names:
            src_file = Path(directory) / name
            dst_file = dst_dir / name
            st = src_file.lstat()
            if stat.S_ISLNK(st.st_mode):
                dst_file.symlink_to(os.readlink(src_file))
                continue
            is_exec = bool(st.st_mode & stat.S_IXUSR)
            target_mode = (0o555 if is_exec else 0o444) if read_only else (0o755 if is_exec else 0o644)
            if read_only and not force_copy:
                try:
                    os.link(src_file, dst_file)
                    if stat.S_IMODE(dst_file.lstat().st_mode) != target_mode:
                        dst_file.chmod(target_mode)
                    continue
                except OSError:
                    used = "copy"
            shutil.copyfile(src_file, dst_file)
            dst_file.chmod(target_mode)
    return used


def ensure_cas_entry(source_vendor: Path, expected_tree: str) -> Path:
    root = cas_root()
    root.mkdir(parents=True, exist_ok=True)
    cas_dir = root / expected_tree
    if cas_dir.exists():
        _, _, cur_tree = vendor_snapshot(cas_dir)
        if cur_tree == expected_tree and not has_writable_files(cas_dir):
            return cas_dir
        rmtree_force(cas_dir)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".cas-{expected_tree[:12]}-", dir=root))
    try:
        hydrate_vendor_dir(source_vendor, stage_dir / "tree", read_only=True)
        _, _, built_tree = vendor_snapshot(stage_dir / "tree")
        if built_tree != expected_tree:
            raise ProjectError(f"写入 CAS 缓存时树哈希不一致：{built_tree} != {expected_tree}")
        try:
            os.replace(stage_dir / "tree", cas_dir)
        except OSError:
            if cas_dir.is_dir():
                _, _, existing_tree = vendor_snapshot(cas_dir)
                if existing_tree == expected_tree and not has_writable_files(cas_dir):
                    return cas_dir
            raise
    finally:
        rmtree_force(stage_dir)
    return cas_dir


def _git_common_dir(repo: Path) -> Path | None:
    git = ["git", "-C", str(repo)]
    probe = subprocess.run([*git, "rev-parse", "--is-inside-work-tree"], capture_output=True)
    if probe.returncode or probe.stdout.strip() != b"true":
        return None
    common = subprocess.check_output([*git, "rev-parse", "--git-common-dir"], text=True).strip()
    common_path = Path(common)
    if not common_path.is_absolute():
        common_path = (repo / common_path).resolve()
    return common_path


def git_common_exclude_path(repo: Path) -> Path | None:
    common = _git_common_dir(repo)
    if common is None:
        return None
    return common / "info/exclude"


def ensure_vendor_excluded(repo: Path) -> Path | None:
    exclude_path = git_common_exclude_path(repo)
    if exclude_path is None:
        return None
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
    lines = [line.strip() for line in existing.splitlines()]
    if VENDOR_EXCLUDE_ENTRY in lines:
        return exclude_path
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    exclude_path.write_text(existing + prefix + VENDOR_EXCLUDE_ENTRY + "\n", encoding="utf-8")
    return exclude_path


def remove_vendor_exclude_if_unused(repo: Path) -> None:
    exclude_path = git_common_exclude_path(repo)
    if exclude_path is None or not exclude_path.is_file():
        return
    res = subprocess.run(["git", "-C", str(repo), "worktree", "list", "--porcelain"], capture_output=True, text=True)
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            if not line.startswith("worktree "):
                continue
            wt = Path(line.split(" ", 1)[1])
            if wt.resolve() == repo.resolve():
                continue
            wt_lock = wt / LOCK
            if wt_lock.is_file():
                try:
                    data = json.loads(wt_lock.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("vendor_mode") == "cas":
                        return
                except (OSError, ValueError):
                    return
    lines = exclude_path.read_text(encoding="utf-8").splitlines()
    filtered = [line for line in lines if line.strip() != VENDOR_EXCLUDE_ENTRY]
    if filtered != lines:
        exclude_path.write_text("\n".join(filtered) + ("\n" if filtered else ""), encoding="utf-8")


def git_ignored(repo, paths, *, vendor_mode="committed", ignore_vendor_exclude=False):
    git = ["git", "-C", str(repo)]
    probe = subprocess.run([*git, "rev-parse", "--is-inside-work-tree"], capture_output=True)
    if probe.returncode or probe.stdout.strip() != b"true":
        return
    if not paths:
        return
    result = subprocess.run(
        [*git, "check-ignore", "--stdin", "-z"],
        input=b"".join(os.fsencode(path) + b"\0" for path in sorted(paths)), capture_output=True,
    )
    if result.returncode not in (0, 1):
        raise ProjectError("git check-ignore 失败：" + os.fsdecode(result.stderr).strip())
    ignored = [os.fsdecode(path) for path in result.stdout.split(b"\0") if path]
    if ignore_vendor_exclude and ignored:
        kept = []
        for path in ignored:
            if path.startswith(f"{VENDOR}/"):
                verbose = subprocess.run([*git, "check-ignore", "-v", "--", path], capture_output=True, text=True)
                if verbose.returncode == 0 and "info/exclude" in verbose.stdout.split(":", 1)[0]:
                    continue
            kept.append(path)
        ignored = kept
    if not ignored:
        return
    prefix = subprocess.check_output([*git, "rev-parse", "--show-prefix"], text=True).strip()
    rules = set()
    for path in ignored:
        if vendor_mode != "cas" and path.startswith(".jstack/"):
            path = prefix + ".jstack/"
        else:
            path = prefix + path
        parts = path.rstrip("/").split("/")
        rules.update("/".join(parts[:index]) + "/" for index in range(1, len(parts)))
        rules.add(path)
        if path.endswith("/"):
            rules.add(path + "**")
    print(f"! 项目级安装有 {len(ignored)} 个路径被 Git 忽略，同事 clone 后会缺文件：", file=sys.stderr)
    for path in ignored:
        print("  " + path, file=sys.stderr)
    print("  请在 Git 根目录的 .gitignore 末尾加入所需白名单：", file=sys.stderr)
    for rule in sorted(rules):
        pattern = re.sub(r"([\\\[\]?*])", r"\\\1", rule.removesuffix("**") if rule.endswith("/**") else rule)
        print("  !/" + pattern + ("**" if rule.endswith("/**") else ""), file=sys.stderr)
    raise ProjectError("安装文件被 Git 忽略")


def hook_entries(doc, *, cursor):
    hooks = doc.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ProjectError("hooks 必须是 JSON 对象")
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            raise ProjectError(f"hooks.{event} 必须是数组")
        for group in groups:
            if not isinstance(group, dict):
                raise ProjectError(f"hooks.{event} 每项必须是对象")
            if cursor:
                yield event, {}, group, groups, group, None
                continue
            handlers = group.get("hooks", [])
            if not isinstance(handlers, list):
                raise ProjectError(f"hooks.{event} 的匹配组 hooks 必须是数组")
            context = {key: value for key, value in group.items() if key != "hooks"}
            for handler in handlers:
                yield event, context, handler, groups, group, handlers


def generated_handlers(doc, path):
    cursor = path == ".cursor/hooks.json"
    fragments = [[event, context, handler] for event, context, handler, *_ in hook_entries(doc, cursor=cursor)]
    if not fragments:
        raise ProjectError(f"没有生成任何门禁：{path}")
    return fragments


def check_hook_targets(repo):
    for script in HOOK_EVENTS:
        rel = f"{FLOW}/hooks/{script}.sh"
        kind = mode(checked_path(repo, rel))
        if kind is None or not stat.S_ISREG(kind) or not kind & stat.S_IXUSR:
            raise ProjectError(f"项目门禁需要可执行的 vendor 脚本：{rel}")


def hook_targets(path, script):
    return HOOK_EVENTS[script]


def owned_hook_forms(path):
    for script, targets in HOOK_EVENTS.items():
        cursor_command = f'"${{CURSOR_PROJECT_DIR}}/{FLOW}"/hooks/{script}.sh'
        for event, context, cursor_event in hook_targets(path, script):
            if path == CURSOR_HOOKS:
                handler = {"command": cursor_command, "timeout": 10}
                if script == "stop":
                    handler["loop_limit"] = 3
                yield [[cursor_event, {}, handler]]
                continue
            if path == CODEX_HOOKS:
                hook_rel = f"{FLOW}/hooks/{script}.sh"
                upward_cmd = (
                    "input=$(cat); cwd=; "
                    "if command -v jq >/dev/null 2>&1; then "
                    "cwd=$(printf '%s' \"$input\" | jq -r '.cwd // empty' 2>/dev/null || true); "
                    "elif command -v python3 >/dev/null 2>&1; then "
                    "cwd=$(printf '%s' \"$input\" | python3 -IB -c 'import json,sys; print(json.load(sys.stdin).get(\"cwd\") or \"\")' 2>/dev/null || true); "
                    "fi; "
                    "d=${cwd:-$PWD}; [ -d \"$d\" ] || d=$PWD; d=$(cd \"$d\" 2>/dev/null && pwd -P) || d=$PWD; "
                    f"r=; c=$d; while :; do [ -x \"$c/{hook_rel}\" ] && {{ r=$c; break; }}; "
                    "[ \"$c\" = / ] && break; c=$(dirname \"$c\"); done; "
                    "[ -n \"$r\" ] || r=$(git -C \"$d\" rev-parse --show-toplevel 2>/dev/null || true); "
                    f"[ -n \"$r\" ] && [ -x \"$r/{hook_rel}\" ] || exit 0; "
                    f"printf '%s' \"$input\" | exec \"$r/{hook_rel}\""
                )
                commands = [
                    upward_cmd,
                    f'repo=$(git rev-parse --show-toplevel) && exec "$repo/{hook_rel}"',
                ]
            else:
                suffix = f'exec "${{CLAUDE_PROJECT_DIR}}/{FLOW}/hooks/{script}.sh"'
                timeout = "10 and .loop_limit == 3" if script == "stop" else "10"
                escaped_cursor = cursor_command.replace('"', r'\"')
                cursor_check = (
                    f"'(.hooks.{cursor_event} // []) | any(.command == $command and .timeout == {timeout})' "
                    '"${CURSOR_PROJECT_DIR:-${CLAUDE_PROJECT_DIR:-.}}/.cursor/hooks.json" >/dev/null 2>&1; '
                    "then exit 0; fi; " + suffix
                )
                cursor_prefix = 'if [ -n "${CURSOR_VERSION:-}" ] && command -v jq >/dev/null 2>&1 && jq -e --arg command '
                commands = [
                    f'"${{CLAUDE_PROJECT_DIR}}/{FLOW}"/hooks/{script}.sh',
                    f"JSTACK_CURSOR_HOOK_SOURCE=claude-project {suffix}",
                    'if [ -n "${CURSOR_VERSION:-}" ]; then exit 0; fi; ' + suffix,
                    f'{cursor_prefix}"{escaped_cursor}" {cursor_check}',
                    f"{cursor_prefix}'{cursor_command}' {cursor_check}",
                ]
            yield [[event, context, {"type": "command", "command": command, "timeout": 10}] for command in commands]


def validate_proof(path, proof):
    kind = proof["kind"]
    if kind == "symlink":
        target = proof.get("target")
        expected = r"\.\./\.\./\.jstack/vendor/plugins/(pstack|spec|flow)/skills/(?:engineering/|productivity/)?"
        if not isinstance(target, str) or not re.fullmatch(expected + re.escape(Path(path).name), target):
            raise ProjectError(f"{path} 的入口链接目标不属于项目 vendor")
        return
    if not isinstance(proof.get("sha256"), str) or not SHA256.fullmatch(proof["sha256"]):
        raise ProjectError(f"{path} 的指纹无效")
    if kind == "file":
        if not isinstance(proof.get("executable"), bool):
            raise ProjectError(f"{path} 的文件权限证明无效")
        return
    if kind == "instructions":
        if not isinstance(proof.get("created_file"), bool):
            raise ProjectError(f"{path} 的文件归属证明无效")
        return
    fragments = proof.get("fragments")
    if not isinstance(fragments, list) or fingerprint(fragments) != proof["sha256"]:
        raise ProjectError(f"{path} 的配置片段指纹无效")
    for key in ("created_file", "created_hooks", "created_version", "created_packages"):
        if key in proof and not isinstance(proof[key], bool):
            raise ProjectError(f"{path} 的配置所有权字段无效：{key}")
    if kind == "package":
        if len(fragments) != 1 or not isinstance(fragments[0], str) or not PI_SOURCE.fullmatch(fragments[0]):
            raise ProjectError(f"{path} 的 Pi 推荐包证明无效")
        return
    forms = list(owned_hook_forms(path))
    counts = [sum(fragment in options for fragment in fragments) for options in forms]
    unknown = [fragment for fragment in fragments
               if not any(fragment in options for options in forms) and not legacy_guard_fragment(path, fragment)]
    if unknown or any(count != 1 for count in counts):
        raise ProjectError(f"{path} 的门禁证明必须指向项目内 jstack 脚本")
    events = proof.get("created_events")
    allowed_events = {options[0][0] for options in forms}
    allowed_events.update(event for event, _ in LEGACY_GUARD_TARGETS.get(path, ()))
    if not isinstance(events, list) or any(not isinstance(event, str) or event not in allowed_events for event in events):
        raise ProjectError(f"{path} 的门禁事件证明无效")
    if path == CURSOR_HOOKS and proof.get("version") != 1:
        raise ProjectError(f"{path} 的配置版本证明无效")


def remove_hooks(doc, path, fragments, *, missing=False):
    cursor = path == ".cursor/hooks.json"
    for fragment in fragments:
        matches = [entry for entry in hook_entries(doc, cursor=cursor) if list(entry[:3]) == fragment]
        if not matches and missing:
            continue
        if len(matches) != 1:
            raise ProjectError(f"{path} 的项目门禁已改动或重复：{fragment[0]}")
        _, _, handler, groups, group, handlers = matches[0]
        if cursor:
            groups.remove(group)
        else:
            handlers.remove(handler)
            if not handlers:
                groups.remove(group)


def shared_config_proof(kind, fragments, **history):
    return {"kind": kind, "sha256": fingerprint(fragments), "fragments": fragments, **history}


def command_for(handler):
    return handler.get("command", "") if isinstance(handler, dict) and isinstance(handler.get("command"), str) else ""


def legacy_guard_fragment(path, fragment):
    event, context, handler = fragment
    if "/guard.sh" not in command_for(handler):
        return False
    return (event, context) in LEGACY_GUARD_TARGETS.get(path, ())


def legacy_hooks(doc, path):
    known = [fragment for options in owned_hook_forms(path) for fragment in options]
    matches = []
    for event, context, handler, *_ in hook_entries(doc, cursor=path == ".cursor/hooks.json"):
        fragment = [event, context, handler]
        if fragment in known:
            matches.append(fragment)
            continue
        command = command_for(handler)
        matcher = {CODEX_HOOKS: LEGACY_CODEX, ".claude/settings.json": LEGACY_CLAUDE}.get(path)
        match = matcher.fullmatch(command) if matcher else None
        if match:
            script = match["script"]
            legacy_targets = (
                LEGACY_GUARD_TARGETS.get(path, ()) if script == "guard"
                else [(event, context) for event, context, _ in hook_targets(path, script)]
            )
            if (event, context) in legacy_targets and handler == {
                "type": "command", "command": command, "timeout": 10,
            }:
                matches.append(fragment)
    return matches


def check_codex_commands(repo, doc):
    for _, _, handler, *_ in hook_entries(doc, cursor=False):
        command = command_for(handler)
        match = LEGACY_CODEX.fullmatch(command)
        if match:
            root = Path(match["root"])
            if root != repo or not (repo / FLOW / "hooks" / (match["script"] + ".sh")).is_file():
                raise ProjectError(f"{CODEX_HOOKS} 的旧门禁指向其他 clone 或已损坏：{command}")


def install_hooks(repo, stage, path, prior, legacy):
    source = checked_path(repo, path)
    current = json_object(source, optional=True)
    original = copy.deepcopy(current)
    generated = json_object(stage / path)
    expected = generated_handlers(generated, path)
    if path == CODEX_HOOKS and any(
        LEGACY_CODEX.fullmatch(command_for(handler)) or ABSOLUTE_FLOW.search(command_for(handler))
        for _, _, handler in expected
    ):
        raise ProjectError(f"生成的 {path} 包含暂存机上的绝对路径")
    cursor = path == ".cursor/hooks.json"
    retired = set()
    if prior:
        if mode(source) is not None:
            verify_shared(current, path, prior)
            remove_hooks(current, path, prior["fragments"])
            retired.update(prior["created_events"])
            retired.update(fragment[0] for fragment in prior["fragments"] if legacy_guard_fragment(path, fragment))
    elif legacy:
        fragments = legacy_hooks(current, path)
        remove_hooks(current, path, fragments)
        retired.update(event for event, _, _ in fragments)
    hooks = current.setdefault("hooks", {})
    hook_entries_list = [list(entry[:3]) for entry in hook_entries(current, cursor=cursor)]
    for fragment in expected:
        if fragment in hook_entries_list:
            raise ProjectError(f"{path} 已有相同门禁，无法证明由 jstack 生成：{fragment[0]}")
    created_events = {event for event in generated["hooks"] if event not in hooks}
    for event, groups in generated["hooks"].items():
        hooks.setdefault(event, []).extend(groups)
    for event in retired - set(generated["hooks"]):
        if hooks.get(event) == []:
            del hooks[event]
    created_version = False
    if cursor:
        version = generated["version"]
        if "version" in current and current["version"] != version:
            raise ProjectError(f"{path} 已有不兼容的 version：{current['version']}")
        created_version = "version" not in current or bool(prior and prior.get("created_version"))
        current["version"] = version
    proof = shared_config_proof(
        "hooks", expected, created_file=mode(source) is None or bool(prior and prior.get("created_file")),
        created_hooks="hooks" not in original or bool(prior and prior.get("created_hooks")),
        created_events=sorted((created_events | set((prior or {}).get("created_events", []))) - retired),
    )
    if cursor:
        proof.update(version=version, created_version=created_version)
    validate_proof(path, proof)
    if path == CODEX_HOOKS:
        check_codex_commands(repo, current)
    return proof, None if current == original else encoded(current)


def pi_recommended(repo, *, declare=False):
    action = "--stage-project-declaration" if declare else "--project-declaration"
    script = Path(__file__).with_name("pi-recommended.py")
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(script), "--scope", "project", "--repo", str(repo), action, "--json"],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise ProjectError(result.stderr.strip() or "无法读取 Pi 推荐包声明")
    return json.loads(result.stdout)


def install_pi(repo, stage, recommendation, prior):
    source = checked_path(repo, PI_SETTINGS)
    current = json_object(source, optional=True)
    owned = prior
    if prior and mode(source) is not None:
        verify_shared(current, PI_SETTINGS, prior)
    if recommendation == "no-pi-recommended" and prior:
        if mode(source) is None:
            return {}, None, MISSING
        data = remove_shared(repo, PI_SETTINGS, prior)
        if data is None:
            return {}, None, None
        copied = stage / PI_SETTINGS
        copied.parent.mkdir(exist_ok=True)
        copied.write_bytes(data)
        return pi_recommended(stage), None, data
    if recommendation == "with-pi-recommended" or (prior and mode(source) is None):
        copied = stage / PI_SETTINGS
        copied.parent.mkdir(exist_ok=True)
        if mode(source) is not None:
            shutil.copy2(source, copied)
        observed = pi_recommended(stage, declare=True)
        if observed["declaration_created"]:
            owned = shared_config_proof(
                "package", [observed["source"]],
                created_file=mode(source) is None, created_packages="packages" not in current,
            )
            return observed, owned, copied.read_bytes()
    if mode(source) is None:
        owned = None
    return pi_recommended(repo) if mode(source) is not None else {}, owned, MISSING


def verify_shared(doc, path, proof):
    if proof["kind"] == "hooks":
        remove_hooks(copy.deepcopy(doc), path, proof["fragments"])
        if "version" in proof and doc.get("version") != proof["version"]:
            raise ProjectError(f"{path} 的 version 已改动")
    else:
        packages = doc.get("packages", [])
        if not isinstance(packages, list) or packages.count(proof["fragments"][0]) != 1:
            raise ProjectError(f"{path} 的 Pi 推荐包声明已改动或重复")


def instructions_content(path):
    kind = mode(path)
    if kind is None:
        return b""
    if not stat.S_ISREG(kind):
        raise ProjectError(f"项目说明必须是普通文件：{path}")
    return path.read_bytes()


def split_instructions(path, content, prior):
    markers = list(ROUTE_MARKERS.finditer(content))
    if prior is None and not markers:
        insert_at = INSTRUCTIONS_HEADER.match(content).end()
        title = FIRST_TITLE.match(content, insert_at)
        if title:
            insert_at = title.end()
        return content[:insert_at], content[insert_at:]
    if (
        prior is None
        or [marker.group("marker") for marker in markers] != [ROUTE_BLOCK_START, ROUTE_BLOCK_END]
    ):
        raise ProjectError(f"{path} 的 JStack 区块缺失、重复或归属不明")
    end = re.match(rb"(?:\r?\n){2}", content[markers[1].end():])
    if end is None:
        raise ProjectError(f"{path} 的 JStack 区块边界已改动")
    before, after = markers[0].start("marker"), markers[1].end() + end.end()
    block = content[before:after]
    normalized = block.replace(b"\r\n", b"\n")
    if digest(normalized) != prior["sha256"]:
        # A title at EOF needs its first newline. Only reclaim it if the lock owns it.
        separator = re.search(rb"\r?\n\Z", content[:before])
        if not separator or digest(b"\n" + normalized) != prior["sha256"]:
            raise ProjectError(f"{path} 的 JStack 区块已改动")
        before = separator.start()
    return content[:before], content[after:]


def install_instructions(repo, target, prior):
    content = instructions_content(target)
    exists = mode(target) is not None
    before, after = split_instructions(target, content, prior if exists else None)
    created_file = prior["created_file"] if prior and exists else not exists
    guidance = ROUTE_INSTRUCTIONS
    if created_file and (repo / "CLAUDE.md").is_file():
        guidance += b"\nRead `CLAUDE.md` for the repository's existing instructions.\n"
    block = ROUTE_BLOCK_START + b"\n\n" + guidance + b"\n" + ROUTE_BLOCK_END + b"\n\n"
    if before and before != b"\xef\xbb\xbf" and not before.endswith(b"\n"):
        block = b"\n" + block
    proof = {"kind": "instructions", "sha256": digest(block), "created_file": created_file}
    if b"\r\n" in content:
        block = block.replace(b"\n", b"\r\n")
    updated = before + block + after
    return proof, updated if updated != content else None


def warn_codex_override(repo, harnesses):
    if "codex" not in harnesses:
        return
    override = repo / "AGENTS.override.md"
    if not override.is_file():
        return
    with override.open("rb") as stream:
        if not any(chunk.strip() for chunk in iter(lambda: stream.read(8192), b"")):
            return
    print(
        "! Codex 优先读取 AGENTS.override.md。请核对其中的工程任务入口，可加入下列指令。\n"
        f"  工程任务先读取 `{ROUTE_SKILL}` 并按其阶段表执行。", file=sys.stderr,
    )


def verify_record(repo, path, proof):
    target = checked_path(repo, path)
    if proof["kind"] in {"hooks", "package"}:
        verify_shared(json_object(target), path, proof)
    elif proof["kind"] == "instructions":
        split_instructions(target, instructions_content(target), proof)
    elif file_state(target) != proof:
        raise ProjectError(f"安装入口已改动或不存在：{path}")
    elif proof["kind"] == "symlink" and not (target / "SKILL.md").is_file():
        raise ProjectError(f"安装入口链接已损坏：{path}")


def remove_shared(repo, path, proof):
    doc = json_object(checked_path(repo, path))
    verify_shared(doc, path, proof)
    if proof["kind"] == "hooks":
        remove_hooks(doc, path, proof["fragments"])
        hooks = doc["hooks"]
        for event in proof.get("created_events", []):
            if hooks.get(event) == []:
                del hooks[event]
        if not hooks and proof.get("created_hooks"):
            del doc["hooks"]
        if not hooks and proof.get("created_version"):
            del doc["version"]
    else:
        doc["packages"].remove(proof["fragments"][0])
        if not doc["packages"] and proof.get("created_packages"):
            del doc["packages"]
    if not doc and proof.get("created_file"):
        return None
    return encoded(doc)


def copy_payload(source, destination):
    if isinstance(source, CasHydrateSource):
        hydrate_vendor_dir(source.cas_dir, destination, read_only=True)
    elif isinstance(source, bytes):
        destination.write_bytes(source)
    elif source.is_symlink():
        destination.symlink_to(os.readlink(source))
    elif source.is_dir():
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination)


def apply_changes(repo, changes, dry):
    if dry:
        for rel, source in changes.items():
            print(f"  {'移除' if source is None else '写入'} {rel}")
        print("（--dry-run，项目目录未改动）")
        return
    prepared = []
    created = []
    applied = []
    recovery = set()
    prev_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _raise_terminated)
    try:
        for rel, source in changes.items():
            target = checked_path(repo, rel)
            missing = [parent for parent in target.parents if parent != repo and mode(parent) is None]
            for parent in reversed(missing):
                parent.mkdir()
                created.append(parent)
            temp = Path(tempfile.mkdtemp(prefix=".jstack-install-", dir=target.parent))
            prepared.append((rel, temp))
            if source is not None:
                copy_payload(source, temp / "new")
                if isinstance(source, bytes) and mode(target) is not None:
                    (temp / "new").chmod(stat.S_IMODE(mode(target)))
        for rel, temp in prepared:
            target = checked_path(repo, rel)
            existed = mode(target) is not None
            applied.append((target, temp, existed))
            if existed:
                os.replace(target, temp / "old")
            if mode(temp / "new") is not None:
                os.replace(temp / "new", target)
    except (OSError, ProjectError, KeyboardInterrupt, TerminatedError):
        for target, temp, existed in reversed(applied):
            try:
                if existed and mode(temp / "old") is None:
                    continue
                if mode(target) is not None:
                    os.replace(target, temp / "new")
                if existed:
                    os.replace(temp / "old", target)
            except OSError:
                recovery.add(temp)
                print(f"! 无法恢复 {target}，备份留在 {temp}", file=sys.stderr)
        raise
    finally:
        signal.signal(signal.SIGTERM, prev_term)
        for _, temp in prepared:
            if temp not in recovery:
                try:
                    rmtree_force(temp)
                except OSError:
                    pass
        for parent in reversed(created):
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()


def selection(csv):
    names = set(csv.split(","))
    unknown = names - set(HARNESSES)
    if unknown:
        raise ProjectError(f"未知 harness：{', '.join(sorted(unknown)) or '（空）'}")
    return names


def install(repo, stage, dry, recommendation, locked, inventory):
    old = read_lock(repo, inventory)
    desired = json_object(stage / LOCK)
    previous = set(old.get("harnesses", {}))
    requested = set(desired["harnesses"])
    warn_codex_override(repo, requested)
    if not previous <= requested or (locked and previous != requested):
        raise ProjectError("预检期间 harness 记录有变化，请重试")
    old_records = record_paths(old) if old.get("version") == 1 else set()
    old_proofs = old.get("managed", {})
    proposed = record_paths(desired)
    if HOOKS & proposed:
        check_hook_targets(stage)
    managed = {}
    changes = {}
    vendor_mode = desired.get("vendor_mode") or "cas"
    old_vendor_mode = old.get("vendor_mode", "committed") if old else None
    vendor_target = checked_path(repo, VENDOR)
    old_vendor, _, old_tree = vendor_snapshot(vendor_target)
    new_vendor, new_files, new_tree = vendor_snapshot(stage / VENDOR)
    if new_tree != desired["vendor"]["tree"]:
        raise ProjectError("暂存 vendor 树哈希与生成的 lock 不一致")
    if old_vendor is not None:
        field, actual = ("integrity", old_vendor) if old.get("version") == 2 else ("tree", old_tree)
        if old.get("vendor", {}).get(field) != actual:
            raise ProjectError("vendor 内容已改动或来源不明，保留现有 vendor")
    if vendor_mode == "cas":
        need_vendor_update = (
            old_vendor != new_vendor
            or old_vendor_mode != "cas"
            or has_writable_files(vendor_target)
        )
        if need_vendor_update:
            if dry:
                changes[VENDOR] = stage / VENDOR
            else:
                cas_dir = ensure_cas_entry(stage / VENDOR, new_tree)
                changes[VENDOR] = CasHydrateSource(cas_dir)
        elif not dry:
            ensure_cas_entry(stage / VENDOR, new_tree)
    else:
        need_vendor_update = (
            old_vendor != new_vendor
            or old_vendor_mode == "cas"
            or has_readonly_files(vendor_target)
        )
        if need_vendor_update:
            changes[VENDOR] = stage / VENDOR
    for path in sorted(proposed):
        target = checked_path(repo, path)
        prior = old_proofs.get(path)
        if path in HOOKS:
            proof, data = install_hooks(repo, stage, path, prior, path in old_records)
            if data is not None:
                changes[path] = data
        elif path == AGENT_INSTRUCTIONS:
            proof, data = install_instructions(repo, target, prior)
            if data is not None:
                changes[path] = data
        else:
            staged = stage / path
            if path == CLAUDE_ROUTE_RULE:
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(ROUTE_INSTRUCTIONS)
            proof = file_state(staged)
            if proof is None:
                raise ProjectError(f"暂存投影缺少入口：{path}")
            if proof["kind"] == "symlink" and not (staged / "SKILL.md").is_file():
                raise ProjectError(f"暂存 skill 链接已损坏：{path}")
            if mode(target) is not None:
                try:
                    current = file_state(target)
                except ProjectError:
                    current = MISSING
                legacy_owned = path in old_records and (
                    current == proof or (old_vendor is not None and current == v1_agent_state(repo, path))
                )
                if current != prior and not legacy_owned:
                    if path.startswith(".agents/") and path != ".agents/skills/route" and not prior:
                        print(f"! 保留项目已有入口：{path}", file=sys.stderr)
                        continue
                    raise ProjectError(f"项目入口冲突或已改动，保留原文件：{path}")
                if current != proof:
                    changes[path] = staged
            else:
                changes[path] = staged
        managed[path] = proof
    if "cursor" in desired["harnesses"] and "cursor" in old.get("harnesses", {}):
        cursor_dir = checked_path(repo, ".cursor/skills/sentinel").parent
        if cursor_dir.is_dir():
            for target in cursor_dir.iterdir():
                if not target.is_symlink():
                    continue
                link_target = os.readlink(target)
                shared = managed.get(f".agents/skills/{target.name}", {})
                match = VENDOR_SKILL_TARGET_RE.fullmatch(link_target)
                if (shared.get("kind") == "symlink" and link_target == shared["target"]) or (
                    match and match.group("name") == target.name
                ):
                    changes[f".cursor/skills/{target.name}"] = None
            if any(f".cursor/skills/{target.name}" not in changes for target in cursor_dir.iterdir()):
                print("! .cursor/skills 里还有非 jstack 的入口", file=sys.stderr)
    desired["recommended"] = {}
    if recommendation == "with-pi-recommended" and "pi" not in desired["harnesses"]:
        raise ProjectError("--with-pi-recommended 需要安装 Pi 项目投影")
    if "pi" in desired["harnesses"]:
        observed, proof, data = install_pi(repo, stage, recommendation, old_proofs.get(PI_SETTINGS))
        if observed.get("source"):
            desired["recommended"]["pi"] = {
                "source": observed["source"], "version": observed["version"], "scope": "project", "config": PI_SETTINGS,
            }
        if proof:
            desired["harnesses"]["pi"]["records"].append(PI_SETTINGS)
            managed[PI_SETTINGS] = proof
        if data is not MISSING:
            changes[PI_SETTINGS] = data
    removed = set(old_proofs) - set(managed)
    if recommendation == "no-pi-recommended":
        removed.discard(PI_SETTINGS)
    if desired.get("entry_mode") == "minimal":
        for path in sorted(removed):
            if NON_ROUTE_SKILL_RE.fullmatch(path) and old_proofs.get(path, {}).get("kind") == "symlink":
                verify_record(repo, path, old_proofs[path])
                changes[path] = None
                removed.discard(path)
        if old.get("version") == 1:
            for path in sorted(old_records - set(managed)):
                if not NON_ROUTE_SKILL_RE.fullmatch(path):
                    continue
                target = checked_path(repo, path)
                current = file_state(target)
                if current and current["kind"] == "symlink":
                    match = VENDOR_SKILL_TARGET_RE.fullmatch(current["target"])
                    if match and match.group("name") == target.name:
                        changes[path] = None
    if removed:
        raise ProjectError("更新会丢失已记录的入口，先退役对应 harness")
    for harness in desired["harnesses"].values():
        harness["records"] = [path for path in harness["records"] if path in managed]
    desired["vendor"]["integrity"] = new_vendor
    desired["managed"] = managed
    if vendor_mode == "cas":
        check_paths = {LOCK, *managed}
    else:
        check_paths = {LOCK, *managed, *(f"{VENDOR}/{path}" for path in new_files)}
    if desired["recommended"]:
        check_paths.add(PI_SETTINGS)
    git_ignored(
        repo,
        check_paths,
        vendor_mode=vendor_mode,
        ignore_vendor_exclude=(vendor_mode == "committed" and old_vendor_mode == "cas"),
    )
    lock_data = encoded(desired)
    if not old or (repo / LOCK).read_bytes() != lock_data:
        changes[LOCK] = lock_data
    apply_changes(repo, changes, dry)
    if not dry:
        if vendor_mode == "cas":
            ensure_vendor_excluded(repo)
        elif old_vendor_mode == "cas":
            remove_vendor_exclude_if_unused(repo)
            git_ignored(repo, check_paths, vendor_mode="committed")


def uninstall(repo, dry, csv, inventory):
    old = read_lock(repo, inventory)
    if not old:
        print("没有项目级安装记录。")
        return
    if old["version"] != 2:
        raise ProjectError("旧 lock 未记录入口所有权；请先重新运行项目级 install")
    installed = set(old["harnesses"])
    retiring = selection(csv) if csv else installed
    if retiring - installed:
        raise ProjectError("未安装的 harness：" + ", ".join(sorted(retiring - installed)))
    changes = {}
    remaining = copy.deepcopy(old)
    for name in retiring:
        del remaining["harnesses"][name]
    keep = record_paths(remaining)
    for path, proof in sorted(old["managed"].items()):
        verify_record(repo, path, proof)
        if path in keep:
            continue
        if proof["kind"] in {"hooks", "package"}:
            changes[path] = remove_shared(repo, path, proof)
        elif proof["kind"] == "instructions":
            target = checked_path(repo, path)
            before, after = split_instructions(target, instructions_content(target), proof)
            changes[path] = before + after if before or after or not proof["created_file"] else None
        else:
            changes[path] = None
        del remaining["managed"][path]
    if "pi" in retiring:
        remaining.get("recommended", {}).pop("pi", None)
    if remaining["harnesses"]:
        changes[LOCK] = encoded(remaining)
    else:
        integrity, _, _ = vendor_snapshot(checked_path(repo, VENDOR))
        if integrity is not None and integrity == old["vendor"].get("integrity"):
            changes[VENDOR] = None
        elif integrity is not None:
            print("! vendor 内容已改动，保留现有 vendor。", file=sys.stderr)
        changes[LOCK] = None
    apply_changes(repo, changes, dry)
    if not dry:
        if not remaining["harnesses"] and old.get("vendor_mode") == "cas":
            remove_vendor_exclude_if_unused(repo)
        print("✓ 已退役项目投影：" + ", ".join(name for name in HARNESSES if name in retiring))


def _stage_vendor_from_source(source_root: Path, dest: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {n for n in names if n in ("node_modules", "__pycache__", ".DS_Store") or n.endswith(".pyc")}

    (dest / "plugins").mkdir(parents=True, exist_ok=True)
    for plugin in ("pstack", "spec", "flow"):
        src_p = source_root / "plugins" / plugin
        if not src_p.is_dir():
            raise ProjectError(f"当前 jstack 缺少构建产物 plugins/{plugin}，请先运行 ./jstack build")
        shutil.copytree(src_p, dest / "plugins" / plugin, symlinks=True, ignore=_ignore)
    marketplace = source_root / ".claude-plugin/marketplace.json"
    if not marketplace.is_file():
        raise ProjectError("当前 jstack 缺少 .claude-plugin/marketplace.json")
    (dest / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(marketplace, dest / ".claude-plugin/marketplace.json")


def hydrate(repo: Path, source_root: Path, dry: bool, inventory) -> None:
    lock = read_lock(repo, inventory)
    if not lock:
        raise ProjectError("缺少 .jstack/lock.json，请先运行 jstack install --scope project")
    expected_tree = lock.get("vendor", {}).get("tree", "")
    if not isinstance(expected_tree, str) or not SHA256.fullmatch(expected_tree):
        raise ProjectError(f"{LOCK} 缺少有效的 vendor.tree 摘要")
    vendor_mode = lock.get("vendor_mode", "committed")
    cas_dir = cas_root() / expected_tree
    have_valid_cas = False
    if cas_dir.is_dir():
        _, _, cas_tree = vendor_snapshot(cas_dir)
        have_valid_cas = cas_tree == expected_tree and not has_writable_files(cas_dir)
    if not have_valid_cas:
        with tempfile.TemporaryDirectory(prefix="jstack-hydrate-src-") as tmp_dir:
            staged = Path(tmp_dir) / "vendor"
            _stage_vendor_from_source(source_root, staged)
            _, _, built_tree = vendor_snapshot(staged)
            if built_tree != expected_tree:
                raise ProjectError(
                    f"CAS 缓存缺失 {expected_tree[:12]}，且当前 jstack 构建产物不匹配（{built_tree[:12]}）；"
                    f"请先运行 jstack refresh --repo {repo}"
                )
            if not dry:
                cas_dir = ensure_cas_entry(staged, expected_tree)
                have_valid_cas = True

    vendor_target = checked_path(repo, VENDOR)
    cur_integrity, _, cur_tree = vendor_snapshot(vendor_target)
    if cur_tree == expected_tree and not has_writable_files(vendor_target):
        if lock.get("version") == 2 and cur_integrity != lock.get("vendor", {}).get("integrity"):
            raise ProjectError("vendor 完整性指纹与 lock 不一致")
        if not dry and vendor_mode == "cas":
            ensure_vendor_excluded(repo)
        print(f"✓ .jstack/vendor 已是最新只读水合状态（{expected_tree[:12]}）")
        return

    if cur_tree is not None and cur_tree != expected_tree:
        prior_cas = cas_root() / cur_tree
        prior_ok = prior_cas.is_dir() and vendor_snapshot(prior_cas)[2] == cur_tree and not has_writable_files(vendor_target)
        if not prior_ok:
            raise ProjectError(
                "vendor 内容与 lock 及本地 CAS 均不一致，拒绝覆盖；"
                "确认无本地改动后可删除 .jstack/vendor 再运行 jstack hydrate"
            )

    if dry:
        print(f"  水合 .jstack/vendor <- CAS {expected_tree[:12]}（{'就地构建' if not have_valid_cas else '命中缓存'}）")
        if vendor_mode == "cas":
            print(f"  写入 <git-common-dir>/info/exclude：{VENDOR_EXCLUDE_ENTRY}")
        print("（--dry-run，项目目录未改动）")
        return

    jstack_dir = vendor_target.parent
    jstack_dir.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".jstack-hydrate-", dir=jstack_dir))
    old_saved = None
    try:
        link_kind = hydrate_vendor_dir(cas_dir, temp / "new", read_only=True)
        _, _, hydrated_tree = vendor_snapshot(temp / "new")
        if hydrated_tree != expected_tree:
            raise ProjectError(f"水合校验失败：{hydrated_tree} != {expected_tree}")
        if mode(vendor_target) is not None:
            old_saved = temp / "old"
            os.replace(vendor_target, old_saved)
        os.replace(temp / "new", vendor_target)
    except (OSError, ProjectError):
        if mode(vendor_target) is None and old_saved is not None and mode(old_saved) is not None:
            os.replace(old_saved, vendor_target)
        raise
    finally:
        rmtree_force(temp)

    if vendor_mode == "cas":
        ensure_vendor_excluded(repo)
    print(f"✓ 已水合只读 .jstack/vendor（{link_kind}，{expected_tree[:12]}）")


def migrate_cas(repo: Path, dry: bool, inventory) -> None:
    lock = read_lock(repo, inventory)
    if not lock:
        raise ProjectError("缺少 .jstack/lock.json，无法迁移")
    if lock["version"] != 2:
        raise ProjectError("请先运行 jstack refresh --repo . 升级到 v2 lock 后再迁移 cas")

    expected_tree = lock.get("vendor", {}).get("tree", "")
    vendor_target = checked_path(repo, VENDOR)
    integrity, _, tree = vendor_snapshot(vendor_target)
    if tree is None or tree != expected_tree or integrity != lock.get("vendor", {}).get("integrity"):
        raise ProjectError("当前 .jstack/vendor 与 lock 不一致，请先运行 jstack refresh 再 migrate-cas")

    for path, proof in sorted(lock["managed"].items()):
        verify_record(repo, path, proof)

    in_git = _git_common_dir(repo) is not None
    tracked_vendor = False
    if in_git:
        dirty = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain", "--", VENDOR],
            capture_output=True, text=True, check=True,
        )
        if dirty.stdout.strip():
            raise ProjectError(".jstack/vendor 在 Git 中有未提交改动，请先提交或还原后再 migrate-cas")
        tracked = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-z", "--", VENDOR],
            capture_output=True, check=True,
        )
        tracked_vendor = bool(tracked.stdout)

    if lock.get("vendor_mode") == "cas" and not tracked_vendor and not has_writable_files(vendor_target):
        if not dry:
            ensure_vendor_excluded(repo)
        print(f"✓ 仓库已处于 cas 模式（{expected_tree[:12]}），无需迁移")
        return

    updated = copy.deepcopy(lock)
    updated["vendor_mode"] = "cas"
    if "entry_mode" not in updated:
        updated["entry_mode"] = (
            "full" if any(NON_ROUTE_SKILL_RE.fullmatch(p) for p in record_paths(updated)) else "minimal"
        )
    changes = {}
    if AGENT_INSTRUCTIONS in updated["managed"]:
        proof, data = install_instructions(repo, checked_path(repo, AGENT_INSTRUCTIONS), updated["managed"][AGENT_INSTRUCTIONS])
        updated["managed"][AGENT_INSTRUCTIONS] = proof
        if data is not None:
            changes[AGENT_INSTRUCTIONS] = data
    if CLAUDE_ROUTE_RULE in updated["managed"]:
        if checked_path(repo, CLAUDE_ROUTE_RULE).read_bytes() != ROUTE_INSTRUCTIONS:
            changes[CLAUDE_ROUTE_RULE] = ROUTE_INSTRUCTIONS
        updated["managed"][CLAUDE_ROUTE_RULE] = {
            "kind": "file",
            "sha256": digest(ROUTE_INSTRUCTIONS),
            "executable": False,
        }

    recommended = updated.get("recommended", {}).get("pi", {})
    check_paths = {LOCK, *updated["managed"]}
    if recommended.get("source") or PI_SETTINGS in updated["managed"]:
        check_paths.add(PI_SETTINGS)
    git_ignored(repo, check_paths, vendor_mode="cas")

    if dry:
        print(f"  写入 CAS 缓存：{cas_root() / expected_tree}")
        if tracked_vendor:
            print(f"  从 Git 索引移除跟踪（保留文件）：git rm -r --cached {VENDOR}")
        if in_git:
            print(f"  写入 <git-common-dir>/info/exclude：{VENDOR_EXCLUDE_ENTRY}")
        print(f"  只读水合 {VENDOR}（0444/0555 硬链）")
        for rel in changes:
            print(f"  更新 {rel}")
        print(f"  更新 {LOCK}（vendor_mode = cas）")
        print("（--dry-run，项目目录与 Git 索引未改动）")
        return

    cas_dir = ensure_cas_entry(vendor_target, expected_tree)
    if tracked_vendor:
        subprocess.run(["git", "-C", str(repo), "rm", "-rq", "--cached", "--", VENDOR], check=True)
    ensure_vendor_excluded(repo)
    changes[VENDOR] = CasHydrateSource(cas_dir)
    changes[LOCK] = encoded(updated)
    apply_changes(repo, changes, dry=False)
    print(f"✓ 已迁移至 cas 瘦锁模式（{expected_tree[:12]}）；请提交 {LOCK} 与索引移除变更")


def check_source_commit(lock, source):
    jstack = lock.get("jstack", {})
    if not isinstance(jstack, dict):
        raise ProjectError("lock 的 jstack 来源记录无效")
    if "commit" not in jstack:
        return
    commit = jstack["commit"]
    if not isinstance(commit, str) or not re.fullmatch(r"[a-fA-F0-9]{7,64}", commit):
        raise ProjectError("lock 的 jstack.commit 必须是 Git 提交 SHA")
    git = ["git", "-C", str(source)]
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    root = subprocess.run([*git, "rev-parse", "--show-toplevel"], capture_output=True, env=env)
    if root.returncode != 0 or Path(os.fsdecode(root.stdout.rstrip(b"\n"))) != source:
        raise ProjectError(f"无法验证 jstack.commit {commit}：当前 JStack 安装源没有 Git 历史")
    resolved = subprocess.run([*git, "rev-parse", f"--disambiguate={commit}"], capture_output=True, env=env)
    objects = resolved.stdout.decode("ascii").splitlines()
    if resolved.returncode or len(objects) != 1:
        raise ProjectError(f"无法验证 jstack.commit {commit}：当前 JStack 安装源的 Git 历史里找不到该提交")
    result = subprocess.run([*git, "cat-file", "-t", objects[0]], capture_output=True, env=env)
    if result.returncode or result.stdout.strip() != b"commit":
        raise ProjectError(f"无法验证 jstack.commit {commit}：Git 对象不是提交")


def doctor(repo, source, inventory):
    lock = read_lock(repo, inventory)
    if not lock:
        return
    warn_codex_override(repo, lock.get("harnesses", {}))
    version = lock["version"]
    vendor_mode = lock.get("vendor_mode", "committed")
    expected_tree = lock.get("vendor", {}).get("tree")
    vendor_dir = checked_path(repo, VENDOR)
    integrity, files, tree = vendor_snapshot(vendor_dir)
    if tree is None:
        if vendor_mode == "cas":
            raise ProjectError(f"vendor 尚未水合（.jstack/vendor 缺失）；请运行 jstack hydrate --repo {repo}")
        raise ProjectError("vendor 树哈希与 lock 不一致")
    if tree != expected_tree:
        raise ProjectError("vendor 树哈希与 lock 不一致")
    if version == 2 and integrity != lock["vendor"].get("integrity"):
        raise ProjectError("vendor 完整性指纹与 lock 不一致")
    if version == 2 and HOOKS & set(lock["managed"]):
        check_hook_targets(repo)
    problems = []
    if vendor_mode == "cas":
        if has_writable_files(vendor_dir):
            problems.append(f"水合目录 {VENDOR} 存在可写文件（应为只读 0444/0555）；请运行 jstack hydrate --repo {repo}")
        cas_dir = cas_root() / str(expected_tree)
        if not cas_dir.is_dir():
            problems.append(f"CAS 缓存缺失：{cas_dir}（请运行 jstack hydrate --repo {repo}）")
        else:
            _, _, cas_tree = vendor_snapshot(cas_dir)
            if cas_tree != expected_tree or has_writable_files(cas_dir):
                problems.append(f"CAS 缓存损坏或存在可写文件：{cas_dir}（请运行 jstack hydrate --repo {repo}）")
        exclude_path = git_common_exclude_path(repo)
        if exclude_path is not None:
            lines = [line.strip() for line in exclude_path.read_text(encoding="utf-8").splitlines()] if exclude_path.is_file() else []
            ignored_probe = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", VENDOR], capture_output=True)
            if VENDOR_EXCLUDE_ENTRY not in lines or ignored_probe.returncode != 0:
                problems.append(f"cas 模式下 {VENDOR} 未被 <git-common-dir>/info/exclude 忽略（请运行 jstack hydrate --repo {repo}）")
            tracked_probe = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--", VENDOR], capture_output=True)
            if tracked_probe.returncode == 0 and tracked_probe.stdout:
                problems.append(f"cas 模式下 Git 索引仍跟踪 {VENDOR}（请运行 jstack migrate-cas --repo {repo}）")
    for path in sorted(record_paths(lock)):
        try:
            if version == 2:
                verify_record(repo, path, lock["managed"][path])
            elif path != PI_SETTINGS and not checked_path(repo, path).exists():
                raise ProjectError(f"lock 记录的安装入口不存在：{path}")
        except ProjectError as exc:
            problems.append(str(exc))
    if "codex" in lock.get("harnesses", {}):
        try:
            check_codex_commands(repo, json_object(checked_path(repo, CODEX_HOOKS), optional=True))
        except ProjectError as exc:
            problems.append(str(exc))
    if version == 2 and lock.get("entry_mode") == "full":
        for name, harness in lock.get("harnesses", {}).items():
            recorded = set(harness.get("records", []))
            for path in sorted(inventory[name]):
                if "/skills/" not in path or path in recorded:
                    continue
                if name == "claude-code" or mode(checked_path(repo, path)) is None:
                    problems.append(f"full 入口模式缺少 {name} 入口：{path}")
    recommended = lock.get("recommended", {}).get("pi", {})
    if recommended.get("source"):
        try:
            json_object(checked_path(repo, PI_SETTINGS))
            observed = pi_recommended(repo)
            if not observed.get("source") or (version == 2 and observed["source"] != recommended["source"]):
                raise ProjectError(f"{PI_SETTINGS} 的 Pi 推荐包来源与 lock 不一致")
        except ProjectError as exc:
            problems.append(str(exc))
    if vendor_mode == "cas":
        check_paths = {LOCK, *(record_paths(lock) - {PI_SETTINGS})}
    else:
        check_paths = {LOCK, *(record_paths(lock) - {PI_SETTINGS}), *(f"{VENDOR}/{path}" for path in files)}
    if recommended.get("source") or PI_SETTINGS in lock.get("managed", {}):
        check_paths.add(PI_SETTINGS)
    git_ignored(repo, check_paths, vendor_mode=vendor_mode)
    try:
        check_source_commit(lock, source)
    except ProjectError as exc:
        problems.append(str(exc))
    if problems:
        raise ProjectError("\n! ".join(problems))


def main():
    raw_inventory, action, raw_repo, *args = sys.argv[1:]
    inventory = {name: set() for name in HARNESSES}
    for record in raw_inventory.splitlines():
        name, path = record.split("\t", 1)
        inventory[name].add(path)
    candidate = Path(raw_repo)
    if candidate.is_symlink():
        raise ProjectError(f"项目目录不能是符号链接：{candidate}")
    repo = candidate.resolve(strict=True)
    if not repo.is_dir():
        raise ProjectError(f"--repo 不是目录：{repo}")
    if action == "doctor":
        doctor(repo, Path(args[0]), inventory)
        return
    git_root = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if git_root.returncode == 0 and Path(git_root.stdout.rstrip("\n")).resolve() != repo:
        raise ProjectError(f"--repo 必须指向 Git 工作树根目录：{git_root.stdout.rstrip()}")
    if action == "entry-mode":
        lock = read_lock(repo, inventory)
        if not lock:
            print("minimal")
        elif "entry_mode" in lock:
            print(lock["entry_mode"])
        elif any(NON_ROUTE_SKILL_RE.fullmatch(path) for path in record_paths(lock)):
            print("full")
        else:
            print("minimal")
        return
    if action == "vendor-mode":
        lock = read_lock(repo, inventory)
        if not lock:
            print("cas")
        else:
            print(lock.get("vendor_mode") or "committed")
        return
    if action == "select":
        names = set(read_lock(repo, inventory).get("harnesses", {}))
        if args[1] == "1":
            if not names:
                raise ProjectError("没有可刷新的项目安装，请先运行 jstack install --scope project")
        else:
            names |= selection(args[0])
        print(" ".join(name for name in HARNESSES if name in names))
        return
    fd = os.open(repo, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if action == "install":
            stage, dry, recommendation, locked = args
            install(repo, Path(stage), dry == "1", recommendation, locked == "1", inventory)
        elif action == "uninstall":
            dry, csv = args
            uninstall(repo, dry == "1", csv, inventory)
        elif action == "hydrate":
            source_root, dry = args
            hydrate(repo, Path(source_root), dry == "1", inventory)
        elif action == "migrate-cas":
            dry = args[0]
            migrate_cas(repo, dry == "1", inventory)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except TerminatedError as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        sys.exit(128 + signal.SIGTERM)
    except (ProjectError, OSError, KeyError, TypeError, ValueError) as exc:
        print(f"jstack: {exc}", file=sys.stderr)
        sys.exit(1)
