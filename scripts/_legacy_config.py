#!/usr/bin/env python3
"""Single-source loader and validator for repo and user .jstack/config.json."""
from __future__ import annotations

import contextlib, fcntl, hashlib, json, math, os, re, subprocess, sys, tempfile
from pathlib import Path

FORBIDDEN = {
    "models": "仓库级不能有 models：模型只在用户级配置",
    "providers": "仓库级不能有 providers：模型只在用户级配置",
    "api_key": "仓库级不能有 api_key",
    "install": "仓库级不能有 install 或 scope",
    "scope": "仓库级不能有 install 或 scope",
}
CAP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
ENV_REF_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
SECRET_RE = re.compile(r"(?:api[_-]?key|token|secret|password|authorization)", re.IGNORECASE)
FORBIDDEN_SETTING_KEYS = {
    "permissions", "hooks", "packages", "models", "providers", "env", "apiKey", "api_key",
    "token", "secret", "password", "sandbox", "sandbox_mode", "approval_policy", "mcpServers",
}
CAP_HARNESSES = ("claude-code", "pi", "omp", "cursor", "codex", "opencode")
CONVENTIONS_MODES = ("write", "propose", "off")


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
    if not isinstance(cmd, str) or not cmd.strip():
        raise ValueError("verify.command 必须是字符串" if not isinstance(cmd, str) else "verify.command 必须是非空命令")
    t = 600 if v.get("timeout_s") is None else v.get("timeout_s")
    if type(t) not in (int, float) or not math.isfinite(t) or t <= 0:
        raise ValueError("verify.timeout_s 必须是正数")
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
    u = _gbrain(user_cfg or user_config_path(), "用户级配置")
    r = _gbrain(repo / ".jstack/config.json", "仓库级配置") if repo is not None else None
    return (r, "repo") if r is not None else ((u, "user") if u is not None else (False, "default"))


def adr_settings(repo: Path) -> tuple[str, int]:
    try: dd = (load_json_object(repo / ".jstack/config.json", "仓库级配置") or {}).get("domain_docs")
    except ValueError: dd = None
    dd = dd if isinstance(dd, dict) else {}
    adr = dd.get("adr") if isinstance(dd.get("adr"), str) and dd["adr"] else "docs/adr"
    raw = os.environ.get("JSTACK_ADR_MAX") or dd.get("adr_max") or 50
    return adr, raw if type(raw) is int and raw > 0 else (int(raw) if isinstance(raw, str) and raw.isdigit() and int(raw) > 0 else 50)


