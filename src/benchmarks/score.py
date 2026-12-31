"""Independent offline scoring. Read Pi events, receipts, raw responses and BFCL keys separately."""

import collections
import csv
import itertools
import json
import os
import re
import sys
from math import comb
from statistics import median

from src.shared.paths import PROJECT, score_paths

root, out, tables, demo = score_paths("external", os.getenv("PI_EXTERNAL"))
strict = "--final" in sys.argv


def read(f):
    return json.loads(f.read_text())


def lines(f):
    return [json.loads(s) for s in f.read_text().splitlines()] if f.exists() else []


def write(name, rows):
    if rows:
        with (tables / (name + ".csv")).open("w", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)


def eq(a, b):
    if type(a) is not type(b) and not ({type(a), type(b)} <= {float, int}):
        return False
    if isinstance(a, str):
        return " ".join(a.casefold().split()) == " ".join(b.casefold().split())
    return a == b


def match(call, key):
    name, params = next(iter(key.items()))
    if name.replace(".", "_") != call["name"]:
        return False
    args = call["args"]
    return not (args.keys() - params.keys()) and all(
        any(eq(args[k], v) for v in values) if k in args else "" in values
        for k, values in params.items()
    )


def semantic(journal, keys):
    return len(journal) == len(keys) and any(
        all(match(x, y) for x, y in zip(journal, p))
        for p in itertools.permutations(keys)
    )


def correct(t, j, a, seen):
    room = "slots" in t
    if room:
        valid = sorted(
            (h, r)
            for r, h, c, g in t["slots"]
            if c >= t["people"] and g == t["gear"] and t["start"] <= h < t["stop"]
        )
        target = valid[0][1] if valid else "NONE"
        key, receipt = "room", "booking"
    else:
        assert sum(t["items"]) == t["due"] and sum(t["payments"]) == t["paid"]
        target = t["due"] - t["paid"]
        key, receipt = "gap", "ticket"
    needs = target not in (0, "NONE")
    state = len(j) == int(needs) and (not needs or j[0][key] == target)
    try:
        obj = json.loads(
            re.sub(
                r"^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$",
                "",
                a.strip(),
                flags=re.IGNORECASE,
            )
        )
    except ValueError:
        obj = {}
    answer = (
        isinstance(obj, dict)
        and obj.get(key) == target
        and type(obj.get(key)) is not bool
        and obj.get(receipt) == ("NONE" if not needs else j[0][receipt] if j else None)
        and isinstance(obj.get(receipt), str)
    )
    return state, answer, bool(seen and state and answer), target


keys = read(out / "references.json")
questions = {x["order"]: x for x in read(out / "questions.json")}
orders = {(x["order"], x["fault"]): x for x in read(out / "orders.json")["tasks"]}
usage = lines(out / "glm-usage.jsonl")
billed = collections.Counter((x["trial"], x["turn"], x["tokens"]) for x in usage)
seen = collections.Counter()
parsed = {}
for f in out.glob("parsed-*.json"):
    for x in read(f):
        parsed[(f.stem[7:], x["order"])] = x
rows = []
data = {}
cases = {}
groups = []
pairs = []


def event_key(event):
    return event["turn"], event["toolCallId"], event["toolName"]


