"""Single canonical parser for jstack stages.md tables."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


CORE_COLUMNS = ("Stage", "Output", "Gate", "Providers")
STAGE_COLUMNS = ("Stage", "Output", "Gate", "Providers", "Tool profile")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
PROVIDER_RE = re.compile(r"^[a-z][a-z0-9-]*:[A-Za-z0-9._/-]+$")
BACKTICK_RE = re.compile(r"`([^`]+)`")
TIER_RE = re.compile(r"bulk\s*/\s*(bulk|premium|-)")
OPTIONAL_TAILS = ((), ("Tier",), ("Managed ticket",), ("Managed ticket", "Tier"))


class StageTableError(ValueError):
    pass


def _valid_header(cells: tuple[str, ...], *, require_tool_profile: bool) -> bool:
    if len(cells) >= len(STAGE_COLUMNS) and cells[: len(STAGE_COLUMNS)] == STAGE_COLUMNS:
        return cells[len(STAGE_COLUMNS) :] in OPTIONAL_TAILS
    if not require_tool_profile and cells == CORE_COLUMNS:
        return True
    return False


def parse_stage_table(
    text: str, *, require_tool_profile: bool = True, require_tiers: bool = False
) -> dict[str, dict[str, object]]:
    in_section = False
    header: tuple[str, ...] | None = None
    rows: dict[str, dict[str, object]] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith("## "):
            if header is not None:
                break
            in_section = line == "## Stages"
        if not in_section or not line.startswith("|"):
            if header is not None and line:
                break
            continue
        cells = tuple(cell.strip() for cell in line.removeprefix("|").removesuffix("|").split("|"))
        if header is None:
            if not _valid_header(cells, require_tool_profile=require_tool_profile):
                expected = STAGE_COLUMNS if require_tool_profile else CORE_COLUMNS
                raise StageTableError("Stages 表头必须以这些列开头：" + " | ".join(expected))
            if require_tiers and "Tier" not in cells:
                raise StageTableError("Stages 表缺少 Tier 列")
            header = cells
            continue
        if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            continue
        if len(cells) != len(header):
            raise StageTableError(f"Stages 表第 {number} 行列数与表头不匹配")
        row = dict(zip(header, cells))
        stage = row["Stage"]
        if not NAME_RE.fullmatch(stage):
            raise StageTableError(f"Stages 表第 {number} 行的阶段名不合法：{stage}")
        if stage in rows:
            raise StageTableError(f"Stages 表重复定义阶段：{stage}")
        entry: dict[str, object] = {
            "output": row["Output"],
            "gate": row["Gate"],
            "providers": BACKTICK_RE.findall(row["Providers"]),
        }
        if "Tool profile" in row:
            profiles = BACKTICK_RE.findall(row["Tool profile"])
            if len(profiles) != 1 or not NAME_RE.fullmatch(profiles[0]):
                raise StageTableError(f"阶段 {stage} 的 Tool profile 必须声明一个合法 profile")
            entry["tool_profile"] = profiles[0]
        if "Managed ticket" in row:
            if row["Managed ticket"] not in ("required", "-"):
                raise StageTableError(f"阶段 {stage} 的 Managed ticket 必须是 required 或 -")
            entry["managed"] = row["Managed ticket"] == "required"
        if "Tier" in row:
            match = TIER_RE.fullmatch(row["Tier"])
            if not match:
                raise StageTableError(f"阶段 {stage} 的 Tier 必须是 bulk / bulk、bulk / premium 或 bulk / -")
            entry["tier"] = {
                "work": "bulk",
                "gate": None if match[1] == "-" else match[1],
            }
        rows[stage] = entry
    if not rows:
        raise StageTableError("找不到非空 Stages 表")
    return rows


def stage_tiers(rows: dict[str, dict[str, object]]) -> dict[str, object]:
    return {name: row["tier"] for name, row in rows.items() if "tier" in row}


def unique_providers(rows: dict[str, dict[str, object]]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for row in rows.values():
        providers = row.get("providers") or ()
        for tok in providers:
            if isinstance(tok, str) and PROVIDER_RE.fullmatch(tok) and tok not in seen:
                seen.add(tok)
                ordered.append(tok)
    return ordered


def model_roles(path: Path) -> None:
    rows = parse_stage_table(path.read_text(encoding="utf-8"), require_tiers=True)
    for stage, tiers in stage_tiers(rows).items():
        role = "flow route" if stage == "size" else f"flow {stage}"
        assert isinstance(tiers, dict)
        print(f"{role}|{tiers['work']}0")
        if tiers["gate"]:
            tier = "bulk0" if tiers["gate"] == "bulk" else tiers["gate"]
            print(f"{role} gate|{tier}")


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if len(raw) == 1 and not raw[0].startswith("-"):
        model_roles(Path(raw[0]))
        return 0

    parser = argparse.ArgumentParser(prog="stage_table.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("rows", "stages", "providers", "model-roles"):
        p = sub.add_parser(name)
        p.add_argument("path", type=Path)

    vp = sub.add_parser("validate")
    vp.add_argument("path", type=Path)
    vp.add_argument("--require-stage", action="append", default=[], dest="require_stages")
    vp.add_argument("--require-tool-profile", action="store_true")
    vp.add_argument("--require-tiers", action="store_true")

    args = parser.parse_args(raw)
    if args.cmd == "model-roles":
        model_roles(args.path)
        return 0

    text = args.path.read_text(encoding="utf-8")
    if args.cmd == "validate":
        rows = parse_stage_table(
            text,
            require_tool_profile=args.require_tool_profile,
            require_tiers=args.require_tiers,
        )
        for stage in args.require_stages:
            if stage not in rows:
                raise StageTableError(f"stages_file 缺少 {stage} 阶段：{args.path}")
        return 0

    rows = parse_stage_table(text, require_tool_profile=False)
    if args.cmd == "rows":
        for stage, row in rows.items():
            print(f"{stage}\t{row['output']}\t{row['gate']}")
    elif args.cmd == "stages":
        for stage in rows:
            print(stage)
    elif args.cmd == "providers":
        provs = unique_providers(rows)
        if not provs:
            raise StageTableError(f"{args.path} 的 Stages 表里没有解析出任何提供者")
        for tok in provs:
            print(tok)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (StageTableError, OSError) as error:
        sys.exit(f"jstack: {error}")
