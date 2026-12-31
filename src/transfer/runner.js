import { createRunner } from "../shared/episode.js";

export const { batch, root } = createRunner(
	"next",
	process.env.PI_FOLLOWUP,
	9000,
);
