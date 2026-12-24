"""One simulated business from the opportunity to the decision and its lesson.

    python3 -m orchestrator.business_case CASE.json

CASE.json, with the format of each module in its own header:

    {"kind": "synthetic", "as_of": "2026-03-01", "opportunity": <opportunity>, "plan": <experiment plan>,
     "result": <experiment result>, "weeks": [{"start": "2026-01-05", "counts": <funnel>}],
     "book": <cashflow>, "channel": "works", "blocker": null, "lessons": [<earlier lessons>]}

Only synthetic data: a real case needs the owner's permission first. Pieces that contradict each other are
refused instead of averaged. Exit code: 0 accepted, 2 refused.
"""

import argparse
import datetime
import json
import sys
from pathlib import Path

from . import cashflow, decision, experiment, funnel, opportunity
from .data_contract import is_slug, parse_date, read_json, require

LESSON_DAYS = 180
_CASE = {"kind", "as_of", "opportunity", "plan", "result", "weeks", "book", "channel", "blocker", "lessons"}
_LESSON = {"project", "kind", "decision", "reasons", "source", "created_at", "expires_at"}
_WEEK = datetime.timedelta(days=7)


def _total(weeks, plan):
    """Sum of consecutive weeks inside the experiment; one unknown week leaves the stage unknown."""
    require(type(weeks) is list and weeks, "weeks")
    expected = None
    for week in weeks:
        require(type(week) is dict and set(week) == {"start", "counts"}, "weeks_keys")
        start = parse_date(week["start"], "weeks_start")
        require(expected is None or start == expected, "weeks_not_consecutive")
        expected = start + _WEEK
        try:
            funnel.rates(week["counts"])
        except ValueError:
            raise ValueError("weeks_counts") from None
    require(parse_date(plan["start"]) <= parse_date(weeks[0]["start"]) and expected - datetime.timedelta(days=1)
            <= parse_date(plan["end"]), "weeks_outside_the_experiment")
    return {stage: None if any(w["counts"][stage] is None for w in weeks) else sum(w["counts"][stage] for w in weeks)
            for stage in funnel.STAGES}


def _check_lesson(lesson):
    require(type(lesson) is dict and set(lesson) == _LESSON and is_slug(lesson["project"]), "lesson_keys")
    require(lesson["decision"] in decision.DECISIONS and type(lesson["reasons"]) is list, "lesson_decision")
    require(parse_date(lesson["created_at"], "lesson_dates") < parse_date(lesson["expires_at"], "lesson_dates"),
            "lesson_dates")


def in_force(lessons, project, kind, today):
    """Lessons that still apply: same project, same kind of data, not expired, not repeated."""
    require(type(lessons) is list, "lessons")
    found = []
    for lesson in lessons:
        _check_lesson(lesson)
        if lesson["project"] == project and lesson["kind"] == kind and lesson not in found \
                and parse_date(lesson["created_at"]) <= today < parse_date(lesson["expires_at"]):
            found.append(lesson)
    return found


def _agree(plan, result, counts, book):
    """Refuse a case whose pieces tell different stories about the same weeks."""
    start, end = parse_date(plan["start"]), parse_date(plan["end"])
    if not (parse_date(book["period_start"]) <= start and end <= parse_date(book["period_end"])):
        raise ValueError("book_does_not_cover_the_experiment")
    if book["customers"] is not None and counts["clientes"] is not None:
        signed = sum(start <= parse_date(c["since"]) <= end for c in book["customers"])
        require(signed == counts["clientes"], "clients_do_not_match_the_book")
    if plan["measures"] == "payment" and None not in (book["receipts"], book["invoices"], result["successes"]):
        customer = {i["id"]: i["customer"] for i in book["invoices"]}
        paying = {customer[r["invoice"]] for r in book["receipts"]
                  if r["type"] == "collection" and parse_date(r["date"]) <= parse_date(result["read_at"])}
        require(result["successes"] <= len(paying), "payments_do_not_match_the_book")


def run(case, criteria=None):
    """The whole path. Same case and criteria, same answer."""
    require(type(case) is dict and set(case) == _CASE, "case_keys")
    require(case["kind"] == "synthetic", "only_synthetic_cases")
    today = parse_date(case["as_of"], "case_as_of")
    plan, result, book = case["plan"], case["result"], case["book"]
    try:
        evidence = opportunity.assess(case["opportunity"])
    except ValueError:
        raise ValueError("opportunity") from None
    require(case["opportunity"]["decision"] == "experiment", "opportunity_not_chosen")
    require(all(parse_date(e["date"]) <= today for e in case["opportunity"]["evidence"]), "evidence_in_the_future")
    tested = experiment.evaluate(plan, result)
    money = cashflow.compute(book)
    require(plan["kind"] == book["kind"] == case["kind"], "case_mixes_kinds")
    require(parse_date(result["read_at"]) <= today and parse_date(book["as_of"]) <= today, "case_as_of")
    counts = _total(case["weeks"], plan)
    _agree(plan, result, counts, book)
    chosen = decision.decide({"experiment": tested, "funnel": counts, "money": money, "channel": case["channel"],
                              "blocker": case["blocker"]}, criteria)
    lesson = {"project": plan["project"], "kind": case["kind"], "decision": chosen["decision"],
              "reasons": chosen["reasons"] or chosen["missing"], "source": tested["plan"],
              "created_at": case["as_of"],
              "expires_at": (today + datetime.timedelta(days=LESSON_DAYS)).isoformat()}
    return {"project": plan["project"], "kind": case["kind"], "as_of": case["as_of"],
            "opportunity": {**evidence, "segment": case["opportunity"]["segment"],
                            "problem": case["opportunity"]["problem"],
                            "counterevidence": case["opportunity"]["counterevidence"]},
            "plan": {k: plan[k] for k in ("offer", "price_eur", "success", "min_sample", "continue_from",
                                          "stop_below", "max_cost_eur")},
            "experiment": tested, "funnel": counts, "rates": funnel.rates(counts), "money": money,
            "decision": chosen, "lesson": lesson,
            "earlier_lessons": in_force(case["lessons"], plan["project"], case["kind"], today)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.business_case", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("case")
    parser.add_argument("--criteria", default=decision.CRITERIA)
    args = parser.parse_args(argv)
    try:
        case = read_json(Path(args.case).read_text(encoding="utf-8"))
        output = json.dumps(run(case, decision.load_criteria(args.criteria)), sort_keys=True, ensure_ascii=False)
    except (OSError, ValueError, TypeError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"business case refused: {reason}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
