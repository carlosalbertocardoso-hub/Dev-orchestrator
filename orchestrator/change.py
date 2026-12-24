"""Offline comparison of one metric between two periods.

An unknown value (None) stays unknown: it is never treated as zero.
"""

import json
import math
import sys

KEYS = ("before", "after")
MAX_INPUT_BYTES = 4096


def _check(value):
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("each value must be a number or None")
    # Ints are always finite; math.isfinite overflows on very large ones.
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("each value must be finite")
    if value < 0:
        raise ValueError("each value must not be negative")


def compare(data):
    """Return the difference and percent change from before to after.

    ``data`` maps ``before`` and ``after`` to a finite non-negative number,
    or None if unknown. Both results are None when either value is unknown;
    percent is also None when before is 0.
    Raises ValueError for invalid input or a result out of range.
    """
    if not isinstance(data, dict) or set(data) != set(KEYS):
        raise ValueError("data must be a dict with exactly before and after")
    before = data["before"]
    after = data["after"]
    _check(before)
    _check(after)

    if before is None or after is None:
        return {"difference": None, "percent": None}

    try:
        difference = round(after - before, 2)
        percent = None
        if before != 0:
            percent = round((after - before) / before * 100, 2)
    except OverflowError:
        raise ValueError("values are out of range") from None
    for value in (difference, percent):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("values are out of range")
    return {"difference": difference, "percent": percent}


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
        with open(args[0], "rb") as handle:
            raw = handle.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError("input too large")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        output = json.dumps(compare(data), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("change refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
