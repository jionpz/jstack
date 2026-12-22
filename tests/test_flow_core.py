"""Unit tests for v5 standalone Markdown-only flow skills."""
from __future__ import annotations

import unittest

from _harness import FLOW_BUILT, REPO


class FlowCoreTests(unittest.TestCase):
    def test_flow_plugin_is_standalone_markdown_only_without_config_or_gbrain_scripts(self) -> None:
        expected_files = {
            ".claude-plugin/plugin.json",
            ".cursor-plugin/plugin.json",
            "skills/route/SKILL.md",
            "skills/verify/SKILL.md",
            "skills/archive/SKILL.md",
        }
        for root in (REPO / "src/flow", FLOW_BUILT):
            actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()}
            self.assertEqual(actual, expected_files, str(root))
            self.assertFalse(any(p.endswith(".py") for p in actual), str(root))

        forbidden = (
            ".jstack/config.json",
            ".jstack/vendor",
            "jstack verify",
            "pre-push",
            "gbrain_sink",
            "memory.gbrain",
            "conventions_mode",
            "domain_docs.",
            "disable-model-invocation",
            "XS",
            "XL",
        )
        route_txt = (FLOW_BUILT / "skills/route/SKILL.md").read_text(encoding="utf-8")
        verify_txt = (FLOW_BUILT / "skills/verify/SKILL.md").read_text(encoding="utf-8")
        archive_txt = (FLOW_BUILT / "skills/archive/SKILL.md").read_text(encoding="utf-8")
        for name, txt in (("route", route_txt), ("verify", verify_txt), ("archive", archive_txt)):
            for tok in forbidden:
                self.assertNotIn(tok, txt, f"{name} must not contain {tok!r}")

        for tok in (
            "Read-only question",
            "Known-approach small fix",
            "Missing product or policy decision",
            "Needs design or breakdown",
            "Real defect or regression",
            "Picking up existing work",
            "When `spec` or `pstack` are absent",
            "write permissions or auth scope",
            "authoritative data or metric sources",
            "persistent models or schemas",
            "external dependencies or services",
            "public contracts",
            "accepted ADRs",
            "2 consecutive failures",
            "flow:verify",
            "PR-ready",
        ):
            self.assertIn(tok, route_txt)

        for tok in (
            "target-branch baseline",
            "propose",
            "never** self-certify compliance",
            "Bounded local change",
            "combined/integration check",
            "2 mutually blinded independent reviews with distinct proof duties",
            "Verdict: <pass|fail|blocked> | HEAD: <sha>",
            "do not claim `PR-ready`",
            "已答复",
            "等待决定",
            "验证失败或证据不足",
            "本地完成",
            "no CI configured",
            "已合并并收尾",
        ):
            self.assertIn(tok, verify_txt)

        for tok in (
            "Before final verification",
            "regression or counterexample test",
            "pointer link",
            "propose",
            "After verified merge",
            "gh issue comment",
            "task-created",
            "no built-in memory writer",
            "without explicit user approval",
        ):
            self.assertIn(tok, archive_txt)


if __name__ == "__main__":
    unittest.main()
