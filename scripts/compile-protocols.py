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
REQUIRED_COMMANDS = ("start", "enter", "evidence", "verify", "receipt", "check-receipt", "review", "land", "default", "ask", "answer", "pending", "settled", "contract", "end")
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


def _method(resolved, stage: str) -> str:
    """Only the selected providers own methods. Gates and receipts belong to Flow."""
    parts = []
    for item in resolved[stage]["active"]:
        name = item["id"].split("/", 1)[0]
        brief = item.get("brief", "")
        # Matt's descriptions are invocation hints, not inlined methods.
        if item["mode"] == "on-demand" or (name.startswith("spec:") and
                "jstack:protocol-brief" not in _read_required(Path(item["path"]))):
            brief = ""
        elif not name.startswith("flow:"):
            brief = _sanitize_brief(brief, limit=112)
        if name == "spec:setup-matt-pocock-skills":
            brief = brief or "only for missing tracker setup"
            if stage == "plan" and resolved[stage]["composition"] == "alternatives":
                available = [x["id"] for g in resolved[stage]["groups"] for x in g
                             if x["status"] == "ok" and x["id"] in ("spec:to-spec", "spec:to-tickets")]
                if available:
                    brief += ". For missing artifacts use " + " then ".join(available)
        parts.append(f"`{name}`" + (f" - {brief}" if brief else ""))
    return " + ".join(parts)


def _compile_all(stages, resolved) -> dict[str, str]:
    # Keep complete gates. Oversize candidates fail before writing any output.
    def gates(*names):
        return "Gates: " + " | ".join(f"{k}: {stages[k]['gate']}" for k in names if stages[k]["gate"] != "None")

    method = {k: _method(resolved, k) for k in REQUIRED_STAGES}
    helper = (
        'Run subcommands via `"$STAGE"` from repo root. '
        'Tracking off: report directly. After reply: `answer "<exact question?>" "<decision>"`.'
    )
    finish = (
        'Pipe Markdown (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) via quoted heredoc '
        'to `"$STAGE" end --report-file -`. Report gaps.'
    )
    investigate = f"""# Investigate (Question)
{helper}
{gates('investigate')}

1. `"$STAGE" start --size Question investigate`. No tracked edits, commits or PR changes.
2. {method['investigate']}. Cite inspected code by path:line, decisions by commit/ADR or PR status by current head and checks. Run read-only probes in scratch space.
3. Record `evidence "<sources> -> <observations>"`. Answer the question, separating facts from inference. {finish}
"""
    fallback = (
        "If delegation cannot start, run acceptance checks and label them `direct` "
        "(never count `direct` as independent). Honor required independence and failures."
    )
    single = ("Prefer 1 fresh-context verifier. Give only criteria, worktree, base..HEAD and commands. " + fallback)
    epic_verify = (
        "Use 2 independent fresh-context verifiers blinded to author results and each other. "
        "Allow 1 fresh-context verifier only for clear local `XS`/`S` with `evidence` of `git diff --name-only` vs base "
        "<=3 paths in 1 module outside `.jstack/`, `.github/`, `openapi.*` and `api`/`public`/`schema(s)`/`hooks`/`permissions` "
        "unless two are required. 1st-verifier failure returns to `execute` (never waived). " + fallback
    )
    short = "execute,verify,land,archive --recheck-size"
    medium = "execute,verify,review,land,archive"
    paths = {
        "patch": f'`"$STAGE" start --size XS {short}`. Make the smallest fix and check the affected case.',
        "feature": f'`"$STAGE" start --size <S|M> <path>`. S: `{short}`. M: `{medium}`. For ambiguous M prepend `clarify,`. Test the requested behavior and its boundaries.',
        "refactor": f'`"$STAGE" start --size <S|M> <path>`. S: `{short}`. M: `{medium}`. Capture baseline behavior first. Preserve API, output, error and exit contracts. Check equivalence.',
        "epic": f'`"$STAGE" start --size <L|XL> clarify,plan,{medium}`. Check repo rules.',
    }
    docs = {"investigate": investigate}
    for name, start in paths.items():
        epic = name == "epic"
        pre = []
        if name in ("feature", "epic"):
            pre.append(f"If clarifying: {method['clarify']}. Log `default` or `ask` once, record `evidence`.")
        if epic:
            pre.append(f"`enter plan` with {method['plan']}. Publish spec and acyclic tickets with dependencies, scope and criteria. Record `evidence`. XL: freeze seams, hand off between batches.")
        checks = epic_verify if epic else ("Check directly." if name == "patch" else single)
        execute = ("For each unblocked ticket `enter execute --ticket <ref>`. Check combined behavior across shared interfaces. " if epic else "")
        order = (["clarify", "plan"] if epic else (["clarify"] if name == "feature" else []))
        docs[name] = "\n\n".join([
            f"# {name.title()}\n{helper}\n{gates(*order, 'execute', 'verify', 'review', 'land', 'archive')}",
            start, *pre,
            f"Execute: {execute}{method['execute']}. Use a task branch. Commit tested changes.",
            f"`enter verify`: {method['verify']}. {checks} Log context, command, result and pass/fail/blocked. "
            "On success run `verify -- <check_cmd>` and `evidence` for this candidate. Failure or change -> execute, verify again; "
            "after 2 failures follow the method it names.",
            f"Only when review is in the resulting path: `enter review`. {method['review']}. "
            "Log `review finding`, `review resolution`, `review complete`.",
            f"`enter land`: {method['land']}. Confirm `check-receipt` when issued and record `land commit <SHA>`. "
            "With remote, push, open/update ready PR, record `land pr <URL>` and check required CI on that head. Red -> execute. PR-ready only. Merge requires named PR.",
            f"`enter archive`: {method['archive']}. Only use gbrain if `memory.gbrain=true`. Record `evidence` and `pending` for open PRs. {finish}",
        ]) + "\n"
    return docs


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
