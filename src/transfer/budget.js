import { batch } from "./runner.js";
import {
	matrix,
	holdout,
	system,
	ledger,
	feedback,
	evaluate,
	question,
	paraphrase,
} from "../orders/tasks.js";
import { verifier } from "../orders/verify.js";
// Start all 50 trials from scratch. The original six-turn traces remain read-only.
const tasks = [...matrix, ...holdout];
const spec = {
	cap: 8,
	system,
	ledger,
	feedback,
	evaluate,
	verifier,
	prompt: (t) => (holdout.includes(t) ? paraphrase : question)(t.order),
};
await batch(
	"budget",
	"8",
	spec,
	tasks.map((task) => ({ task, arm: "guard" })),
);
