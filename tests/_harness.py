from __future__ import annotations
import atexit, importlib.util, os, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
JSTACK, CHECK_SH, USER_INSTALL_SH, SMOKE_SH = REPO / "jstack", REPO / "scripts/jstack-check.sh", REPO / "scripts/user-install.sh", REPO / "scripts/jstack-smoke.sh"
FLOW_SRC, FLOW_BUILT = REPO / "src/flow", REPO / "plugins/flow"
FLOW_ROUTE, FLOW_HOOKS = FLOW_SRC / "skills/route", FLOW_SRC / "hooks"
PROJECT_INSTALL = REPO / "scripts/project-install.py"
STAGE_SH, LOCATE_SH, PROMPT_SH = FLOW_BUILT / "skills/route/stage.sh", FLOW_BUILT / "skills/route/locate.sh", FLOW_BUILT / "hooks/prompt.sh"
_SID_VARS = ("JSTACK_SESSION_ID", "PI_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CURSOR_CONVERSATION_ID", "CODEX_SESSION_ID")
_TPL_TMP: tempfile.TemporaryDirectory[str] | None = None
_GIT_TPLS: dict[tuple[object, ...], tuple[Path, str]] = {}
_MASTER_CAS: tuple[Path, str] | None = None

def _tpl_root() -> Path:
    global _TPL_TMP
    if _TPL_TMP is None:
        _TPL_TMP = tempfile.TemporaryDirectory(prefix="js-tpl-")
        atexit.register(_cleanup_tpl_root)
    return Path(_TPL_TMP.name).resolve()

def _cleanup_tpl_root() -> None:
    if _TPL_TMP is not None:
        for p in Path(_TPL_TMP.name).rglob("*"):
            try:
                if p.is_dir() and not p.is_symlink(): os.chmod(p, 0o755)
            except OSError: pass
        _TPL_TMP.cleanup()

def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")

def _base_env() -> dict[str, str]:
    return {**{k: v for k, v in os.environ.items() if k not in _SID_VARS}, "PYTHONDONTWRITEBYTECODE": "1"}

def run_cmd(argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, input: str | None = None, timeout: int = 60, keep_env: bool = True) -> subprocess.CompletedProcess[str]:
    merged = (_base_env() if keep_env else {}) if env is None else ({**_base_env(), **env} if keep_env else env)
    return subprocess.run(argv, cwd=cwd, env=merged, input=input, capture_output=True, text=True, timeout=timeout, check=False)

def _seed_master_cas() -> tuple[Path, str]:
    global _MASTER_CAS
    if _MASTER_CAS is None:
        root = _tpl_root() / "cas"; stage = _tpl_root() / "cas-stage"
        spec = importlib.util.spec_from_file_location("_js_pi_tpl", PROJECT_INSTALL)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        mod._stage_vendor_from_source(REPO, stage)
        tree = mod.vendor_snapshot(stage)[2]
        old = os.environ.get("JSTACK_CAS_DIR"); os.environ["JSTACK_CAS_DIR"] = str(root)
        try: entry = mod.ensure_cas_entry(stage, tree)
        finally:
            if old is None: os.environ.pop("JSTACK_CAS_DIR", None)
            else: os.environ["JSTACK_CAS_DIR"] = old
        _MASTER_CAS = (entry, tree)
    return _MASTER_CAS

def _hardlink_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True); dst.chmod(0o755)
    for dp, dirs, files in os.walk(src, followlinks=False):
        rel = Path(dp).relative_to(src)
        td = dst / rel if rel != Path(".") else dst
        td.mkdir(exist_ok=True); td.chmod(0o755)
        for d in dirs:
            sd = Path(dp) / d
            if sd.is_symlink(): (td / d).symlink_to(os.readlink(sd))
            else: (td / d).mkdir(exist_ok=True); (td / d).chmod(0o755)
        for f in files:
            sf, tf = Path(dp) / f, td / f
            if sf.is_symlink(): tf.symlink_to(os.readlink(sf))
            else: os.link(sf, tf)

