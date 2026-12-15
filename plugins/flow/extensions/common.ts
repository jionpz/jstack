// Pi / OMP 扩展的共用部分，由同目录的 pi.ts 和 omp.ts 引用，不单独加载。
// 判定逻辑全在 hooks/*.sh 里：扩展只把 harness 的事件翻译成 Claude 风格的 hook 输入，
// 再把输出翻译回该 harness 的结果类型。不要在这里复制门禁规则。

import { spawn } from "node:child_process";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

// 本文件在 <flow>/extensions/common.ts；JSTACK_FLOW_ROOT 供测试覆盖。
export function flowRoot(): string {
	const env = process.env.JSTACK_FLOW_ROOT;
	if (env) return env;
	try {
		return path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
	} catch {
		return "";
	}
}

export interface HookRun {
	ok: boolean;
	out: string;
	error?: string;
}

// 异步跑 Claude 风格 hook 脚本，避免阻塞事件循环；超时或非零退出时打印可见警告。
export function runHook(root: string, name: string, payload: unknown, timeoutMs = 8000): Promise<HookRun> {
	const script = path.join(root, "hooks", `${name}.sh`);
	const bash = process.env.JSTACK_BASH || (process.platform === "win32" ? "bash" : "/bin/bash");
	return new Promise(resolve => {
		let settled = false;
		let timedOut = false;
		let stdout = "";
		let stderr = "";
		let timer: ReturnType<typeof setTimeout> | undefined;
		let killTimer: ReturnType<typeof setTimeout> | undefined;

		const finish = (result: HookRun) => {
			if (settled) return;
			settled = true;
			if (timer) clearTimeout(timer);
			if (killTimer) clearTimeout(killTimer);
			resolve(result);
		};

		let child;
		try {
			child = spawn(bash, [script], {
				stdio: ["pipe", "pipe", "pipe"],
				env: { ...process.env, CLAUDE_PLUGIN_ROOT: root },
			});
		} catch (err: any) {
			const msg = err?.message || String(err);
			console.error(`[jstack-gates] ${name} hook 启动失败：${msg}`);
			finish({ ok: false, out: "", error: msg });
			return;
		}

		timer = setTimeout(() => {
			timedOut = true;
			try {
				child.kill("SIGTERM");
			} catch {}
			killTimer = setTimeout(() => {
				try {
					child.kill("SIGKILL");
				} catch {}
			}, 500);
		}, timeoutMs);

		child.stdout.setEncoding("utf8");
		child.stdout.on("data", chunk => {
			stdout += chunk;
		});
		child.stderr.setEncoding("utf8");
		child.stderr.on("data", chunk => {
			stderr += chunk;
		});
		child.stdin.on("error", () => {});
		child.on("error", err => {
			const msg = err?.message || String(err);
			console.error(`[jstack-gates] ${name} hook 执行出错：${msg}`);
			finish({ ok: false, out: "", error: msg });
		});
		child.on("close", (code, signal) => {
			if (timedOut) {
				console.error(`[jstack-gates] ${name} hook 超时（${timeoutMs}ms）`);
				finish({ ok: false, out: "", error: "timeout" });
				return;
			}
			if (code !== 0) {
				const detail = stderr.trim();
				const reason = code !== null ? `退出码 ${code}` : `信号 ${signal}`;
				console.error(`[jstack-gates] ${name} hook 失败（${reason}）${detail ? `: ${detail}` : ""}`);
				finish({ ok: false, out: "", error: reason });
				return;
			}
			finish({ ok: true, out: stdout.trim() });
		});

		try {
			child.stdin.end(JSON.stringify(payload));
		} catch {}
	});
}

export function eventCwd(event: any, ctx: any): string {
	return String(event?.cwd || ctx?.cwd || process.cwd());
}

export function sessionId(ctx: any): string {
	const sid = ctx?.sessionManager?.getSessionId?.();
	return typeof sid === "string" ? sid : "";
}

// 子 agent 的会话带 parentSession；它们的阶段提示不归路由管，跳过。
export function isSubagent(ctx: any): boolean {
	try {
		return Boolean(ctx?.sessionManager?.getHeader?.()?.parentSession);
	} catch {
		return false;
	}
}

export function registerPrompt(pi: any) {
	const root = flowRoot();
	if (!root) return;
	pi.on("before_agent_start", async (event: any, ctx: any) => {
		if (isSubagent(ctx)) return;
		const sid = sessionId(ctx);
		if (!sid) return;
		const hook = await runHook(root, "prompt", {
			session_id: sid,
			hook_event_name: "UserPromptSubmit",
			prompt: String(event?.prompt ?? ""),
			cwd: eventCwd(event, ctx),
		});
		if (hook.ok && hook.out) {
			return { message: { customType: "jstack-gates", content: hook.out, display: false } };
		}
	});
}
