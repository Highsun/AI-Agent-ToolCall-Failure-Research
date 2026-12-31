import { runRoot } from "../shared/paths.js";
import { serve } from "./live.js";
import { verifier } from "./verify.js";
import { runAgentLoop } from "../../pi/packages/agent/src/agent-loop.ts";
import { createToolOutcomeObserver } from "../../pi/packages/agent/examples/course-tool-outcome-observer.ts";
import { createAssistantMessageEventStream } from "../../pi/packages/ai/src/utils/event-stream.ts";
import {
	ledger,
	matrix,
	holdout,
	paraphrase,
	question,
	system,
	evaluate,
	feedback,
} from "./tasks.js";
import { provider } from "../models/provider.js";
import fs from "node:fs";

const [model, run = "main", count = "999"] = process.argv.slice(2);
if (!/^[a-zA-Z0-9_-]+$/.test(run) || !["4", "8", "glm"].includes(model))
	throw Error("bash scripts/run.sh orders PHASE 4|8|glm");
const store = runRoot(process.env.PI_REPLICA) + "/trace/real/";
const modelLabel = (id) => id === "glm" ? "glm-4.5-air" : "Qwen3-" + id + "B-4bit";
const folder = store + run + "/" + model;
fs.mkdirSync(folder, { recursive: true });
const write = (path, item) =>
	fs.writeFileSync(path, JSON.stringify(item, null, 2) + "\n");
const delimiter = "\n";
const readJson = (p) => JSON.parse(fs.readFileSync(p, "utf8"));
const apiUsage = store + "glm-usage.jsonl";
const budget = 2000000;
let used = fs.existsSync(apiUsage)
	? fs
			.readFileSync(apiUsage, "utf8")
			.trim()
			.split("\n")
			.filter(Boolean)
			.reduce((a, l) => a + JSON.parse(l).tokens, 0)
	: 0;
