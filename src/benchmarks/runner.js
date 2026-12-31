import { createRunner } from "../shared/episode.js";

export const { batch, root } = createRunner(
	"external",
	process.env.PI_EXTERNAL,
	16000,
);

// Named batches retain the exact public input snapshot used during inference.
export const inputs = process.env.PI_EXTERNAL ? root : "fixtures/external/";
