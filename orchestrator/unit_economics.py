"""Offline unit economics for one offer.

Missing data stays unknown (None); it is never treated as zero.
"""

import json
import math
import sys

INPUTS = (
    "revenue_per_customer_month",
    "gross_margin",
    "monthly_churn",
    "acquisition_cost",
)


def _number(value):
    """Return ``value`` as a finite float, or None if unknown."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("each value must be a number or None")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError("value is out of range") from None
    if not math.isfinite(number):
        raise ValueError("each value must be finite")
    return number


def _multiply(left, right):
    if left is None or right is None:
        return None
    return left * right


def _divide(dividend, divisor):
    if dividend is None or divisor is None or divisor == 0:
        return None
    return dividend / divisor


def _rounded(value):
    if value is None:
        return None
    if not math.isfinite(value):
        raise ValueError("result is out of range")
    # Adding 0.0 turns a negative zero into zero.
    return round(value, 2) + 0.0


def compute(data):
    """Return the unit economics of one offer.

    ``data`` maps every name in ``INPUTS`` to a number, or None if unknown.
    A result is None when a value it needs is unknown or its divisor is 0.
    Raises ValueError for invalid input or a result too large for a float.
    """
    if not isinstance(data, dict) or set(data) != set(INPUTS):
        raise ValueError("data must be a dict with exactly the expected keys")

    # Ranges are checked on the original values, before any float conversion.
    for name, value in data.items():
        _number(value)
        if value is None:
            continue
        if value < 0:
            raise ValueError("values must not be negative")
        if name == "gross_margin" and value > 1:
            raise ValueError("gross_margin must be at most 1")
        if name == "monthly_churn" and not 0 < value <= 1:
            raise ValueError("monthly_churn must be above 0 and at most 1")

    revenue, margin, churn, cost = (_number(data[name]) for name in INPUTS)

    contribution = _multiply(revenue, margin)
    lifetime = _divide(contribution, churn)
    results = {
        "monthly_contribution": contribution,
        "lifetime_value": lifetime,
        "ltv_to_cac": _divide(lifetime, cost),
        "payback_months": _divide(cost, contribution),
    }
    return {name: _rounded(value) for name, value in results.items()}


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
            data = json.load(handle, object_pairs_hook=_unique_object)
        output = json.dumps(compute(data), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("unit economics refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
