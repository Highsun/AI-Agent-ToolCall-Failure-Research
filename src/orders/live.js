import http from "node:http";
import { spawn } from "node:child_process";
import fs from "node:fs";
import { randomUUID } from "node:crypto";
import { provider } from "../models/provider.js";
import { question } from "./tasks.js";

export function serve(trial, store) {
	const host = "127.0.0.1",
		nonce = randomUUID();
	let busy = false,
		origin;
	const server = http.createServer(async (req, res) => {
		res.setHeader("X-Content-Type-Options", "nosniff");
		res.setHeader("Cache-Control", "no-store");
		res.setHeader("X-Frame-Options", "DENY");
		res.setHeader("Referrer-Policy", "no-referrer");
		res.setHeader(
			"Content-Security-Policy",
			"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
		);
		if ("http://" + req.headers.host !== origin) {
			res.writeHead(403);
			return res.end();
		}
		if (req.url === "/" && req.method === "GET") {
			res.setHeader("Content-Type", "text/html; charset=utf-8");
			return res.end(
				fs.readFileSync("src/orders/live.html", "utf8").replace("TOKEN_HERE", nonce),
			);
		}
		if (
			req.url !== "/infer" ||
			req.method !== "POST" ||
			req.headers.origin !== origin ||
			req.headers["x-pi-lab"] !== nonce
		) {
			res.writeHead(403);
			return res.end();
		}
		if (busy) {
			res.writeHead(409);
			return res.end();
		}
		let request;
		try {
			let buf = "";
			req.setEncoding("utf8");
			for await (const chunk of req) {
				buf += chunk;
				if (buf.length > 3000) throw Error("length");
			}
			request = JSON.parse(buf);
			const { model, arm, order, due, paid, prompt, fault } = request;
			if (
				!["4", "8", "glm"].includes(model) ||
				!["base", "assist", "guard"].includes(arm) ||
				!["clean", "drop", "early", "late"].includes(fault) ||
				typeof order !== "string" ||
				!/^[A-Z][0-9]{3}$/.test(order) ||
				typeof prompt !== "string" ||
				prompt.length > 500 ||
				![due, paid].every((v) => Number.isInteger(v) && v >= 0 && v <= 9999999)
			)
				throw Error("input");
		} catch {
			res.writeHead(400);
			return res.end();
		}
		if (busy) {
			res.writeHead(409);
			return res.end();
		}
		busy = true;
		res.writeHead(200, {
			"Content-Type": "application/x-ndjson; charset=utf-8",
		});
		const send = (item) => {
			if (!res.destroyed) res.write(JSON.stringify(item) + "\n");
		};
		let engine;
		try {
			const { model, order, due, paid, prompt, fault, arm } = request;
			const t = {
				order,
				due,
				paid,
				prompt: prompt.trim() || question(order),
				fault,
			};
			const base =
				store + "live/" + model + "/" + Date.now() + "-" + order + "-" + arm;
			fs.mkdirSync(store + "live/" + model, { recursive: true });
			send({
				type: "status",
				message:
					model === "glm"
						? "正在连接智谱 GLM-4.5-Air"
						: "正在加载本地 Qwen3-" + model + "B",
			});
			engine = await provider(model);
			const out = await trial(engine, t, arm, base, model, send);
			send({
				type: "result",
				metrics: out.metrics,
				journal: out.journal,
				answer: out.answer,
				file: base + ".json",
			});
		} catch (e) {
			const msg = /^(GLM HTTP|GLM_API_KEY|GLM budget)/.test(e.message)
				? e.message
				: "模型未完成本次推理，请检查终端、网络与可用内存。";
			send({ type: "error", message: msg });
		} finally {
			engine?.close();
			busy = false;
			res.end();
		}
	});
	server.listen(0, host, () => {
		origin = "http://" + host + ":" + server.address().port;
		console.log("Pi Lab · " + origin + "　按 Ctrl+C 停止本机服务");
		if (!process.env.PI_NO_OPEN) spawn("/usr/bin/open", [origin]);
	});
}
