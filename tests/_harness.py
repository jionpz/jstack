from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
CHECK_SH = REPO / "scripts/jstack-check.sh"
USER_INSTALL_SH = REPO / "scripts/user-install.sh"
SMOKE_SH = REPO / "scripts/jstack-smoke.sh"
FLOW_SRC = REPO / "src/flow"
FLOW_BUILT = REPO / "plugins/flow"
FLOW_ROUTE = FLOW_SRC / "skills/route"
FLOW_HOOKS = FLOW_SRC / "hooks"
PROJECT_INSTALL = REPO / "scripts/project-install.py"
STAGE_SH = FLOW_BUILT / "skills/route/stage.sh"
LOCATE_SH = FLOW_BUILT / "skills/route/locate.sh"
PROMPT_SH = FLOW_BUILT / "hooks/prompt.sh"
STOP_SH = FLOW_BUILT / "hooks/stop.sh"


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


# 与 src/flow/hooks/hooks.py 的 ENV_SIDS 一致：宿主会话的 id 不得泄漏进被测子进程。
_SID_VARS = ("JSTACK_SESSION_ID", "PI_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CURSOR_CONVERSATION_ID", "CODEX_SESSION_ID")


def _base_env() -> dict[str, str]:
    res = {k: v for k, v in os.environ.items() if k not in _SID_VARS}
    res["PYTHONDONTWRITEBYTECODE"] = "1"
    return res


def run_cmd(argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
            input: str | None = None, timeout: int = 60, keep_env: bool = True) -> subprocess.CompletedProcess[str]:
    merged = (_base_env() if keep_env else {}) if env is None else ({**_base_env(), **env} if keep_env else env)
    return subprocess.run(argv, cwd=cwd, env=merged, input=input, capture_output=True, text=True, timeout=timeout, check=False)


class IsolatedEnv:
    def __init__(self, prefix: str = "js-tmp-") -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix=prefix)
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.bin_dir = self.base / "bin"
        self.state_dir = self.base / "state/sessions"
        self.cache_dir = self.base / "xdg-cache"
        self.cas_dir = self.base / "cas"
        self.user_cfg = self.base / "jstack-user.json"
        for d in (self.home, self.bin_dir, self.state_dir, self.cache_dir, self.cas_dir):
            d.mkdir(parents=True, exist_ok=True)

    def cleanup(self) -> None:
        for p in self.base.rglob("*"):
            try:
                if p.is_dir() and not p.is_symlink():
                    os.chmod(p, 0o755)
            except OSError:
                pass
        self._tmp.cleanup()

    def env(self, extra: dict[str, str] | None = None, *, inherit_path: bool = True) -> dict[str, str]:
        path = f"{self.bin_dir}:{os.environ.get('PATH', '')}" if inherit_path else str(self.bin_dir)
        res = {
            "HOME": str(self.home),
            "PATH": path,
            "JSTACK_STATE_DIR": str(self.state_dir),
            "XDG_CACHE_HOME": str(self.cache_dir),
            "JSTACK_CAS_DIR": str(self.cas_dir),
            "JSTACK_USER_CONFIG": str(self.user_cfg),
            "PI_AGENT_DIR": str(self.home / ".pi/agent"),
            "OMP_PLUGINS_DIR": str(self.home / ".omp/plugins"),
            "CURSOR_PLUGINS_DIR": str(self.home / ".cursor/plugins"),
            "CODEX_HOME": str(self.home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "TMPDIR": str(self.base),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if extra:
            res.update(extra)
        return res

    def write_shim(self, name: str, script: str) -> Path:
        p = self.bin_dir / name
        p.write_text(script, encoding="utf-8")
        p.chmod(0o755)
        return p


def init_git_repo(path: Path, *, with_origin: Path | None = None, branch: str = "main", seed_file: str = "README.md", seed_text: str = "init\n") -> str:
    path.mkdir(parents=True, exist_ok=True)
    run_cmd(["git", "init", "-b", branch], cwd=path)
    run_cmd(["git", "config", "user.name", "Tester"], cwd=path)
    run_cmd(["git", "config", "user.email", "tester@example.com"], cwd=path)
    run_cmd(["git", "config", "commit.gpgsign", "false"], cwd=path)
    if seed_file:
        (path / seed_file).write_text(seed_text, encoding="utf-8")
        run_cmd(["git", "add", seed_file], cwd=path)
        run_cmd(["git", "commit", "-m", "init"], cwd=path)
    if with_origin is not None:
        run_cmd(["git", "init", "--bare", str(with_origin)])
        run_cmd(["git", "remote", "add", "origin", str(with_origin)], cwd=path)
        run_cmd(["git", "push", "-u", "origin", branch], cwd=path)
    return run_cmd(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()


def extract_shell_func(paths: list[Path] | Path, name: str) -> str:
    srcs = [paths] if isinstance(paths, Path) else paths
    start = f"{name}() {{"
    for src in srcs:
        if not src.is_file():
            continue
        lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
        idx = next((i for i, ln in enumerate(lines) if ln.startswith(start)), None)
        if idx is not None:
            out = [lines[idx]]
            for ln in lines[idx + 1 :]:
                out.append(ln)
                if ln in ("}\n", "}"):
                    return "".join(out)
    raise AssertionError(f"shell function {name} not found")
