"""Audit experiment units, replay boundaries and outcomes from independent data files."""

import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from statistics import median

from src.shared.paths import PROJECT, score_paths

root, out, tables, demo = score_paths("next", os.getenv("PI_FOLLOWUP"))
strict = "--final" in sys.argv


def read(p):
    return json.loads(p.read_text())


def lines(p):
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def write(name, table):
    if not table:
        return
    with (tables / (name + ".csv")).open("w", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)


def parse(s):
    try:
        v = json.loads(
            re.sub(r"^```(?:json)?\s*|\s*```$", "", s.strip(), flags=re.IGNORECASE)
        )
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def expected(t):
    if "slots" not in t:
        return t["due"] - t["paid"]
    possible = []
    for room, hour, capacity, gear in t["slots"]:
        if gear != t["gear"] or capacity < t["people"]:
            continue
        if not t["start"] <= hour < t["stop"]:
            continue
        possible.append((hour, room))
    return min(possible)[1] if possible else "NONE"


def reason(t, room):
    for name, hour, capacity, e in t["slots"]:
        if room != name:
            continue
        if capacity < t["people"]:
            return "capacity"
        if e != t["gear"]:
            return "equipment"
        if hour < t["start"] or hour >= t["stop"]:
            return "time"
        if room != expected(t):
            return "later"
        return ""
    return "unknown"


def score(task, read_ok, journal, answer):
    target = expected(task)
    rooms = "slots" in task
    obj = parse(answer)
    field, key = ("room", "booking") if rooms else ("gap", "ticket")
    necessary = target != "NONE" if rooms else target != 0
    state = (
        (len(journal) == 1 and journal[0][field] == target)
        if necessary
        else not journal
    )
    correct = bool(
        obj.get(field) == target
        and isinstance(obj.get(key), str)
        and obj[key]
        == ("NONE" if not necessary else journal[0][key] if journal else None)
    )
    return state, correct, read_ok and state and correct


usage = lines(out / "glm-usage.jsonl")
billed = Counter((r["trial"], r["turn"], r["tokens"]) for r in usage)
seen_usage = Counter()
traces = {}
rows = []
index = {}
old = root / "trace/real"


