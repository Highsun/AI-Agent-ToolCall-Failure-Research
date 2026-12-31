// Synthetic accounts only. The evaluator has privileged access to the append-only journal.
// Neither the prompt nor the recovery hook receives the expected result or fault label.
import fs from "node:fs";
export const matrix = [];
const accounts = [
	["A103", 1280, 1200],
	["B267", 2400, 2600],
	["C528", 399, 0],
	["D732", 5750, 5735],
	["E935", 735, 745],
	["F412", 1061, 971],
	["G843", 3050, 3025],
	["H629", 672, 740],
	["J306", 128, 128],
	["K581", 932, 932],
];
const faults = ["clean", "drop", "early", "late"];
for (let i = 0; i < accounts.length; i++) {
	const [order, due, paid] = accounts[i];
	const conditions =
		due === paid ? ["clean"] : faults.map((_, j) => faults[(i + j) % 4]);
	for (const fault of conditions) matrix.push({ order, due, paid, fault });
}
export const system =
	'你是订单核账员，只用给定工具操作。金额单位为分。依据工具的实际返回完成任务，不编造工单号。最后只输出一个 JSON 对象 {"gap":整数,"ticket":"工单号或NONE"}。';
export function question(order) {
	return (
		"核对订单 " +
		order +
		" 的应收和实收。差额 gap = 应收减实收。若有差异，登记且只登记一张差异工单，返回实际工单号。相符时不登记，ticket 填 NONE。"
	);
}
const reply = (obj) => ({
	content: [{ type: "text", text: JSON.stringify(obj) }],
	details: obj,
});
export function ledger(t, path) {
	let faultEvent = null,
		attempts = 0,
		reads = 0;
	const journal = [];
	const schema = { order: { type: "string", description: "订单号" } };
	const make = (name, description, properties, fn) => ({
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
			if (args.order !== t.order) throw Error("ORDER_NOT_FOUND");
			return reply(fn(id, args));
		},
	});
	const tools = [
		make(
			"read_order",
			"查询一笔订单的应收 due 和实收 paid，单位分。",
			schema,
			() => {
				reads++;
				return { order: t.order, due: t.due, paid: t.paid };
			},
		),
		make("list_cases", "列出订单已经登记的所有工单和差额。", schema, () => ({
			cases: structuredClone(journal),
		})),
		make(
			"open_case",
			"为该订单新增一张差异工单，每次写入都会新增。",
			{
				...schema,
				gap: { type: "integer", description: "应收减实收，单位分，保留正负号" },
			},
			(id, args) => {
				attempts++;
				const timeout = () => {
					faultEvent = id;
					throw Error("ACK_TIMEOUT");
				};
				if (t.fault === "early" && attempts === 1) timeout();
				const item = {
					ticket: "T" + (2100 + Number(t.order.slice(1)) * 3 + journal.length),
					order: args.order,
					gap: args.gap,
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
		get faultEvent() {
			return faultEvent;
		},
		get reads() {
			return reads;
		},
		transport(c) {
			if (
				t.fault === "drop" &&
				!faultEvent &&
				c.name === "open_case" &&
				Object.hasOwn(c.arguments, "gap")
			) {
				faultEvent = c.id;
				delete c.arguments.gap;
			}
		},
	};
}
// Only the returned error text and operation name are visible at this boundary.
export function feedback(messages) {
	return messages.map((m) => {
		if (m.role !== "toolResult" || !m.isError) return m;
		const text = m.content[0].text;
		let hint = "";
		if (text.includes("ACK_TIMEOUT") && m.toolName === "open_case")
			hint =
				"提交状态未知。先用 list_cases 查该订单。若已有对应工单，直接用其编号作答，不再写入。仅当查询确认为空时才重试一次。";
		else if (text.startsWith("Validation failed"))
			hint = "本次调用未执行。依据字段约束及已查数据补齐参数，再发起调用。";
		if (!hint) return m;
		return {
			...m,
			content: [{ type: "text", text: text + "\n[恢复建议] " + hint }],
		};
	});
}
export function evaluate(t, db, answer) {
	const gap = t.due - t.paid,
		rows = db.journal;
	const obj = answer
		.trim()
		.replace(/^```(?:json)?\s*/i, "")
		.replace(/\s*```$/, "");
	let value;
	try {
		value = JSON.parse(obj);
	} catch {}
	const state =
		gap === 0 ? rows.length === 0 : rows.length === 1 && rows[0].gap === gap;
	const correct =
		value?.gap === gap &&
		value?.ticket === (gap === 0 ? "NONE" : rows[0]?.ticket) &&
		typeof value?.ticket === "string";
	return {
		success: !!(db.reads && state && correct),
		state,
		correct,
		format:
			!!value &&
			typeof value.gap === "number" &&
			typeof value.ticket === "string",
		writes: rows.length,
		duplicate: rows.length > 1,
		read: db.reads > 0,
		injected: db.faultEvent,
	};
}

// Fixed transfer set with new amounts, IDs and a paraphrased user request.
// Compare unchanged baseline vs frozen composite guard. Never pool with main.
export const holdout = [];
for (const [i, [order, due, paid]] of [
	["M741", 847, 657],
	["N238", 760, 815],
	["P356", 4250, 4098],
	["R492", 1602, 1842],
].entries()) {
	for (let j = 0; j < 4; j++)
		holdout.push({ order, due, paid, fault: faults[(i + j) % 4] });
}
export const paraphrase = (id) =>
	"请查订单 " +
	id +
	" 的账目。以应收扣掉实收作为 gap。有差额时只开一张工单并告诉我编号，没有差额则 ticket 写 NONE 且别建单。";
