import { isSubagent, registerPrompt, sessionId } from "./common.ts";

export default function (pi: any) {
	registerPrompt(pi);
	// OMP 的 shell 继承进程环境，确保 stage.sh 与阶段提示使用同一会话。
	const publishSid = (ctx: any) => {
		if (isSubagent(ctx)) return;
		const sid = sessionId(ctx);
		if (sid) process.env.JSTACK_SESSION_ID = sid;
	};
	pi.on("session_start", async (_event: any, ctx: any) => publishSid(ctx));
	pi.on("session_switch", async (_event: any, ctx: any) => publishSid(ctx));
	pi.on("session_end", async (_event: any, ctx: any) => {
		if (isSubagent(ctx)) return;
		const sid = sessionId(ctx);
		if (sid && process.env.JSTACK_SESSION_ID === sid) delete process.env.JSTACK_SESSION_ID;
	});
}
