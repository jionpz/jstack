#!/usr/bin/env python3
"""Compile self-contained single-hop fast-path protocols from jstack SSOT files."""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
from _export_common import read_required_utf8  # noqa: E402

PROTOCOL_NAMES = ("investigate", "patch", "feature", "refactor", "epic")
MAX_PROTOCOL_TOKENS = 900
REQUIRED_STAGES = ("clarify", "plan", "investigate", "execute", "verify", "review", "land", "archive")
REQUIRED_COMMANDS = ("start", "enter", "evidence", "verify", "receipt", "check-receipt", "review", "land", "default", "ask", "pending", "settled", "contract", "end")
DEFAULT_STAGE_PROVIDERS = {
    "size": ["flow:route"],
    "clarify": ["spec:grill-with-docs"],
    "plan": ["spec:setup-matt-pocock-skills", "spec:to-spec", "spec:to-tickets", "spec:wayfinder", "spec:handoff"],
    "investigate": ["pstack:poteto-mode/playbooks/investigation.md"],
    "execute": ["flow:execute", "pstack:poteto-mode"],
    "verify": ["flow:verify"],
    "review": ["flow:review", "pstack:interrogate", "pstack:swarm"],
    "land": ["flow:land"],
    "archive": ["flow:archive"],
}
FORBIDDEN_HOP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SKILL.md", re.compile(r"SKILL\.md")), ("locate.sh", re.compile(r"locate\.sh")),
    ("stages.md", re.compile(r"stages\.md")), ("reference.md", re.compile(r"reference\.md")),
    ("playbooks/", re.compile(r"playbooks/")), ("slash skill ref", re.compile(r"(?:^|[\s(`\"'])/(?:flow|pstack|spec):[a-z0-9-]+")),
    ("codex skill ref", re.compile(r"\$(?:flow|pstack|spec):[a-z0-9-]+")), ("pi skill ref", re.compile(r"(?:^|[\s(`\"'])/skill:[a-z0-9-]+")),
)


class CompileError(Exception):
    """Raised when SSOT validation or compiled protocol budget checks fail."""


def estimate_tokens(text: str) -> int:
    return math.ceil(sum(1 for ch in text if ord(ch) < 128) / 3.8 + sum(1 for ch in text if ord(ch) >= 128) * 1.5)


def check_protocol_text(name: str, text: str, max_tokens: int = MAX_PROTOCOL_TOKENS) -> int:
    tokens = estimate_tokens(text)
    if tokens > max_tokens:
        raise CompileError(f"{name}.md 超出预算：{tokens} > {max_tokens} Tokens")
    for label, pattern in FORBIDDEN_HOP_PATTERNS:
        if pattern.search(text):
            raise CompileError(f"{name}.md 含禁止的二次跳转引用：{label}")
    return tokens


def _read_required(path: Path) -> str:
    return read_required_utf8(path, CompileError, label="源文件")


def _load_commands(commands_path: Path) -> set[str]:
    cmds: set[str] = set()
    for raw in _read_required(commands_path).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            raise CompileError(f"commands.txt 格式错误：{line}")
        cmds.add(parts[1].strip().split()[0])
    if missing := [cmd for cmd in REQUIRED_COMMANDS if cmd not in cmds]:
        raise CompileError("commands.txt 缺少必需子命令：" + ", ".join(missing))
    return cmds


def _compact_gate(gate_text: str) -> str:
    return " ".join(gate_text.split()).rstrip(".").split(". ")[0][:75]


