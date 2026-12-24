"""Measure the search of knowledge.py with a fixed battery of 50 questions about an invented shop.

    python3 -m orchestrator.knowledge_eval [--split tune|test] [--details]

`tune` is for improving the search; `test` is only to confirm it, never to adjust anything. What counts:
an answerable question gets the right passage among three; an unanswerable one gets nothing; when documents
disagree, or the question fits several things, at least two of them are shown; and an outdated document never
appears. With so few questions, counts are given instead of percentages.
"""

import argparse
import json
import sys
from pathlib import Path

from . import knowledge
from .data_contract import is_text, read_json, require

BATTERY = Path(__file__).with_name("knowledge_battery.json")
SPLITS = ("tune", "test")
KINDS = {"answerable": 1, "unanswerable": 0, "ambiguous": 2, "contradictory": 2, "outdated": 1}  # passages needed
LIMIT = 3


def load(path=BATTERY):
    battery = read_json(Path(path).read_text(encoding="utf-8"))
    require(type(battery) is dict and set(battery) == {"note", "documents", "questions"}, "battery_keys")
    documents, seen = battery["documents"], set()
    require(type(documents) is dict and documents and all(map(is_text, documents.values())), "battery_documents")
    for item in battery["questions"]:
        require(set(item) == {"id", "split", "kind", "question", "expected"} and item["id"] not in seen
                and is_text(item["question"]), "battery_question")
        seen.add(item["id"])
        require(item["split"] in SPLITS and item["kind"] in KINDS, "battery_kind")
        require(len(item["expected"]) >= KINDS[item["kind"]] and bool(item["expected"]) == bool(KINDS[item["kind"]]),
                "battery_expected")
        require(all(quote in documents.get(source, "") for source, quote in item["expected"]), "battery_quote")
    return battery


def judge(item, found, documents):
    """(right, first): whether the passages are what was needed, and whether the first one already was."""
    hits = [[i for i, (source, quote) in enumerate(item["expected"])
             if p["source"] == source and quote in p["text"]] for p in found]
    if item["kind"] == "unanswerable":
        return not found, not found
    if item["kind"] == "outdated" and any("status: superseded" in documents[p["source"]] for p in found):
        return False, bool(hits[0])
    right = len({i for hit in hits for i in hit}) >= KINDS[item["kind"]]
    return right, bool(hits and hits[0])


def evaluate(battery, split=None, search=knowledge.search):
    kinds, details = {}, []
    for item in battery["questions"]:
        if split and item["split"] != split:
            continue
        found = search(item["question"], battery["documents"], LIMIT)
        right, first = judge(item, found, battery["documents"])
        count = kinds.setdefault(item["kind"], {"questions": 0, "right": 0, "right_first": 0, "silent": 0})
        for key, value in (("questions", 1), ("right", right), ("right_first", first), ("silent", not found)):
            count[key] += int(value)
        details.append({"id": item["id"], "kind": item["kind"], "question": item["question"], "right": right,
                        "found": [[p["source"], p["text"][:80]] for p in found]})
    missing = kinds.get("unanswerable", {"questions": 0, "right": 0})
    return {"questions": len(details), "right": sum(d["right"] for d in details),
            # The error that matters most: offering something when the documents do not say it.
            "false_answers": missing["questions"] - missing["right"], "kinds": kinds}, details


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.knowledge_eval", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=SPLITS)
    parser.add_argument("--details", action="store_true", help="also every question that went wrong")
    parser.add_argument("--battery", default=BATTERY)
    args = parser.parse_args(argv)
    try:
        summary, details = evaluate(load(args.battery), args.split)
    except (OSError, ValueError) as error:
        print(f"knowledge eval refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    if args.details:
        summary["wrong"] = [d for d in details if not d["right"]]
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