def domain_docs_settings(repo: Path) -> dict[str, object]:
    try: dd = (load_json_object(repo / ".jstack/config.json", "仓库级配置") or {}).get("domain_docs")
    except ValueError: dd = None
    dd = dd if isinstance(dd, dict) else {}
    s = lambda k, d: dd[k] if isinstance(dd.get(k), str) and dd[k].strip() else d
    adr, adr_max = adr_settings(repo)
    cm = dd.get("conventions_mode")
    return {
        "glossary": s("glossary", "GLOSSARY.md"),
        "conventions": s("conventions", "docs/agents/conventions"),
        "conventions_mode": cm if isinstance(cm, str) and cm in CONVENTIONS_MODES else "write",
        "adr": adr,
        "adr_max": adr_max,
    }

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
                if not isinstance(hs, list) or not hs or any(not isinstance(h, str) or h not in CAP_HARNESSES for h in hs):
                    raise ValueError(f"capabilities.{kind}.{cid}.harnesses 无效")
            if kind in ("skills", "agents"):
                src = it.get("source")
                if not isinstance(src, str) or not src: raise ValueError(f"capabilities.{kind}.{cid} 缺少 source")
                tgt = _inside(repo, src, f"capabilities.{kind}.{cid}.source")
                if (repo / src).is_symlink() or tgt.is_symlink(): raise ValueError(f"capabilities.{kind}.{cid}.source 不能是符号链接")
                if kind == "skills" and not (tgt / "SKILL.md").is_file(): raise ValueError(f"capabilities.skills.{cid} 缺少 SKILL.md：{src}")
                if kind == "agents" and (not tgt.is_file() or "description:" not in tgt.read_text(encoding="utf-8", errors="replace")):
                    raise ValueError(f"capabilities.agents.{cid} 必须是含 description frontmatter 的文件：{src}")
                out[kind].append({"id": cid, "source": tgt.relative_to(repo.resolve()).as_posix(), "enabled": en, **({"harnesses": list(hs)} if hs else {})})
            elif kind == "mcp":
                if "env" in it or any(k for k in it if SECRET_RE.search(k)):
                    raise ValueError(f"capabilities.mcp.{cid} 禁止明文 env 或密钥字段，请使用 env_refs")
                tr, cmd, args = it.get("transport", "stdio"), it.get("command"), it.get("args", [])
                if tr != "stdio": raise ValueError(f"capabilities.mcp.{cid} 仅支持 stdio transport")
                if not isinstance(cmd, str) or not cmd.strip() or SECRET_RE.search(cmd):
                    raise ValueError(f"capabilities.mcp.{cid}.command 无效或疑似含密钥")
                if not isinstance(args, list) or any(not isinstance(a, str) or SECRET_RE.search(a) or "://" in a and "@" in a for a in args):
                    raise ValueError(f"capabilities.mcp.{cid}.args 无效或疑似含凭据")
                er = it.get("env_refs", [])
                if not isinstance(er, list) or any(not isinstance(v, str) or not ENV_REF_RE.fullmatch(v) for v in er):
                    raise ValueError(f"capabilities.mcp.{cid}.env_refs 必须是环境变量名数组")
                out[kind].append({"id": cid, "enabled": en, "transport": "stdio", "command": cmd.strip(), "args": list(args), "env_refs": list(er), **({"harnesses": list(hs)} if hs else {})})
            else:
                h, k, v = it.get("harness"), it.get("key"), it.get("value")
                if not isinstance(h, str) or h not in CAP_HARNESSES: raise ValueError(f"capabilities.settings.{cid}.harness 无效")
                if not isinstance(k, str) or not k or k in FORBIDDEN_SETTING_KEYS or k.lower().startswith("sandbox") or SECRET_RE.search(k):
                    raise ValueError(f"capabilities.settings.{cid}.key 不受管或含敏感边界键：{k!r}")
                if isinstance(v, dict) or (isinstance(v, list) and any(isinstance(x, (dict, list)) for x in v)) or not isinstance(v, (str, int, float, bool, list)):
                    raise ValueError(f"capabilities.settings.{cid}.value 必须是非敏感标量或简单数组")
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
    tr, dd = data.get("tracker"), data.get("domain_docs")
    if tr is not None and (not isinstance(tr, dict) or (tr.get("type") is not None and tr.get("type") not in ("github", "local"))):
        errs.append("tracker.type 只能是 github 或 local")
    if dd is not None and not isinstance(dd, dict):
        errs.append("domain_docs 必须是对象")
    elif isinstance(dd, dict):
        root = repo.resolve(strict=False)
        resolved: dict[str, Path] = {}
        def _check_dd_path(key: str, default: str | None = None) -> None:
            raw = dd.get(key)
            if raw is None:
                if default is not None:
                    resolved[key] = (root / default).resolve(strict=False)
                return
            field = f"domain_docs.{key}"
            if not isinstance(raw, str) or not raw.strip():
                errs.append(f"{field} 必须是非空字符串")
                return
            try: tgt = _inside(repo, raw, field)
            except ValueError as exc:
                errs.append(str(exc)); return
            rel = tgt.relative_to(root)
            if not rel.parts:
                errs.append(f"{field} 不能指向仓库根目录：{raw}"); return
            if rel.parts[0] in (".git", ".jstack"):
                errs.append(f"{field} 不能指向 {rel.parts[0]} 内部：{raw}"); return
            if key == "adr" and tgt.is_file():
                errs.append(f"{field} 必须是目录而非文件：{raw}"); return
            if key == "glossary" and tgt.is_dir():
                errs.append(f"{field} 必须是文件而非目录：{raw}"); return
            if key == "conventions" and tgt.is_file() and (raw.endswith("/") or raw.endswith("/.")):
                errs.append(f"{field} 表示目录，不能指向普通文件：{raw}"); return
            resolved[key] = tgt
        _check_dd_path("adr", "docs/adr")
        _check_dd_path("glossary", "GLOSSARY.md")
        _check_dd_path("conventions")
        if "conventions" in resolved:
            conv = resolved["conventions"]
            for other in ("adr", "glossary"):
                tgt = resolved.get(other)
                if tgt is not None and (conv == tgt or conv in tgt.parents):
                    errs.append(f"domain_docs.conventions 不能包含或等于 domain_docs.{other}：{dd['conventions']}")
        if dd.get("adr_max") is not None and (type(dd["adr_max"]) is not int or dd["adr_max"] <= 0):
            errs.append("domain_docs.adr_max 必须是正整数")
        cm = dd.get("conventions_mode")
        if cm is not None and (not isinstance(cm, str) or cm not in CONVENTIONS_MODES):
            errs.append(f"domain_docs.conventions_mode 只能是 {', '.join(CONVENTIONS_MODES)}")
    return errs


def validate_user_config(path: Path | None = None) -> list[str]:
    try: _gbrain(path or user_config_path(), "用户级配置"); return []
    except ValueError as exc: return [str(exc)]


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


def atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, prefix=".tmp-", delete=False) as fh:
        tmp = Path(fh.name)
        try:
            if mode is not None: os.fchmod(fh.fileno(), mode)
            fh.write(text); fh.flush(); os.fsync(fh.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True); raise
    try: os.replace(tmp, path)
    finally: tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)) as fh:
        fcntl.flock(fh, fcntl.LOCK_EX); yield


if __name__ == "__main__":
    errs = validate_repo_config(Path(sys.argv[2])) if sys.argv[1] == "validate-repo" else validate_user_config(Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    if errs: print("\n".join(errs))
    raise SystemExit(1 if errs else 0)