def _load_ssot(root: Path, flow_dir: Path, repo_root: Path | None = None) -> tuple[dict[str, dict[str, object]], dict[str, dict[str, object]]]:
    route_dir = flow_dir / "skills" / "route"
    if str(route_dir) not in sys.path:
        sys.path.insert(0, str(route_dir))
    from stage_table import StageTableError, parse_stage_table, resolve_stage_providers

    try:
        stages = parse_stage_table(_read_required(route_dir / "stages.md"), require_tiers=True)
    except StageTableError as exc:
        raise CompileError(f"stages.md 解析失败：{exc}") from exc
    if missing := [s for s in REQUIRED_STAGES if s not in stages]:
        raise CompileError("stages.md 缺少必需阶段：" + ", ".join(missing))
    _load_commands(route_dir / "commands.txt")
    policy_path = route_dir / "tool-policy.json"
    policy = json.loads(_read_required(policy_path)) if policy_path.is_file() else None
    resolved = resolve_stage_providers(stages, repo_root=(repo_root or root).resolve(), flow_dir=flow_dir, plugins_root=root / "plugins", upstream_root=root / "upstream", tool_policy=policy)
    for st in REQUIRED_STAGES:
        if resolved[st]["status"] != "ok":
            raise CompileError(f"阶段 {st} provider 解析失败：" + "; ".join(resolved[st]["diagnostics"]))
    if "memory.gbrain" not in _read_required(flow_dir / "skills/archive/SKILL.md"):
        raise CompileError("flow archive 缺少 memory.gbrain 配置说明")
    return stages, resolved


def _sanitize_brief(text: str, limit: int = 80) -> str:
    clean = " ".join(text.split())
    for _, pat in FORBIDDEN_HOP_PATTERNS:
        clean = pat.sub("[provider]", clean)
    return (clean[:limit].rstrip() + "...") if len(clean) > limit else clean


def _stage_addon(resolved: dict[str, dict[str, object]] | None, stage: str) -> str:
    if not resolved or stage not in resolved:
        return ""
    active = resolved[stage].get("active") or []
    ids = [str(x["id"]) for x in active]
    defaults = DEFAULT_STAGE_PROVIDERS.get(stage, [])
    if not ids or ids == defaults or (ids == defaults[:1] and len(ids) == 1):
        return ""
    parts = []
    for x in active:
        brief = _sanitize_brief(str(x.get("brief") or "")) if x.get("mode") != "on-demand" and (x["id"] not in defaults or len(ids) > 1) else ""
        parts.append(f"`{x['id']}` ({x['source']}" + (f": {brief}" if brief else "") + ")")
    return f" [Providers: {' + '.join(parts)}]"


