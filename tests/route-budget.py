from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
ROUTE_DIR = REPO / "src/flow/skills/route"
FLOW_BUILT = REPO / "plugins/flow"


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


def extract_func(name: str) -> str:
    start = f"{name}() {{"
    for src in (JSTACK, REPO / "scripts/jstack-check.sh"):
        lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
        idx = next((i for i, line in enumerate(lines) if line.startswith(start)), None)
        if idx is not None:
            out = [lines[idx]]
            for line in lines[idx + 1 :]:
                out.append(line)
                if line == "}\n" or line == "}":
                    break
            return "".join(out)
    raise AssertionError(f"jstack 中找不到 {name}")


def estimate_tokens(text: str) -> int:
    """Conservative BPE-style upper bound matching English ASCII + CJK text."""
    ascii_bytes = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_chars = sum(1 for ch in text if ord(ch) >= 128)
    return math.ceil(ascii_bytes / 3.8 + non_ascii_chars * 1.5)


def extract_yaml_frontmatter(skill_md: Path) -> str:
    lines = skill_md.read_text(encoding="utf-8").splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        raise AssertionError(f"{skill_md} 缺少 YAML frontmatter")
    out: list[str] = []
    for line in lines[1:]:
        if line.rstrip("\r\n") == "---":
            return "".join(out)
        out.append(line)
    raise AssertionError(f"{skill_md} 的 YAML frontmatter 未闭合")


def extract_managed_route_block(agents_md: Path) -> str:
    text = agents_md.read_text(encoding="utf-8")
    m = re.search(
        r"<!-- BEGIN jstack:route -->\s*(.*?)\s*<!-- END jstack:route -->",
        text,
        re.DOTALL,
    )
    if not m:
        raise AssertionError(f"{agents_md} 缺少受管 jstack:route 区块")
    return m.group(1)


class RouteBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_route_skill_within_8kb_and_check_passes(self) -> None:
        skill = ROUTE_DIR / "SKILL.md"
        size = skill.stat().st_size
        self.assertLessEqual(size, 8192, f"route/SKILL.md 体积 {size} > 8192")
        func = extract_func("check_route_budget")
        script = f"set -eu\nROOT={str(REPO)!r}\nsay() {{ printf '%s\\n' \"$*\"; }}\n{func}\ncheck_route_budget\n"
        res = subprocess.run([bash_exe(), "-c", script], text=True, capture_output=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("route/SKILL.md 体积符合预算", res.stdout)

    def test_check_route_budget_fails_over_8192_bytes(self) -> None:
        fake_root = self.base / "fake-repo"
        route = fake_root / "src/flow/skills/route"
        hooks = fake_root / "src/flow/hooks"
        route.mkdir(parents=True)
        hooks.mkdir(parents=True)
        (route / "SKILL.md").write_bytes(b"a" * 8193)
        shutil.copy2(ROUTE_DIR / "commands.txt", route / "commands.txt")
        shutil.copy2(ROUTE_DIR / "stage.sh", route / "stage.sh")
        shutil.copy2(REPO / "src/flow/hooks/prompt.sh", hooks / "prompt.sh")

        func = extract_func("check_route_budget")
        script = f"set -eu\nROOT={str(fake_root)!r}\nsay() {{ printf '%s\\n' \"$*\"; }}\n{func}\ncheck_route_budget\n"
        res = subprocess.run([bash_exe(), "-c", script], text=True, capture_output=True, check=False)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("8192", res.stdout)

    def test_check_route_budget_fails_over_400_byte_frontmatter(self) -> None:
        fake_root = self.base / "fake-fm-repo"
        route = fake_root / "src/flow/skills/route"
        hooks = fake_root / "src/flow/hooks"
        route.mkdir(parents=True)
        hooks.mkdir(parents=True)
        (route / "SKILL.md").write_text(
            "---\nname: route\ndescription: " + ("x" * 410) + "\n---\n# Route\n",
            encoding="utf-8",
        )
        shutil.copy2(ROUTE_DIR / "commands.txt", route / "commands.txt")
        shutil.copy2(ROUTE_DIR / "stage.sh", route / "stage.sh")
        shutil.copy2(REPO / "src/flow/hooks/prompt.sh", hooks / "prompt.sh")

        func = extract_func("check_route_budget")
        script = f"set -eu\nROOT={str(fake_root)!r}\nsay() {{ printf '%s\\n' \"$*\"; }}\n{func}\ncheck_route_budget\n"
        res = subprocess.run([bash_exe(), "-c", script], text=True, capture_output=True, check=False)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("400", res.stdout)

    def test_stage_and_prompt_share_commands_txt_single_source(self) -> None:
        flow_copy = self.base / "flow"
        shutil.copytree(FLOW_BUILT, flow_copy)
        stage = flow_copy / "skills/route/stage.sh"
        prompt = flow_copy / "hooks/prompt.sh"
        commands = flow_copy / "skills/route/commands.txt"

        repo = self.base / "task-repo"
        repo.mkdir()
        state_dir = self.base / "state/sessions"
        env = dict(os.environ)
        env.update({"JSTACK_STATE_DIR": str(state_dir), "JSTACK_SESSION_ID": "budget-sid", "CLAUDE_PLUGIN_ROOT": str(flow_copy)})

        start_res = subprocess.run(
            [bash_exe(), str(stage), "start", "execute,verify"],
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(start_res.returncode, 0, start_res.stderr)

        help_before = subprocess.run([bash_exe(), str(stage), "--help"], cwd=repo, env=env, text=True, capture_output=True)
        self.assertEqual(help_before.returncode, 0, help_before.stderr)
        prompt_before = subprocess.run(
            [bash_exe(), str(prompt)],
            cwd=repo,
            env=env,
            input=json.dumps({"session_id": "budget-sid", "hook_event_name": "UserPromptSubmit", "prompt": "hi"}),
            text=True,
            capture_output=True,
        )
        self.assertEqual(prompt_before.returncode, 0, prompt_before.stderr)
        self.assertIn('evidence "<命令> -> <结果>"', help_before.stdout)
        self.assertIn('evidence "<命令> -> <结果>"', prompt_before.stdout)

        sentinel = 'sentinel-cmd <arg>'
        with commands.open("a", encoding="utf-8") as fh:
            fh.write(f"core\t{sentinel}\t测试单一来源同步\n")

        help_after = subprocess.run([bash_exe(), str(stage), "--help"], cwd=repo, env=env, text=True, capture_output=True)
        self.assertEqual(help_after.returncode, 0, help_after.stderr)
        prompt_after = subprocess.run(
            [bash_exe(), str(prompt)],
            cwd=repo,
            env=env,
            input=json.dumps({"session_id": "budget-sid", "hook_event_name": "UserPromptSubmit", "prompt": "hi"}),
            text=True,
            capture_output=True,
        )
        self.assertEqual(prompt_after.returncode, 0, prompt_after.stderr)
        self.assertIn(sentinel, help_after.stdout)
        self.assertIn(sentinel, prompt_after.stdout)

    def test_steady_state_prompt_and_five_harnesses_resident_budget_under_350_tokens(self) -> None:
        repo = self.base / "installed-repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        install_res = subprocess.run(
            [str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(repo)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(install_res.returncode, 0, install_res.stdout + install_res.stderr)

        flow_root = repo / ".jstack/vendor/plugins/flow"
        stage_sh = flow_root / "skills/route/stage.sh"
        prompt_sh = flow_root / "hooks/prompt.sh"
        state_dir = self.base / "budget-state/sessions"
        env = dict(os.environ)
        env.update(
            {
                "JSTACK_STATE_DIR": str(state_dir),
                "JSTACK_SESSION_ID": "resident-sid",
                "JSTACK_USER_CONFIG": str(self.base / "no-user-config.json"),
            }
        )

        start_res = subprocess.run(
            [bash_exe(), str(stage_sh), "start", "execute,verify,review,land,archive"],
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(start_res.returncode, 0, start_res.stderr)

        payload = json.dumps({"session_id": "resident-sid", "hook_event_name": "UserPromptSubmit", "prompt": "hi"})
        first = subprocess.run(
            [bash_exe(), str(prompt_sh)], cwd=repo, env=env, input=payload, text=True, capture_output=True, check=True
        )
        self.assertGreater(len(first.stdout.splitlines()), 3)

        steady = subprocess.run(
            [bash_exe(), str(prompt_sh)], cwd=repo, env=env, input=payload, text=True, capture_output=True, check=True
        )
        steady_lines = steady.stdout.splitlines()
        self.assertLessEqual(len(steady_lines), 3, steady.stdout)

        harness_dirs = {
            "claude-code": (repo / ".claude/rules/jstack-route.md", repo / ".claude/skills"),
            "pi": (repo / "AGENTS.md", repo / ".agents/skills"),
            "omp": (repo / "AGENTS.md", repo / ".agents/skills"),
            "cursor": (repo / "AGENTS.md", repo / ".agents/skills"),
            "codex": (repo / "AGENTS.md", repo / ".agents/skills"),
        }
        for harness, (guidance_path, skills_dir) in harness_dirs.items():
            guidance = (
                guidance_path.read_text(encoding="utf-8")
                if guidance_path.name == "jstack-route.md"
                else extract_managed_route_block(guidance_path)
            )
            linked = sorted(p for p in skills_dir.iterdir() if (p / "SKILL.md").is_file())
            self.assertEqual([p.name for p in linked], ["route"], f"{harness} 应仅链接 route")
            frontmatter = "\n".join(extract_yaml_frontmatter(p / "SKILL.md") for p in linked)
            total_text = "\n".join([guidance, frontmatter, steady.stdout])
            tokens = estimate_tokens(total_text)
            self.assertLessEqual(
                tokens,
                350,
                f"{harness} 每轮常驻底座估算 {tokens} > 350 tokens:\n{total_text}",
            )


if __name__ == "__main__":
    unittest.main()
