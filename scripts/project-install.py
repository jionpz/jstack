from __future__ import annotations

import argparse, copy, fcntl, hashlib, io, json, os, re, shlex, shutil, signal, stat, subprocess, sys, tarfile, tempfile
from pathlib import Path

PLUGINS = ("pstack", "spec", "flow")
HARNESSES = ("claude-code", "pi", "omp", "cursor", "codex", "opencode")
ENTRY_MODES, VENDOR_MODES = ("minimal", "full"), ("cas", "flow", "committed")
ENTRY_SKILLS = {
    "minimal": {"flow": ("route",)},
    "full": {
        "flow": ("route", "verify", "archive"),
        "pstack": ("poteto-mode", "interrogate", "tdd", "blast-radius", "why", "how", "figure-it-out"),
        "spec": ("grill-with-docs", "grilling", "domain-modeling", "to-spec", "to-tickets", "wayfinder", "handoff", "setup-matt-pocock-skills"),
    },
}
HARNESS_SPECS = {
    "claude-code": {"skills_dir": ".claude/skills", "instructions": ".claude/rules/jstack-route.md", "agents_dir": ".claude/agents", "agent_ext": ".md", "mcp_file": ".mcp.json", "settings_file": ".claude/settings.json", "mcp_env": "${VAR}"},
    "pi": {"skills_dir": ".agents/skills", "instructions": "AGENTS.md", "agents_dir": ".agents/agents", "agent_ext": ".md", "mcp_file": None, "settings_file": ".pi/settings.json", "mcp_env": ""},
    "omp": {"skills_dir": ".agents/skills", "instructions": "AGENTS.md", "agents_dir": ".omp/agents", "agent_ext": ".md", "mcp_file": None, "settings_file": None, "mcp_env": ""},
    "cursor": {"skills_dir": ".agents/skills", "instructions": "AGENTS.md", "agents_dir": ".cursor/agents", "agent_ext": ".md", "mcp_file": ".cursor/mcp.json", "settings_file": None, "mcp_env": "${env:VAR}"},
    "codex": {"skills_dir": ".agents/skills", "instructions": "AGENTS.md", "agents_dir": ".codex/agents", "agent_ext": ".toml", "mcp_file": None, "settings_file": None, "mcp_env": ""},
    "opencode": {"skills_dir": ".agents/skills", "instructions": "AGENTS.md", "mcp_file": None, "settings_file": None},
}
LEGACY_RECORDS = {
    "claude-code": {".claude/settings.json"},
    "pi": {".pi/extensions/jstack-flow-gates.ts"},
    "omp": {".omp/extensions/jstack-flow-gates.ts"},
    "cursor": {".cursor/hooks.json"},
    "codex": {".codex/hooks.json"},
    "opencode": set(),
}
LEGACY_EXTENSIONS = {".pi/extensions/jstack-flow-gates.ts", ".omp/extensions/jstack-flow-gates.ts"}
MCP_FILES = {".mcp.json", ".cursor/mcp.json"}
AGENTS = ("poteto-agent", "comment-sicko")
NON_ROUTE_SKILL_RE = re.compile(r"\.(?:claude|agents)/skills/(?!route$)[^/]+")
VENDOR_SKILL_TARGET_RE = re.compile(r"\.\./\.\./\.jstack/vendor/plugins/(pstack|spec|flow)/skills/(?:engineering/|productivity/)?(?P<name>[^/]+)")
LOCK, VENDOR, PI_SETTINGS, AGENT_INSTRUCTIONS = ".jstack/lock.json", ".jstack/vendor", ".pi/settings.json", "AGENTS.md"
CLAUDE_ROUTE_RULE, ROUTE_SKILL, VENDOR_EXCLUDE_ENTRY = ".claude/rules/jstack-route.md", ".jstack/vendor/plugins/flow/skills/route/SKILL.md", "/.jstack/vendor/"
FLOW_VENDOR_SUBPATH = "plugins/flow"
FLOW_VENDOR_EXCLUDES = ("/.jstack/vendor/.claude-plugin/", "/.jstack/vendor/plugins/pstack/", "/.jstack/vendor/plugins/spec/")
ALL_VENDOR_EXCLUDES = {VENDOR_EXCLUDE_ENTRY, *FLOW_VENDOR_EXCLUDES}
ROUTE_INSTRUCTIONS = (
    "## JStack workflow\n\nFor code changes, reviews, debugging, or questions about this repository, "
    f"load its `route` skill first (or read `{ROUTE_SKILL}`), then use the installed `spec` and `pstack` skills directly. "
    "If `.jstack/vendor/` is missing or unhydrated, run `jstack hydrate`; without `jstack`, first read this repo's `AGENTS.md`/`CLAUDE.md` and `.jstack/config.json` `domain_docs` (conventions, glossary, ADRs) and reuse existing mechanisms, then make the minimal compliant change, verify checks, and stop at PR-ready.\n\n"
    "Skip routing for ordinary conversation or an explicit other workflow entry, while always keeping the repo delivery boundary: "
    "verify on the real surface and never merge, enable auto-merge, or push to the default branch unless explicitly named in the current message.\n"
).encode("utf-8")
ROUTE_BLOCK_START, ROUTE_BLOCK_END = b"<!-- BEGIN jstack:route -->", b"<!-- END jstack:route -->"
ROUTE_MARKERS = re.compile(rb"^(?:\A\xef\xbb\xbf)?(?P<marker>" + ROUTE_BLOCK_START + rb"|" + ROUTE_BLOCK_END + rb")(?=\r?$)", re.MULTILINE)
INSTRUCTIONS_HEADER = re.compile(rb"\A(?:\xef\xbb\xbf)?(?:---[ \t]*\r?\n(?:[^\r\n]*\r?\n)*?(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z))?")
FIRST_TITLE = re.compile(rb"(?:[ \t]*\r?\n)* {0,3}#(?:[ \t]+[^\r\n]*)?(?:\r?\n|\Z)")
HOOKS, CODEX_HOOKS, CURSOR_HOOKS = {".claude/settings.json", ".cursor/hooks.json", ".codex/hooks.json"}, ".codex/hooks.json", ".cursor/hooks.json"
FLOW = ".jstack/vendor/plugins/flow"
LEGACY_CODEX = re.compile(r'^"(?P<root>/[^"]+)/' + re.escape(FLOW) + r'"/hooks/(?P<script>prompt|guard|stop)\.sh$')
ABSOLUTE_FLOW = re.compile(r'(?<![\w$}])/[^\n";]*?/\.jstack/vendor/plugins/flow')
PI_SOURCE, SHA256 = re.compile(r"npm:@tintinweb/pi-subagents@\d+\.\d+\.\d+(?:[-+][\w.+-]+)?"), re.compile(r"[0-9a-f]{64}")
# Stop is recognized only for validating and retiring earlier installation records.
OWNED_HOOK_EVENTS = {"prompt": (("UserPromptSubmit", {}, "beforeSubmitPrompt"),), "stop": (("Stop", {}, "stop"),)}
LEGACY_GUARD_TARGETS = {
    ".claude/settings.json": (("PreToolUse", {"matcher": "Bash"}), ("PreToolUse", {"matcher": "Write|Edit|MultiEdit|NotebookEdit"})),
    ".cursor/hooks.json": (("beforeShellExecution", {}), ("preToolUse", {})),
    ".codex/hooks.json": (("PreToolUse", {"matcher": "Bash"}), ("PreToolUse", {"matcher": "apply_patch"})),
}
PI_REC_SOURCE, PI_REC_PKG, PI_REC_VER = "npm:@tintinweb/pi-subagents@0.23.2", "@tintinweb/pi-subagents", "0.23.2"
PI_PKG_RE = re.compile(r"^npm:@tintinweb/pi-subagents(?:@([^\s]+))?$")
JSTACK_ORIGINS = {"https://github.com/jionpz/jstack", "https://github.com/jionpz/jstack.git", "git@github.com:jionpz/jstack.git", "ssh://git@github.com/jionpz/jstack.git"}
MISSING = object()

class ProjectError(Exception): pass
class TerminatedError(BaseException): pass
def _raise_terminated(signum, frame): raise TerminatedError(f"收到信号 {signum}")
def digest(data): return hashlib.sha256(data).hexdigest()
def encoded(value, *, canonical=False): return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode() if canonical else (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
def fingerprint(value): return digest(encoded(value, canonical=True))
def shared_config_proof(kind, fragments, **history): return {"kind": kind, "sha256": fingerprint(fragments), "fragments": fragments, **history}
def command_for(handler): return handler.get("command", "") if isinstance(handler, dict) and isinstance(handler.get("command"), str) else ""
def legacy_guard_fragment(path, fragment): return "/guard.sh" in command_for(fragment[2]) and (fragment[0], fragment[1]) in LEGACY_GUARD_TARGETS.get(path, ())
def record_paths(lock): return {p for h in lock.get("harnesses", {}).values() for p in h.get("records", [])}
def mode(path):
    try: return path.lstat().st_mode
    except FileNotFoundError: return None
def _walk_flat(root: Path):
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in list(dirs):
            if (Path(directory) / name).is_symlink(): dirs.remove(name); names.append(name)
        yield Path(directory), dirs, names
def _git(repo: Path, *args: str, input_bytes: bytes | None = None, check: bool = False, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], input=input_bytes, env=env, capture_output=True, check=check)

def checked_path(root, rel):
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts or Path(rel).as_posix() != rel:
        raise ProjectError(f"lock 路径无效：{rel}")
    parent = root
    for part in parts[:-1]:
        parent /= part
        kind = mode(parent)
        if kind is not None and not stat.S_ISDIR(kind): raise ProjectError(f"项目入口的父路径必须是普通目录：{parent}")
    return root / rel

def file_state(path):
    kind = mode(path)
    if kind is None: return None
    if stat.S_ISLNK(kind): return {"kind": "symlink", "target": os.readlink(path)}
    if stat.S_ISREG(kind): return {"kind": "file", "sha256": digest(path.read_bytes()), "executable": bool(kind & stat.S_IXUSR)}
    raise ProjectError(f"需要普通文件或入口链接：{path}")

def json_object(path, *, optional=False):
    kind = mode(path)
    if kind is None and optional: return {}
    if kind is None or not stat.S_ISREG(kind): raise ProjectError(f"需要普通 JSON 文件：{path}")
    def unique_pairs(pairs):
        fields = {}
        for k, v in pairs:
            if k in fields: raise ValueError(f"重复的键 {k!r}")
            fields[k] = v
        return fields
    try: value = json.loads(path.read_bytes(), object_pairs_hook=unique_pairs)
    except (UnicodeError, ValueError) as exc: raise ProjectError(f"JSON 无效：{path}（{exc}）") from exc
    if not isinstance(value, dict): raise ProjectError(f"需要 JSON 对象：{path}")
    return value

