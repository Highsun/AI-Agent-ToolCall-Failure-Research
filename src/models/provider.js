import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import fs from "node:fs";

function key() {
	const line = fs
		.readFileSync(".env", "utf8")
		.match(/^\s*GLM_API_KEY\s*=([^\n\r]*)/m)?.[1]
		.trim()
		.replace(/^['"]|['"]$/g, "");
	if (!line || line.length < 12 || /\s/.test(line))
		throw Error("GLM_API_KEY 未就绪");
	return line;
}
const endpoint = "https://open.bigmodel.cn/api/paas/v4/chat/completions";
async function glm(input) {
	const secret = key();
	const response = await fetch(endpoint, {
		method: "POST",
		redirect: "error",
		signal: AbortSignal.timeout(80000),
		headers: {
			Authorization: "Bearer " + secret,
			"Content-Type": "application/json",
		},
		body: JSON.stringify({
			...input,
			model: "glm-4.5-air",
			thinking: { type: "disabled" },
			do_sample: false,
			stream: false,
		}),
	});
	const body = await response.json().catch(() => ({}));
	if (!response.ok || !body.choices?.[0]?.message) {
		const code = String(body.error?.code || "")
			.replace(/\D/g, "")
			.slice(0, 8);
		throw Error("GLM HTTP " + response.status + " code=" + code);
	}
	const { usage, choices, model } = body,
		{ message, finish_reason } = choices[0];
	if (!usage?.total_tokens) throw Error("GLM missing usage");
	return {
		raw: message.content || "",
		calls: message.tool_calls?.map((t) => ({ id: t.id, ...t.function })) || [],
		finish: finish_reason,
		prompt: usage.prompt_tokens,
		completion: usage.completion_tokens,
		billed: usage.total_tokens,
		model,
	};
}
export async function provider(id) {
	if (id === "glm") {
		key();
		return { infer: glm, close() {} };
	}
	if (!["4", "8"].includes(id)) throw Error("model must be 4, 8 or glm");
	const child = spawn(
		"runtime/llm-venv/bin/python",
		["-u", "src/models/worker.py", id],
		{ stdio: ["pipe", "pipe", "inherit"] },
	);
	const lines = createInterface({ input: child.stdout })[
		Symbol.asyncIterator
	]();
	async function get() {
		const line = await lines.next();
		if (line.done) throw Error("MLX worker exited");
		return JSON.parse(line.value);
	}
	const ready = await get();
	if (!ready.ready) throw Error("MLX load failed");
	console.log(ready.device, "Qwen3-" + id + "B 4bit");
	return {
		async infer(req) {
			child.stdin.write(JSON.stringify(req) + "\n");
			const out = await get();
			out.calls = [];
			for (const tag of out.raw.matchAll(
				/<tool_call>([\s\S]*?)<\/tool_call>/g,
			)) {
				try {
					const call = JSON.parse(tag[1]);
					out.calls.push({ name: call.name, arguments: call.arguments });
				} catch {
					out.malformed = true;
				}
			}
			if (out.raw.includes("<tool_call>") && !out.calls.length)
				out.malformed = true;
			return out;
		},
		close() {
			child.stdin.end();
		},
	};
}
