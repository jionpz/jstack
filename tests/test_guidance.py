"""Offline end-to-end controls for optional skill loading and false positives."""
import json
import runpy
import shutil
import unittest
from _harness import REPO, IsolatedEnv, init_git_repo, run_cmd


class GuidanceTests(unittest.TestCase):
    def setUp(self):
        iso = IsolatedEnv("js-guide-")
        self.addCleanup(iso.cleanup)
        self.repo = iso.base / "repo"
        init_git_repo(self.repo)
        self.env = iso.env({})

    def probe(self, *args):
        return run_cmd([str(REPO / "plugins/flow/skills/route/locate.sh"), "--guide", *args],
                       cwd=self.repo, env=self.env)

    def test_read_one_project_skill(self):
        folder = self.repo / ".jstack"
        skills = []
        for key in ("open", "restricted", "off"):
            target = folder / key
            target.mkdir(parents=True)
            (target / "SKILL.md").write_text(f"{key} method\ntouch SHOULD_NOT_EXIST\n")
            skills.append(dict(id=key, source=f".jstack/{key}", enabled=key != "off"))
        skills[1]["harnesses"] = ["pi"]
        (folder / "config.json").write_text(json.dumps(dict(capabilities=dict(skills=skills))))
        self.assertEqual(self.probe("local").stdout, "local:open\n")
        self.assertIn("open method", self.probe("local:open").stdout)
        self.assertFalse((self.repo / "SHOULD_NOT_EXIST").exists())
        self.assertIn("restricted method", self.probe("local:restricted", "--harness", "pi").stdout)
        for args in [("local:off",), ("local:restricted",), ("local:restricted", "--harness", "codex"),
                     ("local:missing",), ("pstack:../route",), ("spec:execute",), ("pstack:unknown",)]:
            self.assertNotEqual(self.probe(*args).returncode, 0, args)
        path = folder / "open/SKILL.md"
        path.unlink()
        path.symlink_to(REPO / "README.md")
        self.assertNotEqual(self.probe("local:open").returncode, 0)

    def test_bounded_upstream_method(self):
        for token in ("pstack:tdd", "spec:to-tickets"):
            result = self.probe(token)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("name: " + token.split(":")[1], result.stdout)
            self.assertLess(len(result.stdout), 3800)
        self.assertNotEqual(self.probe("pstack:tdd", "--page", "0").returncode, 0)
        self.assertIn("[2/", self.probe("spec:to-tickets", "--page", "2").stdout)

    def test_provider_changes_reach_protocol(self):
        compile_all = runpy.run_path(str(REPO / "scripts/compile-protocols.py"))["compile_protocols"]
        flow = self.repo / "flow"
        shutil.copytree(REPO / "src/flow", flow)
        table = flow / "skills/route/stages.md"
        original = table.read_text()
        review = flow / "skills/review/SKILL.md"
        review.write_text(review.read_text().replace("Read the full diff", "Review every changed interface"))
        def feature(providers):
            table.write_text(original.replace("`flow:review` `pstack:interrogate` `pstack:swarm`", providers))
            compile_all(REPO, flow, flow / "protocols", repo_root=self.repo)
            return (flow / "protocols/feature.md").read_text()
        self.assertIn("Review every changed interface", feature("`flow:review`"))
        spec = self.repo / "plugins/spec/skills/method"
        spec.mkdir(parents=True)
        (spec / "SKILL.md").write_text("<!-- jstack:protocol-brief -->Probe real edge cases<!-- /jstack:protocol-brief -->")
        shutil.copytree(REPO / "plugins/pstack", self.repo / "plugins/pstack")
        shutil.copytree(REPO / "plugins/spec", self.repo / "plugins/spec", dirs_exist_ok=True)
        table.write_text(original.replace("`flow:review` `pstack:interrogate` `pstack:swarm`", "`spec:method`"))
        compile_all(self.repo, flow, flow / "protocols")
        self.assertIn("Probe real edge cases", (flow / "protocols/feature.md").read_text())
        for providers in ("`pstack:interrogate`", "`local:missing` \\| `pstack:interrogate`"):
            text = feature(providers)
            self.assertNotIn("Review every changed interface", text)
            self.assertNotIn("flow:review", text)
            self.assertIn("pstack:interrogate", text)
            self.assertIn("review complete", text)

    def test_green_unit_tests_can_hide_lost_updates(self):
        task = REPO / "evals/tasks/m-route-concurrent-add"
        shutil.copytree(REPO / "evals/fixture", self.repo, dirs_exist_ok=True)
        def run(*args):
            return run_cmd(list(args), cwd=self.repo, env=self.env)
        patch = str(task / "solution.patch")
        for arg in ("--exclude=src/cli.js", "--include=src/cli.js"):
            applied = run("git", "apply", arg, patch)
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertEqual(run("node", "--test").returncode, 0)
            behavior = run("bash", str(task / "check.sh"))
            if arg.startswith("--exclude"):
                self.assertNotEqual(behavior.returncode, 0)
                self.assertIn("concurrent read-modify-write lost an update", behavior.stderr)
            else:
                self.assertEqual(behavior.returncode, 0, behavior.stderr)
