from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
CORE_PY = REPO / "scripts/jstack_core.py"
SMOKE_SH = REPO / "scripts/jstack-smoke.sh"
PERSONAL_INSTALL = REPO / "scripts/personal-install.py"
DOCTOR = REPO / "scripts/doctor.py"
ROUTE_DIR = REPO / "skills/route"
_TPL_TMP: tempfile.TemporaryDirectory[str] | None = None
_GIT_TPLS: dict[tuple[object, ...], tuple[Path, str]] = {}


def _tpl_root() -> Path:
    global _TPL_TMP
    if _TPL_TMP is None:
        _TPL_TMP = tempfile.TemporaryDirectory(prefix="js-tpl-")
        atexit.register(_cleanup_tpl_root)
    return Path(_TPL_TMP.name).resolve()


def _chmod_tree_writable(root: Path) -> None:
    for dp, _dirs, _files in os.walk(root, followlinks=False):
        try:
            os.chmod(dp, 0o755)
        except OSError:
            pass


def _cleanup_tpl_root() -> None:
    if _TPL_TMP is not None:
        _chmod_tree_writable(Path(_TPL_TMP.name))
        try:
            _TPL_TMP.cleanup()
        except OSError:
            shutil.rmtree(_TPL_TMP.name, ignore_errors=True)


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


def _base_env() -> dict[str, str]:
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "JSTACK_NO_PULL": "1"}


def run_cmd(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input: str | None = None,
    timeout: int = 180,
    keep_env: bool = True,
) -> subprocess.CompletedProcess[str]:
    merged = (_base_env() if keep_env else {}) if env is None else ({**_base_env(), **env} if keep_env else env)
    return subprocess.run(argv, cwd=cwd, env=merged, input=input, capture_output=True, text=True, timeout=timeout, check=False)


class IsolatedEnv:
    def __init__(self, prefix: str = "js-tmp-") -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix=prefix)
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.bin_dir = self.base / "bin"
        self.config_home = self.home / ".config"
        self.cache_dir = self.base / "xdg-cache"
        for d in (self.home, self.bin_dir, self.config_home, self.cache_dir):
            d.mkdir(parents=True, exist_ok=True)

    def cleanup(self) -> None:
        _chmod_tree_writable(self.base)
        try:
            self._tmp.cleanup()
        except OSError:
            shutil.rmtree(self.base, ignore_errors=True)

    def env(self, extra: dict[str, str] | None = None, *, inherit_path: bool = True) -> dict[str, str]:
        path = f"{self.bin_dir}:{os.environ.get('PATH', '')}" if inherit_path else str(self.bin_dir)
        return {
            "HOME": str(self.home),
            "PATH": path,
            "XDG_CONFIG_HOME": str(self.config_home),
            "XDG_CACHE_HOME": str(self.cache_dir),
            "JSTACK_CONFIG": str(self.config_home / "jstack/config.json"),
            "OPENCODE_CONFIG_DIR": str(self.config_home / "opencode"),
            "PI_CODING_AGENT_DIR": str(self.home / ".pi/agent"),
            "PI_AGENT_DIR": str(self.home / ".pi/agent"),
            "OMP_PLUGINS_DIR": str(self.home / ".omp/plugins"),
            "CURSOR_HOME": str(self.home / ".cursor"),
            "CURSOR_PLUGINS_DIR": str(self.home / ".cursor/plugins"),
            "CODEX_HOME": str(self.home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "TMPDIR": str(self.base),
            "PYTHONDONTWRITEBYTECODE": "1",
            "JSTACK_NO_PULL": "1",
            **(extra or {}),
        }

    def write_shim(self, name: str, script: str) -> Path:
        p = self.bin_dir / name
        p.write_text(script, encoding="utf-8")
        p.chmod(0o755)
        return p


def disable_git_auto_gc(repo: Path) -> None:
    for k, v in (
        ("gc.auto", "0"),
        ("maintenance.auto", "false"),
        ("commit.gpgsign", "false"),
    ):
        run_cmd(["git", "config", k, v], cwd=repo)


def make_mini_workspace(dst: Path, *, include_scripts: bool = False, include_dist: bool = True) -> Path:
    """Create a slimmed workspace copy (pruning unlinked statechart assets & guide JPEGs) cached per process."""
    tpl = _tpl_root() / "mini-ws"
    if not tpl.exists():
        stage = _tpl_root() / "mini-ws-building"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
        shutil.copy2(REPO / "jstack.json", stage / "jstack.json")
        shutil.copytree(REPO / "skills", stage / "skills")
        base_ignore = shutil.ignore_patterns("node_modules", "__pycache__", "*.pyc", ".DS_Store")
        shutil.copytree(REPO / "upstream/matt", stage / "upstream/matt", ignore=base_ignore)

        up_p = REPO / "upstream/pstack"
        dst_p = stage / "upstream/pstack"
        for rel_item in (".claude-plugin", "plugin.json", "LICENSE", "agents", "docs/harness"):
            src_item = up_p / rel_item
            if src_item.is_dir():
                shutil.copytree(src_item, dst_p / rel_item, ignore=base_ignore)
            elif src_item.is_file():
                (dst_p / rel_item).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_item, dst_p / rel_item)
        scripts_str = str(REPO / "scripts")
        if scripts_str not in sys.path:
            sys.path.insert(0, scripts_str)
        import jstack_core as core

        cfg = json.loads((stage / "jstack.json").read_text(encoding="utf-8"))
        pstack_dirs = {Path(rel).parent for _, src, rel in core.workflow_entries(cfg) if src == "pstack"}
        for rel in sorted(pstack_dirs):
            shutil.copytree(up_p / rel, dst_p / rel, ignore=base_ignore)
        (dst_p / "README.md").write_text("# pstack\n", encoding="utf-8")
        (dst_p / "skills/poteto-help/SKILL.md").write_text(
            "---\nname: poteto-help\ndescription: help\n---\n# poteto-help\n",
            encoding="utf-8",
        )

        cfg["sources"]["pstack"]["tree"] = core.tree_hash(stage / "upstream/pstack")
        (stage / "jstack.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        core.build_dist(stage)
        os.replace(stage, tpl)

    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tpl / "jstack.json", dst / "jstack.json")
    shutil.copytree(tpl / "skills", dst / "skills")
    shutil.copytree(tpl / "upstream", dst / "upstream")
    if include_dist:
        shutil.copytree(tpl / "dist", dst / "dist")
    if include_scripts:
        shutil.copy2(REPO / "jstack", dst / "jstack")
        (dst / "jstack").chmod(0o755)
        shutil.copytree(REPO / "scripts", dst / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dst


def get_shared_mini_jstack() -> Path:
    """Return path to `jstack` executable in a per-process cached slim workspace (with tests/bash32-compat.sh)."""
    ws = _tpl_root() / "shared-mini-repo"
    if not (ws / "jstack").is_file():
        stage = _tpl_root() / "shared-mini-repo-building"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        make_mini_workspace(stage, include_scripts=True, include_dist=True)
        (stage / "tests").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "tests/bash32-compat.sh", stage / "tests/bash32-compat.sh")
        (stage / "tests/bash32-compat.sh").chmod(0o755)
        os.replace(stage, ws)
    return ws / "jstack"