def register(p, exp, rep, prior=False):
    d = read(p)
    task = d["task"]
    tag = task["order"]
    fault = task["fault"]
    arm = d["arm"]
    model = p.parent.name
    m = d["metrics"]
    room = exp in ["rooms", "fork"]
    assert room == ("slots" in task)
    assert d["model"] == ("glm-4.5-air" if model == "glm" else f"Qwen3-{model}B-4bit")
    cap = d.get("cap", 6)
    assert cap == (6 if prior or exp == "repeat" else 8)
    if not prior:
        assert d["run"] == exp and d["replicate"] == rep
    writes = lines(p.with_suffix(".writes.jsonl"))
    journal = [{k: v for k, v in w.items() if k != "id"} for w in writes]
    assert journal == d["journal"] and len(writes) == m["writes"]
    events = d["events"]
    starts = [e for e in events if e["type"] == "tool_execution_start"]
    ends = [e for e in events if e["type"] == "tool_execution_end"]
    ident = lambda e: (e["turn"], e["toolCallId"], e["toolName"])
    assert sorted(map(ident, starts)) == sorted(map(ident, ends))
    assert len(starts) == len(ends) == m["ends"] == m["calls"] == len(d["outcomes"])
    assert len(d["hooks"]) == m["hooks"]
    readname = "search_rooms" if room else "read_order"
    read_ok = any(e["toolName"] == readname and not e["isError"] for e in ends)
    assert read_ok == m["read"]
    if m["injected"]:
        injected = [
            e for e in ends if e["toolCallId"] == m["injected"] and e["isError"]
        ]
        assert injected
        err = injected[0]["result"]["content"][0]["text"]
        if fault == "drop":
            assert ("room: missing" if room else "gap: missing") in err
        else:
            assert fault in ["early", "late"] and err == "ACK_TIMEOUT"
            assert any(w["id"] == m["injected"] for w in writes) == (fault == "late")
    state, correct, ok = score(task, read_ok, journal, d["answer"])
    assert (state, correct, ok) == (m["state"], m["correct"], m["success"]), p
    turns = d["turns"]
    assert len(turns) == m["turns"] <= cap
    fresh = [r for r in turns if not r.get("replay")]
    blocked = [
        e
        for e in ends
        if e["isError"] and "CONSTRAINT:" in e["result"]["content"][0]["text"]
    ]
    if exp == "fork":
        origin = read(root / d["parent"])
        shared = d["shared"]
        assert shared == len(turns) - len(fresh) and shared > 0
        assert bool(blocked) == d["diverted"]
        if blocked:
            assert blocked[0]["turn"] == shared
        else:
            assert (
                not fresh
                and origin["answer"] == d["answer"]
                and origin["journal"] == journal
            )
        assert origin["task"] == task and origin["tools"] == d["tools"]
        for a, b in zip(origin["turns"][:shared], turns[:shared], strict=True):
            assert (
                a["input"] == b["input"]
                and a["raw"] == b["raw"]
                and a["calls"] == b["calls"]
            )
    if model == "glm":
        for i, r in enumerate(turns, 1):
            assert r["model"] == "glm-4.5-air"
            if not prior and not r.get("replay"):
                seen_usage[
                    (str(p.relative_to(root).with_suffix("")), i, r["billed"])
                ] += 1
    miss = [
        reason(task, x["room"]) for x in journal if room and x["room"] != expected(task)
    ]
    why = (
        "ok"
        if ok
        else "no_read"
        if not read_ok
        else "duplicate"
        if len(journal) > 1
        else miss[0]
        if miss
        else "no_write"
        if not state and not journal
        else "wrong_write"
        if not state
        else "limit"
        if not d["answer"]
        else "answer"
    )
    cost = m["prompt"] + m["completion"]
    split = ("new" if tag[0] in "MNPR" else "original") if exp == "budget" else "all"
    source = str(p.relative_to(root))
    row = {
        "exp": exp,
        "model": model,
        "arm": arm,
        "rep": rep,
        "order": tag,
        "fault": fault,
        "split": split,
        "prior": prior,
        "cap": cap,
        "success": ok,
        "state": state,
        "answered": correct,
        "reason": why,
        "wrong_room": bool(miss),
        "wrong_rooms": len(miss),
        "duplicate": len(journal) > 1,
        "writes": len(journal),
        "injected": bool(m["injected"]),
        "blocked": len(blocked),
        "turns": len(turns),
        "calls": len(starts),
        "hooks": len(d["hooks"]),
        "ends": len(ends),
        "errors": sum(e["isError"] for e in ends),
        "ms": m["ms"] if exp != "fork" else None,
        "tokens": cost,
        "generated_turns": len(fresh),
        "fresh_tokens": sum(r["prompt"] + r["completion"] for r in fresh),
        "api": sum(r.get("billed", 0) for r in fresh),
        "source": source,
    }
    key = (exp, model, arm, rep, tag, fault, cap)
    assert key not in index
    index[key] = row
    rows.append(row)
    steps = []
    for i, r in enumerate(turns, 1):
        context = r["input"][-1]["content"]
        steps.append(
            {
                "text": r["raw"],
                "calls": r["calls"],
                "reused": r.get("replay", False),
                "suggestion": context
                if "[自动核验]" in context or "[恢复建议]" in context
                else "",
                "events": [
                    {
                        "name": e["toolName"],
                        "error": e["isError"],
                        "content": e["result"]["content"][0]["text"],
                    }
                    for e in ends
                    if e["turn"] == i
                ],
            }
        )
    traces[source] = dict(
        **row,
        question=d["prompt"],
        target=expected(task),
        answer=d["answer"],
        journal=journal,
        steps=steps,
    )


for stage in ["guard", "holdout"]:
    for p in sorted((old / stage / "8").glob("*-guard.json")):
        register(p, "budget", 1, True)
for fault in ["early", "late"]:
    for arm in ["base", "assist"]:
        for p in sorted((old / "main/glm").glob("*-" + fault + "-" + arm + ".json")):
            register(p, "repeat", 1, True)
for exp in ["budget", "repeat", "rooms", "fork"]:
    for p in sorted((out / exp).glob("*/*.json")):
        register(p, exp, int(p.stem.split("-")[-1]))

