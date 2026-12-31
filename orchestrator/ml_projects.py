"""The learning loop of every project: collect a daily series, compare models, use the winner, watch it, repeat.

    python3 -m orchestrator.ml_projects FOLDER                                 # state of every series; writes nothing
    python3 -m orchestrator.ml_projects FOLDER --learn                         # also trains and registers what is due
    python3 -m orchestrator.ml_projects FOLDER add ID DAYS.json                # {"2026-12-30": 12}
    python3 -m orchestrator.ml_projects FOLDER add ID META.json EXPORT         # impressions of a Search Console export

FOLDER is private. `series.json` lists what each project measures; `ID.json` holds its days and `ID.registry.json`
its models. A day without data is unknown, never zero. `orchestrator.health --private DIR` runs this over DIR/series, so
nobody has to remember it. A candidate that wins is only proposed: with real data the owner decides.
Exit code: 0 nothing to look at, 3 something to look at, 2 refused.
"""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from . import ml_contract, ml_forecast, ml_monitor, ml_registry, search_console
from .data_contract import is_number, is_slug, is_text, parse_date, read_json, require

WEEK = 7  # season and horizon: a day is forecast one week ahead from the same days of earlier weeks
TEST, VALIDATION, TRAIN = 35, 14, 21
ENOUGH = TRAIN + VALIDATION + TEST
RETRAIN = 28  # new days before comparing again
# Last week against the four before. On the 91 real days of iClinicas it never warned without cause (57 days judged)
# and saw a loss of 80 % in 39 of 41 places, in about six days; one of 50 % on a growing series, only in 7 of 41.
FALL = 0.6
_SERIES = {"id", "project", "what", "fresh_days", "collect", "waits_for"}


def load(path):
    return read_json(path.read_text(encoding="utf-8"))


def save(path, value):
    """The whole file or nothing."""
    partial = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        partial.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def catalog(folder):
    data = load(folder / "series.json")
    require(type(data) is dict and set(data) == {"schema", "series"} and data["schema"] == 1
            and type(data["series"]) is list, "series_keys")
    for one in data["series"]:
        require(type(one) is dict and set(one) == _SERIES, "series_entry")
        require(is_slug(one["id"]) and is_slug(one["project"]), "series_id")
        require(is_text(one["what"]) and is_text(one["collect"]), "series_text")
        require(one["waits_for"] is None or is_text(one["waits_for"]), "series_text")
        require(type(one["fresh_days"]) is int and one["fresh_days"] > 0, "series_fresh_days")
    require(len({one["id"] for one in data["series"]}) == len(data["series"]), "series_repeated")
    return data["series"]


def check_days(days):
    require(type(days) is dict, "days")
    for day, value in days.items():
        parse_date(day, "days_date")
        require(value is None or (is_number(value) and value >= 0), "days_value")
    return days


def read_days(folder, name):
    path = folder / f"{name}.json"
    return check_days(load(path)) if path.exists() else {}


def add(folder, name, days, today):
    """Merge new days: the newest reading of a day wins, and an unknown never erases a known value."""
    require(name in {one["id"] for one in catalog(folder)}, "unknown_series")
    require(all(parse_date(day, "days_date") < today for day in check_days(days)), "day_not_finished")
    merged = {**read_days(folder, name), **{d: v for d, v in days.items() if v is not None}}
    save(folder / f"{name}.json", dict(sorted(merged.items())))
    return merged


def impressions(meta, export):
    """The daily impressions of one export; the contract of Search Console decides whether it can be read."""
    data = search_console.build(meta, export)
    require("total" in data, "export_without_days")
    return {v["by"]["day"]: v["value"] for v in data["total"]["values"]
            if v["metric"] == "impressions" and "day" in v["by"]}


def dataset(one, days):
    """(card, rows) with one row per calendar day, null where nothing is known."""
    known = [parse_date(day, "days_date").toordinal() for day, value in days.items() if value is not None]
    value = {parse_date(day, "days_date").toordinal(): v for day, v in days.items()}
    rows = [{"day": n, "value": value.get(n)} for n in range(min(known), max(known) + 1)]
    end = datetime.datetime.fromordinal(max(known)).replace(tzinfo=datetime.timezone.utc)
    return {"dataset_id": one["id"], "version": str(max(known)), "sha256": ml_contract.digest(rows),
            "project": one["project"], "origin": "owner", "license": "own", "personal_data": False,
            "created_at": end.isoformat(), "time_column": "day", "target": "value", "known_limits": [],
            "columns": {"day": {"type": "integer", "definition": "Calendar day as a proleptic ordinal"},
                        "value": {"type": "number", "definition": one["what"]}}}, rows


