#!/usr/bin/env python3
from __future__ import annotations
import argparse, importlib.util, json, os, re, shlex, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ("pstack", "spec", "flow")

def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def _read_json(path: Path) -> object:
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return None

def _manifest_version(plugin_dir: Path) -> str | None:
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", ".omp-plugin/plugin.json"):
        data = _read_json(plugin_dir / rel)
        if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]: return data["version"]
    return None

def _is_stale(harness: str, plugin: str, version: str) -> bool:
    exp = _manifest_version(ROOT / "plugins" / ("pstack-cursor" if harness == "cursor" and plugin == "pstack" else plugin))
    return bool(exp and version != exp)

def _adr_watermark(repo: Path, config_mod) -> str | None:
    adr_rel, adr_max = config_mod.adr_settings(repo)
    if Path(adr_rel).is_absolute(): return None
    target = (repo / adr_rel).resolve(strict=False)
    try: target.relative_to(repo)
    except ValueError: return None
    if not target.is_dir(): return None
    skip = {"readme.md", "template.md", "index.md"}
    active = [p for p in target.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".md" and p.name.lower() not in skip]
    if len(active) <= adr_max: return None
    clean = adr_rel.rstrip("/")
    return f"! 活跃 ADR 水位提醒：{clean} 下有 {len(active)} 篇活跃 ADR（阈值 {adr_max}），建议将已取代或陈旧的早期 ADR 移入 {clean}/archive/（保持免冲突文件名，无需维护集中式 INDEX.md）"

def _collect_rows(repo: Path | None) -> list[tuple[str, str, str, str, str, str, int, int]]:
    rows: list[tuple[str, str, str, str, str, str, int, int]] = []; home = Path.home()
    try:
        proc = subprocess.run(["claude", "plugin", "list", "--json"], text=True, capture_output=True, check=False, timeout=15)
        items = json.loads(proc.stdout) if proc.returncode == 0 and proc.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError): items = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not str(it.get("id") or "").endswith("@jstack"): continue
        plugin, scope, version = str(it["id"]).rsplit("@", 1)[0], str(it.get("scope") or ""), str(it.get("version") or "")
        fold, proj = str(it.get("folderVersion") or ""), str(it.get("projectPath") or "")
        try: inrepo = int(bool(repo is not None and scope == "project" and proj and Path(proj).resolve() == repo))
        except OSError: inrepo = 0
        src = str(it.get("readFromFolder") or "marketplace:jstack") + (f" project:{proj}" if proj else "")
        rows.append(("claude-code", scope, plugin, version, str(it.get("installPath") or ""), src, inrepo, int(bool(fold and fold != version))))

    pi_agent, seen_pi = Path(os.environ.get("PI_AGENT_DIR") or home / ".pi/agent"), set()
    def add_pi_tree(pkg_dir: Path) -> None:
        if not pkg_dir.is_dir(): return
        try: pkg = pkg_dir.resolve()
        except OSError: return
        pkg_json = _read_json(pkg / "package.json")
        if not isinstance(pkg_json, dict) or pkg_json.get("name") != "jstack" or pkg in seen_pi: return
        seen_pi.add(pkg)
        for plugin in PLUGINS:
            if (pdir := pkg / "plugins" / plugin).is_dir():
                v = _manifest_version(pdir) or (pkg_json.get("version") if isinstance(pkg_json.get("version"), str) else None) or "-"
                rows.append(("pi", "package", plugin, v, str(pdir), f"path:{pkg}", 0, int(_is_stale("pi", plugin, v))))
    add_pi_tree(pi_agent / "npm/node_modules/jstack")
    pi_cfg = _read_json(pi_agent / "settings.json")
    for entry in (pi_cfg.get("packages") if isinstance(pi_cfg, dict) and isinstance(pi_cfg.get("packages"), list) else []):
        if isinstance(entry, str) and entry and not entry.startswith("npm:"):
            add_pi_tree(Path(entry) if Path(entry).is_absolute() else pi_agent / entry)

    for pdir in sorted((Path(os.environ.get("OMP_PLUGINS_DIR") or home / ".omp/plugins") / "cache/plugins").glob("jstack___*")):
        parts = pdir.name.split("___")
        if not pdir.is_dir() or len(parts) < 3 or not parts[1] or not parts[-1]: continue
        plugin, version = parts[1], parts[-1]
        rows.append(("omp", "cache", plugin, version, str(pdir), "omp-cache", 0, int(_is_stale("omp", plugin, version))))

    for pdir in sorted((Path(os.environ.get("CURSOR_PLUGINS_DIR") or home / ".cursor/plugins") / "local").glob("*")):
        if pdir.is_dir() and (v := _manifest_version(pdir)):
            rows.append(("cursor", "local", pdir.name, v, str(pdir), "cursor-local", 0, int(_is_stale("cursor", pdir.name, v))))
    for pdir in sorted((Path(os.environ.get("CODEX_HOME") or home / ".codex") / "plugins/cache/jstack").glob("*/*")):
        if pdir.is_dir():
            plugin, v = pdir.parent.name, _manifest_version(pdir) or "unknown"
            rows.append(("codex", "cache", plugin, v, str(pdir), "codex-cache", 0, int(_is_stale("codex", plugin, v))))
    if repo is not None:
        jdir = repo / ".jstack"; vplugins = jdir / "vendor/plugins"
        lock_doc = _read_json(jdir / "lock.json") if not jdir.is_symlink() and not (jdir / "lock.json").is_symlink() and (jdir / "lock.json").is_file() else None
        lock_plugins = lock_doc.get("plugins") if isinstance(lock_doc, dict) and isinstance(lock_doc.get("plugins"), dict) else {}
        found_plugins: set[str] = set()
        if not jdir.is_symlink() and not (jdir / "vendor").is_symlink() and not vplugins.is_symlink() and vplugins.is_dir():
            for pdir in sorted(vplugins.iterdir()):
                if not pdir.is_symlink() and pdir.is_dir() and (v := _manifest_version(pdir)):
                    found_plugins.add(pdir.name)
                    rows.append(("vendor", "project", pdir.name, v, str(pdir), "vendor", 1, 0))
        for plugin in lock_plugins:
            if str(plugin) not in found_plugins:
                rows.append(("vendor", "project", str(plugin), "missing", str(vplugins / str(plugin)), "vendor", 1, 0))
    return rows

