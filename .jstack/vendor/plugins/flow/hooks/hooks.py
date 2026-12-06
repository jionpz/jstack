#!/usr/bin/env python3
"""Single-process UserPromptSubmit / Stop hook engine for all 5 harnesses."""
from __future__ import annotations

import json, os, sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROUTE = _HERE.parent / "skills/route"
if str(_ROUTE) not in sys.path:
    sys.path.insert(0, str(_ROUTE))

import config, gate, run_ledger, stage_table

ENV_SIDS = ("JSTACK_SESSION_ID", "PI_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CURSOR_CONVERSATION_ID", "CODEX_SESSION_ID")
def _hook_sid(payload: dict[str, object]) -> str:
    return next((str(payload[k]) for k in ("session_id", "conversation_id") if isinstance(payload.get(k), str) and payload[k]), "") or next((os.environ[k] for k in ENV_SIDS if os.environ.get(k)), "")
def _cursor_cfg_has(path: Path, event: str, cmd: str) -> bool:
    try: entries = json.loads(path.read_text(encoding="utf-8")).get("hooks", {}).get(event, [])
    except (OSError, ValueError, AttributeError): return False
    return isinstance(entries, list) and any(isinstance(e, dict) and e.get("command") == cmd for e in entries)
def _cursor_defer(script: str, event: str) -> bool:
    if not os.environ.get("CURSOR_VERSION"): return False
    name = Path(script).name
    try: self_phys = str(Path(script).resolve())
    except OSError: return False
    src = os.environ.get("JSTACK_CURSOR_HOOK_SOURCE", "")
    if not src:
        try:
            cdir = Path.home() / ".claude/plugins"
            if cdir.exists() and self_phys.startswith(str(cdir.resolve()) + "/"): src = "claude-plugin"
        except OSError: pass
    lhook = Path.home() / f".cursor/plugins/local/flow/hooks/{name}"
    if src and os.access(lhook, os.X_OK) and _cursor_cfg_has(lhook.parent / "hooks.cursor.json", event, f'"${{CURSOR_PLUGIN_ROOT}}"/hooks/{name}'):
        return True
    proj = os.environ.get("CURSOR_PROJECT_DIR", "") or (os.environ.get("CLAUDE_PROJECT_DIR", "") if src == "claude-project" else "")
    if not proj: return False
    try:
        pphys = Path(proj).resolve()
        target = pphys / f".jstack/vendor/plugins/flow/hooks/{name}"
        if not os.access(target, os.X_OK) or (self_phys == str(target.resolve()) and src != "claude-project"): return False
    except OSError: return False
    return _cursor_cfg_has(pphys / ".cursor/hooks.json", event, f'"${{CURSOR_PROJECT_DIR}}/.jstack/vendor/plugins/flow"/hooks/{name}')
def _emit(text: str, proto: str) -> None:
    if not text: return
    out = {"continue": True, "additional_context": text} if proto == "cursor" else ({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}} if proto == "codex" else None)
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")) if out else text)
def _steady_owed(data: dict[str, object], stage: str, n: int, repo: Path | None) -> str:
    if stage in ("verify", "archive"): return f"{stage} 证据" if n == 0 else ""
    if stage == "review":
        rev = data.get("review") if isinstance(data.get("review"), dict) else {}
        unres = len(set(rev.get("findings") or {}) - set(rev.get("resolutions") or {}))
        return f"未处置 finding {unres} 条" if unres else ("" if rev.get("complete") else "review complete")
    if stage == "land":
        land = data.get("land") if isinstance(data.get("land"), dict) else {}
        if not land.get("commit"): return "land commit"
        if not land.get("prs") and config.git(str(repo) if repo else (os.environ.get("JSTACK_REPO") or "."), "remote")[1]: return "land pr"
    return ""
