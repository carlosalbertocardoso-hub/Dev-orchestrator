"""Synthetic weekly demand with a known truth, and a split by time that cannot leak.

    python3 -m orchestrator.ml_data FOLDER [--weeks 208] [--seed 42] [--shift-at N --shift-factor 0.6]

Writes card.json and rows.json. The series is trend + yearly season + noise, optionally multiplied by a
factor from one week on. It proves that the machinery works, never that a real demand exists.
"""

import argparse
import json
import math
import random
import sys
from pathlib import Path

from . import ml_contract
from .data_contract import is_number, require

SEASON = 52
# Fixed so that the same arguments always give the same card.
CREATED_AT = "2026-12-24T00:00:00+00:00"


def synthetic(weeks=208, seed=42, shift_at=None, shift_factor=1.0, version="1", dataset_id="synthetic-demand",
              project="synthetic-lab"):
    """(card, rows). The first weeks are identical whatever the length or the later shift."""
    require(type(weeks) is int and 0 < weeks <= ml_contract.MAX_ROWS, "weeks")
    require(type(seed) is int and seed >= 0, "seed")
    require(shift_at is None or (type(shift_at) is int and 0 <= shift_at < weeks), "shift_at")
    require(is_number(shift_factor) and shift_factor >= 0, "shift_factor")
    source, rows = random.Random(seed), []
    for week in range(weeks):
        level = 100 + 0.25 * week + 20 * math.sin(2 * math.pi * week / SEASON) + source.gauss(0, 5)
        if shift_at is not None and week >= shift_at:
            level *= shift_factor
        rows.append({"week": week, "requests": max(0, round(level))})
    limits = ["synthetic"]
    if shift_at is not None:
        limits.append(f"known shift: x{shift_factor} from week {shift_at}")
    card = {"dataset_id": dataset_id, "version": version, "sha256": ml_contract.digest(rows), "project": project,
            "origin": "generated", "license": "own", "personal_data": False, "created_at": CREATED_AT,
            "time_column": "week", "target": "requests", "known_limits": limits,
            "columns": {"week": {"type": "integer", "definition": "Consecutive week number, from 0"},
                        "requests": {"type": "integer", "definition": "Invented requests received that week"}}}
    ml_contract.check_rows(card, rows)
    return card, rows


def split(experiment, rows):
    """{part: rows} in order of time. Later rows than the experiment's end are left out."""
    ends = experiment["split"]
    require(len(rows) >= ends["test_end"], "not_enough_rows")
    return {"train": rows[:ends["train_end"]], "validation": rows[ends["train_end"]:ends["validation_end"]],
            "test": rows[ends["validation_end"]:ends["test_end"]]}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ml_data", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--weeks", type=int, default=208)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--version", default="1")
    parser.add_argument("--shift-at", type=int)
    parser.add_argument("--shift-factor", type=float, default=0.6)
    args = parser.parse_args(argv)
    try:
        factor = args.shift_factor if args.shift_at is not None else 1.0
        card, rows = synthetic(args.weeks, args.seed, args.shift_at, factor, args.version)
        args.folder.mkdir(parents=True, exist_ok=True)
        for name, value in (("card.json", card), ("rows.json", rows)):
            (args.folder / name).write_text(json.dumps(value) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"ml data refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps({"dataset": ml_contract.reference(card), "sha256": card["sha256"], "rows": len(rows)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
