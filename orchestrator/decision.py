"""Recommend what to do with one business: continue, change, stop, or gather the missing figure.

    python3 -m orchestrator.decision FACTS.json [--criteria decision_criteria.json]

FACTS.json joins what the other modules returned:

    {"experiment": <experiment.evaluate>, "funnel": <counts of funnel.STAGES>, "money": <cashflow.compute>,
     "channel": "works" | "unproven" | "none", "blocker": null | "legal" | "safety"}

The experiment decides first, by the rule written before it began. The figures can only make the answer
more careful: good numbers never rescue an experiment that failed or did not finish. What is unknown is
asked for, never assumed. It recommends; the owner decides. Exit code: 0 accepted, 2 refused.
"""

import argparse
import json
import sys
from pathlib import Path

from . import experiment, funnel
from .data_contract import KINDS, is_number, parse_date, read_json, require

CRITERIA = Path(__file__).with_name("decision_criteria.json")
DECISIONS = ("continue", "change", "stop", "gather")
CHANNELS = ("works", "unproven", "none")
BLOCKERS = ("legal", "safety")
_LIMITS = {"min_gross_margin", "max_monthly_churn", "min_customer_months", "min_ltv_to_cac", "max_payback_months",
           "max_overdue_share"}
_FACTS = {"experiment", "funnel", "money", "channel", "blocker"}
_MONEY = ("collected_eur", "net_cash_eur", "overdue_eur", "overdue_share", "monthly_churn", "customer_months", "gross_margin",
          "gross_margin_full")
_UNIT = ("ltv_to_cac", "payback_months")
# The furthest stage anyone reached, from the end: where the sale gets stuck.
_STUCK = (("clientes", "clients_not_paying"), ("propuestas", "offer_not_accepted"),
          ("reuniones", "meetings_without_offer"), ("respuestas", "replies_without_meeting"),
          ("contactos", "contacts_without_reply"))


def check_criteria(criteria):
    require(type(criteria) is dict and set(criteria) == {"status", "approved_at", "note", "values"}, "criteria_keys")
    require(criteria["status"] in ("proposed", "approved"), "criteria_status")
    require((criteria["status"] == "approved") == (criteria["approved_at"] is not None), "criteria_approved_at")
    if criteria["approved_at"] is not None:
        parse_date(criteria["approved_at"], "criteria_approved_at")
    values = criteria["values"]
    require(type(values) is dict and set(values) == _LIMITS, "criteria_values")
    require(all(is_number(v) and v >= 0 for v in values.values()), "criteria_values")
    require(all(values[k] <= 1 for k in ("min_gross_margin", "max_monthly_churn", "max_overdue_share")),
            "criteria_values")
    return criteria


def load_criteria(path=CRITERIA):
    return check_criteria(read_json(Path(path).read_text(encoding="utf-8")))


def _check(facts):
    require(type(facts) is dict and set(facts) == _FACTS, "facts_keys")
    tested, money = facts["experiment"], facts["money"]
    require(type(tested) is dict and {"project", "kind", "verdict", "measures"} <= set(tested), "facts_experiment")
    require(tested["verdict"] in ("continue", "change", "stop", "insufficient")
            and tested["measures"] in experiment.MEASURES and tested["kind"] in KINDS, "facts_experiment")
    require(type(money) is dict and {"project", "kind", "unit", "unit_full", *_MONEY} <= set(money), "facts_money")
    require(all(type(money[k]) is dict and set(_UNIT) <= set(money[k]) for k in ("unit", "unit_full")), "facts_money")
    numbers = [money[k] for k in _MONEY] + [money[u][k] for u in ("unit", "unit_full") for k in _UNIT]
    require(all(v is None or is_number(v) for v in numbers), "facts_money")
    # A real sale must not be backed by an invented experiment, nor one project by another.
    require(tested["project"] == money["project"], "facts_of_two_projects")
    require(tested["kind"] == money["kind"], "facts_of_two_kinds")
    try:
        funnel.rates(facts["funnel"])
    except ValueError:
        raise ValueError("facts_funnel") from None
    require(facts["channel"] in CHANNELS, "facts_channel")
    require(facts["blocker"] is None or facts["blocker"] in BLOCKERS, "facts_blocker")


