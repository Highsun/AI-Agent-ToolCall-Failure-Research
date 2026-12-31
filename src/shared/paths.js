// Inference only writes to a named run or to the manual workspace.
export function runRoot(tag) {
	if (!tag) return "outputs/manual";
	if (!/^run-[0-9]{8}-[0-9]{6}$/.test(tag)) throw Error("Invalid batch name");
	return "outputs/runs/" + tag;
}