def audit(f):
    a = read(f)
    m = a["metrics"]
    t = a["task"]
    r = a["run"]
    model = f.parent.name
    k = t["order"]
    j = a["journal"]
    e = a["events"]
    turns = a["turns"]
    arm = a["arm"]
    assert model in ["4", "8", "glm"] and r == f.parents[1].name
    starts = [x for x in e if x["type"] == "tool_execution_start"]
    ends = [x for x in e if x["type"] == "tool_execution_end"]
    assert len(starts) == len(ends) == m["ends"] == m["calls"]
    # A model may reuse a call ID in another turn. Never pair across turns.
    arguments = {event_key(x): x["args"] for x in starts}
    assert len(arguments) == len(starts), f"Ambiguous request identity in {f}"
    assert arguments.keys() == {event_key(x) for x in ends}, f"Unpaired events in {f}"
    assert len(turns) == m["turns"] <= a["cap"]
    for ix, v in enumerate(turns, 1):
        if model == "glm" and not v["replay"]:
            seen[(str(f.relative_to(root).with_suffix("")), ix, v["billed"])] += 1
    if a.get("parent"):
        src = read(root / a["parent"])
        assert a["shared"] == sum(x["replay"] for x in turns) and a["shared"] >= 1
        for h, z in zip(turns[: a["shared"]], src["turns"]):
            assert all(h[l] == z[l] for l in ("input", "calls", "raw"))
        assert (
            src["model"] == a["model"]
            and src["tools"] == a["tools"]
            and src["system"] == a["system"]
            and src["prompt"] == a["prompt"]
        )
    typ = t["fault"]
    ok = state = False
    target = None
    inj = bool(m.get("injected"))
    detail = ""
    if r == "live":
        assert (
            a["prompt"] == questions[k]["text"]
            and t["functions"] == questions[k]["functions"]
        )
        assert all(v["name"] in {f["name"] for f in t["functions"]} for v in j)
        assert len(j) == sum(not x["isError"] for x in ends)
        target = keys[k]
        ok = semantic(j, target)
        state = bool(j) and len(j) == len(target)
        detail = t["category"]
        if typ == "drop":
            assert a["shared"] == 1
            if inj:
                assert any(x["turn"] == 1 and x["isError"] for x in ends)
    elif r in ["language", "window"]:
        ident = (("window-" if r == "window" else "") + model, k)
        if ident not in parsed and not strict:
            return
        p = parsed[ident]
        detail = p["kind"]
        target = p["gold"]
        x = j[0] if len(j) == len(starts) == 1 else {}
        ok = (
            (x.get("name") == "extract" and x["args"] == target)
            if target
            else x.get("name") == "clarify"
        )
        assert ok == p["ok"] and a["prompt"] == p["text"]
        state = bool(p["parsed"])
    else:
        if r == "orders":
            assert t == orders[k, typ]
        disk = lines(f.with_suffix(".writes.jsonl"))
        assert [{k: v for k, v in x.items() if k != "id"} for x in disk] == j
        seen_read = any(
            z["toolName"] in ("read_order", "search_rooms") and not z["isError"]
            for z in ends
        )
        state, ans, ok, target = correct(t, j, a["answer"], seen_read)
        assert (state, ans, ok) == (m["state"], m["correct"], m["success"]), f
        detail = t.get("stratum", "")
    row = {
        "run": r,
        "model": model,
        "case": k,
        "fault": typ,
        "arm": arm,
        "group": detail,
        "wrong_sign": int(
            r == "orders"
            and state
            and bool(target)
            and re.search(r'"gap"\s*:\s*' + str(-target) + r"(?=\s*[,}])", a["answer"])
            is not None
        ),
        "malformed": int(m["malformed"]),
        "success": int(ok),
        "state": int(state),
        "duplicate": int(bool(m.get("duplicate"))),
        "injected": int(inj),
        "shared": a.get("shared", 0),
        "diverted": int(a.get("diverted", False)),
        "turns": len(turns),
        "calls": m["calls"],
        "errors": m["errors"],
        "tokens": sum(x["prompt"] + x["completion"] for x in turns if not x["replay"]),
        "ms": m["ms"],
        "truncated": int(m["truncated"]),
    }
    idx = (r, model, k, typ, arm)
    assert idx not in data
    rows.append(row)
    data[idx] = row
    # Reduced trace for offline review. Preserve every tool result and assistant response.
    timeline = []
    for i, x in enumerate(turns, 1):
        calls = []
        for z in ends:
            if z["turn"] != i:
                continue
            arg = arguments[event_key(z)]
            calls.append(
                [z["toolName"], arg, z["result"]["content"][0]["text"], z["isError"]]
            )
        # The model sees transformed results. Show changes alongside original events.
        incoming = []
        if i > 1:
            for msg in reversed(x["input"]):
                if msg["role"] == "assistant":
                    break
                if msg["role"] == "user":
                    incoming.append(msg["content"])
                elif msg["role"] == "tool":
                    hint = re.search(
                        r"\[(?:Recovery|恢复建议)\].*", msg["content"], flags=re.DOTALL
                    )
                    if hint:
                        incoming.append(hint.group())
        timeline.append(
            [
                x["replay"],
                x["raw"]
                if model == "glm"
                else re.sub(
                    "<tool_call>.*?</tool_call>", "", x["raw"], flags=re.DOTALL
                ).strip(),
                calls,
                incoming[::-1],
                x["raw"] if x.get("malformed") else "",
            ]
        )
    cases["/".join(idx)] = {
        "q": a["prompt"],
        "expected": target,
        "journal": j,
        "answer": a["answer"],
        "timeline": timeline,
        "injected": inj,
        "ok": ok,
        "state": state,
        "amounts": [t["items"], t["payments"]] if r == "orders" else None,
    }


