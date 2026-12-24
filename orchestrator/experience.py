"""Offline summary of recorded work experiences for the learning loop.

Unknown values are None and are never counted as zero.
"""

import json
import re
import sys

from orchestrator.redaction import has_secret

KEYS = frozenset(("task", "sha", "outcome", "turns", "cost_cents", "lesson"))
OUTCOMES = ("passed", "failed", "unknown")
_SHA = re.compile(r"[0-9a-f]{40}")


def _check(record):
    """Raise ValueError unless ``record`` is one valid experience."""
    if not isinstance(record, dict) or set(record) != KEYS:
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


def _total(records, key):
    """Sum ``key``, or None if there are no records or any value is unknown."""
    values = [record[key] for record in records]
    if not values or any(value is None for value in values):
        return None
    return sum(values)


def summarize(records):
    """Summarize a list of work experience records.

    Raises ValueError for invalid input, a repeated (task, sha) pair, or a
    task or lesson that holds a secret.
    """
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    seen = set()
    for record in records:
        _check(record)
        pair = (record["task"], record["sha"])
        if pair in seen:
            raise ValueError("repeated task and sha")
        seen.add(pair)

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


def _unique_object(pairs):
    """Build a JSON object, refusing repeated keys instead of dropping them."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("repeated key")
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            records = json.load(handle, object_pairs_hook=_unique_object)
        output = json.dumps(summarize(records), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("experience refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
