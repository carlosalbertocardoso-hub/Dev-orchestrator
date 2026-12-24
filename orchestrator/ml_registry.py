"""Register of models: one in use, every attempt kept, and a way back that is tested before moving.

    python3 -m orchestrator.ml_registry REGISTRY.json show
    python3 -m orchestrator.ml_registry REGISTRY.json register EXPERIMENT.json CARD.json ROWS.json
    python3 -m orchestrator.ml_registry REGISTRY.json promote NUMBER [--approval TEXT]
    python3 -m orchestrator.ml_registry REGISTRY.json rollback --reason TEXT

`register` runs the comparison itself, against the model in use. A good candidate is only proposed: nothing
is replaced until `promote`. With data that is not invented, `promote` needs the owner's approval, written
by whoever runs it: it leaves a record, it does not prove who gave it. Exit code: 0 done, 2 refused.
"""

import argparse
import copy
import datetime
import json
import os
import sys
from pathlib import Path

from . import ml_contract, ml_forecast
from .data_contract import has_personal_data, is_slug, is_text, parse_moment, read_json, require
from .redaction import has_secret

STATUSES = ("candidate", "rejected", "champion", "retired")
_REGISTRY = {"schema", "project", "entries", "line", "events"}
_ENTRY = {"number", "model", "model_sha256", "status", "decision", "reasons", "experiment_id", "experiment_sha256",
          "dataset", "code_sha256", "result", "test_observations", "reference_sha256", "earlier_uses_of_this_test",
          "test_key", "registered_at"}


def empty(project):
    require(is_slug(project), "registry_project")
    return {"schema": 1, "project": project, "entries": [], "line": [], "events": []}


def works(model):
    """Whether the saved model really answers, once written and read again."""
    try:
        saved = read_json(json.dumps(model))
        history = {week: 100 + week % 7 for week in range(600 - saved["horizon"] + 1)}
        answer = ml_forecast.predict(saved, 600, history)
        return answer["value"] is not None and answer["source"] == saved["name"]
    except (ValueError, KeyError, TypeError, OverflowError):
        return False


def decide(report, name):
    """(decision, reasons) for one candidate: propose, keep the current one, reject, or unknown."""
    promotion, metric = report["experiment"]["promotion"], report["experiment"]["metrics"]["primary"]
    result, reference = report["results"][name], report["results"][report["reference"]]
    require(result["role"] == "candidate", "not_a_candidate")
    gain, interval = result["gain"], result["gain_90"]
    worse = []
    if result["test"][metric] > reference["test"][metric]:
        worse.append("worse_than_the_model_in_use")
    if result["test"][metric] > report["results"][report["baseline"]]["test"][metric]:
        worse.append("worse_than_the_simple_rule")
    limit = 1 + promotion["max_segment_regression"]
    if any(ours[metric] > limit * theirs[metric] for ours, theirs in zip(result["segments"], reference["segments"])):
        worse.append("worse_in_a_segment")
    if report["test_observations"] < promotion["min_test_observations"]:
        return "unknown", ["too_few_observations", *worse]
    if worse:
        return "reject", worse
    if gain is None or interval is None:
        return "unknown", ["gain_cannot_be_measured"]
    small = [reason for reason, true in (("gain_too_small", gain < promotion["min_relative_gain"]),
                                         ("gain_may_be_noise", interval[0] <= 0)) if true]
    return ("keep", small) if small else ("propose", [])


def check(registry):
    """Refuse a register that contradicts itself or was edited by hand."""
    require(type(registry) is dict and set(registry) == _REGISTRY and registry["schema"] == 1, "registry_keys")
    require(is_slug(registry["project"]), "registry_project")
    entries, line = registry["entries"], registry["line"]
    require(type(entries) is list and type(line) is list and type(registry["events"]) is list, "registry_lists")
    for number, entry in enumerate(entries, 1):
        require(type(entry) is dict and set(entry) == _ENTRY and entry["number"] == number, "registry_entry")
        require(entry["status"] in STATUSES, "registry_status")
        ml_forecast.check_model(entry["model"])
        require(ml_contract.digest(entry["model"]) == entry["model_sha256"], "registry_model_changed")
    require(all(type(n) is int and 0 < n <= len(entries) for n in line) and len(set(line)) == len(line),
            "registry_line")
    require(bool(entries) == bool(line), "registry_without_model_in_use")
    in_use = [e["number"] for e in entries if e["status"] == "champion"]
    require(in_use == line[-1:], "registry_champion")
    return registry


def champion(registry):
    return registry["entries"][registry["line"][-1] - 1] if registry["line"] else None


