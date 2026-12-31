"""Replay the four stages and derive paired measurements from raw Pi traces."""
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run_stage(name, output):
    command = ["bash", "replay.sh", name]
    result = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env={**os.environ, "PI_STUDY_DIR": str(output)})
    log = output / (name + ".log")
    log.write_text("$ " + " ".join(command) + "\n" + result.stdout + f"\nexit={result.returncode}\n")
    headline = next((s.strip() for s in result.stdout.splitlines() if s.strip().startswith("Tests ")), "")
    print(name, result.returncode, headline, flush=True)
    require(result.returncode == (1 if name == "before" else 0), f"Unexpected exit, see {log}")
    if name == "before":
        failures = [s for s in result.stdout.splitlines() if s.strip().startswith("FAIL ")]
        require(len(failures) == 2 and all(any(case in line for line in failures)
                for case in ("missing required argument", "mixed batch")), f"Unexpected failure, see {log}")
    return result.stdout


def records(log, prefix):
    return [json.loads(s[len(prefix)+1:]) for s in log.splitlines() if s.startswith(prefix + " ")]


def compare_patch(before, after):
    paired = []
    old = {t["name"]: t for t in records(before, "COURSE_TOOL_TRACE")}
    new = {t["name"]: t for t in records(after, "COURSE_TOOL_TRACE")}
    require(old.keys() == new.keys() and len(old) == 4, "Missing paired fixtures")
    for name, row in old.items():
        changed = new[name]
        for key in ("requests", "stages", "modelResults"):
            require(row[key] == changed[key], f"{name}: unexpected change in {key}")
        terminal = [{k: e[k] for k in ("toolCallId", "toolName", "isError")} for e in row["terminalEvents"]]
        require(changed["observed"] == terminal, f"{name}: patch did not recover all results")
        paired.append(dict(case=name, before=row["observed"], after=changed["observed"],
                           executed=[e["toolCallId"] for e in row["stages"] if e["stage"] == "execute"]))
    return paired


def check_disk(row, output):
    name = row["name"]
    history = [json.loads(line) for line in (output / (name + ".jsonl")).read_text().splitlines()]
    entries = [e for e in history if e.get("message", {}).get("role") == "toolResult"]
    require([e["message"]["toolCallId"] for e in entries] == [m["id"] for m in row["stored"]], name)
    receipts = output / (name + ".effects")
    require((receipts.read_text().splitlines() if receipts.exists() else []) == row["effects"], name)
    audits = (row.get("audits") or row.get("batches"))[0]
    require(len(audits) == len(entries), name)
    for audit, entry in zip(audits, entries):
        message = entry["message"]
        require(audit["status"] == "matched" and audit["entryId"] == entry["id"]
                and audit["id"] == message["toolCallId"] and audit["error"] == message["isError"]
                and audit["executed"] == (audit["id"] in row["effects"]), name)