def _without_sales(counts):
    """(decision, reasons, missing) when nothing was collected."""
    for reached, reason in _STUCK:
        if counts[reached] is None:
            return "gather", [], [f"funnel.{reached}"]
        if counts[reached] > 0:
            return "change", [reason], []
    return "gather", ["nobody_contacted"], []


def _with_sales(money, limits):
    """(reasons to change, missing figures) of a business that already collects."""
    full = money["gross_margin_full"] is not None
    margin = money["gross_margin_full"] if full else money["gross_margin"]
    unit = money["unit_full"] if full else money["unit"]
    reasons, missing = [], []

    def judge(value, wrong, reason, name):
        if value is None:
            missing.append(name)
        elif wrong(value):
            reasons.append(reason)

    # A good margin does not pay the bills when more goes out than comes in.
    judge(money["net_cash_eur"], lambda v: v < 0, "spends_more_than_it_collects", "money.net_cash_eur")
    judge(money["overdue_share"], lambda v: v > limits["max_overdue_share"], "collects_late", "money.overdue_share")
    judge(margin, lambda v: v < limits["min_gross_margin"], "delivery_too_expensive", "money.gross_margin")
    enough = (money["customer_months"] or 0) >= limits["min_customer_months"]
    # One loss among three customers is not a rate, and neither is none.
    churn = money["monthly_churn"] if enough else None
    judge(churn, lambda v: v > limits["max_monthly_churn"], "customers_leave", "money.monthly_churn")
    judge(unit["payback_months"], lambda v: v > limits["max_payback_months"], "acquisition_too_expensive",
          "money.payback_months")
    # No lifetime value without losses, and no ratio when customers came for free.
    if churn and unit["payback_months"] != 0:
        judge(unit["ltv_to_cac"], lambda v: v < limits["min_ltv_to_cac"], "acquisition_too_expensive",
              "money.ltv_to_cac")
    if not full:
        missing.append("money.owner_time")
    return list(dict.fromkeys(reasons)), missing


def decide(facts, criteria=None):
    """One recommendation with its reasons. Same facts and criteria, same answer."""
    criteria = load_criteria() if criteria is None else check_criteria(criteria)
    _check(facts)
    tested, money, counts = facts["experiment"], facts["money"], facts["funnel"]
    collected, verdict = money["collected_eur"], tested["verdict"]
    reasons, missing, grow = [], [], False

    if facts["blocker"]:
        decision, reasons = "stop", [f"blocked_{facts['blocker']}"]
    elif verdict == "stop":
        decision, reasons = "stop", ["experiment_failed"]
    elif facts["channel"] == "none":
        decision, reasons = "stop", ["no_channel"]
    elif verdict == "insufficient":
        decision, missing = "gather", ["experiment.result"]
    elif collected is None:
        decision, missing = "gather", ["money.collected_eur"]
    elif collected <= 0:
        decision, reasons, missing = _without_sales(counts)
        if verdict == "continue" and tested["measures"] == "interest" and counts["clientes"] == counts["propuestas"] == 0:
            # Interest was all it tested, and nobody has been asked to pay yet.
            decision, reasons, missing = "continue", ["interest_is_not_payment"], []
        elif verdict == "change" and decision != "change":
            decision, reasons = "change", ["experiment_between_thresholds", *reasons]
    else:
        reasons, missing = _with_sales(money, criteria["values"])
        if verdict == "change":
            reasons.insert(0, "experiment_between_thresholds")
        if reasons:
            decision = "change"
        elif "money.gross_margin" in missing:
            decision = "gather"
        else:
            decision, reasons = "continue", ["collects_with_margin"]
            grow = not missing and facts["channel"] == "works"
    return {"project": money["project"], "kind": money["kind"], "decision": decision, "reasons": reasons,
            "missing": missing, "may_grow": grow, "criteria": criteria["values"],
            "criteria_status": criteria["status"]}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.decision", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("facts")
    parser.add_argument("--criteria", default=CRITERIA)
    args = parser.parse_args(argv)
    try:
        facts = read_json(Path(args.facts).read_text(encoding="utf-8"))
        output = json.dumps(decide(facts, load_criteria(args.criteria)), sort_keys=True)
    except (OSError, ValueError, TypeError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"decision refused: {reason}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