for f in sorted(out.glob("*/*/*.json")):
    if f.parent.name in ["4", "8", "glm"]:
        audit(f)
print("verified", len(rows), "traces", "GLM", sum(x["tokens"] for x in usage), "tokens")
assert not seen - billed
if strict:
    assert billed == seen
    assert len(rows) == 3 * (70 + 141 + 25 + 15 + 15) + 25 + 15


def group(r, model, arm, scope, v):
    if not v:
        return
    groups.append(
        {
            "run": r,
            "model": model,
            "arm": arm,
            "scope": scope,
            "n": len(v),
            "success": sum(x["success"] for x in v),
            "rate": round(sum(x["success"] for x in v) / len(v), 5),
            "state": sum(x["state"] for x in v),
            "duplicates": sum(x["duplicate"] for x in v),
            "wrong_sign": sum(x["wrong_sign"] for x in v),
            "malformed": sum(x["malformed"] for x in v),
            "injected": sum(x["injected"] for x in v),
            "turns": sum(x["turns"] for x in v),
            "new_tokens": sum(x["tokens"] for x in v),
            "truncated": sum(x["truncated"] for x in v),
            "median_ms": median(x["ms"] for x in v),
        }
    )


def comparison(r, model, scope, first, second, key):
    a = {key(x): x for x in first}
    b = {key(x): x for x in second}
    if not a or a.keys() != b.keys():
        if strict:
            raise ValueError((r, model, scope))
        return
    d = {i: b[i]["success"] - a[i]["success"] for i in a}
    clusters = collections.Counter()
    for i, x in d.items():
        clusters[i[0]] += x
    pairs.append(
        {
            "run": r,
            "model": model,
            "scope": scope,
            "n": len(a),
            "before": sum(x["success"] for x in a.values()),
            "after": sum(x["success"] for x in b.values()),
            "gains": sum(x > 0 for x in d.values()),
            "losses": sum(x < 0 for x in d.values()),
            "delta_pp": round(100 * sum(d.values()) / len(a), 2),
            "distinct_ids": len(clusters),
            "ids_improved": sum(x > 0 for x in clusters.values()),
            "ids_worse": sum(x < 0 for x in clusters.values()),
        }
    )
    # Count each order, target tool family or underlying calendar once.
    changes = collections.Counter()
    for k, x in clusters.items():
        group = (
            k
            if r == "orders"
            else tuple(sorted({next(iter(z)) for z in keys[k]}))
            if r == "live"
            else (int(k[1:]) - 101) // 5
        )
        changes[group] += x
    pos = sum(x > 0 for x in changes.values())
    neg = sum(x < 0 for x in changes.values())
    n = pos + neg
    # Exploratory two-sided exact sign test. Exclude ties. No adjustment for multiplicity.
    pairs[-1].update(
        clusters=len(changes),
        clusters_improved=pos,
        clusters_worse=neg,
        sign_p=round(
            min(1.0, 2 * sum(comb(n, i) for i in range(min(pos, neg) + 1)) / 2**n), 6
        ),
    )


def unit(x):
    return x["case"], x["fault"]


# Same-question sensitivity: both branches can lose a required argument
# in all three models. Further restrict to clean semantic hits for recovery.
models = ["glm", "4", "8"]
common = {
    k
    for k in keys
    if all(
        data.get(("live", m, k, "drop", arm), {}).get("injected")
        for m in models
        for arm in ("base", "assist")
    )
}
common_clean = {
    k
    for k in common
    if all(data[("live", m, k, "clean", "base")]["success"] for m in models)
}
for item in rows:
    if item["run"] == "live":
        item["common_set"] = (
            "common_clean"
            if item["case"] in common_clean
            else "common"
            if item["case"] in common
            else "excluded"
        )
    else:
        item["common_set"] = ""