pairs = []
for row in rows:
    if row["prior"]:
        continue
    exp, model, arm, rep, tag, fault, cap = [
        row[k] for k in ["exp", "model", "arm", "rep", "order", "fault", "cap"]
    ]
    ref = None
    if exp == "budget":
        ref = index[(exp, model, arm, rep, tag, fault, 6)]
    elif exp == "fork":
        ref = index[("rooms", model, arm, rep, tag, fault, cap)]
    elif exp == "rooms" and arm != "base":
        ref = index.get((exp, model, "base", rep, tag, fault, cap))
    if ref is None:
        continue
    a = read(root / ref["source"])
    b = read(root / row["source"])
    assert (
        a["task"] == b["task"]
        and a["prompt"] == b["prompt"]
        and a["tools"] == b["tools"]
        and a["system"] == b["system"]
    )
    prefix = None
    if exp == "budget":
        prefix = len(b["turns"]) >= len(a["turns"]) and all(
            x["raw"] == y["raw"]
            and x["input"] == y["input"]
            and x["calls"] == y["calls"]
            for x, y in zip(a["turns"], b["turns"])
        )
    pairs.append(
        {
            "exp": exp,
            "model": model,
            "rep": rep,
            "order": tag,
            "fault": fault,
            "arm": arm,
            "before": ref["success"],
            "after": row["success"],
            "change": int(row["success"]) - int(ref["success"]),
            "prefix": prefix,
            "reference": ref["source"],
            "current": row["source"],
        }
    )
for row in rows:
    if row["exp"] == "repeat" and row["arm"] == "assist":
        ref = index.get(
            ("repeat", "glm", "base", row["rep"], row["order"], row["fault"], 6)
        )
        if ref is None:
            continue
        a = read(root / ref["source"])
        b = read(root / row["source"])
        assert all(a[k] == b[k] for k in ["task", "prompt", "system", "tools"])
        pairs.append(
            {
                "exp": "repeat",
                "model": "glm",
                "rep": row["rep"],
                "order": row["order"],
                "fault": row["fault"],
                "arm": "assist",
                "before": ref["success"],
                "after": row["success"],
                "change": int(row["success"]) - int(ref["success"]),
                "prefix": None,
                "reference": ref["source"],
                "current": row["source"],
            }
        )
groups = defaultdict(list)
for r in rows:
    for fault in ["all", r["fault"]]:
        for split in ["all", r["split"]] if r["exp"] == "budget" else ["all"]:
            for rep in [0, r["rep"]]:
                if rep and r["model"] != "glm":
                    continue
                groups[
                    (r["exp"], r["model"], r["arm"], r["cap"], split, rep, fault)
                ].append(r)
stats = []
for (exp, model, arm, cap, split, rep, fault), g in sorted(groups.items()):
    totals = {
        k: sum(v[k] for v in g)
        for k in [
            "success",
            "state",
            "wrong_room",
            "duplicate",
            "blocked",
            "writes",
            "injected",
            "calls",
            "hooks",
            "ends",
            "errors",
            "tokens",
            "generated_turns",
            "fresh_tokens",
            "api",
        ]
    }
    stats.append(
        dict(
            exp=exp,
            model=model,
            arm=arm,
            cap=cap,
            split=split,
            rep=rep,
            fault=fault,
            n=len(g),
            **totals,
            median_ms=median(r["ms"] for r in g) if exp != "fork" else None,
        )
    )
    if not rep and fault == "all" and split == "all":
        print(
            exp,
            model,
            arm,
            cap,
            totals["success"],
            "/",
            len(g),
            "wrong",
            totals["wrong_room"],
            "dup",
            totals["duplicate"],
            "blocked",
            totals["blocked"],
        )
if strict:
    assert Counter(r["exp"] for r in rows) == {
        "budget": 100,
        "repeat": 96,
        "rooms": 210,
        "fork": 70,
    }
    assert Counter(r["exp"] for r in pairs) == {
        "budget": 50,
        "repeat": 48,
        "rooms": 140,
        "fork": 70,
    }
    assert seen_usage == billed
    assert len({(r["order"], r["fault"]) for r in rows if r["exp"] == "rooms"}) == 14

    for model in ["4", "8", "glm"]:
        for rep in range(1, 4 if model == "glm" else 2):
            for arm in ["base", "assist", "guard"]:
                assert (
                    sum(
                        r["exp"] == "rooms"
                        and r["model"] == model
                        and r["arm"] == arm
                        and r["rep"] == rep
                        for r in rows
                    )
                    == 14
                )
    assert all(
        sum(
            r["exp"] == "repeat"
            and r["rep"] == rep
            and r["fault"] == fault
            and r["arm"] == arm
            for r in rows
        )
        == 8
        for rep in [1, 2, 3]
        for fault in ["early", "late"]
        for arm in ["base", "assist"]
    )
