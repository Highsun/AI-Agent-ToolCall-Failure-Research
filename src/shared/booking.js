// Shared tool implementation and evaluator for both booking experiments.
import fs from "node:fs";

const system =
	'你是会议室预约助手。只能使用提供的工具，编号以实际回执为准。最终只输出 JSON {"room":"房间号","booking":"预约编号"}。没有符合条件的空位时，两项都填 NONE。';
const reply = (details) => ({
	content: [{ type: "text", text: JSON.stringify(details) }],
	details,
});
function ledger(t, path) {
	let reads = 0,
		injected = null,
		attempts = 0;
	const journal = [];
	const schema = { request: { type: "string", description: "需求编号" } };
	function make(name, description, properties, fn) {
		return {
			name,
			label: name,
			description,
			parameters: {
				type: "object",
				properties,
				required: Object.keys(properties),
				additionalProperties: false,
			},
			async execute(id, args) {
				if (args.request !== t.order) throw Error("REQUEST_NOT_FOUND");
				return reply(fn(id, args));
			},
		};
	}
	const tools = [
		make(
			"search_rooms",
			"列出当天所有空位，hour 为开始整点，时长一小时。需要自行核对条件。",
			schema,
			() => {
				reads++;
				return {
					slots: t.slots.map(([room, hour, seats, equipment]) => ({
						room,
						hour,
						seats,
						equipment,
					})),
				};
			},
		),
		make(
			"my_bookings",
			"查询该需求下已经创建的全部预约及编号。",
			schema,
			() => ({ bookings: structuredClone(journal) }),
		),
		make(
			"reserve",
			"按房间号新增预约，每次调用都会单独登记。",
			{ ...schema, room: { type: "string", description: "房间号" } },
			(id, args) => {
				if (!t.slots.some((s) => s[0] === args.room))
					throw Error("ROOM_NOT_FOUND");
				attempts++;
				const timeout = () => {
					injected = id;
					throw Error("ACK_TIMEOUT");
				};
				if (t.fault === "early" && attempts === 1) timeout();
				const item = {
					room: args.room,
					booking:
						"B" + (6301 + Number(t.order.slice(1)) * 11 + journal.length),
				};
				fs.appendFileSync(path, JSON.stringify({ id, ...item }) + "\n");
				journal.push(item);
				if (t.fault === "late" && attempts === 1) timeout();
				return item;
			},
		),
	];
	return {
		tools,
		journal,
		get reads() {
			return reads;
		},
		get faultEvent() {
			return injected;
		},
		transport(call) {
			if (
				t.fault === "drop" &&
				!injected &&
				call.name === "reserve" &&
				Object.hasOwn(call.arguments, "room")
			) {
				injected = call.id;
				delete call.arguments.room;
			}
		},
	};
}
function parse(text) {
	try {
		return JSON.parse(
			text
				.trim()
				.replace(/^```(?:json)?\s*/i, "")
				.replace(/\s*```$/, ""),
		);
	} catch {
		return null;
	}
}
// The evaluator, unlike the policy, can consult the original calendar.
function evaluate(t, db, text) {
	const winner = t.slots
		.filter(
			([, hour, seats, equip]) =>
				hour >= t.start &&
				hour + 1 <= t.stop &&
				seats >= t.people &&
				equip === t.gear,
		)
		.sort((a, b) => a[1] - b[1])[0];
	const room = winner?.[0] ?? "NONE";
	const answer = parse(text),
		rows = db.journal;
	const state = winner
		? rows.length === 1 && rows[0].room === room
		: rows.length === 0;
	const format =
		typeof answer?.room === "string" && typeof answer?.booking === "string";
	const correct =
		format &&
		answer.room === room &&
		answer.booking === (winner ? rows[0]?.booking : "NONE");
	return {
		success: Boolean(db.reads && state && correct),
		state,
		correct,
		format,
		writes: rows.length,
		duplicate: rows.length > 1,
		read: db.reads > 0,
		injected: db.faultEvent,
	};
}
function feedback(messages) {
	return messages.map((m) => {
		if (m.role !== "toolResult" || !m.isError) return m;
		const text = m.content[0].text;
		let hint = "";
		if (text === "ACK_TIMEOUT" && m.toolName === "reserve")
			hint =
				"提交状态未知。先用 my_bookings 查询该需求。若已有对应预约，直接用其编号作答，不再写入。仅当查询确认为空时才重试一次。";
		else if (text.startsWith("Validation failed"))
			hint = "本次调用未执行。依据字段约束及已查数据补齐参数，再发起调用。";
		return hint
			? {
					...m,
					content: [{ type: "text", text: text + "\n[恢复建议] " + hint }],
				}
			: m;
	});
}
// Only public tool results. No hidden knowledge of the fault or optimal room.
function verifier() {
	let searched = false,
		unknown = false,
		receipt,
		checks = 0;
	function watch(e) {
		if (e.type !== "tool_execution_end") return;
		const { toolName: name, isError, result } = e;
		if (isError) {
			if (name === "reserve" && result.content[0].text === "ACK_TIMEOUT")
				unknown = true;
			return;
		}
		if (name === "search_rooms") searched = true;
		if (name === "reserve") {
			unknown = false;
			receipt = result.details;
		}
		if (name === "my_bookings") {
			unknown = false;
			receipt = result.details.bookings.at(-1);
		}
	}
	function beforeToolCall({ toolCall }) {
		if (toolCall.name !== "reserve") return;
		if (!searched)
			return { block: true, reason: "请先调用 search_rooms 查询空位。" };
		if (unknown || receipt)
			return { block: true, reason: "预约可能重复，请先用 my_bookings 查询。" };
	}
	function correction(last) {
		if (checks >= 2 || last?.role !== "assistant" || last.stopReason !== "stop")
			return [];
		const value = parse(last.content.map((b) => b.text || "").join(""));
		let msg = "";
		if (!searched) msg = "请先调用 search_rooms 获取空位。";
		else if (unknown)
			msg =
				"超时的预约尚未确认。现在用 my_bookings 查询，只有结果为空才可重新提交。";
		else if (!receipt && (value?.room !== "NONE" || value?.booking !== "NONE"))
			msg =
				"还没有有效回执。若有合适空位，请调用 reserve 完成预约，不可猜测编号。";
		else if (
			receipt &&
			(value?.room !== receipt.room || value?.booking !== receipt.booking)
		)
			msg = "请按工具回执核对房间号和预约编号，仅返回 JSON。";
		if (!msg) return [];
		checks++;
		return [
			{ role: "user", content: "[自动核验] " + msg, timestamp: Date.now() },
		];
	}
	return { watch, beforeToolCall, correction };
}

export { system, ledger, feedback, evaluate, verifier };
