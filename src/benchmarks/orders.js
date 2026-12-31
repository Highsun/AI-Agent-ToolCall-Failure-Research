import { batch, inputs } from "./runner.js";
import { verifier } from "../orders/verify.js";
import { feedback, ledger, evaluate, system } from "../orders/tasks.js";
import fs from "node:fs";
const tasks = JSON.parse(
	fs.readFileSync(inputs + "orders.json", "utf8"),
).tasks;
const prompt = (t) =>
	"帮我对一下 " +
	t.order +
	" 这单。把商品含运费的总额（due）扣掉各笔付款的合计（paid），得到 gap。两边对得上就别开单，ticket 写 NONE。差一分也请登记，工单只要一张，告诉我编号。";
const jobs = tasks.flatMap((task, i) =>
	(i % 2 ? ["base", "guard"] : ["guard", "base"]).map((arm) => ({ task, arm })),
);
await batch(
	"orders",
	process.argv[2],
	{ prompt, system, feedback, verifier, ledger, evaluate, cap: 7 },
	jobs,
);