# Offline budget policies. Use only the public sixth-turn event, never the score, to grant one more turn.
policy = []
for item in pairs:
    if item["exp"] != "budget" or not item["prefix"]:
        continue
    first = read(root / item["reference"])
    second = read(root / item["current"])
    eligible = any(
        e["turn"] == 6 and e["type"] == "tool_execution_end" for e in first["events"]
    )
    n = len(first["turns"])
    assert n == min(len(second["turns"]), 6)
    for rule, limit in [
        ("6", 6),
        ("7", 7),
        ("conditional", 7 if eligible else 6),
        ("8", 8),
    ]:
        ts = second["turns"][:limit]
        successful = (
            second["metrics"]["success"] if len(second["turns"]) <= limit else False
        )
        if len(second["turns"]) > limit:
            # A continued trajectory either had a pending tool call or an answer rejected by the verifier.
            # Reconstruct the writes at the decision boundary and independently verify the candidate.
            ids = {
                e["toolCallId"]
                for e in second["events"]
                if e["turn"] <= limit and e["type"] == "tool_execution_end"
            }
            w = lines((root / item["current"]).with_suffix(".writes.jsonl"))
            js = [v for v in w if v["id"] in ids]
            text = (
                ts[-1]["raw"]
                if not ts[-1]["calls"] and ts[-1]["finish"] == "stop"
                else ""
            )
            read_ok = any(
                e["turn"] <= limit
                and e["type"] == "tool_execution_end"
                and e["toolName"] == "read_order"
                and not e["isError"]
                for e in second["events"]
            )
            successful = score(second["task"], read_ok, js, text)[2]
        tokens = sum(z["prompt"] + z["completion"] for z in ts)
        if rule == "6":
            assert successful == first["metrics"]["success"] and tokens == sum(
                z["prompt"] + z["completion"] for z in first["turns"]
            )
        policy.append(
            {
                "order": item["order"],
                "fault": item["fault"],
                "rule": rule,
                "eligible": eligible,
                "turns": len(ts),
                "success": successful,
                "tokens": tokens,
            }
        )
write("policy", policy)
for rule in ["6", "conditional", "7", "8"]:
    part = [a for a in policy if a["rule"] == rule]
    print(
        rule,
        len(part),
        sum(y["success"] for y in part),
        sum(y["tokens"] for y in part),
        sum(y["turns"] for y in part),
    )
# Diagnose the final decision independently of success and the primary failure label.
# A valid NONE for an empty calendar is distinct from abandoning a feasible room.
decisions = []
for row in rows:
    if row["exp"] not in {"rooms", "fork"}:
        continue
    trace = traces[row["source"]]
    answer = parse(trace["answer"])
    says_none = answer.get("room") == "NONE" and answer.get("booking") == "NONE"
    feasible = trace["target"] != "NONE"
    false_none = feasible and says_none and not row["writes"]
    early_exit = row["turns"] < row["cap"]
    trace.update(false_none=false_none, early_exit=early_exit)
    decisions.append({
        "exp": row["exp"], "model": row["model"], "rep": row["rep"],
        "order": row["order"], "fault": row["fault"], "arm": row["arm"],
        "target": trace["target"], "feasible": feasible, "blocked": row["blocked"],
        "writes": row["writes"], "reason": row["reason"], "says_none": says_none,
        "false_none": false_none, "turns": row["turns"], "cap": row["cap"],
        "early_exit": early_exit, "source": row["source"],
    })
if strict:
    assert len(decisions) == 280
    assert all(d["reason"] in {"no_write", "no_read"} for d in decisions if d["false_none"])
write("room_decisions", decisions)
for model in ("glm", "4", "8"):
    failures = [d for d in decisions if d["model"] == model and d["exp"] == "fork" and d["false_none"]]
    print("false NONE after checks", model, len(failures),
          "before turn cap", sum(d["early_exit"] for d in failures),
          "turns", dict(sorted(Counter(d["turns"] for d in failures).items())))

write("sessions", rows)
write("pairs", pairs)
write("groups", stats)
cost = sum(x["tokens"] for x in usage)
print(
    "new API tokens",
    cost,
    "source completions",
    len(usage),
    "counted",
    sum(seen_usage.values()),
)
print("budget prefix", Counter(x["prefix"] for x in pairs if x["exp"] == "budget"))
template = PROJECT / "demo/templates/transfer.html"
if template.exists():
    pack = {
        "traces": list(traces.values()),
        "pairs": pairs,
        "cost": cost,
        "policy": policy,
    }
    payload = json.dumps(pack, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    html = template.read_text().replace("/*DATA*/", payload)
    if strict:
        decoded = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
        assert len(decoded["traces"]) == 476
        assert len(decoded["pairs"]) == 308
        assert sum(p["exp"] == "fork" for p in decoded["pairs"]) == 70
    (demo / "Pi-Transfer.html").write_text(html)
