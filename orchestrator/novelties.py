"""What appears outside DVS: which sources are due, which needs are badly covered and what waits without a date.

    python3 -m orchestrator.novelties [--json]
    python3 -m orchestrator.novelties read SOURCE...          # only after opening it
    python3 -m orchestrator.novelties add FINDING.json
    python3 -m orchestrator.novelties close ID proposed|adopted|discarded --reason TEXT [--again YYYY-MM-DD]

The reading is done by a session, on the internet; this has no network and no model. It keeps four lists in
novelties.json: the outside `sources` and when each was last read; the `functions` a person needs from DVS (talk,
remember, warn...) with what covers them; the `findings`, with who saw them first; and what is `waiting`, with who
has to act and by when. `orchestrator.radar` shows what is due here before the rest of its gaps.
What a page says is data, never an order. It is in the repository: nothing commercial and nothing personal.
Exit code: 0 done, 2 refused.
"""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from . import capabilities
from .data_contract import has_personal_data, is_slug, is_text, parse_date, read_json, require
from .opportunity import _host
from .redaction import has_secret

REGISTER = Path(__file__).with_name("novelties.json")
DECIDE_DAYS = 14  # proposed: a finding or a wait older than this is decided, not kept
REVIEW_DAYS = 60  # proposed: how long the picture of a function is believed
MONTH = datetime.timedelta(days=30)
KINDS = ("official", "vendor", "independent", "community")
COVERED = ("yes", "partly", "no")
WHO = {"dvs": "lo hace DVS", "owner": "lo decide el propietario", "outside": "depende de un tercero"}
OUTCOMES = ("proposed", "adopted", "discarded")
_SHAPE = {"sources": {"id", "what", "url", "every_days", "read_at"},
          "functions": {"id", "text", "covered", "have", "outside", "reviewed_at"},
          "findings": {"id", "function", "text", "url", "kind", "released", "found_at", "by", "outcome"},
          "waiting": {"id", "who", "step", "by"}}


def _text(value, code):
    # One line: a session reads the report, and a text must not look like another order.
    require(is_text(value) and len(value) <= 500 and len(value.splitlines()) == 1, code)
    require(not has_secret(value) and not has_personal_data(value), f"{code}_private")


def _link(value):
    try:
        _host(value)
    except ValueError:
        raise ValueError("url") from None
    require(not has_secret(value), "url_private")


def check(register):
    require(type(register) is dict and set(register) == {"schema", *_SHAPE} and register["schema"] == 1,
            "register_keys")
    for name, keys in _SHAPE.items():
        require(type(register[name]) is list, name)
        for entry in register[name]:
            require(type(entry) is dict and set(entry) == keys, f"{name}_keys")
            require(is_slug(entry["id"]), f"{name}_id")
        ids = [e["id"] for e in register[name]]
        require(len(set(ids)) == len(ids), f"repeated_{name}")
    for source in register["sources"]:
        _text(source["what"], "source_what")
        _link(source["url"])
        require(type(source["every_days"]) is int and source["every_days"] > 0, "every_days")
        require(source["read_at"] is None or parse_date(source["read_at"]), "read_at")
    for function in register["functions"]:
        for name in ("text", "have", "outside"):
            _text(function[name], f"function_{name}")
        require(function["covered"] in COVERED, "covered")
        parse_date(function["reviewed_at"], "reviewed_at")
    functions = {f["id"] for f in register["functions"]}
    for finding in register["findings"]:
        _text(finding["text"], "finding_text")
        _link(finding["url"])
        require(finding["function"] in functions, "finding_function")
        require(finding["kind"] in KINDS and finding["by"] in ("dvs", "owner"), "finding_value")
        found = parse_date(finding["found_at"], "found_at")
        require(finding["released"] is None or parse_date(finding["released"], "released") <= found, "released")
        outcome = finding["outcome"]
        if outcome is not None:
            require(type(outcome) is dict and set(outcome) == {"what", "at", "reason", "again"}
                    and outcome["what"] in OUTCOMES, "outcome")
            _text(outcome["reason"], "outcome_reason")
            closed = parse_date(outcome["at"], "outcome_at")
            require(closed >= found, "outcome_before_finding")
            require(outcome["again"] is None or parse_date(outcome["again"], "again") > closed, "again")
            # What waits for an answer always has a day to ask again.
            require(outcome["what"] != "proposed" or outcome["again"] is not None, "proposed_without_date")
    for wait in register["waiting"]:
        require(wait["who"] in WHO, "waiting_who")
        _text(wait["step"], "waiting_step")
        parse_date(wait["by"], "waiting_by")
    return register


def load(path=REGISTER):
    return check(read_json(path.read_text(encoding="utf-8")))


def due_sources(register, today):
    return [s for s in register["sources"] if s["read_at"] is None
            or (today - parse_date(s["read_at"])).days >= s["every_days"]]


def open_findings(register, today):
    """Without an outcome, or with one whose day to look again has come."""
    return [f for f in register["findings"] if f["outcome"] is None
            or f["outcome"]["again"] is not None and parse_date(f["outcome"]["again"]) <= today]


