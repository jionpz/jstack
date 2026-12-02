"""Tests for the single canonical stages.md parser (src/flow/skills/route/stage_table.py)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
ROUTE_DIR = REPO / "src/flow/skills/route"
STAGE_TABLE = ROUTE_DIR / "stage_table.py"
STAGES_MD = ROUTE_DIR / "stages.md"
LEGACY_STAGE_TABLE = REPO / "scripts/stage_table.py"
BUILT_FLOW = REPO / "plugins/flow"

if str(ROUTE_DIR) not in sys.path:
    sys.path.insert(0, str(ROUTE_DIR))

from stage_table import StageTableError, parse_stage_table, unique_providers  # noqa: E402


MINIMAL_4_COL = """\
# Custom Stages

## Stages

| Stage | Output | Gate | Providers |
|---|---|---|---|
| size | One sentence | None | `flow:route` |
| execute | Change | None | `flow:execute` |
| verify | Evidence | Required | `flow:verify` |
"""


class StageTableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_single_canonical_parser_file_exists_and_legacy_removed(self) -> None:
        self.assertTrue(STAGE_TABLE.is_file())
        self.assertFalse(LEGACY_STAGE_TABLE.exists(), "scripts/stage_table.py 应已删除")

    def test_repo_stages_md_parses_strict_and_minimal_parses_relaxed(self) -> None:
        full_rows = parse_stage_table(
            STAGES_MD.read_text(encoding="utf-8"),
            require_tool_profile=True,
            require_tiers=True,
        )
        self.assertEqual(
            list(full_rows.keys()),
            ["size", "clarify", "plan", "investigate", "execute", "verify", "review", "land", "archive"],
        )
        self.assertIn("flow:route", unique_providers(full_rows))

        with self.assertRaises(StageTableError):
            parse_stage_table(MINIMAL_4_COL, require_tool_profile=True)

        min_rows = parse_stage_table(MINIMAL_4_COL, require_tool_profile=False)
        self.assertEqual(list(min_rows.keys()), ["size", "execute", "verify"])
        self.assertEqual(unique_providers(min_rows), ["flow:route", "flow:execute", "flow:verify"])

    def test_invalid_tables_raise_stage_table_error(self) -> None:
        cases = [
            ("missing_section", "# Title\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y | `flow:route` |\n"),
            ("bad_header", "## Stages\n\n| Name | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y | `flow:route` |\n"),
            ("col_mismatch", "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y |\n"),
            ("bad_stage_name", "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| BadName | x | y | `flow:route` |\n"),
            (
                "duplicate_stage",
                "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n"
                "| execute | x | y | `flow:route` |\n| execute | a | b | `flow:route` |\n",
            ),
            (
                "bad_tier",
                "## Stages\n\n| Stage | Output | Gate | Providers | Tool profile | Tier |\n"
                "|---|---|---|---|---|---|\n| execute | x | y | `flow:route` | `developer` | fast / slow |\n",
            ),
            (
                "bad_managed",
                "## Stages\n\n| Stage | Output | Gate | Providers | Tool profile | Managed ticket |\n"
                "|---|---|---|---|---|---|\n| execute | x | y | `flow:route` | `developer` | optional |\n",
            ),
        ]
        for label, text in cases:
            with self.subTest(label=label):
                with self.assertRaises(StageTableError):
                    parse_stage_table(text, require_tool_profile=False)

    def test_cli_validate_and_providers_and_consumers_agree(self) -> None:
        custom = self.base / "custom-stages.md"
        custom.write_text(MINIMAL_4_COL, encoding="utf-8")

        ok = subprocess.run(
            [sys.executable, "-IB", str(STAGE_TABLE), "validate", str(custom), "--require-stage", "execute"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)

        missing_exec = subprocess.run(
            [sys.executable, "-IB", str(STAGE_TABLE), "validate", str(custom), "--require-stage", "land"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(missing_exec.returncode, 0)
        self.assertIn("land", missing_exec.stderr)

        empty_prov = self.base / "empty-prov.md"
        empty_prov.write_text(
            "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y | - |\n",
            encoding="utf-8",
        )
        no_prov = subprocess.run(
            [sys.executable, "-IB", str(STAGE_TABLE), "providers", str(empty_prov)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(no_prov.returncode, 0)

        cli_provs = subprocess.run(
            [sys.executable, "-IB", str(STAGE_TABLE), "providers", str(STAGES_MD)],
            text=True,
            capture_output=True,
            check=True,
        ).stdout.splitlines()

        locate_out = subprocess.run(
            ["/bin/bash", str(BUILT_FLOW / "skills/route/locate.sh")],
            env={**os.environ, "JSTACK_STAGES_FILE": str(STAGES_MD)},
            text=True,
            capture_output=True,
            check=True,
        ).stdout.splitlines()
        locate_provs = [line.split("\t", 1)[0] for line in locate_out]
        self.assertEqual(cli_provs, locate_provs)

        rows_out = subprocess.run(
            ["/bin/bash", "-c", f'. "{ROUTE_DIR}/lib.sh" && jstack_stage_rows "{STAGES_MD}"'],
            text=True,
            capture_output=True,
            check=True,
        ).stdout.splitlines()
        self.assertEqual(
            [line.split("\t", 1)[0] for line in rows_out],
            ["size", "clarify", "plan", "investigate", "execute", "verify", "review", "land", "archive"],
        )


if __name__ == "__main__":
    unittest.main()
