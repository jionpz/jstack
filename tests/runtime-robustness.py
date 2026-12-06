from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
JSTACK = REPO / "jstack"
FLOW = REPO / "plugins/flow"
STAGE_SH = FLOW / "skills/route/stage.sh"
RECHECK_PY = FLOW / "skills/route/recheck.py"
CONTRACT_PY = FLOW / "skills/route/contract.py"


def run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
    timeout: float = 20.0,
) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env is not None:
        merged.update(env)
    return subprocess.run(
        args,
        cwd=cwd or REPO,
        env=merged,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def bash_exe() -> str:
    return "/bin/bash" if os.access("/bin/bash", os.X_OK) else (shutil.which("bash") or "bash")


def init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for args in (
        ["git", "-C", str(path), "init", "-q", "-b", "main"],
        ["git", "-C", str(path), "config", "user.name", "tester"],
        ["git", "-C", str(path), "config", "user.email", "tester@example.invalid"],
    ):
        res = run_cmd(args)
        assert res.returncode == 0, res.stderr


class RuntimeRobustnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_a7_json_control_char_escaping(self) -> None:
        repo = self.base / "repo-a7"
        init_git_repo(repo)
        (repo / "a.txt").write_text("init\n", encoding="utf-8")
        run_cmd(["git", "-C", str(repo), "add", "a.txt"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "init"])
        sha = run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"]).stdout.strip()

        state_root = self.base / "state-a7"
        state_dir = state_root / "sessions"
        env = {
            "JSTACK_STATE_DIR": str(state_dir),
            "JSTACK_SESSION_ID": "sid-a7",
            "JSTACK_REPO": str(repo),
        }

        self.assertEqual(
            run_cmd([bash_exe(), str(STAGE_SH), "start", "--size", "S", "execute,verify,land"], cwd=repo, env=env).returncode,
            0,
        )
        self.assertEqual(run_cmd([bash_exe(), str(STAGE_SH), "enter", "verify"], cwd=repo, env=env).returncode, 0)
        weird_evidence = "cmd -> ok\x01\x0b\x1f \"quoted\" \\slash"
        res_ev = run_cmd([bash_exe(), str(STAGE_SH), "evidence", weird_evidence], cwd=repo, env=env)
        self.assertEqual(res_ev.returncode, 0, res_ev.stderr)

        self.assertEqual(run_cmd([bash_exe(), str(STAGE_SH), "enter", "land"], cwd=repo, env=env).returncode, 0)
        self.assertEqual(run_cmd([bash_exe(), str(STAGE_SH), "land", "commit", sha], cwd=repo, env=env).returncode, 0)

        report_file = self.base / "report.md"
        weird_report = "## 目标\n测试\x01\x0b\x1f控制字符\n\n## 状态\ndone\n\n## 改动\na.txt\n\n## 需要你处理\n无\n"
        report_file.write_text(weird_report, encoding="utf-8")
        res_end = run_cmd(
            [bash_exe(), str(STAGE_SH), "end", "--report-file", str(report_file)],
            cwd=repo,
            env=env,
        )
        self.assertEqual(res_end.returncode, 0, res_end.stdout + res_end.stderr)

        runs_jsonl = state_root / "runs.jsonl"
        lines = [line for line in runs_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertIn("\x01", record["evidence"][0])
        self.assertIn("\x0b", record["evidence"][0])
        self.assertIn("\x1f", record["evidence"][0])
        self.assertIn("\x01", record["report"])
        self.assertIn("\x0b", record["report"])
        self.assertIn("\x1f", record["report"])

        runs_cli = run_cmd([str(JSTACK), "runs"], env={"JSTACK_STATE_DIR": str(state_dir)})
        self.assertEqual(runs_cli.returncode, 0, runs_cli.stderr)
        self.assertIn("sid-a7", runs_cli.stdout)

    def test_a8_stale_and_orphan_cleanup_summary(self) -> None:
        repo = self.base / "repo-a8"
        init_git_repo(repo)
        (repo / "a.txt").write_text("init\n", encoding="utf-8")
        run_cmd(["git", "-C", str(repo), "add", "a.txt"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "init"])

        state_root = self.base / "state-a8"
        state_dir = state_root / "sessions"
        active_dir = state_root / "runs/active"

        res1 = run_cmd(
            [bash_exe(), str(STAGE_SH), "start", "execute,verify"],
            cwd=repo,
            env={"JSTACK_STATE_DIR": str(state_dir), "JSTACK_SESSION_ID": "orphan-sid"},
        )
        self.assertEqual(res1.returncode, 0, res1.stderr)
        self.assertTrue((active_dir / "orphan-sid.json").is_file())

        res2 = run_cmd(
            [bash_exe(), str(STAGE_SH), "start", "execute,verify"],
            cwd=repo,
            env={"JSTACK_STATE_DIR": str(state_dir), "JSTACK_SESSION_ID": "expired-sid"},
        )
        self.assertEqual(res2.returncode, 0, res2.stderr)
        (state_dir / "orphan-sid").unlink()
        old_ts = time.time() - 8 * 86400
        os.utime(state_dir / "expired-sid", (old_ts, old_ts))
        os.utime(active_dir / "expired-sid.json", (old_ts, old_ts))

        res3 = run_cmd(
            [bash_exe(), str(STAGE_SH), "start", "execute,verify"],
            cwd=repo,
            env={"JSTACK_STATE_DIR": str(state_dir), "JSTACK_SESSION_ID": "fresh-sid"},
        )
        self.assertEqual(res3.returncode, 0, res3.stderr)
        self.assertFalse((active_dir / "orphan-sid.json").exists())
        self.assertFalse((state_dir / "expired-sid").exists())
        self.assertFalse((active_dir / "expired-sid.json").exists())
        self.assertTrue((state_dir / "fresh-sid").is_file())
        self.assertTrue((active_dir / "fresh-sid.json").is_file())
        self.assertIn("已清理 2 条过期或孤儿运行记录", res3.stdout)

    def test_a10_concurrent_evidence_writes_keep_all_entries(self) -> None:
        repo = self.base / "repo-a10"
        init_git_repo(repo)
        (repo / "a.txt").write_text("init\n", encoding="utf-8")
        run_cmd(["git", "-C", str(repo), "add", "a.txt"])
        run_cmd(["git", "-C", str(repo), "commit", "-qm", "init"])

        state_root = self.base / "state-a10"
        state_dir = state_root / "sessions"
        env = dict(os.environ)
        env.update({"JSTACK_STATE_DIR": str(state_dir), "JSTACK_SESSION_ID": "conc-sid"})

        self.assertEqual(run_cmd([bash_exe(), str(STAGE_SH), "start", "execute,verify"], cwd=repo, env=env).returncode, 0)
        self.assertEqual(run_cmd([bash_exe(), str(STAGE_SH), "enter", "verify"], cwd=repo, env=env).returncode, 0)

        workers = []
        for w in range(4):
            loop_cmd = (
                f'for i in 1 2 3 4; do "{STAGE_SH}" evidence "worker-{w}-$i -> ok" || exit 1; done'
            )
            workers.append(
                subprocess.Popen(
                    [bash_exe(), "-c", loop_cmd],
                    cwd=repo,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            )
        for proc in workers:
            out, err = proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0, out + err)

        state_lines = (state_dir / "conc-sid").read_text(encoding="utf-8").splitlines()
        recorded = {line for line in state_lines if line.startswith("evidence verify worker-")}
        expected = {f"evidence verify worker-{w}-{i} -> ok" for w in range(4) for i in range(1, 5)}
        self.assertEqual(recorded, expected)

    def test_a11_recheck_unmerged_index_and_verify_fifo(self) -> None:
        # 1. recheck.py on unmerged conflict index
        conflict_repo = self.base / "conflict-repo"
        init_git_repo(conflict_repo)
        (conflict_repo / "file.txt").write_text("base\n", encoding="utf-8")
        run_cmd(["git", "-C", str(conflict_repo), "add", "file.txt"])
        run_cmd(["git", "-C", str(conflict_repo), "commit", "-qm", "base"])

        run_cmd(["git", "-C", str(conflict_repo), "checkout", "-qb", "side"])
        (conflict_repo / "file.txt").write_text("side\n", encoding="utf-8")
        run_cmd(["git", "-C", str(conflict_repo), "commit", "-am", "side"])

        run_cmd(["git", "-C", str(conflict_repo), "checkout", "-q", "main"])
        (conflict_repo / "file.txt").write_text("main\n", encoding="utf-8")
        run_cmd(["git", "-C", str(conflict_repo), "commit", "-am", "main"])
        merge = run_cmd(["git", "-C", str(conflict_repo), "merge", "side"])
        self.assertNotEqual(merge.returncode, 0)

        cap = run_cmd([sys.executable, "-IB", str(RECHECK_PY), "capture", str(conflict_repo)])
        self.assertEqual(cap.returncode, 0, cap.stderr)
        baseline = json.loads(cap.stdout)
        self.assertIn("file.txt", baseline["staged"])
        self.assertEqual(baseline["staged"]["file.txt"][0], "unmerged")

        state_file = self.base / "conflict-state"
        state_file.write_text(f"scope-baseline {cap.stdout}", encoding="utf-8")
        cmp_res = run_cmd([sys.executable, "-IB", str(RECHECK_PY), "compare", str(conflict_repo), str(state_file)])
        self.assertEqual(cmp_res.returncode, 0, cmp_res.stderr)

        # 2. verify.py with untracked FIFO, untracked nested repo dir, and tracked file replaced by FIFO
        fifo_repo = self.base / "fifo-repo"
        init_git_repo(fifo_repo)
        (fifo_repo / ".jstack").mkdir()
        (fifo_repo / ".jstack/config.json").write_text('{"verify":{"command":"true"}}\n', encoding="utf-8")
        (fifo_repo / "a.txt").write_text("v1\n", encoding="utf-8")
        (fifo_repo / "b.txt").write_text("tracked\n", encoding="utf-8")
        run_cmd(["git", "-C", str(fifo_repo), "add", "."])
        run_cmd(["git", "-C", str(fifo_repo), "commit", "-qm", "init"])
        (fifo_repo / "a.txt").write_text("v2\n", encoding="utf-8")
        os.mkfifo(fifo_repo / "pipe.fifo")
        (fifo_repo / "b.txt").unlink()
        os.mkfifo(fifo_repo / "b.txt")
        nested_repo = fifo_repo / "subrepo"
        init_git_repo(nested_repo)
        (nested_repo / "x.txt").write_text("x\n", encoding="utf-8")

        tree_res = run_cmd([sys.executable, "-IB", str(CONTRACT_PY), "tree", str(fifo_repo)], timeout=5.0)
        self.assertEqual(tree_res.returncode, 0, tree_res.stderr)
        self.assertRegex(tree_res.stdout.strip(), r"^[0-9a-f]{40}$")
        self.assertIn("跳过非常规路径 b.txt", tree_res.stderr)
        self.assertIn("跳过非常规未跟踪路径 subrepo/", tree_res.stderr)

        fifo_state_dir = self.base / "fifo-state/sessions"
        ver_res = run_cmd(
            [sys.executable, "-IB", str(CONTRACT_PY), "verify", "--repo", str(fifo_repo)],
            env={"JSTACK_STATE_DIR": str(fifo_state_dir)},
            timeout=5.0,
        )
        self.assertEqual(ver_res.returncode, 0, ver_res.stdout + ver_res.stderr)
        self.assertIn("跳过非常规未跟踪路径 subrepo/", ver_res.stderr)
        sys.path.insert(0, str(CONTRACT_PY.parent))
        import contract as contract_mod  # noqa: PLC0415
        receipt = json.loads((contract_mod.receipt_directory(fifo_repo, fifo_state_dir) / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["commands"][0]["exitCode"], 0)

    def test_c1_c2_extensions_async_warning_cwd_and_retry_limit(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "需要 node 运行扩展测试")
        fake_flow = self.base / "fake-flow"
        hooks_dir = fake_flow / "hooks"
        hooks_dir.mkdir(parents=True)
        payload_log = self.base / "hook-payloads.jsonl"
        (hooks_dir / "prompt.sh").write_text(
            f"""#!/usr/bin/env bash
input=$(cat)
if [ "${{FAKE_SLEEP:-0}}" -eq 1 ]; then
    sleep 2
    exit 0
fi
printf '%s\\n' "$input" >> {str(payload_log)!r}
printf 'prompt-ok\\n'
""",
            encoding="utf-8",
        )
        (hooks_dir / "stop.sh").write_text(
            f"""#!/usr/bin/env bash
input=$(cat)
printf '%s\\n' "$input" >> {str(payload_log)!r}
printf '{{"decision":"block","reason":"need verify"}}\\n'
""",
            encoding="utf-8",
        )
        (hooks_dir / "prompt.sh").chmod(0o755)
        (hooks_dir / "stop.sh").chmod(0o755)

        driver = self.base / "test-ext.mjs"
        driver.write_text(
            f"""import assert from "node:assert/strict";
import fs from "node:fs";
import {{ runHook }} from {str((FLOW / "extensions/common.ts").resolve().as_uri())!r};
import piExt from {str((FLOW / "extensions/pi.ts").resolve().as_uri())!r};
import ompExt from {str((FLOW / "extensions/omp.ts").resolve().as_uri())!r};

const flowRoot = {str(fake_flow)!r};
const logFile = {str(payload_log)!r};

// 1. Async non-blocking & timeout warning
process.env.FAKE_SLEEP = "1";
let ticks = 0;
const timer = setInterval(() => {{ ticks += 1; }}, 30);
const timed = await runHook(flowRoot, "prompt", {{ hello: 1 }}, 250);
clearInterval(timer);
assert.equal(timed.ok, false);
assert.equal(timed.error, "timeout");
assert.ok(ticks >= 3, `event loop blocked: ticks=${{ticks}}`);
delete process.env.FAKE_SLEEP;

function makeHost(ext) {{
  const handlers = new Map();
  ext({{ on(name, fn) {{ handlers.set(name, fn); }} }});
  return handlers;
}}

// 2. Pi extension: cwd forwarding, continuation does not reset 3x limit, genuine user turn resets
const piHandlers = makeHost(piExt);
const piCtx = {{ cwd: "/tmp/pi-ctx", sessionManager: {{ getSessionId: () => "pi-sid", getHeader: () => ({{}}) }} }};
await piHandlers.get("before_agent_start")({{ messageType: "user", prompt: "hi", cwd: "/tmp/pi-event" }}, piCtx);
assert.equal((await piHandlers.get("agent_before_settle")({{ outcome: "completed" }}, piCtx))?.continue, true);
assert.equal((await piHandlers.get("agent_before_settle")({{ outcome: "completed" }}, piCtx))?.continue, true);
// Continuation turn must NOT reset blocked counter
await piHandlers.get("before_agent_start")({{ messageType: "user", isContinuation: true, prompt: "continue" }}, piCtx);
assert.equal((await piHandlers.get("agent_before_settle")({{ outcome: "completed" }}, piCtx))?.continue, true);
assert.equal(await piHandlers.get("agent_before_settle")({{ outcome: "completed" }}, piCtx), undefined);
// Real user message resets counter
await piHandlers.get("before_agent_start")({{ messageType: "user", prompt: "next" }}, piCtx);
assert.equal((await piHandlers.get("agent_before_settle")({{ outcome: "completed" }}, piCtx))?.continue, true);

// 3. OMP extension: cwd forwarding, unified 3x retry limit, session_end cleanup
const ompHandlers = makeHost(ompExt);
const ompCtx = {{ cwd: "/tmp/omp-ctx", sessionManager: {{ getSessionId: () => "omp-sid", getHeader: () => ({{}}) }} }};
await ompHandlers.get("session_start")({{}}, ompCtx);
assert.equal(process.env.JSTACK_SESSION_ID, "omp-sid");
await ompHandlers.get("before_agent_start")({{ messageType: "user", prompt: "hi" }}, ompCtx);
assert.equal((await ompHandlers.get("session_stop")({{}}, ompCtx))?.decision, "block");
assert.equal((await ompHandlers.get("session_stop")({{}}, ompCtx))?.decision, "block");
assert.equal((await ompHandlers.get("session_stop")({{}}, ompCtx))?.decision, "block");
assert.equal(await ompHandlers.get("session_stop")({{}}, ompCtx), undefined);
await ompHandlers.get("session_end")({{}}, ompCtx);
assert.equal(process.env.JSTACK_SESSION_ID, undefined);

const payloads = fs.readFileSync(logFile, "utf8").trim().split("\\n").map(line => JSON.parse(line));
assert.equal(payloads[0].cwd, "/tmp/pi-event");
assert.ok(payloads.some(p => p.cwd === "/tmp/omp-ctx"));
console.log("EXTENSIONS_OK");
""",
            encoding="utf-8",
        )
        res = run_cmd([node, str(driver)], env={"JSTACK_FLOW_ROOT": str(fake_flow), "JSTACK_BASH": bash_exe()})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("EXTENSIONS_OK", res.stdout)
        self.assertIn("[jstack-gates] prompt hook 超时", res.stderr)

    def test_c3_codex_hooks_submodule_and_nongit(self) -> None:
        hooks_cfg = json.loads((REPO / ".codex/hooks.json").read_text(encoding="utf-8"))
        prompt_cmd = hooks_cfg["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]

        # (a) non-git directory with .jstack/vendor
        nongit = self.base / "nongit"
        nested = nongit / "sub/deep"
        nested.mkdir(parents=True)
        flow_dst = nongit / ".jstack/vendor/plugins/flow"
        flow_dst.parent.mkdir(parents=True)
        shutil.copytree(FLOW, flow_dst)

        state_dir = self.base / "state-c3"
        out_ng = run_cmd(
            [bash_exe(), "-c", prompt_cmd],
            cwd=self.base,
            env={"JSTACK_STATE_DIR": str(state_dir)},
            stdin_text=json.dumps({"session_id": "codex-ng", "turn_id": "t1", "cwd": str(nested)}),
        )
        self.assertEqual(out_ng.returncode, 0, out_ng.stderr)
        parsed_ng = json.loads(out_ng.stdout)
        self.assertIn("session=codex-ng", parsed_ng["hookSpecificOutput"]["additionalContext"])

        # (b) git submodule whose parent repo holds .jstack/vendor
        child_origin = self.base / "child-origin"
        init_git_repo(child_origin)
        (child_origin / "c.txt").write_text("child\n", encoding="utf-8")
        run_cmd(["git", "-C", str(child_origin), "add", "c.txt"])
        run_cmd(["git", "-C", str(child_origin), "commit", "-qm", "child"])

        parent = self.base / "parent-repo"
        init_git_repo(parent)
        p_flow = parent / ".jstack/vendor/plugins/flow"
        p_flow.parent.mkdir(parents=True)
        shutil.copytree(FLOW, p_flow)
        run_cmd(["git", "-C", str(parent), "add", "."])
        run_cmd(["git", "-C", str(parent), "commit", "-qm", "parent"])
        sub_res = run_cmd(
            ["git", "-C", str(parent), "-c", "protocol.file.allow=always", "submodule", "add", "-q", f"file://{child_origin}", "sub"]
        )
        self.assertEqual(sub_res.returncode, 0, sub_res.stderr)

        out_sub = run_cmd(
            [bash_exe(), "-c", prompt_cmd],
            cwd=self.base,
            env={"JSTACK_STATE_DIR": str(state_dir)},
            stdin_text=json.dumps({"session_id": "codex-sub", "turn_id": "t2", "cwd": str(parent / "sub")}),
        )
        self.assertEqual(out_sub.returncode, 0, out_sub.stderr)
        parsed_sub = json.loads(out_sub.stdout)
        self.assertIn("session=codex-sub", parsed_sub["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