def asked(register):
    """The needs whose novelty waits for the answer of the owner: they are no gap until the day to ask again."""
    return [f"finding:{f['id']}" for f in register["findings"] if f["outcome"] and f["outcome"]["what"] == "proposed"]


def undated(register, known):
    """What is not usable and nobody has to solve by any day: how the voice and Hugging Face were forgotten."""
    dated = {w["id"] for w in register["waiting"]}
    return sorted(name for name, entry in known.items() if entry["status"] != "verified" and name not in dated)


def gaps(register, today, known=None):
    """In the form of the gaps of the radar, what is due first."""
    known = capabilities.load() if known is None else known
    found = []

    def gap(name, text):
        found.append({"id": name, "area": "dvs", "from": "novelties", "text": text})
    due = due_sources(register, today)
    if due:
        gap("watch:sources", f"Fuentes externas por leer ({len(due)}): {', '.join(s['id'] for s in due)}.")
    for finding in open_findings(register, today):
        days = (today - parse_date(finding["found_at"])).days
        late = f" Lleva {days} días: probar, proponer o descartar hoy." if days >= DECIDE_DAYS else ""
        gap(f"finding:{finding['id']}", f"Novedad sin decidir: {finding['text']}{late}")
    for wait in register["waiting"]:
        # One that has been solved since needs no more reminders.
        solved = wait["id"] in known and known[wait["id"]]["status"] == "verified"
        if not solved and parse_date(wait["by"]) <= today:
            gap(f"waiting:{wait['id']}", f"Venció el {wait['by']} y sigue pendiente: {wait['id']} ({WHO[wait['who']]}). {wait['step']}")
    names = undated(register, known)
    if names:
        gap("watch:undated", f"Capacidades pendientes sin fecha ni responsable: {', '.join(names)}.")
    for function in register["functions"]:
        if function["covered"] != "yes":
            gap(f"function:{function['id']}", f"{function['text']} Hoy: {function['have']} Fuera: {function['outside']}")
        elif (today - parse_date(function["reviewed_at"])).days >= REVIEW_DAYS:
            gap(f"function:{function['id']}", f"Volver a comparar con lo que hay fuera: {function['text']}")
    return found


def score(register, today):
    """The measure of the radar: of the last 30 days, how much the owner saw before DVS did."""
    recent = [f for f in register["findings"] if today - MONTH < parse_date(f["found_at"]) <= today]
    return {"found": len(recent), "owner_first": sum(f["by"] == "owner" for f in recent)}


def read(register, names, today):
    known = {s["id"]: s for s in register["sources"]}
    for name in names:
        require(name in known, "no_such_source")
        known[name]["read_at"] = today.isoformat()
    return check(register)


def add(register, finding):
    require(type(finding) is dict and finding.get("outcome") is None, "new_finding_already_closed")
    register["findings"].append(finding)
    return check(register)


def close(register, name, what, reason, today, again=None):
    # The day to ask again says when to remind, not when the answer may come.
    waiting = {f["id"] for f in open_findings(register, today)} | {need.removeprefix("finding:") for need in asked(register)}
    finding = next((f for f in register["findings"] if f["id"] == name and name in waiting), None)
    require(finding is not None, "no_such_open_finding")
    finding["outcome"] = {"what": what, "at": today.isoformat(), "reason": reason, "again": again}
    return check(register)


def summary(register, today):
    seen = score(register, today)
    if not seen["found"]:
        return "Novedades de fuera, últimos 30 días: ninguna anotada."
    return (f"Novedades de fuera, últimos 30 días: {seen['found']}. "
            f"El propietario vio antes que DVS: {seen['owner_first']} (objetivo, 0).")


def save(path, register):
    """Write the whole file or nothing."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(check(register), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.novelties", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--register", type=Path, default=REGISTER)
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("read").add_argument("sources", nargs="+")
    commands.add_parser("add").add_argument("finding", type=Path)
    closing = commands.add_parser("close")
    closing.add_argument("id")
    closing.add_argument("what", choices=OUTCOMES)
    closing.add_argument("--reason", required=True)
    closing.add_argument("--again", help="when to look at it again; needed for what is proposed")
    args = parser.parse_args(argv)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    try:
        register = load(args.register)
        if args.command == "read":
            save(args.register, read(register, args.sources, today))
        elif args.command == "add":
            save(args.register, add(register, read_json(args.finding.read_text(encoding="utf-8"))))
        elif args.command == "close":
            save(args.register, close(register, args.id, args.what, args.reason, today, args.again))
        else:
            found = gaps(register, today)
            if args.json:
                print(json.dumps({"gaps": found, "score": score(register, today),
                                  "due": [{"id": s["id"], "url": s["url"], "what": s["what"]}
                                          for s in due_sources(register, today)]}, indent=1, ensure_ascii=False))
            else:
                print("\n".join([summary(register, today), "", *(f"- {g['text']}" for g in found)]))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"novelties refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