def _skill_explicit_only(skill_dir: Path, harness: str) -> bool:
    if harness == "codex":
        oy = skill_dir / "agents/openai.yaml"
        if oy.is_file():
            try: return bool(re.search(r"^\s*allow_implicit_invocation\s*:\s*false\b", oy.read_text(encoding="utf-8", errors="ignore"), re.M))
            except OSError: return False
        return False
    sm = skill_dir / "SKILL.md"
    if not sm.is_file(): return False
    try: lines = sm.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError: return False
    if not lines or lines[0].strip() != "---": return False
    for ln in lines[1:40]:
        if ln.strip() == "---": break
        if re.match(r"^\s*disable-model-invocation\s*:\s*true\b", ln): return True
    return False

def _pi_has_subagents(repo: Path, home: Path) -> bool:
    pi_agent = Path(os.environ.get("PI_AGENT_DIR") or home / ".pi/agent")
    for cfg_p in (repo / ".pi/settings.json", pi_agent / "settings.json"):
        doc = _read_json(cfg_p)
        pkgs = doc.get("packages") if isinstance(doc, dict) and isinstance(doc.get("packages"), list) else []
        if any(isinstance(p, str) and "@tintinweb/pi-subagents" in p for p in pkgs): return True
    return False

def _harness_capabilities(repo: Path, lock_doc: dict[str, object], pi_mod, home: Path) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    harnesses_doc = lock_doc.get("harnesses")
    if not isinstance(harnesses_doc, dict) or not harnesses_doc: return [], []
    cli_map = {"claude-code": "claude", "pi": "pi", "omp": "omp", "cursor": "cursor", "codex": "codex", "opencode": "opencode"}
    caps: list[dict[str, object]] = []; diags: list[dict[str, object]] = []
    for h in sorted(harnesses_doc):
        if h not in pi_mod.HARNESS_SPECS: continue
        spec = pi_mod.HARNESS_SPECS[h]
        recs = harnesses_doc[h].get("records") if isinstance(harnesses_doc[h], dict) else []
        sdir = spec["skills_dir"] + "/"
        skill_recs = [p for p in (recs or []) if isinstance(p, str) and p.startswith(sdir)]
        cli_ok = bool(shutil.which(cli_map[h]) or (h == "cursor" and Path("/Applications/Cursor.app").is_dir()))
        sub_ok = False if h == "opencode" else (_pi_has_subagents(repo, home) if h == "pi" else True)
        existing_skills = [rel for rel in skill_recs if (repo / rel / "SKILL.md").is_file()]
        exp_n = sum(1 for rel in existing_skills if _skill_explicit_only(repo / rel, h))
        vis_n = max(0, len(existing_skills) - exp_n)
        caps.append({"harness": h, "cli_present": cli_ok, "native_subagents": sub_ok, "linked_skills": len(skill_recs), "catalog_visible_skills": vis_n, "explicit_only_skills": exp_n})
        if not cli_ok:
            diags.append({"code": "HARNESS_CLI_MISSING", "severity": "warning", "harness": h, "capability_id": None, "path": None, "status": "missing", "configured": True, "runtime_verified": False, "message": f"{h} 已登记项目入口，但本机 PATH 未检测到 {cli_map[h]} CLI", "remediation": f"安装 {cli_map[h]} 或用 uninstall 卸载不需要的宿主入口"})
        if not sub_ok:
            rem = f"运行 ./jstack install --scope project --harnesses pi --with-pi-recommended --repo {repo}" if h == "pi" else "OpenCode 2 无项目级子代理投影，flow:verify 将降级为 direct 验收并如实披露"
            diags.append({"code": "HARNESS_DIRECT_VERIFY_ONLY", "severity": "info", "harness": h, "capability_id": None, "path": None, "status": "degraded", "configured": True, "runtime_verified": False, "message": f"{h} 当前缺少原生子代理委派能力，flow:verify 将降级为 direct 验收", "remediation": rem})
        if exp_n > 0:
            diags.append({"code": "HARNESS_EXPLICIT_ONLY_SKILLS", "severity": "info", "harness": h, "capability_id": None, "path": spec["skills_dir"], "status": "ok", "configured": True, "runtime_verified": False, "message": f"{h} 链接了 {len(skill_recs)} 个精选技能（{vis_n} 个自动目录可见，{exp_n} 个为显式调用/按路径直读）", "remediation": "由 route 按需通过 .jstack/vendor/plugins/<plugin>/skills/ 直接读取正文"})
    return caps, diags