def summarize(logs, output):
    study = logs["study"]
    single = records(study, "SESSION_TRACE")
    batches = records(study, "BATCH_TRACE")
    feedback = records(study, "FEEDBACK_TRACE")
    branch = records(study, "BRANCH_TRACE")
    identity = records(study, "IDENTITY_TRACE")
    require([len(single), len(batches), len(feedback), len(branch), len(identity)] == [6, 20, 2, 1, 1],
            "Incomplete study")
    for row in single + batches:
        check_disk(row, output)
    events = []
    for batch in batches:
        if batch["abort"]:
            continue
        for index, audit in enumerate(batch["batches"][0]):
            request_id = batch["order"][index]
            end_id = batch["ends"][index]
            status = {m["id"]: m["error"] for m in batch["stored"]}
            events.append(dict(case=batch["name"], mode=batch["mode"], request=request_id,
                               same_position_end=end_id, wrong_identity=int(request_id != end_id),
                               wrong_error=int(status[request_id] != status[end_id]),
                               joined_end=batch["ends"][audit["endIndex"]], entry=audit["entryId"],
                               executed=int(audit["executed"]), error=int(audit["error"])))
    with (output / "calls.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=events[0].keys())
        writer.writeheader()
        writer.writerows(events)
    groups = {}
    for mode in ["sequential", "parallel"]:
        rows = [r for r in events if r["mode"] == mode]
        groups[mode] = dict(calls=len(rows), batches=len({r["case"] for r in rows}),
                            batches_out_of_order=len({r["case"] for r in rows if r["wrong_identity"]}),
                            positional_wrong_identity=sum(r["wrong_identity"] for r in rows),
                            positional_wrong_error=sum(r["wrong_error"] for r in rows),
                            joined_wrong_identity=sum(r["request"] != r["joined_end"] for r in rows))
    print(json.dumps(groups, indent=2))
    return dict(patch=compare_patch(logs["before"], logs["after"]),
                single=dict(cases=len(single), executed=sum(len(r["effects"]) for r in single),
                            errors=sum(r["stored"][0]["error"] for r in single),
                            post_seen=sum(len(r["legacy"]) for r in single),
                            post_correct=sum(bool(r["legacy"]) and r["legacy"][0]["error"] == r["stored"][0]["error"]
                                             for r in single),
                            end_correct=sum(r["extensionEnds"][0]["error"] == r["stored"][0]["error"] for r in single),
                            stored_at_end=sum(r["extensionEnds"][0]["alreadyStored"] for r in single)),
                branch=branch[0], orders=groups, abort=[r for r in batches if r["abort"]],
                feedback=feedback, duplicate=identity[0])


def run_boundaries(parent):
    """Run the existing probe with frozen predictions and keep mismatches visible."""
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="boundary-", dir=parent))
    print("Evidence:", output, flush=True)
    prediction = (ROOT / "fixtures/boundary/expectations.json").read_bytes()
    (output / "expectations.json").write_bytes(prediction)
    rows = []
    for case in json.loads(prediction)["cases"]:
        arg = json.dumps(case["args"], ensure_ascii=False, separators=(",", ":"))
        command = ["bash", "replay.sh", "probe", arg]
        run = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
        tag = case["id"]
        require(tag.isalpha() and tag not in {r["id"] for r in rows}, "Invalid case id")
        log = output / (tag + ".log")
        log.write_text(f"$ bash replay.sh probe '{arg}'\n{run.stdout}\nexit={run.returncode}\n")
        data = records(run.stdout, "PROBE_TRACE")
        require(run.returncode == 0 and len(data) == 1, f"See {log}")
        actual = data[0]
        stored, = actual["stored"]
        batch, = actual["batches"]
        audit, = batch
        match = (actual["args"] == case["args"] and actual["actual"] == case["actual"]
                 and actual["stages"] == case["stages"] and stored["error"] == case["error"]
                 and audit["status"] == "matched" and stored["id"] == audit["id"] == "personal"
                 and audit["executed"] == bool(case["actual"]) and audit["error"] == case["error"])
        rows.append(dict(id=tag, matched=match, trace=actual))
        print(tag, "matched" if match else "prediction differs", actual["stages"], flush=True)
    (output / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    require(len(rows) == 4 and all(row["matched"] for row in rows), f"Review {output}")


def main():
    boundary = sys.argv[1] == "--boundary"
    parent = Path(sys.argv[2] if boundary else sys.argv[1]).resolve()
    if parent.is_relative_to((ROOT / "outputs/archives").resolve()):
        raise SystemExit("Choose an output directory outside outputs/archives")
    if boundary:
        return run_boundaries(parent)
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="run-", dir=parent))
    print("Evidence:", output, flush=True)
    env = dict(started=datetime.now().astimezone().isoformat(), platform=platform.platform(),
               commit=subprocess.check_output(["git", "-C", ROOT / "pi", "rev-parse", "HEAD"], text=True).strip(),
               python=platform.python_version())
    (output / "environment.json").write_text(json.dumps(env, indent=2) + "\n")
    logs = {name: run_stage(name, output) for name in ("upstream", "before", "after", "study")}
    summary = summarize(logs, output)
    (output / "results.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    files = sorted(output.iterdir())
    (output / "SHA512SUMS").write_text("".join(
        f"{hashlib.sha512(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files))


if __name__ == "__main__":
    main()
