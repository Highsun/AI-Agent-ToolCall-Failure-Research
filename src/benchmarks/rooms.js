import { batch, root } from "./runner.js";
import { records } from "../../external/requests.js";
import { system, ledger, feedback, evaluate, verifier } from "../shared/booking.js";
import { constraints } from "../shared/constraints.js";
import fs from "node:fs";
const model = process.argv[2];
const v2 = process.env.PI_WINDOW === "1";
const fields = new Map(
	JSON.parse(
		fs.readFileSync(
			root + "parsed-" + (v2 ? "window-" : "") + model + ".json",
			"utf8",
		),
	).map((x) => [x.text, x.parsed]),
);
// Keep the original policy fixed. Only the interface from free text to the 4 fields changes.
function typed(text) {
	const check = verifier();
	const p = fields.get(text);
	if (!p)
		return {
			...check,
			beforeToolCall: (e) =>
				e.toolCall.name === "reserve"
					? {
							block: true,
							reason: "CONSTRAINT: 需求信息不完整，请先澄清，暂停预约。",
						}
					: check.beforeToolCall(e),
		};
	return constraints(
		"为 " +
			p.people +
			" 人预订一间有" +
			p.equipment +
			"的会议室。会议持续一小时，最早 " +
			p.start +
			" 点开始，最晚 " +
			p.stop +
			" 点结束",
		check,
	);
}
const jobs = records
	.filter((r) => r.kind !== "原模板" && r.kind !== "信息不足")
	.map((r) => ({ task: { ...r.task, text: r.text }, arm: "guard" }));
const spec = {
	system,
	prompt: (t) => t.text,
	ledger,
	feedback,
	evaluate,
	verifier,
	cap: 8,
};
await batch("rooms", model, spec, jobs);
const run = v2 ? "windowed" : "typed";
await batch(
	run,
	model,
	{
		...spec,
		verifier: typed,
		parent: (path) => path.replace("/" + run + "/", "/rooms/") + ".json",
	},
	jobs,
);