def experiment(one, card, rows):
    """Fixed here, before any result: every project is judged by the same rule."""
    end = len(rows)
    return {"experiment_id": f"{one['id']}-{card['version']}", "project": one["project"],
            "purpose": "Forecast each day one week ahead", "dataset": ml_contract.reference(card),
            "features": ["trend", "lag_7", "lag_8", "lag_14"], "horizon": WEEK, "season": WEEK,
            "split": {"kind": "temporal", "train_end": end - TEST - VALIDATION, "validation_end": end - TEST,
                      "test_end": end}, "seed": 42,
            "models": [{"name": "same_day_last_week", "family": "seasonal_naive", "role": "baseline", "params": {}},
                       {"name": "recent_week", "family": "recent_mean", "role": "candidate", "params": {}},
                       {"name": "linear", "family": "linear", "role": "candidate", "params": {"ridge": [1, 10, 100]}}],
            "metrics": {"primary": "mae", "secondary": ["bias"]},
            "promotion": {"min_relative_gain": 0.05, "max_segment_regression": 0.10, "min_test_observations": 30},
            "compute": "cpu", "max_seconds": 120, "incremental_cost_eur": 0}


def learn(registry, one, card, rows, now):
    """Compare again, against the model in use, and keep every attempt."""
    plan, current = experiment(one, card, rows), ml_registry.champion(registry)
    report, models = ml_forecast.run(plan, card, rows, current and current["model"])
    return ml_registry.register(registry, report, models, now)


def last_test(registry):
    return max((e["result"]["segments"][-1]["to"] for e in registry["entries"]), default=None)


def pending(registry):
    """The best proposal still comparable with the model in use, or None."""
    current = ml_registry.champion(registry)
    open_ = [e for e in registry["entries"] if e["status"] == "candidate"
             and e["reference_sha256"] == current["model_sha256"]]
    return max(open_, key=lambda e: (e["test_key"] == open_[-1]["test_key"], e["result"]["gain"]), default=None)


def fall(rows):
    """Share left of the usual daily level when the last week fell; None if it did not or too much is unknown."""
    def level(part):
        known = [row["value"] for row in part if row["value"] is not None]
        return sum(known) / len(known) if len(known) >= 0.7 * len(part) else None
    last, before = level(rows[-WEEK:]), level(rows[-5 * WEEK:-WEEK])
    return last / before if last is not None and before and last / before <= FALL else None


def review(folder, one, now, write=False):
    """(status, sentence) of one series, after training what is due when `write`."""
    name, days, today = f"{one['project']}, {one['what']}", read_days(folder, one["id"]), now.date()
    known = [parse_date(day, "days_date") for day, value in days.items() if value is not None]
    if not known:
        return ("ok", f"{name}: sin datos todavía; empieza con {one['waits_for']}") if one["waits_for"] else (
            "warn", f"{name}: no se ha recogido ningún dato; {one['collect']}")
    age = (today - max(known)).days
    if age > one["fresh_days"]:
        return "warn", f"{name}: el último dato es de hace {age} días; {one['collect']}"
    card, rows = dataset(one, days)
    left = fall(rows) if len(rows) >= 5 * WEEK else None
    if left is not None:
        return "warn", f"{name}: la última semana cae un {1 - left:.0%} respecto al mes anterior; buscar la causa"
    if len(rows) < ENOUGH:
        return "ok", f"{name}: juntando datos, {len(rows)} de {ENOUGH} días"
    path = folder / f"{one['id']}.registry.json"
    registry = ml_registry.check(load(path)) if path.exists() else ml_registry.empty(one["project"])
    seen = last_test(registry)
    if seen is None or rows[-1]["day"] - seen >= RETRAIN:
        if not write:
            return "warn", f"{name}: toca entrenar"
        registry = learn(registry, one, card, rows, now.isoformat(timespec="seconds"))
        save(path, registry)
    current, better = ml_registry.champion(registry), pending(registry)
    if better:
        return "warn", (f"{name}: el modelo {better['number']} ({better['model']['name']}) se equivoca un "
                        f"{better['result']['gain']:.0%} menos que el actual; ponerlo en uso lo decide el propietario")
    seen = ml_monitor.watch(current, card, rows)["state"]
    if seen == "bad_data":
        return "warn", f"{name}: faltan demasiados días para juzgar el modelo"
    # A growing series also makes the errors larger: that is no breakdown, and the next comparison adapts to it.
    more = {"normal": "acierta como se esperaba", "waiting": "esperando días nuevos para juzgarlo"}.get(
        seen, "falla más que al empezar porque la serie ha cambiado; se vuelve a comparar solo")
    return "ok", f"{name}: modelo en uso, {current['model']['name']}; {more}"


def states(folder, now, write=False):
    """One row per series. A broken one is told and does not hide the others."""
    found = []
    for one in catalog(folder):
        try:
            status, text = review(folder, one, now, write)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            status, text = "fail", f"{one['project']}, {one['what']}: no se puede leer {one['id']}.json o su registro"
        found.append({"id": one["id"], "status": status, "text": text})
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ml_projects", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--learn", action="store_true")
    adding = parser.add_subparsers(dest="command").add_parser("add")
    adding.add_argument("id")
    adding.add_argument("data", type=Path)
    adding.add_argument("export", type=Path, nargs="?")
    args = parser.parse_args(argv)
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        if args.command:
            days = load(args.data)
            if args.export:
                days = impressions(days, args.export)
            print(json.dumps({"id": args.id, "days": len(add(args.folder, args.id, days, now.date()))}))
            return 0
        found = states(args.folder, now, args.learn)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"ml projects refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    print("\n".join(f"- {one['text']}" for one in found))
    return 3 if any(one["status"] != "ok" for one in found) else 0


if __name__ == "__main__":
    sys.exit(main())
