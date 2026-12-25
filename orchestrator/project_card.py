"""Offline validation of one portfolio project card.

Unknown money is reported as unknown (None), never as zero.
"""

import datetime
import json
import re
import sys

from orchestrator.funnel import _unique_object

CARD_KEYS = frozenset(
    ("project", "phase", "status", "goal", "next_action",
     "cash_collected_eur", "cost_eur")
)
ACTION_KEYS = frozenset(("text", "owner", "due"))
PHASES = (
    "discovery", "validation", "construction", "launch", "growth",
    "maintenance", "exit",
)
STATUSES = ("active", "paused", "frozen")
MAX_EUR = 1_000_000_000_000


def _check_money(value):
    if value is None:
        return
    # The range comparison also refuses NaN and both infinities.
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not 0 <= value <= MAX_EUR):
        raise ValueError("money must be None or a number within range")


def _check_due(value):
    if value is None:
        return
    if (not isinstance(value, str)
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)):
        raise ValueError("due must be None or a YYYY-MM-DD date")
    # Raises ValueError for dates that do not exist.
    datetime.date.fromisoformat(value)


def validate(card, as_of=None):
    """Check a project card and report its missing fields and margin.

    With ``as_of`` (YYYY-MM-DD) the result also says whether the next action
    is overdue on that date, or None if it has no due date.
    Raises ValueError for invalid input.
    """
    try:
        _check_due(as_of)
    except ValueError:
        raise ValueError("as_of must be None or a YYYY-MM-DD date") from None
    if not isinstance(card, dict) or set(card) != CARD_KEYS:
        raise ValueError("card must be a dict with exactly the card keys")
    project = card["project"]
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be a non-blank string")
    if not isinstance(card["phase"], str) or card["phase"] not in PHASES:
        raise ValueError("unknown phase")
    if not isinstance(card["status"], str) or card["status"] not in STATUSES:
        raise ValueError("unknown status")
    if not isinstance(card["goal"], str):
        raise ValueError("goal must be a string")

    action = card["next_action"]
    if not isinstance(action, dict) or set(action) != ACTION_KEYS:
        raise ValueError("next_action must have exactly text, owner and due")
    if (not isinstance(action["text"], str)
            or not isinstance(action["owner"], str)):
        raise ValueError("next_action text and owner must be strings")
    _check_due(action["due"])

    cash = card["cash_collected_eur"]
    cost = card["cost_eur"]
    _check_money(cash)
    _check_money(cost)

    texts = (
        ("goal", card["goal"]),
        ("next_action.text", action["text"]),
        ("next_action.owner", action["owner"]),
    )
    missing = [name for name, value in texts if not value.strip()]
    money = (("cash_collected_eur", cash), ("cost_eur", cost))
    missing.extend(name for name, value in money if value is None)

    margin = None
    if cash is not None and cost is not None:
        margin = round(cash - cost, 2)
    result = {
        "project": project, "missing": sorted(missing), "margin_eur": margin,
    }
    if as_of is not None:
        due = action["due"]
        # Both are checked YYYY-MM-DD strings, so they sort as dates.
        result["overdue"] = None if due is None else due < as_of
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
        output = json.dumps(validate(card, as_of), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("project card refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