class IsolatedEnv:
    def __init__(self, prefix: str = "js-tmp-", *, seed_cas: bool = False) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix=prefix)
        self.base = Path(self._tmp.name).resolve()
        self.home, self.bin_dir, self.state_dir = self.base / "home", self.base / "bin", self.base / "state/sessions"
        self.cache_dir, self.cas_dir, self.user_cfg = self.base / "xdg-cache", self.base / "cas", self.base / "jstack-user.json"
        for d in (self.home, self.bin_dir, self.state_dir, self.cache_dir, self.cas_dir): d.mkdir(parents=True, exist_ok=True)
        if seed_cas:
            entry, tree = _seed_master_cas()
            _hardlink_tree(entry, self.cas_dir / tree)

    def cleanup(self) -> None:
        for p in self.base.rglob("*"):
            try:
                if p.is_dir() and not p.is_symlink(): os.chmod(p, 0o755)
            except OSError: pass
        self._tmp.cleanup()

    def env(self, extra: dict[str, str] | None = None, *, inherit_path: bool = True) -> dict[str, str]:
        path = f"{self.bin_dir}:{os.environ.get('PATH', '')}" if inherit_path else str(self.bin_dir)
        return {"HOME": str(self.home), "PATH": path, "JSTACK_STATE_DIR": str(self.state_dir), "XDG_CACHE_HOME": str(self.cache_dir), "JSTACK_CAS_DIR": str(self.cas_dir), "JSTACK_USER_CONFIG": str(self.user_cfg), "PI_AGENT_DIR": str(self.home / ".pi/agent"), "OMP_PLUGINS_DIR": str(self.home / ".omp/plugins"), "CURSOR_PLUGINS_DIR": str(self.home / ".cursor/plugins"), "CODEX_HOME": str(self.home / ".codex"), "CLAUDE_CONFIG_DIR": str(self.home / ".claude"), "TMPDIR": str(self.base), "PYTHONDONTWRITEBYTECODE": "1", **(extra or {})}

    def write_shim(self, name: str, script: str) -> Path:
        p = self.bin_dir / name; p.write_text(script, encoding="utf-8"); p.chmod(0o755); return p

def init_git_repo(path: Path, *, with_origin: Path | None = None, branch: str = "main", seed_file: str = "README.md", seed_text: str = "init\n", extra_files: tuple[tuple[str, str], ...] = (), remote_url: str = "") -> str:
    path.mkdir(parents=True, exist_ok=True)
    if with_origin is None and not (path / ".git").exists():
        key = (branch, seed_file, seed_text, extra_files)
        if key not in _GIT_TPLS:
            tpl = _tpl_root() / f"git-{len(_GIT_TPLS)}"; tpl.mkdir(parents=True)
            run_cmd(["git", "init", "-qb", branch], cwd=tpl)
            for k, v in (("user.name", "Tester"), ("user.email", "tester@example.com"), ("commit.gpgsign", "false"), ("core.trustctime", "false"), ("core.checkStat", "minimal")):
                run_cmd(["git", "config", k, v], cwd=tpl)
            if seed_file:
                sf = tpl / seed_file; sf.parent.mkdir(parents=True, exist_ok=True); sf.write_text(seed_text, encoding="utf-8")
                run_cmd(["git", "add", seed_file], cwd=tpl); run_cmd(["git", "commit", "-qm", "init"], cwd=tpl)
            if extra_files:
                for rel, content in extra_files:
                    ef = tpl / rel; ef.parent.mkdir(parents=True, exist_ok=True); ef.write_text(content, encoding="utf-8")
                run_cmd(["git", "add", "-A"], cwd=tpl); run_cmd(["git", "commit", "-qm", "seed"], cwd=tpl)
            _GIT_TPLS[key] = (tpl, run_cmd(["git", "rev-parse", "HEAD"], cwd=tpl).stdout.strip())
        tpl, sha = _GIT_TPLS[key]
        shutil.copytree(tpl / ".git", path / ".git")
        for rel in ([seed_file] if seed_file else []) + [r for r, _ in extra_files]:
            dst = path / rel; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(tpl / rel, dst)
        if remote_url:
            with (path / ".git/config").open("a", encoding="utf-8") as fh:
                fh.write(f'[remote "origin"]\n\turl = {remote_url}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n')
        return sha
    run_cmd(["git", "init", "-b", branch], cwd=path)
    for k, v in (("user.name", "Tester"), ("user.email", "tester@example.com"), ("commit.gpgsign", "false")): run_cmd(["git", "config", k, v], cwd=path)
    if seed_file:
        (path / seed_file).write_text(seed_text, encoding="utf-8")
        run_cmd(["git", "add", seed_file], cwd=path); run_cmd(["git", "commit", "-m", "init"], cwd=path)
    if with_origin is not None:
        run_cmd(["git", "init", "--bare", str(with_origin)])
        run_cmd(["git", "remote", "add", "origin", str(with_origin)], cwd=path); run_cmd(["git", "push", "-u", "origin", branch], cwd=path)
    return run_cmd(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()

def extract_shell_func(paths: list[Path] | Path, name: str) -> str:
    start = f"{name}() {{"
    for src in ([paths] if isinstance(paths, Path) else paths):
        if not src.is_file(): continue
        lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
        if (idx := next((i for i, ln in enumerate(lines) if ln.startswith(start)), None)) is not None:
            out = [lines[idx]]
            for ln in lines[idx + 1 :]:
                out.append(ln)
                if ln in ("}\n", "}"): return "".join(out)
    raise AssertionError(f"shell function {name} not found")
