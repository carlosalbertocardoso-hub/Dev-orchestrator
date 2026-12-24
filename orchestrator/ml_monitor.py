"""Watch the model in use with the weeks that came after its test. It warns and proposes; it changes nothing.

    python3 -m orchestrator.ml_monitor REGISTRY.json CARD.json ROWS.json

ROWS.json is a newer version of the same series; a result still unknown is null and is waited for, never
counted as a hit or as an error. Exit code: 0 normal or waiting, 1 degraded or bad data, 3 a look is needed,
2 refused.
"""

import argparse
import json
import math
import sys
from pathlib import Path

from . import ml_contract, ml_forecast, ml_registry
from .data_contract import read_json, require

WINDOW = 13  # last weeks with a known result
MIN_RESULTS = 8
# Measured with 300 invented series without any change: with 13 weeks, 1.25 warned in 21 % of them and 1.5
# in 4 %. Both saw a fall of 10 % in at least 99 %. So 1.25 only asks for a look.
LOOK, DEGRADED = 1.25, 1.5
MAX_MISSING = 0.2
FAR, MAX_FAR = 3.0, 0.2  # yearly changes further than 3 deviations from the usual one, and the share accepted
MIN_PAST = 26
NEW_WEEKS_TO_TRAIN = 26
EXIT = {"normal": 0, "waiting": 0, "degraded": 1, "bad_data": 1, "look": 3}


def _far_values(season, before, weeks, history):
    """Share of values whose change over a year is unlike the usual one; None without enough past.

    Comparing the change, not the value, keeps a series that simply grows from raising a warning for ever.
    """
    def changes(some):
        return [history[w] - history[w - season] for w in some
                if history.get(w) is not None and history.get(w - season) is not None]
    usual, now = changes(before), changes(weeks)
    if len(usual) < MIN_PAST or not now:
        return None
    mean = sum(usual) / len(usual)
    spread = math.sqrt(sum((c - mean) ** 2 for c in usual) / len(usual))
    return sum(abs(c - mean) > FAR * spread for c in now) / len(now)


def watch(entry, card, rows):
    """State of one registered model: normal, look, degraded, bad_data or waiting, with its reasons."""
    quality = ml_contract.check_rows(card, rows)
    require(card["dataset_id"] == entry["dataset"]["reference"].split("@")[0], "other_dataset")
    metric = next(iter(entry["result"]["test"]))
    model, registered = entry["model"], entry["result"]["test"][metric]
    history = {row[card["time_column"]]: row[card["target"]] for row in rows}
    after = entry["result"]["segments"][-1]["to"]
    weeks = [w for w in history if w > after]
    # Results arrive late: only those between known ones are really missing.
    last = max((w for w in weeks if history[w] is not None), default=after)
    settled = [w for w in weeks if w <= last]
    errors = ml_forecast._errors(model, settled, history)
    recent = sorted(errors)[-WINDOW:]
    score = ml_forecast.measure([errors[w] for w in recent])
    missing = sum(w not in errors for w in settled) / len(settled) if settled else None
    window = [w for w in settled if w > last - WINDOW]
    far = _far_values(model["season"], [w for w in history if w <= after], window, history)
    simple = {**model, "family": "seasonal_naive", "features": [], "parameters": {}}
    rule = ml_forecast._errors(simple, recent, history)
    enough = len(recent) >= MIN_RESULTS
    ratio = score[metric] / registered if enough and registered else None

    reasons = []
    if missing is not None and missing > MAX_MISSING:
        reasons.append("too_many_weeks_without_result")
    if ratio is not None and ratio >= LOOK:
        reasons.append("error_much_higher" if ratio >= DEGRADED else "error_somewhat_higher")
    if enough and not registered and score[metric] > 0:
        reasons.append("error_much_higher")
    if far is not None and far > MAX_FAR:
        reasons.append("values_unlike_the_past")
    if "error_much_higher" in reasons:
        state = "degraded"
    elif "too_many_weeks_without_result" in reasons:
        state = "bad_data"
    elif reasons:
        state = "look"
    else:
        state = "normal" if enough else "waiting"

    proposals = []
    if state == "degraded":
        proposals.append("find_out_what_changed")
        if model["family"] != "seasonal_naive" and len(rule) == len(recent) \
                and ml_forecast.measure(list(rule.values()))[metric] < score[metric]:
            proposals.append("go_back_to_the_simple_rule")
        if len(errors) >= NEW_WEEKS_TO_TRAIN:
            proposals.append("train_a_new_candidate")
    elif state == "bad_data":
        proposals.append("repair_the_data_before_judging_the_model")
    elif state == "look":
        proposals.append("look_again_next_week")
    return ml_forecast._rounded({
        "model": {"number": entry["number"], "name": model["name"]}, "state": state, "reasons": reasons,
        "proposals": proposals, "changes_made": [], "dataset": ml_contract.reference(card),
        "synthetic": card["origin"] == "generated",
        "evidence": {"metric": metric, "registered": registered, "recent": score[metric] if enough else None,
                     "ratio": ratio, "bias": score["bias"] if enough else None, "weeks_judged": len(recent),
                     "weeks_waiting": len(weeks) - len(settled), "missing_share": missing,
                     "values_unlike_the_past": far, "outliers": quality["target_outliers"]}})


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ml_monitor", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("registry", "card", "rows"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args(argv)
    try:
        registry, card, rows = (read_json(p.read_text(encoding="utf-8")) for p in (args.registry, args.card, args.rows))
        entry = ml_registry.champion(ml_registry.check(registry))
        require(entry, "no_model_in_use")
        ml_contract.check_card(card)
        require(card["project"] == registry["project"], "other_project")
        result = watch(entry, card, rows)
    except (OSError, ValueError, OverflowError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"ml monitor refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1))
    return EXIT[result["state"]]


if __name__ == "__main__":
    sys.exit(main())