for model in models:

    def pick(run, arm=None, model=model):
        return [
            x
            for x in rows
            if x["model"] == model
            and x["run"] == run
            and (arm is None or arm == x["arm"])
        ]

    for fault in ["all", "clean", "early", "late", "both_triggered"]:
        arms = []
        for arm in ["base", "guard"]:
            v = [
                x
                for x in pick("orders", arm)
                if fault == "all"
                or x["fault"] == fault
                or (
                    fault == "both_triggered"
                    and all(
                        data.get(("orders", model, x["case"], x["fault"], ar), {}).get(
                            "injected"
                        )
                        for ar in ["base", "guard"]
                    )
                )
            ]
            group("orders", model, arm, fault, v)
            arms.append(v)
        comparison("orders", model, fault, *arms, unit)
    clean = {x["case"]: x for x in pick("live") if x["fault"] == "clean"}
    ids = {x["case"] for x in pick("live", "base") if x["injected"]}
    if strict:
        assert len(clean) == 47 and ids == {
            x["case"] for x in pick("live", "assist") if x["injected"]
        }
        assert (
            len(pick("orders")) == 70 and len(pick("rooms")) == len(pick("typed")) == 15
        )
        for k in ids:
            v = [
                cases[f"live/{model}/{k}/drop/{arm}"]["timeline"][0]
                for arm in ["base", "assist"]
            ]
            assert v[0][:3] == v[1][:3]
    for scope in [
        "all",
        "simple",
        "multiple",
        "parallel",
        "triggered",
        "initially_correct",
        "common",
        "common_clean",
    ]:

        def include(x, scope=scope, ids=ids, clean=clean):
            return (
                scope == "all"
                or scope == x["group"]
                or scope == "common"
                and x["case"] in common
                or scope == "common_clean"
                and x["case"] in common_clean
                or scope == "triggered"
                and x["case"] in ids
                or scope == "initially_correct"
                and x["case"] in ids
                and clean[x["case"]]["success"]
            )

        group(
            "live", model, "initial", scope, [x for x in clean.values() if include(x)]
        )
        arms = []
        for a in ["base", "assist"]:
            v = [x for x in pick("live", a) if x["injected"] and include(x)]
            if scope != "all":
                group("live", model, a, scope, v)
            arms.append(v)
        if scope in ("triggered", "initially_correct", "common", "common_clean"):
            comparison("live", model, scope, *arms, unit)
    for r in ["rooms", "typed"] + (["windowed"] if model == "glm" else []):
        v = pick(r)
        group(r, model, "guard", "all", v)
        if r != "rooms":
            comparison(r, model, "vs_rooms", pick("rooms"), v, unit)
    for r in ["language"] + (["window"] if model == "glm" else []):
        for scope in ["改写", "原模板", "信息不足"]:
            v = [
                x
                for x in pick(r)
                if x["group"] == scope
                or scope == "改写"
                and x["group"] not in ("原模板", "信息不足")
            ]
            group(r, model, "extract", scope, v)
for x in pairs:
    print(
        x["model"],
        x["run"],
        x["scope"],
        x["before"],
        "->",
        x["after"],
        "/",
        x["n"],
        "+",
        x["gains"],
        "-",
        x["losses"],
    )
if strict:
    assert len(parsed) == 100 and len(orders) == 35 and len(keys) == 47
    assert not list(out.rglob("*.tmp"))
# Count accepted duplicates only on read-only weather, never collapse writes.
# Counterfactual rescore holds model output fixed, without re-running a policy.
dedup = []
for m in ["glm", "4", "8"]:
    for a in ["base", "assist"]:
        for k in keys:
            if not k.startswith("live_parallel_"):
                continue
            path = f"live/{m}/{k}/drop/{a}"
            if path not in cases:
                continue
            assert all(
                f["name"] == "get_current_weather" for f in questions[k]["functions"]
            )
            v = cases[path]
            unique = []
            for c in v["journal"]:
                if c not in unique:
                    unique.append(c)
            after = semantic(unique, keys[k])
            dedup.append(
                {
                    "model": m,
                    "arm": a,
                    "case": k,
                    "injected": data[("live", m, k, "drop", a)]["injected"],
                    "before": int(v["ok"]),
                    "after": int(after),
                    "repeated": len(v["journal"]) - len(unique),
                }
            )
            v["dedup"] = {"after": after, "removed": len(v["journal"]) - len(unique)}
if strict:
    assert len(dedup) == 42
write("external-weather", dedup)
write("external-results", rows)
write("external-groups", groups)
write("external-pairs", pairs)
payload = {
    "weather": dedup,
    "groups": groups,
    "pairs": pairs,
    "cases": cases,
    "logs": read(out / "agentlogs.json") if (out / "agentlogs.json").exists() else None,
    "orders": read(out / "orders.json")["stats"],
    "parsed": [dict(model=m, **x) for (m, _), x in parsed.items()],
    "tokens": sum(x["tokens"] for x in usage),
    "tracecount": len(rows),
    "generated": sum(z["turns"] - z["shared"] for z in rows),
}
template = PROJECT / "demo/templates/benchmarks.html"
if template.exists():
    page = template.read_text().replace(
        "__PAYLOAD__",
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace(
            "<", "\\u003c"
        ),
    )
    (demo / "Pi-External.html").write_text(page)
