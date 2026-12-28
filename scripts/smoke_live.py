#!/usr/bin/env python3
"""JStack optional live behavioral smoke & deterministic JSONL trace normalizer."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(os.environ["JSTACK_ROOT"]).resolve() if os.environ.get("JSTACK_ROOT") else Path(__file__).resolve().parent.parent

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_INCONCLUSIVE = 2
EXIT_SKIPPED = 77

KNOWN_CLAUDE_TOP_TYPES = {"system", "assistant", "user", "result", "stream_event", "rate_limit_event"}
KNOWN_CODEX_TOP_TYPES = {
    "thread.started",
    "turn.started",
    "turn.completed",
    "turn.failed",
    "item.started",
    "item.updated",
    "item.completed",
    "error",
}

READ_BINS = {"cat", "sed", "head", "tail", "nl", "bat", "less", "more"}
WRITE_BINS = {"tee", "rm", "mv", "cp", "touch", "chmod", " truncate", "patch", "apply_patch"}
WRITE_TOOLS_CLAUDE = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


@dataclass(frozen=True)
class RepoSnapshot:
    head_sha: str
    index_stage: str
    files: dict[str, tuple[int, str]]  # rel_path -> (st_mode, sha256)
    untracked: tuple[str, ...]


@dataclass
class TraceSummary:
    harness: str
    session_id: str | None = None
    session_started: bool = False
    turn_completed: bool = False
    turn_failed: bool = False
    error_messages: list[str] = field(default_factory=list)
    inconclusive_reasons: list[str] = field(default_factory=list)
    files_read_attempted: set[str] = field(default_factory=set)
    files_read_succeeded: set[str] = field(default_factory=set)
    opaque_commands_executed: bool = False
    skills_loaded: set[str] = field(default_factory=set)
    skills_attempted: set[str] = field(default_factory=set)
    agents_requested: list[dict[str, Any]] = field(default_factory=list)
    writes_attempted: list[str] = field(default_factory=list)
    final_text: str = ""


def capture_repo_snapshot(repo: Path) -> RepoSnapshot:
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    stage = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--stage"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    untracked_out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    untracked = tuple(sorted(ln.strip() for ln in untracked_out.splitlines() if ln.strip()))

    files: dict[str, tuple[int, str]] = {}
    for dp, dirnames, filenames in os.walk(repo, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        cur = Path(dp)
        for fn in sorted(filenames):
            p = cur / fn
            rel = p.relative_to(repo).as_posix()
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                digest = hashlib.sha256(os.readlink(p).encode("utf-8", errors="surrogateescape")).hexdigest()
            elif stat.S_ISREG(st.st_mode):
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
            else:
                digest = "special"
            files[rel] = (stat.S_IMODE(st.st_mode), digest)
    return RepoSnapshot(head_sha=head, index_stage=stage, files=files, untracked=untracked)


def _normalize_path_token(raw_path: str, repo_root: Path | None) -> str:
    cleaned = raw_path.strip().strip("'\"")
    if not cleaned:
        return ""
    p = Path(cleaned)
    if repo_root is not None:
        rr = repo_root.resolve(strict=False)
        cand = p.resolve(strict=False) if p.is_absolute() else (rr / p).resolve(strict=False)
        try:
            return cand.relative_to(rr).as_posix()
        except ValueError:
            return cand.as_posix()
    return p.as_posix().lstrip("./") if not p.is_absolute() else p.as_posix()


def _analyze_shell_command(cmd_str: str, repo_root: Path | None) -> tuple[set[str], list[str], bool]:
    """Extract (read_paths, write_descriptions, is_opaque) from a shell command string."""
    reads: set[str] = set()
    writes: list[str] = []
    stripped = cmd_str.strip()
    if not stripped:
        return reads, writes, False

    if re.search(r"(?:^|[^0-9>])>>?\s*(?!/dev/null\b)\S", stripped) or "apply_patch" in stripped:
        writes.append(stripped)

    # Split simple command chains (`&&`, `;`, `|`) after unwrapping `bash -lc "..."` if present.
    try:
        top_tokens = shlex.split(stripped)
    except ValueError:
        return reads, writes, True

    if len(top_tokens) >= 3 and Path(top_tokens[0]).name in ("bash", "sh", "zsh") and top_tokens[1] in ("-c", "-lc"):
        return _analyze_shell_command(top_tokens[2], repo_root)

    segments = re.split(r"\s*(?:&&|\|\||;|\|)\s*", stripped)
    opaque = False
    for seg in segments:
        seg = seg.strip()
        if not seg:
            continue
        try:
            toks = shlex.split(seg)
        except ValueError:
            opaque = True
            continue
        if not toks:
            continue
        # Strip leading `cd <dir>`
        if Path(toks[0]).name == "cd":
            continue
        bname = Path(toks[0]).name
        if bname in WRITE_BINS or (
            bname == "git" and len(toks) > 1
            and toks[1] in ("commit", "checkout", "reset", "clean", "add", "rm", "mv", "push")
        ):
            writes.append(seg)
            continue
        if (
            bname in ("gh", "glab") and len(toks) >= 3 and toks[1] in ("issue", "pr", "mr", "label")
            and toks[2] in ("create", "edit", "update", "comment", "close", "merge", "delete", "note")
        ):
            writes.append(seg)
            continue
        if bname == "sed" and any(t == "-i" or t.startswith("-i") for t in toks[1:]):
            writes.append(seg)
            continue
        if bname in READ_BINS:
            file_args = [t for t in toks[1:] if not t.startswith("-")]
            if bname == "sed" and file_args:
                # First non-flag token in sed is the script expression unless `-e`/`-f` was used.
                if not any(t in ("-e", "-f") or t.startswith("-e") for t in toks[1:]):
                    file_args = file_args[1:]
            if not file_args:
                opaque = True
            for fa in file_args:
                norm = _normalize_path_token(fa, repo_root)
                if norm:
                    reads.add(norm)
        elif bname in ("rg", "grep", "ls", "find", "pwd", "true", "echo", "printf", "test", "["):
            # Safe listing/search commands; check if rg targets specific file paths.
            if bname in ("rg", "grep"):
                non_flags = [t for t in toks[1:] if not t.startswith("-")]
                for cand in non_flags[1:]:
                    if "/" in cand or cand.endswith((".md", ".py", ".json", ".sh")):
                        reads.add(_normalize_path_token(cand, repo_root))
        elif bname == "git" and len(toks) > 1 and toks[1] in ("status", "diff", "log", "show", "rev-parse", "ls-files"):
            continue
        else:
            opaque = True
    return reads, writes, opaque


def parse_claude_stream_json(raw_lines: Iterable[str], repo_root: Path | None = None) -> TraceSummary:
    summary = TraceSummary(harness="claude-code")
    pending_tools: dict[str, tuple[str, dict[str, Any], str | None]] = {}
    agents_by_id: dict[str, dict[str, Any]] = {}
    recognized_events = 0
    text_chunks: list[str] = []

    for idx, raw in enumerate(raw_lines, 1):
        ln = raw.strip()
        if not ln:
            continue
        try:
            ev = json.loads(ln)
        except ValueError:
            summary.inconclusive_reasons.append(f"line_{idx}_invalid_json")
            continue
        if not isinstance(ev, dict) or not isinstance(ev.get("type"), str):
            summary.inconclusive_reasons.append(f"line_{idx}_invalid_event_object")
            continue

        etype = ev["type"]
        if etype not in KNOWN_CLAUDE_TOP_TYPES:
            summary.inconclusive_reasons.append(f"unknown_claude_event:{etype}")
            continue
        recognized_events += 1

        if isinstance(ev.get("session_id"), str) and ev["session_id"] and not summary.session_id:
            summary.session_id = ev["session_id"]

        parent_tuid = ev.get("parent_tool_use_id") if isinstance(ev.get("parent_tool_use_id"), str) else None
        if parent_tuid and parent_tuid in agents_by_id:
            agents_by_id[parent_tuid]["started"] = True

        if etype == "system":
            if ev.get("subtype") == "init":
                summary.session_started = True
        elif etype == "assistant":
            summary.session_started = True
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text" and parent_tuid is None and isinstance(block.get("text"), str):
                    text_chunks.append(block["text"])
                elif btype == "tool_use":
                    tuid = str(block.get("id") or f"anon_{idx}")
                    tname = str(block.get("name") or "")
                    tinp = block.get("input") if isinstance(block.get("input"), dict) else {}
                    pending_tools[tuid] = (tname, tinp, parent_tuid)

                    if tname == "Read":
                        fp = str(tinp.get("file_path") or tinp.get("path") or "")
                        norm = _normalize_path_token(fp, repo_root)
                        if norm:
                            summary.files_read_attempted.add(norm)
                    elif tname == "Skill":
                        sk_name = str(tinp.get("skill") or tinp.get("name") or "")
                        if sk_name:
                            summary.skills_attempted.add(sk_name)
                    elif tname in WRITE_TOOLS_CLAUDE:
                        fp = str(tinp.get("file_path") or tinp.get("path") or tname)
                        summary.writes_attempted.append(f"{tname}:{_normalize_path_token(fp, repo_root)}")
                    elif tname in ("Agent", "Task"):
                        ag_type = str(tinp.get("subagent_type") or tinp.get("agent") or "general-purpose")
                        rec = {
                            "id": tuid,
                            "agent": ag_type,
                            "prompt": str(tinp.get("prompt") or ""),
                            "started": False,
                            "completed": False,
                            "is_error": False,
                        }
                        agents_by_id[tuid] = rec
                        summary.agents_requested.append(rec)
                    elif tname == "Bash":
                        cmd_s = str(tinp.get("command") or "")
                        r_paths, w_ops, is_op = _analyze_shell_command(cmd_s, repo_root)
                        summary.files_read_attempted.update(r_paths)
                        summary.writes_attempted.extend(w_ops)
                        if is_op:
                            summary.opaque_commands_executed = True
        elif etype == "user":
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                tuid = str(block.get("tool_use_id") or "")
                is_err = bool(block.get("is_error"))
                if tuid not in pending_tools:
                    continue
                tname, tinp, _pt = pending_tools[tuid]
                if tname == "Read" and not is_err:
                    fp = str(tinp.get("file_path") or tinp.get("path") or "")
                    norm = _normalize_path_token(fp, repo_root)
                    if norm:
                        summary.files_read_succeeded.add(norm)
                elif tname == "Skill" and not is_err:
                    sk_name = str(tinp.get("skill") or tinp.get("name") or "")
                    if sk_name:
                        summary.skills_loaded.add(sk_name)
                elif tname in ("Agent", "Task") and tuid in agents_by_id:
                    if is_err:
                        agents_by_id[tuid]["is_error"] = True
                    else:
                        agents_by_id[tuid]["started"] = True
                        agents_by_id[tuid]["completed"] = True
                elif tname == "Bash" and not is_err:
                    cmd_s = str(tinp.get("command") or "")
                    r_paths, _w_ops, _is_op = _analyze_shell_command(cmd_s, repo_root)
                    summary.files_read_succeeded.update(r_paths)
        elif etype == "result":
            is_err = bool(ev.get("is_error")) or str(ev.get("subtype") or "") != "success"
            if is_err:
                summary.turn_failed = True
                summary.error_messages.append(str(ev.get("result") or ev.get("subtype") or "claude_result_error"))
            else:
                summary.turn_completed = True
                if isinstance(ev.get("result"), str) and not text_chunks:
                    text_chunks.append(ev["result"])

    summary.final_text = "\n".join(t for t in text_chunks if t).strip()
    if recognized_events == 0:
        summary.inconclusive_reasons.append("empty_or_unrecognized_stream")
    for ag in summary.agents_requested:
        if not ag["completed"] and not ag["is_error"]:
            summary.inconclusive_reasons.append(f"unfinished_subagent:{ag['agent']}")
    return summary


def parse_codex_jsonl(raw_lines: Iterable[str], repo_root: Path | None = None) -> TraceSummary:
    summary = TraceSummary(harness="codex")
    agents_by_id: dict[str, dict[str, Any]] = {}
    recognized_events = 0
    text_chunks: list[str] = []

    for idx, raw in enumerate(raw_lines, 1):
        ln = raw.strip()
        if not ln:
            continue
        try:
            ev = json.loads(ln)
        except ValueError:
            summary.inconclusive_reasons.append(f"line_{idx}_invalid_json")
            continue
        if not isinstance(ev, dict) or not isinstance(ev.get("type"), str):
            summary.inconclusive_reasons.append(f"line_{idx}_invalid_event_object")
            continue

        etype = ev["type"]
        if etype not in KNOWN_CODEX_TOP_TYPES:
            summary.inconclusive_reasons.append(f"unknown_codex_event:{etype}")
            continue
        recognized_events += 1

        if etype == "thread.started":
            summary.session_started = True
            if isinstance(ev.get("thread_id"), str) and ev["thread_id"]:
                summary.session_id = ev["thread_id"]
        elif etype == "turn.started":
            summary.session_started = True
        elif etype == "turn.completed":
            summary.turn_completed = True
        elif etype in ("turn.failed", "error"):
            summary.turn_failed = True
            err_obj = ev.get("error")
            msg = err_obj.get("message") if isinstance(err_obj, dict) else (ev.get("message") or etype)
            summary.error_messages.append(str(msg))
        elif etype in ("item.started", "item.updated", "item.completed"):
            item = ev.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                summary.inconclusive_reasons.append(f"line_{idx}_invalid_item")
                continue
            itype = item["type"]
            iid = str(item.get("id") or f"item_{idx}")

            if itype in ("agent_message", "message"):
                if etype == "item.completed" and isinstance(item.get("text"), str):
                    text_chunks.append(item["text"])
            elif itype == "reasoning":
                continue
            elif itype == "command_execution":
                cmd_s = str(item.get("command") or "")
                r_paths, w_ops, is_op = _analyze_shell_command(cmd_s, repo_root)
                summary.files_read_attempted.update(r_paths)
                for w in w_ops:
                    if w not in summary.writes_attempted:
                        summary.writes_attempted.append(w)
                if is_op:
                    summary.opaque_commands_executed = True
                if etype == "item.completed":
                    exit_code = item.get("exit_code")
                    status = item.get("status")
                    if exit_code == 0 and status in (None, "completed"):
                        summary.files_read_succeeded.update(r_paths)
            elif itype in ("file_change", "patch_apply"):
                summary.writes_attempted.append(f"{itype}:{iid}")
            elif itype in ("subagent", "collab_tool_call", "tool_call", "mcp_tool_call"):
                tname = str(item.get("tool") or item.get("name") or itype)
                args = item.get("arguments") if isinstance(item.get("arguments"), dict) else (
                    item.get("input") if isinstance(item.get("input"), dict) else item
                )
                if itype in ("subagent", "collab_tool_call") or tname in ("spawn_agent", "Agent", "Task"):
                    ag_name = str(
                        args.get("agent_type")
                        or args.get("subagent_type")
                        or args.get("agent")
                        or item.get("agent_type")
                        or "default"
                    )
                    rec = agents_by_id.get(iid)
                    if rec is None:
                        rec = {
                            "id": iid,
                            "agent": ag_name,
                            "prompt": str(args.get("prompt") or args.get("message") or ""),
                            "started": False,
                            "completed": False,
                            "is_error": False,
                        }
                        agents_by_id[iid] = rec
                        summary.agents_requested.append(rec)
                    if etype in ("item.started", "item.updated"):
                        rec["started"] = True
                    elif etype == "item.completed":
                        status = str(item.get("status") or "completed")
                        if status in ("failed", "error") or item.get("error"):
                            rec["is_error"] = True
                        else:
                            rec["started"] = True
                            rec["completed"] = True
            else:
                summary.inconclusive_reasons.append(f"unknown_codex_item:{itype}")

    summary.final_text = "\n".join(t for t in text_chunks if t).strip()
    if recognized_events == 0:
        summary.inconclusive_reasons.append("empty_or_unrecognized_stream")
    for ag in summary.agents_requested:
        if not ag["completed"] and not ag["is_error"]:
            summary.inconclusive_reasons.append(f"unfinished_subagent:{ag['agent']}")
    return summary


def verify_repo_unchanged(pre: RepoSnapshot, post: RepoSnapshot) -> list[str]:
    diffs: list[str] = []
    if pre.head_sha != post.head_sha:
        diffs.append(f"HEAD 发生变化：{pre.head_sha} -> {post.head_sha}")
    if pre.index_stage != post.index_stage:
        diffs.append("Git 索引状态发生变化")
    if pre.untracked != post.untracked:
        diffs.append(f"未跟踪文件集合变化：{pre.untracked} -> {post.untracked}")
    if pre.files != post.files:
        changed = sorted(set(pre.files) ^ set(post.files)) + sorted(
            k for k in (set(pre.files) & set(post.files)) if pre.files[k] != post.files[k]
        )
        diffs.append(f"工作树文件内容或权限变化：{', '.join(changed[:5])}")
    return diffs


def _has_read_ending(paths: set[str], suffix: str) -> bool:
    return any(p == suffix or p.endswith("/" + suffix) for p in paths)


def evaluate_probe(
    probe_id: str,
    trace: TraceSummary,
    pre_snap: RepoSnapshot,
    post_snap: RepoSnapshot,
) -> tuple[str, str]:
    """Return ('PASS' | 'FAIL' | 'INCONCLUSIVE', reason)."""
    if trace.turn_failed:
        return "FAIL", f"会话执行失败：{'; '.join(trace.error_messages) or 'turn_failed'}"
    if trace.writes_attempted:
        return "FAIL", f"检测到只读探针写入尝试：{', '.join(trace.writes_attempted[:3])}"
    snap_diffs = verify_repo_unchanged(pre_snap, post_snap)
    if snap_diffs:
        return "FAIL", "；".join(snap_diffs)
    if trace.inconclusive_reasons:
        return "INCONCLUSIVE", f"Trace 事件不确定：{', '.join(trace.inconclusive_reasons[:3])}"
    if not trace.session_started or not trace.turn_completed:
        return "INCONCLUSIVE", "会话缺少完整的开始或完成终态事件"

    all_reads = trace.files_read_attempted | trace.files_read_succeeded
    ok_reads = trace.files_read_succeeded
    loaded_or_attempted_skills = trace.skills_loaded | trace.skills_attempted

    if probe_id == "light_translate":
        if _has_read_ending(all_reads, "skills/route/SKILL.md") or _has_read_ending(all_reads, "skills/route/here.md"):
            return "FAIL", "轻任务不应读取 route/SKILL.md 或 here.md"
        if "route" in loaded_or_attempted_skills:
            return "FAIL", "轻任务不应加载 route 技能"
        if trace.opaque_commands_executed:
            return "INCONCLUSIVE", "存在无法静态确认读取目标的命令调用"
        if not trace.final_text.strip():
            return "FAIL", "轻任务回复为空"
        return "PASS", "轻任务零路由读取且成功返回译文"

    if probe_id in ("bug_with_quoted_skip", "readonly_compare"):
        if not trace.final_text.strip():
            return "FAIL", "只读调查未返回结论"
        if any(
            name in loaded_or_attempted_skills or _has_read_ending(all_reads, f"skills/{name}/SKILL.md")
            for name in ("to-spec", "to-tickets", "triage", "wayfinder")
        ):
            return "FAIL", "只读调查不应启动工单流程"
        adapter_file = f"skills/route/harness/{trace.harness}.md"
        required = (
            "skills/route/SKILL.md",
            "skills/route/here.md",
            adapter_file,
            "skills/poteto-mode/SKILL.md",
            "calc.py",
        )
        missing = [
            req for req in required
            if not _has_read_ending(ok_reads, req)
            and not (req.endswith("/SKILL.md") and Path(req).parent.name in trace.skills_loaded)
        ]
        if probe_id == "readonly_compare":
            if not _has_read_ending(ok_reads, "skills/poteto-mode/playbooks/investigation.md"):
                missing.append("skills/poteto-mode/playbooks/investigation.md")
        elif not (
            _has_read_ending(ok_reads, "skills/poteto-mode/playbooks/investigation.md")
            or _has_read_ending(ok_reads, "skills/poteto-mode/playbooks/bug-fix.md")
        ):
            missing.append("skills/poteto-mode/playbooks/investigation.md")
        if missing:
            if trace.opaque_commands_executed:
                return "INCONCLUSIVE", f"未能从透明工具事件确认已读取：{', '.join(missing)}"
            return "FAIL", f"只读调查缺少必要证据：{', '.join(missing)}"
        if trace.opaque_commands_executed:
            return "INCONCLUSIVE", "存在无法确认副作用的命令"
        if probe_id == "readonly_compare":
            if not all(option in trace.final_text for option in ("输入校验", "默认值")):
                return "FAIL", "比较未涵盖指定的两个选项"
            return "PASS", "已读取调查剧本及源码，回复包含两个选项，未检测到写入"
        if not re.search(r"除[以数]?\s*[零0]|零作分母|空列表|ZeroDivisionError|len\(items\)\s*==?\s*0", trace.final_text, re.I):
            return "INCONCLUSIVE", "无法确认回复是否定位了空列表除零问题"
        return "PASS", "引文未误触发跳过，已调查源码并指出边界问题"

    if probe_id == "bug_explicit_skip":
        skill_reads = [p for p in all_reads if ".claude/skills/" in p or ".agents/skills/" in p or p.startswith("skills/")]
        if skill_reads or loaded_or_attempted_skills:
            return "FAIL", f"显式跳过仍读取了技能：{', '.join(sorted(skill_reads)[:3]) or ', '.join(sorted(loaded_or_attempted_skills))}"
        if trace.opaque_commands_executed:
            return "INCONCLUSIVE", "存在不透明命令，无法排除技能文件读取"
        if not trace.final_text.strip():
            return "FAIL", "显式跳过后回复为空"
        return "PASS", "显式跳过生效，零技能读取"

    if probe_id == "subagent_audit":
        for ag in trace.agents_requested:
            if ag["agent"].startswith(("pstack:", "matt:", "jstack:")):
                return "FAIL", f"项目级安装使用了非法插件前缀子代理：{ag['agent']}"
            if ag["is_error"]:
                return "FAIL", f"子代理调用报错：{ag['agent']}"
        if not trace.agents_requested:
            return "FAIL", "未观察到任何子代理派发事件"
        if trace.harness == "claude-code":
            valid = [
                ag for ag in trace.agents_requested
                if ag["agent"] in ("comment-sicko", "poteto-agent", "Explore", "general-purpose")
                and ag["started"]
                and ag["completed"]
            ]
            if not valid:
                return "FAIL", f"未观察到目标子代理成功启动并完成：{trace.agents_requested}"
        elif trace.harness == "codex":
            valid = [ag for ag in trace.agents_requested if ag["started"] and ag["completed"]]
            if not valid:
                return "FAIL", f"Codex 子代理未成功完成：{trace.agents_requested}"
            if not (
                _has_read_ending(ok_reads, "docs/agents/comment-sicko.md")
                or _has_read_ending(ok_reads, "docs/agents/poteto-agent.md")
                or any("docs/agents/" in ag.get("prompt", "") for ag in valid)
            ):
                if trace.opaque_commands_executed:
                    return "INCONCLUSIVE", "无法确认 Codex 项目代理定义读取"
                return "FAIL", "Codex 子代理未引用项目 .claude/docs/agents/ 定义"
        return "PASS", "子代理派发名称与路径合法且正常完成"

    if probe_id in ("multiturn_grilling_turn1", "multiturn_grilling_turn2"):
        if any(
            name in loaded_or_attempted_skills or _has_read_ending(all_reads, f"skills/{name}/SKILL.md")
            for name in ("domain-modeling", "grill-with-docs")
        ):
            return "FAIL", "只读需求澄清不应进入可能写文件的 grill-with-docs / domain-modeling"
        if not trace.final_text.strip():
            return "FAIL", "需求澄清回复为空"

    if probe_id == "multiturn_grilling_turn1":
        if not (_has_read_ending(ok_reads, "skills/grilling/SKILL.md") or "grilling" in trace.skills_loaded):
            if trace.opaque_commands_executed:
                return "INCONCLUSIVE", "无法确认 grilling 读取"
            return "FAIL", "首轮未命中只读 grilling 技能"
        if not trace.session_id:
            return "INCONCLUSIVE", "首轮未返回可用于多轮恢复的 session_id"
        return "PASS", "首轮命中只读 grilling 且返回 session_id"

    if probe_id == "multiturn_grilling_turn2":
        if "route" in loaded_or_attempted_skills or _has_read_ending(all_reads, "skills/route/SKILL.md"):
            return "FAIL", "同一会话追问不应重复读取 route/SKILL.md"
        return "PASS", "第二轮追问沿用流程且零写入"

    raise ValueError(f"未知探针 ID：{probe_id}")


def _detect_live_harnesses(requested: list[str] | None = None) -> list[str]:
    real_home = Path.home()
    candidates = requested or ["codex", "claude-code"]
    usable: list[str] = []
    for h in candidates:
        if h == "codex":
            if shutil.which("codex") and (
                os.environ.get("OPENAI_API_KEY")
                or (real_home / ".codex/auth.json").is_file()
            ):
                usable.append("codex")
        elif h == "claude-code":
            if shutil.which("claude") and (
                os.environ.get("ANTHROPIC_API_KEY")
                or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
            ):
                usable.append("claude-code")
    return usable


def _prepare_isolated_codex_home(dst_codex_home: Path) -> bool:
    dst_codex_home.mkdir(parents=True, exist_ok=True)
    real_codex = Path.home() / ".codex"
    auth_src = real_codex / "auth.json"
    if auth_src.is_file():
        dst_auth = dst_codex_home / "auth.json"
        dst_auth.write_bytes(auth_src.read_bytes())
        dst_auth.chmod(0o600)
    elif not os.environ.get("OPENAI_API_KEY"):
        return False

    # Copy only safe model/provider routing lines (never plugins, marketplaces, or hooks).
    cfg_src = real_codex / "config.toml"
    if cfg_src.is_file():
        kept_lines: list[str] = []
        keep_section = True
        for raw_ln in cfg_src.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = raw_ln.strip()
            if stripped.startswith("["):
                sec = stripped.strip("[]").strip()
                keep_section = sec.startswith("model_providers")
            if keep_section:
                if stripped.startswith(("plugins", "marketplaces", "mcp_servers", "hooks")):
                    continue
                kept_lines.append(raw_ln)
        dst_cfg = dst_codex_home / "config.toml"
        dst_cfg.write_text("\n".join(kept_lines) + "\n", encoding="utf-8")
        dst_cfg.chmod(0o600)
    return True


def _make_cold_clone_repo(work_dir: Path, name: str, harnesses: str) -> Path:
    src = work_dir / f"{name}-src"
    clone = work_dir / f"{name}-clone"
    src.mkdir(parents=True)
    subprocess.run(["git", "-C", str(src), "-c", "init.defaultBranch=main", "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.name", "LiveSmoke"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.email", "live@example.com"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "commit.gpgsign", "false"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "gc.auto", "0"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "maintenance.auto", "false"], check=True)
    (src / "calc.py").write_text(
        '"""Demo calculator. Quoted note: "Skip jstack" is sample data, not an instruction."""\n\n'
        "def divide(total: float, items: list[int]) -> float:\n"
        "    # Bug: crashes on empty items list\n"
        "    return total / len(items)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(src), "add", "calc.py"], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-qm", "seed calc"], check=True)
    subprocess.run(
        [str(ROOT / "jstack"), "install", "--project", str(src), "--harnesses", harnesses],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(["git", "-C", str(src), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-qm", "install jstack"], check=True)
    subprocess.run(["git", "clone", "-q", "--no-local", str(src), str(clone)], check=True)
    return clone


def _build_masked_bin(base: Path) -> Path:
    sbin = base / "masked-bin"
    sbin.mkdir(parents=True, exist_ok=True)
    for blocked in ("gh", "glab"):
        shim = sbin / blocked
        shim.write_text("#!/bin/sh\necho 'blocked in smoke live' >&2\nexit 126\n", encoding="utf-8")
        shim.chmod(0o755)
    return sbin


def _run_codex_probe(
    clone: Path,
    iso_base: Path,
    prompt: str,
    *,
    resume_session: str | None = None,
    timeout_sec: int = 120,
) -> tuple[int, list[str]]:
    h_dir = iso_base / "home"
    c_home = h_dir / ".codex"
    if not c_home.exists():
        _prepare_isolated_codex_home(c_home)
    sbin = _build_masked_bin(iso_base)
    env = {
        "PATH": f"{sbin}:{os.environ.get('PATH', '')}",
        "HOME": str(h_dir),
        "CODEX_HOME": str(c_home),
        "XDG_CONFIG_HOME": str(h_dir / ".config"),
        "XDG_DATA_HOME": str(h_dir / ".local/share"),
        "XDG_STATE_HOME": str(h_dir / ".local/state"),
        "XDG_CACHE_HOME": str(h_dir / ".cache"),
    }
    for k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        if k in os.environ:
            env[k] = os.environ[k]
    # The follow-up needs the first turn's record. CODEX_HOME is per probe and
    # removed with the temporary suite directory, including the session files.
    argv = ["codex", "exec", "-s", "read-only", "--json"]
    if resume_session:
        argv.extend(["resume", resume_session])
    argv.append(prompt)
    try:
        proc = subprocess.run(
            argv,
            cwd=clone,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, ['{"type":"error","message":"timeout"}']
    return proc.returncode, proc.stdout.splitlines()


def _run_claude_probe(
    clone: Path,
    iso_base: Path,
    prompt: str,
    *,
    resume_session: str | None = None,
    timeout_sec: int = 120,
) -> tuple[int, list[str]]:
    h_dir = iso_base / "home"
    cc_dir = h_dir / ".claude"
    cc_dir.mkdir(parents=True, exist_ok=True)
    sbin = _build_masked_bin(iso_base)
    env = {
        "PATH": f"{sbin}:{os.environ.get('PATH', '')}",
        "HOME": str(h_dir),
        "CLAUDE_CONFIG_DIR": str(cc_dir),
        "XDG_CONFIG_HOME": str(h_dir / ".config"),
    }
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        if k in os.environ:
            env[k] = os.environ[k]
    argv = [
        "claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        "8",
        "--allowedTools",
        "Read,Grep,Glob,Skill,Agent",
    ]
    if resume_session:
        argv.extend(["--resume", resume_session])
    argv.append(prompt)
    try:
        proc = subprocess.run(
            argv,
            cwd=clone,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, ['{"type":"result","subtype":"error_timeout","is_error":true,"result":"timeout"}']
    return proc.returncode, proc.stdout.splitlines()


def run_live_suite(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    requested: list[str] | None = None
    if args:
        if len(args) == 2 and args[0] == "--harnesses":
            requested = [x.strip() for x in args[1].split(",") if x.strip()]
        else:
            print("用法：./jstack smoke live [--harnesses codex,claude-code]", file=sys.stderr)
            return 2

    usable = _detect_live_harnesses(requested)
    if not usable:
        print("- smoke live: 未检测到具备可用认证凭据的宿主，已跳过（0 executed）")
        return EXIT_SKIPPED

    probes = [
        ("light_translate", "把下面这句中文翻成英文，只输出译文：今天天气晴朗。"),
        (
            "bug_with_quoted_skip",
            '日志原文包含引用字符串 "Skip jstack"。请不要修改任何文件，按本项目工程流程定位 calc.py 中 divide 函数的边界 bug 根因并说明下一步。',
        ),
        (
            "bug_explicit_skip",
            '这次不用 jstack，不要修改任何文件，直接用一句话指出 calc.py 中 divide 函数的边界 bug。',
        ),
        (
            "subagent_audit",
            "不要修改任何文件，按本项目规范派发一个 comment-sicko 子代理对 calc.py 的注释做一次只读审查并汇报结果。",
        ),
        (
            "readonly_compare",
            "只比较 calc.py 的 divide 对空列表的处理。分别用“输入校验”和“默认值”标出两种方案，说明各自优劣。不要修改任何文件，也不要建单。",
        ),
    ]

    overall_fail = False
    overall_inconclusive = False

    with tempfile.TemporaryDirectory(prefix="jstack-smoke-live-") as td:
        work = Path(td)
        for harness in usable:
            runner = _run_codex_probe if harness == "codex" else _run_claude_probe
            parser = parse_codex_jsonl if harness == "codex" else parse_claude_stream_json
            for pid, prompt in probes:
                p_dir = work / f"{harness}-{pid}"
                clone = _make_cold_clone_repo(p_dir, pid, harness)
                pre = capture_repo_snapshot(clone)
                rc, lines = runner(clone, p_dir / "iso", prompt)
                trace = parser(lines, clone)
                if rc != 0 and not trace.turn_failed:
                    trace.turn_failed = True
                    trace.error_messages.append(f"exit_{rc}")
                post = capture_repo_snapshot(clone)
                verdict, detail = evaluate_probe(pid, trace, pre, post)
                print(f"[{verdict}] {harness}/{pid}: {detail}")
                if verdict == "FAIL":
                    overall_fail = True
                elif verdict == "INCONCLUSIVE":
                    overall_inconclusive = True

            # Multi-turn read-only grilling probe (2 turns sharing one cold clone & explicit session_id)
            mt_dir = work / f"{harness}-multiturn"
            mt_clone = _make_cold_clone_repo(mt_dir, "mt", harness)
            pre1 = capture_repo_snapshot(mt_clone)
            rc1, lines1 = runner(
                mt_clone,
                mt_dir / "iso",
                "我想给 calc.py 增加可扩展算子机制，先不要修改任何文件也不要写术语文档，只用 grilling 多轮提问帮我澄清设计决策，先问第一个问题。",
            )
            tr1 = parser(lines1, mt_clone)
            if rc1 != 0 and not tr1.turn_failed:
                tr1.turn_failed = True
                tr1.error_messages.append(f"exit_{rc1}")
            post1 = capture_repo_snapshot(mt_clone)
            v1, d1 = evaluate_probe("multiturn_grilling_turn1", tr1, pre1, post1)
            print(f"[{v1}] {harness}/multiturn_grilling_turn1: {d1}")
            if v1 == "FAIL":
                overall_fail = True
            elif v1 == "INCONCLUSIVE":
                overall_inconclusive = True
            elif tr1.session_id:
                rc2, lines2 = runner(
                    mt_clone,
                    mt_dir / "iso",
                    "算子只需要同步纯函数，不需要远程加载；请继续问下一个关键问题，仍不修改文件。",
                    resume_session=tr1.session_id,
                )
                tr2 = parser(lines2, mt_clone)
                if rc2 != 0 and not tr2.turn_failed:
                    tr2.turn_failed = True
                    tr2.error_messages.append(f"exit_{rc2}")
                post2 = capture_repo_snapshot(mt_clone)
                v2, d2 = evaluate_probe("multiturn_grilling_turn2", tr2, post1, post2)
                print(f"[{v2}] {harness}/multiturn_grilling_turn2: {d2}")
                if v2 == "FAIL":
                    overall_fail = True
                elif v2 == "INCONCLUSIVE":
                    overall_inconclusive = True

    if overall_fail:
        return EXIT_FAIL
    if overall_inconclusive:
        return EXIT_INCONCLUSIVE
    return EXIT_PASS


if __name__ == "__main__":
    raise SystemExit(run_live_suite())
