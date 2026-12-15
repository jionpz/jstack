"""Single tool policy schema for local and managed exports."""
from __future__ import annotations

import json
import re
from pathlib import Path

from _export_common import compute_content_digest, no_duplicate_keys, source_commit
from stage_table import NAME_RE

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
        # Validate shell names before checking other mappings' fallback references.
        shell_names: set[str] = set()
        for cap in ("bash", *(name for name in mapping if name != "bash")):
            spec = mapping[cap]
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
            if cap == "bash":
                shell_names = seen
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


def parse_policy(text: str, stage_table: dict[str, dict[str, object]]) -> tuple[dict[str, str], dict[str, object]]:
    try:
        raw = json.loads(text, object_pairs_hook=lambda pairs: no_duplicate_keys(pairs, ToolPolicyError))
    except json.JSONDecodeError as exc:
        fail(f"tool-policy.json 不是合法 JSON：{exc}")
    policy = validate_policy(raw)
    stages = {name: str(row["tool_profile"]) for name, row in stage_table.items()}
    profiles = policy["profiles"]
    assert isinstance(profiles, dict)
    for stage, prof in stages.items():
        if prof not in profiles:
            fail(f"阶段 {stage} 引用了 tool-policy.json 里没有的 profile：{prof}")
    return stages, policy


def policy_payload(root: Path, stages: dict[str, str], policy: dict[str, object]) -> dict[str, object]:
    payload = {"protocol_version": "1.0", "source_commit": source_commit(root), "stages": stages,
               "profiles": policy["profiles"], "harnesses": policy["harnesses"]}
    payload["content_digest"] = compute_content_digest(payload)
    return payload
