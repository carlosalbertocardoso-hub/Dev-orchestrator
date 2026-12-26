"""Measure how long queued tasks waited for their result.

    python3 -m orchestrator.queue_times TASKS.json

The file holds a list of {"queued_at": ..., "finished_at": ...}. A task whose
finished_at is null is still waiting: it is pending, not a wait of zero.
"""

import datetime
import json
import re
import statistics
import sys
from pathlib import Path

KEYS = {"queued_at", "finished_at"}
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def _time(value):
    """Parse YYYY-MM-DDTHH:MM:SSZ; the message never repeats the value."""
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
        raise ValueError("invalid time")
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise ValueError("invalid time") from None


def _minutes(seconds):
    return round(seconds / 60, 1)


def measure(tasks):
    """Return finished, pending, median_minutes and longest_minutes."""
    if not isinstance(tasks, list):
        raise ValueError("tasks must be a list")
    waits = []  # seconds, only for finished tasks
    pending = 0
    for task in tasks:
        if not isinstance(task, dict) or set(task) != KEYS:
            raise ValueError("each task needs exactly queued_at and finished_at")
        queued = _time(task["queued_at"])
        if task["finished_at"] is None:
            pending += 1
            continue
        wait = (_time(task["finished_at"]) - queued).total_seconds()
        if wait < 0:
            raise ValueError("finished_at is earlier than queued_at")
        waits.append(wait)
    return {
        "finished": len(waits),
        "pending": pending,
        "median_minutes": _minutes(statistics.median(waits)) if waits else None,
        "longest_minutes": _minutes(max(waits)) if waits else None,
    }


def _unique(pairs):
    """Refuse repeated keys, which json would otherwise silently drop."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("repeated key")
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python3 -m orchestrator.queue_times TASKS.json", file=sys.stderr)
        return 2
    try:
        text = Path(args[0]).read_text(encoding="utf-8")
        result = measure(json.loads(text, object_pairs_hook=_unique))
    except (OSError, ValueError, RecursionError):
        print("error: unreadable file, invalid JSON or refused input", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