def atomic_write_bytes(path: Path, data: bytes, *, default_mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cur_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else default_mode
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as h: h.write(data); h.flush(); os.fsync(h.fileno())
        if cur_mode is not None: tmp_path.chmod(cur_mode)
        os.replace(tmp_path, path)
    except BaseException:
        try: tmp_path.unlink()
        except OSError: pass
        raise

def harness_records(harness: str, entry_mode: str) -> list[str]:
    spec = HARNESS_SPECS[harness]
    recs = [f"{spec['skills_dir']}/{s}" for p in PLUGINS for s in ENTRY_SKILLS[entry_mode].get(p, ())]
    recs.append(spec["instructions"])
    if "agents_dir" not in spec: return recs
    return recs + [f"{spec['agents_dir']}/{a}{spec['agent_ext']}" for a in AGENTS]

def full_inventory() -> dict[str, set[str]]:
    inv = {h: set(harness_records(h, "full")) | LEGACY_RECORDS[h] for h in HARNESSES}
    inv["pi"].add(PI_SETTINGS)
    return inv

def _repo_capabilities(repo: Path, source_root: Path | None = None) -> dict[str, list[dict[str, object]]]:
    cfg_p = (source_root or Path(__file__).resolve().parent.parent) / "src/flow/skills/route/config.py"
    if not cfg_p.is_file() or not (repo / ".jstack/config.json").is_file():
        return {k: [] for k in ("skills", "agents", "mcp", "settings")}
    import importlib.util  # noqa: PLC0415
    spec = importlib.util.spec_from_file_location("_jstack_route_config", cfg_p)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    try: return mod.capabilities_settings(repo)
    except ValueError as exc: raise ProjectError(str(exc)) from exc

def _capability_plan(harnesses: list[str], caps: dict[str, list[dict[str, object]]]) -> dict[str, object]:
    c_skills: dict[str, str] = {}
    c_agents: dict[str, tuple[str, str, str]] = {}
    mcp_srv: dict[str, dict[str, dict[str, object]]] = {}
    m_set: dict[str, dict[str, object]] = {}
    h_extra: dict[str, set[str]] = {h: set() for h in HARNESSES}
    records: list[dict[str, object]] = []
    unsup: list[tuple[str, str, str]] = []
    for c in caps.get("skills", []):
        ths = [h for h in harnesses if not c.get("harnesses") or h in c["harnesses"]]  # type: ignore[operator]
        paths: list[str] = []
        if c["enabled"]:
            for h in ths:
                p = f"{HARNESS_SPECS[h]['skills_dir']}/{c['id']}"
                h_extra[h].add(p); c_skills[p] = str(c["source"])
                if p not in paths: paths.append(p)
        records.append({"id": c["id"], "kind": "skill", "source": c["source"], "scope": "project", "enabled": c["enabled"], "harnesses": ths, "paths": paths, "unsupported": []})
    for c in caps.get("agents", []):
        ths = [h for h in harnesses if not c.get("harnesses") or h in c["harnesses"]]  # type: ignore[operator]
        paths, unsupported_agents = [], []
        if c["enabled"]:
            for h in ths:
                sp = HARNESS_SPECS[h]
                if "agents_dir" not in sp:
                    unsupported_agents.append(h); unsup.append((str(c["id"]), "agent", h)); continue
                p = f"{sp['agents_dir']}/{c['id']}{sp['agent_ext']}"
                h_extra[h].add(p); c_agents[p] = (h, str(c["id"]), str(c["source"]))
                if p not in paths: paths.append(p)
        records.append({"id": c["id"], "kind": "agent", "source": c["source"], "scope": "project", "enabled": c["enabled"], "harnesses": [h for h in ths if h not in unsupported_agents], "paths": paths, "unsupported": unsupported_agents})
    for c in caps.get("mcp", []):
        ths = [h for h in harnesses if not c.get("harnesses") or h in c["harnesses"]]  # type: ignore[operator]
        paths, us, sup = [], [], []
        if c["enabled"]:
            for h in ths:
                sp = HARNESS_SPECS[h]; mf = sp["mcp_file"]
                if not mf: us.append(h); unsup.append((str(c["id"]), "mcp", h)); continue
                sup.append(h); h_extra[h].add(mf)
                sobj: dict[str, object] = {"command": c["command"], "args": list(c["args"])}  # type: ignore[arg-type]
                if c.get("env_refs"): sobj["env"] = {v: str(sp["mcp_env"]).replace("VAR", v) for v in c["env_refs"]}  # type: ignore[attr-defined]
                mcp_srv.setdefault(mf, {})[str(c["id"])] = sobj
                if mf not in paths: paths.append(mf)
        records.append({"id": c["id"], "kind": "mcp", "source": c["command"], "scope": "project", "enabled": c["enabled"], "harnesses": sup if c["enabled"] else ths, "paths": paths, "unsupported": us})
    for c in caps.get("settings", []):
        h = str(c["harness"])
        if h not in harnesses: continue
        sp = HARNESS_SPECS[h]; sf = sp["settings_file"]
        paths, us = [], []
        if c["enabled"]:
            if not sf: us.append(h); unsup.append((str(c["id"]), "settings", h))
            else:
                h_extra[h].add(sf); m_set.setdefault(sf, {})[str(c["key"])] = c["value"]; paths.append(sf)
        records.append({"id": c["id"], "kind": "settings", "source": f"{h}:{c['key']}", "scope": "project", "enabled": c["enabled"], "harnesses": [] if us else [h], "paths": paths, "unsupported": us})
    return {"skills": c_skills, "agents": c_agents, "mcp": mcp_srv, "settings": m_set, "extra": h_extra, "records": records, "unsupported": unsup}

def _lock_capability_maps(lock: dict[str, object]) -> tuple[dict[str, set[str]], dict[str, str], set[str]]:
    extra: dict[str, set[str]] = {h: set() for h in HARNESSES}
    custom_skills: dict[str, str] = {}
    cap_paths: set[str] = set()
    caps = lock.get("capabilities")
    if not isinstance(caps, list): return extra, custom_skills, cap_paths
    for c in caps:
        if not isinstance(c, dict): continue
        paths = [p for p in (c.get("paths") or []) if isinstance(p, str)]
        hs = [h for h in (c.get("harnesses") or []) if h in extra]
        cap_paths.update(paths)
        for p in paths:
            if c.get("kind") == "skill" and isinstance(c.get("source"), str): custom_skills[p] = str(c["source"])
            if p in MCP_FILES:
                for h in hs:
                    if HARNESS_SPECS[h]["mcp_file"] == p: extra[h].add(p)
            else:
                for h in hs: extra[h].add(p)
    return extra, custom_skills, cap_paths

def read_lock(repo, inventory):
    path = checked_path(repo, LOCK)
    lock = json_object(path, optional=True)
    if not lock and mode(path) is None: return lock
    ver, harnesses = lock.get("version"), lock.get("harnesses", {})
    if ver == 1: raise ProjectError("不支持的旧版 v1 lock（.jstack/lock.json）；请重新运行 ./jstack install --scope project 重新生成 v2 锁")
    if ver != 2 or not isinstance(harnesses, dict): raise ProjectError(f"无法识别 {LOCK} 的版本或 harness 记录")
    for k in ("vendor", "plugins", "recommended"):
        if not isinstance(lock.get(k, {}), dict): raise ProjectError(f"{LOCK} 的 {k} 必须是对象")
    if not isinstance(lock.get("recommended", {}).get("pi", {}), dict): raise ProjectError(f"{LOCK} 的 recommended.pi 必须是对象")
    extra_inv, custom_skills, _ = _lock_capability_maps(lock)
    for name, harness in harnesses.items():
        if name not in HARNESSES or not isinstance(harness, dict) or not isinstance(harness.get("records"), list): raise ProjectError(f"无效的 harness 记录：{name}")
        allowed = inventory[name] | extra_inv[name]
        for p in harness["records"]:
            if not isinstance(p, str): raise ProjectError(f"无效的 harness 路径：{p!r}")
            if p not in allowed: raise ProjectError(f"{name} 不能管理路径：{p}")
    entry_mode, vendor_mode = lock.get("entry_mode"), lock.get("vendor_mode")
    if entry_mode is not None and entry_mode not in ENTRY_MODES: raise ProjectError(f"{LOCK} 的 entry_mode 无效：{entry_mode!r}")
    if vendor_mode is not None and vendor_mode not in VENDOR_MODES: raise ProjectError(f"{LOCK} 的 vendor_mode 无效：{vendor_mode!r}")
    if "local_only" in lock and type(lock["local_only"]) is not bool: raise ProjectError(f"{LOCK} 的 local_only 必须是布尔值")
    managed = lock.get("managed")
    if not isinstance(managed, dict) or set(managed) != record_paths(lock): raise ProjectError(f"{LOCK} 的入口记录与所有权证明不一致")
    for p, proof in managed.items():
        if p in MCP_FILES: expected_kinds = {"mcp"}
        elif p in HOOKS: expected_kinds = {"hooks", "settings"}
        elif p == PI_SETTINGS: expected_kinds = {"package", "settings"}
        elif p == AGENT_INSTRUCTIONS: expected_kinds = {"instructions"}
        elif "/skills/" in p: expected_kinds = {"symlink"}
        else: expected_kinds = {"file"}
        if not isinstance(proof, dict) or proof.get("kind") not in expected_kinds: raise ProjectError(f"{p} 的所有权证明无效")
        validate_proof(p, proof, custom_skills=custom_skills)
    if entry_mode == "minimal":
        for p in record_paths(lock):
            if NON_ROUTE_SKILL_RE.fullmatch(p) and p not in custom_skills: raise ProjectError(f"minimal 入口模式不能记录额外 skill：{p}")
    return lock

def vendor_snapshot(root):
    current = mode(root)
    if current is None: return None, {}, None
    if not stat.S_ISDIR(current): raise ProjectError(f"vendor 必须是普通目录：{root}")
    files, directories = {}, []
    for directory, dirs, names in _walk_flat(root):
        directories.extend((directory / name).relative_to(root).as_posix() for name in dirs)
        for name in names:
            p = directory / name
            files[p.relative_to(root).as_posix()] = file_state(p)
    legacy = bytearray()
    for p in sorted(files, key=os.fsencode):
        proof = files[p]
        if proof["kind"] == "file" and Path(p).name != ".DS_Store" and "node_modules" not in Path(p).parts[:-1]:
            fn = os.fsencode(p)
            esc = b"\\" if b"\\" in fn or b"\n" in fn else b""
            legacy.extend(esc + proof["sha256"].encode() + b"  ./" + fn.replace(b"\\", b"\\\\").replace(b"\n", b"\\n") + b"\n")
    return fingerprint([sorted(directories), files]), files, digest(legacy)

class CasHydrateSource:
    def __init__(self, cas_dir: Path, *, writable_flow: bool = False) -> None:
        self.cas_dir, self.writable_flow = cas_dir, writable_flow

def cas_root():
    if os.environ.get("JSTACK_CAS_DIR"): return Path(os.environ["JSTACK_CAS_DIR"]).expanduser().resolve()
    xdg = os.environ.get("XDG_CACHE_HOME")
    return ((Path(xdg).expanduser() / "jstack/cas") if xdg else (Path.home() / ".cache/jstack/cas")).resolve()

def rmtree_force(path: Path):
    m = mode(path)
    if m is None: return
    if stat.S_ISLNK(m) or not stat.S_ISDIR(m): path.unlink(); return
    for directory, dirs, _ in _walk_flat(path):
        if (stat.S_IMODE(directory.lstat().st_mode) & 0o700) != 0o700: directory.chmod(0o700)
        for name in dirs:
            sub = directory / name
            if (stat.S_IMODE(sub.lstat().st_mode) & 0o700) != 0o700: sub.chmod(0o700)
    for directory, dirs, names in os.walk(path, topdown=False, followlinks=False):
        for name in names: (Path(directory) / name).unlink()
        for name in dirs:
            sub = Path(directory) / name
            if sub.is_symlink(): sub.unlink()
        Path(directory).rmdir()

def _is_flow_rel(rel: str) -> bool:
    return rel == FLOW_VENDOR_SUBPATH or rel.startswith(FLOW_VENDOR_SUBPATH + "/")

def _walk_has_perm(root: Path, check_writable: bool, *, skip_flow: bool = False) -> bool:
    if not root.is_dir(): return False
    for directory, _, names in _walk_flat(root):
        rel_dir = directory.relative_to(root).as_posix()
        if skip_flow and rel_dir != "." and _is_flow_rel(rel_dir): continue
        for name in names:
            rel_f = name if rel_dir == "." else f"{rel_dir}/{name}"
            if skip_flow and _is_flow_rel(rel_f): continue
            st = (directory / name).lstat()
            if stat.S_ISREG(st.st_mode) and (bool(st.st_mode & 0o222) if check_writable else not (st.st_mode & stat.S_IWUSR)): return True
    return False
def has_writable_files(root: Path, *, skip_flow: bool = False) -> bool: return _walk_has_perm(root, True, skip_flow=skip_flow)
def has_readonly_files(root: Path) -> bool: return _walk_has_perm(root, False)

def _is_partial_flow_vendor(vendor_dir: Path) -> bool:
    if not vendor_dir.is_dir() or vendor_dir.is_symlink(): return False
    top = {p.name for p in vendor_dir.iterdir() if p.name != ".DS_Store"}
    if top != {"plugins"}: return False
    pdir = vendor_dir / "plugins"
    if not pdir.is_dir() or pdir.is_symlink(): return False
    return {p.name for p in pdir.iterdir() if p.name != ".DS_Store"} == {"flow"} and (pdir / "flow").is_dir() and not (pdir / "flow").is_symlink()

def _clean_tree_state(root: Path) -> tuple[list[str], dict[str, object]] | None:
    cur = mode(root)
    if cur is None: return None
    if not stat.S_ISDIR(cur): raise ProjectError(f"vendor 必须是普通目录：{root}")
    files: dict[str, object] = {}
    dirs_out: list[str] = []
    for directory, dirs, names in _walk_flat(root):
        dirs_out.extend((directory / name).relative_to(root).as_posix() for name in dirs)
        for name in names:
            if name == ".DS_Store": continue
            p = directory / name
            files[p.relative_to(root).as_posix()] = file_state(p)
    return sorted(dirs_out), files

def _flow_vendor_matches(vendor_dir: Path, ref_dir: Path) -> bool:
    v_flow, r_flow = vendor_dir / FLOW_VENDOR_SUBPATH, ref_dir / FLOW_VENDOR_SUBPATH
    if not v_flow.is_dir() or not r_flow.is_dir(): return False
    return _clean_tree_state(v_flow) == _clean_tree_state(r_flow)

def _hydrate_hint(source_root: Path, repo: Path) -> str:
    return f"请运行 jstack hydrate（可执行：{shlex.quote(str(source_root / 'jstack'))} hydrate --repo {shlex.quote(str(repo))}）"

def hydrate_vendor_dir(source_dir: Path, destination: Path, *, read_only: bool = True, writable_flow: bool = False) -> str:
    force_copy = os.environ.get("JSTACK_CAS_FORCE_COPY") == "1"
    used = "copy" if (not read_only or force_copy) else "hardlink"
    destination.mkdir(parents=True, exist_ok=True); destination.chmod(0o755)
    for directory, dirs, names in _walk_flat(source_dir):
        rel = directory.relative_to(source_dir)
        dst_dir = destination / rel if rel != Path(".") else destination
        dst_dir.mkdir(exist_ok=True); dst_dir.chmod(0o755)
        for name in dirs: (dst_dir / name).mkdir(exist_ok=True); (dst_dir / name).chmod(0o755)
        for name in names:
            src_f, dst_f = directory / name, dst_dir / name
            st = src_f.lstat()
            if stat.S_ISLNK(st.st_mode): dst_f.symlink_to(os.readlink(src_f)); continue
            rel_f = name if rel == Path(".") else f"{rel.as_posix()}/{name}"
            file_ro = read_only and not (writable_flow and _is_flow_rel(rel_f))
            is_exec = bool(st.st_mode & stat.S_IXUSR)
            target_mode = (0o555 if is_exec else 0o444) if file_ro else (0o755 if is_exec else 0o644)
            if file_ro and not force_copy:
                try:
                    os.link(src_f, dst_f)
                    if stat.S_IMODE(dst_f.lstat().st_mode) != target_mode: dst_f.chmod(target_mode)
                    continue
                except OSError: used = "copy"
            shutil.copyfile(src_f, dst_f); dst_f.chmod(target_mode)
    return used

def ensure_cas_entry(source_vendor: Path, expected_tree: str) -> Path:
    root = cas_root(); root.mkdir(parents=True, exist_ok=True)
    cas_dir = root / expected_tree
    if cas_dir.exists():
        if vendor_snapshot(cas_dir)[2] == expected_tree and not has_writable_files(cas_dir): return cas_dir
        rmtree_force(cas_dir)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".cas-{expected_tree[:12]}-", dir=root))
    try:
        hydrate_vendor_dir(source_vendor, stage_dir / "tree", read_only=True)
        built_tree = vendor_snapshot(stage_dir / "tree")[2]
        if built_tree != expected_tree: raise ProjectError(f"写入 CAS 缓存时树哈希不一致：{built_tree} != {expected_tree}")
        try: os.replace(stage_dir / "tree", cas_dir)
        except OSError:
            if cas_dir.is_dir() and vendor_snapshot(cas_dir)[2] == expected_tree and not has_writable_files(cas_dir): return cas_dir
            raise
    finally: rmtree_force(stage_dir)
    return cas_dir

def _git_common_dir(repo: Path) -> Path | None:
    p = _git(repo, "rev-parse", "--is-inside-work-tree")
    if p.returncode or p.stdout.strip() != b"true": return None
    common = Path(_git(repo, "rev-parse", "--git-common-dir", check=True).stdout.decode().strip())
    return common if common.is_absolute() else (repo / common).resolve()

