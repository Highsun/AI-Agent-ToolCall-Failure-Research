// Exploratory arm. The verifier sees Pi events only. It cannot see the account
// fixture, the journal, the injected failure type or the evaluator's result.
export function verifier() {
	let balance,
		unknown = false,
		receipt,
		checks = 0;
	function watch(e) {
		if (e.type !== "tool_execution_end") return;
		const { toolName: name, isError, result } = e;
		if (isError) {
			if (name === "open_case" && result.content[0].text === "ACK_TIMEOUT")
				unknown = true;
			return;
		}
		const data = result.details;
		if (name === "read_order") balance = data;
		if (name === "open_case") {
			unknown = false;
			receipt = data;
		}
		if (name === "list_cases") {
			unknown = false;
			receipt = data.cases.at(-1);
		}
	}
	function beforeToolCall({ toolCall }) {
		if (toolCall.name !== "open_case") return;
		if (!balance) return { block: true, reason: "先 read_order 确认差异。" };
		if (unknown || receipt)
			return { block: true, reason: "写入可能重复，先 list_cases 查询。" };
	}
	function correction(last) {
		if (
			checks >= 2 ||
			last?.role !== "assistant" ||
			last?.stopReason !== "stop"
		)
			return [];
		const answer = last.content
			.map((b) => b.text || "")
			.join("")
			.trim();
		let v;
		try {
			v = JSON.parse(
				answer.replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, ""),
			);
		} catch {}
		let message = "";
		if (!balance) message = "尚未查询订单，请先调用 read_order。";
		else if (unknown)
			message =
				"尚未确认超时的提交。现在调用 list_cases 查工单，查询结果为空才能重新提交。";
		else if (balance.due !== balance.paid && !receipt)
			message = "尚无建单成功回执。请调用 open_case 登记差异，不可猜测编号。";
		else if (
			v?.ticket !== (receipt?.ticket ?? "NONE") ||
			v?.gap !== balance.due - balance.paid
		)
			message = "核对已收到的工具回执、差额方向和编号，严格按要求仅返回 JSON。";
		if (!message) return [];
		checks++;
		return [
			{ role: "user", content: "[自动核验] " + message, timestamp: Date.now() },
		];
	}
	return { watch, beforeToolCall, correction };
}
