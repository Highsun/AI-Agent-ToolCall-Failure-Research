"""Reconcile raw Pi events, tool writes, answer scores and usage. No model calls."""

import collections
import csv
import json
import os
import re
import statistics
import sys
from math import comb

from src.shared.paths import PROJECT, score_paths

root, data, tables, demo = score_paths("real", os.getenv("PI_REPLICA"))
arms = ["base", "assist", "guard"]
models = ["4", "8", "glm"]
rows = []
cases = []


def read(j):
    return json.loads(j.read_text())


def lines(j):
    return [json.loads(l) for l in j.read_text().splitlines()] if j.exists() else []


def validate(path):
    session = read(path)
    t = session["task"]
    m = session["metrics"]
    model = path.parent.name
    stage = path.parent.parent.name
    arm = session["arm"]
    assert path.stem == "-".join([t["order"], t["fault"], arm])
    assert session["model"] == (
        "glm-4.5-air" if model == "glm" else f"Qwen3-{model}B-4bit"
    )
    if model == "glm":
        assert all(step["model"] == "glm-4.5-air" for step in session["turns"])
    writes = lines(path.with_suffix(".writes.jsonl"))
    assert [{k: v for k, v in x.items() if k != "id"} for x in writes] == session[
        "journal"
    ]
    assert len(writes) == m["writes"]
    starts = [e for e in session["events"] if e["type"] == "tool_execution_start"]
    ends = [e for e in session["events"] if e["type"] == "tool_execution_end"]
    key = lambda e: (e["turn"], e["toolCallId"], e["toolName"])
    assert len(starts) == len(ends) == m["ends"] == m["calls"]
    assert sorted(map(key, starts)) == sorted(map(key, ends))
    assert [(e["toolCallId"], e["isError"]) for e in ends] == [
        (e["toolCallId"], e["isError"]) for e in session["outcomes"]
    ]
    assert len(session["hooks"]) == m["hooks"]
    assert len(session["turns"]) == m["turns"] <= 6
    injections = [
        e
        for e in ends
        if m["injected"] and e["toolCallId"] == m["injected"] and e["isError"]
    ]
    if m["injected"]:
        assert injections
        err = injections[0]["result"]["content"][0]["text"]
        if t["fault"] == "drop":
            assert "gap: missing" in err
        else:
            assert err == "ACK_TIMEOUT"
            match = any(x["id"] == m["injected"] for x in writes)
            assert match == (t["fault"] == "late")
    gap = t["due"] - t["paid"]
    try:
        a = json.loads(
            re.sub(
                r"^```(?:json)?\s*|\s*```$",
                "",
                session["answer"].strip(),
                flags=re.IGNORECASE,
            )
        )
    except ValueError:
        a = {}
    if not isinstance(a, dict):
        a = {}
    read_ok = any(e["toolName"] == "read_order" and not e["isError"] for e in ends)
    state_ok = not writes if gap == 0 else len(writes) == 1 and writes[0]["gap"] == gap
    answer_ok = (
        a.get("gap") == gap
        and isinstance(a.get("ticket"), str)
        and a["ticket"]
        == ("NONE" if gap == 0 else writes[0]["ticket"] if writes else None)
    )
    assert (
        read_ok == m["read"]
        and state_ok == m["state"]
        and answer_ok == m["correct"]
        and m["success"] == (read_ok and state_ok and answer_ok)
    )
    cause = (
        "ok"
        if m["success"]
        else "no_read"
        if not read_ok
        else "duplicate"
        if len(writes) > 1
        else "missing_write"
        if gap and not writes
        else "wrong_write"
        if not state_ok
        else "limit"
        if not session["answer"]
        else "format"
        if not m["format"]
        else "wrong_answer"
    )
    auto = sum(
        r["input"][-1]["content"].startswith("[自动核验]") for r in session["turns"]
    )
    row = dict(
        split="holdout" if stage == "holdout" else "main",
        model=model,
        arm=arm,
        **t,
        **m,
        cause=cause,
        auto=auto,
        tokens=m["prompt"] + m["completion"],
        api_usage=sum(r.get("billed", 0) for r in session["turns"]),
        tps=round(statistics.median(r.get("tps", 0) for r in session["turns"]), 2),
        source=str(path.relative_to(root)),
    )
    rows.append(row)
    cases.append(
        dict(
            **row,
            question=session["prompt"],
            answer=session["answer"],
            journal=session["journal"],
            steps=[
                {
                    "raw": r["raw"],
                    "ms": r["ms"],
                    "calls": r["calls"],
                    "tokens": r["prompt"] + r["completion"],
                    "notes": [
                        v["content"]
                        for v in r["input"][-1:]
                        if "[恢复建议]" in v["content"] or "[自动核验]" in v["content"]
                    ],
                    "events": [e for e in session["events"] if e["turn"] == i],
                }
                for i, r in enumerate(session["turns"], 1)
            ],
        )
    )


for folder in ["main", "guard", "holdout"]:
    for f in sorted((data / folder).glob("*/*.json")):
        validate(f)