def git_common_exclude_path(repo: Path) -> Path | None:
    common = _git_common_dir(repo)
    return common / "info/exclude" if common is not None else None

LOCAL_EXCLUDE = ".git/info/exclude"
LOCAL_BEGIN, LOCAL_END = b"# BEGIN jstack:local-only\n", b"# END jstack:local-only\n"

def local_only_paths(repo, paths):
    if git_common_exclude_path(repo) != repo / LOCAL_EXCLUDE:
        raise ProjectError("--local-only 需要独立 Git 克隆，不支持非 Git 目录或链接 worktree")
    if not paths: return
    found = _git(repo, "--literal-pathspecs", "ls-files", "-z", "--", *sorted(paths))
    if found.returncode: raise ProjectError("无法读取 Git 索引，拒绝 local-only 安装")
    if found.stdout:
        names = [os.fsdecode(p) for p in found.stdout.split(b"\0") if p]
        raise ProjectError(f"--local-only 不会改动 Git 已跟踪的文件：{', '.join(names[:5])}")

def local_only_exclude(repo, paths):
    path = checked_path(repo, LOCAL_EXCLUDE)
    kind = mode(path)
    if kind is not None and not stat.S_ISREG(kind): raise ProjectError(f"需要普通文件：{LOCAL_EXCLUDE}")
    data = path.read_bytes() if kind is not None else b""
    lines = data.splitlines(keepends=True)
    begin, end = [i for i, line in enumerate(lines) if line == LOCAL_BEGIN], [i for i, line in enumerate(lines) if line == LOCAL_END]
    if (begin or end) and (len(begin) != 1 or len(end) != 1 or begin[0] >= end[0]):
        raise ProjectError(f"{LOCAL_EXCLUDE} 的 JStack 标记不完整，保留原文件")
    before, after = (b"".join(lines[:begin[0]]), b"".join(lines[end[0]+1:])) if begin else (data, b"")
    patterns = ["/" + re.sub(r"([\\*?\[\] ])", r"\\\1", p) + ("/" if p == VENDOR else "") for p in sorted(paths)]
    block = LOCAL_BEGIN + os.fsencode("\n".join(patterns) + "\n") + LOCAL_END if paths else b""
    desired = before + (b"\n" if before and not before.endswith(b"\n") and block else b"") + block + after
    return None if desired == data else desired

def check_local_only_ignored(repo, paths):
    local_only_paths(repo, paths)
    data = b"".join(os.fsencode(p) + b"\0" for p in sorted(paths))
    ignored = _git(repo, "check-ignore", "--stdin", "-z", input_bytes=data)
    if ignored.returncode or set(ignored.stdout.split(b"\0")) != set(data.split(b"\0")):
        raise ProjectError("部分 local-only 路径未被 Git 忽略；请检查 .gitignore 的反向规则，未保留本次安装改动")

def _vendor_exclude_entries(vendor_mode: str) -> tuple[str, ...]:
    if vendor_mode == "cas": return (VENDOR_EXCLUDE_ENTRY,)
    if vendor_mode == "flow": return FLOW_VENDOR_EXCLUDES
    return ()

def _other_worktree_vendor_modes(repo: Path) -> set[str] | None:
    modes: set[str] = set()
    res = _git(repo, "worktree", "list", "--porcelain")
    if res.returncode != 0: return modes
    for line in res.stdout.decode("utf-8", errors="replace").splitlines():
        if not line.startswith("worktree "): continue
        wt = Path(line.split(" ", 1)[1])
        if wt.resolve() == repo.resolve() or not (wt / LOCK).is_file(): continue
        try:
            vm = (json.loads((wt / LOCK).read_text(encoding="utf-8")) or {}).get("vendor_mode")
            if vm in VENDOR_MODES: modes.add(vm)
        except (OSError, ValueError): return None
    return modes

def _check_worktree_vendor_mode_conflict(repo: Path, vendor_mode: str) -> None:
    other = _other_worktree_vendor_modes(repo)
    if other is None:
        raise ProjectError("无法读取其他 worktree 的 lock.json，拒绝修改共享 <git-common-dir>/info/exclude")
    conflict = (
        (vendor_mode == "cas" and "flow" in other)
        or (vendor_mode == "flow" and "cas" in other)
        or (vendor_mode == "committed" and bool(other & {"cas", "flow"}))
    )
    if conflict:
        raise ProjectError(f"其他 worktree 正在使用 {', '.join(sorted(other))} 模式，与 {vendor_mode} 共享 <git-common-dir>/info/exclude 冲突；请统一模式或先在对应 worktree 运行 refresh/uninstall")

def ensure_vendor_excluded(repo: Path, vendor_mode: str = "cas") -> Path | None:
    excl = git_common_exclude_path(repo)
    if excl is None: return None
    excl.parent.mkdir(parents=True, exist_ok=True)
    existing = excl.read_text(encoding="utf-8") if excl.is_file() else ""
    lines = existing.splitlines()
    want = _vendor_exclude_entries(vendor_mode)
    filtered = [ln for ln in lines if ln.strip() not in ALL_VENDOR_EXCLUDES]
    new_lines = filtered + [e for e in want if e not in [ln.strip() for ln in filtered]]
    if new_lines == lines: return excl
    excl.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
    return excl

def remove_vendor_exclude_if_unused(repo: Path) -> None:
    excl = git_common_exclude_path(repo)
    if excl is None or not excl.is_file(): return
    used_modes = _other_worktree_vendor_modes(repo)
    if used_modes is None: return
    keep = {e for m in used_modes for e in _vendor_exclude_entries(m)}
    drop = ALL_VENDOR_EXCLUDES - keep
    lines = excl.read_text(encoding="utf-8").splitlines()
    filtered = [ln for ln in lines if ln.strip() not in drop]
    if filtered != lines: excl.write_text("\n".join(filtered) + ("\n" if filtered else ""), encoding="utf-8")

def git_ignored(repo, paths, *, vendor_mode="committed", ignore_vendor_exclude=False):
    p = _git(repo, "rev-parse", "--is-inside-work-tree")
    if p.returncode or p.stdout.strip() != b"true" or not paths: return
    res = _git(repo, "check-ignore", "--stdin", "-z", input_bytes=b"".join(os.fsencode(x) + b"\0" for x in sorted(paths)))
    if res.returncode not in (0, 1): raise ProjectError("git check-ignore 失败：" + os.fsdecode(res.stderr).strip())
    ignored = [os.fsdecode(x) for x in res.stdout.split(b"\0") if x]
    if ignore_vendor_exclude and ignored:
        def _is_managed_excl(path_s: str) -> bool:
            if not path_s.startswith(f"{VENDOR}/"): return False
            v = _git(repo, "check-ignore", "-v", "--", path_s)
            if v.returncode != 0 or not v.stdout: return False
            parts = os.fsdecode(v.stdout).split("\t", 1)[0].split(":", 2)
            return len(parts) == 3 and "info/exclude" in parts[0] and parts[2].strip() in ALL_VENDOR_EXCLUDES
        ignored = [x for x in ignored if not _is_managed_excl(x)]
    if not ignored: return
    prefix = _git(repo, "rev-parse", "--show-prefix", check=True).stdout.decode().strip()
    rules = set()
    for x in ignored:
        full = prefix + (".jstack/" if vendor_mode != "cas" and x.startswith(".jstack/") else x)
        parts = full.rstrip("/").split("/")
        rules.update("/".join(parts[:i]) + "/" for i in range(1, len(parts)))
        rules.add(full + ("**" if full.endswith("/") else ""))
    print(f"! 项目级安装有 {len(ignored)} 个路径被 Git 忽略，同事 clone 后会缺文件：", file=sys.stderr)
    for x in ignored: print("  " + x, file=sys.stderr)
    print("  请在 Git 根目录的 .gitignore 末尾加入所需白名单：", file=sys.stderr)
    for rule in sorted(rules):
        pat = re.sub(r"([\\\[\]?*])", r"\\\1", rule.removesuffix("**") if rule.endswith("/**") else rule)
        print("  !/" + pat + ("**" if rule.endswith("/**") else ""), file=sys.stderr)
    raise ProjectError("安装文件被 Git 忽略")

def hook_entries(doc, *, cursor):
    hooks = doc.get("hooks", {})
    if not isinstance(hooks, dict): raise ProjectError("hooks 必须是 JSON 对象")
    for event, groups in hooks.items():
        if not isinstance(groups, list): raise ProjectError(f"hooks.{event} 必须是数组")
        for group in groups:
            if not isinstance(group, dict): raise ProjectError(f"hooks.{event} 每项必须是对象")
            if cursor: yield event, {}, group, groups, group, None; continue
            handlers = group.get("hooks", [])
            if not isinstance(handlers, list): raise ProjectError(f"hooks.{event} 的匹配组 hooks 必须是数组")
            ctx = {k: v for k, v in group.items() if k != "hooks"}
            for handler in handlers: yield event, ctx, handler, groups, group, handlers

def owned_hook_forms(path):
    for script, targets in OWNED_HOOK_EVENTS.items():
        cursor_cmd = f'"${{CURSOR_PROJECT_DIR}}/{FLOW}"/hooks/{script}.sh'
        for event, context, cursor_event in targets:
            if path == CURSOR_HOOKS:
                h = {"command": cursor_cmd, "timeout": 10}
                if script == "stop": h["loop_limit"] = 3
                yield [[cursor_event, {}, h]]; continue
            if path == CODEX_HOOKS:
                hook_rel = f"{FLOW}/hooks/{script}.sh"
                upward = (
                    "input=$(cat); cwd=; "
                    "if command -v jq >/dev/null 2>&1; then cwd=$(printf '%s' \"$input\" | jq -r '.cwd // empty' 2>/dev/null || true); "
                    "elif command -v python3 >/dev/null 2>&1; then cwd=$(printf '%s' \"$input\" | python3 -IB -c 'import json,sys; print(json.load(sys.stdin).get(\"cwd\") or \"\")' 2>/dev/null || true); fi; "
                    "d=${cwd:-$PWD}; [ -d \"$d\" ] || d=$PWD; d=$(cd \"$d\" 2>/dev/null && pwd -P) || d=$PWD; "
                    f"r=; c=$d; while :; do [ -x \"$c/{hook_rel}\" ] && {{ r=$c; break; }}; [ \"$c\" = / ] && break; c=$(dirname \"$c\"); done; "
                    "[ -n \"$r\" ] || r=$(git -C \"$d\" rev-parse --show-toplevel 2>/dev/null || true); "
                    f"[ -n \"$r\" ] && [ -x \"$r/{hook_rel}\" ] || exit 0; printf '%s' \"$input\" | exec \"$r/{hook_rel}\""
                )
                cmds = [upward, f'repo=$(git rev-parse --show-toplevel) && exec "$repo/{hook_rel}"']
            else:
                suffix = f'exec "${{CLAUDE_PROJECT_DIR}}/{FLOW}/hooks/{script}.sh"'
                tmo = "10 and .loop_limit == 3" if script == "stop" else "10"
                cc = f"'(.hooks.{cursor_event} // []) | any(.command == $command and .timeout == {tmo})' " + '"${CURSOR_PROJECT_DIR:-${CLAUDE_PROJECT_DIR:-.}}/.cursor/hooks.json" >/dev/null 2>&1; then exit 0; fi; ' + suffix
                cp = 'if [ -n "${CURSOR_VERSION:-}" ] && command -v jq >/dev/null 2>&1 && jq -e --arg command '
                cmds = [f'"${{CLAUDE_PROJECT_DIR}}/{FLOW}"/hooks/{script}.sh', f"JSTACK_CURSOR_HOOK_SOURCE=claude-project {suffix}",
                        'if [ -n "${CURSOR_VERSION:-}" ]; then exit 0; fi; ' + suffix, f'{cp}"{cursor_cmd.replace(chr(34), chr(92)+chr(34))}" {cc}', f"{cp}'{cursor_cmd}' {cc}"]
            yield [[event, context, {"type": "command", "command": c, "timeout": 10}] for c in cmds]

def validate_proof(path, proof, *, custom_skills=None):
    kind = proof["kind"]
    if kind == "symlink":
        tgt = proof.get("target")
        if not isinstance(tgt, str): raise ProjectError(f"{path} 的入口链接目标无效")
        if custom_skills and path in custom_skills:
            if tgt != f"../../{custom_skills[path]}": raise ProjectError(f"{path} 的受管 skill 链接目标与能力声明不一致")
            return
        if not re.fullmatch(r"\.\./\.\./\.jstack/vendor/plugins/(pstack|spec|flow)/skills/(?:engineering/|productivity/)?" + re.escape(Path(path).name), tgt):
            raise ProjectError(f"{path} 的入口链接目标不属于项目 vendor")
        return
    if not isinstance(proof.get("sha256"), str) or not SHA256.fullmatch(proof["sha256"]): raise ProjectError(f"{path} 的指纹无效")
    if kind == "file":
        if not isinstance(proof.get("executable"), bool): raise ProjectError(f"{path} 的文件权限证明无效")
        return
    if kind == "instructions":
        if not isinstance(proof.get("created_file"), bool): raise ProjectError(f"{path} 的文件归属证明无效")
        return
    for k in ("created_file", "created_hooks", "created_version", "created_packages", "created_container"):
        if k in proof and not isinstance(proof[k], bool): raise ProjectError(f"{path} 的配置所有权字段无效：{k}")
    if kind == "mcp":
        srvs = proof.get("servers")
        if not isinstance(srvs, dict) or fingerprint(sorted(srvs.items())) != proof["sha256"]: raise ProjectError(f"{path} 的 MCP 证明无效")
        return
    if "settings" in proof:
        st = proof["settings"]
        exp_sh = proof["sha256"] if kind == "settings" else proof.get("settings_sha256")
        if not isinstance(st, dict) or fingerprint(sorted(st.items())) != exp_sh: raise ProjectError(f"{path} 的受管设置证明无效")
        if kind == "settings": return
    elif kind == "settings":
        raise ProjectError(f"{path} 缺少受管设置映射")
    fragments = proof.get("fragments")
    if not isinstance(fragments, list) or fingerprint(fragments) != proof["sha256"]: raise ProjectError(f"{path} 的配置片段指纹无效")
    if kind == "package":
        if len(fragments) != 1 or not isinstance(fragments[0], str) or not PI_SOURCE.fullmatch(fragments[0]): raise ProjectError(f"{path} 的 Pi 推荐包证明无效")
        return
    forms = list(owned_hook_forms(path))
    counts = [sum(f in opts for f in fragments) for opts in forms]
    unknown = [f for f in fragments if not any(f in opts for opts in forms) and not legacy_guard_fragment(path, f)]
    prompt_count, legacy_stop_count = counts
    if unknown or prompt_count != 1 or legacy_stop_count > 1: raise ProjectError(f"{path} 的门禁证明必须指向项目内 jstack 脚本")
    events, allowed_events = proof.get("created_events"), {opts[0][0] for opts in forms} | {ev for ev, _ in LEGACY_GUARD_TARGETS.get(path, ())}
    if not isinstance(events, list) or any(not isinstance(e, str) or e not in allowed_events for e in events): raise ProjectError(f"{path} 的门禁事件证明无效")
    if path == CURSOR_HOOKS and proof.get("version") != 1: raise ProjectError(f"{path} 的配置版本证明无效")

