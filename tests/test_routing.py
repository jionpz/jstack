"""Offline checks for the acceptance matrix. No prompts are executed."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from _harness import REPO

sys.path.insert(0, str(REPO / "scripts"))
import jstack_core as core  # noqa: E402


class RoutingTests(unittest.TestCase):
    def test_matrix_covers_workflow_and_respects_matt_invocation_policy(self) -> None:
        pstack_explicit = {"pstack/poteto-mode", "pstack/setup-pstack"}
        entries = set()
        explicit = set()
        cfg = core.load_jstack_json(REPO)
        for when, source, path in core.workflow_entries(cfg):
            skill = REPO / "upstream" / source / path
            entry = f"{source}/{skill.parent.name}"
            entries.add(entry)
            if source == "matt":
                header, _ = core.split_frontmatter(skill.read_text(encoding="utf-8"))
                policy = (skill.parent / "agents/openai.yaml").read_text(encoding="utf-8")
                user_only = "disable-model-invocation: true" in map(str.strip, header)
                self.assertEqual(user_only, "allow_implicit_invocation: false" in policy, entry)
                self.assertEqual(user_only, when.startswith("显式。"), entry)
                if user_only:
                    explicit.add(entry)
            else:
                is_exp = entry in pstack_explicit
                self.assertEqual(is_exp, when.startswith("显式。"), entry)
                if is_exp:
                    explicit.add(entry)

        cases = Path(__file__).with_name("fixtures") / "routing.jsonl"
        covered = set()
        seen_modes = set()
        ids = set()
        for line in cases.read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            with self.subTest(case=case["id"]):
                self.assertNotIn(case["id"], ids)
                ids.add(case["id"])
                self.assertTrue(case["prompt"].strip() and case["check"].strip())
                turns = [(case["entry"], case["prompt"])]
                if "then" in case:
                    turns.append((case["then"], case.get("follow_up", case["prompt"])))
                for entry, prompt in turns:
                    if entry in ("direct", "project"):
                        seen_modes.add(entry)
                        continue
                    self.assertIn(entry, entries)
                    if entry in explicit:
                        self.assertIn("/" + entry.split("/")[1], prompt.split())
                    covered.add(entry)
        self.assertSetEqual(seen_modes, {"direct", "project"})
        self.assertSetEqual(covered, entries)
        picked_matt = {
            f"matt/{Path(pick).name}"
            for pick in core.parse_source_picks(cfg, "matt")
            if pick.startswith("skills/")
        }
        self.assertSetEqual({e for e in entries if e.startswith("matt/")}, picked_matt)