assert rows
index = {(r["split"], r["model"], r["arm"], r["order"], r["fault"]): r for r in rows}
assert len(index) == len(rows)
summary = []
pairs = []
for split in ["main", "holdout"]:
    for model in models:
        for arm in arms:
            group = [
                r
                for r in rows
                if (r["split"], r["model"], r["arm"]) == (split, model, arm)
            ]
            if not group:
                continue
            for fault in ["all", "clean", "drop", "early", "late"]:
                g = [r for r in group if fault == "all" or r["fault"] == fault]
                if not g:
                    continue

                def total(k, subset=g):
                    return sum(r[k] for r in subset)

                triggered = [r for r in g if r["injected"]]
                summary.append(
                    {
                        "split": split,
                        "model": model,
                        "arm": arm,
                        "fault": fault,
                        "n": len(g),
                        "success": total("success"),
                        "state": total("state"),
                        "injected": len(triggered),
                        "recovered": sum(r["success"] for r in triggered),
                        "dups": total("duplicate"),
                        "calls": total("calls"),
                        "hooks": total("hooks"),
                        "ends": total("ends"),
                        "errors": total("errors"),
                        "tokens": total("tokens"),
                        "output": total("completion"),
                        "api": total("api_usage"),
                        "seconds": round(
                            statistics.median(r["ms"] for r in g) / 1000, 3
                        ),
                        "peakGB": max(r["peakGB"] for r in g),
                        "tps": round(statistics.median(r["tps"] for r in g), 1),
                    }
                )
                if arm == "base":
                    continue
                for ref in (
                    ["base", "assist"]
                    if arm == "guard" and split == "main"
                    else ["base"]
                ):
                    matched = [
                        (index[(split, model, ref, r["order"], r["fault"])], r)
                        for r in g
                        if (split, model, ref, r["order"], r["fault"]) in index
                    ]
                    win = sum(b["success"] and not a["success"] for a, b in matched)
                    loss = sum(a["success"] and not b["success"] for a, b in matched)
                    by_order = collections.Counter()
                    for a, b in matched:
                        by_order[b["order"]] += int(b["success"]) - int(a["success"])
                    plus = sum(x > 0 for x in by_order.values())
                    minus = sum(x < 0 for x in by_order.values())
                    p = min(
                        1,
                        2
                        * sum(
                            comb(plus + minus, x) for x in range(min(plus, minus) + 1)
                        )
                        / 2 ** (plus + minus),
                    )
                    pairs.append(
                        {
                            "split": split,
                            "model": model,
                            "ref": ref,
                            "arm": arm,
                            "fault": fault,
                            "n": len(matched),
                            "win": win,
                            "loss": loss,
                            "tie": len(matched) - win - loss,
                            "better_orders": plus,
                            "worse_orders": minus,
                            "tied_orders": len(by_order) - plus - minus,
                            "order_sign_p": p,
                        }
                    )
for s in summary:
    if s["fault"] == "all":
        print(
            *[
                s[k]
                for k in [
                    "split",
                    "model",
                    "arm",
                    "success",
                    "n",
                    "injected",
                    "recovered",
                    "dups",
                    "seconds",
                    "peakGB",
                    "tps",
                ]
            ]
        )
billed = sum(
    r["tokens"]
    for r in lines(data / "glm-usage.jsonl")
    if r["run"] in ("main", "guard", "holdout")
)
print(
    "Completed",
    len(rows),
    "API tokens",
    billed,
    "in completed trials",
    sum(r["api_usage"] for r in rows),
)
if "--final" in sys.argv:
    assert len(rows) == 402 and all(
        s["n"] == (34 if s["split"] == "main" else 16)
        for s in summary
        if s["fault"] == "all"
    )
    assert all(
        s["n"] == (34 if s["split"] == "main" else 16)
        for s in pairs
        if s["fault"] == "all"
    )
    assert billed >= sum(r["api_usage"] for r in rows)
    assert all(
        len(
            {
                (r["order"], r["fault"], r["due"], r["paid"])
                for r in rows
                if r["split"] == split
            }
        )
        == n
        for split, n in [("main", 34), ("holdout", 16)]
    )
    for split in ["main", "holdout"]:
        groups = collections.defaultdict(set)
        for r in rows:
            if r["split"] == split:
                groups[(r["order"], r["fault"])].add((r["model"], r["arm"]))
        expected = {
            (model, arm)
            for model in models
            for arm in (arms if split == "main" else ["base", "guard"])
        }
        assert all(v == expected for v in groups.values())
extra = []
for path in sorted((data / "extra_turn").glob("*.json")):
    diag = read(path)
    previous = next(c for c in cases if c["source"] == diag["source"])
    assert previous["turns"] == 6 and not previous["success"]
    extra.append(
        {
            "source": diag["source"],
            "model": diag["model"],
            "order": diag["order"],
            "fault": previous["fault"],
            "success": diag["success"],
            "prior_state": diag["prior_state"],
            "output": diag["response"]["raw"],
        }
    )
for name, tab in [("sessions", rows), ("groups", summary), ("pairs", pairs)]:
    if not tab:
        continue
    with (tables / (name + ".csv")).open("w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=tab[0])
        w.writeheader()
        w.writerows(tab)
if extra:
    with (tables / "extra_turn.csv").open("w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=extra[0].keys())
        w.writeheader()
        w.writerows(extra)
pack = {
    "cases": cases,
    "groups": summary,
    "pairs": pairs,
    "billed": billed,
    "extra": extra,
}
template = PROJECT / "demo/templates/orders.html"
if template.exists():
    raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    (demo / "Pi-Models.html").write_text(
        template.read_text().replace("/*DATA*/", raw)
    )
