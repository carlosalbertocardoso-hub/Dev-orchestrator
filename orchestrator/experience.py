"""Offline summary of recorded work experiences for the learning loop.

Unknown values are None and are never counted as zero.
"""

import datetime
import json
import re
import sys

from orchestrator.redaction import has_secret

KEYS = frozenset(("task", "sha", "outcome", "turns", "cost_cents", "lesson"))
OUTCOMES = ("passed", "failed", "unknown")
_OPTIONAL_KEYS = frozenset(("project", "model", "expires"))
_SHA = re.compile(r"[0-9a-f]{40}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _date(value):
    """Return the date written YYYY-MM-DD, or raise ValueError."""
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError("a date must be written YYYY-MM-DD")
    return datetime.date.fromisoformat(value)


def _check(record):
    """Raise ValueError unless ``record`` is one valid experience."""
    if not isinstance(record, dict) or set(record) - _OPTIONAL_KEYS != KEYS:
        raise ValueError("each record must be a dict with exactly the keys")
    task = record["task"]
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be a non-blank string")
    sha = record["sha"]
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise ValueError("sha must be 40 lowercase hex characters")
    outcome = record["outcome"]
    if not isinstance(outcome, str) or outcome not in OUTCOMES:
        raise ValueError("outcome is not recognized")
    for key in ("turns", "cost_cents"):
        value = record[key]
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("amounts must be a non-negative int or None")
    lesson = record["lesson"]
    if not isinstance(lesson, str):
        raise ValueError("lesson must be a string")
    if has_secret(task) or has_secret(lesson):
        raise ValueError("record looks like it holds a secret")
    for key in ("project", "model"):
        value = record.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError("project and model must be non-blank or None")
        if has_secret(value):
            raise ValueError("record looks like it holds a secret")
    if record.get("expires") is not None:
        _date(record["expires"])


def _total(records, key):
    """Sum ``key``, or None if there are no records or any value is unknown."""
    values = [record[key] for record in records]
    if not values or any(value is None for value in values):
        return None
    return sum(values)


def _check_all(records):
    """Raise ValueError unless ``records`` is a list of distinct experiences."""
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    seen = set()
    for record in records:
        _check(record)
        pair = (record["task"], record["sha"])
        if pair in seen:
            raise ValueError("repeated task and sha")
        seen.add(pair)


def summarize(records):
    """Summarize a list of work experience records.

    Raises ValueError for invalid input, a repeated (task, sha) pair, or a
    task, lesson, project or model that holds a secret.
    """
    _check_all(records)

    counts = {name: 0 for name in OUTCOMES}
    for record in records:
        counts[record["outcome"]] += 1
    decided = counts["passed"] + counts["failed"]

    return {
        "total": len(records),
        "passed": counts["passed"],
        "failed": counts["failed"],
        "unknown": counts["unknown"],
        "pass_rate": round(counts["passed"] / decided, 4) if decided else None,
        "turns_total": _total(records, "turns"),
        "cost_cents_total": _total(records, "cost_cents"),
        "lessons": sorted(
            {record["lesson"].strip() for record in records} - {""}
        ),
    }


def recall(records, project, today):
    """Return the lessons of ``project`` that are still valid on ``today``.

    A lesson is valid through its ``expires`` date. Raises ValueError for
    invalid input, as summarize() does.
    """
    _check_all(records)
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be a non-blank string")
    day = _date(today)
    lessons = {
        record["lesson"].strip()
        for record in records
        if record.get("project") == project
        and (record.get("expires") is None or _date(record["expires"]) >= day)
    }
    return {"project": project, "lessons": sorted(lessons - {""})}


def _unique_object(pairs):
    """Build a JSON object, refusing repeated keys instead of dropping them."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("repeated key")
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        asked = len(args) == 5 and (args[0], args[2]) == ("--project", "--today")
        if len(args) != 1 and not asked:
            raise ValueError("expected one file")
        with open(args[-1], encoding="utf-8") as handle:
            records = json.load(handle, object_pairs_hook=_unique_object)
        if asked:
            result = recall(records, args[1], args[3])
        else:
            result = summarize(records)
        output = json.dumps(result, sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("experience refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