def _compile_all(stages: dict[str, dict[str, object]], resolved: dict[str, dict[str, object]] | None = None) -> dict[str, str]:
    inv_gate, exec_gate, verify_gate, review_gate, land_gate, archive_gate = (
        _compact_gate(str(stages[k]["gate"])) for k in ("investigate", "execute", "verify", "review", "land", "archive")
    )
    a_inv, a_exec, a_ver, a_rev, a_land, a_arch, a_clar, a_plan = (
        _stage_addon(resolved, k) for k in ("investigate", "execute", "verify", "review", "land", "archive", "clarify", "plan")
    )
    stage_helper = (
        "Run stage commands with `$STAGE` (the `stage.sh` beside `route`: "
        "`.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`) from the repo root. "
        "Self-contained single-hop protocol; do not read extra skill files."
    )
    finish_block = (
        "Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) "
        "to `\"$STAGE\" end --report-file -` via quoted heredoc, then output `route`'s 7-line finish summary."
    )

    investigate = f"""# Fast-Path Protocol: Investigate (`Question`)

Scope: Read-only engineering investigation, "why"/"how" question, or PR-status check.{a_inv}
Stage path: `investigate`. Gate: {inv_gate}.
{stage_helper}

## Rules
1. Start: `"$STAGE" start --size Question investigate`.
2. Strict read-only: NEVER modify tracked files (`src/`, `bin/`, tests, configs), create commits, or open/merge PRs.
3. Trace the real code paths, tests, `git log`/`blame`, or `gh pr view` state (`path:line` citations). For motivation ("why") questions, check commit history and ADRs (`docs/adr/`).
4. If diagnostic command execution is helpful and read-only, run it on temp paths (or `"$STAGE" verify -- <readonly_cmd>` only when `.jstack/config.json` configures checks on a clean worktree) without leaving repo mutations.
5. Structure the answer cleanly:
   - Explanation: **Overview / Key Concepts / How It Works / Where Things Live (`path:line`) / Gotchas** (omit unused sections).
   - Decision/tradeoff question: concrete recommendation + compact tradeoffs table. If asked "are we sure?", give an honest verdict with evidence and push back if the premise is wrong.
6. Record `"$STAGE" evidence "<inspected files/commands> -> cited answer"`, pipe the summary to `"$STAGE" end --report-file -`, and reply with the cited answer + finish block (`状态：已回答`).

Constraints: Keep workspace `git status` clean. Never claim a command ran unless observed in this session.
"""

    patch = f"""# Fast-Path Protocol: Patch (`XS`)

Scope: Clear 1-file bug fix, copy/message change, or tight config fix (`XS`).
Stage path: `execute,verify,land,archive`.
Gates: execute ({exec_gate}); verify ({verify_gate}); land ({land_gate}); archive ({archive_gate}).
{stage_helper}

## Flow
1. **Start:** `"$STAGE" start --size XS execute,verify,land,archive --recheck-size`. Read target files, tests, and repo `AGENTS.md`/`CLAUDE.md`. If `--recheck-size` later expands the path with `review`, complete step 4 before `land`.
2. **Execute:** Switch off the default branch onto a task branch if in Git (no remote push yet). Make the minimal root-cause fix and add/update a focused test when practical. Self-check diff (no debug leftovers or unrelated edits) and commit cleanly.{a_exec}
3. **Verify (XS direct + physical receipt):** `"$STAGE" enter verify`.{a_ver}
   - In a Git repo with configured/locked checks or concrete CLI/test commands, run `"$STAGE" verify -- <check_cmd>` (runs repo `verify.command`, locked checks, and `<check_cmd>`, binding a single-track `tree receipt`); otherwise run the minimal artifact/CLI check directly.
   - Verify real behavior (exit code, stdout/stderr, state file), never proxies. Fail -> `"$STAGE" enter execute` to fix.
   - Pass -> `"$STAGE" evidence "<HEAD or tree> <cmd> -> <observed pass + receipt>"`.
4. **Conditional Review:** Run ONLY if `--recheck-size` inserted `review`: `"$STAGE" enter review`, inspect full diff against task, fix/dismiss findings (`review finding` / `review resolution`), then `"$STAGE" review complete "<conclusion>"`.{a_rev}
5. **Land & Archive:**
   - `"$STAGE" enter land`. If a receipt was issued, confirm `"$STAGE" check-receipt` passes; record `"$STAGE" land commit "$(git rev-parse HEAD)"` (in Git). With remote: push branch, open/update ready PR (`What changed / Verification / Decisions / Risk`), record `land pr <URL>`, wait once for required CI; stop at **PR-ready** (never merge unless current prompt names that PR).{a_land}
   - `"$STAGE" enter archive`. Update `GLOSSARY.md` or conflict-free `docs/adr/NNNN-slug.md` only if needed; skip `gbrain` unless `memory.gbrain=true`; record `evidence` (+ `pending` if PR open).{a_arch}
6. {finish_block}
"""

    feature = f"""# Fast-Path Protocol: Feature (`S` / `M`)

Scope: Single-ticket feature or non-trivial fix (`S` clear, `M` clear/ambiguous).
Paths: `S` -> `execute,verify,land,archive --recheck-size`; `M clear` -> `execute,verify,review,land,archive`; `M ambiguous` -> `clarify,execute,verify,review,land,archive`.
Gates: verify ({verify_gate}); review ({review_gate}); land ({land_gate}); archive ({archive_gate}).
{stage_helper}

## Flow
1. **Start & Clarify:** Inspect target module and tests, then run `"$STAGE" start --size <S|M> <path>`. Settle facts from code. Record reversible defaults with `"$STAGE" default "<decision> -> <why>"`. Only on unresolved product/API forks, run `"$STAGE" ask "<question?>"` once with recommended defaults and record `clarify` evidence. If `.jstack/scratch/task-contract.md` exists, freeze via `"$STAGE" contract lock .jstack/scratch/task-contract.md`.
2. **Execute:** On a task branch, deliver the vertical slice + boundary/error tests. Run author checks, inspect your diff, and commit candidate changes.{a_exec}
3. **Verify (Mandatory Fresh Verifier + Tree Receipt):** `"$STAGE" enter verify`.{a_ver}
   - Author checks never count. Start **1 fresh-context verifier** via native delegation (`Agent` / `Task` / `spawn_agent`; never fork main context or shell out to a CLI; if unavailable/failed, report `blocked`, name missing tool, leave `verify` pending).
   - Brief with ONLY task/criteria, worktree, `base..HEAD`, and run commands (hide author check output & expected verdict). Verifier drives real CLI/API/tests to falsify criteria without editing files and returns `<context_id>: <cmd> -> <obs>; verdict: pass|fail|blocked`.
   - Fail -> `execute`. Pass on unchanged tree -> `"$STAGE" verify -- <check_cmd>` and `"$STAGE" evidence "<HEAD> <context_id>: <cmd> -> <obs>; verdict: pass"`.
4. **Review (`M` or expanded `S`):** `"$STAGE" enter review`. Read every hunk of `git diff <base>..HEAD` vs task bounds. Fix bugs (commit + re-verify) or dismiss (`review finding`/`resolution`), then `"$STAGE" review complete "<conclusion>"`.{a_rev}
5. **Land & Archive:** `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**).{a_land} `"$STAGE" enter archive` -> `GLOSSARY.md`/conflict-free `docs/adr/NNNN-slug.md` if needed, `gbrain` only if `memory.gbrain=true`, `evidence` (+ `pending` if PR open).{a_arch}
6. {finish_block}
"""

    refactor = f"""# Fast-Path Protocol: Refactor (`S` / `M`)

Scope: Behavior-preserving structural refactor (`S` or `M`).
Paths: `S` -> `execute,verify,land,archive --recheck-size`; `M` -> `execute,verify,review,land,archive`.
Gates: verify ({verify_gate}); review ({review_gate}); land ({land_gate}); archive ({archive_gate}).
{stage_helper}

## Flow
1. **Start & Baseline:** `"$STAGE" start --size <S|M> <path>`. Inspect callers, public APIs, tests, and CLI contracts. Run baseline tests/CLI probes before editing (add characterization tests if thin). Lock `.jstack/scratch/task-contract.md` with `"$STAGE" contract lock` when present (include `forbidden_globs`).
2. **Execute:** Apply small behavior-preserving steps on a task branch. Keep public signatures, exit codes, output formats, and error contracts unchanged; remove created dead code; commit cleanly and run author checks.{a_exec}
3. **Verify (Mandatory Fresh Equivalence Verifier + Tree Receipt):** `"$STAGE" enter verify`.{a_ver}
   - Start **1 fresh-context verifier** via native delegation (`Agent` / `Task` / `spawn_agent`; never shell out to CLI; report `blocked` and leave `verify` pending if unavailable).
   - Brief with ONLY goal, preserved invariants, worktree, `base..HEAD`, and characterization/test commands. It must prove equivalence without editing files.
   - Fail -> `execute`. Pass on unchanged tree -> `"$STAGE" verify -- <check_cmd>` and `"$STAGE" evidence "<HEAD> <context_id>: <cmd> -> <obs>; verdict: pass"`.
4. **Review (`M` or expanded `S`):** `"$STAGE" enter review`. Read `git diff <base>..HEAD` for unintended behavior drift or weakened assertions; record `review finding`/`resolution` and `"$STAGE" review complete "<conclusion>"`.{a_rev}
5. **Land & Archive:** `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ remote PR/CI -> **PR-ready**).{a_land} `"$STAGE" enter archive` -> update `GLOSSARY.md`/ADR only if boundaries moved, skip `gbrain` unless `memory.gbrain=true`, record `evidence` (+ `pending` if PR open).{a_arch}
6. {finish_block}
"""

    epic = f"""# Fast-Path Protocol: Epic (`L` / `XL` Scale Valve)

Scope: Cross-module feature, multi-ticket change, or multi-session initiative (`L` / `XL`).
Path: `clarify,plan,execute,verify,review,land,archive`.
Gates: verify ({verify_gate}); review ({review_gate}); land ({land_gate}); archive ({archive_gate}).
{stage_helper}

## Flow
1. **Start & Clarify:** `"$STAGE" start --size <L|XL> clarify,plan,execute,verify,review,land,archive`. Read `GLOSSARY.md`, `docs/adr/`, and `.jstack/config.json` tracker config. Settle facts from code. Ask only unresolved high-cost forks via `"$STAGE" ask "<question?>"` in **one numbered round** with recommended defaults; record reversible choices with `"$STAGE" default "<decision> -> <why>"`; record `clarify` evidence.{a_clar}
2. **Plan (Vertical DAG):** `"$STAGE" enter plan`. Write concise spec and publish an acyclic ticket DAG (`XS`/`S`/`M` vertical slices) in GitHub/local tracker with `Blocked by`, scope paths, and falsifiable acceptance criteria (`plan` evidence). For `XL`, freeze settled architecture seams in an ADR and hand off cleanly between batches.{a_plan}
3. **Per-Ticket Frontier (`execute` -> `verify` -> `review` -> `land`):{a_exec}**
   - Pick only unblocked tickets; `"$STAGE" enter execute --ticket <ref>`. Optionally lock per-ticket `.jstack/scratch/task-contract.md` via `"$STAGE" contract lock`.
   - Implement slice + tests in main session; commit on ticket branch.
   - `"$STAGE" enter verify`: spawn **2 independent fresh-context verifiers** (`Agent`/`Task`/`spawn_agent`, distinct contexts, blinded to author checks & each other; report `blocked` if unavailable). Both must `pass` on unchanged tree -> `"$STAGE" verify -- <check_cmd>` -> record both context IDs via `"$STAGE" evidence`.{a_ver}
   - `"$STAGE" enter review` -> resolve findings (`review finding`/`resolution`) -> `review complete`.{a_rev}
   - `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ remote push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**; never merge unless prompt names that PR).{a_land}
4. **Archive:** `"$STAGE" enter archive`. Update `GLOSSARY.md`/conflict-free `docs/adr/NNNN-slug.md` (no `INDEX.md`), `gbrain` only if `memory.gbrain=true`, `pending` for open PRs or close merged/local tickets with evidence, clean merged worktrees.{a_arch}
5. {finish_block}
"""
    return {"investigate": investigate, "patch": patch, "feature": feature, "refactor": refactor, "epic": epic}


