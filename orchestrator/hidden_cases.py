"""Find external cases that check something the task never says. No model, no network.

    python3 -m orchestrator.hidden_cases MANIFEST.json                  # the cases to explain or drop
    python3 -m orchestrator.hidden_cases --battery tune|test            # with and without the check, for improve.py

The agent sees the criteria and not the cases. A case that refuses an input for a reason no criterion names
cannot be got right except by luck. A case is reported when its input has a trait that no accepted input has
and the criteria never name. It compares words, not meaning: a rule stated in other words can be reported,
and a missing rule about meaning (an impossible date, a wrong scheme) is not seen. It advises; it blocks nothing.
"""

import argparse
import json
import re
import sys
from hashlib import sha256
from pathlib import Path

from .data_contract import read_json, require

ROOT = Path(__file__).resolve().parents[1]
BATTERY = Path(__file__).with_name("hidden_cases_battery.json")
TASKS = ROOT / ".github/pilot/tasks"
# trait: the words with which a criterion names it
NAMED = {
    "size": r"bytes|characters|longer|larger|size",
    "not_json": r"invalid|malformed|unreadable",
    "repeated_key": r"repeated|duplicate|unique",
    "repeated_item": r"repeated|duplicate|unique",
    "not_finite": r"finite|nan|infinit\w*",
    "bool": r"bools?|boolean",
    "negative": r"(non-)?negative|positive|(from|between) -?\d+|0 or more|above 0|>=? ?0",
    "zero": r"positive|from [1-9]\d*|between [1-9]\d*|[1-9]\d* or more|above 0|> ?0",
    "blank": r"(non-)?(blank|empty)",
    "too_large": r"at most|up to|maximum|to \d+|(between|and) \d+|<=? ?\d+",
    "extra_key": r"exactly (the|those|these|\w+) keys|extra|other keys|unknown keys?",
}


def _walk(value, key=None):
    """(key it hangs from, value) for everything inside."""
    yield key, value
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _walk(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)


def _keys(value):
    return {key for _, item in _walk(value) if isinstance(item, dict) for key in item}


def _numbers(value):
    return [n for _, n in _walk(value) if type(n) in (int, float)]


def _read(text):
    """(value, whether a key was repeated), or (None, None) if it is not JSON."""
    repeated = []

    def pairs(found):
        result = dict(found)
        if len(result) != len(found):
            repeated.append(True)
        return result
    try:
        return json.loads(text, object_pairs_hook=pairs), bool(repeated)
    except (ValueError, RecursionError):
        return None, None


def traits(case):
    """(key, trait) of everything that a task may want to refuse in one input."""
    text = case.get("input") or ""
    value, repeated = _read(text)
    found = {(None, "size")} if case.get("pad") else set()
    if repeated is None:
        return found | {(None, "not_json")}
    if repeated:
        found.add((None, "repeated_key"))
    for key, item in _walk(value):
        if type(item) is bool:
            found.add((key, "bool"))
        elif type(item) is float and (item != item or item in (float("inf"), float("-inf"))):
            found.add((key, "not_finite"))
        elif type(item) in (int, float) and item <= 0:
            found.add((key, "zero" if item == 0 else "negative"))
        elif type(item) is str and not item.strip():
            found.add((key, "blank"))
        elif isinstance(item, list) and item and all(isinstance(i, dict) and "id" in i for i in item):
            if len({json.dumps(i["id"]) for i in item}) < len(item):
                found.add((key, "repeated_item"))
    return found


def review(criteria, cases):
    """[{case, needs}] for every case whose rule is not in the criteria, in the order of the cases."""
    text = "\n".join(criteria).lower()
    # What the result looks like says nothing about which inputs are refused.
    inputs = "\n".join(c for c in criteria if not c.startswith("It returns")).lower()
    refused = [c for c in cases if c["exit"] != 0 and not c.get("stdout")]
    accepted = [c for c in cases if c not in refused]
    usual = set().union(*map(traits, accepted)) if accepted else set()
    values = [_read(c.get("input") or "")[0] for c in accepted]
    keys = set().union(*map(_keys, values)) if values else set()
    largest = max((n for v in values for n in _numbers(v)), default=None)

    def named(trait):
        return re.search(rf"(?<![\w-])({NAMED[trait]})(?!\w)", inputs)
    found = []
    for case in cases:
        needs = []
        if not re.search(rf"(?<![\w.]){case['exit']}(?!\d)", text):
            needs.append("exit_code")
        if case in refused:
            special = {trait for _, trait in traits(case) - usual}
            value = _read(case.get("input") or "")[0]
            if keys and _keys(value) - keys:
                special.add("extra_key")
            if largest is not None and any(n > largest for n in _numbers(value)):
                special.add("too_large")
            needs += sorted(t for t in special if not named(t))
        if needs:
            found.append({"case": case["name"], "needs": needs})
    return found


def load(path=BATTERY, tasks=TASKS):
    """Every item of the battery as (item, criteria, cases)."""
    battery, items = read_json(Path(path).read_text(encoding="utf-8")), []
    for item in battery["items"]:
        if item["task"] in battery["inline"]:
            source = battery["inline"][item["task"]]
            criteria, cases = source["criteria"], source["cli"]
        else:
            manifest = read_json(Path(tasks, f"{item['task']}.json").read_text(encoding="utf-8"))
            criteria, cases = manifest["spec"]["acceptance_criteria"], manifest["acceptance"]["cli"]
        for old, new in item["replace"]:
            require(sum(old in c for c in criteria) == 1, "battery_replace")
            criteria = [c.replace(old, new) for c in criteria]
        require(set(item["hidden"]) <= {c["name"] for c in cases}, "battery_hidden")
        items.append((item, criteria, cases))
    return items


def evaluate(items, split, check=review):
    """right: flawed tasks where a hidden case is pointed at; harm: good tasks with any warning. By ID."""
    chosen = [i for i in items if i[0]["split"] == split]
    require(chosen, "battery_split")
    right, harm = [], []
    for item, criteria, cases in chosen:
        warned = {w["case"] for w in check(criteria, cases)}
        if not item["hidden"]:
            harm += [item["id"]] if warned else []
        elif warned & set(item["hidden"]):
            right.append(item["id"])
    return {"cases": len(chosen), "right": right, "harm": harm}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.hidden_cases", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("manifest", nargs="?")
    parser.add_argument("--battery", choices=("tune", "test"))
    args = parser.parse_args(argv)
    try:
        require((args.manifest is None) != (args.battery is None), "one_input")
        if args.battery:
            items, digest = load(), {"cases_sha256": sha256(BATTERY.read_bytes()).hexdigest()}
            output = {"before": {**digest, **evaluate(items, args.battery, lambda *_: [])},
                      "after": {**digest, **evaluate(items, args.battery)}}
        else:
            manifest = read_json(Path(args.manifest).read_text(encoding="utf-8"))
            output = review(manifest["spec"]["acceptance_criteria"], manifest["acceptance"].get("cli") or [])
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"hidden cases refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(output, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
