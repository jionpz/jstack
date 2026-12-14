from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
from _export_common import find_route_dir, read_required_utf8  # noqa: E402
from _tool_policy import HARNESSES, ToolPolicyError, fail, parse_policy, policy_payload  # noqa: E402
from stage_table import StageTableError, parse_stage_table  # noqa: E402


def load(root: Path) -> tuple[dict[str, str], dict[str, object]]:
    try:
        root = root.resolve(strict=True)
    except OSError as exc:
        fail(f"仓库根目录不存在：{root}（{exc.strerror or exc}）")
    route_dir = find_route_dir(root, ToolPolicyError)
    text = read_required_utf8(route_dir / "tool-policy.json", ToolPolicyError, root=root, label="tool-policy.json")
    table = parse_stage_table(read_required_utf8(route_dir / "stages.md", ToolPolicyError, root=root, label="stages.md"))
    return parse_policy(text, table)


def export_payload(root: Path) -> dict[str, object]:
    return policy_payload(root, *load(root))


def read_inventory(path: Path) -> set[str]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        fail(f"无法读取 inventory：{path}（{exc}）")
    except json.JSONDecodeError as exc:
        fail(f"inventory 不是合法 JSON：{exc}")
    if isinstance(value, list):
        names = value
    elif isinstance(value, dict) and isinstance(value.get("tools"), list):
        names = [t.get("name") if isinstance(t, dict) else fail("inventory 的 tools 每一项都必须是对象") for t in value["tools"]]
    else:
        fail("inventory 必须是工具名数组或 {tools: [...]} 对象")
    result: set[str] = set()
    for name in names:
        if not isinstance(name, str) or not name:
            fail("inventory 的工具名必须是非空字符串")
        result.add(name)
    return result


def resolve_payload(root: Path, *, stage: str | None, role: str | None, harness: str, inventory_path: Path, allow_shell_fallback: bool) -> dict[str, object]:
    stages, policy = load(root)
    if (stage is None) == (role is None):
        fail("必须且只能给 --stage 或 --role 之一")
    if stage is not None:
        if stage not in stages:
            fail(f"阶段表里没有阶段：{stage}")
        profile_name = stages[stage]
    else:
        profile_name = role or ""
        if profile_name not in policy["profiles"]:
            fail(f"tool-policy.json 里没有 profile：{profile_name}")
    if harness not in HARNESSES:
        fail(f"未知 harness：{harness}（可用 pi、claude-code）")
    profiles, harnesses = policy["profiles"], policy["harnesses"]
    assert isinstance(profiles, dict) and isinstance(harnesses, dict)
    profile, mapping, inventory = profiles[profile_name], harnesses[harness], read_inventory(inventory_path)
    assert isinstance(profile, dict) and isinstance(mapping, dict)
    tools: list[str] = []; degradations: list[dict[str, object]] = []; missing_req: list[dict[str, object]] = []; missing_opt: list[str] = []
    add = lambda t: tools.append(t) if t not in tools else None  # noqa: E731
    for cap in profile["capabilities"]:
        spec = mapping[cap]; native = spec["native"]
        if (chosen := next((t for t in native if t in inventory), None)) is not None:
            add(chosen); continue
        if isinstance(fb := spec.get("fallback"), str) and fb in inventory:
            if allow_shell_fallback:
                add(fb); degradations.append({"capability": cap, "native_candidates": native, "tool": fb, "reason": "native tool missing; shell fallback explicitly allowed"})
            else:
                missing_req.append({"capability": cap, "native_candidates": native, "fallback": fb, "reason": "--allow-shell-fallback required"})
            continue
        entry: dict[str, object] = {"capability": cap, "native_candidates": native}
        if isinstance(fb, str):
            entry["fallback"], entry["reason"] = fb, "native tool and shell fallback missing"
        missing_req.append(entry)
    for cap in profile["optional_capabilities"]:
        if (chosen := next((t for t in mapping[cap]["native"] if t in inventory), None)) is None:
            missing_opt.append(cap)
        else:
            add(chosen)
    if missing_req:
        fail("缺少必需工具：" + "；".join(f"{e['capability']}（候选 {', '.join(e['native_candidates'])}；{e.get('reason', '')}）" for e in missing_req))
    return {"protocol_version": "1.0", "harness": harness, "stage": stage, "profile": profile_name, "role": profile["role"], "native_tools": tools, "permissions": {"allowed_tools": list(tools)}, "degradations": degradations, "missing_optional": missing_opt}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 jstack 工具配置并解析为 harness 原生工具")
    sub = parser.add_subparsers(dest="command", required=True); default_root = Path(__file__).resolve().parent.parent
    ep = sub.add_parser("export"); ep.add_argument("--root", type=Path, default=default_root); ep.add_argument("--pretty", action="store_true")
    rp = sub.add_parser("resolve"); rp.add_argument("--root", type=Path, default=default_root); rp.add_argument("--stage"); rp.add_argument("--role")
    rp.add_argument("--harness", required=True); rp.add_argument("--inventory", type=Path, required=True); rp.add_argument("--allow-shell-fallback", action="store_true"); rp.add_argument("--pretty", action="store_true")
    args = parser.parse_args(argv)
    try:
        payload = export_payload(args.root) if args.command == "export" else resolve_payload(args.root, stage=args.stage, role=args.role, harness=args.harness, inventory_path=args.inventory, allow_shell_fallback=args.allow_shell_fallback)
    except (ToolPolicyError, StageTableError) as exc:
        print(f"tool-policy: 错误：{exc}", file=sys.stderr); return 1
    json.dump(payload, sys.stdout, ensure_ascii=False, **({"indent": 2} if args.pretty else {"separators": (",", ":")})); sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
