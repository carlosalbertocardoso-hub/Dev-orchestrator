"""One business experiment, judged by the rule that was written before it started.

    python3 -m orchestrator.experiment plan PLAN.json             # checks it and prints its fingerprint
    python3 -m orchestrator.experiment result PLAN.json RESULT.json

PLAN.json:

    {"id": "exp-1", "project": "demo", "kind": "synthetic", "segment": "...", "offer": "...", "price_eur": 90,
     "because": "...", "method": "manual_service", "measures": "payment", "success": "...",
     "registered_at": "2026-01-02", "start": "2026-01-05", "end": "2026-02-01",
     "min_sample": 10, "continue_from": 0.2, "stop_below": 0.05, "max_cost_eur": 100}

RESULT.json; `plan` is the fingerprint, and an unknown number is null:

    {"plan": "<sha256>", "read_at": "2026-02-02", "sample": 12, "successes": 3, "cost_eur": 40}

The verdict is `continue`, `change`, `stop` or `insufficient`. Any later change to the plan changes its
fingerprint, so the old result no longer fits it. The fingerprint proves the plan came first only if it
was saved somewhere with a date of its own, such as a commit. Exit code: 0 accepted, 2 refused.
"""

import argparse
import json
import math
import sys
from hashlib import sha256
from pathlib import Path

from .data_contract import KINDS, has_personal_data, is_number, is_slug, is_text, parse_date, read_json, require
from .redaction import has_secret

# From cheap to expensive.
METHODS = ("research", "interviews", "offer_page", "manual_service", "deposit", "minimum_product")
# What a success shows. Interest is not payment, and one payment is not retention.
MEASURES = ("interest", "commitment", "payment", "repeat_payment")
_TEXTS = ("segment", "offer", "because", "success")
_PLAN = {"id", "project", "kind", "price_eur", "method", "measures", "registered_at", "start", "end",
         "min_sample", "continue_from", "stop_below", "max_cost_eur", *_TEXTS}
_RESULT = {"plan", "read_at", "sample", "successes", "cost_eur"}


def _amount(value, code):
    require(value is None or (is_number(value) and value >= 0), code)


def _count(value, code):
    require(value is None or (type(value) is int and value >= 0), code)


def check_plan(plan):
    """Raise ValueError unless the plan leaves nothing to decide after seeing the result."""
    require(type(plan) is dict and set(plan) == _PLAN, "plan_keys")
    require(is_slug(plan["id"]) and is_slug(plan["project"]), "plan_alias")
    require(plan["kind"] in KINDS, "plan_kind")
    for name in _TEXTS:
        require(is_text(plan[name]), f"plan_{name}")
        require(not has_secret(plan[name]) and not has_personal_data(plan[name]), f"plan_{name}_private")
    require(plan["method"] in METHODS, "plan_method")
    require(plan["measures"] in MEASURES, "plan_measures")
    for name in ("price_eur", "max_cost_eur"):
        require(plan[name] is not None, f"plan_{name}")
        _amount(plan[name], f"plan_{name}")
    registered, start, end = (parse_date(plan[k], f"plan_{k}") for k in ("registered_at", "start", "end"))
    require(registered <= start <= end, "plan_dates")
    require(type(plan["min_sample"]) is int and plan["min_sample"] > 0, "plan_min_sample")
    low, high = plan["stop_below"], plan["continue_from"]
    require(is_number(low) and is_number(high) and 0 <= low <= high <= 1 and high > 0, "plan_thresholds")
    return plan


def fingerprint(plan):
    check_plan(plan)
    return sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def interval(successes, sample):
    """95 % Wilson interval of the rate: how little a small sample says."""
    z = 1.96
    rate, spread = successes / sample, z * z / sample
    middle = (rate + spread / 2) / (1 + spread)
    half = z * math.sqrt(rate * (1 - rate) / sample + spread / (4 * sample)) / (1 + spread)
    return [round(max(0.0, middle - half), 4), round(min(1.0, middle + half), 4)]


def evaluate(plan, result):
    """Apply the rule of the plan to its result. Same input, same answer."""
    expected = fingerprint(plan)
    require(type(result) is dict and set(result) == _RESULT, "result_keys")
    require(result["plan"] == expected, "result_of_another_plan")
    read_at = parse_date(result["read_at"], "result_read_at")
    sample, successes, cost = result["sample"], result["successes"], result["cost_eur"]
    _count(sample, "result_sample")
    _count(successes, "result_successes")
    _amount(cost, "result_cost_eur")
    require(sample is None or successes is None or successes <= sample, "result_more_successes_than_sample")

    known = sample is not None and successes is not None
    reasons = []
    if read_at <= parse_date(plan["end"]):
        reasons.append("not_finished")  # stopping at a good moment would bias the result
    if not known:
        reasons.append("result_unknown")
    elif sample < plan["min_sample"]:
        reasons.append("sample_too_small")
    rate = successes / sample if known and sample else None
    if reasons:
        verdict = "insufficient"
    elif rate >= plan["continue_from"]:
        verdict, reasons = "continue", ["reached_continue"]
    elif rate < plan["stop_below"]:
        verdict, reasons = "stop", ["below_stop"]
    else:
        verdict, reasons = "change", ["between_thresholds"]
    return {"id": plan["id"], "project": plan["project"], "kind": plan["kind"], "plan": expected,
            "verdict": verdict, "reasons": reasons, "measures": plan["measures"],
            "sample": sample, "successes": successes, "rate": None if rate is None else round(rate, 4),
            "interval_95": interval(successes, sample) if rate is not None else None,
            "over_budget": None if cost is None else cost > plan["max_cost_eur"]}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.experiment", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="check a plan and print its fingerprint").add_argument("plan")
    judge = commands.add_parser("result", help="apply the rule of the plan")
    judge.add_argument("plan")
    judge.add_argument("result")
    args = parser.parse_args(argv)
    try:
        plan = read_json(Path(args.plan).read_text(encoding="utf-8"))
        if args.command == "plan":
            output = {"id": check_plan(plan)["id"], "plan": fingerprint(plan)}
        else:
            output = evaluate(plan, read_json(Path(args.result).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"experiment refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