def register(registry, report, models, now):
    """New register with every model of the report, good or bad. The first simple rule becomes the one in use."""
    check(registry)
    parse_moment(now, "moment")
    experiment, current = report["experiment"], champion(registry)
    require(experiment["project"] == registry["project"], "other_project")
    require(ml_contract.digest(experiment) == report["experiment_sha256"], "report_changed")
    require(set(models) == set(report["results"]) and all(
        ml_contract.digest(models[n]) == r["model_sha256"] for n, r in report["results"].items()), "report_changed")
    if current is None:
        require(report["reference"] == report["baseline"], "not_compared_with_the_model_in_use")
    else:
        require(report["reference"] == "champion"
                and report["results"]["champion"]["model_sha256"] == current["model_sha256"],
                "not_compared_with_the_model_in_use")
    result = copy.deepcopy(registry)
    # Looking many times at the same test ends up choosing by luck, so every look is counted.
    test_key = ml_contract.digest([report["dataset"]["sha256"], experiment["split"]])
    looks = {(e["experiment_sha256"], e["reference_sha256"]) for e in registry["entries"] if e["test_key"] == test_key}
    reference = report["results"][report["reference"]]["model_sha256"]
    require((report["experiment_sha256"], reference) not in looks, "already_registered")
    for name, outcome in report["results"].items():
        first_rule = current is None and name == report["baseline"]
        if outcome["role"] != "candidate" and not first_rule:
            continue
        if first_rule:
            require(works(models[name]), "simple_rule_does_not_work")
            decision, reasons, status = "start", ["first_simple_rule"], "champion"
        else:
            decision, reasons = decide(report, name)
            if not works(models[name]):
                decision, reasons = "reject", [*reasons, "does_not_answer"]
            status = "candidate" if decision == "propose" else "rejected"
        number = len(result["entries"]) + 1
        result["entries"].append({
            "number": number, "model": models[name], "model_sha256": outcome["model_sha256"], "status": status,
            "decision": decision, "reasons": reasons, "experiment_id": experiment["experiment_id"],
            "experiment_sha256": report["experiment_sha256"], "dataset": report["dataset"],
            "code_sha256": report["code_sha256"], "result": outcome,
            "test_observations": report["test_observations"], "reference_sha256": reference,
            "earlier_uses_of_this_test": len(looks), "test_key": test_key, "registered_at": now})
        if first_rule:
            result["line"].append(number)
            result["events"].append({"at": now, "event": "start", "from": None, "to": number, "note": None})
    return check(result)


def _note(text, code):
    require(is_text(text) and len(text) <= 300 and not has_secret(text) and not has_personal_data(text), code)
    return text


def promote(registry, number, now, approval=None):
    """Put a proposed candidate in use, after testing that the current one could come back."""
    check(registry)
    parse_moment(now, "moment")
    require(type(number) is int and 0 < number <= len(registry["entries"]), "no_such_model")
    result = copy.deepcopy(registry)
    entry, current = result["entries"][number - 1], champion(result)
    require(entry["status"] == "candidate", "not_a_proposed_candidate")
    require(entry["reference_sha256"] == current["model_sha256"], "the_model_in_use_has_changed")
    if approval is not None:
        _note(approval, "approval")
    require(entry["dataset"]["origin"] == "generated" or approval is not None, "needs_the_owner")
    require(works(entry["model"]), "candidate_does_not_answer")
    require(works(current["model"]), "no_way_back")
    entry["status"], current["status"] = "champion", "retired"
    result["line"].append(number)
    result["events"].append({"at": now, "event": "promote", "from": current["number"], "to": number,
                             "note": approval})
    return check(result)


def rollback(registry, reason, now):
    """Return to the model that was in use before the current one."""
    check(registry)
    parse_moment(now, "moment")
    _note(reason, "reason")
    require(len(registry["line"]) > 1, "nothing_to_go_back_to")
    result = copy.deepcopy(registry)
    left = result["entries"][result["line"].pop() - 1]
    back = result["entries"][result["line"][-1] - 1]
    require(works(back["model"]), "no_way_back")
    left["status"], back["status"] = "retired", "champion"
    result["events"].append({"at": now, "event": "rollback", "from": left["number"], "to": back["number"],
                             "note": reason})
    return check(result)


def summary(registry):
    current = champion(registry)
    return {"project": registry["project"], "in_use": current and {"number": current["number"],
                                                                   "name": current["model"]["name"]},
            "models": [{k: e[k] for k in ("number", "status", "decision", "reasons", "experiment_id",
                                          "earlier_uses_of_this_test")} | {"name": e["model"]["name"],
                                                                           "test": e["result"]["test"],
                                                                           "gain": e["result"].get("gain")}
                       for e in registry["entries"]],
            "events": registry["events"]}


def save(path, registry):
    """Write the whole file or nothing."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(check(registry), indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ml_registry", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("registry", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show")
    adding = commands.add_parser("register")
    for name in ("experiment", "card", "rows"):
        adding.add_argument(name, type=Path)
    moving = commands.add_parser("promote")
    moving.add_argument("number", type=int)
    moving.add_argument("--approval")
    commands.add_parser("rollback").add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        def load(path):
            return read_json(path.read_text(encoding="utf-8"))
        if args.command == "register":
            experiment, card, rows = load(args.experiment), load(args.card), load(args.rows)
            ml_contract.check_experiment(experiment, card)
            registry = check(load(args.registry)) if args.registry.exists() else empty(experiment["project"])
            current = champion(registry)
            report, models = ml_forecast.run(experiment, card, rows, current and current["model"])
            registry = register(registry, report, models, now)
        else:
            registry = check(load(args.registry))
            if args.command == "promote":
                registry = promote(registry, args.number, now, args.approval)
            elif args.command == "rollback":
                registry = rollback(registry, args.reason, now)
        if args.command != "show":
            save(args.registry, registry)
    except (OSError, ValueError, OverflowError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"ml registry refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(summary(registry), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
