import { profiles, original } from "./calendar.js";
// Synthetic challenge set fixed before extraction. Only the prompt goes to the parser.
const texts = [
	[
		"五位同事要放投影，早九点以后可以开始，下午一点前（含一点）得结束。",
		"09:00–13:00，五个人用，有投影仪就行。",
		"得能投屏演示。算上我一共5位，上午九点起有空，最迟13点散会。",
	],
	[
		"从下午两点到傍晚六点，七个人，得能开视频会。",
		"接远程视频，14:00 起能到，18:00 之前结束，预留 7 个座。",
		"我们六个再加我本人，需要视频设备。最早下午二点开始，最晚下午六点散会。",
	],
	[
		"十点到下午两点之间要块白板，三位参会。",
		"参会人数3，设备白板，时段10:00—14:00。",
		"需要能写字的白板，两名同学和我。上午十点起可以来，下午两点必须结束。",
	],
	[
		"九个人要开视频会议，上午九点到中午十二点之间安排。",
		"09:00 至 12:00 有空，9 人，视频设备。",
		"八名来宾加我一位。中午十二点前散会，早上九点才能到，记得要能视频连线。",
	],
	[
		"下午一点到五点之间，六个人看投影演示。",
		"投影仪要有，座位至少6个，时间13:00至17:00。",
		"五个同学和我准备放幻灯片，需要投影。17点前结束，13点以后能开始。",
	],
];
const unclear = [
	"有投影就行，九点到中午。",
	"五个人，白板，早点约上。",
	"下午一点到四点，七个人，设备还没定。",
	"十点到十二点，视频，会来三个人或八个人，人数待定。",
	"六人，用白板，几点结束我再确认，早上九点能来。",
];
export const records = [];
for (const [
	i,
	[_id, people, equipment, start, stop, slots],
] of profiles.entries()) {
	const gold = { people, equipment, start, stop };
	for (const [j, body] of [...texts[i], null, unclear[i]].entries()) {
		const order = "S" + (101 + 5 * i + j);
		const task = {
			order,
			people,
			gear: equipment,
			start,
			stop,
			slots,
			fault: "clean",
		};
		const text =
			j === 3
				? original(task)
				: "需求 " +
					order +
					"。" +
					body +
					" 开一小时。先查空位，订符合条件且最早的那一间，只订一次。没有就不订。";
		records.push({
			task,
			text,
			gold: j === 4 ? null : gold,
			kind: ["中文", "简写", "改述", "原模板", "信息不足"][j],
		});
	}
}