const maxTurns = 6;
function convert(messages) {
	return messages.map((m) => {
		if (m.role === "user" || m.role === "system")
			return { role: m.role, content: m.content };
		if (m.role === "toolResult")
			return {
				role: "tool",
				tool_call_id: m.toolCallId,
				content: m.content.map((b) => b.text).join(delimiter),
			};
		const text = m.content
			.filter((c) => c.type === "text")
			.map((c) => c.text)
			.join(delimiter);
		const calls = m.content
			.filter((c) => c.type === "toolCall")
			.map((c) => ({
				id: c.id,
				type: "function",
				function: { name: c.name, arguments: JSON.stringify(c.arguments) },
			}));
		return {
			role: "assistant",
			content: text,
			...(calls.length ? { tool_calls: calls } : {}),
		};
	});
}
async function trial(engine, t, arm, base, model, send = () => {}) {
	const modelName = modelLabel(model);
	const check = verifier();
	let lastMessage;
	const observer = createToolOutcomeObserver(),
		hooks = [],
		events = [],
		turns = [];
	const db = ledger(t, base + ".writes.jsonl");
	const tools = db.tools.map(({ name, description, parameters }) => ({
		type: "function",
		function: { name, description, parameters },
	}));
	const prompt =
		t.prompt || (run === "holdout" ? paraphrase : question)(t.order);
	const begin = Date.now();
	const infer = async (_, ctx) => {
		const input = { messages: convert(ctx.messages), tools, max_tokens: 192 };
		const recent = input.messages.at(-1).content;
		if (recent.includes("[自动核验]") || recent.includes("[恢复建议]"))
			send({ type: "policy", message: recent });
		const start = Date.now();
		if (
			model === "glm" &&
			(used + 30000 > budget || JSON.stringify(input).length > 9000)
		)
			throw Error("GLM budget/context guard");
		const out = await engine.infer(input);
		if (model === "glm") {
			used += out.billed;
			fs.appendFileSync(
				apiUsage,
				JSON.stringify({
					trial: base.split("/").pop(),
					run,
					turn: turns.length + 1,
					tokens: out.billed,
					at: new Date(),
				}) + "\n",
			);
		}
		const turn = { ...out, ms: Date.now() - start, input: input.messages };
		turns.push(turn);
		send({
			type: "generation",
			turn: turns.length,
			raw: out.raw,
			calls: out.calls,
			ms: turn.ms,
		});
		const blocks = [];
		const text =
			model === "glm"
				? out.raw
				: out.raw.replace(/<tool_call>[\s\S]*?<\/tool_call>/g, "").trim();
		if (text) blocks.push({ type: "text", text });
		for (const [i, c] of out.calls.entries()) {
			let args = c.arguments,
				argumentsError;
			if (typeof args === "string")
				try {
					args = JSON.parse(args);
				} catch {
					argumentsError = "invalid JSON";
					args = {};
				}
			if (!args || Array.isArray(args) || typeof args !== "object") {
				args = {};
				argumentsError = "invalid object";
			}
			const call = {
				type: "toolCall",
				id: c.id || "t" + turns.length + "c" + i,
				name: c.name || "unknown",
				arguments: structuredClone(args),
				argumentsError,
			};
			db.transport(call);
			blocks.push(call);
		}
		const reason =
			out.finish === "length"
				? "length"
				: out.calls.length
					? "toolUse"
					: "stop";
		const stream = createAssistantMessageEventStream();
		const message = {
			role: "assistant",
			content: blocks,
			model: modelName,
			api: "course",
			provider: model === "glm" ? "zhipu" : "mlx",
			stopReason: reason,
			usage: {
				input: out.prompt,
				output: out.completion,
				totalTokens: out.prompt + out.completion,
				cacheRead: 0,
				cacheWrite: 0,
				cost: { input: 0, output: 0, total: 0, cacheRead: 0, cacheWrite: 0 },
			},
			timestamp: Date.now(),
		};
		stream.push({ type: "done", reason, message });
		return stream;
	};
	const result = await runAgentLoop(
		[
			{ role: "system", content: system, timestamp: begin },
			{ role: "user", content: prompt, timestamp: begin },
		],
		{ tools: db.tools, messages: [] },
		{
			model: { id: modelName, api: "course", provider: model },
			convertToLlm: (x) => x,
			...(arm !== "base" ? { transformContext: feedback } : {}),
			...(arm === "guard"
				? {
						beforeToolCall: check.beforeToolCall,
						getFollowUpMessages: () =>
							turns.length >= maxTurns ? [] : check.correction(lastMessage),
					}
				: {}),
			afterToolCall: ({ toolCall }) => {
				hooks.push(toolCall.id);
			},
			finishTurn: () =>
				turns.length >= maxTurns ? { action: "end" } : undefined,
		},
		(e) => {
			observer.observeEvent(e);
			if (arm === "guard") {
				check.watch(e);
				if (e.type === "message_end") lastMessage = e.message;
			}
			if (
				e.type === "tool_execution_start" ||
				e.type === "tool_execution_end"
			) {
				events.push({ ms: Date.now() - begin, turn: turns.length, ...e });
				send(events.at(-1));
			}
		},
		undefined,
		infer,
	);
	const last = result.at(-1);
	const answer =
		last.role === "assistant" && last.stopReason === "stop"
			? last.content
					.map((c) => c.text || "")
					.join("")
					.trim()
			: "";
	const grade = evaluate(t, db, answer);
	const starts = events.filter((e) => e.type === "tool_execution_start");
	const ends = observer.outcomes;
	const totals = (k) => turns.reduce((a, b) => a + (b[k] || 0), 0);
	const metrics = {
		...grade,
		calls: starts.length,
		errors: ends.filter((e) => e.isError).length,
		hooks: hooks.length,
		ends: ends.length,
		ms: Date.now() - begin,
		turns: turns.length,
		prompt: totals("prompt"),
		completion: totals("completion"),
		cached: totals("cached"),
		peakGB: Math.max(...turns.map((t) => t.peakGB || 0)),
		truncated: turns.some((t) => t.finish === "length"),
		malformed: turns.some((t) => t.malformed),
	};
	const data = {
		model: modelName,
		task: t,
		arm,
		prompt,
		system,
		tools,
		answer,
		metrics,
		turns,
		events,
		hooks,
		outcomes: ends,
		journal: db.journal,
		begin,
	};
	write(base + ".tmp", data);
	fs.renameSync(base + ".tmp", base + ".json");
	console.log(
		base.split("/").pop(),
		grade.success ? "OK" : "FAIL",
		metrics.writes,
		"writes",
		metrics.turns + " turns",
		metrics.ms + "ms",
		metrics.completion + "tok",
		model === "glm" ? used + " cumulative" : "",
	);
	return data;
}
if (run === "live") serve(trial, store);
else {
	const engine = await provider(model);
	try {
		let n = 0;
		const examples = run === "holdout" ? holdout : matrix;
		const variant = run === "holdout" ? "guard" : "assist";
		for (const [i, t] of examples.entries()) {
			for (const arm of run === "guard"
				? ["guard"]
				: (i + Math.floor(i / 4)) % 2
					? [variant, "base"]
					: ["base", variant]) {
				if (n++ >= Number(count)) break;
				const path = folder + "/" + t.order + "-" + t.fault + "-" + arm;
				if (fs.existsSync(path + ".json")) {
					const prior = readJson(path + ".json");
					if (
						JSON.stringify(prior.task) !== JSON.stringify(t) ||
						prior.arm !== arm ||
						prior.model !== modelLabel(model)
					)
						throw Error("resume mismatch");
					continue;
				}
				if (fs.existsSync(path + ".writes.jsonl"))
					fs.renameSync(
						path + ".writes.jsonl",
						path + ".partial-" + Date.now(),
					);
				await trial(engine, t, arm, path, model);
			}
		}
	} finally {
		engine.close();
	}
}
