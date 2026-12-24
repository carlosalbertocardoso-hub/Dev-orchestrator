"""Contracts for data that enters the system: connectors (who reads) and datasets (what was read).

    python3 -m orchestrator.data_contract connectors [--file connectors.json] [--max-age-days 30]
    python3 -m orchestrator.data_contract dataset FILE.json

A connector is usable only if a real read worked, recently, with permission and a known cost of zero.
A dataset always says its source, project, period and kind; an unknown value is null, never zero.
Nothing here uses the network. Exit code: 0 accepted, 2 refused.
"""

import argparse
import datetime
import json
import math
import re
import sys
from pathlib import Path
from urllib.parse import unquote

from . import capabilities
from .redaction import has_secret

CONNECTORS = Path(__file__).with_name("connectors.json")
MAX_AGE_DAYS = 30
SURFACES = ("chatgpt", "claude", "github-actions", "file")
KINDS = ("real", "estimated", "synthetic")
DATA_CLASSES = ("public", "synthetic", "internal")

# One name, one meaning. Each entry: unit, type of value, definition.
METRICS = {
    "impressions": ("count", "count", "Times a result of the site was shown in the search engine; not a visit"),
    "clicks": ("count", "count", "Clicks from the search engine to the site; not a session"),
    "ctr": ("ratio", "ratio", "clicks / impressions, from 0 to 1"),
    "position": ("rank", "rank", "Average position in the search engine, weighted by impressions; 1 is the first"),
    "sessions": ("count", "count", "Sessions measured by the analytics tool; not clicks"),
    "key_events": ("count", "count", "Events marked as key in the analytics tool; not valid contacts"),
    "form_submissions": ("count", "count", "Forms sent, valid or not"),
    "valid_contacts": ("count", "count", "Form submissions or calls confirmed as a real enquiry"),
    "clients": ("count", "count", "Organisations that formally accepted; not a payment"),
    "contracted_revenue": ("eur", "amount", "Revenue agreed without VAT; not collected"),
    "collected_revenue": ("eur", "balance", "Money received without VAT, net of refunds; may be negative"),
    "estimated_cost": ("eur", "amount", "Cost calculated by a tool; not a charge"),
    "charged_cost": ("eur", "amount", "Cost really charged"),
}

_CONNECTOR = {"id", "capability", "surface", "mode", "account_ref", "scopes", "cost", "rate_limit", "data_classes",
              "personal_data", "retention_days", "authorization", "verified_at", "evidence", "status", "read_test",
              "disconnect"}
_DATASET = {"source", "surface", "project", "period_start", "period_end", "timezone", "collected_at", "kind",
            "complete", "limits", "values"}
