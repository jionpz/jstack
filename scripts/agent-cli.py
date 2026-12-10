"""Discover and call worktree-scoped JStack operations over versioned JSON."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/flow/skills/route"))
import config
import gate
import run_ledger as ledger


def obj(properties, required=None):
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "required": list(properties) if required is None else required}


def array(items):
    return {"type": "array", "items": items}


TEXT = {"type": "string"}
NONBLANK = {"type": "string", "pattern": r"\S"}
RUN_ID = {"type": "string", "pattern": r"^(?!\.{1,2}$)[A-Za-z0-9._-]+$"}
FINDING_ID = {"type": "string", "pattern": ledger.FINDING_ID_RE.pattern}
OUTCOME = {"type": "string", "enum": ["fixed", "dismissed"]}
RESOLUTION = obj({"run_id": RUN_ID, "finding_id": FINDING_ID, "outcome": OUTCOME, "reason": NONBLANK})
BLOCKER = obj({"code": TEXT, "message": TEXT, "finding_id": FINDING_ID}, ["code", "message"])
SUMMARY = obj({"run_id": RUN_ID, "stage": TEXT, "ticket": {"type": ["string", "null"]}})
STATUS = obj({
    "run_id": RUN_ID, "stage": TEXT, "gate": {"enum": ["blocked", "satisfied"]},
    "ci_status": {"const": "unobserved"}, "evidence_status": TEXT, "blockers": array(BLOCKER),
    "recovery": obj({"kind": TEXT, "hint": TEXT, "commands": array(TEXT)}),
    "delivery": obj({"recorded_commit": {"type": ["string", "null"]}, "recorded_prs": array(TEXT)}),
})

OPERATIONS = {
    "run.list": {
        "description": "列出当前工作树的活动运行，取得 run_id。无需会话 ID。",
        "effect": "read", "input_schema": obj({}), "result": obj({"runs": array(SUMMARY)}), "example": {},
    },
    "run.status": {
        "description": "读取阶段、本地门禁、下一步、交付时记录的 PR URL 和 commit SHA。省略 run_id 时使用当前会话。",
        "effect": "read", "input_schema": obj({"run_id": RUN_ID}, []), "result": STATUS, "example": {},
    },
    "review.resolve": {
        "description": "在当前工作树的 review 阶段记录已核实的发现处置。填写 fixed 或 dismissed 及依据。相同处置可重试，原有处置冲突时拒绝覆盖。",
        "effect": "write", "input_schema": RESOLUTION, "result": RESOLUTION,
        "example": {"run_id": "demo", "finding_id": "F1", "outcome": "fixed", "reason": "已补示例返回值并复核"},
    },
}
ACTION = obj({"operation": {"enum": list(OPERATIONS)}, "arguments": {"type": "object"}, "requires": array(TEXT)})
ERROR = obj({"code": TEXT, "message": TEXT, "field": TEXT, "expected": {"type": "object"},
             "schema_argv": array(TEXT)}, ["code", "message"])


class CallError(Exception):
    def __init__(self, code, message, *, field=None, expected=None, actions=(), exit_code=2):
        super().__init__(message)
        self.error = {"code": code, "message": message}
        if field is not None:
            self.error["field"] = field
        if expected is not None:
            self.error["expected"] = expected
        self.actions, self.exit_code = list(actions), exit_code


def action(name, **arguments):
    required = OPERATIONS[name]["input_schema"]["required"]
    return {"operation": name, "arguments": arguments, "requires": [k for k in required if k not in arguments]}


def success(data, actions=()):
    return {"version": 1, "status": "ok", "data": data, "next_actions": list(actions)}


def describe(name):
    spec = OPERATIONS[name]
    common = {"version": {"const": 1}, "next_actions": array(ACTION)}
    return {"operation": name, "description": spec["description"], "effect": spec["effect"],
            "input_schema": spec["input_schema"], "output_schema": {"oneOf": [
                obj({**common, "status": {"const": "ok"}, "data": spec["result"]}),
                obj({**common, "status": {"const": "error"}, "error": ERROR}),
            ]}, "example_argv": ["jstack", "call", name, json.dumps(spec["example"], ensure_ascii=False)]}


def validate(name, arguments):
    if not isinstance(arguments, dict):
        raise CallError("INVALID_ARGUMENT", "参数应为一个 JSON 对象")
    schema = OPERATIONS[name]["input_schema"]
    for key in schema["required"]:
        if key not in arguments:
            raise CallError("MISSING_ARGUMENT", f"缺少参数 {key}", field=key, expected=schema["properties"][key])
    for key, value in arguments.items():
        definition = schema["properties"].get(key)
        if definition is None:
            raise CallError("UNKNOWN_ARGUMENT", f"未知参数 {key}", field=key)
        if not isinstance(value, str):
            raise CallError("INVALID_ARGUMENT", f"{key} 需要字符串", field=key, expected=definition)
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise CallError("INVALID_ARGUMENT", f"{key} 含无效 Unicode 字符", field=key) from None
        matches = re.fullmatch if key in ("run_id", "finding_id") else re.search
        if "pattern" in definition and not matches(definition["pattern"], value):
            raise CallError("INVALID_ARGUMENT", f"{key} 格式无效", field=key, expected=definition)
        if "enum" in definition and value not in definition["enum"]:
            raise CallError("INVALID_ARGUMENT", f"{key} 可选值为 {', '.join(definition['enum'])}", field=key, expected=definition)


def check_record(state):
    """Validate the ledger fields exposed as agent-v1. Older snapshots may omit worktree and land."""
    run_id, stage, path = state.get("run_id"), state.get("stage"), state.get("path")
    if not isinstance(run_id, str) or not config.safe_id(run_id) or not isinstance(path, list) or not isinstance(stage, str) or stage not in path:
        raise CallError("STATE_CORRUPT", "运行记录缺少有效的 run_id、path 或 stage", exit_code=1)
    if (state.get("ticket") is not None and not isinstance(state["ticket"], str)
            or not all(isinstance(state.get(k, []), list) for k in ("evidence", "ask"))):
        raise CallError("STATE_CORRUPT", "运行记录中的 ticket、evidence 或 ask 无效", exit_code=1)
    land = state.get("land", {})
    if (not isinstance(land, dict) or land.get("commit") is not None and not isinstance(land["commit"], str)
            or not isinstance(land.get("prs", []), list) or not all(isinstance(p, str) for p in land.get("prs", []))):
        raise CallError("STATE_CORRUPT", "运行记录中的 land 字段无效", exit_code=1)
    review = state.get("review", {})
    if (not isinstance(review, dict) or not isinstance(review.get("resolutions", {}), dict)
            or not isinstance(review.get("findings", {}), dict)
            or not all(ledger.FINDING_ID_RE.fullmatch(fid) for fid in review.get("findings", {}))):
        raise CallError("STATE_CORRUPT", "运行记录中的 review 字段无效", exit_code=1)
    for fid, value in review.get("resolutions", {}).items():
        if (fid not in review.get("findings", {}) or not isinstance(value, dict)
                or value.get("action") not in OUTCOME["enum"]
                or not isinstance(value.get("text"), str) or not value["text"].strip()):
            raise CallError("STATE_CORRUPT", f"发现 {fid} 的处置记录缺少有效的结论或理由", exit_code=1)


def active_runs(root):
    for path in ledger._session_files(config.state_directory()):
        state = config.load_state(path)
        if state and ledger.in_worktree(state, root):
            yield path, state


def select_run(root, run_id):
    discover = [action("run.list")]
    if run_id is not None:
        for path, state in active_runs(root):
            if state.get("run_id") == run_id:
                check_record(state)
                return path, state
        raise CallError("RUN_NOT_FOUND", "当前工作树中找不到此活动运行", actions=discover, exit_code=1)
    sid = next((os.environ[k] for k in ledger.SESSION_ENV_ORDER if os.environ.get(k)), "")
    if not config.safe_id(sid):
        raise CallError("RUN_CONTEXT_REQUIRED", "请从当前工作树的活动运行中选择 run_id", actions=discover)
    path = config.state_directory() / sid
    if path.is_file():
        state = config.load_state(path)
        if state is None:
            raise CallError("STATE_CORRUPT", "无法读取当前会话的运行记录", exit_code=1)
        if ledger.in_worktree(state, root):
            check_record(state)
            return path, state
    raise CallError("NO_ACTIVE_RUN", "当前工作树与会话没有绑定的活动运行", actions=discover, exit_code=1)


def status(path, state, root):
    view = gate.evaluate_snapshot(path, state, mode="readonly", fallback_repo=root)
    if "STATE_CORRUPT" in view["reason_codes"]:
        raise CallError("STATE_CORRUPT", view["missing"][0], exit_code=1)
    run_id = state["run_id"]
    blockers = view["blockers"]
    actions = []
    if view["stage"] == "review" and view["recovery"]["kind"] == "auto_recover":
        actions = [action("review.resolve", run_id=run_id, finding_id=b["finding_id"])
                   for b in blockers if b["code"] == "REVIEW_FINDING_OPEN"]
    land = state.get("land") or {}
    recovery = dict(view["recovery"])
    recovery["commands"] = [cmd.replace("stage.sh ", f"jstack run --run {run_id} ", 1) for cmd in recovery["commands"]]
    return success({"run_id": run_id, "stage": view["stage"], "gate": "satisfied" if view["ok"] and not view["paused"] else "blocked",
                    "blockers": blockers, "evidence_status": view["evidence_status"], "ci_status": view["ci_status"],
                    "recovery": recovery, "delivery": {"recorded_commit": land.get("commit") or None,
                                                       "recorded_prs": land.get("prs") or []}}, actions)


def call(name, arguments):
    validate(name, arguments)
    root = config.worktree_root(Path.cwd()) or Path.cwd().resolve()
    if name == "run.list":
        rows = []
        for _, state in active_runs(root):
            check_record(state)
            rows.append({"run_id": state["run_id"], "stage": state["stage"], "ticket": state.get("ticket") or None})
        return success({"runs": rows}, [action("run.status", run_id=rows[0]["run_id"])] if len(rows) == 1 else [])
    path, state = select_run(root, arguments.get("run_id"))
    if name == "run.status":
        return status(path, state, root)
    rid, fid, outcome = (arguments[k] for k in ("run_id", "finding_id", "outcome"))
    reason = ledger._collapse([arguments["reason"]])
    follow = [action("run.status", run_id=rid)]
    try:
        ledger._cmd_review(["resolution", fid, outcome, reason], path, path.parent, os.environ.get("JSTACK_SUBAGENT_ID"),
                           bound_run=(rid, root))
    except ledger.LedgerError as exc:
        raise CallError(exc.kind, str(exc), actions=[action("run.list")] if exc.kind == "RUN_NOT_FOUND" else follow,
                        exit_code=1) from exc
    return success({**arguments, "reason": reason}, follow)


def native(argv):
    if argv == ["runs"]:
        return "run.list", {}
    if argv[0] == "run":
        rest, args = argv[1:], {}
        if rest[:1] == ["--run"] and len(rest) >= 2:
            args["run_id"], rest = rest[1], rest[2:]
        if rest == ["status"]:
            return "run.status", args
        if rest[:2] == ["review", "resolution"] and len(rest) <= 5:
            return "review.resolve", {**args, **dict(zip(("finding_id", "outcome", "reason"), rest[2:]))}
    raise CallError("INVALID_ARGUMENT", "运行 jstack schema 发现操作，或用 jstack call <操作> <JSON> 传参")


def json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CallError("INVALID_JSON", f"JSON 字段重复：{key}", field=key)
        result[key] = value
    return result


def read_arguments(raw):
    def invalid_constant(value):
        raise ValueError(f"非法 JSON 常量 {value}")
    try:
        return json.loads(sys.stdin.buffer.read().decode("utf-8") if raw == "-" else raw,
                          object_pairs_hook=json_object, parse_constant=invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise CallError("INVALID_JSON", f"参数 JSON 无效：{exc}") from None


def dispatch(argv):
    cmd, rest = argv[0], argv[1:]
    if (cmd == "schema" and not rest) or rest in (["--help"], ["-h"]):
        return success({"operations": [{"operation": k, "effect": v["effect"], "description": v["description"]}
                                       for k, v in OPERATIONS.items()],
                        "describe": "jstack schema <操作>", "call": "jstack call <操作> [JSON|-]"})
    if cmd in ("run", "runs"):
        name, arguments = native(argv[:-2])
    elif rest and len(rest) <= (1 if cmd == "schema" else 2):
        name = rest[0]
    else:
        raise CallError("USAGE", "用法：jstack schema [操作] 或 jstack call <操作> [JSON|-]")
    if name not in OPERATIONS:
        raise CallError("UNKNOWN_OPERATION", f"未知操作 {name}，运行 jstack schema 查看目录")
    if cmd == "schema" or (cmd == "call" and rest[1:] in (["--help"], ["-h"])):
        return success(describe(name))
    try:
        if cmd == "call":
            arguments = read_arguments(rest[1]) if len(rest) == 2 else {}
        return call(name, arguments)
    except CallError as exc:
        exc.error["schema_argv"] = ["jstack", "schema", name]
        raise


def main(argv):
    rc = 0
    try:
        reply = dispatch(argv)
    except CallError as exc:
        exc.error.setdefault("schema_argv", ["jstack", "schema"])
        reply = {"version": 1, "status": "error", "error": exc.error, "next_actions": exc.actions}
        rc = exc.exit_code
    except (OSError, ValueError) as exc:
        reply = {"version": 1, "status": "error", "error": {"code": "STATE_IO_ERROR", "message": str(exc)}, "next_actions": []}
        rc = 1
    sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8", "backslashreplace"))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
