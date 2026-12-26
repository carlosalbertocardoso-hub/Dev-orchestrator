"""Whether a running experiment will reach its minimum sample at the current pace. It never judges the result.

    python3 -m orchestrator.experiment_pace INPUT.json

INPUT.json; both ends of the experiment are included, and an unknown sample is null:

    {"start": "2026-01-05", "end": "2026-02-01", "today": "2026-01-18", "min_sample": 10, "sample": 4}

Exit code: 0 accepted, 2 refused.
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

from .data_contract import read_json, require

_INPUT = {"start", "end", "today", "min_sample", "sample"}


def _date(value, code):
    require(type(value) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is not None, code)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(code) from None  # the original message could repeat the input


def pace(data):
    """Project the sample to the end of the experiment. Raise ValueError on refused input."""
    require(type(data) is dict and set(data) == _INPUT, "pace_keys")
    start, end, today = (_date(data[name], f"pace_{name}") for name in ("start", "end", "today"))
    require(start <= end, "pace_dates")
    min_sample, sample = data["min_sample"], data["sample"]
    require(type(min_sample) is int and min_sample > 0, "pace_min_sample")
    require(sample is None or (type(sample) is int and sample >= 0), "pace_sample")
    require(sample is None or sample == 0 or today >= start, "pace_sample_before_start")

    duration = (end - start).days + 1
    elapsed = min(max((today - start).days + 1, 0), duration)
    days_left = duration - elapsed

    expected = None if sample is None or not elapsed else sample * duration // elapsed
    if sample is None:
        needed = None
    elif sample >= min_sample:
        needed = 0
    elif days_left:
        needed = -((sample - min_sample) // days_left)  # rounded up
    else:
        needed = None
    return {"days_left": days_left, "expected_sample": expected, "needed_per_day": needed,
            "on_track": None if expected is None else expected >= min_sample}


def _refuse(reason):
    print(f"experiment pace refused: {reason}", file=sys.stderr)
    return 2


def main(argv=None):
    # No argparse: its error messages repeat the arguments and take several lines.
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        return _refuse("usage: python3 -m orchestrator.experiment_pace INPUT.json")
    try:
        data = read_json(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return _refuse("unreadable_input")
    try:
        output = json.dumps(pace(data), sort_keys=True)
    except ValueError as error:
        # Our own codes carry no data; any other message could.
        code = str(error)
        return _refuse(code if re.fullmatch(r"pace_[a-z_]+", code) else "invalid_input")
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
