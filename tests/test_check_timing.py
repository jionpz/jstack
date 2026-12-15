import shutil
import unittest
from _harness import REPO, IsolatedEnv, run_cmd


class CheckTimingTests(unittest.TestCase):
    def test_cli_timing_preserves_output_order_and_failure(self):
        iso = IsolatedEnv("js-timing-")
        self.addCleanup(iso.cleanup)
        root = iso.base / "fixture"
        for subdir in ("scripts", "tests"):
            (root / subdir).mkdir(parents=True)
        for rel in ("jstack", "scripts/jstack-check.sh", "scripts/check-unittest.py"):
            shutil.copy2(REPO / rel, root / rel)
        for rel in ("scripts/jstack-build.sh", "scripts/user-install.sh", "tests/bash32-compat.sh"):
            (root / rel).touch()
        phases = "static_artifacts route_budget fast_path_protocols dogfood_vendor repo_size_budget".split()
        (root / "scripts/jstack-smoke.sh").write_text("".join(f"check_{p}() {{ say {p}; }}\n" for p in phases))
        (root / "tests/test_fixture.py").write_text(
            "import os, time, unittest\nclass Fixture(unittest.TestCase):\n"
            "    def test_fast(self): pass\n    def test_slow(self):\n"
            "        time.sleep(.03)\n        self.assertNotEqual(os.getenv('FAIL_CHECK'), '1')\n")
        iso.write_shim("claude", "#!/bin/bash\n[ \"$1 $2\" = 'plugin validate' ]\n")
        def check(mode, fail=""):
            return run_cmd(["/bin/bash", str(root / "jstack"), "check"],
                           env=iso.env({"JSTACK_CHECK_TIMING": mode, "FAIL_CHECK": fail}))
        plain, invalid, timed = (check(mode) for mode in ("", "not-enabled", "1"))
        self.assertEqual([p.returncode for p in (plain, invalid, timed)], [0, 0, 0])
        self.assertEqual((invalid.stdout, invalid.stderr), (plain.stdout, ""))
        self.assertEqual((timed.stdout, plain.stderr), (plain.stdout, ""))
        rows = [line.split("\t") for line in timed.stderr.splitlines()]
        self.assertRegex(timed.stderr.splitlines()[-1], r"jstack-check-phase\tunittest\telapsed_s=[0-9]+\texit=0")
        cases = [r for r in rows if r[0] == "jstack-check-test"]
        self.assertEqual([r[1] for r in cases], ["test_fixture.Fixture.test_slow", "test_fixture.Fixture.test_fast"])
        self.assertGreaterEqual(int(cases[0][2].split("=")[1]), 20)
        failed = check("1", fail="1")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("FAIL: test_slow", failed.stdout)
        self.assertRegex(failed.stderr, r"jstack-check-phase\tunittest\telapsed_s=[0-9]+\texit=1")
        self.assertIn("✓ tests/bash32-compat.sh", failed.stdout)
