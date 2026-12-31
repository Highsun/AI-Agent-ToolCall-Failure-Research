"""Resolve a model batch without using the archive as an output directory."""

import re
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
ARCHIVE = PROJECT / "outputs/archives/v1"


def score_paths(folder, batch):
    # Paths embedded in parent, trial and source start at the batch's trace/ tree.
    if batch:
        if not re.fullmatch(r"run-[0-9]{8}-[0-9]{6}", batch):
            raise ValueError("Invalid batch name")
        root = destination = PROJECT / "outputs/runs" / batch
    else:
        root = ARCHIVE
        destination = PROJECT / "outputs/replay/v1"
    data = root / "trace" / folder
    if not data.is_dir():
        raise FileNotFoundError(data)
    tables = destination / "trace" / folder
    demo = destination / "demo"
    tables.mkdir(parents=True, exist_ok=True)
    demo.mkdir(parents=True, exist_ok=True)
    return root, data, tables, demo
