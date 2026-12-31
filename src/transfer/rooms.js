import { profiles, original as prompt } from "../../external/calendar.js";
import { system, ledger, feedback, evaluate, verifier } from "../shared/booking.js";
import { constraints } from "../shared/constraints.js";
import { batch } from "./runner.js";

const tasks = [];
for (const [
	i,
	[order, people, gear, start, stop, slots],
] of profiles.entries()) {
	const conditions = ["clean", "drop", "early", "late"];
	for (let j = 0; j < (i < 3 ? 4 : 1); j++) {
		const fault = i < 3 ? conditions[(i + j) % 4] : "clean";
		tasks.push({ order, people, gear, start, stop, slots, fault });
	}
}

const model = process.argv[2],
	spec = { system, prompt, ledger, feedback, verifier, evaluate, cap: 8 };
const jobs = [];
for (let rep = 1; rep <= (model === "glm" ? 3 : 1); rep++) {
	for (const [i, task] of tasks.entries()) {
		for (let j = 0; j < 3; j++)
			jobs.push({
				task,
				arm: ["base", "assist", "guard"][(i + rep - 1 + j) % 3],
				rep,
			});
	}
}
if (process.argv[3] === "fork") {
	const augmented = {
		...spec,
		parent: (path) => path.replace("/fork/", "/rooms/") + ".json",
		verifier: (request) => constraints(request, verifier()),
	};
	await batch(
		"fork",
		model,
		augmented,
		jobs.filter((j) => j.arm === "guard"),
	);
} else await batch("rooms", model, spec, jobs);
