#!/usr/bin/env python3
"""导出 Keel managed 模式所需的固定工作流包。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
from _export_common import compute_content_digest, digest_text, read_required_utf8, source_commit  # noqa: E402
from stage_table import StageTableError, parse_stage_table, stage_tiers  # noqa: E402

ROUTE_PATH, STAGES_PATH = Path("src/flow/skills/route/SKILL.md"), Path("src/flow/skills/route/stages.md")
EXECUTE_PATH, PLAN_PATH, TOOL_POLICY_PATH = Path("src/managed/investigate.md"), Path("src/managed/plan.md"), Path("src/flow/skills/route/tool-policy.json")
MUST_STOP_TEXT = "must-stop 守卫已停用。命令权限由 harness 的权限设置与资源侧共同管理；破坏性、不可逆或跨边界的动作仍须用户确认。"
TICKET_SIZES, ROUTE_SIZES = ("XS", "S"), ("XS", "S", "M", "L", "XL")
ROUTE_GRAPH_LIMITS = {"XS": (1, 1), "S": (1, 1), "M": (1, 3), "L": (2, 12), "XL": (2, 20)}
LEGACY_TICKET_PROVIDERS = {"execute": "flow:execute", "verify": "pstack:principle-prove-it-works", "review": "flow:review", "land": "flow:land"}
PROVIDER_RE = re.compile(r"(flow|pstack|spec):([a-z0-9-]+)((?:/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*)")


class ExportError(Exception):
    """输入仓库缺少安全、完整的导出材料。"""


def read_required(root: Path, relative: Path) -> str:
    return read_required_utf8(root / relative, ExportError, root=root, label=f"必需文件 {relative}")


def digest_payload(payload: dict[str, object]) -> str:
    return compute_content_digest(payload)


def read_source(root: Path, relative: Path) -> tuple[str, dict[str, object]]:
    content = read_required(root, relative)
    return content, {"path": relative.as_posix(), "sha256": digest_text(content), "bytes": len(content.encode("utf-8"))}


def parse_route_rules(route_text: str, stage_path: list[object]) -> list[dict[str, object]]:
    rules: dict[str, dict[str, object]] = {}
    in_sizes = header_seen = False
    for raw_line in route_text.splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            if in_sizes and header_seen:
                break
            in_sizes = line == "## 2. Size the task and pick the stage path"; continue
        if not in_sizes or not line.startswith("|"):
            if in_sizes and header_seen and line:
                break
            continue
        cells = tuple(c.strip() for c in line.strip("|").split("|"))
        if not header_seen:
            if cells != ("Size", "Signals", "Stage path"):
                raise ExportError("route size 表头必须是：Size | Signals | Stage path")
            header_seen = True; continue
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            continue
        if len(cells) != 3:
            raise ExportError("route size 表行列数不匹配")
        label, signals, path = cells
        if label == "Question":
            continue
        sizes: tuple[str, ...] = ("XS", "S") if label == "XS / S" else (("M",) if label.startswith("M,") else ((label,) if label in ROUTE_SIZES else ()))
        if not sizes:
            raise ExportError(f"route size 表含未知规模：{label}")
        if not path:
            raise ExportError(f"route size {label} 缺少 stage path")
        for size in sizes:
            if size in rules:
                if label.startswith("M,"):
                    continue
                raise ExportError(f"route size 重复定义：{size}")
            low, high = ROUTE_GRAPH_LIMITS[size]
            rules[size] = {"size": size, "stage_path": stage_path, "min_tickets": low, "max_tickets": high, "description": f"{signals}；{path}"[:2000]}
    if missing := [s for s in ROUTE_SIZES if s not in rules]:
        raise ExportError("route size 表缺少规模：" + ",".join(missing))
    return [rules[s] for s in ROUTE_SIZES]


def managed_stages(root: Path, stage_table: dict[str, dict[str, object]], sources: list[dict[str, object]]) -> list[dict[str, object]]:
    if "managed" in next(iter(stage_table.values())):
        providers = {st: row["providers"][0] for st, row in stage_table.items() if row["managed"] and row["providers"]}
        for st, row in stage_table.items():
            if row["managed"] and not row["providers"]:
                raise ExportError(f"托管阶段 {st} 必须声明 provider")
    else:
        providers = LEGACY_TICKET_PROVIDERS
    if not providers:
        raise ExportError("Stages 表没有 Managed ticket 阶段")
    stages = []
    for stage, provider in providers.items():
        row = stage_table.get(stage)
        if row is None:
            raise ExportError(f"Stages 表缺少 ticket 阶段：{stage}")
        if provider not in row["providers"]:
            raise ExportError(f"阶段 {stage} 没有声明 provider {provider}")
        m = PROVIDER_RE.fullmatch(provider)
        if m is None:
            raise ExportError(f"阶段 {stage} 的 provider 不合法：{provider}")
        plugin, skill, filename = m.groups()
        skills = (Path("src/flow") if plugin == "flow" else Path("plugins") / plugin) / "skills"
        if plugin == "spec":
            for cat in ("engineering", "productivity"):
                if (root / skills / cat / skill).is_dir():
                    skills /= cat; break
        provider_path = skills / skill / (filename.lstrip("/") or "SKILL.md")
        content, manifest = read_source(root, provider_path); sources.append(manifest)
        stages.append({"stage": stage, "provider": provider, "provider_path": provider_path.as_posix(), "gate": row["gate"], "tool_profile": row["tool_profile"], "instructions": content, "content_digest": digest_text(content)})
    return stages


def build_tool_policy(root: Path, stages: dict[str, dict[str, object]]) -> tuple[dict[str, object], dict[str, object]]:
    raw_text, manifest = read_source(root, TOOL_POLICY_PATH)
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ExportError(f"tool-policy.json 不是合法 JSON：{exc}") from exc
    if not isinstance(raw, dict) or raw.get("protocol_version") != "1.0":
        raise ExportError("tool-policy.json protocol_version 必须是 1.0")
    profiles, harnesses = raw.get("profiles"), raw.get("harnesses")
    if not isinstance(profiles, dict) or not profiles:
        raise ExportError("tool-policy.json profiles 必须是非空对象")
    if not isinstance(harnesses, dict) or not harnesses:
        raise ExportError("tool-policy.json harnesses 必须是非空对象")
    stage_profiles = {st: row["tool_profile"] for st, row in stages.items()}
    for st, prof in stage_profiles.items():
        if prof not in profiles:
            raise ExportError(f"阶段 {st} 引用了不存在的 tool profile：{prof}")
    policy: dict[str, object] = {"protocol_version": "1.0", "source_commit": source_commit(root), "stages": stage_profiles, "profiles": profiles, "harnesses": harnesses}
    policy["content_digest"] = digest_payload(policy)
    return policy, manifest


def export_investigation(root: Path) -> dict[str, object]:
    root = root.resolve(strict=True)
    route, stages, execute = read_required(root, ROUTE_PATH), read_required(root, STAGES_PATH), read_required(root, EXECUTE_PATH)
    if not re.search(r"(?im)^\s*\|\s*Question\s*\|.*(?:execute|investigate) only", route):
        raise ExportError("route 阶段表未声明 Question 只走 execute/investigate only 的只读路线")
    if not any("| execute |" in line.lower() for line in stages.splitlines()):
        raise ExportError("stages 表缺少 execute 阶段")
    return {"protocol_version": "1.0", "workflow_id": "jstack", "mode": "investigation", "source_commit": source_commit(root), "stages": ["execute"], "instructions": {"route": route, "stages": stages, "execute": execute}}


def export_ticket(root: Path, ticket_id: str, ticket_title: str, ticket_description: str | None, size: str, completion_target: str = "branch_ready", *, include_stage_tiers: bool = False) -> dict[str, object]:
    root = root.resolve(strict=True)
    if not ticket_id.strip() or len(ticket_id) > 200:
        raise ExportError("ticket id 必须为 1..200 字符")
    if not ticket_title.strip() or len(ticket_title) > 1000:
        raise ExportError("ticket title 必须为 1..1000 字符")
    if ticket_description is not None and (not ticket_description.strip() or len(ticket_description) > 20000):
        raise ExportError("ticket description 必须为 1..20000 字符")
    if size not in TICKET_SIZES:
        raise ExportError("ticket size 只接受 XS 或 S")
    if completion_target not in ("branch_ready", "pr_ready"):
        raise ExportError("completion target 只接受 branch_ready 或 pr_ready")
    route, route_m = read_source(root, ROUTE_PATH)
    stages_text, stages_m = read_source(root, STAGES_PATH)
    stage_table = parse_stage_table(stages_text, require_tiers=include_stage_tiers)
    tool_policy, policy_m = build_tool_policy(root, stage_table)
    sources = [route_m, stages_m, policy_m]
    stages = managed_stages(root, stage_table, sources)
    ticket: dict[str, object] = {"id": ticket_id.strip(), "title": ticket_title.strip()}
    if ticket_description is not None:
        ticket["description"] = ticket_description.strip()
    pkg: dict[str, object] = {
        "protocol_version": "1.0", "workflow_id": "jstack", "mode": "ticket", "source_commit": source_commit(root),
        "ticket": ticket, "route": {"size": size, "stages": [s["stage"] for s in stages]}, "stages": stages,
        "instructions": {"route": route, "stages": stages_text, "must_stop": MUST_STOP_TEXT}, "tool_policy": tool_policy,
        "must_stop": {"content": MUST_STOP_TEXT, "actions": [], "content_digest": digest_text(MUST_STOP_TEXT)},
        "completion_target": completion_target, "sources": sources,
    }
    if include_stage_tiers:
        pkg["stage_tiers"] = stage_tiers(stage_table)
    pkg["content_digest"] = digest_payload(pkg)
    return pkg


def export_route(root: Path, completion_target: str, *, include_stage_tiers: bool = False) -> dict[str, object]:
    root = root.resolve(strict=True)
    if completion_target not in ("branch_ready", "pr_ready"):
        raise ExportError("completion target 只接受 branch_ready 或 pr_ready")
    route, route_m = read_source(root, ROUTE_PATH)
    stages_text, stages_m = read_source(root, STAGES_PATH)
    plan, plan_m = read_source(root, PLAN_PATH)
    stage_table = parse_stage_table(stages_text, require_tiers=include_stage_tiers)
    tool_policy, policy_m = build_tool_policy(root, stage_table)
    archive = stage_table.get("archive")
    if archive is None:
        raise ExportError("Stages 表缺少 archive 阶段")
    archive_gate = archive.get("gate")
    if not isinstance(archive_gate, str) or not archive_gate.strip():
        raise ExportError("archive 阶段缺少 gate")
    sources = [route_m, stages_m, plan_m, policy_m]
    stage_templates = managed_stages(root, stage_table, sources)
    pkg: dict[str, object] = {
        "protocol_version": "1.0", "workflow_id": "jstack", "mode": "route", "source_commit": source_commit(root),
        "completion_target": completion_target, "route_rules": parse_route_rules(route, [s["stage"] for s in stage_templates]),
        "stage_templates": stage_templates, "instructions": {"route": route, "stages": stages_text, "plan": plan, "must_stop": MUST_STOP_TEXT},
        "tool_policy": tool_policy, "must_stop": {"content": MUST_STOP_TEXT, "actions": [], "content_digest": digest_text(MUST_STOP_TEXT)},
        "archive_gate": archive_gate, "sources": sources,
    }
    if include_stage_tiers:
        pkg["stage_tiers"] = stage_tiers(stage_table)
    pkg["content_digest"] = digest_payload(pkg)
    return pkg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 jstack managed 工作流包 JSON")
    parser.add_argument("--root", type=Path); parser.add_argument("--route", action="store_true"); parser.add_argument("--with-stage-tiers", action="store_true")
    parser.add_argument("--ticket-id"); parser.add_argument("--ticket-title"); parser.add_argument("--ticket-description")
    parser.add_argument("--size", choices=TICKET_SIZES); parser.add_argument("--completion-target", choices=("branch_ready", "pr_ready"))
    args = parser.parse_args(argv)
    root = args.root if args.root is not None else Path(__file__).resolve().parent.parent
    try:
        if args.route:
            for flag, val in (("--ticket-id", args.ticket_id), ("--size", args.size)):
                if val is not None:
                    raise ExportError(f"--route 不能与 {flag} 一起使用")
            for flag, val in (("--ticket-title", args.ticket_title), ("--ticket-description", args.ticket_description)):
                if val is not None:
                    raise ExportError(f"{flag} 只能与 --ticket-id 一起使用")
            payload = export_route(root, args.completion_target or "pr_ready", include_stage_tiers=args.with_stage_tiers)
        elif args.ticket_id is None:
            if args.with_stage_tiers:
                raise ExportError("--with-stage-tiers 需要 --route 或 --ticket-id")
            for flag, val in (("--ticket-title", args.ticket_title), ("--ticket-description", args.ticket_description), ("--completion-target", args.completion_target)):
                if val is not None:
                    raise ExportError(f"{flag} 只能与 --ticket-id 一起使用")
            payload = export_investigation(root)
        else:
            payload = export_ticket(root, args.ticket_id, args.ticket_title or args.ticket_id, args.ticket_description, args.size or "S", args.completion_target or "branch_ready", include_stage_tiers=args.with_stage_tiers)
    except (ExportError, StageTableError, OSError) as exc:
        print(f"managed-export: 错误：{exc}", file=sys.stderr)
        return 1
    json.dump(payload, sys.stdout, ensure_ascii=False, separators=(",", ":")); sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
