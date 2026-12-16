"""Single canonical parser and multi-layout locator for jstack stages.md tables."""
from __future__ import annotations
import argparse, os, re, sys
from pathlib import Path
CORE_COLUMNS, STAGE_COLUMNS = ("Stage", "Output", "Gate", "Providers"), ("Stage", "Output", "Gate", "Providers", "Tool profile")
NAME_RE, PROVIDER_RE, BACKTICK_RE = re.compile(r"^[a-z][a-z0-9-]*$"), re.compile(r"^[a-z][a-z0-9-]*:[A-Za-z0-9._/-]+$"), re.compile(r"`([^`]+)`")
TIER_RE, OPTIONAL_TAILS = re.compile(r"bulk\s*/\s*(bulk|premium|-)"), ((), ("Tier",), ("Managed ticket",), ("Managed ticket", "Tier"))
class StageTableError(ValueError):
    pass
def _valid_header(cells: tuple[str, ...], *, require_tool_profile: bool) -> bool:
    if len(cells) >= len(STAGE_COLUMNS) and cells[: len(STAGE_COLUMNS)] == STAGE_COLUMNS:
        return cells[len(STAGE_COLUMNS) :] in OPTIONAL_TAILS
    return not require_tool_profile and cells == CORE_COLUMNS
def parse_stage_table(text: str, *, require_tool_profile: bool = True, require_tiers: bool = False) -> dict[str, dict[str, object]]:
    in_sec, header, rows = False, None, {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith("## "):
            if header is not None: break
            in_sec = line == "## Stages"
        if not in_sec or not line.startswith("|"):
            if header is not None and line: break
            continue
        cells = tuple(c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", line.removeprefix("|").removesuffix("|")))
        if header is None:
            if not _valid_header(cells, require_tool_profile=require_tool_profile):
                raise StageTableError("Stages 表头必须以这些列开头：" + " | ".join(STAGE_COLUMNS if require_tool_profile else CORE_COLUMNS))
            if require_tiers and "Tier" not in cells: raise StageTableError("Stages 表缺少 Tier 列")
            header = cells; continue
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells): continue
        if len(cells) != len(header): raise StageTableError(f"Stages 表第 {number} 行列数与表头不匹配")
        row = dict(zip(header, cells)); stage = row["Stage"]
        if not NAME_RE.fullmatch(stage): raise StageTableError(f"Stages 表第 {number} 行的阶段名不合法：{stage}")
        if stage in rows: raise StageTableError(f"Stages 表重复定义阶段：{stage}")
        branches = [BACKTICK_RE.findall(part) for part in row["Providers"].split("|") if part.strip()]
        branches = [b for b in branches if b]
        if len(branches) > 1:
            composition, groups = "fallback", branches
        elif len(branches) == 1 and len(branches[0]) > 1:
            if "+" in row["Providers"]:
                composition, groups = "composed", branches
            else:
                composition, groups = "alternatives", [[p] for p in branches[0]]
        else:
            composition, groups = ("single" if branches else "none"), branches
        entry: dict[str, object] = {"output": row["Output"], "gate": row["Gate"], "providers": [p for g in groups for p in g], "provider_groups": groups, "composition": composition}
        if "Tool profile" in row:
            profiles = BACKTICK_RE.findall(row["Tool profile"])
            if len(profiles) != 1 or not NAME_RE.fullmatch(profiles[0]): raise StageTableError(f"阶段 {stage} 的 Tool profile 必须声明一个合法 profile")
            entry["tool_profile"] = profiles[0]
        if "Managed ticket" in row:
            if row["Managed ticket"] not in ("required", "-"): raise StageTableError(f"阶段 {stage} 的 Managed ticket 必须是 required 或 -")
            entry["managed"] = row["Managed ticket"] == "required"
        if "Tier" in row:
            m = TIER_RE.fullmatch(row["Tier"])
            if not m: raise StageTableError(f"阶段 {stage} 的 Tier 必须是 bulk / bulk、bulk / premium 或 bulk / -")
            entry["tier"] = {"work": "bulk", "gate": None if m[1] == "-" else m[1]}
        rows[stage] = entry
    if not rows: raise StageTableError("找不到非空 Stages 表")
    return rows
def stage_tiers(rows: dict[str, dict[str, object]]) -> dict[str, object]:
    return {name: row["tier"] for name, row in rows.items() if "tier" in row}
def unique_providers(rows: dict[str, dict[str, object]]) -> list[str]:
    seen, ordered = set(), []
    for row in rows.values():
        for tok in (row.get("providers") or ()):  # type: ignore[attr-defined]
            if isinstance(tok, str) and PROVIDER_RE.fullmatch(tok) and tok not in seen: seen.add(tok); ordered.append(tok)
    return ordered
def model_roles(path: Path) -> None:
    for stage, tiers in stage_tiers(parse_stage_table(path.read_text(encoding="utf-8"), require_tiers=True)).items():
        role = "flow route" if stage == "size" else f"flow {stage}"
        assert isinstance(tiers, dict)
        print(f"{role}|{tiers['work']}0")
        if tiers["gate"]: print(f"{role} gate|{'bulk0' if tiers['gate'] == 'bulk' else tiers['gate']}")
def _newest(paths) -> list[Path]:
    def _m(p: Path):
        try: return p.stat().st_mtime
        except OSError: return -1.0
    return sorted(paths, key=_m, reverse=True)
def _look_dir(d: Path, name: str) -> Path | None:
    return next((d / rel for rel in (name, f"engineering/{name}", f"productivity/{name}") if (d / rel / "SKILL.md").is_file()), None)
def _look_root(pr: Path, name: str) -> Path | None:
    if not pr.is_dir(): return None
    for rel in (f"skills/{name}", f"skills/engineering/{name}", f"skills/productivity/{name}"):
        if (pr / rel / "SKILL.md").is_file(): return pr / rel
        if hits := _newest(pr.glob(f"*/{rel}/SKILL.md")): return hits[0].parent
    return None
def _parse_provider_meta(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta: dict[str, object] = {"name": "", "description": "", "mode": "inline", "requires": [], "brief": ""}
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for ln in lines[1:]:
            if ln.strip() == "---": break
            if ":" not in ln or ln[0].isspace(): continue
            k, v = (p.strip() for p in ln.split(":", 1))
            v = v.strip("\"'")
            if k in ("name", "description"): meta[k] = v
            elif k == "mode" and v in ("inline", "on-demand"): meta["mode"] = v
            elif k == "requires" and v.startswith("["):
                import json  # noqa: PLC0415
                try:
                    req = json.loads(v)
                    if isinstance(req, list): meta["requires"] = [str(x) for x in req if isinstance(x, str)]
                except ValueError: pass
    if m := re.search(r"<!--\s*jstack:protocol-brief\s*-->\s*(.*?)\s*<!--\s*/jstack:protocol-brief\s*-->", text, re.DOTALL):
        meta["brief"] = " ".join(m.group(1).split())
    elif meta["description"]:
        meta["brief"] = str(meta["description"])
    return meta
def _read_plugin_version(plugin_dir: Path) -> str:
    import json  # noqa: PLC0415
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", "package.json"):
        p = plugin_dir / rel
        if p.is_file():
            try:
                v = json.loads(p.read_text(encoding="utf-8")).get("version")
                if isinstance(v, str) and v: return v
            except (OSError, ValueError): pass
    return "unknown"
def _find_skill_candidates(plugin: str, name: str, rel: str, root: Path, base: Path, harness: str, *, repo_root: Path | None = None, flow_dir: Path | None = None, plugins_root: Path | None = None, upstream_root: Path | None = None) -> tuple[list[tuple[Path, str, str]], str]:
    if plugin == "local":
        r = (repo_root or Path.cwd()).resolve()
        cands: list[tuple[Path, str, str]] = []
        for idx, sub in enumerate((".jstack/providers", ".agents/skills", ".claude/skills")):
            p = r / sub / name / rel
            if p.is_file():
                try: p.resolve().relative_to(r)
                except ValueError: return [], "PROVIDER_ESCAPE"
                cands.append((p, f"repo-local:{sub}", "local"))
        return cands, ""
    home = Path(os.environ.get("HOME") or str(Path.home()))
    pi_agent = Path(os.environ.get("PI_AGENT_DIR") or home / ".pi/agent")
    pi_npm = pi_agent / "npm/node_modules"
    omp_p = Path(os.environ.get("OMP_PLUGINS_DIR") or home / ".omp/plugins")
    claude_p = Path(os.environ.get("CLAUDE_PLUGINS_DIR") or home / ".claude/plugins")
    cursor_p = Path(os.environ.get("CURSOR_PLUGINS_DIR") or home / ".cursor/plugins")
    codex_p = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "plugins"
    roots: list[Path] = []
    if plugin == "flow" and flow_dir is not None: roots.append(flow_dir)
    if plugins_root is not None: roots.append(plugins_root / plugin)
    roots.extend([base / plugin, base / f"jstack-{plugin}", base / f"@jstack/{plugin}", base / f"@jionpz/{plugin}", base / "plugins" / plugin, root])
    if (base.parent / "plugins").is_dir(): roots.append((base.parent / "plugins").resolve() / plugin)
    roots.extend(_newest(base.glob(f"*___{plugin}___*")))
    sdirs = [root / "skills", root / "skills" / plugin]
    if harness == "pi":
        roots += [pi_npm / plugin, pi_npm / f"jstack-{plugin}", pi_npm / f"@jstack/{plugin}", pi_npm / f"@jionpz/{plugin}", pi_npm / "jstack/plugins" / plugin, pi_npm / "jstack" / plugin]
        sdirs += [pi_npm / "jstack/skills", pi_npm / "jstack/skills" / plugin]
        for r in _newest(pi_agent.glob("git/*/*/jstack*")): roots += [r, r / "plugins" / plugin, r / plugin]; sdirs.append(r / "skills")
    elif harness == "omp":
        roots += [omp_p / "cache/plugins" / plugin, omp_p / "cache/marketplaces/jstack/plugins" / plugin, omp_p / "cache/marketplaces/jstack" / plugin]
        roots.extend(_newest(omp_p.glob(f"cache/plugins/*___{plugin}___*")))
    elif harness == "cursor": roots.append(cursor_p / "local" / plugin)
    elif harness == "codex":
        roots += [codex_p / "cache/jstack" / plugin, codex_p / "cache/jstack/plugins" / plugin]
        roots.extend(_newest(codex_p.glob(f"cache/*/{plugin}")))
    else: roots.append(claude_p / "cache/jstack" / plugin)
    if repo_root is not None and harness == "local": roots.append(repo_root / ".jstack/vendor/plugins" / plugin)
    out: list[tuple[Path, str, str]] = []
    seen_real: set[Path] = set()
    for pr in roots:
        if hit := _look_root(pr, name):
            cand = hit / rel
            if cand.is_file() and (rc := cand.resolve()) not in seen_real:
                seen_real.add(rc); out.append((cand, f"{harness}:{plugin}", _read_plugin_version(pr)))
    if not out:
        for sd in sdirs:
            if (h := _look_dir(sd, name)) and (cand := h / rel).is_file() and (rc := cand.resolve()) not in seen_real:
                seen_real.add(rc); out.append((cand, f"{harness}:skills", _read_plugin_version(root)))
    if not out and upstream_root is not None and (up := upstream_root / plugin).is_dir():
        if (h := _look_root(up, name)) and (cand := h / rel).is_file():
            out.append((cand, f"upstream:{plugin}", _read_plugin_version(up)))
    return out, ""
def _find_skill(plugin: str, name: str, root: Path, base: Path, harness: str) -> Path | None:
    cands, _ = _find_skill_candidates(plugin, name, "SKILL.md", root, base, harness)
    return cands[0][0].parent if cands else None
def resolve_provider(token: str, *, repo_root: Path | None = None, flow_dir: Path | None = None, plugins_root: Path | None = None, upstream_root: Path | None = None, base: Path | None = None, harness: str = "local") -> dict[str, object]:
    if not PROVIDER_RE.fullmatch(token):
        return {"id": token, "status": "missing", "reason_code": "PROVIDER_INVALID", "message": f"不合法的 provider ID：{token}", "path": None, "source": "", "version": "", "mode": "inline", "brief": "", "requires": [], "conflicts": []}
    plugin, rest = token.split(":", 1)
    name, rel = (rest.split("/", 1) + ["SKILL.md"])[:2] if "/" in rest else (rest, "SKILL.md")
    rt = (flow_dir or plugins_root or repo_root or Path.cwd()).resolve()
    bs = (base or plugins_root or rt).resolve()
    cands, err_code = _find_skill_candidates(plugin, name, rel, rt, bs, harness, repo_root=repo_root, flow_dir=flow_dir, plugins_root=plugins_root, upstream_root=upstream_root)
    if err_code:
        return {"id": token, "status": "conflict", "reason_code": err_code, "message": f"provider {token} 越出仓库边界", "path": None, "source": "", "version": "", "mode": "inline", "brief": "", "requires": [], "conflicts": []}
    if not cands:
        return {"id": token, "status": "missing", "reason_code": "PROVIDER_MISSING", "message": f"找不到 provider {token}", "path": None, "source": "", "version": "", "mode": "inline", "brief": "", "requires": [], "conflicts": []}
    win_p, win_src, win_ver = cands[0]
    conflicts = [{"path": str(p), "source": s, "version": v} for p, s, v in cands[1:] if p.resolve() != win_p.resolve()]
    meta = _parse_provider_meta(win_p)
    if plugin == "pstack" and name in ("poteto-mode", "interrogate", "swarm"): meta["mode"] = "on-demand"
    return {
        "id": token, "status": "conflict" if (plugin == "local" and conflicts) else "ok",
        "reason_code": "PROVIDER_CONFLICT" if (plugin == "local" and conflicts) else "PROVIDER_OK",
        "message": f"provider {token} 存在同名冲突：{', '.join(c['path'] for c in conflicts)}" if (plugin == "local" and conflicts) else "",
        "path": str(win_p), "source": win_src, "version": win_ver, "mode": meta["mode"], "brief": meta["brief"],
        "requires": meta["requires"], "conflicts": conflicts,
    }
def resolve_stage_providers(stages: dict[str, dict[str, object]], *, repo_root: Path | None = None, flow_dir: Path | None = None, plugins_root: Path | None = None, upstream_root: Path | None = None, tool_policy: dict[str, object] | None = None) -> dict[str, dict[str, object]]:
    profiles = tool_policy.get("profiles", {}) if isinstance(tool_policy, dict) else {}
    out: dict[str, dict[str, object]] = {}
    for stage, row in stages.items():
        prof_name = str(row.get("tool_profile") or "")
        prof = profiles.get(prof_name, {}) if isinstance(profiles, dict) else {}
        caps = set(prof.get("capabilities") or []) | set(prof.get("optional_capabilities") or []) if isinstance(prof, dict) else set()
        groups = row.get("provider_groups") or [[p] for p in (row.get("providers") or ())]  # type: ignore[union-attr]
        comp = str(row.get("composition") or "single")
        resolved_groups: list[list[dict[str, object]]] = []
        active: list[dict[str, object]] = []
        errs: list[str] = []
        for g in groups:  # type: ignore[attr-defined]
            rg = [resolve_provider(tok, repo_root=repo_root, flow_dir=flow_dir, plugins_root=plugins_root, upstream_root=upstream_root) for tok in g]
            for item in rg:
                if item["status"] == "ok" and caps and (miss_c := [c for c in item["requires"] if c not in caps]):  # type: ignore[attr-defined]
                    item["status"], item["reason_code"] = "capability_missing", "PROVIDER_CAPABILITY_MISSING"
                    item["message"] = f"provider {item['id']} 需要 profile {prof_name} 不具备的能力：{', '.join(miss_c)}"
            resolved_groups.append(rg)
        if comp in ("fallback", "alternatives"):
            chosen_idx = next((i for i, rg in enumerate(resolved_groups) if all(x["status"] == "ok" for x in rg)), None)
            if chosen_idx is not None:
                active = resolved_groups[chosen_idx]
                if chosen_idx > 0:
                    errs = [x["message"] for rg in resolved_groups[:chosen_idx] for x in rg if x["status"] != "ok"]
            else:
                errs = [x["message"] for rg in resolved_groups for x in rg if x["status"] != "ok"]
        elif resolved_groups:
            if all(x["status"] == "ok" for x in resolved_groups[0]): active = resolved_groups[0]
            else: errs = [x["message"] for x in resolved_groups[0] if x["status"] != "ok"]
        out[stage] = {
            "status": "ok" if active else "error", "composition": comp, "gate": row["gate"],
            "active": active, "groups": resolved_groups,
            "fallback_used": comp == "fallback" and bool(active) and bool(errs),
            "diagnostics": errs,
        }
    return out
def _guide(token: str, host: str | None, page: int, repo: Path | None, root: Path, base: Path, harness: str) -> int:
    """Show a single installed method. No invocation, network, state or auto-discovery."""
    import config  # noqa: PLC0415
    if page < 1 or (host and host not in config.CAP_HARNESSES):
        raise ValueError("invalid page or harness")
    if token == "local" or token.startswith("local:"):
        if repo is None: raise ValueError("no project root for local skills")
        skills = {"local:" + x["id"]: x for x in config.capabilities_settings(repo)["skills"]
                  if x["enabled"] and ("harnesses" not in x or host in x["harnesses"])}
        if token == "local":
            for key in sorted(skills): print(key)
            return 0
        if token not in skills: raise ValueError("project skill unavailable for this harness")
        directory = repo / skills[token]["source"]
        path = directory / "SKILL.md"
        if path.is_symlink() or not path.resolve().is_relative_to(repo.resolve()):
            raise ValueError("invalid project skill path")
    else:
        if not re.fullmatch(r"(?:spec|pstack):[a-z0-9][a-z0-9-]*", token):
            raise ValueError("expected spec:<skill>, pstack:<skill> or local:<id>")
        plugin, name = token.split(":")
        hits, _ = _find_skill_candidates(plugin, name, "SKILL.md", root, base, harness, repo_root=repo)
        # In some layouts Flow appears before the requested plugin in the search order.
        flow_skills = (root / "skills").resolve()
        path = next((p for p, _, _ in hits if not p.is_symlink() and not p.parent.is_symlink()
                     and not p.resolve().is_relative_to(flow_skills)), None)
        if path is None: raise ValueError(f"missing skill {token}")
    content = path.read_text(encoding="utf-8")
    width = 3200
    offset = (page - 1) * width
    if offset >= len(content): raise ValueError("no such page")
    print(f"{token} ({path}) [{page}/{(len(content)+width-1)//width}]")
    print(content[offset:offset+width])
    if offset + width < len(content): print(f"[continued: add --page {page+1}]")
    return 0


def _layout(script: Path) -> tuple[Path, Path, Path, str]:
    src = script.resolve(); root = src.parents[2]; base = root.parent.parent if root.parent.name == "flow" else root.parent
    rp = root.as_posix()
    harness = "cursor" if "/.cursor/plugins/" in rp else ("omp" if "/.omp/plugins/" in rp else ("pi" if any(x in rp for x in ("/.pi/agent/", "/.pi/npm/", "/.pi/git/")) else ("codex" if "/.codex/plugins/" in rp else "claude")))
    return src, root, base, harness
def stage_method_path(stage: str, script: Path, repo_root: Path | None) -> str:
    """Path of the first resolvable provider for a stage in the effective stage table, or ''."""
    if _HERE not in sys.path: sys.path.insert(0, _HERE)
    import config  # noqa: PLC0415
    try:
        src, root, base, harness = _layout(script)
        stages = Path(env) if (env := os.environ.get("JSTACK_STAGES_FILE", "").strip()) else config.stages_path_for(repo_root, src.parent / "stages.md")
        row = parse_stage_table(stages.read_text(encoding="utf-8"), require_tool_profile=False).get(stage) or {}
        for tok in row.get("providers") or []:
            info = resolve_provider(str(tok), repo_root=repo_root, flow_dir=root, base=base, harness=harness)
            if info["status"] == "ok" and info["path"]: return str(info["path"])
    except (StageTableError, OSError, ValueError, IndexError): pass
    return ""
def _cmd_locate(script: Path, *, as_json: bool = False, guide=None, host=None, page=None) -> int:
    if _HERE not in sys.path: sys.path.insert(0, _HERE)
    import config, json  # noqa: PLC0415
    src, root, base, harness = _layout(script)
    repo_root = config.find_repo_root()
    if guide is not None:
        try:
            if as_json: raise ValueError("--guide cannot be combined with --json")
            return _guide(guide, host, page if page is not None else 1, repo_root, root, base, harness)
        except (ValueError, OSError, RuntimeError) as err:
            print(f"locate: {err}", file=sys.stderr)
            return 1
    if host is not None or page is not None:
        print("locate: --harness and --page require --guide", file=sys.stderr)
        return 1
    stages = Path(env) if (env := os.environ.get("JSTACK_STAGES_FILE", "").strip()) else config.stages_path_for(repo_root, src.parent / "stages.md")
    if not stages.is_file(): print(f"locate: 找不到阶段表 {stages}", file=sys.stderr); return 1
    try:
        rows = parse_stage_table(stages.read_text(encoding="utf-8"), require_tool_profile=False)
        provs = unique_providers(rows)
        if not provs: raise StageTableError(f"{stages} 的 Stages 表里没有解析出任何提供者")
    except (StageTableError, OSError) as err: print(f"locate: jstack: {err}", file=sys.stderr); return 1
    missing, records = 0, []
    for tok in provs:
        info = resolve_provider(tok, repo_root=repo_root, flow_dir=root, base=base, harness=harness)
        if info["status"] == "missing":
            plugin, rest = tok.split(":", 1)
            name = rest.split("/", 1)[0]
            print(f"locate: 找不到 {tok}：{plugin} 插件里没有 {name} skill，已检查 Claude Code、Pi、OMP、Cursor、Codex 的安装布局", file=sys.stderr); missing = 1
        elif info["status"] == "conflict" and info["reason_code"] == "PROVIDER_ESCAPE":
            print(f"locate: {info['message']}", file=sys.stderr); missing = 1
        else:
            records.append(info)
            if not as_json: print(f"{tok}\t{info['path']}")
    if as_json: print(json.dumps(records, ensure_ascii=False, indent=2))
    return missing
_HERE = str(Path(__file__).resolve().parent)
def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if len(raw) == 1 and not raw[0].startswith("-"): model_roles(Path(raw[0])); return 0
    p = argparse.ArgumentParser(prog="stage_table.py"); sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("rows", "stages", "providers", "model-roles"): sub.add_parser(name).add_argument("path", type=Path)
    vp = sub.add_parser("validate"); vp.add_argument("path", type=Path); vp.add_argument("--require-stage", action="append", default=[], dest="require_stages"); vp.add_argument("--require-tool-profile", action="store_true"); vp.add_argument("--require-tiers", action="store_true")
    rp = sub.add_parser("resolve"); rp.add_argument("path", type=Path); rp.add_argument("--root", type=Path); rp.add_argument("--repo", type=Path); rp.add_argument("--json", action="store_true")
    lp = sub.add_parser("locate"); lp.add_argument("--script", type=Path, required=True); lp.add_argument("--json", action="store_true")
    lp.add_argument("--guide", metavar="ID"); lp.add_argument("--harness"); lp.add_argument("--page", type=int)
    args = p.parse_args(raw)
    if args.cmd == "locate": return _cmd_locate(args.script, as_json=args.json, guide=args.guide, host=args.harness, page=args.page)
    if args.cmd == "resolve":
        import json  # noqa: PLC0415
        rows = parse_stage_table(args.path.read_text(encoding="utf-8"), require_tool_profile=False)
        rt = (args.root or (args.path.resolve().parents[4] if len(args.path.resolve().parents) > 4 else Path.cwd())).resolve()
        fdir = next((p for p in (rt / "src/flow", rt / "plugins/flow", args.path.resolve().parents[2] if len(args.path.resolve().parents) > 2 else rt) if (p / "skills/route").is_dir()), None)
        tp = next((p for p in (args.path.parent / "tool-policy.json", (fdir / "skills/route/tool-policy.json") if fdir else Path("/nonexistent")) if p.is_file()), None)
        pol = json.loads(tp.read_text(encoding="utf-8")) if tp else None
        res = resolve_stage_providers(rows, repo_root=(args.repo or rt).resolve(), flow_dir=fdir, plugins_root=rt / "plugins", upstream_root=rt / "upstream", tool_policy=pol)
        if args.json: print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for st, r in res.items(): print(f"{st}\t{r['status']}\t{','.join(x['id'] for x in r['active'])}")  # type: ignore[index]
        return 0 if all(r["status"] == "ok" for r in res.values()) else 1
    if args.cmd == "model-roles": model_roles(args.path); return 0
    text = args.path.read_text(encoding="utf-8")
    if args.cmd == "validate":
        rows = parse_stage_table(text, require_tool_profile=args.require_tool_profile, require_tiers=args.require_tiers)
        for st in args.require_stages:
            if st not in rows: raise StageTableError(f"stages_file 缺少 {st} 阶段：{args.path}")
        return 0
    rows = parse_stage_table(text, require_tool_profile=False)
    if args.cmd == "rows":
        for st, r in rows.items(): print(f"{st}\t{r['output']}\t{r['gate']}")
    elif args.cmd == "stages": print("\n".join(rows))
    elif args.cmd == "providers":
        provs = unique_providers(rows)
        if not provs: raise StageTableError(f"{args.path} 的 Stages 表里没有解析出任何提供者")
        print("\n".join(provs))
    return 0
if __name__ == "__main__":
    try: raise SystemExit(main())
    except (StageTableError, OSError) as error: sys.exit(f"jstack: {error}")
