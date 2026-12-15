from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path

from _harness import REPO, IsolatedEnv, run_cmd

PROVIDERS = {
    "execute": "src/flow/skills/execute/SKILL.md",
    "verify": "plugins/pstack/skills/principle-prove-it-works/SKILL.md",
    "review": "src/flow/skills/review/SKILL.md",
    "land": "src/flow/skills/land/SKILL.md",
}
ROUTE, STAGES, EXECUTE, PLAN, ADVISORY_PLAN, POLICY = (
    "src/flow/skills/route/SKILL.md", "src/flow/skills/route/stages.md",
    "src/managed/investigate.md", "src/managed/plan.md", "src/managed/plan-advisory.md", "src/flow/skills/route/tool-policy.json",
)


def _digest(payload: dict[str, object]) -> str:
    body = {k: v for k, v in payload.items() if k != "content_digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


class ManagedToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-mgr-")
        self.addCleanup(self.iso.cleanup)

    def _export_fixture(self, name: str = "fix", *, ticket: bool = False) -> Path:
        root = self.iso.base / name
        for d in ("scripts", "src/flow/skills/route", "src/managed"):
            (root / d).mkdir(parents=True, exist_ok=True)
        for f in ("scripts/managed-export.py", "scripts/tool-policy.py", "scripts/_tool_policy.py", "scripts/_export_common.py", "src/flow/skills/route/stage_table.py"):
            shutil.copy2(REPO / f, root / f)
        (root / EXECUTE).write_text("只读调查。\n"); (root / PLAN).write_text("输出 ticket 图。\n")
        (root / ADVISORY_PLAN).write_text("自主规划提示。\n")
        if not ticket:
            (root / ROUTE).write_text("# route\n| Question | investigation | execute only |\n")
            (root / STAGES).write_text("| Stage |\n| execute |\n")
            return root
        (root / STAGES).write_text(
            "## Stages\n\n| Stage | Output | Gate | Providers | Tool profile |\n|---|---|---|---|---|\n"
            "| execute | change | none | `flow:execute` | `developer` |\n"
            "| verify | evidence | evidence required | `pstack:principle-prove-it-works` | `verifier` |\n"
            "| review | findings | no open findings | `flow:review` | `reviewer` |\n"
            "| land | commit | no must-stop | `flow:land` | `releaser` |\n"
            "| archive | closed | evidence | `flow:archive` | `archivist` |\n"
        )
        (root / ROUTE).write_text(
            "# route\n\n| Question | investigation | execute only |\n\n## 2. Size the task and pick the stage path\n\n"
            "| Size | Signals | Stage path |\n|---|---|---|\n"
            "| XS / S | one file | execute, verify, land, archive |\n| M, clear | one module | execute, verify, review, land, archive |\n"
            "| M, ambiguous | two readings | clarify, execute, verify, review, land, archive |\n"
            "| L | several features | clarify, plan, execute, verify, review, land, archive |\n| XL | many sessions | plan with wayfinder |\n| Question | why | execute only |\n"
        )
        shutil.copy2(REPO / POLICY, root / POLICY)
        for p in PROVIDERS.values():
            (root / p).parent.mkdir(parents=True, exist_ok=True); (root / p).write_text(f"provider {p}\n")
        return root

    def _add_tier_col(self, root: Path, values: dict[str, str] | None = None) -> None:
        vals = values or {"execute": "bulk / -", "verify": "bulk / premium", "review": "bulk / bulk", "land": "bulk / premium", "archive": "bulk / -"}
        lines = []
        for ln in (root / STAGES).read_text().splitlines():
            if ln.strip().startswith("|"):
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                if cells[0] == "Stage" and "Tier" not in cells: cells.append("Tier")
                elif cells[0] in vals or cells[0] == "execute": cells = cells[:5] + ([vals[cells[0]]] if cells[0] in vals else [])
                elif all(set(c) <= {":", "-"} for c in cells): cells = cells[:5] + ["---"]
                ln = "| " + " | ".join(cells) + " |"
            lines.append(ln)
        (root / STAGES).write_text("\n".join(lines) + "\n")

    def test_exports_share_one_policy_schema_and_digest(self) -> None:
        fixture = self._export_fixture(ticket=True)
        commands = [
            ["tools", "export"], ["managed-export", "--route"], ["managed-export", "--ticket-id", "T1"],
            ["managed-export", "--route", "--protocol-version", "2.0", "--planning-contract", "advisory"],
            ["managed-export", "--ticket-id", "T1", "--protocol-version", "2.0", "--size", "M"],
        ]

        def exports():
            return [run_cmd([str(REPO / "jstack"), *args, "--root", "."], cwd=fixture) for args in commands]

        local, *managed = exports()
        self.assertEqual(local.returncode, 0, local.stderr)
        for result in managed:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["tool_policy"], json.loads(local.stdout))

        policy = fixture / POLICY
        raw = policy.read_text()
        bad_cap = json.loads(raw)
        bad_cap["profiles"]["router"]["capabilities"].append("unknown_cap")
        bad_mapping = json.loads(raw)
        bad_mapping["harnesses"]["pi"]["bash"]["native"] = [{}]
        for text, diagnostic in (
            ('{"profiles":{},' + raw.lstrip()[1:], "重复字段"),
            (json.dumps(bad_cap), "unknown_cap"),
            (json.dumps(bad_mapping), "工具名"),
            ("{", "不是合法 JSON"),
        ):
            policy.write_text(text)
            for args, result in zip(commands, exports()):
                with self.subTest(command=args, diagnostic=diagnostic):
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(diagnostic, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)

    def test_managed_export_investigation_ticket_and_route(self) -> None:
        r = self._export_fixture("inv", ticket=False)
        inv = run_cmd([sys.executable, "-B", str(r / "scripts/managed-export.py")], cwd=self.iso.base)
        self.assertEqual(inv.returncode, 0, inv.stderr)
        p = json.loads(inv.stdout)
        self.assertEqual((p["protocol_version"], p["workflow_id"], p["mode"], p["stages"], p["source_commit"]),
                         ("1.0", "jstack", "investigation", ["execute"], "unversioned"))

        # Reject missing file, missing execute, symlink escape
        (r / EXECUTE).unlink(); self.assertNotEqual(run_cmd([sys.executable, "-B", str(r / "scripts/managed-export.py"), "--root", str(r)]).returncode, 0)
        outside = self.iso.base / "outside.md"; outside.write_text("outside\n"); (r / EXECUTE).symlink_to(outside)
        esc = run_cmd([sys.executable, "-B", str(r / "scripts/managed-export.py"), "--root", str(r)])
        self.assertNotEqual(esc.returncode, 0); self.assertIn("越出仓库根目录", esc.stderr)
        (r / EXECUTE).unlink(); (r / EXECUTE).write_text("ok\n"); (r / STAGES).write_text("| Stage |\n| verify |\n")
        self.assertNotEqual(run_cmd([sys.executable, "-B", str(r / "scripts/managed-export.py"), "--root", str(r)]).returncode, 0)

        # Ticket + route modes with tier column & digest checks
        tr = self._export_fixture("tkt", ticket=True)
        tk_cmd = [sys.executable, "-B", str(tr / "scripts/managed-export.py"), "--root", str(tr)]
        res = run_cmd([*tk_cmd, "--ticket-id", "JT-101", "--ticket-title", "single", "--ticket-description", "desc"])
        self.assertEqual(res.returncode, 0, res.stderr)
        tk = json.loads(res.stdout)
        self.assertEqual((tk["mode"], tk["completion_target"], tk["route"]["stages"], tk["ticket"]["description"], tk["content_digest"]),
                         ("ticket", "branch_ready", ["execute", "verify", "review", "land"], "desc", _digest(tk)))
        self.assertEqual(len(tk["sources"]), 7)
        for src in tk["sources"]:
            raw = (tr / src["path"]).read_bytes()
            self.assertEqual((src["sha256"], src["bytes"]), (hashlib.sha256(raw).hexdigest(), len(raw)))
        pr = json.loads(run_cmd([*tk_cmd, "--ticket-id", "JT-101", "--completion-target", "pr_ready"]).stdout)
        self.assertNotEqual(tk["content_digest"], pr["content_digest"])

        # Route mode + stage tiers opt-in + managed table overrides
        rt_def = json.loads(run_cmd([*tk_cmd, "--route"]).stdout)
        self.assertEqual((rt_def["completion_target"], [x["size"] for x in rt_def["route_rules"]], rt_def["archive_gate"], rt_def["content_digest"]),
                         ("pr_ready", ["XS", "S", "M", "L", "XL"], "evidence", _digest(rt_def)))
        self.assertNotEqual(run_cmd([*tk_cmd, "--route", "--with-stage-tiers"]).returncode, 0)
        self._add_tier_col(tr)
        self.assertNotIn("stage_tiers", json.loads(run_cmd([*tk_cmd, "--route"]).stdout))
        rt_tier = json.loads(run_cmd([*tk_cmd, "--route", "--with-stage-tiers"]).stdout)
        self.assertEqual(rt_tier["stage_tiers"]["verify"], {"work": "bulk", "gate": "premium"})
        self.assertEqual(rt_tier["content_digest"], _digest(rt_tier))

        # Validation failures (missing provider, missing profile, bad size, bad args, symlink plan, missing archive gate)
        for bad_args in (["--completion-target", "pr_ready"], ["--ticket-id", "JT-101", "--size", "M"], ["--route", "--ticket-id", "JT-101"], ["--ticket-description", "x"], ["--protocol-version", "2.0"], ["--route", "--protocol-version", "3.0"], ["--route", "--completion-target", "deploy_prod"]):
            self.assertNotEqual(run_cmd([*tk_cmd, *bad_args]).returncode, 0)
        self.assertIn("不支持的 managed 协议版本：3.0", run_cmd([*tk_cmd, "--route", "--protocol-version", "3.0"]).stderr)
        self.assertIn("investigation 模式仅支持 protocol_version=1.0", run_cmd([*tk_cmd, "--protocol-version", "2.0"]).stderr)
        self.assertIn("不支持的 completion target", run_cmd([*tk_cmd, "--route", "--completion-target", "deploy_prod"]).stderr)

        # Protocol 2.0 autonomous_cycle & advisory planning contract
        rt_v1_implicit = json.loads(run_cmd([*tk_cmd, "--route"]).stdout)
        rt_v1_explicit = json.loads(run_cmd([*tk_cmd, "--route", "--protocol-version", "1.0"]).stdout)
        self.assertEqual(rt_v1_implicit["content_digest"], rt_v1_explicit["content_digest"])
        rt_v2 = json.loads(run_cmd([*tk_cmd, "--route", "--protocol-version", "2.0", "--completion-target", "merged"]).stdout)
        rt_v2_strict = json.loads(run_cmd([*tk_cmd, "--route", "--protocol-version", "2.0", "--planning-contract", "strict", "--completion-target", "merged"]).stdout)
        self.assertEqual(rt_v2["content_digest"], rt_v2_strict["content_digest"])
        self.assertNotIn("planning_contract", rt_v2)
        for pkg in (rt_v1_implicit, rt_v1_explicit, rt_v2, rt_v2_strict):
            self.assertEqual(pkg["instructions"]["plan"], (tr / PLAN).read_text())
            source = next(s for s in pkg["sources"] if s["path"] == PLAN)
            self.assertEqual(source["sha256"], hashlib.sha256((tr / PLAN).read_bytes()).hexdigest())
            prefix = f"[protocol_version={pkg['protocol_version']}] "
            self.assertTrue(all(rule["description"].startswith(prefix) for rule in pkg["route_rules"]))
        self.assertEqual((rt_v2["protocol_version"], rt_v2["execution_model"], rt_v2["completion_target"], rt_v2["direct_single_ticket_sizes"], rt_v2["content_digest"]),
                         ("2.0", "autonomous_cycle", "merged", ["XS", "S"], _digest(rt_v2)))
        ob = rt_v2["obligations"]
        self.assertEqual((ob["author_turn"]["stage"], ob["author_turn"]["receipt_policy"], ob["delivery_settlement"]["mode"]),
                         ("execute", "optional_on_clean_commit", "deterministic_control"))
        self.assertEqual([g["stage"] for g in ob["independent_gates"]], ["verify", "review"])
        self.assertTrue(all(g["fresh_context"] and g["author_self_report_excluded"] for g in ob["independent_gates"]))

        rt_adv = json.loads(run_cmd([*tk_cmd, "--route", "--protocol-version", "2.0", "--planning-contract", "advisory", "--completion-target", "merged"]).stdout)
        self.assertEqual((rt_adv["protocol_version"], rt_adv["execution_model"], rt_adv["planning_contract"], rt_adv["direct_single_ticket_sizes"], rt_adv["content_digest"]),
                         ("2.0", "autonomous_cycle", "advisory", ["XS", "S", "M", "L", "XL"], _digest(rt_adv)))
        self.assertTrue(all((r["min_tickets"], r["max_tickets"]) == (1, 20) for r in rt_adv["route_rules"]))
        self.assertIn(ADVISORY_PLAN, [s["path"] for s in rt_adv["sources"]])
        self.assertNotEqual(rt_v2["content_digest"], rt_adv["content_digest"])
        for bad_adv in (["--route", "--planning-contract", "advisory"], ["--planning-contract", "advisory"], ["--route", "--protocol-version", "2.0", "--planning-contract", "unknown"]):
            self.assertNotEqual(run_cmd([*tk_cmd, *bad_adv]).returncode, 0)

        tk_v2 = json.loads(run_cmd([*tk_cmd, "--ticket-id", "JT-202", "--size", "M", "--protocol-version", "2.0", "--completion-target", "merged"]).stdout)
        self.assertEqual((tk_v2["protocol_version"], tk_v2["execution_model"], tk_v2["route"]["size"], tk_v2["completion_target"], tk_v2["content_digest"]),
                         ("2.0", "autonomous_cycle", "M", "merged", _digest(tk_v2)))
        tk_adv = json.loads(run_cmd([*tk_cmd, "--ticket-id", "JT-203", "--size", "XL", "--protocol-version", "2.0", "--planning-contract", "advisory", "--completion-target", "merged"]).stdout)
        self.assertEqual((tk_adv["protocol_version"], tk_adv["planning_contract"], tk_adv["route"]["size"], tk_adv["content_digest"]),
                         ("2.0", "advisory", "XL", _digest(tk_adv)))
        self.assertNotEqual(run_cmd([*tk_cmd, "--ticket-id", "JT-203", "--size", "XL", "--protocol-version", "2.0"]).returncode, 0)

        # Reject independent gate polluted with author edit/write capability in 2.0
        bad_pol = json.loads((tr / POLICY).read_text())
        bad_pol["profiles"]["reviewer"]["capabilities"] = ["read", "edit", "bash"]
        orig_pol = (tr / POLICY).read_text()
        (tr / POLICY).write_text(json.dumps(bad_pol))
        self.assertIn("不得包含作者写权限", run_cmd([*tk_cmd, "--route", "--protocol-version", "2.0"]).stderr)
        (tr / POLICY).write_text(orig_pol)

        # Real repo CLI export smoke check for 2.0 strict & advisory merged route packages
        real_v2_res = run_cmd([str(REPO / "jstack"), "managed-export", "--route", "--protocol-version", "2.0", "--completion-target", "merged"], cwd=REPO)
        self.assertEqual(real_v2_res.returncode, 0, real_v2_res.stderr)
        real_v2 = json.loads(real_v2_res.stdout)
        self.assertEqual((real_v2["protocol_version"], real_v2["execution_model"], real_v2["completion_target"], real_v2["content_digest"]),
                         ("2.0", "autonomous_cycle", "merged", _digest(real_v2)))
        plan = real_v2["instructions"]["plan"]
        self.assertIn("`facts.route_rules[].description`", plan)
        self.assertIn("`[protocol_version=1.0]` permits only `XS` or `S`", plan)
        self.assertIn("`[protocol_version=2.0]` permits `XS`, `S` or `M`", plan)
        self.assertIn("Only `XS` and `S` requests can", plan)
        self.assertEqual(plan, (REPO / PLAN).read_text())
        self.assertEqual(next(s["sha256"] for s in real_v2["sources"] if s["path"] == PLAN),
                         hashlib.sha256(plan.encode()).hexdigest())
        real_adv_res = run_cmd([str(REPO / "jstack"), "managed-export", "--route", "--protocol-version", "2.0", "--planning-contract", "advisory", "--completion-target", "merged"], cwd=REPO)
        self.assertEqual(real_adv_res.returncode, 0, real_adv_res.stderr)
        real_adv = json.loads(real_adv_res.stdout)
        self.assertEqual((real_adv["protocol_version"], real_adv["execution_model"], real_adv["planning_contract"], real_adv["direct_single_ticket_sizes"], real_adv["content_digest"]),
                         ("2.0", "autonomous_cycle", "advisory", ["XS", "S", "M", "L", "XL"], _digest(real_adv)))

        (tr / PROVIDERS["verify"]).unlink(); self.assertNotEqual(run_cmd([*tk_cmd, "--ticket-id", "JT-101"]).returncode, 0)
        (tr / PROVIDERS["verify"]).write_text("ok\n")
        (tr / STAGES).write_text((tr / STAGES).read_text().replace("| archive | closed | evidence |", "| archive | closed |  |"))
        self.assertIn("archive 阶段缺少 gate", run_cmd([*tk_cmd, "--route"]).stderr)

    def test_tool_policy_export_validation_and_resolve(self) -> None:
        r = self._export_fixture("tp", ticket=False)
        (r / STAGES).write_text((REPO / STAGES).read_text()); (r / POLICY).write_text((REPO / POLICY).read_text())
        run_tp = lambda *a: run_cmd([sys.executable, "-IB", str(r / "scripts/tool-policy.py"), *a])

        p1 = run_tp("export", "--root", str(r)); p2 = run_tp("export", "--root", str(r))
        self.assertEqual(p1.returncode, 0, p1.stderr); self.assertEqual(p1.stdout, p2.stdout)
        data = json.loads(p1.stdout)
        self.assertEqual(data["content_digest"], _digest(data))
        self.assertEqual(data["stages"]["execute"], "developer")
        self.assertIn("tianwen", data["profiles"])

        # Reject bad policy/stage/symlink
        (r / STAGES).write_text((r / STAGES).read_text().replace("`router`", "`ghost`"))
        self.assertIn("ghost", run_tp("export", "--root", str(r)).stderr)
        (r / STAGES).write_text((REPO / STAGES).read_text())
        (r / POLICY).write_text((REPO / POLICY).read_text().replace('"role": "router",', '"role": "router", "role": "router",', 1))
        self.assertIn("重复字段", run_tp("export", "--root", str(r)).stderr)
        (r / POLICY).write_text((REPO / POLICY).read_text().replace('"capabilities": ["read", "grep", "find", "ls"],', '"capabilities": ["read", "teleport"],', 1))
        self.assertIn("teleport", run_tp("export", "--root", str(r)).stderr)
        out = self.iso.base / "out-pol.json"; out.write_text((REPO / POLICY).read_text())
        (r / POLICY).unlink(); (r / POLICY).symlink_to(out)
        self.assertIn("越出仓库根目录", run_tp("export", "--root", str(r)).stderr)
        (r / POLICY).unlink(); (r / POLICY).write_text((REPO / POLICY).read_text())

        # Resolve claude & pi native names + fallback opt-in + missing optional
        inv_all = self.iso.base / "inv_all.json"; inv_all.write_text(json.dumps(["Read", "Write", "Edit", "Bash", "Task", "Grep", "Glob", "LS", "WebSearch"]))
        ok = json.loads(run_tp("resolve", "--root", str(r), "--inventory", str(inv_all), "--stage", "clarify", "--harness", "claude-code").stdout)
        self.assertEqual(ok["missing_optional"], ["web_fetch"]); self.assertIn("WebSearch", ok["native_tools"])

        inv_min = self.iso.base / "inv_min.json"; inv_min.write_text(json.dumps(["Read", "Write", "Edit", "Bash", "Task"]))
        self.assertNotEqual(run_tp("resolve", "--root", str(r), "--inventory", str(inv_min), "--stage", "execute", "--harness", "claude-code").returncode, 0)
        fb = json.loads(run_tp("resolve", "--root", str(r), "--inventory", str(inv_min), "--stage", "execute", "--harness", "claude-code", "--allow-shell-fallback").stdout)
        self.assertEqual(([d["capability"] for d in fb["degradations"]], fb["native_tools"].count("Bash")), (["grep", "find", "ls"], 1))

        inv_pi = self.iso.base / "inv_pi.json"
        inv_pi.write_text(json.dumps({"tools": [{"name": n} for n in ("read", "bash", "edit", "write", "grep", "find", "ls", "Agent", "web_search", "fetch_content")]}))
        tw = json.loads(run_tp("resolve", "--root", str(r), "--inventory", str(inv_pi), "--role", "tianwen", "--harness", "pi").stdout)
        self.assertEqual(tw["native_tools"], ["read", "grep", "find", "ls", "web_search", "fetch_content"])
        for bad in (["--stage", "execute", "--harness", "cursor"], ["--role", "ghost", "--harness", "claude-code"], ["--harness", "claude-code"]):
            self.assertNotEqual(run_tp("resolve", "--root", str(r), "--inventory", str(inv_all), *bad).returncode, 0)

    def test_codex_manifest_when_codex_installed(self) -> None:
        if not shutil.which("codex"):
            self.skipTest("codex CLI not installed")
        (self.iso.home / ".codex").mkdir(parents=True, exist_ok=True)
        env = self.iso.env()
        self.assertEqual(run_cmd(["codex", "plugin", "marketplace", "add", str(REPO), "--json"], env=env).returncode, 0)
        for p in ("pstack", "spec", "flow"):
            self.assertEqual(run_cmd(["codex", "plugin", "add", f"{p}@jstack", "--json"], env=env).returncode, 0)
            cdir = self.iso.home / f".codex/plugins/cache/jstack/{p}"
            self.assertTrue(list(cdir.glob("*/.claude-plugin/plugin.json")))
            self.assertTrue(list(cdir.rglob("SKILL.md")))
