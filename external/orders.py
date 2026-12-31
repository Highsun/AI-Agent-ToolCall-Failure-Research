"""Rebuild the order-level sample from Olist. No original identifiers leave this process."""

import collections
import csv
import io
import json
import random
import zipfile
from decimal import Decimal
from pathlib import Path

z = zipfile.ZipFile("runtime/external/olist.zip")


def rows(table):
    return csv.DictReader(
        io.TextIOWrapper(
            z.open("olist_" + table + "_dataset.csv"), encoding="utf-8-sig"
        )
    )


def cents(s):
    v = Decimal(s) * 100
    assert v == int(v)
    return int(v)


status = {r["order_id"]: r["order_status"] for r in rows("orders")}
items, payments = collections.defaultdict(list), collections.defaultdict(list)
for r in rows("order_items"):
    items[r["order_id"]].append(cents(r["price"]) + cents(r["freight_value"]))
for r in rows("order_payments"):
    payments[r["order_id"]].append(cents(r["payment_value"]))
stats = collections.Counter(
    orders=len(status),
    items=sum(map(len, items.values())),
    payments=sum(map(len, payments.values())),
)
groups = collections.defaultdict(list)
for k in sorted(status):
    if status[k] != "delivered":
        continue
    stats["delivered"] += 1
    if k not in items or k not in payments:
        continue
    a, b = items[k], payments[k]
    diff = sum(a) - sum(b)
    stats["eligible"] += 1
    stats["multiple_items"] += len(a) > 1
    stats["multiple_payments"] += len(b) > 1
    stats["both"] += len(a) > 1 and len(b) > 1
    stats["nonzero"] += diff != 0
    stats["one_cent"] += abs(diff) == 1
    group = (
        ("zero" if not diff else "positive" if diff > 0 else "negative")
        + str(int(len(a) > 1))
        + str(int(len(b) > 1))
    )
    groups[group].append({"due": sum(a), "paid": sum(b), "items": a, "payments": b})
print(stats, {k: len(v) for k, v in groups.items()})
rng = random.Random(20261214)
sample = []
for group in sorted(groups):
    n = 2 if group.startswith("zero") or group in ("positive10", "negative10") else 1
    for order in rng.sample(groups[group], n):
        sample.append(dict(**order, stratum=group))
rng.shuffle(sample)
tasks = []
for i, r in enumerate(sample):
    for fault in ["clean"] if r["due"] == r["paid"] else ["clean", "early", "late"]:
        tasks.append(dict(order=f"O{401 + i}", fault=fault, **r))
rng.shuffle(tasks)
out = Path("fixtures/external")
out.mkdir(exist_ok=True, parents=True)
(out / "orders.json").write_text(
    json.dumps(
        {
            "seed": 20261214,
            "stats": stats,
            "groups": {k: len(v) for k, v in groups.items()},
            "tasks": tasks,
        },
        indent=2,
    )
)
print(len(tasks), len(sample))