def compile_protocols(root: Path, flow_dir: Path, out_dir: Path, *, repo_root: Path | None = None) -> dict[str, int]:
    stages, resolved = _load_ssot(root.resolve(), flow_dir.resolve(), repo_root=repo_root)
    protocols = _compile_all(stages, resolved)
    counts = {name: check_protocol_text(name, protocols[name]) for name in PROTOCOL_NAMES}
    out_dir.mkdir(parents=True, exist_ok=True)
    for existing in list(out_dir.glob("*.md")):
        if existing.stem not in PROTOCOL_NAMES:
            existing.unlink()
    for name in PROTOCOL_NAMES:
        (out_dir / f"{name}.md").write_text(protocols[name], encoding="utf-8")
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile self-contained single-hop flow protocols")
    parser.add_argument("--root", required=True, type=Path); parser.add_argument("--flow-dir", required=True, type=Path); parser.add_argument("--out-dir", type=Path); parser.add_argument("--repo", type=Path)
    args = parser.parse_args(argv)
    try:
        compile_protocols(args.root, args.flow_dir, args.out_dir if args.out_dir is not None else args.flow_dir / "protocols", repo_root=args.repo)
    except CompileError as exc:
        print(f"compile-protocols: 错误：{exc}", file=sys.stderr); return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
