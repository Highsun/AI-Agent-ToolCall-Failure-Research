"""Select public one-message, flat parameter schemas. No reference answer used to filter."""

import collections
import json
import random
import re
from pathlib import Path

out = Path("fixtures/external")
root = Path("runtime/external")
rng = random.Random(20261214)
tasks = []
keys = {}
for category, n in [("simple", 20), ("multiple", 20), ("parallel", 10)]:
    raw = [
        json.loads(s) for s in (root / (category + "_.jsonl")).read_text().splitlines()
    ]
    labels = {
        s["id"]: s["ground_truth"]
        for s in map(
            json.loads,
            (root / (category + "_possible_answer.jsonl")).read_text().splitlines(),
        )
    }
    pools = collections.defaultdict(list)
    for r in raw:
        if (
            len(r["question"]) != 1
            or len(r["question"][0]) != 1
            or r["question"][0][0]["role"] != "user"
        ):
            continue
        functions = r["function"]
        if not all(
            re.fullmatch(
                r"(?:[A-Za-z]+_\d+_\w+|get_current_weather|set_volume|multiply|sum|play_song|play_artist|play_spotify_song|book_flight|get_movies|fetch_weather_data|get_latest_carbon_intensity)",
                f["name"],
            )
            for f in functions
        ):
            continue
        if any(
            re.search(r"Payment|Service|Contact|Bank|Doctor|Health|Transfer", f["name"])
            for f in functions
        ):
            continue
        if len(json.dumps(r)) > 5600 or (
            category != "parallel" and not functions[0]["parameters"]["required"]
        ):
            continue
        if any(
            p["type"] not in ["integer", "boolean", "string", "float", "number"]
            for f in functions
            for p in f["parameters"]["properties"].values()
        ):
            continue
        pools[functions[0]["name"]].append(r)
    print(category, len(raw), sum(map(len, pools.values())), len(pools))
    for pool in pools.values():
        rng.shuffle(pool)
    chosen = []
    while len(chosen) < n and any(pools.values()):
        names = sorted(pools)
        rng.shuffle(names)
        for name in names:
            if pools[name] and len(chosen) < n:
                chosen.append(pools[name].pop())
    for r in chosen:
        for f in r["function"]:
            p = f["parameters"]
            p["type"] = "object"
            p["additionalProperties"] = False
            for x in p["properties"].values():
                if x["type"] == "float":
                    x["type"] = "number"
                if x.get("default") == "" and x["type"] != "string":
                    x.pop("default", None)
            f["name"] = f["name"].replace(".", "_")
        q = r["question"][0][0]["content"]
        print(r["id"], q[:150], ",".join(f["name"] for f in r["function"])[:100])
        tasks.append(
            {
                "order": r["id"],
                "category": category,
                "text": q,
                "functions": r["function"],
            }
        )
        keys[r["id"]] = labels[r["id"]]
(out / "questions.json").write_text(json.dumps(tasks, ensure_ascii=False, indent=1))
(out / "references.json").write_text(json.dumps(keys, ensure_ascii=False, indent=1))
