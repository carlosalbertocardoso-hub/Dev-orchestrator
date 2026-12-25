"""Offline ranking of pending portfolio work.

The ranking is a recommendation; the owner decides. A missing number is never
filled in: an item without all three numbers has no score. An item may name
the items that block it; a blocked item is never ranked.
"""

import json
import sys

KEYS = frozenset(("id", "impact", "confidence", "effort", "rule"))
NUMBERS = ("impact", "confidence", "effort")
# Listed in ranking order.
RULES = ("incident", "unblock", "owner")


def _check(item):
    """Raise ValueError unless ``item`` is a valid work item."""
    if not isinstance(item, dict) or set(item) - {"blocked_by"} != KEYS:
        raise ValueError("each item must be a dict with exactly the item keys"
                         " and optionally blocked_by")
    if not isinstance(item["id"], str) or not item["id"].strip():
        raise ValueError("id must be a non-blank string")
    for key in NUMBERS:
        value = item[key]
        if value is None:
            continue
        if (isinstance(value, bool) or not isinstance(value, int)
                or not 1 <= value <= 5):
            raise ValueError("each number must be an int from 1 to 5 or None")
    rule = item["rule"]
    if rule is not None and (not isinstance(rule, str) or rule not in RULES):
        raise ValueError("unknown rule")
    blockers = item.get("blocked_by", [])
    if (not isinstance(blockers, list)
            or not all(isinstance(blocker, str) for blocker in blockers)
            or len(set(blockers)) != len(blockers)):
        raise ValueError("blocked_by must be a list of different strings")


def _check_blockers(items):
    """Raise ValueError for an unknown blocker or a cycle of blockers.

    Iterative, so that a long chain cannot exhaust the recursion limit.
    """
    waiting = {item["id"]: len(item.get("blocked_by", [])) for item in items}
    dependents = {item_id: [] for item_id in waiting}
    for item in items:
        for blocker in item.get("blocked_by", []):
            if blocker not in dependents:
                raise ValueError("blocked_by names an unknown id")
            dependents[blocker].append(item["id"])

    # Remove items with no remaining blocker; whatever is left is in, or
    # behind, a cycle. An item blocking itself is a cycle of length one.
    free = [item_id for item_id, count in waiting.items() if count == 0]
    removed = 0
    while free:
        removed += 1
        for dependent in dependents[free.pop()]:
            waiting[dependent] -= 1
            if waiting[dependent] == 0:
                free.append(dependent)
    if removed != len(waiting):
        raise ValueError("blocked_by must not form a cycle")


def _score(item):
    if any(item[key] is None for key in NUMBERS):
        return None
    return round(item["impact"] * item["confidence"] / item["effort"], 2)


def rank(items):
    """Rank pending work items.

    Items with a rule come first (incident, unblock, owner, then id), followed
    by scored items (score descending, then id). The ids of items with neither
    a rule nor a score are listed, sorted, under ``incomplete``.
    An item with a non-empty ``blocked_by`` appears in neither. If any item has
    the key ``blocked_by``, those items are listed, sorted by id, under
    ``blocked``.
    Raises ValueError for invalid input.
    """
    if not isinstance(items, list):
        raise ValueError("items must be a list")
    seen = set()
    for item in items:
        _check(item)
        if item["id"] in seen:
            raise ValueError("ids must be unique")
        seen.add(item["id"])
    _check_blockers(items)

    blocked = []
    ruled = []
    scored = []
    incomplete = []
    for item in items:
        if item.get("blocked_by"):
            blocked.append({"id": item["id"],
                            "blocked_by": sorted(item["blocked_by"])})
            continue
        entry = {"id": item["id"], "score": _score(item), "rule": item["rule"]}
        if entry["rule"] is not None:
            ruled.append(entry)
        elif entry["score"] is not None:
            scored.append(entry)
        else:
            incomplete.append(entry["id"])

    ruled.sort(key=lambda entry: (RULES.index(entry["rule"]), entry["id"]))
    scored.sort(key=lambda entry: (-entry["score"], entry["id"]))
    result = {"ranked": ruled + scored, "incomplete": sorted(incomplete)}
    if any("blocked_by" in item for item in items):
        result["blocked"] = sorted(blocked, key=lambda entry: entry["id"])
    return result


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
            items = json.load(handle, object_pairs_hook=_unique_object)
        output = json.dumps(rank(items), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("priority refused", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
