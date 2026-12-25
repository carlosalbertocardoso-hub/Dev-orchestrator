"""Billed GitHub Actions minutes of finished jobs, by name and in total.

    python3 -m orchestrator.actions_minutes jobs.json
"""

import json
import sys
from fractions import Fraction

from .data_contract import read_json

FIELDS = {"name", "runner", "seconds"}
WEIGHTS = {"ubuntu-24.04": Fraction(1), "ubuntu-slim": Fraction(1, 3)}


def count(jobs):
    """Return minutes, unknown_jobs and by_name; raise ValueError on refused input.

    Error messages never repeat the input.
    """
    if not isinstance(jobs, list):
        raise ValueError("jobs must be a list")
    total = Fraction(0)
    unknown = 0
    by_name = {}
    for job in jobs:
        if not isinstance(job, dict) or set(job) != FIELDS:
            raise ValueError("each job must have exactly the keys name, runner and seconds")
        name, runner, seconds = job["name"], job["runner"], job["seconds"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-blank string")
        if not isinstance(runner, str) or runner not in WEIGHTS:
            raise ValueError("unsupported runner")
        if seconds is None:
            unknown += 1
            continue
        if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 0:
            raise ValueError("seconds must be a non-negative integer or null")
        # Each job is rounded up to a whole minute before its runner weight applies.
        minutes = (seconds + 59) // 60 * WEIGHTS[runner]
        total += minutes
        by_name[name] = by_name.get(name, 0) + minutes
    try:
        return {"minutes": _figure(total), "unknown_jobs": unknown,
                "by_name": {name: _figure(value) for name, value in by_name.items()}}
    except OverflowError:
        raise ValueError("seconds are too large") from None


def _figure(value):
    return float(round(value, 2))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        return _fail("usage: python3 -m orchestrator.actions_minutes FILE")
    try:
        with open(args[0], encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return _fail("error: cannot read the file")
    except ValueError:
        return _fail("error: the file is not valid UTF-8 or the path is invalid")
    try:
        jobs = read_json(text)
    except ValueError:
        return _fail("error: invalid JSON")
    try:
        result = count(jobs)
    except ValueError as error:
        return _fail(f"error: {error}")
    print(json.dumps(result, sort_keys=True))
    return 0


def _fail(message):
    print(message, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
