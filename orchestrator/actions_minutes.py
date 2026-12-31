"""Billed GitHub Actions minutes of finished jobs, by name and in total.

    python3 -m orchestrator.actions_minutes jobs.json
    python3 -m orchestrator.actions_minutes --since 2026-12-25    # asks GitHub for the jobs of this repository
    python3 -m orchestrator.actions_minutes --daily 2026-12-25    # the same by finished day, for ml_projects

What the private executor spends is in another repository and is not counted here.
"""

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from fractions import Fraction

from .data_contract import parse_date, read_json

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


def since(day, read=None):
    """The jobs of the runs created from that day on, in the shape `count` takes."""
    return [job for _, job in _dated(day, read)]


def daily(day, today, read=None):
    """{day: minutes} from that day to yesterday. A day without runs spent zero; one with an unknown job is null."""
    first, days = parse_date(day, "since"), {}
    for n in range((today - first).days):
        days[(first + timedelta(days=n)).isoformat()] = []
    for created, job in _dated(day, read):
        if created in days:
            days[created].append(job)
    counted = {name: count(jobs) for name, jobs in days.items()}
    return {name: None if one["unknown_jobs"] else one["minutes"] for name, one in counted.items()}


def _dated(day, read=None):
    from . import board, pr_quality  # they need the executor's code, which is not there when only counting
    read = read or pr_quality.gh
    parse_date(day, "since")
    root = f"repos/{pr_quality.REPOSITORY}/actions/runs"
    jobs = []
    for run in pr_quality._pages(read, f"{root}?created=>={day}", "workflow_runs"):
        for job in pr_quality._pages(read, f"{root}/{run['id']}/jobs?filter=all", "jobs"):
            if job["conclusion"] == "skipped":
                continue  # it never had a machine
            seconds = None
            if job["started_at"] and job["completed_at"]:
                spent = board.moment(job["completed_at"]) - board.moment(job["started_at"])
                seconds = max(0, int(spent.total_seconds()))
            runner = "ubuntu-24.04" if "ubuntu-latest" in job["labels"] else (job["labels"] or [None])[0]
            jobs.append(((run.get("created_at") or "")[:10], {"name": job["name"], "runner": runner, "seconds": seconds}))
    return jobs


def _figure(value):
    return float(round(value, 2))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] in ("--since", "--daily"):
        try:
            print(json.dumps(count(since(args[1])) if args[0] == "--since" else
                             daily(args[1], datetime.now(timezone.utc).date()), sort_keys=True))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            return _fail(f"error: {error if type(error) is ValueError else type(error).__name__}")
        return 0
    if len(args) != 1:
        return _fail("usage: python3 -m orchestrator.actions_minutes FILE | --since AAAA-MM-DD | --daily AAAA-MM-DD")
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
