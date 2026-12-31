import { batch } from "./runner.js";
import {
	matrix,
	system,
	ledger,
	feedback,
	evaluate,
	question,
} from "../orders/tasks.js";
import { verifier } from "../orders/verify.js";
const spec = {
	cap: 6,
	system,
	ledger,
	feedback,
	evaluate,
	verifier,
	prompt: (t) => question(t.order),
};
const cases = matrix.filter((t) => ["early", "late"].includes(t.fault));
const jobs = [];
for (const rep of [2, 3]) {
	for (const [i, task] of (rep === 2
		? [...cases].reverse()
		: cases
	).entries()) {
		const arms =
			(i + Math.floor(i / 2)) % 2 ? ["assist", "base"] : ["base", "assist"];
		for (const arm of arms) jobs.push({ task, arm, rep });
	}
}
await batch("repeat", "glm", spec, jobs);