_VALUE = {"metric", "unit", "value", "by"}
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_TIMEZONE = re.compile(r"UTC|[A-Z][A-Za-z_]+(/[A-Z][A-Za-z_]+){1,2}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Common shapes only: an e-mail, a phone number of nine digits or more, a Spanish identity number.
_PERSONAL = re.compile(r"[^\s@/?&=]+@[^\s@/?&=]+\.[A-Za-z]{2,}"
                       r"|(?<!\d)\+?\d(?:[ .()-]{0,2}\d){8,14}(?!\d)"
                       r"|(?<![A-Za-z0-9])(?:\d{8}|[XYZxyz]\d{7})-?[A-Za-z](?![A-Za-z0-9])")


def read_json(text):
    """JSON without repeated keys or NaN: both would hide or invent a value."""
    def no_repeats(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("repeated_key")
        return result

    def refuse(_):
        raise ValueError("not_a_finite_number")
    try:
        return json.loads(text, object_pairs_hook=no_repeats, parse_constant=refuse)
    except json.JSONDecodeError:
        raise ValueError("not_json") from None
    except RecursionError:
        raise ValueError("too_deep") from None


def has_personal_data(text):
    """True for the usual shapes of contact data. It cannot recognise a person's name."""
    return bool(_PERSONAL.search(unquote(text.replace("+", " "))) or _PERSONAL.search(text))


def require(condition, code):
    if not condition:
        raise ValueError(code)


def is_text(value):
    return type(value) is str and bool(value.strip())


def is_slug(value):
    return type(value) is str and bool(_SLUG.fullmatch(value))


def is_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def parse_date(value, code="date"):
    require(type(value) is str and _DATE.fullmatch(value), code)
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise ValueError(code) from None


def parse_moment(value, code="moment"):
    """A moment without a time zone is ambiguous, so it is refused."""
    require(type(value) is str, code)
    try:
        moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(code) from None
    require(moment.tzinfo is not None, code)
    return moment


def _clean(value, code):
    """Refuse secrets and contact data anywhere inside a structure."""
    if type(value) is str:
        require(not has_secret(value), f"{code}_secret")
        require(not has_personal_data(value), f"{code}_personal_data")
    elif type(value) is dict:
        for key, item in value.items():
            _clean(key, code)
            _clean(item, code)
    elif type(value) is list:
        for item in value:
            _clean(item, code)


# --- connectors -------------------------------------------------------------

def check_connector(entry, known=None):
    """Raise ValueError unless `entry` follows the contract. `known` are the registered capabilities."""
    require(type(entry) is dict and set(entry) == _CONNECTOR, "connector_keys")
    require(is_slug(entry["id"]) and is_slug(entry["account_ref"]), "connector_alias")
    require(entry["surface"] in SURFACES, "connector_surface")
    require(entry["mode"] == "read", "connector_not_read_only")
    for name, allowed in (("scopes", None), ("data_classes", DATA_CLASSES)):
        items = entry[name]
        require(type(items) is list and items and all(map(is_text, items)) and len(set(items)) == len(items)
                and (allowed is None or set(items) <= set(allowed)), f"connector_{name}")
    cost = entry["cost"]
    require(type(cost) is dict and set(cost) == {"known", "limit_eur"} and type(cost["known"]) is bool,
            "connector_cost")
    require(is_number(cost["limit_eur"]) and cost["limit_eur"] == 0, "connector_cost_not_authorized")
    require(entry["rate_limit"] is None or is_text(entry["rate_limit"]), "connector_rate_limit")
    require(entry["personal_data"] is False, "connector_personal_data")
    require(type(entry["retention_days"]) is int and entry["retention_days"] > 0, "connector_retention")
    require(entry["status"] in capabilities.STATUSES, "connector_status")
    for name in ("authorization", "evidence", "read_test"):
        require(entry[name] is None or is_text(entry[name]), f"connector_{name}")
    require(is_text(entry["disconnect"]), "connector_disconnect")
    if entry["verified_at"] is not None:
        parse_date(entry["verified_at"], "connector_verified_at")
    if entry["status"] == "verified":
        require(entry["verified_at"] and entry["evidence"] and entry["read_test"], "connector_without_evidence")
    if known is not None:
        require(is_slug(entry["capability"]) and entry["capability"] in known, "connector_unknown_capability")
        require(entry["status"] != "verified" or known[entry["capability"]]["status"] == "verified",
                "connector_ahead_of_capability")
    # Dates look like nothing personal, so only free text is searched.
    _clean({k: v for k, v in entry.items() if k != "verified_at"}, "connector")
    return entry


def load_connectors(path=CONNECTORS, known=None):
    data = read_json(Path(path).read_text(encoding="utf-8"))
    require(type(data) is dict and set(data) == {"connectors"} and type(data["connectors"]) is list,
            "connectors_file")
    known = capabilities.load() if known is None else known
    entries = {}
    for entry in data["connectors"]:
        check_connector(entry, known)
        require(entry["id"] not in entries, "connector_repeated")
        entries[entry["id"]] = entry
    return entries


def blockers(entry, today, max_age_days=MAX_AGE_DAYS):
    """Everything that prevents using this connector today; empty means usable."""
    found = [] if entry["status"] == "verified" else [f"status_{entry['status']}"]
    if entry["authorization"] is None:
        found.append("not_authorized")
    if not entry["cost"]["known"]:
        found.append("cost_unknown")
    if entry["verified_at"] is None:
        found.append("never_read")
    else:
        age = (today - parse_date(entry["verified_at"])).days
        if age < 0:
            found.append("verified_in_the_future")
        elif age > max_age_days:
            found.append("stale")
    return found


def availability(entries, today, max_age_days=MAX_AGE_DAYS):
    return [{"id": name, "surface": e["surface"], "verified_at": e["verified_at"],
             "usable": not (why := blockers(e, today, max_age_days)), "blockers": why}
            for name, e in sorted(entries.items())]


# --- datasets ---------------------------------------------------------------

def _check_value(kind, value):
    if value is None:
        return
    require(is_number(value), "value_number")
    require(kind != "count" or type(value) is int, "value_not_a_count")
    require(kind == "balance" or value >= 0, "value_negative")
    require(kind != "ratio" or value <= 1, "value_ratio")
    require(kind != "rank" or value >= 1, "value_rank")


def check_dataset(data):
    """Raise ValueError unless `data` can be handed to another module without losing its meaning."""
    require(type(data) is dict and set(data) == _DATASET, "dataset_keys")
    require(is_slug(data["source"]), "dataset_source")
    require(is_slug(data["project"]), "dataset_project")
    require(data["surface"] in SURFACES, "dataset_surface")
    require(data["kind"] in KINDS, "dataset_kind")
    start, end = parse_date(data["period_start"], "dataset_period"), parse_date(data["period_end"], "dataset_period")
    require(start <= end, "dataset_period")
    require(type(data["timezone"]) is str and _TIMEZONE.fullmatch(data["timezone"]), "dataset_timezone")
    collected = parse_moment(data["collected_at"], "dataset_collected_at")
    # A day of slack: the period is in another time zone than the clock that collected it.
    unfinished = collected.date() <= end
    require(collected.date() >= end - datetime.timedelta(days=1), "dataset_period_in_the_future")
    limits = data["limits"]
    require(type(limits) is list and all(map(is_text, limits)), "dataset_limits")
    require(type(data["complete"]) is bool, "dataset_complete")
    require(not (data["complete"] and (limits or unfinished)), "dataset_not_complete")
    require(data["complete"] or limits, "dataset_incomplete_without_reason")
    require(type(data["values"]) is list and data["values"], "dataset_values")
    seen = set()
    for item in data["values"]:
        require(type(item) is dict and set(item) == _VALUE, "value_keys")
        require(type(item["metric"]) is str and item["metric"] in METRICS, "value_unknown_metric")
        unit, kind, _ = METRICS[item["metric"]]
        require(item["unit"] == unit, "value_unit")
        by = item["by"]
        require(type(by) is dict and all(is_slug(k) and is_text(v) for k, v in by.items()), "value_by")
        _check_value(kind, item["value"])
        key = (item["metric"], *sorted(by.items()))
        require(key not in seen, "value_repeated")
        seen.add(key)
        _clean({k: v for k, v in by.items() if not _DATE.fullmatch(v)}, "value")
    _clean([data["source"], data["project"], *limits], "dataset")
    return data


def value(metric, amount, **by):
    """One value with the unit of its definition."""
    return {"metric": metric, "unit": METRICS[metric][0], "value": amount, "by": by}


def totals(data):
    return {v["metric"]: v["value"] for v in data["values"] if not v["by"]}


def compare(before, after):
    """Change of each total between two periods; None when any side is unknown.

    Refuses to mix projects, sources, kinds, time zones, or periods of different length.
    """
    check_dataset(before)
    check_dataset(after)
    for key in ("project", "source", "kind", "timezone"):
        require(before[key] == after[key], f"not_comparable_{key}")
    spans = [(parse_date(d["period_start"]), parse_date(d["period_end"])) for d in (before, after)]
    require(spans[0][1] - spans[0][0] == spans[1][1] - spans[1][0], "not_comparable_length")
    require(spans[0][1] < spans[1][0], "not_comparable_periods")
    old, new = totals(before), totals(after)
    result = {}
    for name in sorted(old.keys() | new.keys()):
        a, b = old.get(name), new.get(name)
        known = a is not None and b is not None
        result[name] = {"before": a, "after": b, "change": b - a if known else None,
                        "relative": (b - a) / a if known and a > 0 else None}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.data_contract", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("connectors", help="what can be used today, and why not")
    listing.add_argument("--file", default=CONNECTORS)
    listing.add_argument("--max-age-days", type=int, default=MAX_AGE_DAYS)
    commands.add_parser("dataset", help="check one dataset").add_argument("file")
    args = parser.parse_args(argv)
    try:
        if args.command == "connectors":
            require(args.max_age_days >= 0, "max_age_days")
            today = datetime.datetime.now(datetime.timezone.utc).date()
            result = availability(load_connectors(args.file), today, args.max_age_days)
        else:
            data = check_dataset(read_json(Path(args.file).read_text(encoding="utf-8")))
            result = {"accepted": True, "kind": data["kind"], "complete": data["complete"], "limits": data["limits"],
                      "values": len(data["values"]), "unknown": sum(v["value"] is None for v in data["values"])}
    except (OSError, ValueError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"data contract refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
