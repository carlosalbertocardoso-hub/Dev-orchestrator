"""The daily cycle: what DVS or its projects lack, who noticed it, and the one thing to do next.

    python3 -m orchestrator.cycle REGISTER.json [--json]

REGISTER.json is kept outside the repository, because it may hold commercial facts:

    {"schema": 1, "criticised": null | "2026-12-25", "heard": null | "2026-12-25",
     "findings": [{"id": "no-growth", "text": "...", "harm": "income" | "autonomy" | "quality", "date": "2026-12-25",
                   "by": ["claude-opus"], "state": "open" | "doing" | "owner" | "done" | "dropped",
                   "check_on": null | "2027-01-08", "proof": null | "...", "closed": null | "2027-01-09"}],
     "reminders": [{"date": "2026-12-25", "text": "...", "finding": "no-growth"}]}

`by` names who noticed it: models, or `owner`. A finding is closed only with a day and, in `proof`, the proof that it
is done or the reason to drop it. A thing being done has a day to look at its result; one that the owner decides, a
day to ask again; an open one may have a day before which it waits. `reminders` are the times the owner had to say
what DVS should have seen: the measure of the autonomy is that they stop. A reminder about something closed is
refused until it is opened again. `heard` is the last day the messages of the owner were read, in the chat and in
every thread; it may be left out, and then, or while it is behind, the report asks for them first. The program orders
and checks; it finds nothing by itself, starts nothing and calls no model. Exit code: 0 accepted, 2 refused.
"""

import argparse
import datetime
import json
import sys
from pathlib import Path

from .data_contract import is_slug, is_text, parse_date, read_json, require

HARM = ("income", "autonomy", "quality")  # in the order of the objective
CLOSED = ("done", "dropped")
STATES = ("open", "doing", "owner", *CLOSED)
WEEK = datetime.timedelta(days=7)


def check(register):
    require(type(register) is dict and set(register) - {"heard"} == {"schema", "criticised", "findings", "reminders"}
            and register["schema"] == 1 and type(register["findings"]) is list
            and type(register["reminders"]) is list, "register_shape")
    require(register["criticised"] is None or parse_date(register["criticised"]), "criticised")
    require(register.get("heard") is None or parse_date(register["heard"]), "heard")
    names = {}
    for f in register["findings"]:
        require(type(f) is dict and set(f) == {"id", "text", "harm", "date", "by", "state", "check_on", "proof",
                                                  "closed"}, "finding_keys")
        require(is_slug(f["id"]) and f["id"] not in names, "finding_id")
        names[f["id"]] = f
        # One line: the report is read by a scheduled session, and a text must not look like another order.
        require(is_text(f["text"]) and len(f["text"].splitlines()) == 1 and f["harm"] in HARM and f["state"] in STATES, "finding_value")
        require(type(f["by"]) is list and f["by"] and all(map(is_text, f["by"])) and len(set(f["by"])) == len(f["by"]),
                "finding_by")
        parse_date(f["date"])
        require(f["check_on"] is None or parse_date(f["check_on"]), "check_on")
        require(f["state"] not in ("doing", "owner") or f["check_on"] is not None, "without_date")
        if f["state"] in CLOSED:
            require(is_text(f["proof"]) and f["check_on"] is None, "closed_without_proof")
            parse_date(f["closed"])
        else:
            require(f["closed"] is None, "closed_and_open")
    for r in register["reminders"]:
        require(type(r) is dict and set(r) == {"date", "text", "finding"} and is_text(r["text"]), "reminder_keys")
        about = names.get(r["finding"])
        require(about is not None, "reminder_finding")
        require(about["closed"] is None or parse_date(r["date"]) <= parse_date(about["closed"]), "reminded_after_closing")
    return register


def review(register, today):
    """{hear, late, doing, owner, ask_again, criticise, next, reminders}. Same register and day, same answer."""
    check(register)
    found = register["findings"]

    def having(state, due):
        return [f for f in found if f["state"] == state
                and (f["check_on"] is None or parse_date(f["check_on"]) <= today) == due]
    late, ready = having("doing", True), having("open", True)
    criticised = register["criticised"]
    told = {r["finding"] for r in register["reminders"]}
    # What the owner had to say goes first within its harm; then what more critics saw; then the oldest.
    ready.sort(key=lambda f: (HARM.index(f["harm"]), f["id"] not in told, -len(f["by"]), f["date"], f["id"]))
    days = [parse_date(r["date"]) for r in register["reminders"]]
    heard = register.get("heard")
    # A step that leaves no trace is skipped without anyone knowing (it happened on 2027-01-01).
    return {"date": today.isoformat(), "hear": {"due": heard is None or parse_date(heard) < today, "since": heard},
            "late": late, "doing": having("doing", False),
            "owner": having("owner", False), "ask_again": having("owner", True),
            "criticise": criticised is None or parse_date(criticised) <= today - WEEK or not ready,
            # Neither a result to look at nor what the owner has not answered stops the rest.
            "next": ready[0] if ready else None,
            "reminders": {"last_7_days": sum(today - WEEK < d <= today for d in days),
                          "previous_7_days": sum(today - 2 * WEEK < d <= today - WEEK for d in days)}}


def text(report):
    said = report["reminders"]
    lines = [f"Ciclo de DVS, {report['date']}",
             f"Veces que el propietario tuvo que recordar algo: {said['last_7_days']} en 7 días, "
             f"{said['previous_7_days']} en los 7 anteriores."]
    if report["hear"]["due"]:
        lines.append(f"- Sin leer los mensajes del propietario desde el {report['hear']['since'] or 'principio'}: "
                     "leerlos, apuntar sus correcciones y poner el día en `heard`.")
    lines += [f"- Toca comprobar el resultado: {f['text']}" for f in report["late"]]
    lines += [f"- En marcha hasta el {f['check_on']}: {f['text']}" for f in report["doing"]]
    lines += [f"- Lo decide el propietario: {f['text']}" for f in report["owner"]]
    lines += [f"- Volver a preguntar al propietario: {f['text']}" for f in report["ask_again"]]
    if report["criticise"]:
        lines.append("- Toca pasar el crítico.")
    if report["late"]:
        lines.append("Primero: comprobar lo anterior y anotar lo que dio, o la fecha nueva si aún no se puede saber.")
    if report["next"]:
        lines.append(f"Siguiente: {report['next']['text']}")
    elif not report["late"]:
        lines.append("Siguiente: el crítico; no queda nada apuntado que se pueda hacer hoy.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.cycle", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("register", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = review(read_json(args.register.read_text(encoding="utf-8")),
                        datetime.datetime.now(datetime.timezone.utc).date())
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=1) if args.json else text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
