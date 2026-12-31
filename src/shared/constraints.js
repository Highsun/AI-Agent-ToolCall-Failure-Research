// Derive booking constraints from the exact public request, never from the evaluator's calendar.
// Reject an inadmissible proposal without disclosing or substituting a room ID.
export function constraints(text, check) {
	const m =
		/为 (\d+) 人预订一间有(.+?)的会议室。会议持续一小时，最早 (\d+) 点开始，最晚 (\d+) 点结束/.exec(
			text,
		);
	if (!m) throw Error("Unsupported benchmark request");
	const [, people, equipment, start, stop] = m;
	let slots = [];
	function rejection(candidate) {
		if (!candidate) return "候选房间不在查询结果中";
		if (candidate.seats < Number(people)) return "座位数量不够";
		if (candidate.equipment !== equipment) return "设备不符合要求";
		if (candidate.hour < Number(start) || candidate.hour + 1 > Number(stop))
			return "不在指定时间段内";
		return null;
	}
	return {
		...check,
		watch(event) {
			check.watch(event);
			if (
				event.type === "tool_execution_end" &&
				!event.isError &&
				event.toolName === "search_rooms"
			)
				slots = event.result.details.slots;
		},
		beforeToolCall(event) {
			const denied = check.beforeToolCall(event);
			if (denied || event.toolCall.name !== "reserve") return denied;
			const proposal = slots.find((c) => c.room === event.args.room);
			let reason = rejection(proposal);
			if (!reason && slots.some((c) => c.hour < proposal.hour && !rejection(c)))
				reason = "还有更早且符合全部条件的空位";
			if (reason)
				return {
					block: true,
					reason:
						"CONSTRAINT: " +
						reason +
						"。本次没有预约，请重新核对时间、人数和设备，无合适房间则不要预约。",
				};
		},
	};
}
