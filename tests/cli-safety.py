from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
PROJECT_INSTALL = REPO / "scripts/project-install.py"


def run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env is not None:
        merged.update(env)
    return subprocess.run(
        args,
        cwd=cwd or REPO,
        env=merged,
        text=True,
        capture_output=True,
        check=False,
    )


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


def extract_jstack_funcs(names: list[str]) -> str:
    sources = [JSTACK, REPO / "scripts/jstack-check.sh", REPO / "scripts/user-install.sh"]
    snippets = []
    for name in names:
        start = f"{name}() {{"
        chunk = None
        for src in sources:
            if not src.is_file():
                continue
            lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
            idx = next((i for i, line in enumerate(lines) if line.startswith(start)), None)
            if idx is not None:
                chunk = [lines[idx]]
                for line in lines[idx + 1 :]:
                    chunk.append(line)
                    if line == "}\n" or line == "}":
                        break
                break
        if chunk is None:
            raise AssertionError(f"jstack 中找不到函数 {name}")
        snippets.append("".join(chunk))
    return "\n".join(snippets)


class CliSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_f1_exec_subcommands_do_not_leak_tmpdir(self) -> None:
        tmpdir = self.base / "tmp"
        tmpdir.mkdir()
        env = {"TMPDIR": str(tmpdir)}
        for cmd in (
            [str(JSTACK), "managed-export", "--route"],
            [str(JSTACK), "tools", "export"],
            [str(JSTACK), "report", "--help"],
            [str(JSTACK), "run", "--help"],
        ):
            res = run_cmd(cmd, env=env)
            self.assertEqual(res.returncode, 0, f"{cmd} 失败: {res.stderr}")
            self.assertEqual(list(tmpdir.iterdir()), [], f"{cmd} 泄漏了临时目录")

    def test_f2_pi_recommended_atomic_write_preserves_mode(self) -> None:
        repo = self.base / "repo"
        settings = repo / ".pi/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"theme":"dark"}\n', encoding="utf-8")
        settings.chmod(0o600)

        res = run_cmd(
            [
                sys.executable,
                "-IB",
                str(PROJECT_INSTALL),
                "pi-recommended",
                "--scope",
                "project",
                "--repo",
                str(repo),
                "--stage-project-declaration",
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "dark")
        self.assertIn("npm:@tintinweb/pi-subagents@0.23.2", data["packages"])
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        leftovers = [p.name for p in settings.parent.iterdir() if p.name.startswith(".settings-")]
        self.assertEqual(leftovers, [])

    def test_f4_stages_file_rejects_escape_and_symlink_escape(self) -> None:
        funcs = extract_jstack_funcs(["repo_config_errors"])
        outside = self.base / "outside.md"
        outside.write_text(
            "# x\n\n## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | x | `flow:execute` |\n",
            encoding="utf-8",
        )

        cases = [
            ("relative_escape", "../../etc/passwd", True),
            ("absolute_escape", str(outside), True),
            ("symlink_escape", ".jstack/link.md", True),
            ("valid_local", ".jstack/local.md", False),
        ]
        for label, cfg_val, expect_err in cases:
            repo = self.base / f"repo-{label}"
            (repo / ".jstack").mkdir(parents=True)
            (repo / ".git").mkdir()
            if label == "symlink_escape":
                (repo / ".jstack/link.md").symlink_to(outside)
            elif label == "valid_local":
                (repo / ".jstack/local.md").write_text(outside.read_text(encoding="utf-8"), encoding="utf-8")
            (repo / ".jstack/config.json").write_text(json.dumps({"stages_file": cfg_val}), encoding="utf-8")

            script = f"set -u\nROOT={str(REPO)!r}\n{funcs}\nrepo_config_errors \"$1\"\n"
            res = run_cmd([bash_exe(), "-c", script, "_", str(repo)])
            if expect_err:
                self.assertNotEqual(res.returncode, 0, f"{label} 应被拒绝")
                self.assertIn("stages_file 不能越出仓库根目录", res.stdout)
            else:
                self.assertEqual(res.returncode, 0, f"{label} 应合法：{res.stdout}{res.stderr}")

    def test_f5_sync_atomic_rerunnable_and_updates_cursor(self) -> None:
        checkout = self.base / "jstack-copy"
        checkout.mkdir()
        for rel in (
            "jstack",
            "scripts",
            "upstream/pstack",
            "upstream/pstack.lock.json",
            "patches/pstack",
            "patches/pstack-cursor",
            "plugins/pstack",
            "plugins/pstack-cursor",
        ):
            src = REPO / rel
            dst = checkout / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy2(src, dst)

        for args in (
            ["git", "-C", str(checkout), "init", "-q", "-b", "main"],
            ["git", "-C", str(checkout), "config", "user.name", "tester"],
            ["git", "-C", str(checkout), "config", "user.email", "tester@example.invalid"],
            ["git", "-C", str(checkout), "add", "."],
            ["git", "-C", str(checkout), "commit", "-qm", "baseline"],
        ):
            res = run_cmd(args)
            self.assertEqual(res.returncode, 0, res.stderr)

        upstream_src = self.base / "upstream-src"
        target_tree = upstream_src / "harness/pstack/claude-code"
        shutil.copytree(REPO / "upstream/pstack", target_tree)
        manifest = target_tree / ".claude-plugin/plugin.json"
        manifest_obj = json.loads(manifest.read_text(encoding="utf-8"))
        manifest_obj["version"] = "0.15.99"
        manifest.write_text(json.dumps(manifest_obj, indent=2) + "\n", encoding="utf-8")
        sentinel = target_tree / "skills/poteto-mode/SYNC_SENTINEL.md"
        sentinel.write_text("sync sentinel\n", encoding="utf-8")
        for args in (
            ["git", "-C", str(upstream_src), "init", "-q", "-b", "main"],
            ["git", "-C", str(upstream_src), "config", "user.name", "upstream"],
            ["git", "-C", str(upstream_src), "config", "user.email", "upstream@example.invalid"],
            ["git", "-C", str(upstream_src), "add", "."],
            ["git", "-C", str(upstream_src), "commit", "-qm", "bump 0.15.99"],
        ):
            res = run_cmd(args)
            self.assertEqual(res.returncode, 0, res.stderr)

        broken_patch = checkout / "patches/pstack/9999-broken.patch"
        broken_patch.write_text(
            "diff --git a/nonexistent.txt b/nonexistent.txt\n"
            "--- a/nonexistent.txt\n"
            "+++ b/nonexistent.txt\n"
            "@@ -1 +1 @@\n"
            "-old\n"
            "+new\n",
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(checkout), "add", "patches/pstack/9999-broken.patch"])
        run_cmd(["git", "-C", str(checkout), "commit", "-qm", "add broken patch"])

        git_env = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.file://{upstream_src}.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/cursor/plugins.git",
        }
        fail_sync = run_cmd([str(checkout / "jstack"), "sync", "pstack", "main"], cwd=checkout, env=git_env)
        self.assertNotEqual(fail_sync.returncode, 0, "补丁失败时 sync 必须返回非 0")
        dirty = run_cmd(["git", "-C", str(checkout), "status", "--porcelain"])
        self.assertEqual(dirty.stdout.strip(), "", f"sync 失败后工作树必须干净：{dirty.stdout}")

        broken_patch.unlink()
        ok_sync = run_cmd([str(checkout / "jstack"), "sync", "pstack", "main"], cwd=checkout, env=git_env)
        self.assertEqual(ok_sync.returncode, 0, f"移除坏补丁后重跑 sync 应成功：{ok_sync.stdout}{ok_sync.stderr}")
        lock = json.loads((checkout / "upstream/pstack.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["version"], "0.15.99")
        self.assertTrue((checkout / "plugins/pstack/skills/poteto-mode/SYNC_SENTINEL.md").is_file())
        self.assertTrue((checkout / "plugins/pstack-cursor/skills/poteto-mode/SYNC_SENTINEL.md").is_file())
        pstack_ver = json.loads((checkout / "plugins/pstack/.claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
        cursor_ver = json.loads((checkout / "plugins/pstack-cursor/.cursor-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
        self.assertTrue(pstack_ver.startswith("0.15.99+jstack."), pstack_ver)
        self.assertTrue(cursor_ver.startswith("0.15.99+jstack."), cursor_ver)

    def test_f6_doctor_worktree_submodule_and_relative_repo(self) -> None:
        empty_home = self.base / "home"
        empty_home.mkdir()
        main_repo = self.base / "main-repo"
        main_repo.mkdir()
        for args in (
            ["git", "-C", str(main_repo), "init", "-q", "-b", "main"],
            ["git", "-C", str(main_repo), "config", "user.name", "tester"],
            ["git", "-C", str(main_repo), "config", "user.email", "tester@example.invalid"],
        ):
            self.assertEqual(run_cmd(args).returncode, 0)
        (main_repo / "README.md").write_text("demo\n", encoding="utf-8")
        self.assertEqual(run_cmd(["git", "-C", str(main_repo), "add", "README.md"]).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(main_repo), "commit", "-qm", "init"]).returncode, 0)

        inst = run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--vendor-mode", "committed", "--repo", str(main_repo)])
        self.assertEqual(inst.returncode, 0, inst.stdout + inst.stderr)
        self.assertEqual(run_cmd(["git", "-C", str(main_repo), "add", "."]).returncode, 0)
        self.assertEqual(run_cmd(["git", "-C", str(main_repo), "commit", "-qm", "install jstack"]).returncode, 0)

        worktree = self.base / "wt-repo"
        self.assertEqual(
            run_cmd(["git", "-C", str(main_repo), "worktree", "add", "-q", str(worktree), "-b", "wt"]).returncode,
            0,
        )

        parent_repo = self.base / "parent-repo"
        parent_repo.mkdir()
        for args in (
            ["git", "-C", str(parent_repo), "init", "-q", "-b", "main"],
            ["git", "-C", str(parent_repo), "config", "user.name", "tester"],
            ["git", "-C", str(parent_repo), "config", "user.email", "tester@example.invalid"],
            [
                "git",
                "-C",
                str(parent_repo),
                "-c",
                "protocol.file.allow=always",
                "submodule",
                "add",
                "-q",
                f"file://{main_repo}",
                "sub",
            ],
        ):
            res = run_cmd(args)
            self.assertEqual(res.returncode, 0, res.stderr)

        env = {
            "HOME": str(empty_home),
            "CLAUDE_CONFIG_DIR": str(empty_home / ".claude"),
            "PI_AGENT_DIR": str(empty_home / ".pi/agent"),
            "OMP_PLUGINS_DIR": str(empty_home / ".omp/plugins"),
            "CURSOR_PLUGINS_DIR": str(empty_home / ".cursor/plugins"),
            "CODEX_HOME": str(empty_home / ".codex"),
        }

        for label, cwd, extra in (
            ("worktree", worktree, []),
            ("submodule", parent_repo / "sub", []),
            ("relative_repo", self.base, ["--repo", "./main-repo"]),
        ):
            res = run_cmd([str(JSTACK), "doctor", "--json", "--no-fail", *extra], cwd=cwd, env=env)
            self.assertEqual(res.returncode, 0, f"{label} doctor 失败：{res.stderr}")
            rows = json.loads(res.stdout)
            vendor_rows = {row["plugin"]: row["lock"] for row in rows if row["harness"] == "vendor"}
            self.assertEqual(
                vendor_rows,
                {"flow": "ok", "pstack": "ok", "spec": "ok"},
                f"{label} 未识别 vendor：{rows}",
            )

    def test_f7_tree_hash_cross_platform_and_empty(self) -> None:
        empty_dir = self.base / "empty"
        empty_dir.mkdir()
        pop_dir = self.base / "pop"
        (pop_dir / "sub").mkdir(parents=True)
        (pop_dir / "node_modules").mkdir(parents=True)
        (pop_dir / "a.txt").write_text("alpha\n", encoding="utf-8")
        (pop_dir / "sub/b.txt").write_text("beta\n", encoding="utf-8")
        (pop_dir / ".DS_Store").write_text("junk", encoding="utf-8")
        (pop_dir / "node_modules/x.js").write_text("ignored", encoding="utf-8")

        def make_bin(name: str, tool: str) -> Path:
            bin_dir = self.base / name
            bin_dir.mkdir()
            for cmd in ("find", "sort", "xargs", "awk", "mktemp", "rm", "dirname"):
                real = shutil.which(cmd)
                self.assertIsNotNone(real, f"缺少工具 {cmd}")
                (bin_dir / cmd).symlink_to(real)  # type: ignore[arg-type]
            wrapper = bin_dir / tool
            wrapper.write_text(
                f"""#!{sys.executable}
import hashlib, sys
args = sys.argv[1:]
while args and args[0] in ("-a", "256"):
    args = args[1:]
if not args:
    h = hashlib.sha256(sys.stdin.buffer.read()).hexdigest()
    print(f"{{h}}  -")
else:
    for p in args:
        with open(p, "rb") as f:
            h = hashlib.sha256(f.read()).hexdigest()
        print(f"{{h}}  {{p}}")
""",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            return bin_dir

        bin_sum = make_bin("bin-sha256sum", "sha256sum")
        bin_shasum = make_bin("bin-shasum", "shasum")
        funcs = extract_jstack_funcs(["sha256_stdin", "tree_hash"])
        script = f"set -eu\ndie() {{ echo \"$*\" >&2; exit 1; }}\n{funcs}\ntree_hash \"$1\"\n"

        expected_empty = hashlib.sha256(b"").hexdigest()
        res_empty_sum = run_cmd([bash_exe(), "-c", script, "_", str(empty_dir)], env={"PATH": str(bin_sum)})
        res_empty_shasum = run_cmd([bash_exe(), "-c", script, "_", str(empty_dir)], env={"PATH": str(bin_shasum)})
        self.assertEqual(res_empty_sum.returncode, 0, res_empty_sum.stderr)
        self.assertEqual(res_empty_shasum.returncode, 0, res_empty_shasum.stderr)
        self.assertEqual(res_empty_sum.stdout.strip(), expected_empty)
        self.assertEqual(res_empty_shasum.stdout.strip(), expected_empty)

        res_pop_sum = run_cmd([bash_exe(), "-c", script, "_", str(pop_dir)], env={"PATH": str(bin_sum)})
        res_pop_shasum = run_cmd([bash_exe(), "-c", script, "_", str(pop_dir)], env={"PATH": str(bin_shasum)})
        res_pop_native = run_cmd([bash_exe(), "-c", script, "_", str(pop_dir)])
        self.assertEqual(res_pop_sum.returncode, 0, res_pop_sum.stderr)
        self.assertEqual(res_pop_shasum.returncode, 0, res_pop_shasum.stderr)
        self.assertEqual(res_pop_native.returncode, 0, res_pop_native.stderr)
        self.assertEqual(res_pop_sum.stdout.strip(), res_pop_shasum.stdout.strip())
        self.assertEqual(res_pop_sum.stdout.strip(), res_pop_native.stdout.strip())

    def test_f9_codex_agents_preserve_dashes_and_triple_quotes(self) -> None:
        repo = self.base / "repo-codex"
        vendor = repo / ".jstack/vendor"
        agents_dir = vendor / "plugins/pstack/agents"
        agents_dir.mkdir(parents=True)

        poteto_body = "\n# Title\n\n---\n\nKeep ```bash\necho '''hi'''\n```\n\n---"
        sicko_body = "\nLine 1\n---\nLine 2 '''quoted''' and \"double\" and \\slash"
        (agents_dir / "poteto-agent.md").write_text(
            "---\nname: poteto-agent\ndescription: A \"quoted\" \\desc\n---\n" + poteto_body + "\n",
            encoding="utf-8",
        )
        (agents_dir / "comment-sicko.md").write_text(
            "---\nname: comment-sicko\ndescription: Simple desc\n---\n" + sicko_body + "\n",
            encoding="utf-8",
        )

        res = run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "stage-codex-agents", str(repo), str(vendor)])
        self.assertEqual(res.returncode, 0, res.stderr)

        for name, expected_desc, expected_body in (
            ("poteto-agent", 'A "quoted" \\desc', poteto_body),
            ("comment-sicko", "Simple desc", sicko_body),
        ):
            toml_text = (repo / f".codex/agents/{name}.toml").read_text(encoding="utf-8")
            try:
                import tomllib  # Python 3.11+

                parsed = tomllib.loads(toml_text)
                self.assertEqual(parsed["name"], name)
                self.assertEqual(parsed["description"], expected_desc)
                self.assertEqual(parsed["developer_instructions"], expected_body)
            except ModuleNotFoundError:
                pass
            lines = toml_text.splitlines()
            self.assertEqual(lines[1], f"name = {json.dumps(name)}")
            self.assertEqual(lines[2], f"description = {json.dumps(expected_desc)}")
            self.assertTrue(lines[3].startswith("developer_instructions = "))
            rhs = lines[3].split(" = ", 1)[1]
            self.assertEqual(json.loads(rhs), expected_body)

    def test_f10_project_install_sigterm_cleanup(self) -> None:
        repo = self.base / "repo-sigterm"
        repo.mkdir()
        target = repo / "existing.txt"
        target.write_text("original", encoding="utf-8")
        ready = self.base / "ready"

        runner = self.base / "run_apply.py"
        runner.write_text(
            f"""import importlib.util, os, sys, time
from pathlib import Path

spec = importlib.util.spec_from_file_location("project_install", {str(PROJECT_INSTALL)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

orig_replace = os.replace
calls = 0
def slow_replace(src, dst):
    global calls
    orig_replace(src, dst)
    calls += 1
    if calls == 1:
        Path({str(ready)!r}).write_text("ready", encoding="utf-8")
        time.sleep(10)

os.replace = slow_replace
try:
    mod.apply_changes(Path({str(repo)!r}), {{"existing.txt": b"updated", "new.txt": b"added"}}, False)
except mod.TerminatedError:
    sys.exit(143)
""",
            encoding="utf-8",
        )

        proc = subprocess.Popen([sys.executable, "-IB", str(runner)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.monotonic() + 5.0
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(ready.exists(), "子进程未进入 apply_changes")
        proc.send_signal(signal.SIGTERM)
        _, stderr = proc.communicate(timeout=5)
        self.assertNotEqual(proc.returncode, 0, stderr.decode(errors="replace"))
        self.assertEqual(target.read_text(encoding="utf-8"), "original")
        self.assertFalse((repo / "new.txt").exists())
        leftovers = list(repo.glob(".jstack-install-*"))
        self.assertEqual(leftovers, [], f"SIGTERM 后残留临时目录：{leftovers}")

    def test_147_dogfood_vendor_drift_guard(self) -> None:
        fake_root = self.base / "dogfood-root"
        (fake_root / ".claude-plugin").mkdir(parents=True)
        (fake_root / ".jstack/vendor/.claude-plugin").mkdir(parents=True)
        shutil.copy2(REPO / ".claude-plugin/marketplace.json", fake_root / ".claude-plugin/marketplace.json")
        shutil.copy2(REPO / ".claude-plugin/marketplace.json", fake_root / ".jstack/vendor/.claude-plugin/marketplace.json")
        for p in ("pstack", "spec", "flow"):
            shutil.copytree(REPO / f"plugins/{p}", fake_root / f"plugins/{p}")
            shutil.copytree(REPO / f"plugins/{p}", fake_root / f".jstack/vendor/plugins/{p}")

        funcs = extract_jstack_funcs(["sha256_stdin", "tree_hash", "check_dogfood_vendor"])
        script = (
            "set -eu\n"
            f"ROOT={str(fake_root)!r}\n"
            'PLUGINS="pstack spec flow"\n'
            'say() { printf "%s\\n" "$*"; }\n'
            'die() { printf "%s\\n" "$*" >&2; exit 1; }\n'
            f"{funcs}\n"
            "check_dogfood_vendor\n"
        )
        ok = run_cmd([bash_exe(), "-c", script])
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("dogfood .jstack/vendor 与当前 plugins/ 构建树一致", ok.stdout)

        verify_skill = fake_root / "plugins/flow/skills/verify/SKILL.md"
        verify_skill.write_text(verify_skill.read_text(encoding="utf-8") + "\n<!-- drift -->\n", encoding="utf-8")
        bad = run_cmd([bash_exe(), "-c", script])
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("dogfood .jstack/vendor 与当前 plugins/ 构建树不一致", bad.stdout)
        self.assertIn("plugins/flow", bad.stdout)

    def test_140_install_pi_does_not_auto_install_third_party_package(self) -> None:
        fake_root = self.base / "pi-root"
        (fake_root / "scripts").mkdir(parents=True)
        shutil.copy2(REPO / "package.json", fake_root / "package.json")
        shutil.copy2(REPO / "scripts/project-install.py", fake_root / "scripts/project-install.py")
        shutil.copytree(REPO / "plugins/pstack/agents", fake_root / "plugins/pstack/agents")

        fake_home = self.base / "home"
        fake_pi = fake_home / ".pi/agent"
        fake_bin = self.base / "bin"
        fake_pi.mkdir(parents=True)
        fake_bin.mkdir()
        (fake_bin / "pi").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (fake_bin / "pi").chmod(0o755)

        funcs = extract_jstack_funcs(["cmd_install_pi"])
        script = (
            "set -eu\n"
            f"ROOT={str(fake_root)!r}\n"
            'say() { printf "%s\\n" "$*"; }\n'
            'die() { printf "jstack: %s\\n" "$*" >&2; exit 1; }\n'
            'install_pi_recommended() { echo "UNEXPECTED_THIRD_PARTY_INSTALL" >&2; return 99; }\n'
            f"{funcs}\n"
            "cmd_install_pi\n"
        )
        res = run_cmd(
            [bash_exe(), "-c", script],
            env={"HOME": str(fake_home), "PI_AGENT_DIR": str(fake_pi), "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("UNEXPECTED_THIRD_PARTY_INSTALL", res.stderr)
        self.assertIn("可选的 Pi 子代理包未自动安装", res.stdout)
        self.assertFalse((fake_pi / "settings.json").exists())

    def test_140_retire_trellis_removed(self) -> None:
        self.assertFalse((REPO / "scripts/retire-trellis.py").exists())
        self.assertFalse((REPO / "tests/retire-trellis.py").exists())
        res = run_cmd([str(JSTACK), "retire", "trellis"])
        self.assertEqual(res.returncode, 2)

    def test_t4_zero_rsync_jq_project_lifecycle_and_must_stop_warning(self) -> None:
        repo = self.base / "repo-no-rsync-jq"
        repo.mkdir()
        for cmd in (
            ["git", "-C", str(repo), "init", "-q", "-b", "main"],
            ["git", "-C", str(repo), "config", "user.name", "tester"],
            ["git", "-C", str(repo), "config", "user.email", "tester@example.invalid"],
            ["git", "-C", str(repo), "commit", "--allow-empty", "-qm", "init"],
        ):
            self.assertEqual(run_cmd(cmd).returncode, 0)

        # Build a clean PATH containing git/bash/python3/standard coreutils, excluding rsync and jq.
        clean_bin = self.base / "clean-bin"
        clean_bin.mkdir()
        for tool in ("git", "bash", "sh", "python3", "dirname", "awk", "sed", "grep", "cat", "rm", "mkdir", "cp", "mv", "printf", "env", "tr", "wc", "mktemp", "uname", "date"):
            found = shutil.which(tool)
            if found:
                (clean_bin / tool).symlink_to(found)
        env = {
            "PATH": str(clean_bin),
            "HOME": str(self.base / "home-clean"),
            "JSTACK_CAS_DIR": str(self.base / "cas-clean"),
        }
        (self.base / "home-clean").mkdir()

        self.assertEqual(run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(repo)], env=env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "refresh", "--repo", str(repo)], env=env).returncode, 0)
        (repo / ".jstack/config.json").write_text('{"must_stop_enabled": true}\n', encoding="utf-8")
        doc = run_cmd([str(JSTACK), "doctor", "--repo", str(repo)], env={"HOME": env["HOME"], "JSTACK_CAS_DIR": env["JSTACK_CAS_DIR"]})
        self.assertEqual(doc.returncode, 0, doc.stderr)
        self.assertIn("must_stop_enabled", doc.stderr)
        self.assertIn("docs/harness/permissions.md", doc.stderr)
        (repo / ".jstack/config.json").unlink()
        shutil.rmtree(repo / ".jstack/vendor")
        self.assertEqual(run_cmd([str(JSTACK), "hydrate", "--repo", str(repo)], env=env).returncode, 0)
        self.assertEqual(run_cmd([str(JSTACK), "uninstall", "--scope", "project", "--repo", str(repo)], env=env).returncode, 0)


if __name__ == "__main__":
    unittest.main()
