from __future__ import annotations

import json
import os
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
    lines = JSTACK.read_text(encoding="utf-8").splitlines(keepends=True)
    start = f"{name}() {{"
    idx = next((i for i, line in enumerate(lines) if line.startswith(start)), None)
    if idx is None:
        raise AssertionError(f"jstack 中找不到 {name}")
    out = [lines[idx]]
    for line in lines[idx + 1 :]:
        out.append(line)
        if line == "}\n" or line == "}":
            break
    return "".join(out)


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


if __name__ == "__main__":
    unittest.main()
