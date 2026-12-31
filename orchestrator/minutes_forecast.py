"""On which day a monthly allowance of minutes reaches its notice and its limit.

    python3 -m orchestrator.minutes_forecast use.json

The file holds used, per_day, notice, limit, today and resets. An unknown pace is
null: it is never read as a pace of zero.
"""

import json
import math
import re
import sys
from datetime import date, timedelta
from fractions import Fraction

from .data_contract import read_json

FIELDS = {"used", "per_day", "notice", "limit", "today", "resets"}
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def forecast(use):
    """Return the forecast as a dict; raise ValueError on refused input.

    Error messages never repeat the input.
    """
    if not isinstance(use, dict) or set(use) != FIELDS:
        raise ValueError("the input must have exactly the keys used, per_day, notice, limit, today and resets")
    used = _number(use["used"], "used")
    pace = None if use["per_day"] is None else _number(use["per_day"], "per_day")
    notice = _number(use["notice"], "notice")
    limit = _number(use["limit"], "limit")
    if used < 0:
        raise ValueError("used must not be negative")
    if pace is not None and pace < 0:
        raise ValueError("per_day must not be negative")
    if notice <= 0:
        raise ValueError("notice must be above 0")
    if notice > limit:
        raise ValueError("notice must not be above limit")
    today = _day(use["today"], "today")
    resets = _day(use["resets"], "resets")
    if resets <= today:
        raise ValueError("resets must be later than today")
    days = (resets - today).days
    try:
        affordable = float(round(max(limit - used, Fraction(0)) / days, 1))
    except OverflowError:
        raise ValueError("the numbers are too large") from None
    return {
        "days_to_reset": days,
        "notice_on": _reached(used, pace, notice, today, days),
        "limit_on": _reached(used, pace, limit, today, days),
        "affordable_per_day": affordable,
        "pace_known": pace is not None,
    }


def _reached(used, pace, mark, today, days):
    """The day the use reaches the mark, or None when that is not before the reset."""
    if used >= mark:
        return today.isoformat()
    if not pace:
        return None  # unknown or zero: no day can be named
    ahead = math.ceil((mark - used) / pace)
    if ahead >= days:
        return None
    return (today + timedelta(days=ahead)).isoformat()


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if isinstance(value, int):
        return Fraction(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    # The decimal as written, so that three days at 0.3 are exactly 0.9.
    return Fraction(repr(value))


def _day(value, name):
    if isinstance(value, str) and DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(f"{name} must be a calendar date written YYYY-MM-DD")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        return _fail("usage: python3 -m orchestrator.minutes_forecast FILE")
    try:
        with open(args[0], encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return _fail("error: cannot read the file")
    except ValueError:
        return _fail("error: the file is not valid UTF-8 or the path is invalid")
    try:
        use = read_json(text)
    except (ValueError, RecursionError):
        return _fail("error: invalid JSON")
    try:
        result = forecast(use)
    except ValueError as error:
        return _fail(f"error: {error}")
    print(json.dumps(result, sort_keys=True))
    return 0


def _fail(message):
    print(message, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