def remove_hooks(doc, path, fragments):
    cursor = path == CURSOR_HOOKS
    for fragment in fragments:
        matches = [e for e in hook_entries(doc, cursor=cursor) if list(e[:3]) == fragment]
        if len(matches) != 1: raise ProjectError(f"{path} 的项目门禁已改动或重复：{fragment[0]}")
        _, _, handler, groups, group, handlers = matches[0]
        if cursor: groups.remove(group)
        else:
            handlers.remove(handler)
            if not handlers: groups.remove(group)

def check_codex_commands(repo, doc):
    for _, _, handler, *_ in hook_entries(doc, cursor=False):
        cmd = command_for(handler)
        m = LEGACY_CODEX.fullmatch(cmd)
        if m and (Path(m["root"]) != repo or not (repo / FLOW / "hooks" / (m["script"] + ".sh")).is_file()):
            raise ProjectError(f"{CODEX_HOOKS} 的旧门禁指向其他 clone 或已损坏：{cmd}")

def _apply_managed_settings(doc: dict[str, object], path: str, desired: dict[str, object], proof: dict[str, object]) -> None:
    if desired:
        for k, v in desired.items():
            if k in doc: raise ProjectError(f"{path} 已有用户设置键 {k}，拒绝覆盖")
            doc[k] = v
        proof["settings"] = desired
        proof["settings_sha256"] = fingerprint(sorted(desired.items()))

def install_settings(repo, path, desired_settings, prior):
    source = checked_path(repo, path)
    current = json_object(source, optional=True)
    original = copy.deepcopy(current)
    if prior and mode(source) is not None:
        verify_shared(current, path, prior)
        if prior["kind"] == "hooks":
            remove_hooks(current, path, prior["fragments"])
            hooks = current.get("hooks", {})
            for event in prior.get("created_events", []):
                if hooks.get(event) == []: del hooks[event]
            if not hooks and prior.get("created_hooks"): current.pop("hooks", None)
        for sk in (prior.get("settings") or {}): current.pop(sk, None)
    for k, v in desired_settings.items():
        if k in current: raise ProjectError(f"{path} 已有用户设置键 {k}，拒绝覆盖")
        current[k] = v
    proof = {"kind": "settings", "sha256": fingerprint(sorted(desired_settings.items())), "settings": desired_settings, "created_file": mode(source) is None or bool(prior and prior.get("created_file"))}
    validate_proof(path, proof)
    return proof, None if current == original else encoded(current)

def install_mcp(repo, path, desired_servers, prior):
    source = checked_path(repo, path)
    current = json_object(source, optional=True)
    original = copy.deepcopy(current)
    if prior and mode(source) is not None:
        verify_shared(current, path, prior)
        mcps = current.get("mcpServers", {})
        for sid in prior["servers"]: mcps.pop(sid, None)
        if not mcps and prior.get("created_container"): current.pop("mcpServers", None)
    mcps = current.setdefault("mcpServers", {})
    if not isinstance(mcps, dict): raise ProjectError(f"{path} 的 mcpServers 必须是对象")
    for sid, sobj in desired_servers.items():
        if sid in mcps: raise ProjectError(f"{path} 已有第三方 MCP 服务 {sid}，拒绝覆盖")
        mcps[sid] = sobj
    proof = {"kind": "mcp", "sha256": fingerprint(sorted(desired_servers.items())), "servers": desired_servers, "created_file": mode(source) is None or bool(prior and prior.get("created_file")), "created_container": "mcpServers" not in original or bool(prior and prior.get("created_container"))}
    validate_proof(path, proof)
    return proof, None if current == original else encoded(current)

def _pi_pkg_ver(src: str) -> str | None:
    m = PI_PKG_RE.fullmatch(src)
    return m.group(1) if m else None
def _pkg_entry_src(entry: object) -> str | None:
    return entry if isinstance(entry, str) else (entry.get("source") if isinstance(entry, dict) and isinstance(entry.get("source"), str) else None)

def pi_project_declaration(repo: Path, *, declare: bool, dry_run: bool) -> dict[str, object]:
    path = repo / PI_SETTINGS
    if path.parent.is_symlink() or path.is_symlink(): raise ProjectError(f"Pi 项目设置路径不能是符号链接：{path}")
    settings = json_object(path, optional=True) if path.exists() else {}
    packages = settings.get("packages", [])
    if not isinstance(packages, list): raise ProjectError(f"Pi 项目设置 packages 必须是数组：{path}")
    for entry in packages:
        src = _pkg_entry_src(entry)
        ver = _pi_pkg_ver(src) if src is not None else None
        if ver is not None or src == f"npm:{PI_REC_PKG}": return {"source": src, "version": ver or "unknown", "declaration_created": False}
    if not declare: return {"source": None, "version": None, "declaration_created": False}
    if not dry_run:
        packages.append(PI_REC_SOURCE); settings["packages"] = packages
        atomic_write_bytes(path, encoded(settings))
    return {"source": PI_REC_SOURCE, "version": PI_REC_VER, "declaration_created": not dry_run}

def install_pi(repo, stage, recommendation, prior, desired_settings=None):
    source = checked_path(repo, PI_SETTINGS)
    current, owned = json_object(source, optional=True), prior
    dset = desired_settings or {}
    if prior and mode(source) is not None: verify_shared(current, PI_SETTINGS, prior)
    if prior and prior.get("kind") == "settings" and recommendation != "with-pi-recommended": owned = None
    if recommendation == "no-pi-recommended" and prior and prior.get("kind") == "package":
        if mode(source) is None: return {}, None, MISSING
        data = remove_shared(repo, PI_SETTINGS, prior)
        if not dset:
            if data is None: return {}, None, None
            copied = stage / PI_SETTINGS; copied.parent.mkdir(exist_ok=True); copied.write_bytes(data)
            return pi_project_declaration(stage, declare=False, dry_run=False), None, data
        current = json.loads(data) if data is not None else {}
        owned = None
    elif prior and mode(source) is not None and prior.get("settings"):
        for sk in prior["settings"]: current.pop(sk, None)
    if recommendation == "with-pi-recommended" or (owned and owned.get("kind") == "package" and mode(source) is None):
        copied = stage / PI_SETTINGS; copied.parent.mkdir(exist_ok=True)
        if mode(source) is not None: atomic_write_bytes(copied, encoded(current))
        obs = pi_project_declaration(stage, declare=True, dry_run=False)
        if obs["declaration_created"] or (owned and owned.get("kind") == "package"):
            doc = json_object(copied, optional=True)
            proof = shared_config_proof("package", [obs["source"]], created_file=mode(source) is None or bool(prior and prior.get("created_file")), created_packages="packages" not in current or bool(prior and prior.get("created_packages")))
            _apply_managed_settings(doc, PI_SETTINGS, dset, proof)
            return obs, proof, encoded(doc)
    if dset:
        obs = pi_project_declaration(repo, declare=False, dry_run=False) if mode(source) is not None else {}
        proof: dict[str, object] = {"kind": "settings", "sha256": fingerprint(sorted(dset.items())), "settings": dset, "created_file": mode(source) is None or bool(prior and prior.get("created_file"))}
        for k, v in dset.items():
            if k in current: raise ProjectError(f"{PI_SETTINGS} 已有用户设置键 {k}，拒绝覆盖")
            current[k] = v
        return obs, proof, encoded(current)
    if prior and prior.get("settings"):
        if not current and prior.get("created_file"): return (pi_project_declaration(repo, declare=False, dry_run=False) if mode(source) is not None else {}), None, None
        if owned and owned.get("kind") == "package":
            owned = copy.deepcopy(owned); owned.pop("settings", None); owned.pop("settings_sha256", None)
        return (pi_project_declaration(repo, declare=False, dry_run=False) if mode(source) is not None else {}), owned, (encoded(current) if current != json_object(source, optional=True) else MISSING)
    if mode(source) is None: owned = None
    return (pi_project_declaration(repo, declare=False, dry_run=False) if mode(source) is not None else {}), owned, MISSING

def verify_shared(doc, path, proof):
    kind = proof["kind"]
    if kind == "hooks":
        remove_hooks(copy.deepcopy(doc), path, proof["fragments"])
        if "version" in proof and doc.get("version") != proof["version"]: raise ProjectError(f"{path} 的 version 已改动")
    elif kind == "package":
        packages = doc.get("packages", [])
        if not isinstance(packages, list) or packages.count(proof["fragments"][0]) != 1: raise ProjectError(f"{path} 的 Pi 推荐包声明已改动或重复")
    elif kind == "mcp":
        mcps = doc.get("mcpServers")
        if not isinstance(mcps, dict): raise ProjectError(f"{path} 的 mcpServers 缺失或格式错误")
        for sid, sobj in proof["servers"].items():
            if mcps.get(sid) != sobj: raise ProjectError(f"{path} 的受管 MCP 配置已改动：{sid}")
        return
    for sk, sv in (proof.get("settings") or {}).items():
        if sk not in doc or doc[sk] != sv: raise ProjectError(f"{path} 的受管设置键 {sk} 已改动或缺失")

def instructions_content(path):
    kind = mode(path)
    if kind is None: return b""
    if not stat.S_ISREG(kind): raise ProjectError(f"项目说明必须是普通文件：{path}")
    return path.read_bytes()

def split_instructions(path, content, prior):
    markers = list(ROUTE_MARKERS.finditer(content))
    if prior is None and not markers:
        insert_at = INSTRUCTIONS_HEADER.match(content).end()
        title = FIRST_TITLE.match(content, insert_at)
        if title: insert_at = title.end()
        return content[:insert_at], content[insert_at:]
    if prior is None or [m.group("marker") for m in markers] != [ROUTE_BLOCK_START, ROUTE_BLOCK_END]:
        raise ProjectError(f"{path} 的 JStack 区块缺失、重复或归属不明")
    end = re.match(rb"(?:\r?\n){2}", content[markers[1].end():])
    if end is None: raise ProjectError(f"{path} 的 JStack 区块边界已改动")
    before, after = markers[0].start("marker"), markers[1].end() + end.end()
    normalized = content[before:after].replace(b"\r\n", b"\n")
    if digest(normalized) != prior["sha256"]:
        sep = re.search(rb"\r?\n\Z", content[:before])
        if not sep or digest(b"\n" + normalized) != prior["sha256"]: raise ProjectError(f"{path} 的 JStack 区块已改动")
        before = sep.start()
    return content[:before], content[after:]

def install_instructions(repo, target, prior):
    content, exists = instructions_content(target), mode(target) is not None
    before, after = split_instructions(target, content, prior if exists else None)
    created_file = prior["created_file"] if prior and exists else not exists
    guidance = ROUTE_INSTRUCTIONS + (b"\nRead `CLAUDE.md` for the repository's existing instructions.\n" if created_file and (repo / "CLAUDE.md").is_file() else b"")
    block = ROUTE_BLOCK_START + b"\n\n" + guidance + b"\n" + ROUTE_BLOCK_END + b"\n\n"
    if before and before != b"\xef\xbb\xbf" and not before.endswith(b"\n"): block = b"\n" + block
    proof = {"kind": "instructions", "sha256": digest(block), "created_file": created_file}
    if b"\r\n" in content: block = block.replace(b"\n", b"\r\n")
    updated = before + block + after
    return proof, updated if updated != content else None

def warn_codex_override(repo, harnesses):
    if "codex" not in harnesses: return
    override = repo / "AGENTS.override.md"
    if not override.is_file(): return
    with override.open("rb") as stream:
        if not any(chunk.strip() for chunk in iter(lambda: stream.read(8192), b"")): return
    print(f"! Codex 优先读取 AGENTS.override.md。请核对其中的工程任务入口，可加入下列指令。\n  工程任务先读取 `{ROUTE_SKILL}` 并直接调用已安装的 spec / pstack 技能。", file=sys.stderr)

def verify_record(repo, path, proof):
    target = checked_path(repo, path)
    if proof["kind"] in {"hooks", "package", "mcp", "settings"}: verify_shared(json_object(target), path, proof)
    elif proof["kind"] == "instructions": split_instructions(target, instructions_content(target), proof)
    elif file_state(target) != proof: raise ProjectError(f"安装入口已改动或不存在：{path}")
    elif proof["kind"] == "symlink" and not (target / "SKILL.md").is_file(): raise ProjectError(f"安装入口链接已损坏：{path}")

def remove_shared(repo, path, proof):
    doc = json_object(checked_path(repo, path))
    verify_shared(doc, path, proof)
    kind = proof["kind"]
    if kind == "hooks":
        remove_hooks(doc, path, proof["fragments"]); hooks = doc["hooks"]
        for event in proof.get("created_events", []):
            if hooks.get(event) == []: del hooks[event]
        if not hooks and proof.get("created_hooks"): del doc["hooks"]
        if not hooks and proof.get("created_version"): del doc["version"]
    elif kind == "package":
        doc["packages"].remove(proof["fragments"][0])
        if not doc["packages"] and proof.get("created_packages"): del doc["packages"]
    elif kind == "mcp":
        for sid in proof["servers"]: doc["mcpServers"].pop(sid, None)
        if not doc["mcpServers"] and proof.get("created_container"): del doc["mcpServers"]
    for sk in (proof.get("settings") or {}): doc.pop(sk, None)
    return None if (not doc and proof.get("created_file")) else encoded(doc)