def init_git_repo(
    path: Path,
    *,
    branch: str = "main",
    seed_file: str = "README.md",
    seed_text: str = "init\n",
    extra_files: tuple[tuple[str, str], ...] = (),
) -> str:
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        key = (branch, seed_file, seed_text, extra_files)
        if key not in _GIT_TPLS:
            tpl = _tpl_root() / f"git-{len(_GIT_TPLS)}"
            tpl.mkdir(parents=True)
            run_cmd(["git", "init", "-qb", branch], cwd=tpl)
            for k, v in (
                ("user.name", "Tester"),
                ("user.email", "tester@example.com"),
                ("commit.gpgsign", "false"),
                ("gc.auto", "0"),
                ("maintenance.auto", "false"),
                ("core.trustctime", "false"),
                ("core.checkStat", "minimal"),
            ):
                run_cmd(["git", "config", k, v], cwd=tpl)
            if seed_file:
                sf = tpl / seed_file
                sf.parent.mkdir(parents=True, exist_ok=True)
                sf.write_text(seed_text, encoding="utf-8")
                run_cmd(["git", "add", seed_file], cwd=tpl)
                run_cmd(["git", "commit", "-qm", "init"], cwd=tpl)
            if extra_files:
                for rel, content in extra_files:
                    ef = tpl / rel
                    ef.parent.mkdir(parents=True, exist_ok=True)
                    ef.write_text(content, encoding="utf-8")
                run_cmd(["git", "add", "-A"], cwd=tpl)
                run_cmd(["git", "commit", "-qm", "seed"], cwd=tpl)
            _GIT_TPLS[key] = (tpl, run_cmd(["git", "rev-parse", "HEAD"], cwd=tpl).stdout.strip())
        tpl, sha = _GIT_TPLS[key]
        shutil.copytree(tpl / ".git", path / ".git")
        for rel in ([seed_file] if seed_file else []) + [r for r, _ in extra_files]:
            dst = path / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tpl / rel, dst)
        return sha
    run_cmd(["git", "init", "-b", branch], cwd=path)
    for k, v in (
        ("user.name", "Tester"),
        ("user.email", "tester@example.com"),
        ("commit.gpgsign", "false"),
        ("gc.auto", "0"),
        ("maintenance.auto", "false"),
    ):
        run_cmd(["git", "config", k, v], cwd=path)
    if seed_file:
        (path / seed_file).write_text(seed_text, encoding="utf-8")
        run_cmd(["git", "add", seed_file], cwd=path)
        run_cmd(["git", "commit", "-m", "init"], cwd=path)
    return run_cmd(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()
