"""Alerts of a portfolio of projects, and where to work next.

    python3 -m orchestrator.portfolio PORTFOLIO.json

PORTFOLIO.json; `seen` are the alert ids of the previous run, and null is unknown:

    {"kind": "synthetic", "as_of": "2026-03-01", "seen": [],
     "projects": [{"card": <project_card>, "previous": {"cash_collected_eur": 0, "cost_eur": 0},
                   "last_activity": "2026-02-27", "exit_met": false,
                   "incidents": [{"id": "i1", "type": "outage", "opened": "2026-02-20", "closed": null}],
                   "failed_charges": [{"id": "f1", "opened": "2026-02-20", "closed": null}],
                   "kpi": {"name": "reservas", "value": 5, "min": 3, "max": null, "sample": 40, "min_sample": 30}}],
     "work": [{"id": "w1", "project": "demo", "text": "Llamar", "impact": 4, "confidence": 3, "effort": 2,
               "rule": null}]}

Missing data is a gap to fill, never an alarm. Work of a paused or frozen project is held, whatever its
score: only the owner reactivates it. It recommends and changes nothing. Exit code: 0 accepted, 2 refused.
"""

import argparse
import json
import sys
from pathlib import Path

from . import priority, project_card
from .data_contract import KINDS, is_number, is_slug, is_text, parse_date, read_json, require

INACTIVE_DAYS = 14
INCIDENTS = ("outage", "security", "unexpected_spend")
# In the order they deserve attention.
LEVELS = ("now", "today", "stop", "question", "week", "gap")
EARLY = ("discovery", "validation")
_PORTFOLIO = {"kind", "as_of", "seen", "projects", "work"}
_PROJECT = {"card", "previous", "last_activity", "exit_met", "incidents", "failed_charges", "kpi"}
_KPI = {"name", "value", "min", "max", "sample", "min_sample"}
_WORK = {"id", "project", "text", "impact", "confidence", "effort", "rule"}


def _open(rows, today, code, types=None):
    """Rows still open, oldest first."""
    require(type(rows) is list, code)
    keys, seen, still = {"id", "opened", "closed"} | ({"type"} if types else set()), set(), []
    for row in rows:
        require(type(row) is dict and set(row) == keys and is_slug(row["id"]) and row["id"] not in seen, code)
        seen.add(row["id"])
        require(types is None or row["type"] in types, code)
        opened = parse_date(row["opened"], code)
        require(opened <= today, code)
        if row["closed"] is None:
            still.append((opened, row))
        else:
            require(opened <= parse_date(row["closed"], code) <= today, code)
    return [row for _, row in sorted(still, key=lambda pair: (pair[0], pair[1]["id"]))]


def _kpi(kpi):
    """(level, type) of the main figure, or None when it is fine."""
    if kpi is None:
        return "gap", "kpi_missing"
    require(type(kpi) is dict and set(kpi) == _KPI and is_text(kpi["name"]), "kpi_keys")
    require(all(kpi[k] is None or is_number(kpi[k]) for k in ("value", "min", "max")), "kpi_number")
    require(type(kpi["min_sample"]) is int and kpi["min_sample"] >= 0, "kpi_sample")
    require(kpi["sample"] is None or (type(kpi["sample"]) is int and kpi["sample"] >= 0), "kpi_sample")
    low, high, value = kpi["min"], kpi["max"], kpi["value"]
    require(low is not None or high is not None, "kpi_without_limits")
    require(low is None or high is None or low <= high, "kpi_limits")
    if value is None:
        return "gap", "kpi_unknown"
    if kpi["sample"] is None or kpi["sample"] < kpi["min_sample"]:
        return "gap", "kpi_sample_too_small"
    if (low is not None and value < low) or (high is not None and value > high):
        return "week", "kpi_outside_limits"
    return None


def _alerts(entry, today):
    """[(level, type, reference)] of one project. The reference tells one episode from the next."""
    card = entry["card"]
    active = card["status"] == "active"
    # A pause does not stop an outage, a leak or a customer whose charge failed.
    found = [("now", row["type"], row["id"]) for row in _open(entry["incidents"], today, "incidents", INCIDENTS)]
    found += [("today", "charge_failed", row["id"])
              for row in _open(entry["failed_charges"], today, "failed_charges")]
    kpi, last = _kpi(entry["kpi"]), entry["last_activity"]
    require(entry["exit_met"] in (True, False, None) and type(entry["exit_met"]) is not int, "exit_met")
    if last is not None:
        last = parse_date(last, "last_activity")
        require(last <= today, "last_activity")
    if not active:
        return found
    if entry["exit_met"]:
        found.append(("stop", "exit_criterion_met", ""))
    elif entry["exit_met"] is None:
        found.append(("gap", "exit_criterion_unknown", ""))
    if last is None:
        found.append(("gap", "activity_unknown", ""))
    elif (today - last).days >= INACTIVE_DAYS:
        found.append(("question", "inactive", last.isoformat()))
    if kpi:
        found.append((*kpi, ""))
    due = card["next_action"]["due"]
    if due is not None and parse_date(due) < today:
        found.append(("week", "next_action_overdue", due))
    found += [("gap", "field_missing", name) for name in project_card.validate(card)["missing"]]
    return found