def copy_payload(source, destination):
    if isinstance(source, CasHydrateSource): hydrate_vendor_dir(source.cas_dir, destination, read_only=True, writable_flow=source.writable_flow)
    elif isinstance(source, bytes): destination.write_bytes(source)
    elif source.is_symlink(): destination.symlink_to(os.readlink(source))
    elif source.is_dir(): shutil.copytree(source, destination, symlinks=True)
    else: shutil.copy2(source, destination)

def apply_changes(repo, changes, dry, *, old_paths=(), unsupported=(), check_applied=None):
    if dry:
        for rel, source in changes.items():
            tag = "移除" if source is None else ("更新" if rel in old_paths else "新增")
            print(f"  {tag} {rel}")
        for cid, kind, h in unsupported:
            print(f"  ! 不支持：{cid} ({kind}) -> {h}")
        print("（--dry-run，项目目录未改动）"); return
    prepared, created, applied, recovery = [], [], [], set()
    prev_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _raise_terminated)
    try:
        for rel, source in changes.items():
            target = checked_path(repo, rel)
            for parent in reversed([p for p in target.parents if p != repo and mode(p) is None]):
                parent.mkdir(); created.append(parent)
            temp = Path(tempfile.mkdtemp(prefix=".jstack-install-", dir=target.parent))
            prepared.append((rel, temp))
            if source is not None:
                copy_payload(source, temp / "new")
                if isinstance(source, bytes) and mode(target) is not None: (temp / "new").chmod(stat.S_IMODE(mode(target)))
        for rel, temp in prepared:
            target = checked_path(repo, rel)
            existed = mode(target) is not None
            applied.append((target, temp, existed))
            if existed: os.replace(target, temp / "old")
            if mode(temp / "new") is not None: os.replace(temp / "new", target)
        if check_applied is not None: check_applied()
    except (OSError, ProjectError, KeyboardInterrupt, TerminatedError):
        for target, temp, existed in reversed(applied):
            try:
                if existed and mode(temp / "old") is None: continue
                if mode(target) is not None: os.replace(target, temp / "new")
                if existed: os.replace(temp / "old", target)
            except OSError:
                recovery.add(temp); print(f"! 无法恢复 {target}，备份留在 {temp}", file=sys.stderr)
        raise
    finally:
        signal.signal(signal.SIGTERM, prev_term)
        for _, temp in prepared:
            if temp not in recovery:
                try: rmtree_force(temp)
                except OSError: pass
        for parent in reversed(created):
            if parent.exists() and not any(parent.iterdir()): parent.rmdir()

def selection(csv):
    names = set(csv.split(","))
    unknown = names - set(HARNESSES)
    if unknown: raise ProjectError(f"未知 harness：{', '.join(sorted(unknown)) or '（空）'}")
    return names

