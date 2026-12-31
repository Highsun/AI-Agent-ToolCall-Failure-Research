"""Fetch public data only. Run from code/. Original logs never enter the model."""

import base64
import concurrent.futures
import json
import subprocess
from pathlib import Path

root = Path("runtime/external")
root.mkdir(parents=True, exist_ok=True)
rev = "6ea57973c7a6097fd7c5915698c54c17c5b1b6c8"
hf = "26d873c4774c19038b3bfe53acf5931bf5d5798f"
repo = "https://api.github.com/repos/ShishirPatil/gorilla"
path = "/berkeley-function-call-leaderboard/bfcl_eval/data"


def get(url):
    return subprocess.check_output(
        ["curl", "-fsSL", "--max-time", "150", "--retry", "2", url]
    )


def load(sub):
    src = root / ("keys.json" if sub else "questions.json")
    if not src.exists():
        src.write_bytes(get(repo + "/contents" + path + sub + "?ref=" + rev))
    for row in json.loads(src.read_text()):
        for cat in ["simple", "multiple", "parallel"]:
            if row["name"] != "BFCL_v4_live_" + cat + ".json":
                continue
            out = root / (cat + "_" + sub.strip("/") + ".jsonl")
            if out.exists() and out.stat().st_size == row["size"]:
                continue
            b = base64.b64decode(json.loads(get(row["git_url"]))["content"])
            assert len(b) == row["size"]
            out.write_bytes(b)
            print(out, len(b), flush=True)


def other():
    for i in ["00000", "00252", "00504", "olist"]:
        dest = root / ("olist.zip" if i == "olist" else i + ".parquet")
        url = (
            "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"
            if i == "olist"
            else f"https://hf-mirror.com/datasets/risenlab/agentlogs/resolve/{hf}/agent_session_logs/part_{i}_of_00505.parquet"
        )
        if not dest.exists():
            dest.write_bytes(get(url))


with concurrent.futures.ThreadPoolExecutor(3) as pool:
    work = [pool.submit(load, s) for s in ["/possible_answer", ""]] + [
        pool.submit(other)
    ]
    for future in work:
        future.result()
