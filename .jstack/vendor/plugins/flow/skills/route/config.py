#!/usr/bin/env python3
"""Single-source loader and validator for repo and user .jstack/config.json."""
from __future__ import annotations
import json, math, os, sys
from pathlib import Path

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
def verify_settings(repo: Path) -> tuple[str, float] | None:
    v = (load_json_object(repo / ".jstack/config.json", "仓库级配置") or {}).get("verify")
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

def validate_repo_config(repo: Path) -> list[str]:
    try: data = load_json_object(repo / ".jstack/config.json", "仓库级配置")
    except ValueError as exc: return [str(exc)]
    if data is None: return []
    errs = list(dict.fromkeys(msg for k, msg in FORBIDDEN.items() if k in data))
    for fn in (lambda: verify_settings(repo), lambda: _gbrain(repo / ".jstack/config.json", "仓库级配置")):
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
                if "execute" not in stage_table.parse_stage_table(target.read_text(encoding="utf-8")): errs.append("阶段表缺少 execute 阶段")
        except Exception as exc: errs.append(str(exc))
    return errs

def validate_user_config(path: Path | None = None) -> list[str]:
    try: _gbrain(path or user_config_path(), "用户级配置"); return []
    except ValueError as exc: return [str(exc)]

if __name__ == "__main__":
    errs = validate_repo_config(Path(sys.argv[2])) if sys.argv[1] == "validate-repo" else validate_user_config(Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    if errs: print("\n".join(errs))
    raise SystemExit(1 if errs else 0)
