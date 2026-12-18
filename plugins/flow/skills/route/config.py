#!/usr/bin/env python3
"""Single-source loader and validator for repo and user .jstack/config.json."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import re
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
import json, math, os, sys
from pathlib import Path

SESSION_ENV_ORDER = ("JSTACK_SESSION_ID", "PI_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CURSOR_CONVERSATION_ID", "CODEX_SESSION_ID")
FORBIDDEN = {"models": "仓库级不能有 models：模型只在用户级配置", "providers": "仓库级不能有 providers：模型只在用户级配置", "api_key": "仓库级不能有 api_key", "install": "仓库级不能有 install 或 scope", "scope": "仓库级不能有 install 或 scope"}
def find_repo_root(start: Path | str | None = None) -> Path | None:
    cur = Path(str(start) if start is not None else os.environ.get("JSTACK_REPO", "").strip() or ".")
    if not cur.exists(): return None
    cur = cur.resolve()
    while not ((cur / ".jstack/config.json").is_file() or (cur / ".git").exists()):
        if cur.parent == cur: return None
        cur = cur.parent
    return cur
def user_config_path() -> Path:
    return Path(os.environ.get("JSTACK_USER_CONFIG", "").strip() or Path.home() / ".jstack/config.json")
def load_json_object(path: Path, label: str = "配置") -> dict[str, object] | None:
    if not path.is_file(): return None
    try: data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc: raise ValueError(f"{label} {path} 不是合法的 JSON 对象（{exc}）") from exc
    if not isinstance(data, dict): raise ValueError(f"{label} {path} 不是合法的 JSON 对象")
    return data
def _inside(repo: Path, raw: str, field: str) -> Path:
    root = repo.resolve(strict=True)
    target = (Path(raw) if Path(raw).is_absolute() else root / raw).resolve(strict=False)
    try: target.relative_to(root)
    except ValueError: raise ValueError(f"{field} 不能越出仓库根目录：{raw}") from None
    return target
def verify_command_id(settings: tuple[str, float] | None) -> str | None:
    return hashlib.sha256(settings[0].encode()).hexdigest() if settings else None
def verify_settings(repo: Path) -> tuple[str, float] | None:
    return parse_verify_settings(load_json_object(repo / ".jstack/config.json", "仓库级配置") or {})
def parse_verify_settings(data: object) -> tuple[str, float] | None:
    if not isinstance(data, dict): raise ValueError("仓库级配置不是 JSON 对象")
    v = data.get("verify")
    if v is None: return None
    if not isinstance(v, dict): raise ValueError("verify 必须是对象")
    cmd = v.get("command")
    if cmd is None or cmd == "": return None
    if not isinstance(cmd, str) or not cmd.strip(): raise ValueError("verify.command 必须是字符串" if not isinstance(cmd, str) else "verify.command 必须是非空命令")
    t = 600 if v.get("timeout_s") is None else v.get("timeout_s")
    if type(t) not in (int, float) or not math.isfinite(t) or t <= 0: raise ValueError("verify.timeout_s 必须是正数")
    return cmd, float(t)
def tracker_settings(repo: Path) -> dict[str, object]:
    tr = (load_json_object(repo / ".jstack/config.json", "仓库级配置") or {}).get("tracker")
    if tr is not None and not isinstance(tr, dict): raise ValueError("tracker 配置必须是 JSON 对象")
    return tr or {}
def _gbrain(path: Path, label: str) -> bool | None:
    mem = (load_json_object(path, label) or {}).get("memory")
    if mem is None: return None
    if not isinstance(mem, dict): raise ValueError(f"{label} {path} 的 memory 必须是对象")
    gb = mem.get("gbrain")
    if gb is not None and not isinstance(gb, bool): raise ValueError(f"{label} {path} 的 memory.gbrain 必须是布尔值")
    return gb
def resolve_memory_gbrain(repo: Path | None = None, user_cfg: Path | None = None) -> tuple[bool, str]:
    u, r = _gbrain(user_cfg or user_config_path(), "用户级配置"), (_gbrain(repo / ".jstack/config.json", "仓库级配置") if repo is not None else None)
    return (r, "repo") if r is not None else ((u, "user") if u is not None else (False, "default"))
def adr_settings(repo: Path) -> tuple[str, int]:
    try: dd = (load_json_object(repo / ".jstack/config.json", "仓库级配置") or {}).get("domain_docs")
    except ValueError: dd = None
    dd = dd if isinstance(dd, dict) else {}
    adr = dd.get("adr") if isinstance(dd.get("adr"), str) and dd["adr"] else "docs/adr"
    raw = os.environ.get("JSTACK_ADR_MAX") or dd.get("adr_max") or 50
    return adr, raw if type(raw) is int and raw > 0 else (int(raw) if isinstance(raw, str) and raw.isdigit() and int(raw) > 0 else 50)
CAP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
ENV_REF_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
SECRET_RE = re.compile(r"(?:api[_-]?key|token|secret|password|authorization)", re.IGNORECASE)
FORBIDDEN_SETTING_KEYS = {"permissions", "hooks", "packages", "models", "providers", "env", "apiKey", "api_key", "token", "secret", "password", "sandbox", "sandbox_mode", "approval_policy", "mcpServers"}
CAP_HARNESSES = ("claude-code", "pi", "omp", "cursor", "codex", "opencode")
def capabilities_settings(repo: Path) -> dict[str, list[dict[str, object]]]:
    raw = (load_json_object(repo / ".jstack/config.json", "仓库级配置") or {}).get("capabilities")
    out: dict[str, list[dict[str, object]]] = {k: [] for k in ("skills", "agents", "mcp", "settings")}
    if raw is None: return out
    if not isinstance(raw, dict): raise ValueError("capabilities 必须是 JSON 对象")
    if unk := set(raw) - set(out): raise ValueError(f"capabilities 包含未知分组：{', '.join(sorted(unk))}")
    for kind in out:
        items = raw.get(kind, [])
        if not isinstance(items, list): raise ValueError(f"capabilities.{kind} 必须是数组")
        seen: set[str] = set()
        for it in items:
            if not isinstance(it, dict): raise ValueError(f"capabilities.{kind} 每项必须是对象")
            cid = it.get("id")
            if not isinstance(cid, str) or not CAP_ID_RE.fullmatch(cid): raise ValueError(f"capabilities.{kind} id 不合法：{cid!r}")
            if cid in seen: raise ValueError(f"capabilities.{kind} id 重复：{cid}")
            seen.add(cid)
            en = it.get("enabled", kind != "mcp")
            if type(en) is not bool: raise ValueError(f"capabilities.{kind}.{cid}.enabled 必须是布尔值")
            hs = it.get("harnesses")
            if hs is not None:
                if not isinstance(hs, list) or not hs or any(not isinstance(h, str) or h not in CAP_HARNESSES for h in hs): raise ValueError(f"capabilities.{kind}.{cid}.harnesses 无效")
            if kind in ("skills", "agents"):
                src = it.get("source")
                if not isinstance(src, str) or not src: raise ValueError(f"capabilities.{kind}.{cid} 缺少 source")
                tgt = _inside(repo, src, f"capabilities.{kind}.{cid}.source")
                if (repo / src).is_symlink() or (tgt.is_symlink()): raise ValueError(f"capabilities.{kind}.{cid}.source 不能是符号链接")
                if kind == "skills" and not (tgt / "SKILL.md").is_file(): raise ValueError(f"capabilities.skills.{cid} 缺少 SKILL.md：{src}")
                if kind == "agents" and (not tgt.is_file() or "description:" not in tgt.read_text(encoding="utf-8", errors="replace")): raise ValueError(f"capabilities.agents.{cid} 必须是含 description frontmatter 的文件：{src}")
                out[kind].append({"id": cid, "source": tgt.relative_to(repo.resolve()).as_posix(), "enabled": en, **({"harnesses": list(hs)} if hs else {})})
            elif kind == "mcp":
                if "env" in it or any(k for k in it if SECRET_RE.search(k)): raise ValueError(f"capabilities.mcp.{cid} 禁止明文 env 或密钥字段，请使用 env_refs")
                tr, cmd, args = it.get("transport", "stdio"), it.get("command"), it.get("args", [])
                if tr != "stdio": raise ValueError(f"capabilities.mcp.{cid} 仅支持 stdio transport")
                if not isinstance(cmd, str) or not cmd.strip() or SECRET_RE.search(cmd): raise ValueError(f"capabilities.mcp.{cid}.command 无效或疑似含密钥")
                if not isinstance(args, list) or any(not isinstance(a, str) or SECRET_RE.search(a) or "://" in a and "@" in a for a in args): raise ValueError(f"capabilities.mcp.{cid}.args 无效或疑似含凭据")
                er = it.get("env_refs", [])
                if not isinstance(er, list) or any(not isinstance(v, str) or not ENV_REF_RE.fullmatch(v) for v in er): raise ValueError(f"capabilities.mcp.{cid}.env_refs 必须是环境变量名数组")
                out[kind].append({"id": cid, "enabled": en, "transport": "stdio", "command": cmd.strip(), "args": list(args), "env_refs": list(er), **({"harnesses": list(hs)} if hs else {})})
            else:
                h, k, v = it.get("harness"), it.get("key"), it.get("value")
                if not isinstance(h, str) or h not in CAP_HARNESSES: raise ValueError(f"capabilities.settings.{cid}.harness 无效")
                if not isinstance(k, str) or not k or k in FORBIDDEN_SETTING_KEYS or k.lower().startswith("sandbox") or SECRET_RE.search(k): raise ValueError(f"capabilities.settings.{cid}.key 不受管或含敏感边界键：{k!r}")
                if isinstance(v, dict) or (isinstance(v, list) and any(isinstance(x, (dict, list)) for x in v)) or (not isinstance(v, (str, int, float, bool, list))): raise ValueError(f"capabilities.settings.{cid}.value 必须是非敏感标量或简单数组")
                if isinstance(v, str) and SECRET_RE.search(v): raise ValueError(f"capabilities.settings.{cid}.value 疑似含密钥")
                out[kind].append({"id": cid, "harness": h, "key": k, "value": v, "enabled": en})
    return out
def validate_repo_config(repo: Path) -> list[str]:
    try: data = load_json_object(repo / ".jstack/config.json", "仓库级配置")
    except ValueError as exc: return [str(exc)]
    if data is None: return []
    errs = list(dict.fromkeys(msg for k, msg in FORBIDDEN.items() if k in data))
    for fn in (lambda: verify_settings(repo), lambda: _gbrain(repo / ".jstack/config.json", "仓库级配置"), lambda: capabilities_settings(repo)):
        try: fn()
        except ValueError as exc: errs.append(str(exc))
    tr, dd, sf = data.get("tracker"), data.get("domain_docs"), data.get("stages_file")
    if tr is not None and (not isinstance(tr, dict) or (tr.get("type") is not None and tr.get("type") not in ("github", "local"))): errs.append("tracker.type 只能是 github 或 local")
    if dd is not None and not isinstance(dd, dict): errs.append("domain_docs 必须是对象")
    elif isinstance(dd, dict):
        if dd.get("adr") is not None and (not isinstance(dd["adr"], str) or not dd["adr"]): errs.append("domain_docs.adr 必须是非空字符串")
        elif isinstance(dd.get("adr"), str):
            try: _inside(repo, dd["adr"], "domain_docs.adr")
            except ValueError as exc: errs.append(str(exc))
        if dd.get("adr_max") is not None and (type(dd["adr_max"]) is not int or dd["adr_max"] <= 0): errs.append("domain_docs.adr_max 必须是正整数")
    if sf is not None and not isinstance(sf, str): errs.append("stages_file 必须是字符串")
    elif isinstance(sf, str) and sf:
        try:
            target = _inside(repo, sf, "stages_file")
            if not target.is_file(): errs.append(f"stages_file 指向的文件不存在：{target}")
            else:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                import stage_table  # noqa: PLC0415
                if "execute" not in stage_table.parse_stage_table(target.read_text(encoding="utf-8"), require_tool_profile=False): errs.append("阶段表缺少 execute 阶段")
        except Exception as exc: errs.append(str(exc))
    return errs
def validate_user_config(path: Path | None = None) -> list[str]:
    try: _gbrain(path or user_config_path(), "用户级配置"); return []
    except ValueError as exc: return [str(exc)]

_SAFE_ID_RE = re.compile(r"[A-Za-z0-9._-]+")
def git_bytes(directory: Path | str, *args: str, check: bool = False) -> tuple[int, bytes]:
    try:
        res = subprocess.run(["git", "--no-optional-locks", "-C", str(directory), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)
        return res.returncode, res.stdout
    except OSError:
        if check: raise
        return 1, b""
def git(directory: Path | str, *args: str, check: bool = False) -> tuple[int, str]:
    rc, out = git_bytes(directory, *args, check=check)
    return rc, out.decode("utf-8", errors="replace").strip() if rc == 0 else ""
def worktree_root(directory: Path | str) -> Path | None:
    rc, out = git(directory, "rev-parse", "--show-toplevel")
    return Path(out).resolve() if rc == 0 and out else None
def remote_id(directory: Path | str) -> str | None:
    rc, value = git(directory, "config", "--get", "remote.origin.url")
    if rc != 0 or not value: return None
    if "://" in value:
        try: p = urlsplit(value); host, path = p.hostname, p.path.strip("/")
        except ValueError: return None
    else:
        m = re.fullmatch(r"(?:[^@/]+@)?([A-Za-z\d.-]+):([^?#]+)", value)
        host, path = (m.group(1), m.group(2).strip("/")) if m else (None, "")
    return f"{host.lower()}/{path.removesuffix('.git')}" if host and re.fullmatch(r"[A-Za-z\d_.-]+(?:/[A-Za-z\d_.-]+)+", path) else None
def same_repository(value: object, directory: Path | str) -> bool:
    if not isinstance(value, str) or not value or value == "-": return False
    cand, root = Path(value).expanduser(), worktree_root(directory)
    if cand.is_absolute() and root is not None and cand.resolve() == root: return True
    cur = remote_id(directory)
    return bool(cur and cur.casefold() == value.casefold())
def state_directory() -> Path:
    if ov := os.environ.get("JSTACK_STATE_DIR", "").strip(): return Path(ov)
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    return (Path(xdg) if xdg else (Path.home() / ".local/state")) / "jstack/sessions"
def safe_id(value: str) -> bool: return bool(value and value not in (".", "..") and _SAFE_ID_RE.fullmatch(value))
def atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False) as fh:
        tmp = Path(fh.name)
        try:
            if mode is not None: os.fchmod(fh.fileno(), mode)
            fh.write(text); fh.flush(); os.fsync(fh.fileno())
        except BaseException: tmp.unlink(missing_ok=True); raise
    try: os.replace(tmp, path)
    finally: tmp.unlink(missing_ok=True)
@contextlib.contextmanager
def locked(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)) as fh:
        fcntl.flock(fh, fcntl.LOCK_EX); yield
def load_state(path: Path) -> dict[str, object] | None:
    if not path.is_file(): return None
    try: data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return None
    return data if isinstance(data, dict) else None
RESUME_INCOMPLETE = "续跑尚未完成，请使用原会话、目标会话和参数重试原续跑命令"
def resume_incomplete(path: Path, data: dict[str, object]) -> bool:
    return data.get("session") not in (None, "", path.name) or "resume_pending" in data
def build_run_record(data: dict[str, object], sid: str, status: str = "unfinished", ended: str = "", report_text: str | None = None) -> dict[str, object]:
    repo = str(data.get("repo") or "-")
    tickets = [str(t) for t in (data.get("tickets") or [])] if isinstance(data.get("tickets"), list) else []
    ticket = str(data.get("ticket") or (tickets[-1] if tickets else "-"))
    if ticket != "-" and ticket not in tickets: tickets.append(ticket)
    ep = data.get("started_epoch")
    duration = int(time.time()) - int(ep) if isinstance(ep, (int, float)) or (isinstance(ep, str) and ep.isdigit()) else None
    rc, head = git(repo, "rev-parse", "HEAD") if repo != "-" and Path(repo).is_dir() else (1, "")
    raw_asks = data.get("asks", 0)
    asks = int(raw_asks) if isinstance(raw_asks, (int, float)) or (isinstance(raw_asks, str) and raw_asks.isdigit()) else 0
    # Last handoff per ticket wins; the active attempt supersedes a previous visit.
    slices = {s["report_ticket"]: s for s in data.get("prior") or [] if isinstance(s, dict) and s.get("report_ticket")}
    slices[ticket] = data
    results = {}
    for ref, part in slices.items():
        land = part.get("land") or {}
        results[ref] = {
            "worktree": part.get("worktree") or repo,
            "explicit": bool(part is not data or data.get("ticket_explicit")),
            "evidence": [f"{e['stage']} {e['text']}" for e in part.get("evidence") or [] if isinstance(e, dict)],
            "prs": list(land.get("prs") or []),
        }
    ev = [line for part in results.values() for line in part["evidence"]]
    prs = list(dict.fromkeys(p for part in results.values() for p in part["prs"]))
    raw_path = data.get("path")
    prem = os.environ.get("JSTACK_PREMIUM_TOKENS", "")
    return {
        "run_id": str(data.get("run_id") or "-"), "status": status, "started_at": str(data.get("started_at") or "-"),
        "ended_at": ended, "duration_s": duration, "repo": repo, "ticket": ticket, "ticket_explicit": bool(data.get("ticket_explicit")),
        "current_ticket": ticket, "tickets": tickets, "session": sid, "worktree": str(data.get("worktree") or repo),
        "size": str(data.get("size") or "-"), "path": ",".join(str(x) for x in raw_path) if isinstance(raw_path, list) else str(raw_path or ""),
        "stage": str(data.get("stage") or ""), "asks": asks, "needs_human": bool(data.get("ask")),
        "evidence": ev, "ticket_results": results, "defaults": [str(d) for d in (data.get("defaults") or [])] if isinstance(data.get("defaults"), list) else [],
        "prs": prs, "report": report_text if status == "completed" else None, "base": str(data.get("base") or "-"),
        "head": (head if rc == 0 else "") or "-", "premium_tokens": int(prem) if prem.isdigit() else None,
    }
def stages_path_for(repo: Path | None, default_stages: Path) -> Path:
    if repo is None or not (cfg := repo / ".jstack/config.json").is_file(): return default_stages
    try: data = load_json_object(cfg, "仓库级配置")
    except ValueError: return default_stages
    raw = data.get("stages_file") if isinstance(data, dict) else None
    if isinstance(raw, str) and raw.strip():
        c = Path(raw.strip()); return c if c.is_absolute() else (repo / c)
    return default_stages
def config_summary_items(repo: Path | None, user_cfg: Path | None = None) -> list[str]:
    items: list[str] = []
    if repo is not None and (cfg := repo / ".jstack/config.json").is_file():
        try: data = load_json_object(cfg, "仓库级配置")
        except ValueError: data = None
        if isinstance(data, dict):
            if isinstance(data.get("stages_file"), str) and data["stages_file"]: items.append(f"阶段表={data['stages_file']}")
            if isinstance(data.get("tracker"), dict) and isinstance(data["tracker"].get("type"), str) and data["tracker"]["type"]: items.append(f"tracker={data['tracker']['type']}")
            if isinstance(data.get("verify"), dict) and isinstance(data["verify"].get("command"), str) and data["verify"]["command"]: items.append(f"验证命令={data['verify']['command']}")
    try:
        if resolve_memory_gbrain(repo, user_cfg or user_config_path())[0]: items.append("gbrain=true")
    except ValueError: pass
    return items
def config_warning(repo: Path | None, user_cfg: Path | None = None) -> str:
    if repo is not None and (cfg := repo / ".jstack/config.json").is_file():
        try:
            if not isinstance(json.loads(cfg.read_text(encoding="utf-8")), dict): return f"仓库配置 {cfg} 不是合法的 JSON 对象，追加项未生效"
        except (OSError, ValueError): return f"仓库配置 {cfg} 不是合法的 JSON 对象，追加项未生效"
    try: resolve_memory_gbrain(repo, user_cfg or user_config_path())
    except ValueError as exc: return str(exc).splitlines()[0]
    return ""
if __name__ == "__main__":
    errs = validate_repo_config(Path(sys.argv[2])) if sys.argv[1] == "validate-repo" else validate_user_config(Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    if errs: print("\n".join(errs))
    raise SystemExit(1 if errs else 0)
