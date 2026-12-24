"""Offline assessment of the evidence behind one business opportunity card.

Opinions and seller self-promotion never count as demand.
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
    date.fromisoformat(value)  # Raises ValueError for a date that is not real.


def assess(card):
    """Return the evidence strength and gaps of an opportunity card.

    Raises ValueError for invalid input.
    """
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
    for item in card["evidence"]:
        if not isinstance(item, dict) or set(item) != EVIDENCE_KEYS:
            raise ValueError("each evidence item needs exactly the item keys")
        host = _host(item["url"])
        _check_date(item["date"])
        kind = item["kind"]
        if not isinstance(kind, str) or kind not in LEVELS:
            raise ValueError("unknown evidence kind")
        if not _is_text(item["claim"]):
            raise ValueError("claim must be a non-blank string")
        strength = max(strength, LEVELS[kind])
        if kind == "complaint":
            complaint_hosts.add(host)

    if len(complaint_hosts) >= 2:
        strength = max(strength, COMPLAINTS_ON_TWO_HOSTS)
    return {
        "id": card["id"],
        "strength": strength,
        "missing": [] if counter else ["counterevidence"],
    }


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            card = json.load(handle, object_pairs_hook=_unique_object)
        output = json.dumps(assess(card), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("opportunity refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
