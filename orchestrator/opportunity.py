"""Offline assessment of the evidence behind one business opportunity card.

Opinions and seller self-promotion never count as demand.
Given a reference date, stale evidence never raises the strength.
"""

import json
import re
import sys
from datetime import date
from urllib.parse import urlsplit

from orchestrator.funnel import _unique_object

CARD_KEYS = frozenset(
    ("id", "segment", "problem", "evidence", "counterevidence", "decision")
)
EVIDENCE_KEYS = frozenset(("url", "date", "kind", "claim"))
DECISIONS = ("pending", "discard", "experiment")

# Strength reached by one item of each kind; 0 never raises the strength.
# Complaints on two or more hosts reach COMPLAINTS_ON_TWO_HOSTS.
LEVELS = {
    "complaint": 1,
    "competitor": 0,
    "price": 0,
    "official": 0,
    "vendor": 0,
    "paid_alternative": 3,
    "commitment": 4,
    "payment": 5,
    "repeat_payment": 6,
}
COMPLAINTS_ON_TWO_HOSTS = 2
# An item older than this many days at the reference date is stale.
MAX_AGE_DAYS = 365


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _host(url):
    """Return the host of an https URL, or raise ValueError."""
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("url must start with https://")
    # urlsplit silently drops some of these, so refuse them first.
    if any(char.isspace() or not char.isprintable() for char in url):
        raise ValueError("url must not contain spaces or control characters")
    parts = urlsplit(url)
    parts.port  # Raises ValueError for a malformed port.
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise ValueError("url must have a host")
    return host


def _check_date(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
    ):
        raise ValueError("date must be YYYY-MM-DD")
    return date.fromisoformat(value)  # Raises ValueError if it is not real.


def assess(card, as_of=None):
    """Return the evidence strength and gaps of an opportunity card.

    ``as_of`` is an optional YYYY-MM-DD reference date. With it, items more
    than MAX_AGE_DAYS older are not counted and the result reports their
    number as ``stale``; items dated after it are refused.
    Raises ValueError for invalid input.
    """
    reference = None if as_of is None else _check_date(as_of)
    if not isinstance(card, dict) or set(card) != CARD_KEYS:
        raise ValueError("card must be a dict with exactly the card keys")
    if not all(_is_text(card[key]) for key in ("id", "segment", "problem")):
        raise ValueError("id, segment and problem must be non-blank strings")
    if not isinstance(card["evidence"], list):
        raise ValueError("evidence must be a list")
    counter = card["counterevidence"]
    if not isinstance(counter, list) or not all(map(_is_text, counter)):
        raise ValueError("counterevidence must be a list of non-blank strings")
    if card["decision"] not in DECISIONS:
        raise ValueError("unknown decision")

    strength = 0
    complaint_hosts = set()
    stale = 0
    for item in card["evidence"]:
        if not isinstance(item, dict) or set(item) != EVIDENCE_KEYS:
            raise ValueError("each evidence item needs exactly the item keys")
        host = _host(item["url"])
        dated = _check_date(item["date"])
        kind = item["kind"]
        if not isinstance(kind, str) or kind not in LEVELS:
            raise ValueError("unknown evidence kind")
        if not _is_text(item["claim"]):
            raise ValueError("claim must be a non-blank string")
        if reference is not None:
            age = (reference - dated).days
            if age < 0:
                raise ValueError("evidence is dated after as_of")
            if age > MAX_AGE_DAYS:
                stale += 1
                continue
        strength = max(strength, LEVELS[kind])
        if kind == "complaint":
            complaint_hosts.add(host)

    if len(complaint_hosts) >= 2:
        strength = max(strength, COMPLAINTS_ON_TWO_HOSTS)
    result = {
        "id": card["id"],
        "strength": strength,
        "missing": [] if counter else ["counterevidence"],
    }
    if reference is not None:
        result["stale"] = stale
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        as_of = None
        if len(args) == 3 and args[0] == "--as-of":
            as_of, args = args[1], args[2:]
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            card = json.load(handle, object_pairs_hook=_unique_object)
        output = json.dumps(assess(card, as_of), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("opportunity refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
