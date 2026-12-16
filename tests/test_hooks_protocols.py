"""Consolidates stage table, 7-layout locate, hook adapters, route budget, fast-path protocols, and core hook protocol matrix."""
from __future__ import annotations
import json, os, re, runpy, shutil, subprocess, sys, unittest
from pathlib import Path
from _harness import CHECK_SH, FLOW_BUILT, FLOW_HOOKS, FLOW_ROUTE, FLOW_SRC, IsolatedEnv, JSTACK, PROJECT_INSTALL, REPO, bash_exe, extract_shell_func, init_git_repo, run_cmd

COMPILER = REPO / "scripts/compile-protocols.py"
STAGE_TABLE = FLOW_ROUTE / "stage_table.py"
STAGES_MD = FLOW_ROUTE / "stages.md"
VENDOR_FLOW = REPO / ".jstack/vendor/plugins/flow"
MINIMAL_4 = "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| size | One line | None | `flow:route` |\n| execute | Changes | None | `flow:execute` |\n| verify | Evidence | Proof | `flow:verify` |\n"
ALL_9_STAGES = ["size", "clarify", "plan", "investigate", "execute", "verify", "review", "land", "archive"]


def _est_tokens(text: str) -> int:
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_chars
    return int(round(ascii_chars / 4.0 + non_ascii * 1.15))


class HooksAndProtocolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-hp-")
        self.base = self.iso.base
        self.state_dir = self.iso.state_dir
        self.env = self.iso.env({"JSTACK_USER_CONFIG": str(self.base / "no-user-cfg.json")})

    def tearDown(self) -> None:
        self.iso.cleanup()

    def _stage(self, sid: str, *args: str, cwd: Path | None = None, env: dict[str, str] | None = None, inp: str | None = None) -> subprocess.CompletedProcess[str]:
        e = {**self.env, **(env or {})}
        if sid: e["CLAUDE_CODE_SESSION_ID"] = sid
        return run_cmd([sys.executable, "-sEB", str(FLOW_BUILT / "skills/route/run_ledger.py"), "--commands", str(FLOW_BUILT / "skills/route/commands.txt"), *args], cwd=cwd, env=e, input=inp)

    def _hook(self, name: str, payload: str, *, cwd: Path | None = None, env: dict[str, str] | None = None, flow: Path = FLOW_BUILT) -> subprocess.CompletedProcess[str]:
        return run_cmd([bash_exe(), str(flow / "hooks" / f"{name}.sh")], cwd=cwd, env={**self.env, **(env or {})}, input=payload)

    def test_stage_table_and_seven_install_layouts(self) -> None:
        mod = runpy.run_path(str(STAGE_TABLE))
        parse, uniq, err_cls = mod["parse_stage_table"], mod["unique_providers"], mod["StageTableError"]
        self.assertFalse((REPO / "scripts/stage_table.py").exists())
        full = parse(STAGES_MD.read_text(encoding="utf-8"), require_tool_profile=True, require_tiers=True)
        self.assertEqual(list(full.keys()), ALL_9_STAGES)
        self.assertIn("flow:route", uniq(full))
        with self.assertRaises(err_cls):
            parse(MINIMAL_4, require_tool_profile=True)
        self.assertEqual(uniq(parse(MINIMAL_4, require_tool_profile=False)), ["flow:route", "flow:execute", "flow:verify"])

        bad_cases = [
            "# Title\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y | `flow:route` |\n",
            "## Stages\n\n| Name | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y | `flow:route` |\n",
            "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y |\n",
            "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| BadName | x | y | `flow:route` |\n",
            "## Stages\n\n| Stage | Output | Gate | Providers |\n|---|---|---|---|\n| execute | x | y | `flow:route` |\n| execute | a | b | `flow:route` |\n",
            "## Stages\n\n| Stage | Output | Gate | Providers | Tool profile | Tier |\n|---|---|---|---|---|---|\n| execute | x | y | `flow:route` | `developer` | fast / slow |\n",
            "## Stages\n\n| Stage | Output | Gate | Providers | Tool profile | Managed ticket |\n|---|---|---|---|---|---|\n| execute | x | y | `flow:route` | `developer` | optional |\n",
        ]
        for txt in bad_cases:
            with self.assertRaises(err_cls):
                parse(txt, require_tool_profile=False)

        custom = self.base / "custom.md"; custom.write_text(MINIMAL_4)
        self.assertEqual(run_cmd([sys.executable, "-IB", str(STAGE_TABLE), "validate", str(custom), "--require-stage", "execute"]).returncode, 0)
        self.assertIn("land", run_cmd([sys.executable, "-IB", str(STAGE_TABLE), "validate", str(custom), "--require-stage", "land"]).stderr)
        want = run_cmd([sys.executable, "-IB", str(STAGE_TABLE), "providers", str(STAGES_MD)]).stdout.splitlines()
        self.assertEqual([l.split("\t", 1)[0] for l in run_cmd([sys.executable, "-IB", str(STAGE_TABLE), "rows", str(STAGES_MD)]).stdout.splitlines()], ALL_9_STAGES)

        # 7 install layouts + AGENTS.md count check + missing provider negative case
        L = (self.base / "layouts"); (L / "empty").mkdir(parents=True)
        L = L.resolve()
        for p in ("pstack", "spec", "flow"):
            v = json.loads((REPO / f"plugins/{p}/.claude-plugin/plugin.json").read_text())["version"]
            for dst in (L / f"claude/.claude/plugins/cache/jstack/{p}/{v}", L / f"omp/.omp/plugins/cache/plugins/jstack___{p}___{v}", L / f"codex/.codex/plugins/cache/jstack/{p}/{v.split('+', 1)[0]}"):
                dst.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(REPO / "plugins" / p, dst)
        for src_p, dst_p in (("pstack-cursor", L / "cursor/.cursor/plugins/local/pstack"), ("spec", L / "cursor/.cursor/plugins/local/spec"), ("flow", L / "cursor/.cursor/plugins/local/flow"),
                             ("pstack", L / "pi/.pi/agent/npm/node_modules/jstack/plugins/pstack"), ("spec", L / "pi/.pi/agent/npm/node_modules/jstack/plugins/spec"), ("flow", L / "pi/.pi/agent/npm/node_modules/jstack/plugins/flow")):
            dst_p.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(REPO / "plugins" / src_p, dst_p)
        shutil.copy2(REPO / "package.json", L / "pi/.pi/agent/npm/node_modules/jstack/package.json")
        (L / "link/.agents/skills").mkdir(parents=True); (L / "link/.agents/skills/route").symlink_to(REPO / "plugins/flow/skills/route")
        fv = json.loads((REPO / "plugins/flow/.claude-plugin/plugin.json").read_text())["version"]
        layouts = [
            ("local", REPO / "plugins/flow", REPO / "plugins", L / "empty"),
            ("claude", L / f"claude/.claude/plugins/cache/jstack/flow/{fv}", L / "claude", L / "claude"),
            ("omp", L / f"omp/.omp/plugins/cache/plugins/jstack___flow___{fv}", L / "omp", L / "omp"),
            ("cursor", L / "cursor/.cursor/plugins/local/flow", L / "cursor", L / "cursor"),
            ("pi", L / "pi/.pi/agent/npm/node_modules/jstack/plugins/flow", L / "pi", L / "pi"),
            ("codex", L / f"codex/.codex/plugins/cache/jstack/flow/{fv.split('+', 1)[0]}", L / "codex", L / "codex"),
            ("link", L / "link/.agents", REPO / "plugins", L / "link"),
        ]
        for name, fdir, tree, home in layouts:
            res = run_cmd([bash_exe(), str(fdir / "skills/route/locate.sh")], env={**self.env, "HOME": str(home), "JSTACK_STAGES_FILE": ""})
            self.assertEqual(res.returncode, 0, f"{name}: {res.stderr}")
            lines = [l.split("\t", 1) for l in res.stdout.splitlines() if "\t" in l]
            for token, ok in (("spec:to-tickets", True), ("pstack:why", True), ("spec:execute", False), ("pstack:verify", False)):
                guide = run_cmd([bash_exe(), str(fdir / "skills/route/locate.sh"), "--guide", token], env={**self.env, "HOME": str(home)})
                self.assertEqual(guide.returncode == 0, ok, (name, token, guide.stderr))
                if ok: self.assertIn("name: " + token.split(":")[1], guide.stdout)
            self.assertEqual([x[0] for x in lines], want, name)
            self.assertTrue(all(Path(x[1]).is_file() and Path(x[1]).resolve().is_relative_to(tree.resolve()) for x in lines), name)
        # OMP finds the Flow namesake before the actual provider.
        omp = L / "omp/.omp/plugins/cache/plugins"
        specialist = next(omp.glob("jstack___spec___*")) / "skills/execute"
        specialist.mkdir()
        (specialist / "SKILL.md").write_text("project-specific execution")
        guide = run_cmd([bash_exe(), str(next(omp.glob("jstack___flow___*")) / "skills/route/locate.sh"),
                         "--guide", "spec:execute"], env={**self.env, "HOME": str(L / "omp")})
        self.assertIn("project-specific execution", guide.stdout, guide.stderr)
        m = re.search(r"在 (\d+) 种安装布局下核对", (REPO / "AGENTS.md").read_text())
        self.assertEqual(int(m.group(1)) if m else -1, len(layouts))
        bad_stages = self.base / "bad-stages.md"
        bad_stages.write_text(STAGES_MD.read_text().replace(f"`{want[0]}`", "`spec:no-such-skill`", 1))
        neg = run_cmd([bash_exe(), str(FLOW_BUILT / "skills/route/locate.sh")], env={**self.env, "HOME": str(L / "empty"), "JSTACK_STAGES_FILE": str(bad_stages)})
        self.assertNotEqual(neg.returncode, 0); self.assertIn("spec:no-such-skill", neg.stderr)

    def test_route_budget_fast_path_and_project_hook_adapters(self) -> None:
        # route budget guard & negative over-8192/400 checks
        skill = FLOW_ROUTE / "SKILL.md"; self.assertLessEqual(skill.stat().st_size, 8192)
        rb_fn = extract_shell_func([CHECK_SH], "check_route_budget")
        run_rb = lambda root: run_cmd([bash_exe(), "-c", f'set -eu\nROOT={str(root)!r}\nsay() {{ printf "%s\\n" "$*"; }}\n{rb_fn}\ncheck_route_budget\n'], env=self.env)
        self.assertIn("route/SKILL.md 体积符合预算", run_rb(REPO).stdout)
        fr = self.base / "fake-rb"; (fr / "src/flow/skills/route").mkdir(parents=True); (fr / "src/flow/hooks").mkdir(parents=True)
        for fn in ("commands.txt", "stage.sh"): shutil.copy2(FLOW_ROUTE / fn, fr / "src/flow/skills/route" / fn)
        shutil.copy2(FLOW_SRC / "hooks/prompt.sh", fr / "src/flow/hooks/prompt.sh")
        (fr / "src/flow/skills/route/SKILL.md").write_bytes(b"a" * 8193); self.assertNotEqual(run_rb(fr).returncode, 0)
        (fr / "src/flow/skills/route/SKILL.md").write_text("---\nname: route\ndescription: " + ("x" * 410) + "\n---\n")
        self.assertNotEqual(run_rb(fr).returncode, 0)

        # commands.txt single source & 5-harness resident token budget <= 350
        fc = self.base / "flow-c"; shutil.copytree(FLOW_BUILT, fc)
        tc = self.base / "cmd-repo"; init_git_repo(tc)
        ce = {**self.env, "JSTACK_SESSION_ID": "cmd-sid", "CLAUDE_PLUGIN_ROOT": str(fc)}
        run_cmd([bash_exe(), str(fc / "skills/route/stage.sh"), "start", "execute,verify"], cwd=tc, env=ce)
        with (fc / "skills/route/commands.txt").open("a") as fh: fh.write("core\tsentinel-cmd <arg>\t测试\n")
        self.assertIn("sentinel-cmd <arg>", run_cmd([bash_exe(), str(fc / "skills/route/stage.sh"), "--help"], cwd=tc, env=ce).stdout)
        self.assertIn("sentinel-cmd <arg>", self._hook("prompt", '{"session_id":"cmd-sid","hook_event_name":"UserPromptSubmit","prompt":"hi"}', cwd=tc, env=ce, flow=fc).stdout)

        ir = self.base / "inst-budget"; init_git_repo(ir)
        self.assertEqual(run_cmd([str(JSTACK), "install", "--all", "--scope", "project", "--repo", str(ir)], env=self.env).returncode, 0)
        be = {**self.env, "JSTACK_SESSION_ID": "res-sid"}
        run_cmd([bash_exe(), str(ir / ".jstack/vendor/plugins/flow/skills/route/stage.sh"), "start", "execute,verify,review,land,archive"], cwd=ir, env=be)
        pl = '{"session_id":"res-sid","hook_event_name":"UserPromptSubmit","prompt":"hi"}'
        first = self._hook("prompt", pl, cwd=ir, env=be, flow=ir / ".jstack/vendor/plugins/flow").stdout
        steady = self._hook("prompt", pl, cwd=ir, env=be, flow=ir / ".jstack/vendor/plugins/flow").stdout
        self.assertGreater(len(first.splitlines()), 3); self.assertLessEqual(len(steady.splitlines()), 3)
        for gpath, sdir in ((ir / ".claude/rules/jstack-route.md", ir / ".claude/skills"), (ir / "AGENTS.md", ir / ".agents/skills")):
            txt = gpath.read_text() if gpath.name == "jstack-route.md" else re.search(r"<!-- BEGIN jstack:route -->(.*?)<!-- END jstack:route -->", gpath.read_text(), re.S).group(1)
            fm = re.match(r"\A---\r?\n.*?\r?\n---", (sdir / "route/SKILL.md").read_text(), re.S).group(0)
            self.assertLessEqual(_est_tokens("\n".join([txt, fm, steady])), 350)

        # fast-path protocols compiler, tiers, guard, XS receipt E2E, managed-export modes
        cmod = runpy.run_path(str(COMPILER))
        self.assertEqual(sorted(p.name for p in (FLOW_BUILT / "protocols").glob("*.md")), sorted(f"{n}.md" for n in cmod["PROTOCOL_NAMES"]))
        texts = {n: (FLOW_BUILT / f"protocols/{n}.md").read_text() for n in cmod["PROTOCOL_NAMES"]}
        for n, t in texts.items():
            self.assertEqual(t, (VENDOR_FLOW / f"protocols/{n}.md").read_text())
            self.assertLessEqual(cmod["check_protocol_text"](n, t), 900)
            self.assertIn('answer "<exact question?>" "<decision>"', t)
        self.assertIn("--size Question investigate", texts["investigate"]); self.assertIn("--size XS", texts["patch"])
        self.assertIn("2 independent fresh-context verifiers", texts["epic"]); self.assertIn("memory.gbrain=true", texts["epic"])
        for tok in ("1 fresh-context verifier", "`XS`/`S`", "<=3 paths", "1 module", ".jstack/", ".github/", "openapi.*", "`api`/`public`/`schema(s)`/`hooks`/`permissions`", "combined behavior", "1st-verifier failure returns to `execute` (never waived)", "never count `direct` as independent"): self.assertIn(tok, texts["epic"])
        for doc in (STAGES_MD, FLOW_ROUTE / "SKILL.md", FLOW_SRC / "skills/verify/SKILL.md"): self.assertIn("low-risk local XS/S Epic sub-ticket", doc.read_text())
        for name in ("feature", "refactor", "epic"):
            self.assertIn("If delegation cannot start", texts[name])
            self.assertIn("label them `direct`", texts[name])
            self.assertNotIn("report `blocked` if unavailable", texts[name])
        fp_fn = extract_shell_func([CHECK_SH], "check_fast_path_protocols")
        fp_r = self.base / "fp-r"; (fp_r / "scripts").mkdir(parents=True)
        for s in ("compile-protocols.py", "_export_common.py"): shutil.copy2(REPO / "scripts" / s, fp_r / "scripts" / s)
        shutil.copytree(FLOW_BUILT / "protocols", fp_r / "plugins/flow/protocols")
        run_fp = lambda: run_cmd([bash_exe(), "-c", f'set -eu\nROOT={str(fp_r)!r}\nsay() {{ printf "%s\\n" "$*"; }}\n{fp_fn}\ncheck_fast_path_protocols\n'], env=self.env)
        self.assertEqual(run_fp().returncode, 0)
        orig_p = (fp_r / "plugins/flow/protocols/patch.md").read_text()
        (fp_r / "plugins/flow/protocols/patch.md").write_text(orig_p + "\nRead SKILL.md\n"); self.assertNotEqual(run_fp().returncode, 0)
        (fp_r / "plugins/flow/protocols/patch.md").write_text("word " * 1900); self.assertNotEqual(run_fp().returncode, 0)
        (fp_r / "plugins/flow/protocols/patch.md").unlink(); self.assertNotEqual(run_fp().returncode, 0)

        for args, mode in (([], "investigation"), (["--ticket-id", "JT-1", "--size", "S", "--with-stage-tiers"], "ticket"), (["--route", "--with-stage-tiers"], "route")):
            self.assertEqual(json.loads(run_cmd([sys.executable, "-IB", str(REPO / "scripts/managed-export.py"), "--root", str(REPO), *args], env=self.env).stdout)["mode"], mode)

        # project-hook-adapters: stage-hooks + native Cursor prompt
        ad = self.base / "repo with spaces"; init_git_repo(ad); (ad / ".claude").mkdir(); (ad / ".cursor").mkdir(); (ad / ".codex").mkdir()
        self.assertEqual(run_cmd([sys.executable, "-IB", str(PROJECT_INSTALL), "stage-hooks", str(ad)], env=self.env).returncode, 0)
        ch = json.loads((ad / ".claude/settings.json").read_text())["hooks"]
        self.assertEqual(set(ch), {"UserPromptSubmit"}); self.assertTrue(all(h["hooks"][0]["command"].startswith("JSTACK_CURSOR_HOOK_SOURCE=claude-project exec ") for h in ch["UserPromptSubmit"]))
        cuh = json.loads((ad / ".cursor/hooks.json").read_text())["hooks"]
        self.assertEqual(set(cuh), {"beforeSubmitPrompt"})
        self.assertEqual(set(json.loads((ad / ".codex/hooks.json").read_text())["hooks"]), {"UserPromptSubmit"})
        adh = ad / ".jstack/vendor/plugins/flow"; shutil.copytree(FLOW_BUILT / "hooks", adh / "hooks"); shutil.copytree(FLOW_BUILT / "skills", adh / "skills")
        (self.state_dir / "ad-sid").write_text('{"v":2,"path":["execute","verify"],"stage":"execute"}\n')
        ae = {**self.env, "JSTACK_REPO": str(ad)}
        self.assertIn("当前阶段 execute", json.loads(self._hook("prompt", '{"conversation_id":"ad-sid","hook_event_name":"beforeSubmitPrompt","prompt":"hi"}', env=ae, flow=adh).stdout)["additional_context"])
        self.assertFalse((adh / "hooks/stop.sh").exists())
        for filename, event in (("hooks.json", "UserPromptSubmit"), ("hooks.cursor.json", "beforeSubmitPrompt")):
            self.assertEqual(set(json.loads((adh / "hooks" / filename).read_text())["hooks"]), {event})

    def test_hooks_matrix_sid_precedence_and_injection(self) -> None:
        # hook manifests + executables + SID precedence + first-turn injection + jq/nojq prompt matrix + pending + scratch
        for f in (FLOW_BUILT / "skills/route/stage.sh", FLOW_BUILT / "hooks/prompt.sh"):
            self.assertTrue(os.access(f, os.X_OK), f)
        self.assertIn("./hooks/hooks.cursor.json", (FLOW_BUILT / ".cursor-plugin/plugin.json").read_text())

        no_sid = self._stage("", "start", "execute")
        self.assertIn("没有会话 id", no_sid.stdout + no_sid.stderr); self.assertEqual(list(self.state_dir.iterdir()), [])
        for var, val in (("CURSOR_CONVERSATION_ID", "c-sid"), ("PI_SESSION_ID", "p-sid"), ("JSTACK_SESSION_ID", "o-sid"), ("CODEX_SESSION_ID", "x-sid")):
            self.assertEqual(self._stage("", "start", "execute", env={var: val}).returncode, 0)
            self.assertTrue((self.state_dir / val).is_file())
        self.assertEqual(self._stage("", "start", "execute", env={"JSTACK_SESSION_ID": "win-sid", "PI_SESSION_ID": "p-sid", "CLAUDE_CODE_SESSION_ID": "cl-sid"}).returncode, 0)
        self.assertTrue((self.state_dir / "win-sid").is_file())

        sid = "hk-mat-01"
        self.assertNotEqual(self._stage(sid, "start", "execute,deploy").returncode, 0); self.assertFalse((self.state_dir / sid).exists())
        self.assertNotEqual(self._stage(sid, "enter", "execute").returncode, 0)
        self.assertEqual(self._stage(sid, "start", "clarify,execute,verify,land").returncode, 0)
        self._stage(sid, "ask", "排序按 due 还是按标题？"); self._stage(sid, "ask", "排序按 due 还是按标题？")
        self.assertEqual(json.loads((self.state_dir / sid).read_text())["asks"], 1)
        self._stage(sid, "enter", "execute")
        self.assertNotEqual(self._stage(sid, "enter", "review").returncode, 0)
        self.assertNotEqual(self._stage(sid, "evidence", "  ").returncode, 0)

        for mode_env in ({}, {"JSTACK_NO_JQ": "1"}):
            p_cl = self._hook("prompt", json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": "hi"}), env=mode_env).stdout
            p_cu = json.loads(self._hook("prompt", json.dumps({"conversation_id": sid, "hook_event_name": "beforeSubmitPrompt", "prompt": "hi"}), env=mode_env).stdout)["additional_context"]
            p_cx = json.loads(self._hook("prompt", json.dumps({"session_id": sid, "turn_id": "t1", "hook_event_name": "UserPromptSubmit", "prompt": "hi"}), env=mode_env).stdout)["hookSpecificOutput"]["additionalContext"]
            for ptxt in (p_cl, p_cu, p_cx):
                self.assertIn("当前阶段 execute", ptxt)
                self.assertIn("待答问题", ptxt)
            self.assertEqual(json.loads((self.state_dir / sid).read_text())["ask"], ["排序按 due 还是按标题？"])
            # First-turn no-state injection + bad sid rejection
            fresh = "fresh-receipt-01"
            for raw, ext_fn in ((json.dumps({"session_id": fresh, "hook_event_name": "UserPromptSubmit", "prompt": "hi"}), lambda s: s),
                                (json.dumps({"conversation_id": fresh, "hook_event_name": "beforeSubmitPrompt", "prompt": "hi"}), lambda s: json.loads(s)["additional_context"]),
                                (json.dumps({"session_id": fresh, "turn_id": "t1", "hook_event_name": "UserPromptSubmit", "prompt": "hi"}), lambda s: json.loads(s)["hookSpecificOutput"]["additionalContext"])):
                txt = ext_fn(self._hook("prompt", raw, env=mode_env).stdout)
                self.assertIn(f"session={fresh}", txt); self.assertNotIn("Stop", txt)
            self.assertFalse((self.state_dir / fresh).exists())
            self.assertEqual(self._hook("prompt", '{"session_id":"../escape","hook_event_name":"UserPromptSubmit"}', env=mode_env).stdout, "")

        # Prior evidence demotion, pending archive tracking, with-scratch cleanup
        self._stage(sid, "evidence", "./run-tests", "->", "12 passed\n0 failed")
        st_j = json.loads((self.state_dir / sid).read_text())
        self.assertEqual(st_j["evidence"][0]["text"], "./run-tests -> 12 passed 0 failed")
        self._stage(sid, "enter", "verify"); self._stage(sid, "enter", "execute")
        self.assertTrue(json.loads((self.state_dir / sid).read_text())["prior"][0]["evidence"])
        self.assertEqual(self._stage(sid, "start", "investigate") if False else self._stage("inv-01", "start", "investigate").returncode, 0)
        self.assertEqual(self._stage("inv-01", "end").returncode, 0)

        pr = self.base / "pend-r"; init_git_repo(pr); other_pr = self.base / "pend-o"; init_git_repo(other_pr)
        self.assertEqual(self._stage("ps1", "pending", cwd=pr).stdout.strip(), "none")
        self._stage("ps1", "pending", "https://example.test/o/r/pull/7", "closes #74", cwd=pr)
        self._stage("ps1", "pending", "https://example.test/o/r/pull/70", "closes #75", cwd=pr)
        self.assertIn("2 条合并后归档待补", self._stage("ps2", "start", "execute,verify", cwd=pr).stdout)
        self.assertEqual(self._stage("ps3", "pending", cwd=other_pr).stdout.strip(), "none")
        self._stage("ps1", "settled", "https://example.test/o/r/pull/7", cwd=pr)
        self.assertEqual(self._stage("ps2", "pending", cwd=other_pr).stdout.strip(), "https://example.test/o/r/pull/70 closes #75")
        self._stage("ps1", "settled", "https://example.test/o/r/pull/70", cwd=pr)
        self.assertNotIn("待补", self._stage("ps4", "start", "execute,verify", cwd=pr).stdout)

        for code in (0, 37):
            ws = run_cmd([sys.executable, "-IB", str(FLOW_ROUTE / "with-scratch.py"), "--", bash_exe(), "-c", 'printf "%s\\n" "$JSTACK_SCRATCH_DIR"; exit "$1"', "_", str(code)], env=self.env)
            self.assertEqual(ws.returncode, code); self.assertFalse(Path(ws.stdout.strip()).exists())

    def test_code_size_counts_non_whitespace_bytes_and_enforces_line_cap(self) -> None:
        ws = self.base / "size"
        init_git_repo(ws)
        source = ws / "jstack"
        source.touch()
        run_cmd(["git", "add", "jstack"], cwd=ws)
        check = extract_shell_func([CHECK_SH], "check_repo_size_budget")

        def measure() -> subprocess.CompletedProcess[str]:
            return run_cmd([bash_exe(), "-c", f'ROOT="$PWD"\n{check}\ncheck_repo_size_budget'], cwd=ws, env=self.env)

        for data in (b"x = 1; y = 2\n", b"x=1;\n  y=2\n"):
            source.write_bytes(data)
            result = measure()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("代码非空白字节 7（仅诊断）", result.stdout)
        source.write_bytes(b"x\n" * 7801)
        self.assertNotEqual(measure().returncode, 0)

    def test_protocols_preserve_gate_clauses_or_fail_before_writing(self) -> None:
        compiler = runpy.run_path(str(COMPILER))
        flow = self.base / "flow"
        shutil.copytree(FLOW_SRC, flow)
        table = flow / "skills/route/stages.md"
        out = self.base / "protocols"
        compile_all = compiler["compile_protocols"]
        gates = runpy.run_path(str(STAGE_TABLE))["parse_stage_table"](table.read_text())
        # Exercise punctuation, a long first sentence and a mandatory final clause.
        gate = "Verify the precise candidate revision and check each recorded result against it. Require all checks."
        source = table.read_text().replace(gates["verify"]["gate"], gate)
        table.write_text(source)
        compile_all(REPO, flow, out)
        before = {p.name: p.read_text() for p in out.glob("*.md")}
        for name, text in before.items():
            if name == "investigate.md":
                self.assertIn(gates["investigate"]["gate"], text)
            else:
                self.assertIn(gate, text)
                if name != "patch.md":
                    self.assertIn(gates["review"]["gate"], text)
                for stage in ("land", "archive"):
                    self.assertIn(gates[stage]["gate"], text)
        table.write_text(source.replace(gate, gate + " Do not drop this." * 250))
        with self.assertRaisesRegex(compiler["CompileError"], "超出预算"):
            compile_all(REPO, flow, out)
        self.assertEqual(before, {p.name: p.read_text() for p in out.glob("*.md")})

    def test_composable_and_replaceable_stage_providers(self) -> None:
        cmod = runpy.run_path(str(COMPILER))
        # Build isolated workspace with src/flow, plugins/pstack+spec, scripts
        ws = self.base / "prov-ws"
        shutil.copytree(REPO / "src/flow", ws / "src/flow")
        for pl in ("pstack", "spec"):
            shutil.copytree(REPO / "plugins" / pl, ws / "plugins" / pl)
        for sf in ("compile-protocols.py", "_export_common.py"):
            (ws / "scripts").mkdir(exist_ok=True); shutil.copy2(REPO / "scripts" / sf, ws / "scripts" / sf)
        init_git_repo(ws)

        # 1. Replace investigate with local provider + compose review with two providers
        lp = ws / ".jstack/providers/custom-investigate/SKILL.md"
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text("---\nname: custom-investigate\ndescription: Custom investigation workflow\n---\n<!-- jstack:protocol-brief -->\nTrace symbol callers first and cite exact file lines.\n<!-- /jstack:protocol-brief -->\n")
        st_file = ws / "src/flow/skills/route/stages.md"
        st_txt = st_file.read_text(encoding="utf-8")
        st_txt = st_txt.replace("`pstack:poteto-mode/playbooks/investigation.md`", "`local:custom-investigate`")
        st_txt = st_txt.replace("`flow:review` `pstack:interrogate` `pstack:swarm`", "`flow:review` + `pstack:principle-prove-it-works`")
        st_file.write_text(st_txt, encoding="utf-8")

        out1, out2 = ws / "out1", ws / "out2"
        for od in (out1, out2):
            res = run_cmd([sys.executable, "-IB", str(ws / "scripts/compile-protocols.py"), "--root", str(ws), "--flow-dir", str(ws / "src/flow"), "--out-dir", str(od), "--repo", str(ws)], env=self.env)
            self.assertEqual(res.returncode, 0, res.stderr)
        for name in cmod["PROTOCOL_NAMES"]:
            t1, t2 = (out1 / f"{name}.md").read_text(), (out2 / f"{name}.md").read_text()
            self.assertEqual(t1, t2)
            self.assertLessEqual(cmod["check_protocol_text"](name, t1), 900)
        inv_md, feat_md = (out1 / "investigate.md").read_text(), (out1 / "feature.md").read_text()
        self.assertIn("local:custom-investigate", inv_md)
        self.assertIn("Trace symbol callers first and cite exact file lines.", inv_md)
        self.assertIn("flow:review", feat_md); self.assertIn("pstack:principle-prove-it-works", feat_md)

        # Install ws's compiled flow into project & verify native entry (.claude/skills/route) + locate.sh + stage gate
        shutil.copytree(ws / "src/flow", ws / "plugins/flow")
        shutil.copytree(out1, ws / "plugins/flow/protocols", dirs_exist_ok=True)
        (ws / ".claude-plugin").mkdir(exist_ok=True)
        shutil.copy2(REPO / ".claude-plugin/marketplace.json", ws / ".claude-plugin/marketplace.json")
        (ws / "package.json").write_text((REPO / "package.json").read_text())
        shutil.copy2(REPO / "jstack", ws / "jstack")
        for sf in ("jstack-build.sh", "user-install.sh", "project-install.py", "_export_common.py"):
            shutil.copy2(REPO / "scripts" / sf, ws / "scripts" / sf)
        app = self.base / "prov-app"; init_git_repo(app)
        shutil.copytree(ws / ".jstack/providers", app / ".jstack/providers")
        self.assertEqual(run_cmd([str(ws / "jstack"), "install", "--scope", "project", "--harnesses", "claude-code", "--repo", str(app)], env=self.env).returncode, 0)
        self.assertEqual((app / ".jstack/vendor/plugins/flow/protocols/investigate.md").read_text(), inv_md)
        loc = run_cmd([bash_exe(), str(app / ".claude/skills/route/locate.sh")], cwd=app, env={**self.env, "JSTACK_STAGES_FILE": str(st_file)})
        self.assertEqual(loc.returncode, 0, loc.stderr)
        self.assertIn("local:custom-investigate\t" + str((app / ".jstack/providers/custom-investigate/SKILL.md").resolve()), loc.stdout)
        # Gate unchanged for investigate (Question) and review (M)
        self.assertEqual(run_cmd([bash_exe(), str(app / ".claude/skills/route/stage.sh"), "start", "--size", "Question", "investigate"], cwd=app, env={**self.env, "CLAUDE_CODE_SESSION_ID": "p-inv"}).returncode, 0)
        self.assertEqual(run_cmd([bash_exe(), str(app / ".claude/skills/route/stage.sh"), "end"], cwd=app, env={**self.env, "CLAUDE_CODE_SESSION_ID": "p-inv"}).returncode, 0)

        # 2. Resolve diagnostics: fallback, conflict, missing, capability mismatch
        res_ok = json.loads(run_cmd([sys.executable, "-IB", str(ws / "src/flow/skills/route/stage_table.py"), "resolve", str(st_file), "--root", str(ws), "--repo", str(ws), "--json"], env=self.env).stdout)
        self.assertEqual([x["id"] for x in res_ok["review"]["active"]], ["flow:review", "pstack:principle-prove-it-works"])

        fb_stages = self.base / "fb-stages.md"
        fb_stages.write_text(st_txt.replace("`flow:verify`", "`local:missing-ver` \\| `flow:verify`"))
        fb_res = json.loads(run_cmd([sys.executable, "-IB", str(ws / "src/flow/skills/route/stage_table.py"), "resolve", str(fb_stages), "--root", str(ws), "--repo", str(ws), "--json"], env=self.env).stdout)
        self.assertTrue(fb_res["verify"]["fallback_used"])
        self.assertEqual([x["id"] for x in fb_res["verify"]["active"]], ["flow:verify"])

        # Capability mismatch: provider requires web_search under verifier profile
        cap_p = ws / ".jstack/providers/web-ver/SKILL.md"; cap_p.parent.mkdir(parents=True)
        cap_p.write_text('---\nname: web-ver\ndescription: needs web\nrequires: ["web_search"]\n---\n')
        cap_stages = self.base / "cap-stages.md"
        cap_stages.write_text(st_txt.replace("`flow:verify`", "`local:web-ver`"))
        cap_cmd = run_cmd([sys.executable, "-IB", str(ws / "src/flow/skills/route/stage_table.py"), "resolve", str(cap_stages), "--root", str(ws), "--repo", str(ws), "--json"], env=self.env)
        self.assertNotEqual(cap_cmd.returncode, 0)
        self.assertIn("web_search", cap_cmd.stdout)

        # Duplicate local provider conflict
        dup = ws / ".agents/skills/custom-investigate/SKILL.md"; dup.parent.mkdir(parents=True)
        dup.write_text("---\nname: custom-investigate\ndescription: duplicate\n---\n")
        conf_cmd = run_cmd([sys.executable, "-IB", str(ws / "scripts/compile-protocols.py"), "--root", str(ws), "--flow-dir", str(ws / "src/flow"), "--out-dir", str(out1), "--repo", str(ws)], env=self.env)
        self.assertNotEqual(conf_cmd.returncode, 0); self.assertIn("冲突", conf_cmd.stderr)

    def test_patch_sequence_check(self) -> None:
        fn = extract_shell_func([CHECK_SH], "check_patch_sequence")
        run_seq = lambda d: run_cmd([bash_exe(), "-c", f'set -eu\nsay() {{ printf "%s\\n" "$*"; }}\n{fn}\ncheck_patch_sequence {str(d)!r} pstack\n'], env=self.env)
        self.assertEqual(run_seq(REPO / "patches/pstack").returncode, 0)
        pdir = self.base / "patches-gap"; pdir.mkdir()
        (pdir / "0001-a.patch").write_text(""); (pdir / "0003-b.patch").write_text("")
        res = run_seq(pdir)
        self.assertNotEqual(res.returncode, 0); self.assertIn("补丁序号不连续", res.stdout)

    def test_flow_tree_sync_check(self) -> None:
        fn = extract_shell_func([CHECK_SH], "check_flow_tree_sync")
        run_sync = lambda d: run_cmd([bash_exe(), "-c", f'set -eu\nsay() {{ printf "%s\\n" "$*"; }}\n{fn}\ncheck_flow_tree_sync {str(d)!r}\n'], env=self.env)
        ws = self.base / "flow-sync"
        shutil.copytree(REPO / "src/flow", ws / "src/flow"); shutil.copytree(REPO / "plugins/flow", ws / "plugins/flow"); (ws / "scripts").mkdir()
        self.assertEqual(run_sync(ws).returncode, 0)
        (ws / "src/flow/skills/route/drift.txt").write_text("x\n")
        self.assertNotEqual(run_sync(ws).returncode, 0)
        (ws / "src/flow/skills/route/drift.txt").unlink()
        mf = ws / "plugins/flow/.claude-plugin/plugin.json"
        orig = mf.read_text(); mf.write_text(orig.replace('"flow"', '"other"', 1))
        self.assertNotEqual(run_sync(ws).returncode, 0)
        mf.write_text(orig)
        (ws / "src/flow/skills/route/__pycache__").mkdir(); (ws / "src/flow/skills/route/__pycache__/x.pyc").write_bytes(b"")
        self.assertNotEqual(run_sync(ws).returncode, 0)


if __name__ == "__main__":
    unittest.main()
