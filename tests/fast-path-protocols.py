"""Tests for compiled single-hop fast-path protocols and stage.sh receipt integration."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
CHECK_SH = REPO / "scripts/jstack-check.sh"
COMPILER = REPO / "scripts/compile-protocols.py"
BUILT_FLOW = REPO / "plugins/flow"
VENDOR_FLOW = REPO / ".jstack/vendor/plugins/flow"


def _load_compiler():
    spec = importlib.util.spec_from_file_location("compile_protocols", COMPILER)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


COMPILER_MOD = _load_compiler()


def _extract_check_func(path: Path, name: str) -> str:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = f"{name}() {{"
    idx = next((i for i, line in enumerate(lines) if line.startswith(start)), None)
    if idx is None:
        raise AssertionError(f"{path} 中找不到 {name}")
    out = [lines[idx]]
    for line in lines[idx + 1 :]:
        out.append(line)
        if line == "}\n" or line == "}":
            break
    return "".join(out)


class FastPathProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_built_and_vendor_protocols_match_budget_and_risk_tiers(self) -> None:
        built_proto = BUILT_FLOW / "protocols"
        vendor_proto = VENDOR_FLOW / "protocols"
        self.assertTrue(built_proto.is_dir(), f"缺少 {built_proto}")
        self.assertTrue(vendor_proto.is_dir(), f"缺少 {vendor_proto}")

        built_files = sorted(p.name for p in built_proto.glob("*.md"))
        expected = sorted(f"{name}.md" for name in COMPILER_MOD.PROTOCOL_NAMES)
        self.assertEqual(built_files, expected)

        texts: dict[str, str] = {}
        for name in COMPILER_MOD.PROTOCOL_NAMES:
            built_file = built_proto / f"{name}.md"
            vendor_file = vendor_proto / f"{name}.md"
            self.assertTrue(vendor_file.is_file(), f"vendor 缺少 {vendor_file}")
            text = built_file.read_text(encoding="utf-8")
            self.assertEqual(text, vendor_file.read_text(encoding="utf-8"))
            tokens = COMPILER_MOD.check_protocol_text(name, text)
            self.assertLessEqual(tokens, 900, f"{name}.md={tokens} > 900")
            texts[name] = text

        self.assertIn("--size Question investigate", texts["investigate"])
        self.assertIn("STRICT read-only".lower(), texts["investigate"].lower())
        self.assertIn("状态：已回答", texts["investigate"])

        self.assertIn("--size XS", texts["patch"])
        self.assertIn("verify --", texts["patch"])
        self.assertIn("check-receipt", texts["patch"])

        for name in ("feature", "refactor"):
            self.assertIn("1 fresh-context verifier", texts[name])
            self.assertIn("verify --", texts[name])
            self.assertIn("blocked", texts[name])

        self.assertIn("2 independent fresh-context verifiers", texts["epic"])
        self.assertIn("contract lock", texts["epic"])
        self.assertIn("memory.gbrain=true", texts["epic"])

    def test_compiler_deterministic_and_reflects_ssot_gates(self) -> None:
        flow_copy = self.base / "flow"
        shutil.copytree(BUILT_FLOW, flow_copy)
        out1 = self.base / "out1"
        out2 = self.base / "out2"

        for out in (out1, out2):
            res = subprocess.run(
                [sys.executable, "-IB", str(COMPILER), "--root", str(REPO), "--flow-dir", str(flow_copy), "--out-dir", str(out)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

        for name in COMPILER_MOD.PROTOCOL_NAMES:
            self.assertEqual(
                (out1 / f"{name}.md").read_text(encoding="utf-8"),
                (out2 / f"{name}.md").read_text(encoding="utf-8"),
            )

        stages_path = flow_copy / "skills/route/stages.md"
        stages_text = stages_path.read_text(encoding="utf-8")
        sentinel_gate = "Unique gate token XYZ987"
        mutated = stages_text.replace("Route requires direct checks for XS", sentinel_gate)
        self.assertNotEqual(mutated, stages_text)
        stages_path.write_text(mutated, encoding="utf-8")

        out_mut = self.base / "out-mut"
        res_mut = subprocess.run(
            [sys.executable, "-IB", str(COMPILER), "--root", str(REPO), "--flow-dir", str(flow_copy), "--out-dir", str(out_mut)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res_mut.returncode, 0, res_mut.stderr)
        self.assertIn(sentinel_gate, (out_mut / "patch.md").read_text(encoding="utf-8"))

        stages_path.unlink()
        res_missing = subprocess.run(
            [sys.executable, "-IB", str(COMPILER), "--root", str(REPO), "--flow-dir", str(flow_copy), "--out-dir", str(out_mut)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(res_missing.returncode, 0)

    def test_check_fast_path_protocols_guard_rejects_violations(self) -> None:
        func = _extract_check_func(CHECK_SH, "check_fast_path_protocols")
        fake_root = self.base / "fake-repo"
        (fake_root / "scripts").mkdir(parents=True)
        shutil.copy2(COMPILER, fake_root / "scripts/compile-protocols.py")
        shutil.copy2(REPO / "scripts/_export_common.py", fake_root / "scripts/_export_common.py")
        proto_dir = fake_root / "plugins/flow/protocols"
        shutil.copytree(BUILT_FLOW / "protocols", proto_dir)

        def run_guard() -> subprocess.CompletedProcess[str]:
            script = f"set -eu\nROOT={str(fake_root)!r}\nsay() {{ printf '%s\\n' \"$*\"; }}\n{func}\ncheck_fast_path_protocols\n"
            return subprocess.run(["/bin/bash", "-c", script], text=True, capture_output=True, check=False)

        ok = run_guard()
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("<= 900 Tokens", ok.stdout)

        saved_patch = (proto_dir / "patch.md").read_text(encoding="utf-8")

        (proto_dir / "patch.md").write_text(saved_patch + "\nRead SKILL.md next.\n", encoding="utf-8")
        hop = run_guard()
        self.assertNotEqual(hop.returncode, 0)
        self.assertIn("SKILL.md", hop.stdout + hop.stderr)

        (proto_dir / "patch.md").write_text("word " * 1900, encoding="utf-8")
        bloated = run_guard()
        self.assertNotEqual(bloated.returncode, 0)
        self.assertIn("900", bloated.stdout + bloated.stderr)

        (proto_dir / "patch.md").unlink()
        missing = run_guard()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("清单不匹配", missing.stdout + missing.stderr)

    def test_stage_sh_receipt_and_check_receipt_work_end_to_end(self) -> None:
        repo = self.base / "xs-repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "-c", "init.defaultBranch=main", "init", "-q"], check=True)
        (repo / ".jstack").mkdir()
        (repo / ".jstack/config.json").write_text(
            json.dumps({"verify": {"command": "grep -qx 'fixed' app.txt"}, "memory": {"gbrain": False}}),
            encoding="utf-8",
        )
        (repo / "app.txt").write_text("buggy\n", encoding="utf-8")
        git_env = dict(os.environ)
        git_env.update(
            {
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
        )
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "commit", "-qm", "init"], env=git_env, check=True)

        stage_sh = BUILT_FLOW / "skills/route/stage.sh"
        env = dict(git_env)
        env.update(
            {
                "JSTACK_STATE_DIR": str(self.base / "state/sessions"),
                "JSTACK_SESSION_ID": "xs-receipt-sid",
                "JSTACK_USER_CONFIG": str(self.base / "no-user-cfg.json"),
            }
        )

        def run_stage(*args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["/bin/bash", str(stage_sh), *args],
                cwd=repo,
                env=env,
                input=stdin_text,
                text=True,
                capture_output=True,
                check=False,
            )

        self.assertEqual(run_stage("start", "--size", "XS", "execute,verify,land,archive").returncode, 0)
        subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "fix/app"], check=True)
        (repo / "app.txt").write_text("fixed\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "app.txt"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "commit", "-qm", "fix: app"], env=git_env, check=True)
        head_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

        self.assertEqual(run_stage("enter", "verify").returncode, 0)
        rcpt = run_stage("receipt", "--", "test -s app.txt")
        self.assertEqual(rcpt.returncode, 0, rcpt.stdout + rcpt.stderr)
        self.assertIn("tree receipt", rcpt.stdout)
        self.assertEqual(run_stage("verify").returncode, 0)
        self.assertEqual(run_stage("evidence", f"{head_sha} grep -> fixed; tree receipt ok").returncode, 0)

        self.assertEqual(run_stage("enter", "land").returncode, 0)
        chk = run_stage("check-receipt")
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        self.assertEqual(run_stage("land", "commit", head_sha).returncode, 0)
        self.assertEqual(run_stage("enter", "archive").returncode, 0)
        self.assertEqual(run_stage("evidence", "gbrain skipped (memory.gbrain=false)").returncode, 0)

        end_res = run_stage(
            "end",
            "--report-file",
            "-",
            stdin_text="## 目标\nXS 闭环测试\n\n## 状态\ndone\n\n## 改动\napp.txt\n\n## 需要你处理\n无\n",
        )
        self.assertEqual(end_res.returncode, 0, end_res.stdout + end_res.stderr)

    def test_real_repo_managed_export_compatibility_all_modes(self) -> None:
        script = REPO / "scripts/managed-export.py"
        for extra_args, expected_mode in (
            ([], "investigation"),
            (["--ticket-id", "JT-101", "--size", "S", "--with-stage-tiers"], "ticket"),
            (["--route", "--with-stage-tiers"], "route"),
        ):
            res = subprocess.run(
                [sys.executable, "-IB", str(script), "--root", str(REPO), *extra_args],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload["mode"], expected_mode)
            self.assertEqual(payload["workflow_id"], "jstack")


if __name__ == "__main__":
    unittest.main()
