from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
from _export_common import compute_content_digest, find_route_dir, no_duplicate_keys, read_required_utf8, source_commit  # noqa: E402
from stage_table import NAME_RE, StageTableError, parse_stage_table  # noqa: E402

REQUIRED_CAPABILITIES = ("read", "grep", "find", "ls", "edit", "write", "bash", "delegate")
OPTIONAL_CAPABILITIES = ("web_search", "web_fetch")
CAPABILITIES = REQUIRED_CAPABILITIES + OPTIONAL_CAPABILITIES
HARNESSES = ("pi", "claude-code")
TOOL_RE = re.compile(r"^[A-Za-z0-9_.:/-]+$")


class ToolPolicyError(Exception):
    pass


def fail(message: str) -> None:
    raise ToolPolicyError(message)


def check_string_list(value: object, label: str, allowed: tuple[str, ...], *, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or (not value and not allow_empty):
        fail(f"{label} 必须是{'数组' if allow_empty else '非空数组'}")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item:
            fail(f"{label} 的每一项都必须是非空字符串")
        if item not in allowed:
            fail(f"{label} 里有未知能力：{item}")
        if item in seen:
            fail(f"{label} 里有重复能力：{item}")
        seen.add(item); result.append(item)
    return result


def validate_policy(policy: object) -> dict[str, object]:
    if not isinstance(policy, dict) or set(policy) != {"protocol_version", "profiles", "harnesses"}:
        fail("tool-policy.json 顶层必须是对象且只能有 protocol_version、profiles、harnesses")
    if policy["protocol_version"] != "1.0":
        fail("tool-policy.json 的 protocol_version 必须是 1.0")
    profiles = policy["profiles"]
    if not isinstance(profiles, dict) or not profiles:
        fail("tool-policy.json 的 profiles 必须是非空对象")
    for name, profile in profiles.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            fail(f"profile 名不合法：{name}")
        if not isinstance(profile, dict) or set(profile) != {"role", "capabilities", "optional_capabilities"}:
            fail(f"profile {name} 必须是对象且只能有 role、capabilities、optional_capabilities")
        if not isinstance(profile["role"], str) or not profile["role"]:
            fail(f"profile {name} 的 role 必须是非空字符串")
        req = check_string_list(profile["capabilities"], f"profile {name} 的 capabilities", REQUIRED_CAPABILITIES)
        opt = check_string_list(profile["optional_capabilities"], f"profile {name} 的 optional_capabilities", OPTIONAL_CAPABILITIES, allow_empty=True)
        if overlap := set(req) & set(opt):
            fail(f"profile {name} 的能力既是必需又是可选：{', '.join(sorted(overlap))}")
    harnesses = policy["harnesses"]
    if not isinstance(harnesses, dict) or set(harnesses) != set(HARNESSES):
        fail("tool-policy.json 的 harnesses 必须是对象且正好有 pi 和 claude-code")
    for h, mapping in harnesses.items():
        if not isinstance(mapping, dict):
            fail(f"harness {h} 的映射必须是对象")
        if set(mapping) != set(CAPABILITIES):
            u, m = sorted(set(mapping) - set(CAPABILITIES)), sorted(set(CAPABILITIES) - set(mapping))
            parts = ([f"未知能力 {', '.join(u)}"] if u else []) + ([f"缺少能力 {', '.join(m)}"] if m else [])
            fail(f"harness {h} 的映射不完整：{'；'.join(parts)}")
        shell_names = set(mapping["bash"].get("native", [])) if isinstance(mapping["bash"], dict) else set()
        for cap, spec in mapping.items():
            if not isinstance(spec, dict):
                fail(f"harness {h} 的 {cap} 映射必须是对象")
            if extra := sorted(set(spec) - {"native", "fallback", "extension"}):
                fail(f"harness {h} 的 {cap} 映射有未知字段：{', '.join(extra)}")
            native = spec.get("native")
            if not isinstance(native, list) or not native:
                fail(f"harness {h} 的 {cap} 必须有非空 native 数组")
            seen: set[str] = set()
            for t in native:
                if not isinstance(t, str) or not TOOL_RE.fullmatch(t):
                    fail(f"harness {h} 的 {cap} 有不合法的工具名：{t}")
                if t in seen:
                    fail(f"harness {h} 的 {cap} 有重复工具名：{t}")
                seen.add(t)
            if (fb := spec.get("fallback")) is not None:
                if cap == "bash":
                    fail(f"harness {h} 的 bash 不能有 shell fallback")
                if not isinstance(fb, str) or fb not in shell_names:
                    fail(f"harness {h} 的 {cap} fallback 必须是该 harness 的 shell 工具")
                if fb in seen:
                    fail(f"harness {h} 的 {cap} fallback 不能同时是原生工具")
            if (ext := spec.get("extension")) is not None and not isinstance(ext, bool):
                fail(f"harness {h} 的 {cap} extension 必须是布尔值")
    return policy


def load(root: Path) -> tuple[dict[str, str], dict[str, object], Path]:
    try:
        root = root.resolve(strict=True)
    except OSError as exc:
        fail(f"仓库根目录不存在：{root}（{exc.strerror or exc}）")
    route_dir = find_route_dir(root, ToolPolicyError)
    try:
        policy = json.loads(read_required_utf8(route_dir / "tool-policy.json", ToolPolicyError, root=root, label="tool-policy.json"), object_pairs_hook=lambda pairs: no_duplicate_keys(pairs, ToolPolicyError))
    except json.JSONDecodeError as exc:
        fail(f"tool-policy.json 不是合法 JSON：{exc}")
    policy = validate_policy(policy)
    stages = {name: row["tool_profile"] for name, row in parse_stage_table(read_required_utf8(route_dir / "stages.md", ToolPolicyError, root=root, label="stages.md")).items()}
    profiles = policy["profiles"]
    assert isinstance(profiles, dict)
    for stage, prof in stages.items():
        if prof not in profiles:
            fail(f"阶段 {stage} 引用了 tool-policy.json 里没有的 profile：{prof}")
    return stages, policy, route_dir


def export_payload(root: Path) -> dict[str, object]:
    stages, policy, _ = load(root)
    payload: dict[str, object] = {"protocol_version": "1.0", "source_commit": source_commit(root), "stages": stages, "profiles": policy["profiles"], "harnesses": policy["harnesses"]}
    payload["content_digest"] = compute_content_digest(payload)
    return payload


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
    stages, policy, _ = load(root)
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