def _change(entry, name):
    before, after = entry["previous"][name], entry["card"][name]
    return None if before is None or after is None else round(after - before, 2)


def _focus(projects, work):
    """One main project and one being validated, each with a single next step; the rest waits."""
    ranking = priority.rank([{k: item[k] for k in priority.KEYS} for item in work])
    by_id = {item["id"]: item for item in work}
    chosen, later, held = {"main": None, "validation": None}, [], []
    for item in ranking["ranked"]:
        name, text = (by_id[item["id"]][k] for k in ("project", "text"))
        entry = projects[name]
        step = {"project": name, "text": text, **item}
        slot = "validation" if entry["card"]["phase"] in EARLY else "main"
        if entry["card"]["status"] != "active" or entry["exit_met"]:
            held.append(step)
        elif chosen[slot] is None:
            chosen[slot] = step
        else:
            later.append(step)
    return {**chosen, "later": later, "held": held,
            "incomplete": [{"project": by_id[i]["project"], "text": by_id[i]["text"], "id": i}
                           for i in ranking["incomplete"]]}


def review(portfolio):
    """Alerts in order of attention, totals and focus. Same portfolio, same answer."""
    require(type(portfolio) is dict and set(portfolio) == _PORTFOLIO, "portfolio_keys")
    require(portfolio["kind"] in KINDS, "portfolio_kind")
    today = parse_date(portfolio["as_of"], "portfolio_as_of")
    seen = portfolio["seen"]
    require(type(seen) is list and all(type(i) is str for i in seen), "portfolio_seen")
    require(type(portfolio["projects"]) is list, "portfolio_projects")
    projects, alerts, summary = {}, [], []
    for entry in portfolio["projects"]:
        require(type(entry) is dict and set(entry) == _PROJECT, "project_keys")
        try:
            margin = project_card.validate(entry["card"])["margin_eur"]
        except ValueError:
            raise ValueError("project_card") from None
        name = entry["card"]["project"]
        require(is_slug(name) and name not in projects, "project_name")
        previous = entry["previous"]
        require(type(previous) is dict and set(previous) == {"cash_collected_eur", "cost_eur"}
                and all(v is None or is_number(v) for v in previous.values()), "project_previous")
        projects[name] = entry
        for level, kind, reference in _alerts(entry, today):
            code = ":".join(filter(None, (name, kind, reference)))
            alerts.append({"id": code, "project": name, "level": level, "type": kind, "reference": reference or None,
                           "new": code not in seen})
        summary.append({"project": name, "phase": entry["card"]["phase"], "status": entry["card"]["status"],
                        "cash_collected_eur": entry["card"]["cash_collected_eur"],
                        "cost_eur": entry["card"]["cost_eur"], "margin_eur": margin,
                        "cash_change_eur": _change(entry, "cash_collected_eur"),
                        "cost_change_eur": _change(entry, "cost_eur"),
                        "next_action": entry["card"]["next_action"]})
    alerts.sort(key=lambda a: (LEVELS.index(a["level"]), a["id"]))

    work = portfolio["work"]
    require(type(work) is list, "work_list")
    for item in work:
        require(type(item) is dict and set(item) == _WORK, "work_keys")
        require(is_slug(item["id"]), "work_id")
        require(is_text(item["text"]), "work_text")
        require(type(item["project"]) is str and item["project"] in projects, "work_project")
    try:
        focus = _focus(projects, work)
    except ValueError:
        raise ValueError("work_item") from None
    return {"kind": portfolio["kind"], "as_of": portfolio["as_of"], "projects": summary, "alerts": alerts,
            "focus": focus}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.portfolio", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("portfolio")
    args = parser.parse_args(argv)
    try:
        output = json.dumps(review(read_json(Path(args.portfolio).read_text(encoding="utf-8"))), sort_keys=True)
    except (OSError, ValueError, TypeError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"portfolio refused: {reason}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
