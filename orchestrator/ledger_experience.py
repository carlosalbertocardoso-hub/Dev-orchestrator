"""Turn recorded ledger runs into work experiences and summarize them.

Only the charged cost counts as money paid; estimates are never used.
"""

import json
import sys

from orchestrator.experience import summarize

_OUTCOMES = {"verified": "passed", "failed": "failed", "accepted": "unknown"}
_MAX_COST_USD = 1000000000


def _cost_cents(cost):
    """Convert a charged USD amount to cents, keeping unknown as None."""
    if cost is None:
        return None
    # The range test is False for NaN and both infinities.
    if (
        isinstance(cost, bool)
        or not isinstance(cost, (int, float))
        or not 0 <= cost <= _MAX_COST_USD
    ):
        raise ValueError("charged cost must be None or a number in range")
    return round(cost * 100)


def _convert_one(record):
    """Turn one ledger run record into one work experience."""
    if not isinstance(record, dict) or not all(
        key in record for key in ("task_id", "base_sha", "state", "usage")
    ):
        raise ValueError("each run must be a dict with the required keys")
    usage = record["usage"]
    if not isinstance(usage, dict) or not all(
        key in usage for key in ("num_turns", "cost_usd_charged")
    ):
        raise ValueError("usage must be a dict with the required keys")
    state = record["state"]
    if not isinstance(state, str) or state not in _OUTCOMES:
        raise ValueError("state is not recognized")
    return {
        "task": record["task_id"],
        "sha": record["base_sha"],
        "outcome": _OUTCOMES[state],
        "turns": usage["num_turns"],
        "cost_cents": _cost_cents(usage["cost_usd_charged"]),
        "lesson": "",
    }


def convert(records):
    """Convert a list of ledger run records, in order.

    Raises ValueError for invalid input.
    """
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    return [_convert_one(record) for record in records]


def summarize_ledger(records):
    """Summarize ledger run records as work experiences."""
    return summarize(convert(records))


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
        output = json.dumps(summarize_ledger(records), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("ledger experience refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