def _probe_mcp_stdio(command: str, args: list[str], cwd: Path) -> tuple[bool, float, str]:
    t0 = time.monotonic()
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "jstack-doctor", "version": "4.1.0"}}}) + "\n"
    try: proc = subprocess.Popen([command, *args], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc: return False, round((time.monotonic() - t0) * 1000, 2), f"无法启动 MCP 服务：{exc}"
    try: out, err = proc.communicate(input=req, timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill(); proc.communicate(); return False, round((time.monotonic() - t0) * 1000, 2), "MCP stdio initialize 握手超时（5s）"
    ms = round((time.monotonic() - t0) * 1000, 2)
    line = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
    if not line: return False, ms, f"MCP 服务无响应（exit={proc.returncode}）：{err.strip()}"
    try: resp = json.loads(line)
    except ValueError as exc: return False, ms, f"MCP 响应非合法 JSON-RPC：{exc}"
    if not isinstance(resp, dict) or "result" not in resp: return False, ms, f"MCP initialize 返回错误或缺少 result：{resp}"
    return True, ms, "MCP stdio initialize 握手成功"

def main(argv: list[str] | None = None) -> int:
    t0 = time.monotonic(); parser = argparse.ArgumentParser(add_help=False)
    for fl in ("--json", "--structured", "--no-fail", "--updates"): parser.add_argument(fl, action="store_true")
    parser.add_argument("--repo"); parser.add_argument("--probe-mcp", default="")
    args, extra = parser.parse_known_args(argv)
    if extra: print(f"jstack: 未知参数：{extra[0]}（用法：./jstack doctor [--json] [--structured] [--probe-mcp <id>] [--no-fail] [--updates] [--repo <dir>]）", file=sys.stderr); return 1
    if args.updates and (args.json or args.structured): print("jstack: --updates 不能与 --json 或 --structured 同时用", file=sys.stderr); return 1
    pi_mod, cfg_mod = _load_mod("jstack_project_install", ROOT / "scripts/project-install.py"), _load_mod("jstack_flow_config", ROOT / "src/flow/skills/route/config.py")
    if args.repo is not None:
        if not Path(args.repo).is_dir(): print(f"jstack: --repo 指向的目录不存在：{args.repo}", file=sys.stderr); return 1
        repo: Path | None = Path(args.repo).resolve()
    else: repo = cfg_mod.find_repo_root()

    rows, rc, has_lock, lock_doc, lock_plugins = _collect_rows(repo), 0, False, {}, {}
    diagnostics: list[dict[str, object]] = []; cap_entries: list[dict[str, object]] = []; harness_caps: list[dict[str, object]] = []
    if repo is not None:
        try: pi_mod.doctor(repo, ROOT, pi_mod.full_inventory())
        except (pi_mod.ProjectError, OSError, KeyError, TypeError, ValueError) as exc:
            rc = 1
            if not args.structured: print(f"jstack: {exc}", file=sys.stderr)
            for msg in str(exc).splitlines():
                clean = msg.lstrip("! ").strip()
                st = "unhydrated" if ("未水合" in clean or "CAS 缓存" in clean) else ("conflict" if "冲突" in clean else "drift")
                diagnostics.append({"code": "INSTALL_CHECK_FAILED", "severity": "error", "harness": None, "capability_id": None, "path": None, "status": st, "configured": True, "runtime_verified": False, "message": clean, "remediation": f"运行 {shlex.quote(str(ROOT / 'jstack'))} hydrate --repo {shlex.quote(str(repo))} 或 refresh --repo {shlex.quote(str(repo))}"})
        lock_file = repo / ".jstack/lock.json"
        if not (repo / ".jstack").is_symlink() and not lock_file.is_symlink() and lock_file.is_file():
            has_lock = True; loaded = _read_json(lock_file)
            if isinstance(loaded, dict):
                lock_doc = loaded
                if isinstance(loaded.get("plugins"), dict): lock_plugins = loaded["plugins"]

    final_rows: list[tuple[str, str, str, str, str, str, str]] = []
    for h, scope, plugin, version, path, src, inrepo, stale in sorted(rows, key=lambda r: (r[0], r[1], r[2])):
        if stale == 1: lock_cell = "stale"
        elif inrepo != 1: lock_cell = "-"
        elif not has_lock: lock_cell = "no-lock"
        else:
            val = lock_plugins.get(plugin); lockver = val.get("version") if isinstance(val, dict) else val
            lock_cell = "missing" if not isinstance(lockver, str) or not lockver else (f"drift {version}!={lockver}" if lockver != version else "ok")
        final_rows.append((h, scope, plugin, version, path, src, lock_cell))

    drift = sum(1 for r in final_rows if r[6].split()[0] in ("drift", "missing", "stale"))
    stale_n = sum(1 for r in final_rows if r[6] == "stale")
    if drift: rc = 1
    home = Path.home()
    if repo is not None:
        proj_harnesses = set(lock_doc.get("harnesses", {})) if isinstance(lock_doc.get("harnesses"), dict) else set()
        user_harnesses = {r[0] for r in final_rows if r[0] != "vendor" and r[1] != "project"}
        for h in sorted(proj_harnesses & user_harnesses):
            diagnostics.append({"code": "DUPLICATE_USER_PROJECT_WIRING", "severity": "warning", "harness": h, "capability_id": None, "path": None, "status": "conflict", "configured": True, "runtime_verified": False, "message": f"{h} 同时存在用户级和项目级接线（不自动覆盖）", "remediation": "确认期望的作用域，必要时用 uninstall 退役多余一侧"})
        harness_caps, h_diags = _harness_capabilities(repo, lock_doc, pi_mod, home)
        diagnostics.extend(h_diags)
        cap_err_msgs: set[str] = set()
        try: cfg_caps = cfg_mod.capabilities_settings(repo)
        except ValueError as exc:
            cfg_caps = {k: [] for k in ("skills", "agents", "mcp", "settings")}; rc = 1; cap_err_msgs.add(str(exc))
            diagnostics.append({"code": "CAPABILITY_CONFIG_INVALID", "severity": "error", "harness": None, "capability_id": None, "path": ".jstack/config.json", "status": "drift", "configured": False, "runtime_verified": False, "message": str(exc), "remediation": "修复 .jstack/config.json 中的 capabilities 配置"})
        for rerr in cfg_mod.validate_repo_config(repo):
            if rerr in cap_err_msgs or (cap_err_msgs and "不是合法的 JSON 对象" in rerr): continue
            rc = 1
            diagnostics.append({"code": "REPO_CONFIG_INVALID", "severity": "error", "harness": None, "capability_id": None, "path": ".jstack/config.json", "status": "drift", "configured": False, "runtime_verified": False, "message": rerr, "remediation": "修复 .jstack/config.json（字段说明见 docs/agents/jstack-config.md）"})
        lock_caps = {(c.get("kind"), c.get("id")): c for c in (lock_doc.get("capabilities") or []) if isinstance(c, dict)}
        for gname, ckind in {"skills": "skill", "agents": "agent", "mcp": "mcp", "settings": "settings"}.items():
            for c in cfg_caps.get(gname, []):
                lc = lock_caps.get((ckind, c["id"]))
                if c["enabled"] and (not lc or not lc.get("enabled") or not lc.get("paths")) and not (lc.get("unsupported", []) if lc else []):
                    rc = 1
                    diagnostics.append({"code": "CAPABILITY_NOT_PROJECTED", "severity": "error", "harness": None, "capability_id": c["id"], "path": None, "status": "missing", "configured": False, "runtime_verified": False, "message": f"受管能力 {ckind}:{c['id']} 已启用但尚未投影到当前项目", "remediation": f"运行 ./jstack refresh --repo {repo}"})
                for uh in (lc.get("unsupported") or [] if lc else []):
                    diagnostics.append({"code": "CAPABILITY_UNSUPPORTED", "severity": "warning", "harness": uh, "capability_id": c["id"], "path": None, "status": "unsupported", "configured": False, "runtime_verified": False, "message": f"{uh} 不支持原生投影 {ckind}:{c['id']}", "remediation": "仅在支持的宿主上使用该能力"})
                cap_entries.append({"id": c["id"], "kind": ckind, "enabled": c["enabled"], "configured": bool(lc and lc.get("paths")), "runtime_verified": False, "harnesses": lc.get("harnesses", []) if lc else [], "paths": lc.get("paths", []) if lc else [], "unsupported": lc.get("unsupported", []) if lc else []})
        if args.probe_mcp:
            target_mcp = next((c for c in cfg_caps.get("mcp", []) if c["id"] == args.probe_mcp), None)
            if target_mcp is None or not target_mcp["enabled"]:
                rc = 1
                diagnostics.append({"code": "MCP_PROBE_UNAVAILABLE", "severity": "error", "harness": None, "capability_id": args.probe_mcp, "path": None, "status": "missing", "configured": False, "runtime_verified": False, "message": f"MCP {args.probe_mcp} 未配置或未启用", "remediation": "在 .jstack/config.json 中启用并运行 ./jstack refresh"})
            else:
                ok_p, p_ms, p_msg = _probe_mcp_stdio(str(target_mcp["command"]), list(target_mcp["args"]), repo)
                for ce in cap_entries:
                    if ce["kind"] == "mcp" and ce["id"] == args.probe_mcp: ce["runtime_verified"], ce["probe_ms"] = ok_p, p_ms
                if not ok_p: rc = 1
                diagnostics.append({"code": "MCP_PROBE_OK" if ok_p else "MCP_PROBE_FAILED", "severity": "info" if ok_p else "error", "harness": None, "capability_id": args.probe_mcp, "path": None, "status": "ok" if ok_p else "drift", "configured": True, "runtime_verified": ok_p, "probe_ms": p_ms, "message": p_msg, "remediation": "" if ok_p else "检查 MCP command/args 及本地运行时"})

    if not args.json and not args.structured:
        old_models = [str(f) for f in (home / ".claude/rules/pstack-models.md", home / ".cursor/rules/pstack-models.mdc", home / ".omp/agent/rules/pstack-models.md") if f.is_file()]
        for f in (home / ".omp/agent/config.yml", home / ".pi/agent/AGENTS.md"):
            if f.is_file() and "jstack:models" in f.read_text(encoding="utf-8", errors="ignore"): old_models.append(f"{f}（jstack:models 块）")
        if old_models: print(f"! 这些文件由旧版 jstack models 生成，已不再更新，可手动清理：{', '.join(old_models)}", file=sys.stderr)
        cfg = _read_json(repo / ".jstack/config.json") if repo is not None else None
        if isinstance(cfg, dict) and ("must_stop" in cfg or "must_stop_enabled" in cfg):
            print("! 仓库配置里的 must-stop 已停用（#138）：删掉 must_stop / must_stop_enabled，命令权限交给 harness 与资源侧；接线见 docs/harness.md", file=sys.stderr)
    if repo is not None and (msg := _adr_watermark(repo, cfg_mod)) and not args.structured: print(msg, file=sys.stderr)

    inst_objs = [dict(zip(("harness", "scope", "plugin", "version", "path", "source", "lock"), r)) for r in final_rows]
    if args.structured:
        if rc != 0 and args.no_fail: rc = 0
        print(json.dumps({"schema_version": "2.0", "ok": rc == 0, "repo": str(repo) if repo else None, "timing_ms": round((time.monotonic() - t0) * 1000, 2), "installations": inst_objs, "harnesses": harness_caps, "capabilities": cap_entries, "diagnostics": diagnostics}, ensure_ascii=False, indent=2)); return rc
    if args.json:
        print(json.dumps(inst_objs, ensure_ascii=False, indent=2))
        if stale_n: print(f"! {stale_n} 条安装的记录与构建版本或对应扩展不一致；Claude Desktop 从缓存加载", file=sys.stderr)
        if drift: print(f"! {drift} 条安装有版本漂移或与 lock 不一致", file=sys.stderr)
    elif not final_rows: print("没有发现 jstack 安装。")
    else:
        table = [("HARNESS", "SCOPE", "PLUGIN", "VERSION", "PATH", "SOURCE", "LOCK"), *final_rows]
        widths = [max(len(row[i]) for row in table) for i in range(6)]
        for row in table: print("  ".join(row[i].ljust(widths[i]) for i in range(6)) + "  " + row[6])
        print(f"\n共 {len(final_rows)} 条安装：{drift} 条与源目录或 lock 不一致（其中 {stale_n} 条记录版本落后于源目录）。")
        if harness_caps:
            summary = "，".join(f"{c['harness']}(cli {'✓' if c['cli_present'] else '✗'}, 子代理 {'✓' if c['native_subagents'] else 'direct'}, 目录可见 {c['catalog_visible_skills']}/{c['linked_skills']})" for c in harness_caps)
            print(f"宿主能力：{summary}")
        for d in diagnostics:
            if d["severity"] == "error" or args.probe_mcp: print(f"! [{d['code']}] {d['message']}")
    if rc != 0 and args.no_fail: print("! 有版本漂移或 lock 不一致；--no-fail 下不返回失败。", file=sys.stderr); rc = 0
    if args.updates:
        if repo is None: print("jstack: --updates 需要在 Git 仓库里运行，或传 --repo", file=sys.stderr); return 1
        _load_mod("jstack_updates", ROOT / "scripts/updates.py").check(ROOT, repo, False)
    return rc

if __name__ == "__main__": raise SystemExit(main())
