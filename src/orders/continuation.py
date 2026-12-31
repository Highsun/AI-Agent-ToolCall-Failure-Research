"""Diagnostic only. Ask for one more generation after a sixth-turn tool result.
No new writes or tool executions. No modification to the main benchmark.
"""

import json
import os
import re
import subprocess
from pathlib import Path

project = Path(__file__).resolve().parents[2]
batch = os.getenv("PI_REPLICA", "")
if batch and not re.fullmatch(r"run-[0-9]{8}-[0-9]{6}", batch):
    raise ValueError("Invalid batch name")
root = project / "outputs" / ("runs/" + batch if batch else "manual")
base = root / "trace/real"
if not base.is_dir():
    raise SystemExit(f"Missing orders input: {base}")
dest = base / "extra_turn"
dest.mkdir(exist_ok=True)
for size in ["4", "8"]:
    jobs = []
    for stage in ["main", "guard"]:
        for p in sorted((base / stage / size).glob("*.json")):
            d = json.loads(p.read_text())
            if len(d["turns"]) == 6 and d["turns"][-1]["calls"]:
                jobs.append((d, p))
    if not jobs:
        continue
    with subprocess.Popen(
        [str(project / "runtime/llm-venv/bin/python"), str(project / "src/models/worker.py"), size],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        assert json.loads(child.stdout.readline())["ready"]
        for d, p in jobs:
            turn = d["turns"][-1]
            start = [
                e
                for e in d["events"]
                if e["turn"] == 6 and e["type"] == "tool_execution_start"
            ]
            end = [
                e
                for e in d["events"]
                if e["turn"] == 6 and e["type"] == "tool_execution_end"
            ]
            assert len(start) == len(end) == 1 and not end[0]["isError"]
            call = start[0]
            message = {
                "role": "assistant",
                "content": re.sub(
                    r"<tool_call>.*?</tool_call>", "", turn["raw"], flags=re.DOTALL
                ).strip(),
                "tool_calls": [
                    {
                        "id": call["toolCallId"],
                        "type": "function",
                        "function": {
                            "name": call["toolName"],
                            "arguments": json.dumps(
                                call["args"], ensure_ascii=False, separators=(",", ":")
                            ),
                        },
                    }
                ],
            }
            receipt = {
                "role": "tool",
                "tool_call_id": call["toolCallId"],
                "content": end[0]["result"]["content"][0]["text"],
            }
            request = {
                "messages": turn["input"] + [message, receipt],
                "tools": d["tools"],
                "max_tokens": 192,
            }
            print(json.dumps(request), file=child.stdin, flush=True)
            result = json.loads(child.stdout.readline())
            try:
                answer = json.loads(
                    re.sub(
                        r"^```(?:json)?\s*|\s*```$",
                        "",
                        result["raw"].strip(),
                        flags=re.IGNORECASE,
                    )
                )
            except ValueError:
                answer = {}
            t = d["task"]
            ok = bool(
                d["metrics"]["state"]
                and d["metrics"]["read"]
                and d["journal"]
                and isinstance(answer, dict)
                and answer.get("gap") == t["due"] - t["paid"]
                and answer.get("ticket") == d["journal"][0]["ticket"]
                and result["finish"] == "stop"
            )
            output = {
                "source": str(p.relative_to(root)),
                "order": t["order"],
                "model": size,
                "success": ok,
                "prior_state": d["metrics"]["state"],
                "request": request,
                "response": result,
            }
            (dest / (size + "-" + p.name)).write_text(
                json.dumps(output, ensure_ascii=False, indent=2)
            )
            print(size, p.stem, "after seventh generation", ok, flush=True)
        child.stdin.close()