def _prompt(payload: dict[str, object], script: str, commands_arg: str) -> int:
    if _cursor_defer(script, "beforeSubmitPrompt"): return 0
    proto = "cursor" if payload.get("hook_event_name") == "beforeSubmitPrompt" else ("codex" if payload.get("turn_id") else "claude")
    sid, state_dir = _hook_sid(payload), config.state_directory()
    sf = (state_dir / sid) if sid and config.safe_id(sid) else None
    receipt = f"jstack 提示门禁注入：session={sid}（仅证明提示 hook 已运行，Stop 未由此验证）" if sf else ""
    data = config.load_state(sf) if sf else None
    if data and not os.environ.get("JSTACK_REPO") and data.get("repo"): os.environ["JSTACK_REPO"] = str(data["repo"])
    repo = config.find_repo_root()
    warn = config.config_warning(repo)
    if sf is None or data is None:
        if sf: sf.with_name(sf.name + ".prompt").unlink(missing_ok=True)
        lines = [x for x in (receipt, warn) if x]
        if receipt: lines.append(f"jstack: 修改、审查、排错和仓库代码问题先加载本仓库的 route，按其阶段表执行。若技能列表里没有它，读取 {_ROUTE}/SKILL.md。普通对话直接回复；用户已明确调用其他入口时直接沿用。")
        _emit("\n".join(lines), proto); return 0
    if data.get("ask"): run_ledger._cmd_clear_ask(sf, state_dir)
    path = [str(s) for s in (data.get("path") or [])] if isinstance(data.get("path"), list) else []
    stage = str(data.get("stage") or "")
    if not path or not stage: return 0
    nxt = path[path.index(stage) + 1] if stage in path and path.index(stage) + 1 < len(path) else ""
    n = sum(1 for e in (data.get("evidence") or []) if isinstance(e, dict) and e.get("stage") == stage)  # type: ignore[union-attr]
    d = len(data.get("defaults") or [])  # type: ignore[arg-type]
    cmds_path = Path(commands_arg) if commands_arg else (_ROUTE / "commands.txt")
    cmds_raw = cmds_path.read_text(encoding="utf-8", errors="replace") if cmds_path.is_file() else ""
    cmds_sig = str(run_ledger._posix_cksum(cmds_raw.encode("utf-8"))) if cmds_path.is_file() else ""
    cfg_one = " ".join(config.config_summary_items(repo))
    sig = f"{data.get('run_id', '')}|{stage}|{','.join(path)}|{cmds_sig}|{cfg_one}|{warn}"
    pstate, st = sf.with_name(sf.name + ".prompt"), f'"{_ROUTE}/stage.sh"'
    if not pstate.is_file() or pstate.read_text(encoding="utf-8", errors="replace").rstrip("\n") != sig:
        try: pstate.write_text(sig + "\n", encoding="utf-8")
        except OSError: pass
        row = stage_table.parse_stage_table(config.stages_path_for(repo, _ROUTE / "stages.md").read_text(encoding="utf-8"), require_tool_profile=False).get(stage, {"output": "", "gate": ""})
        arrow = " → ".join(f"[{s}]" if s == stage else s for s in path)
        out = [receipt, f"jstack 阶段门禁：当前阶段 {stage}", f"路径：{arrow}", f"本阶段产出：{row.get('output', '')}", f"本阶段门禁：{row.get('gate', '')}", f"本阶段已记录证据：{n} 条", f"下一阶段：{nxt or '无，这是路径上的最后一个阶段'}"]
        if d: out.append(f"已采用的默认决定：{d} 条（收尾摘要里逐条列出，让用户能改）")
        out.append(f"阶段脚本：{st}。下列子命令均通过这个脚本运行（完整列表见 --help）。")
        if nxt: out.append(f"门禁满足后运行 enter {nxt}")
        out.extend(f"{p[1]}：{p[2]}" for p in (ln.split("\t", 2) for ln in cmds_raw.splitlines()) if len(p) == 3 and p[0] == "core")
        if cfg_one: out.append(f"仓库配置：{cfg_one}")
        if warn: out.append(warn)
    else:
        owe = _steady_owed(data, stage, n, repo)
        seg = (f" | 待补：{owe}" if owe else "") + (f" | 已采用的默认决定：{d} 条" if d else "")
        line3 = f"仓库配置：{cfg_one} | {warn}" if cfg_one and warn else (f"仓库配置：{cfg_one}" if cfg_one else warn)
        out = [receipt, f"jstack 阶段门禁：当前阶段 {stage} | 证据 {n} 条{seg} | 下一步：{f'enter {nxt}' if nxt else 'end'} | {st}"]
        if line3: out.append(line3)
    _emit("\n".join(out), proto); return 0
def _stop(payload: dict[str, object], script: str) -> int:
    if _cursor_defer(script, "stop"): return 0
    is_cursor = payload.get("hook_event_name") == "stop"
    if not is_cursor and payload.get("stop_hook_active") is True: return 0
    sid = _hook_sid(payload)
    sf = (config.state_directory() / sid) if sid and config.safe_id(sid) else None
    data = config.load_state(sf) if sf else None
    if sf is None or data is None: return 0
    asks = [str(q) for q in (data.get("ask") or []) if q]  # type: ignore[union-attr]
    lc = payload.get("loop_count")
    if is_cursor:
        if payload.get("status") != "completed" or (isinstance(lc, (int, float)) and not isinstance(lc, bool) and int(lc) >= 3) or asks: return 0
    elif asks and (msg := str(payload.get("last_assistant_message") or "")) and any(q in msg for q in asks): return 0
    cwd = payload.get("cwd")
    fb = Path(cwd) if isinstance(cwd, str) and cwd and not os.environ.get("JSTACK_REPO") else Path(os.environ.get("JSTACK_REPO") or os.getcwd())
    res = gate.evaluate_gate(sf, mode="stop", fallback_repo=fb)
    if res["ok"]: return 0
    st = f'"{_ROUTE}/stage.sh"'
    reason = f'jstack verify/review/land 门禁：以下阶段产出尚未齐全：{";".join(str(m) for m in res["missing"])}。请按当前阶段进入并记录真实结果；执行 {st} show 可查看现有状态。等待用户决定时先执行 {st} ask "<具体问题>"，再在回复中完整提出该问题。'  # type: ignore[index]
    print(json.dumps({"followup_message": reason} if is_cursor else {"decision": "block", "reason": reason}, ensure_ascii=False, separators=(",", ":")))
    return 0
def main() -> int:
    mode, script, cmds, argv = sys.argv[1], "", "", sys.argv[2:]
    while argv:
        if argv[0] in ("--script", "--commands") and len(argv) > 1:
            if argv[0] == "--script": script = argv[1]
            else: cmds = argv[1]
            argv = argv[2:]
        else: argv = argv[1:]
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        return (_prompt(payload, script, cmds) if mode == "prompt" else _stop(payload, script)) if isinstance(payload, dict) else 0
    except Exception: return 0
if __name__ == "__main__":
    raise SystemExit(main())
