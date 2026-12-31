// Only inert Pi tools are registered. Neither the model nor the tool sees the key.
import fs from "node:fs";
import { batch, inputs } from "./runner.js";
const tasks = JSON.parse(
	fs.readFileSync(inputs + "questions.json", "utf8"),
);
const system =
	"Use the provided tools to satisfy this user request. Issue all necessary calls now, in one assistant message. Do not duplicate any successful call. Use the supplied parameter formats.";
function ledger(t) {
	const journal = [];
	let dropped = null;
	const tools = t.functions.map((f) => ({
		...f,
		label: f.name,
		async execute(_id, args) {
			journal.push({ name: f.name, args: structuredClone(args) });
			return {
				content: [{ type: "text", text: "Accepted." }],
				details: { accepted: true },
			};
		},
	}));
	return {
		tools,
		journal,
		get dropped() {
			return dropped;
		},
		transport(c) {
			if (t.fault === "clean" || dropped) return;
			const field = tools
				.find((f) => f.name === c.name)
				?.parameters.required.find((k) => Object.hasOwn(c.arguments, k));
			if (field) {
				dropped = { name: c.name, field };
				delete c.arguments[field];
			}
		},
	};
}
function feedback(messages) {
	return messages.map((m) =>
		m.role === "toolResult" && m.isError
			? {
					...m,
					content: [
						{
							type: "text",
							text:
								m.content[0].text +
								"\n[Recovery] The rejected call was not executed. Reconstruct the missing parameter from the original user request and tool schema. Retry only the failed call. Do not repeat accepted calls.",
						},
					],
				}
			: m,
	);
}
const spec = {
	system,
	prompt: (t) => t.text,
	ledger,
	verifier: () => ({}),
	feedback,
	cap: 2,
	tokens: 320,
	stop: (db, results) => !db.dropped || !results.some((r) => r.isError),
	parent: (path, arm, t) =>
		t.fault === "clean"
			? null
			: path.replace("-drop-" + arm + "-1", "-clean-base-1") + ".json",
	// Success here means schema acceptance only. Semantic scoring runs separately.
	evaluate: (_t, db, _answer, events) => ({
		success:
			db.journal.length > 0 &&
			!events.some((e) => e.turn === (db.dropped ? 2 : 1) && e.isError),
		injected: db.dropped,
		writes: 0,
	}),
};
const jobs = tasks.flatMap((t, i) => [
	{ task: { ...t, fault: "clean" }, arm: "base" },
	...(i % 2 ? ["base", "assist"] : ["assist", "base"]).map((arm) => ({
		task: { ...t, fault: "drop" },
		arm,
	})),
]);
await batch("live", process.argv[2], spec, jobs);