def _stage_vendor_from_source(source_root: Path, dest: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {n for n in names if n in ("node_modules", "__pycache__", ".DS_Store") or n.endswith(".pyc")}
    (dest / "plugins").mkdir(parents=True, exist_ok=True)
    for plugin in PLUGINS:
        src_p = source_root / "plugins" / plugin
        if not src_p.is_dir(): raise ProjectError(f"缺少构建产物 plugins/{plugin}，先运行 ./jstack build")
        shutil.copytree(src_p, dest / "plugins" / plugin, symlinks=True, ignore=_ignore)
    marketplace = source_root / ".claude-plugin/marketplace.json"
    if not marketplace.is_file(): raise ProjectError("缺少 .claude-plugin/marketplace.json")
    (dest / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(marketplace, dest / ".claude-plugin/marketplace.json")

def _stage_codex_agent(name: str, src_path: Path, dst_path: Path, *, source_label: str = "") -> None:
    lines = src_path.read_text(encoding="utf-8").splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---": raise ProjectError(f"{src_path} 缺少 YAML frontmatter")
    end_idx = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if end_idx is None: raise ProjectError(f"{src_path} 的 frontmatter 未闭合")
    desc = next((m.group(1) for ln in lines[1:end_idx] if (m := re.match(r"^description:[ \t]*(.*)$", ln.rstrip("\r\n")))), None)
    if not desc: raise ProjectError(f"{src_path} 的 frontmatter 里没有 description")
    body = "".join(lines[end_idx + 1 :]).rstrip("\n")
    safe_lit = "'''" not in body and not body.endswith("'") and not any((ord(c) < 0x20 and c not in "\n\t") or ord(c) == 0x7F for c in body)
    tb = lambda val: json.dumps(val, ensure_ascii=False).replace("\x7f", "\\u007f")
    lbl = source_label or f".jstack/vendor/plugins/pstack/agents/{name}.md"
    out = [f"# generated by jstack install --scope project; source: {lbl}\n",
           f"name = {tb(name)}\n", f"description = {tb(desc)}\n",
           f"developer_instructions = '''\n{body}\n'''\n" if safe_lit else f"developer_instructions = {tb(body)}\n"]
    dst_path.parent.mkdir(parents=True, exist_ok=True); dst_path.write_text("".join(out), encoding="utf-8")

def _stage_agent_file(h: str, name: str, src_a: Path, dst_a: Path, *, source_label: str = "") -> None:
    dst_a.parent.mkdir(parents=True, exist_ok=True)
    if h == "codex": _stage_codex_agent(name, src_a, dst_a, source_label=source_label)
    elif h == "pi":
        txt = re.sub(r"^background: true$", "run_in_background: true", src_a.read_text(encoding="utf-8"), flags=re.MULTILINE)
        if name == "poteto-agent" and not re.search(r"^run_in_background: true$", txt, re.MULTILINE): raise ProjectError(f"{src_a} 的 background 字段没有转成 run_in_background")
        fm, out, lbl = 0, [], source_label or f"pstack/agents/{name}.md"
        for ln in txt.splitlines(keepends=True):
            out.append(ln)
            if ln.rstrip("\r\n") == "---":
                fm += 1
                if fm == 2: out.append(f"\n<!-- generated by jstack install --scope project; source: {lbl} -->\n")
        dst_a.write_text("".join(out), encoding="utf-8")
    else:
        lbl = source_label or (f".jstack/vendor/plugins/pstack/agents/{name}.md" if h == "claude-code" else f"pstack/agents/{name}.md")
        dst_a.write_bytes(src_a.read_bytes() + f"\n<!-- generated by jstack install --scope project; source: {lbl} -->\n".encode("utf-8"))

def stage_project(source_root: Path, stage: Path, entry_mode: str, vendor_mode: str, harnesses: list[str], *, repo: Path | None = None, local_only: bool = False) -> dict[str, object]:
    vendor, linked_dirs = stage / VENDOR, set()
    _stage_vendor_from_source(source_root, vendor)
    caps = _repo_capabilities(repo, source_root) if repo is not None else {k: [] for k in ("skills", "agents", "mcp", "settings")}
    plan = _capability_plan(harnesses, caps)
    for h in harnesses:
        spec = HARNESS_SPECS[h]; sdir = spec["skills_dir"]
        if sdir not in linked_dirs:
            linked_dirs.add(sdir); (stage / sdir).mkdir(parents=True, exist_ok=True)
            for p in PLUGINS:
                for skill in ENTRY_SKILLS[entry_mode].get(p, ()):
                    rel = next((f".jstack/vendor/plugins/{p}/skills/{sub}" for sub in (skill, f"engineering/{skill}", f"productivity/{skill}") if (vendor / f"plugins/{p}/skills/{sub}/SKILL.md").is_file()), None)
                    if not rel: raise ProjectError(f"vendor 里缺少 {p} 的入口 skill {skill}")
                    (stage / sdir / skill).symlink_to(f"../../{rel}")
        if "agents_dir" not in spec: continue
        adir = stage / spec["agents_dir"]; adir.mkdir(parents=True, exist_ok=True)
        for name in AGENTS:
            src_a = (source_root / f"plugins/pstack-cursor/agents/{name}.md") if h == "cursor" else (vendor / f"plugins/pstack/agents/{name}.md")
            if not src_a.is_file(): raise ProjectError(f"缺少 {src_a}，先运行 ./jstack build")
            _stage_agent_file(h, name, src_a, adir / f"{name}{spec['agent_ext']}")
    for rel_p, src_rel in plan["skills"].items():  # type: ignore[union-attr]
        (stage / rel_p).parent.mkdir(parents=True, exist_ok=True)
        if not (stage / rel_p).exists(): (stage / rel_p).symlink_to(f"../../{src_rel}")
    for rel_p, (h, cid, src_rel) in plan["agents"].items():  # type: ignore[union-attr]
        assert repo is not None
        _stage_agent_file(h, cid, repo / src_rel, stage / rel_p, source_label=src_rel)
    ver = str(json_object(source_root / "package.json")["version"])
    jstack_meta: dict[str, object] = {"version": ver}
    top = _git(source_root, "rev-parse", "--show-toplevel")
    if top.returncode == 0 and Path(top.stdout.decode().strip()).resolve() == source_root.resolve():
        sha = _git(source_root, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode().strip()
        origin = _git(source_root, "config", "--get", "remote.origin.url").stdout.decode().strip()
        tag_sha = _git(source_root, "rev-parse", "--verify", f"refs/tags/v{ver}^{{commit}}").stdout.decode().strip()
        clean = not _git(source_root, "status", "--porcelain").stdout.strip()
        # 远端功能分支即使已 push，squash 合并后也不会进入主历史。只钉官方稳定来源。
        if sha and clean and origin in JSTACK_ORIGINS:
            if tag_sha == sha:
                jstack_meta.update(commit=sha, tag=f"v{ver}")
            elif _git(source_root, "merge-base", "--is-ancestor", sha, "refs/remotes/origin/main").returncode == 0:
                jstack_meta["commit"] = sha
    upstream, upstream_repos = {}, {}
    for p in ("pstack", "spec"):
        lp = source_root / f"upstream/{p}.lock.json"
        if lp.is_file():
            ldata = json_object(lp); upstream[p] = ldata.get("sha") or ""
            if isinstance(ldata.get("repo"), str): upstream_repos[p] = ldata["repo"]
    h_map = {h: {"scope": "project", "records": harness_records(h, entry_mode) + sorted(plan["extra"][h])} for h in harnesses}  # type: ignore[index]
    if local_only and repo is not None and _git(repo, "ls-files", "-z", "--", AGENT_INSTRUCTIONS).stdout:
        for record in h_map.values():
            record["records"] = [p for p in record["records"] if p != AGENT_INSTRUCTIONS]
        print("! 已保留团队的 AGENTS.md；可从已安装的 route 技能进入 JStack。", file=sys.stderr)
    v_snap = vendor_snapshot(vendor)
    lock_doc: dict[str, object] = {
        "version": 2, "entry_mode": entry_mode, "vendor_mode": vendor_mode, "jstack": jstack_meta,
        "vendor": {"tree": v_snap[2]}, "upstream": upstream, "upstream_repositories": upstream_repos,
        "plugins": {p: {"version": json_object(source_root / f"plugins/{p}/.claude-plugin/plugin.json")["version"]} for p in PLUGINS},
        "harnesses": h_map,
    }
    if local_only: lock_doc["local_only"] = True
    if plan["records"]: lock_doc["capabilities"] = plan["records"]
    (stage / LOCK).parent.mkdir(parents=True, exist_ok=True); (stage / LOCK).write_bytes(encoded(lock_doc))
    plan["vendor_snap"] = v_snap
    return plan

def install(repo, stage, dry, recommendation, locked, inventory, *, plan=None):
    old, desired = read_lock(repo, inventory), json_object(stage / LOCK)
    plan = plan or {"skills": {}, "agents": {}, "mcp": {}, "settings": {}, "unsupported": []}
    previous, requested = set(old.get("harnesses", {})), set(desired["harnesses"])
    warn_codex_override(repo, requested)
    if not previous <= requested or (locked and previous != requested): raise ProjectError("预检期间 harness 记录有变化，请重试")
    old_proofs, proposed = old.get("managed", {}), record_paths(desired)
    managed, changes = {}, {}
    vendor_mode, old_vendor_mode = desired.get("vendor_mode") or "cas", (old.get("vendor_mode", "committed") if old else None)
    local_only = desired.get("local_only")
    if local_only:
        if vendor_mode != "cas": raise ProjectError("--local-only 只支持 cas；不会改动当前安装")
        local_only_paths(repo, {LOCK, VENDOR, *proposed, *old_proofs})
    vendor_target = checked_path(repo, VENDOR)
    old_vendor, _, _ = vendor_snapshot(vendor_target)
    new_vendor, new_files, new_tree = plan.get("vendor_snap") or vendor_snapshot(stage / VENDOR)
    if new_tree != desired["vendor"]["tree"]: raise ProjectError("暂存 vendor 树哈希与生成的 lock 不一致")
    if old_vendor is not None and old.get("vendor", {}).get("integrity") != old_vendor:
        old_tree = str(old.get("vendor", {}).get("tree") or "")
        old_cas = cas_root() / old_tree if SHA256.fullmatch(old_tree) else None
        partial_ok = old_vendor_mode == "flow" and _is_partial_flow_vendor(vendor_target) and old_cas is not None and old_cas.is_dir() and _flow_vendor_matches(vendor_target, old_cas)
        if not partial_ok: raise ProjectError("vendor 内容已改动或来源不明，保留现有 vendor")
    if vendor_mode == "cas":
        if old_vendor != new_vendor or old_vendor_mode != "cas" or has_writable_files(vendor_target):
            changes[VENDOR] = stage / VENDOR if dry else CasHydrateSource(ensure_cas_entry(stage / VENDOR, new_tree))
        elif not dry: ensure_cas_entry(stage / VENDOR, new_tree)
    elif vendor_mode == "flow":
        if old_vendor != new_vendor or old_vendor_mode != "flow" or has_writable_files(vendor_target, skip_flow=True) or has_readonly_files(vendor_target / FLOW_VENDOR_SUBPATH):
            changes[VENDOR] = stage / VENDOR if dry else CasHydrateSource(ensure_cas_entry(stage / VENDOR, new_tree), writable_flow=True)
        elif not dry: ensure_cas_entry(stage / VENDOR, new_tree)
    elif old_vendor != new_vendor or old_vendor_mode in ("cas", "flow") or has_readonly_files(vendor_target):
        changes[VENDOR] = stage / VENDOR
    for path in sorted(proposed):
        if path == PI_SETTINGS: continue
        target, prior = checked_path(repo, path), old_proofs.get(path)
        if path in MCP_FILES:
            proof, data = install_mcp(repo, path, plan["mcp"].get(path, {}), prior)
            if data is not None: changes[path] = data
        elif path in HOOKS:
            proof, data = install_settings(repo, path, plan["settings"].get(path, {}), prior)
            if data is not None: changes[path] = data
        elif path == AGENT_INSTRUCTIONS:
            proof, data = install_instructions(repo, target, prior)
            if data is not None: changes[path] = data
        else:
            staged = stage / path
            if path == CLAUDE_ROUTE_RULE: staged.parent.mkdir(parents=True, exist_ok=True); staged.write_bytes(ROUTE_INSTRUCTIONS)
            proof = file_state(staged)
            if proof is None: raise ProjectError(f"暂存投影缺少入口：{path}")
            if proof["kind"] == "symlink" and path not in plan["skills"] and not (staged / "SKILL.md").is_file(): raise ProjectError(f"暂存 skill 链接已损坏：{path}")
            if mode(target) is not None:
                try: current = file_state(target)
                except ProjectError: current = MISSING
                if current != prior:
                    if path.startswith(".agents/") and path != ".agents/skills/route" and not prior and path not in plan["skills"] and path not in plan["agents"]:
                        print(f"! 保留项目已有入口：{path}", file=sys.stderr); continue
                    raise ProjectError(f"项目入口冲突或已改动，保留原文件：{path}")
                if current != proof: changes[path] = staged
            else: changes[path] = staged
        managed[path] = proof
    if "cursor" in desired["harnesses"] and "cursor" in old.get("harnesses", {}):
        cursor_dir = checked_path(repo, ".cursor/skills/sentinel").parent
        if cursor_dir.is_dir():
            for t in cursor_dir.iterdir():
                if not t.is_symlink(): continue
                lt, sh = os.readlink(t), managed.get(f".agents/skills/{t.name}", {})
                m = VENDOR_SKILL_TARGET_RE.fullmatch(lt)
                if (sh.get("kind") == "symlink" and lt == sh["target"]) or (m and m.group("name") == t.name): changes[f".cursor/skills/{t.name}"] = None
            if any(f".cursor/skills/{t.name}" not in changes for t in cursor_dir.iterdir()): print("! .cursor/skills 里还有非 jstack 的入口", file=sys.stderr)
    desired["recommended"] = {}
    if recommendation == "with-pi-recommended" and "pi" not in desired["harnesses"]: raise ProjectError("--with-pi-recommended 需要安装 Pi 项目投影")
    if "pi" in desired["harnesses"]:
        obs, proof, data = install_pi(repo, stage, recommendation, old_proofs.get(PI_SETTINGS), desired_settings=plan["settings"].get(PI_SETTINGS))
        if obs.get("source"): desired["recommended"]["pi"] = {"source": obs["source"], "version": obs["version"], "scope": "project", "config": PI_SETTINGS}
        if proof:
            if PI_SETTINGS not in desired["harnesses"]["pi"]["records"]: desired["harnesses"]["pi"]["records"].append(PI_SETTINGS)
            managed[PI_SETTINGS] = proof
        if data is not MISSING: changes[PI_SETTINGS] = data
    removed = set(old_proofs) - set(managed)
    if recommendation == "no-pi-recommended": removed.discard(PI_SETTINGS)
    _, _, old_cap_paths = _lock_capability_maps(old)
    for path in sorted(list(removed)):
        pkind = old_proofs.get(path, {}).get("kind")
        retire_legacy = pkind == "hooks" or path in LEGACY_EXTENSIONS
        retire_skill = desired.get("entry_mode") == "minimal" and NON_ROUTE_SKILL_RE.fullmatch(path) and pkind == "symlink"
        if path in old_cap_paths or path in MCP_FILES or (path == PI_SETTINGS and pkind == "settings") or retire_legacy or retire_skill:
            verify_record(repo, path, old_proofs[path])
            changes[path] = remove_shared(repo, path, old_proofs[path]) if pkind in {"hooks", "package", "mcp", "settings"} else None
            removed.discard(path)
    if removed: raise ProjectError("更新会丢失已记录的入口，先退役对应 harness")
    for h in desired["harnesses"].values(): h["records"] = [p for p in h["records"] if p in managed]
    desired["vendor"]["integrity"], desired["managed"] = new_vendor, managed
    if vendor_mode == "cas":
        check_paths = {LOCK, *managed}
    elif vendor_mode == "flow":
        check_paths = {LOCK, *managed, *(f"{VENDOR}/{p}" for p in new_files if _is_flow_rel(p))}
    else:
        check_paths = {LOCK, *managed, *(f"{VENDOR}/{p}" for p in new_files)}
    if desired["recommended"]: check_paths.add(PI_SETTINGS)
    switching_mode = bool(old_vendor_mode and old_vendor_mode != vendor_mode)
    if local_only:
        check_paths.add(VENDOR)
        local_only_paths(repo, {*check_paths, *changes})
        data = local_only_exclude(repo, check_paths)
        if data is not None: changes[LOCAL_EXCLUDE] = data
    else:
        _check_worktree_vendor_mode_conflict(repo, vendor_mode)
        git_ignored(repo, check_paths, vendor_mode=vendor_mode, ignore_vendor_exclude=switching_mode)
    lock_data = encoded(desired)
    if not old or (repo / LOCK).read_bytes() != lock_data: changes[LOCK] = lock_data
    def _apply_and_verify_exclude() -> None:
        excl = git_common_exclude_path(repo)
        existed = excl is not None and excl.is_file()
        prior_bytes = excl.read_bytes() if existed else None
        try:
            if vendor_mode in ("cas", "flow"):
                ensure_vendor_excluded(repo, vendor_mode)
                if switching_mode:
                    git_ignored(repo, check_paths, vendor_mode=vendor_mode)
            elif old_vendor_mode in ("cas", "flow"):
                remove_vendor_exclude_if_unused(repo)
                git_ignored(repo, check_paths, vendor_mode="committed")
        except BaseException:
            if excl is not None:
                if existed and prior_bytes is not None: excl.write_bytes(prior_bytes)
                elif not existed and excl.exists(): excl.unlink()
            raise
    post_check = (lambda: check_local_only_ignored(repo, check_paths)) if local_only else (_apply_and_verify_exclude if (vendor_mode in ("cas", "flow") or old_vendor_mode in ("cas", "flow")) else None)
    apply_changes(repo, changes, dry, old_paths=set(old_proofs), unsupported=plan["unsupported"], check_applied=post_check)
    if not dry and not local_only and vendor_mode in ("cas", "flow") and switching_mode:
        stale_t = (VENDOR,) if vendor_mode == "cas" else tuple(e.strip("/") for e in _vendor_exclude_entries(vendor_mode))
        if any(_git(repo, "ls-files", "-z", "--", p).stdout for p in stale_t):
            print(f"! Git 索引仍跟踪 {vendor_mode} 模式下应排除的 vendor 路径；请运行：git rm -r --cached {' '.join(stale_t)}", file=sys.stderr)

def uninstall(repo, dry, csv, inventory):
    old = read_lock(repo, inventory)
    if not old: print("没有项目级安装记录。"); return
    installed = set(old["harnesses"])
    retiring = selection(csv) if csv else installed
    if retiring - installed: raise ProjectError("未安装的 harness：" + ", ".join(sorted(retiring - installed)))
    changes, remaining = {}, copy.deepcopy(old)
    for name in retiring: del remaining["harnesses"][name]
    keep = record_paths(remaining)
    for path, proof in sorted(old["managed"].items()):
        verify_record(repo, path, proof)
        if path in keep: continue
        if proof["kind"] in {"hooks", "package", "mcp", "settings"}: changes[path] = remove_shared(repo, path, proof)
        elif proof["kind"] == "instructions":
            target = checked_path(repo, path)
            before, after = split_instructions(target, instructions_content(target), proof)
            changes[path] = before + after if before or after or not proof["created_file"] else None
        else: changes[path] = None
        del remaining["managed"][path]
    if "pi" in retiring: remaining.get("recommended", {}).pop("pi", None)
    if isinstance(remaining.get("capabilities"), list):
        for cap in remaining["capabilities"]:
            if isinstance(cap, dict):
                cap["harnesses"] = [h for h in (cap.get("harnesses") or []) if h in remaining["harnesses"]]
                cap["paths"] = [p for p in (cap.get("paths") or []) if p in keep]
    if remaining["harnesses"]: changes[LOCK] = encoded(remaining)
    else:
        integrity = vendor_snapshot(checked_path(repo, VENDOR))[0]
        if integrity is not None and integrity == old["vendor"].get("integrity"): changes[VENDOR] = None
        elif integrity is not None: print("! vendor 内容已改动，保留现有 vendor。", file=sys.stderr)
        changes[LOCK] = None
    if old.get("local_only"):
        local_only_paths(repo, {LOCK, VENDOR, *old["managed"]})
        paths = {LOCK, VENDOR, *record_paths(remaining)} if remaining["harnesses"] else set()
        data = local_only_exclude(repo, paths)
        if data is not None: changes[LOCAL_EXCLUDE] = data
    apply_changes(repo, changes, dry, old_paths=set(old["managed"]))
    if not dry:
        if not remaining["harnesses"] and not old.get("local_only") and old.get("vendor_mode") in ("cas", "flow"): remove_vendor_exclude_if_unused(repo)
        print("✓ 已退役项目投影：" + ", ".join(name for name in HARNESSES if name in retiring))

def _stage_vendor_from_git(source_root: Path, lock: dict[str, object], dest: Path) -> bool:
    jstack = lock.get("jstack") if isinstance(lock.get("jstack"), dict) else {}
    refs: list[str] = []
    commit = jstack.get("commit")
    if isinstance(commit, str) and re.fullmatch(r"[a-fA-F0-9]{7,64}", commit): refs.append(commit)
    tag = jstack.get("tag")
    if isinstance(tag, str) and re.fullmatch(r"v\d+\.\d+\.\d+[A-Za-z0-9.+-]*", tag): refs.append(tag)
    if not refs: return False
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    top = _git(source_root, "rev-parse", "--show-toplevel", env=env)
    if top.returncode != 0 or Path(os.fsdecode(top.stdout.rstrip(b"\n"))).resolve() != source_root.resolve(): return False
    for ref in refs:
        resolved = _git(source_root, "rev-parse", "--verify", f"{ref}^{{commit}}", env=env)
        if resolved.returncode != 0: continue
        sha = resolved.stdout.decode("ascii").strip()
        if _git(source_root, "cat-file", "-t", sha, env=env).stdout.strip() != b"commit": continue
        arc = _git(source_root, "archive", "--format=tar", sha, "--", "plugins/pstack", "plugins/spec", "plugins/flow", ".claude-plugin/marketplace.json", env=env)
        if arc.returncode != 0 or not arc.stdout: continue
        rmtree_force(dest); dest.mkdir(parents=True, exist_ok=True)
        root_r = dest.resolve()
        try:
            with tarfile.open(fileobj=io.BytesIO(arc.stdout), mode="r:") as tf:
                for member in tf.getmembers():
                    mpath = Path(member.name)
                    if mpath.is_absolute() or ".." in mpath.parts or not mpath.parts:
                        rmtree_force(dest); return False
                    if any(part in ("node_modules", "__pycache__", ".DS_Store") or part.endswith(".pyc") for part in mpath.parts): continue
                    target = (root_r / mpath).resolve(strict=False)
                    try: target.relative_to(root_r)
                    except ValueError:
                        rmtree_force(dest); return False
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif member.issym():
                        tgt_l = (target.parent / member.linkname).resolve(strict=False)
                        try: tgt_l.relative_to(root_r)
                        except ValueError:
                            rmtree_force(dest); return False
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if target.exists() or target.is_symlink(): target.unlink()
                        target.symlink_to(member.linkname)
                    elif member.isfile():
                        fobj = tf.extractfile(member)
                        if fobj is None: continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(fobj.read())
                        target.chmod(0o755 if (member.mode & 0o111) else 0o644)
                    else:
                        rmtree_force(dest); return False
            for directory, dirs, names in _walk_flat(dest):
                for name in names:
                    p = directory / name
                    if p.is_symlink():
                        try: p.resolve(strict=False).relative_to(root_r)
                        except ValueError:
                            rmtree_force(dest); return False
        except (tarfile.TarError, OSError, RuntimeError):
            rmtree_force(dest); return False
        return True
    return False

def _vendor_perms_ok(vendor_dir: Path, vendor_mode: str) -> bool:
    if vendor_mode == "flow":
        return not has_writable_files(vendor_dir, skip_flow=True) and not has_readonly_files(vendor_dir / FLOW_VENDOR_SUBPATH)
    return not has_writable_files(vendor_dir)

def hydrate(repo: Path, source_root: Path, dry: bool, inventory) -> None:
    lock = read_lock(repo, inventory)
    if not lock: raise ProjectError("缺少 .jstack/lock.json，请先运行 jstack install --scope project")
    expected_tree = lock.get("vendor", {}).get("tree", "")
    if not isinstance(expected_tree, str) or not SHA256.fullmatch(expected_tree): raise ProjectError(f"{LOCK} 缺少有效的 vendor.tree 摘要")
    vendor_mode, cas_dir = lock.get("vendor_mode", "committed"), cas_root() / expected_tree
    have_valid_cas = cas_dir.is_dir() and vendor_snapshot(cas_dir)[2] == expected_tree and not has_writable_files(cas_dir)
    if not have_valid_cas:
        with tempfile.TemporaryDirectory(prefix="jstack-hydrate-src-") as tmp_dir:
            staged = Path(tmp_dir) / "vendor"
            _stage_vendor_from_source(source_root, staged)
            built_tree = vendor_snapshot(staged)[2]
            src_kind = "就地构建"
            if built_tree != expected_tree:
                git_staged = Path(tmp_dir) / "git-vendor"
                if _stage_vendor_from_git(source_root, lock, git_staged) and vendor_snapshot(git_staged)[2] == expected_tree:
                    staged, built_tree, src_kind = git_staged, expected_tree, "Git 历史还原"
                else:
                    raise ProjectError(f"CAS 缓存缺失 {expected_tree[:12]}，且当前 jstack 构建产物不匹配（{built_tree[:12]}）；请检出 lock 对应的 jstack 提交/标签，或运行 jstack refresh --repo {repo}")
            vendor_target = checked_path(repo, VENDOR)
            _, _, cur_tree_pre = vendor_snapshot(vendor_target)
            if cur_tree_pre is not None and cur_tree_pre != expected_tree:
                empty_ok = vendor_mode in ("cas", "flow") and _clean_tree_state(vendor_target) == ([], {})
                partial_ok = vendor_mode == "flow" and _is_partial_flow_vendor(vendor_target) and _flow_vendor_matches(vendor_target, staged)
                prior_cas = cas_root() / cur_tree_pre
                prior_ok = prior_cas.is_dir() and vendor_snapshot(prior_cas)[2] == cur_tree_pre and _vendor_perms_ok(vendor_target, vendor_mode)
                if not (empty_ok or partial_ok or prior_ok):
                    raise ProjectError("vendor 内容与 lock 及本地 CAS 均不一致，拒绝覆盖；确认无本地改动后可删除 .jstack/vendor 再运行 jstack hydrate")
            if not dry:
                if not lock.get("local_only"): _check_worktree_vendor_mode_conflict(repo, vendor_mode)
                cas_dir = ensure_cas_entry(staged, expected_tree); have_valid_cas = True
            if dry:
                print(f"  水合 .jstack/vendor <- CAS {expected_tree[:12]}（{src_kind}）")
                if vendor_mode in ("cas", "flow") and not lock.get("local_only"):
                    print(f"  写入 <git-common-dir>/info/exclude：{', '.join(_vendor_exclude_entries(vendor_mode))}")
                print("（--dry-run，项目目录未改动）"); return
    vendor_target = checked_path(repo, VENDOR)
    cur_integrity, _, cur_tree = vendor_snapshot(vendor_target)
    if cur_tree == expected_tree and _vendor_perms_ok(vendor_target, vendor_mode):
        if cur_integrity != lock.get("vendor", {}).get("integrity"): raise ProjectError("vendor 完整性指纹与 lock 不一致")
        if not dry and vendor_mode in ("cas", "flow") and not lock.get("local_only"):
            _check_worktree_vendor_mode_conflict(repo, vendor_mode)
            ensure_vendor_excluded(repo, vendor_mode)
        print(f"✓ .jstack/vendor 已是最新只读水合状态（{expected_tree[:12]}）"); return
    if cur_tree is not None and cur_tree != expected_tree:
        prior_cas = cas_root() / cur_tree
        empty_ok = vendor_mode in ("cas", "flow") and _clean_tree_state(vendor_target) == ([], {})
        partial_ok = vendor_mode == "flow" and _is_partial_flow_vendor(vendor_target) and _flow_vendor_matches(vendor_target, cas_dir)
        prior_ok = prior_cas.is_dir() and vendor_snapshot(prior_cas)[2] == cur_tree and _vendor_perms_ok(vendor_target, vendor_mode)
        if not (empty_ok or partial_ok or prior_ok):
            raise ProjectError("vendor 内容与 lock 及本地 CAS 均不一致，拒绝覆盖；确认无本地改动后可删除 .jstack/vendor 再运行 jstack hydrate")
    if dry:
        print(f"  水合 .jstack/vendor <- CAS {expected_tree[:12]}（命中缓存）")
        if vendor_mode in ("cas", "flow") and not lock.get("local_only"):
            print(f"  写入 <git-common-dir>/info/exclude：{', '.join(_vendor_exclude_entries(vendor_mode))}")
        print("（--dry-run，项目目录未改动）"); return
    if vendor_mode in ("cas", "flow") and not lock.get("local_only"):
        _check_worktree_vendor_mode_conflict(repo, vendor_mode)
    vendor_target.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".jstack-hydrate-", dir=vendor_target.parent))
    old_saved = None
    try:
        link_kind = hydrate_vendor_dir(cas_dir, temp / "new", read_only=True, writable_flow=(vendor_mode == "flow"))
        if vendor_snapshot(temp / "new")[2] != expected_tree: raise ProjectError("水合校验失败")
        if mode(vendor_target) is not None: old_saved = temp / "old"; os.replace(vendor_target, old_saved)
        os.replace(temp / "new", vendor_target)
    except (OSError, ProjectError):
        if mode(vendor_target) is None and old_saved is not None and mode(old_saved) is not None: os.replace(old_saved, vendor_target)
        raise
    finally: rmtree_force(temp)
    if vendor_mode in ("cas", "flow") and not lock.get("local_only"):
        _check_worktree_vendor_mode_conflict(repo, vendor_mode)
        ensure_vendor_excluded(repo, vendor_mode)
    print(f"✓ 已水合{'（flow 可写入库，其余只读）' if vendor_mode == 'flow' else '只读'} .jstack/vendor（{link_kind}，{expected_tree[:12]}）")

def migrate_cas(repo: Path, dry: bool, inventory) -> None:
    lock = read_lock(repo, inventory)
    if not lock: raise ProjectError("缺少 .jstack/lock.json，无法迁移")
    expected_tree, vendor_target = lock.get("vendor", {}).get("tree", ""), checked_path(repo, VENDOR)
    if lock.get("vendor_mode") == "flow" and _is_partial_flow_vendor(vendor_target):
        raise ProjectError("当前 .jstack/vendor 尚未水合（仅含 plugins/flow），请先运行 jstack hydrate 再 migrate-cas")
    integrity, _, tree = vendor_snapshot(vendor_target)
    if tree is None or tree != expected_tree or integrity != lock.get("vendor", {}).get("integrity"):
        raise ProjectError("当前 .jstack/vendor 与 lock 不一致，请先运行 jstack refresh 再 migrate-cas")
    for path, proof in sorted(lock["managed"].items()): verify_record(repo, path, proof)
    in_git, tracked_vendor = _git_common_dir(repo) is not None, False
    if in_git:
        if not lock.get("local_only"): _check_worktree_vendor_mode_conflict(repo, "cas")
        if _git(repo, "status", "--porcelain", "--", VENDOR, check=True).stdout.strip():
            raise ProjectError(".jstack/vendor 在 Git 中有未提交改动，请先提交或还原后再 migrate-cas")
        tracked_vendor = bool(_git(repo, "ls-files", "-z", "--", VENDOR, check=True).stdout)
    if lock.get("vendor_mode") == "cas" and not tracked_vendor and not has_writable_files(vendor_target):
        if not dry and not lock.get("local_only"): ensure_vendor_excluded(repo)
        print(f"✓ 仓库已处于 cas 模式（{expected_tree[:12]}），无需迁移"); return
    updated = copy.deepcopy(lock); updated["vendor_mode"] = "cas"
    updated.setdefault("entry_mode", "full" if any(NON_ROUTE_SKILL_RE.fullmatch(p) for p in record_paths(updated)) else "minimal")
    changes = {}
    if AGENT_INSTRUCTIONS in updated["managed"]:
        proof, data = install_instructions(repo, checked_path(repo, AGENT_INSTRUCTIONS), updated["managed"][AGENT_INSTRUCTIONS])
        updated["managed"][AGENT_INSTRUCTIONS] = proof
        if data is not None: changes[AGENT_INSTRUCTIONS] = data
    if CLAUDE_ROUTE_RULE in updated["managed"]:
        if checked_path(repo, CLAUDE_ROUTE_RULE).read_bytes() != ROUTE_INSTRUCTIONS: changes[CLAUDE_ROUTE_RULE] = ROUTE_INSTRUCTIONS
        updated["managed"][CLAUDE_ROUTE_RULE] = {"kind": "file", "sha256": digest(ROUTE_INSTRUCTIONS), "executable": False}
    check_paths = {LOCK, *updated["managed"]}
    if updated.get("recommended", {}).get("pi", {}).get("source") or PI_SETTINGS in updated["managed"]: check_paths.add(PI_SETTINGS)
    git_ignored(repo, check_paths, vendor_mode="cas")
    if dry:
        print(f"  写入 CAS 缓存：{cas_root() / expected_tree}")
        if tracked_vendor: print(f"  从 Git 索引移除跟踪（保留文件）：git rm -r --cached {VENDOR}")
        if in_git: print(f"  写入 <git-common-dir>/info/exclude：{VENDOR_EXCLUDE_ENTRY}")
        print(f"  只读水合 {VENDOR}（0444/0555 硬链）")
        for rel in changes: print(f"  更新 {rel}")
        print(f"  更新 {LOCK}（vendor_mode = cas）\n（--dry-run，项目目录与 Git 索引未改动）"); return
    cas_dir = ensure_cas_entry(vendor_target, expected_tree)
    if tracked_vendor: _git(repo, "rm", "-rq", "--cached", "--", VENDOR, check=True)
    ensure_vendor_excluded(repo)
    changes[VENDOR], changes[LOCK] = CasHydrateSource(cas_dir), encoded(updated)
    apply_changes(repo, changes, dry=False)
    print(f"✓ 已迁移至 cas 瘦锁模式（{expected_tree[:12]}）；请提交 {LOCK} 与索引移除变更")

def check_source_commit(lock, source):
    jstack = lock.get("jstack", {})
    if not isinstance(jstack, dict): raise ProjectError("lock 的 jstack 来源记录无效")
    if "commit" not in jstack: return
    commit = jstack["commit"]
    if not isinstance(commit, str) or not re.fullmatch(r"[a-fA-F0-9]{7,64}", commit): raise ProjectError("lock 的 jstack.commit 必须是 Git 提交 SHA")
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    root = _git(source, "rev-parse", "--show-toplevel", env=env)
    if root.returncode != 0 or Path(os.fsdecode(root.stdout.rstrip(b"\n"))) != source:
        raise ProjectError(f"无法验证 jstack.commit {commit}：当前 JStack 安装源没有 Git 历史")
    resolved = _git(source, "rev-parse", f"--disambiguate={commit}", env=env)
    objs = resolved.stdout.decode("ascii").splitlines()
    if resolved.returncode or len(objs) != 1 or _git(source, "cat-file", "-t", objs[0], env=env).stdout.strip() != b"commit":
        raise ProjectError(f"无法验证 jstack.commit {commit}：当前 JStack 安装源的 Git 历史里找不到该提交")

def doctor(repo, source, inventory):
    lock = read_lock(repo, inventory)
    if not lock: return
    warn_codex_override(repo, lock.get("harnesses", {}))
    vendor_mode, expected_tree, vendor_dir = lock.get("vendor_mode", "committed"), lock.get("vendor", {}).get("tree"), checked_path(repo, VENDOR)
    integrity, files, tree = vendor_snapshot(vendor_dir)
    if tree is None or (vendor_mode in ("cas", "flow") and _clean_tree_state(vendor_dir) == ([], {})):
        raise ProjectError(f"vendor 尚未水合（.jstack/vendor 缺失）；{_hydrate_hint(source, repo)}" if vendor_mode in ("cas", "flow") else "vendor 树哈希与 lock 不一致")
    if vendor_mode == "flow" and _is_partial_flow_vendor(vendor_dir): raise ProjectError(f"vendor 尚未水合（仅含 plugins/flow，缺少 pstack/spec）；{_hydrate_hint(source, repo)}")
    if tree != expected_tree: raise ProjectError("vendor 树哈希与 lock 不一致")
    if integrity != lock["vendor"].get("integrity"): raise ProjectError("vendor 完整性指纹与 lock 不一致")
    problems = []
    if any(p.get("kind") == "hooks" for p in lock["managed"].values()) or (LEGACY_EXTENSIONS & set(lock["managed"])):
        problems.append("旧版 hook/扩展接线已停用，请运行 jstack refresh 清理")
    if vendor_mode in ("cas", "flow"):
        if vendor_mode == "cas" and has_writable_files(vendor_dir):
            problems.append(f"水合目录 {VENDOR} 存在可写文件（应为只读 0444/0555）；{_hydrate_hint(source, repo)}")
        elif vendor_mode == "flow":
            if has_writable_files(vendor_dir, skip_flow=True):
                problems.append(f"flow 模式下 {VENDOR} 的非 flow 目录存在可写文件（应为只读 0444/0555）；{_hydrate_hint(source, repo)}")
            if has_readonly_files(vendor_dir / FLOW_VENDOR_SUBPATH):
                problems.append(f"flow 模式下 {VENDOR}/{FLOW_VENDOR_SUBPATH} 存在只读文件（应为可写入库副本）；{_hydrate_hint(source, repo)}")
        cas_dir = cas_root() / str(expected_tree)
        if not cas_dir.is_dir() or vendor_snapshot(cas_dir)[2] != expected_tree or has_writable_files(cas_dir):
            problems.append(f"CAS 缓存缺失或损坏：{cas_dir}（{_hydrate_hint(source, repo)}）")
        excl = git_common_exclude_path(repo)
        if excl is not None and not lock.get("local_only"):
            lines = [ln.strip() for ln in excl.read_text(encoding="utf-8").splitlines()] if excl.is_file() else []
            want_excl = _vendor_exclude_entries(vendor_mode)
            check_ign = (VENDOR,) if vendor_mode == "cas" else tuple(e.strip("/") for e in want_excl)
            tracked_targets = (VENDOR,) if vendor_mode == "cas" else check_ign
            tracked_hits = [p for p in tracked_targets if _git(repo, "ls-files", "-z", "--", p).stdout]
            missing_excl = any(e not in lines for e in want_excl)
            unignored = [p for p in check_ign if p not in tracked_hits and _git(repo, "check-ignore", "-q", p).returncode != 0]
            if missing_excl or unignored:
                problems.append(f"{vendor_mode} 模式下 {VENDOR} 的上游树未被 <git-common-dir>/info/exclude 忽略（{_hydrate_hint(source, repo)}）")
            if tracked_hits:
                problems.append(f"{vendor_mode} 模式下 Git 索引仍跟踪上游 vendor（请运行 jstack migrate-cas --repo {repo}）" if vendor_mode == "cas" else f"flow 模式下 Git 索引仍跟踪非 flow vendor 目录（请运行 git rm -r --cached .jstack/vendor/.claude-plugin .jstack/vendor/plugins/pstack .jstack/vendor/plugins/spec）")
    for path in sorted(record_paths(lock)):
        try: verify_record(repo, path, lock["managed"][path])
        except ProjectError as exc: problems.append(str(exc))
    if "codex" in lock.get("harnesses", {}) and CODEX_HOOKS in lock.get("managed", {}):
        try: check_codex_commands(repo, json_object(checked_path(repo, CODEX_HOOKS), optional=True))
        except ProjectError as exc: problems.append(str(exc))
    if lock.get("entry_mode") == "full":
        for name, harness in lock.get("harnesses", {}).items():
            rec = set(harness.get("records", []))
            for path in sorted(inventory[name]):
                if "/skills/" in path and path not in rec and (name == "claude-code" or mode(checked_path(repo, path)) is None):
                    problems.append(f"full 入口模式缺少 {name} 入口：{path}")
    recommended = lock.get("recommended", {}).get("pi", {})
    if recommended.get("source"):
        try:
            json_object(checked_path(repo, PI_SETTINGS))
            obs = pi_project_declaration(repo, declare=False, dry_run=False)
            if not obs.get("source") or obs["source"] != recommended["source"]: raise ProjectError(f"{PI_SETTINGS} 的 Pi 推荐包来源与 lock 不一致")
        except ProjectError as exc: problems.append(str(exc))
    if vendor_mode == "cas":
        vendor_check = set()
    elif vendor_mode == "flow":
        vendor_check = {f"{VENDOR}/{p}" for p in files if _is_flow_rel(p)}
    else:
        vendor_check = {f"{VENDOR}/{p}" for p in files}
    check_paths = {LOCK, *(record_paths(lock) - {PI_SETTINGS})} | vendor_check
    if recommended.get("source") or PI_SETTINGS in lock.get("managed", {}): check_paths.add(PI_SETTINGS)
    if lock.get("local_only"):
        try: check_local_only_ignored(repo, {VENDOR, *check_paths})
        except ProjectError as exc: problems.append(f"{exc}；可用 jstack refresh 重新建立个人排除")
    else:
        git_ignored(repo, check_paths, vendor_mode=vendor_mode)
    try: check_source_commit(lock, source)
    except ProjectError as exc: problems.append(str(exc))
    if problems: raise ProjectError("\n! ".join(problems))

def _run_pi_cli(pi_bin: str, args: list[str], cwd: Path | None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try: return subprocess.run([pi_bin, *args], cwd=cwd, env=env, text=True, capture_output=True, check=False, timeout=300)
    except FileNotFoundError as exc: raise ProjectError(f"找不到 Pi CLI：{pi_bin}") from exc
    except subprocess.SubprocessError as exc: raise ProjectError(f"运行 Pi CLI 失败：{exc}") from exc

def cmd_pi_recommended(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="安装或检查 jstack 推荐的 Pi 子代理包")
    p.add_argument("--scope", choices=("user", "project"), default="user"); p.add_argument("--repo", type=Path)
    p.add_argument("--dry-run", action="store_true"); p.add_argument("--json", action="store_true"); p.add_argument("--metadata", action="store_true")
    decl = p.add_mutually_exclusive_group(); decl.add_argument("--project-declaration", action="store_true"); decl.add_argument("--stage-project-declaration", action="store_true")
    p.add_argument("--pi", default="pi"); args = p.parse_args(argv)
    try:
        scope = args.scope
        repo = args.repo.resolve(strict=True) if args.repo is not None else (Path.cwd().resolve(strict=True) if scope == "project" else None)
        if scope == "project" and (repo is None or not repo.is_dir()): raise ProjectError(f"--repo 不是目录：{repo}")
        cfg_path = (repo / PI_SETTINGS) if scope == "project" else ((Path(os.environ["PI_AGENT_DIR"]).expanduser() if os.environ.get("PI_AGENT_DIR") else Path.home() / ".pi/agent") / "settings.json")
        base = {"source": PI_REC_SOURCE, "package": PI_REC_PKG, "pinned_version": PI_REC_VER, "scope": scope, "config": str(cfg_path) if scope == "user" else ".pi/settings.json"}
        if args.metadata: payload = base
        elif args.stage_project_declaration or args.project_declaration:
            if scope != "project": raise ProjectError("项目包声明仅支持 --scope project")
            payload = pi_project_declaration(repo, declare=args.stage_project_declaration, dry_run=args.dry_run)
        else:
            def _list():
                res = _run_pi_cli(args.pi, ["list", "--approve"], repo if scope == "project" else None)
                if res.returncode != 0: raise ProjectError(f"pi list 失败：{res.stderr.strip() or res.stdout.strip() or res.returncode}")
                sec, cur = {"user": {}, "project": {}}, None
                for ln in res.stdout.splitlines():
                    if m := re.match(r"^(User|Project) packages:\s*$", ln.strip()): cur = m.group(1).lower()
                    elif cur and (pm := re.match(r"^\s{2}(\S.*?)\s*$", ln)):
                        src = pm.group(1); ver = _pi_pkg_ver(src) or ("unknown" if src == f"npm:{PI_REC_PKG}" else None)
                        if ver is not None: sec[cur][PI_REC_PKG] = {"source": src, "version": ver}
                return sec
            existing = _list()[scope].get(PI_REC_PKG)
            if existing is not None: payload = {**base, "status": "skipped", "version": existing["version"], "matches_pinned": existing["version"] == PI_REC_VER}
            elif args.dry_run: payload = {**base, "status": "would-install", "version": None, "matches_pinned": False}
            else:
                iargs = ["install", PI_REC_SOURCE, "--approve"] + (["-l"] if scope == "project" else [])
                res = _run_pi_cli(args.pi, iargs, repo if scope == "project" else None, {**os.environ, "npm_config_ignore_scripts": "true"})
                if res.returncode != 0: raise ProjectError(f"安装 {PI_REC_SOURCE} 失败：{res.stderr.strip() or res.stdout.strip() or res.returncode}")
                ver = (_list()[scope].get(PI_REC_PKG) or {}).get("version")
                payload = {**base, "status": "installed", "version": ver, "matches_pinned": ver == PI_REC_VER}
    except (ProjectError, OSError) as exc:
        print(f"pi-recommended: 错误：{exc}", file=sys.stderr); return 1
    if args.json or args.metadata or args.project_declaration: print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    elif args.stage_project_declaration:
        act = "预览" if args.dry_run else ("已添加" if payload["declaration_created"] else "已存在")
        print(f"✓ {act} {payload['source']}（声明版本 {payload['version']}）")
    else:
        st, cfg, ver = payload["status"], payload["config"], payload.get("version") or "unknown"
        if st == "skipped": print(f"- 已存在 {PI_REC_PKG}@{ver}（{payload['scope']}，{cfg}），跳过" + ("" if payload.get("matches_pinned") else f"，期望 {PI_REC_VER}，未改动已有包"))
        elif st == "would-install": print(f"- 将安装 {PI_REC_SOURCE}（{payload['scope']}，{cfg}）；--dry-run 不执行")
        else: print(f"✓ 已安装 {PI_REC_SOURCE}（{payload['scope']}，{cfg}），实测 {PI_REC_PKG}@{ver}")
    return 0

def _skill_name(skill_md: Path) -> str:
    try: lines = skill_md.read_text(encoding="utf-8").splitlines()
    except OSError: return skill_md.parent.name
    if lines and lines[0].strip() == "---":
        for ln in lines[1:]:
            if ln.strip() == "---": break
            if ln.startswith("name:") and ln.split(":", 1)[1].strip(): return ln.split(":", 1)[1].strip().strip("\"'")
    return skill_md.parent.name

def cmd_pi_skill_filter(argv: list[str]) -> int:
    p = argparse.ArgumentParser(); p.add_argument("--settings", required=True, type=Path); p.add_argument("--agents", required=True, type=Path); p.add_argument("--root", required=True, type=Path)
    args = p.parse_args(argv); settings, root = args.settings, args.root.resolve()
    try: doc = json.loads(settings.read_text(encoding="utf-8"))
    except FileNotFoundError: print("no settings.json; nothing to filter"); return 0
    except (OSError, ValueError) as exc: print(f"cannot read {settings}: {exc}", file=sys.stderr); return 1
    packages = doc.get("packages") if isinstance(doc, dict) else None
    if not isinstance(packages, list): print("settings.json has no packages list; nothing to filter"); return 0
    sdir = settings.resolve().parent
    idx = next((i for i, e in enumerate(packages) if (s := _pkg_entry_src(e)) and (Path(s).expanduser() if Path(s).expanduser().is_absolute() else sdir / s).resolve() == root), None)
    if idx is None: print("jstack package not found in settings.json; nothing to filter"); return 0
    skills = [(_skill_name(md), md.parent.relative_to(root).as_posix()) for pl in PLUGINS if (root / "plugins" / pl / "skills").is_dir() for md in sorted((root / "plugins" / pl / "skills").rglob("SKILL.md"))]
    names = {_skill_name(md) for md in args.agents.glob("*/SKILL.md")} if args.agents.is_dir() else set()
    collisions, all_rels = sorted({(n, r) for n, r in skills if n in names}), {r for _, r in skills}
    entry = {"source": packages[idx]} if isinstance(packages[idx], str) else packages[idx]; packages[idx] = entry
    filters = entry.get("skills")
    if filters is None: filters = []
    elif not isinstance(filters, list): print("jstack package skills is not a list; refusing to edit", file=sys.stderr); return 1
    kept = [it for it in filters if not (isinstance(it, str) and it.startswith("-") and it[1:].rstrip("/").removesuffix("/SKILL.md") in all_rels)]
    seen, added = set(kept), 0
    for _, rel in collisions:
        item = f"-{rel}"
        if item not in seen: kept.append(item); seen.add(item); added += 1
    if added or kept != filters:
        entry["skills"] = kept
        try: atomic_write_bytes(settings, encoded(doc), default_mode=0o644)
        except OSError as exc: print(f"cannot write {settings}: {exc}", file=sys.stderr); return 1
    print(f"filtered {len(collisions)} duplicate skill(s) from ~/.agents/skills: {', '.join(n for n, _ in collisions)}" if collisions else "no duplicate skills in ~/.agents/skills")
    return 0

def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["pi-recommended"]: return cmd_pi_recommended(argv[1:])
    if argv[:1] == ["pi-skill-filter"]: return cmd_pi_skill_filter(argv[1:])
    inventory = full_inventory(); action, raw_repo, *args = argv
    if action == "stage-codex-agents":
        for name in AGENTS: _stage_codex_agent(name, Path(args[0]) / f"plugins/pstack/agents/{name}.md", Path(raw_repo) / f".codex/agents/{name}.toml")
        return 0
    candidate = Path(raw_repo)
    if candidate.is_symlink(): raise ProjectError(f"项目目录不能是符号链接：{candidate}")
    repo = candidate.resolve(strict=True)
    if not repo.is_dir(): raise ProjectError(f"--repo 不是目录：{repo}")
    if action == "doctor": doctor(repo, Path(args[0]), inventory); return 0
    git_root = _git(repo, "rev-parse", "--show-toplevel")
    if git_root.returncode == 0 and Path(git_root.stdout.decode().rstrip("\n")).resolve() != repo:
        raise ProjectError(f"--repo 必须指向 Git 工作树根目录：{git_root.stdout.decode().rstrip()}")
    fd = os.open(repo, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if action == "project-install":
            source_root, dry_s, csv, rec, locked_s, emode, vmode = Path(args[0]), args[1], args[2], args[3], args[4], args[5], args[6]
            local_only_s = args[7] if len(args) > 7 else "auto"
            lock = read_lock(repo, inventory)
            if emode == "auto": emode = lock.get("entry_mode") or "full" if lock else "full"
            if vmode == "auto": vmode = (lock.get("vendor_mode") or "committed") if lock else "cas"
            local_only = bool(lock.get("local_only")) if local_only_s == "auto" and lock else local_only_s == "1"
            if local_only:
                local_only_paths(repo, set())
                worktrees = _git(repo, "worktree", "list", "--porcelain")
                if worktrees.returncode or sum(ln.startswith(b"worktree ") for ln in worktrees.stdout.splitlines()) != 1:
                    raise ProjectError("--local-only 需要无其他 worktree 的独立克隆，以免排除规则影响其他工作树")
                if vmode != "cas": raise ProjectError("--local-only 只支持 cas；不会改动当前安装")
            names = set(lock.get("harnesses", {}))
            if locked_s == "1":
                if not names: raise ProjectError("没有可刷新的项目安装，请先运行 jstack install --scope project")
            else: names |= selection(csv)
            selected = [h for h in HARNESSES if h in names]
            with tempfile.TemporaryDirectory(prefix="jstack-project-stage-") as st_dir:
                plan = stage_project(source_root, Path(st_dir), emode, vmode, selected, repo=repo, local_only=local_only)
                install(repo, Path(st_dir), dry_s == "1", rec, locked_s == "1", inventory, plan=plan)
            if dry_s != "1":
                h_str = " ".join(selected)
                if local_only:
                    print(f"✓ 个人项目级安装完成（{h_str}，入口模式 {emode}）；请勿提交这些本地入口。")
                    return 0
                print(f"✓ 项目级安装完成（{h_str}，入口模式 {emode}，vendor 模式 cas），提交 .jstack/lock.json 和项目入口（.jstack/vendor 已只读水合并排除跟踪）。" if vmode == "cas"
                      else (f"✓ 项目级安装完成（{h_str}，入口模式 {emode}，vendor 模式 flow），提交 .jstack/lock.json、.jstack/vendor/plugins/flow 和项目入口（pstack/spec 已只读水合并排除跟踪）。" if vmode == "flow"
                            else f"✓ 项目级安装完成（{h_str}，入口模式 {emode}，vendor 模式 committed），提交 vendor、lock 和项目入口。"))
        elif action == "uninstall": uninstall(repo, args[0] == "1", args[1], inventory)
        elif action == "hydrate": hydrate(repo, Path(args[0]), args[1] == "1", inventory)
        elif action == "migrate-cas": migrate_cas(repo, args[0] == "1", inventory)
        else: raise ProjectError(f"未知操作：{action}")
    finally: os.close(fd)
    return 0

if __name__ == "__main__":
    try: raise SystemExit(main())
    except TerminatedError as exc: print(f"jstack: {exc}", file=sys.stderr); raise SystemExit(128 + signal.SIGTERM)
    except (ProjectError, OSError, KeyError, TypeError, ValueError) as exc: print(f"jstack: {exc}", file=sys.stderr); raise SystemExit(1)
