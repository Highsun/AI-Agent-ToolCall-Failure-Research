import { runAgentLoop } from "../../pi/packages/agent/src/agent-loop.ts";
import { createToolOutcomeObserver } from "../../pi/packages/agent/examples/course-tool-outcome-observer.ts";
import { createAssistantMessageEventStream } from "../../pi/packages/ai/src/utils/event-stream.ts";
import { provider } from "../models/provider.js";
import fs from "node:fs";
import { relative } from "node:path";
import { runRoot } from "./paths.js";

const delimiter = "\n";
const budget = 1200000;
const write = (path, v) =>
	fs.writeFileSync(path, JSON.stringify(v, null, 2) + "\n");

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

async function trial(context, engine, t, arm, base, model, spec, run, replicate) {
	const { system, ledger, feedback, evaluate, verifier } = spec;
	const maxTurns = spec.cap;

	const modelName =
		model === "glm" ? "glm-4.5-air" : "Qwen3-" + model + "B-4bit";
	const check = verifier(spec.prompt(t));
	// A branch reuses the recorded prefix up to its first intervention.
	const parent = spec.parent?.(base, arm, t) ?? null;
	const source = parent ? JSON.parse(fs.readFileSync(parent, "utf8")) : null;
	let diverted = false,
		shared = 0;
	if (
		source &&
		(source.task.order !== t.order ||
			(run === "fork" && (source.arm !== arm || JSON.stringify(source.task) !== JSON.stringify(t))) ||
			source.model !== modelName ||
			source.replicate !== replicate ||
			source.cap !== maxTurns)
	)
		throw Error("Unmatched branch source");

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
	const prompt = spec.prompt(t);
	const begin = Date.now();
	const infer = async (_, ctx) => {
		const input = {
			messages: convert(ctx.messages),
			tools,
			max_tokens: spec.tokens || 192,
		};
		const start = Date.now();
		if (
			model === "glm" &&
			(context.used + 30000 > budget || JSON.stringify(input).length > context.maxInputChars)
		)
			throw Error("GLM budget/context guard");
		const replay = source && !diverted;
		let out;
		if (replay) {
			const original = source.turns[turns.length];
			if (
				!original ||
				JSON.stringify(original.input) !== JSON.stringify(input.messages) ||
				JSON.stringify(source.tools) !== JSON.stringify(input.tools)
			)
				throw Error("Replay drift before intervention");
			out = structuredClone(original);
			delete out.input;
			delete out.ms;
			delete out.billed;
			shared++;
		} else out = await engine.infer(input);
		if (model === "glm" && !replay) {
			context.used += out.billed;
			fs.appendFileSync(
				context.apiUsage,
				JSON.stringify({
					trial: relative(context.directory, base),
					run,
					turn: turns.length + 1,
					tokens: out.billed,
					at: new Date(),
				}) + "\n",
			);
		}
		const turn = {
			...out,
			replay: Boolean(replay),
			ms: Date.now() - start,
			input: input.messages,
		};
		turns.push(turn);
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
			if (source && run === "live" && db.dropped) diverted = true;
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
			finishTurn: ({ toolResults }) =>
				turns.length >= maxTurns || spec.stop?.(db, toolResults)
					? { action: "end" }
					: undefined,
		},
		(e) => {
			observer.observeEvent(e);
			if (
				source &&
				e.type === "tool_execution_end" &&
				e.isError &&
				e.result.content[0].text.includes("CONSTRAINT:")
			)
				diverted = true;
			if (arm === "guard") {
				check.watch(e);
				if (e.type === "message_end") lastMessage = e.message;
			}
			if (
				e.type === "tool_execution_start" ||
				e.type === "tool_execution_end"
			) {
				events.push({ ms: Date.now() - begin, turn: turns.length, ...e });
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
	const grade = evaluate(t, db, answer, events, turns);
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
	if (
		source &&
		!diverted &&
		(shared !== source.turns.length ||
			JSON.stringify(source.journal) !== JSON.stringify(db.journal) ||
			source.answer !== answer)
	)
		throw Error("No-op replay mismatch");
	const data = {
		...(parent ? { parent: relative(context.directory, parent), shared, diverted } : {}),
		run,
		replicate,
		cap: maxTurns,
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
		model === "glm" ? context.used + " cumulative" : "",
	);
	return data;
}

// A runner shares its usage ledger across all trials in one experiment batch.
export function createRunner(folder, tag, maxInputChars) {
	const directory = runRoot(tag);
	const root = directory + "/trace/" + folder + "/";
	const apiUsage = root + "glm-usage.jsonl";
	const used = fs.existsSync(apiUsage)
		? fs.readFileSync(apiUsage, "utf8").split("\n").filter(Boolean)
				.reduce((sum, line) => sum + JSON.parse(line).tokens, 0)
		: 0;
	const context = { directory, apiUsage, used, maxInputChars };
	return { root, batch: runBatch.bind(null, root, context) };
}

async function runBatch(root, context, run, model, spec, jobs) {
	const folder = root + run + "/" + model;
	fs.mkdirSync(folder, { recursive: true });
	const engine = await provider(model);
	try {
		for (const { task, arm, rep = 1 } of jobs) {
			const base =
				folder + "/" + task.order + "-" + task.fault + "-" + arm + "-" + rep;
			if (fs.existsSync(base + ".json")) {
				const old = JSON.parse(fs.readFileSync(base + ".json", "utf8"));
				if (
					JSON.stringify(old.task) !== JSON.stringify(task) ||
					old.prompt !== spec.prompt(task) ||
					old.arm !== arm ||
					old.cap !== spec.cap ||
					old.replicate !== rep
				)
					throw Error("mismatched resume");
				continue;
			}
			if (fs.existsSync(base + ".writes.jsonl"))
				fs.renameSync(base + ".writes.jsonl", base + ".partial-" + Date.now());
			await trial(context, engine, task, arm, base, model, spec, run, rep);
		}
	} finally {
		engine.close();
	}
}
