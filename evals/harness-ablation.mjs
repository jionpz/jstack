// Run from a built checkout with Node 24. Only the fixed baseline and this checkout run code.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const root = resolve(import.meta.dirname, "..");
const baseline = "7eaf646c3955f409f3ff1992b6d7554ad6731933";
const scratch = mkdtempSync(join(tmpdir(), "jstack-ablation-"));
const old = join(scratch, "baseline");
const cases = ["question", "unfinished", "failed", "verified"];
const hosts = ["claude", "codex", "cursor", "pi", "omp"];
const read = path => readFileSync(path, "utf8");
const json = path => JSON.parse(read(path));

async function dispatch(host, dir, options, prompt, stop) {
    const event = { cwd: options.cwd, session_id: "trial", prompt: "continue", status: "completed" };
    if (host === "pi" || host === "omp") {
        const callbacks = new Map();
        const mod = await import(pathToFileURL(join(dir, "plugins/flow/extensions", host + ".ts")));
        mod.default({ on: (name, fn) => callbacks.set(name, fn) });
        const ctx = { cwd: options.cwd, sessionManager: { getSessionId: () => "trial", getHeader: () => ({}) } };
        const before = prompt && await callbacks.get("before_agent_start")(event, ctx);
        const after = stop && await callbacks.get(host === "pi" ? "agent_before_settle" : "session_stop")?.(event, ctx);
        return [before?.message?.content, after?.continue || after?.decision === "block"];
    }
    const cursor = host === "cursor";
    if (cursor) event.conversation_id = "trial";
    if (host === "codex") event.turn_id = "trial";
    const hooks = json(join(dir, "." + host, host === "claude" ? "settings.json" : "hooks.json")).hooks;
    function send(name) {
        const entries = hooks[name] ?? [];
        return entries.map(group => {
            const command = cursor ? group.command : group.hooks[0].command;
            const input = JSON.stringify({ ...event, hook_event_name: name });
            return execFileSync("bash", ["-c", command], { ...options, input });
        }).join("");
    }
    const before = prompt && send(cursor ? "beforeSubmitPrompt" : "UserPromptSubmit");
    const after = stop && send(cursor ? "stop" : "Stop");
    const result = JSON.parse(after || "{}");
    return [before, result.decision === "block" || Boolean(result.followup_message)];
}

async function trial(dir, host, scenario, prompt, stop) {
    const base = mkdtempSync(join(scratch, "case-"));
    const cwd = join(base, "repo");
    mkdirSync(join(cwd, ".jstack"), { recursive: true });
    mkdirSync(join(cwd, ".jstack/vendor"));
    symlinkSync(join(dir, "plugins"), join(cwd, ".jstack/vendor/plugins"));
    const options = { cwd, env: process.env, encoding: "utf8", stdio: "pipe" };
    const run = (command, ...args) => execFileSync(command, args, options);
    const sessions = join(base, "state/sessions");
    const marker = join(base, "checks");
    Object.assign(process.env, { JSTACK_STATE_DIR: sessions, JSTACK_SESSION_ID: "trial",
        CLAUDE_PROJECT_DIR: cwd, CURSOR_PROJECT_DIR: cwd, JSTACK_FLOW_ROOT: join(dir, "plugins/flow"),
        JSTACK_REPO: cwd, PROBE_LOG: marker });
    run("git", "init", "-q");
    if (scenario === "failed" || scenario === "verified") {
        const command = 'echo check >> "$PROBE_LOG" && test -f ready';
        writeFileSync(join(cwd, ".jstack/config.json"), JSON.stringify({ verify: { command } }));
        if (scenario === "verified") writeFileSync(join(cwd, "ready"), "yes");
    }
    writeFileSync(join(cwd, "task"), "initial");
    run("git", "add", ".");
    run("git", "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "fixture");
    const stage = (...args) => run(join(dir, "plugins/flow/skills/route/stage.sh"), ...args);
    stage("start", scenario === "question" ? "investigate" : "execute,verify");
    if (scenario !== "question") writeFileSync(join(cwd, "task"), "changed");
    if (scenario === "verified") stage("verify");
    const count = () => existsSync(marker) ? read(marker).trim().split("\n").length : 0;
    const initial = count();
    const [text, blocked] = await dispatch(host, dir, options, prompt, stop);
    const checks = count() - initial;
    const status = () => JSON.parse(stage("status", "--json"));
    if (scenario === "failed") {
        assert.throws(() => stage("verify"), err => err.status === 1 && err.stderr.includes("test -f ready"));
        assert.equal(status().evidence_status, "failed");
    }
    if (scenario === "verified") assert.equal(status().evidence_status, "valid");
    if (scenario === "unfinished") assert.equal(status().evidence_status, "unverified");
    assert.ok(existsSync(join(sessions, "trial")));
    return [Number(Boolean(text && text.includes("当前阶段"))), Number(blocked), checks];
}

try {
    for (const key of Object.keys(process.env)) {
        if (!["PATH", "TMPDIR", "LANG"].includes(key)) delete process.env[key];
    }
    process.env.HOME = scratch;
    mkdirSync(old);
    const inputs = ["plugins/flow", ".claude/settings.json", ".cursor/hooks.json", ".codex/hooks.json"];
    const archive = execFileSync("git", ["archive", baseline, ...inputs], { cwd: root, maxBuffer: 8 << 20 });
    execFileSync("tar", ["-xf", "-", "-C", old], { input: archive });
    // Codex discovers the project via cwd. Give both arms identical project layouts.
    for (const [label, dir, prompt, stop] of [
        ["baseline", old, true, true], ["no-prompt", old, false, true],
        ["no-stop", old, true, false], ["neither", old, false, false],
        ["candidate", root, true, true],
    ]) {
        const totals = [0, 0, 0];
        for (const host of hosts) {
            for (const scenario of cases) {
                const actual = await trial(dir, host, scenario, prompt, stop);
                const intercept = stop && dir === old;
                const expected = [+prompt, +(intercept && ["unfinished", "failed"].includes(scenario)),
                    +(intercept && scenario === "failed")];
                assert.deepEqual(actual, expected, JSON.stringify({ label, host, scenario, actual, expected }));
                actual.forEach((v, i) => totals[i] += v);
            }
        }
        console.log(label, { trials: hosts.length * cases.length, prompts: totals[0], continuations: totals[1], implicitChecks: totals[2] });
    }
} finally {
    rmSync(scratch, { recursive: true, force: true });
}
