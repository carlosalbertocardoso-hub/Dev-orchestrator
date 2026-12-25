"""How many trials an experiment needs before its two thresholds can be told apart, and for how long.

    python3 -m orchestrator.sample_size INPUT.json

INPUT.json; `per_week` is the trials in a week, or null when it is unknown:

    {"stop_below": 0.05, "continue_from": 0.2, "per_week": 5}

The sample aims at 5 % one-sided error and 80 % power with the usual normal approximation. With few trials the exact
power is lower: 22 trials for the example above give about 67 %. Take it as a minimum. Exit code: 0 accepted, 2 refused.
"""

import argparse
import json
import math
import sys
from pathlib import Path

from .data_contract import read_json

_KEYS = {"stop_below", "continue_from", "per_week"}
_Z_ERROR = 1.6449
_Z_POWER = 0.8416


class _Refused(ValueError):
    """Its message is one of our own codes, so it carries no input."""


def _require(condition, code):
    if not condition:
        raise _Refused(code)


def _is_rate(value):
    # NaN and the infinities fail the comparison; a bool is not accepted as a number.
    return type(value) in (int, float) and 0 < value < 1


def sample_size(data):
    """Return the trials needed and the weeks they take; raise ValueError for refused input."""
    _require(type(data) is dict and set(data) == _KEYS, "keys")
    low, high, per_week = data["stop_below"], data["continue_from"], data["per_week"]
    _require(_is_rate(low) and _is_rate(high) and low < high, "thresholds")
    _require(per_week is None or (type(per_week) is int and per_week > 0), "per_week")
    ratio = (_Z_ERROR * math.sqrt(low * (1 - low)) + _Z_POWER * math.sqrt(high * (1 - high))) / (high - low)
    squared = ratio * ratio
    _require(math.isfinite(squared), "thresholds_too_close")
    sample = math.ceil(squared)
    # Integer ceiling: exact however large the numbers are.
    weeks = None if per_week is None else -(-sample // per_week)
    return {"sample": sample, "weeks": weeks}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.sample_size", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input")
    args = parser.parse_args(argv)
    try:
        output = sample_size(read_json(Path(args.input).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, RecursionError) as error:
        # Only our own codes are printed; any other message could repeat the input.
        reason = str(error) if type(error) is _Refused else type(error).__name__
        print(f"sample_size refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
