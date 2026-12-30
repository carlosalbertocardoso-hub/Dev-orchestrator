"""What DVS lacks, what could solve it, and which few proposals deserve the owner's time.

    python3 -m orchestrator.radar [--json] [--one] [--improve REPORT.json]    # gaps, proposals ready, what to research
            [--also REGISTER.json] [--project-cards CARDS.json] [--new-cards CARDS.json]
    python3 -m orchestrator.radar add PROPOSAL.json
    python3 -m orchestrator.radar decide ID accepted|rejected|adopted --reason TEXT [--again YYYY-MM-DD]

The gaps come from the records of the system itself and from the needs written in radar.json. The research is done
by a session, on the internet; this only refuses a proposal that is not ready and orders the rest. What appears
outside comes from `orchestrator.novelties`, and what is due there is shown before the other gaps.
It looks at three areas: DVS itself, the owner's projects and new business. The last two have commercial details, so
their register (same format) and their opportunity cards stay outside the repository and are read with the options.
A proposal needs evidence and counterevidence, terms that allow commercial use and were read recently, a known
cost, available data, no personal data, and a small test whose pass rule is written before running it.
Confidence is not declared: it comes from who says it, and stays low while nobody is known to pay for it.
It installs, launches, spends and publishes nothing. Accepting a proposal starts its test and nothing else.
Exit code: 0 done, 2 refused.
"""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from . import agents, capabilities, data_contract, knowledge_eval, novelties, opportunity, priority
from .data_contract import has_personal_data, is_number, is_slug, is_text, parse_date, read_json, require
from .opportunity import _host
from .redaction import has_secret

REGISTER = Path(__file__).with_name("radar.json")
SEARCH_BATTERY = Path(__file__).with_name("knowledge_battery_2.json")
MOST = 3  # proposals shown at once
MOST_A_MONTH = 3  # proposals born outside (a novelty, a need badly covered) that may be written in a month
OUTSIDE = ("finding:", "function:")
MOST_GAPS = 5  # gaps written for the owner; --json has all of them
TERMS_MAX_AGE_DAYS = 90  # proposed: the terms of a service change without notice
AREAS = {"dvs": "el propio DVS", "project": "tus proyectos", "new": "negocios nuevos"}
MOVES = {"income": "ingresos", "margin": "margen", "cash": "caja", "quality": "calidad", "time": "tiempo"}
# How far to believe each source, from 1 to 5.
TRUST = {"community": 1, "vendor": 2, "official": 3, "own_synthetic": 3, "independent": 4, "own_real": 5}
UNPAID = 2  # most confidence in new income while nobody is known to pay for something similar
TERMS = ("allowed", "forbidden", "unknown", "not_needed")
STATUSES = ("open", "accepted", "rejected", "adopted")  # accepted: only its test; adopted: the test passed
BLOCKERS = {"unknown_need": "la carencia que resolvía ya no existe", "no_evidence": "no hay ninguna prueba",
            "no_counterevidence": "no se ha buscado qué hay en contra",
            "terms_forbidden": "las condiciones de uso no permiten un fin comercial",
            "terms_unknown": "no se sabe si se permite el uso comercial",
            "terms_stale": "hay que volver a leer las condiciones de uso",
            "cost_unknown": "no se sabe cuánto cuesta", "data_missing": "faltan los datos",
            "personal_data": "usaría datos personales"}
_NEED = {"id", "area", "text", "source", "date"}
_PROPOSAL = {"id", "need", "title", "what", "moves", "benefit", "evidence", "counterevidence", "terms", "data",
             "monthly_cost_eur", "impact", "effort", "risk", "exit", "test", "created_at", "status", "decision"}
_EVIDENCE = {"source", "date", "kind", "paid", "claim"}
_TERMS = {"commercial", "url", "read_at"}
_DATA = {"what", "available", "personal"}
_TEST = {"what", "pass", "days", "cost_eur"}
_DECISION = {"at", "reason", "again"}


# --- the record -------------------------------------------------------------

def _keys(value, expected, code):
    require(type(value) is dict and set(value) == expected, code)


def _text(value, code):
    require(is_text(value) and len(value) <= 500, code)
    require(not has_secret(value) and not has_personal_data(value), f"{code}_private")


def _link(value, code):
    try:
        _host(value)
    except ValueError:
        raise ValueError(code) from None
    require(not has_secret(value), f"{code}_private")


def _scale(value, code):
    require(type(value) is int and 1 <= value <= 5, code)


def _cost(value, code):
    require(value is None or is_number(value) and value >= 0, code)


def check_proposal(entry):
    """The shape only: an honest but incomplete proposal is kept, with its blockers in sight."""
    _keys(entry, _PROPOSAL, "proposal_keys")
    require(is_slug(entry["id"]), "proposal_id")
    require(is_text(entry["need"]), "proposal_need")
    for name in ("title", "what", "benefit", "risk", "exit"):
        _text(entry[name], f"proposal_{name}")
    require(type(entry["moves"]) is str and entry["moves"] in MOVES, "proposal_moves")
    require(type(entry["evidence"]) is list and type(entry["counterevidence"]) is list, "proposal_evidence")
    created = parse_date(entry["created_at"], "proposal_created_at")
    for item in entry["evidence"]:
        _keys(item, _EVIDENCE, "evidence_keys")
        require(type(item["kind"]) is str and item["kind"] in TRUST and type(item["paid"]) is bool, "evidence_kind")
        if item["kind"].startswith("own_"):
            _text(item["source"], "evidence_source")
        else:
            _link(item["source"], "evidence_source")
        require(parse_date(item["date"], "evidence_date") <= created, "evidence_after_proposal")
        _text(item["claim"], "evidence_claim")
    for text in entry["counterevidence"]:
        _text(text, "counterevidence")
    terms = entry["terms"]
    _keys(terms, _TERMS, "terms_keys")
    require(type(terms["commercial"]) is str and terms["commercial"] in TERMS, "terms_commercial")
    if terms["commercial"] in ("allowed", "forbidden"):  # a statement about terms says where and when they were read
        _link(terms["url"], "terms_url")
        parse_date(terms["read_at"], "terms_read_at")
    _keys(entry["data"], _DATA, "data_keys")
    _text(entry["data"]["what"], "data_what")
    require(type(entry["data"]["available"]) is bool and type(entry["data"]["personal"]) is bool, "data_flags")
    _cost(entry["monthly_cost_eur"], "proposal_cost")
    _scale(entry["impact"], "proposal_impact")
    _scale(entry["effort"], "proposal_effort")
    test = entry["test"]
    _keys(test, _TEST, "test_keys")
    _text(test["what"], "test_what")
    _text(test["pass"], "test_pass")
    require(type(test["days"]) is int and test["days"] > 0, "test_days")
    _cost(test["cost_eur"], "test_cost")
    require(type(entry["status"]) is str and entry["status"] in STATUSES, "proposal_status")
    decision = entry["decision"]
    require((entry["status"] == "open") == (decision is None), "status_against_decision")
    if decision is not None:
        _keys(decision, _DECISION, "decision_keys")
        _text(decision["reason"], "decision_reason")
        decided = parse_date(decision["at"], "decision_at")
        require(decided >= created, "decision_before_proposal")
        if decision["again"] is not None:
            require(entry["status"] == "rejected" and parse_date(decision["again"], "decision_again") > decided,
                    "decision_again")
    return entry


def check(register):
    _keys(register, {"schema", "needs", "proposals"}, "register_keys")
    require(register["schema"] == 1 and type(register["needs"]) is list and type(register["proposals"]) is list,
            "register_schema")
    for need in register["needs"]:
        _keys(need, _NEED, "need_keys")
        require(is_slug(need["id"]), "need_id")
        require(type(need["area"]) is str and need["area"] in AREAS, "need_area")
        _text(need["text"], "need_text")
        _text(need["source"], "need_source")
        parse_date(need["date"], "need_date")
    for entry in register["proposals"]:
        check_proposal(entry)
    for name in ("needs", "proposals"):
        ids = [e["id"] for e in register[name]]
        require(len(set(ids)) == len(ids), f"repeated_{name}")
    return register


def join(registers):
    """Several registers read as one; an id repeated between them is refused."""
    parts = [check(r) for r in registers]
    return check({"schema": 1, **{name: [e for r in parts for e in r[name]] for name in ("needs", "proposals")}})


def add(register, entry):
    check_proposal(entry)
    require(entry["status"] == "open", "new_proposal_already_decided")
    if entry["need"].startswith(OUTSIDE):  # the owner asked for few and tried, not for a catalogue
        month = [e for e in register["proposals"] if e["need"].startswith(OUTSIDE)
                 and e["created_at"][:7] == entry["created_at"][:7]]
        require(len(month) < MOST_A_MONTH, "enough_this_month")
    register["proposals"].append(entry)
    return check(register)


def decide(register, name, status, reason, today, again=None):
    entry = next((e for e in register["proposals"] if e["id"] == name), None)
    require(entry is not None, "no_such_proposal")
    # A test that was accepted ends one way or the other; nothing is adopted without passing by it.
    allowed = ("adopted", "rejected") if entry["status"] == "accepted" else ("accepted", "rejected")
    require(entry["status"] in ("open", "accepted") or comes_back(entry, today), "already_decided")
    require(status in allowed, "not_the_next_step")
    if status == "accepted":  # not even with a yes: first the hole is closed in the record
        need = entry["need"]
        # What DVS measures of itself is its own; any other need out of the register is taken as of a project.
        area = {n["id"]: n["area"] for n in register["needs"]}.get(
            need, "dvs" if need.startswith(("measure:", "connector:", "capability:", *OUTSIDE)) else "project")
        why = blockers(entry, {need: area}, today)
        require(not why, "not_ready_" + "_".join(why))
    entry.update(status=status, decision={"at": today.isoformat(), "reason": reason, "again": again})
    return check(register)


# --- what is missing --------------------------------------------------------

def card_gaps(cards, area, today):
    """An opportunity card is a problem somebody has, not yet a proposal: it still has to be developed."""
    require(type(cards) is list, "cards_list")
    found = []
    for card in cards:
        # A day of slack: the date may come from another time zone.
        strength = opportunity.assess(card, (today + datetime.timedelta(1)).isoformat())["strength"]
        if card["decision"] != "discard":
            found.append({"id": f"card:{card['id']}", "area": area, "from": "card",
                          "text": f"{card['segment']}: {card['problem']} (pruebas de demanda: {strength} de 6)."})
    require(len({g["id"] for g in found}) == len(found), "repeated_cards")
    return found


def gaps(register, today, search=None, improve=None, cards=(), outside=()):
    """Everything known to be missing, the needs of the owner first. No model, no network."""
    found = [{"id": n["id"], "area": n["area"], "text": n["text"], "from": "need"} for n in register["needs"]]
    # Before the cards, so that the few lines of the text show them.
    found += [{"id": f"agent:{job['id']}", "area": "dvs" if job["group"] == "orchestrator" else "project",
               "from": "agent", "text": f"Trabajo necesario del que no se ocupa nadie: {job['text']}."}
              for job in agents.missing(agents.load(), today)]
    found += [*outside, *cards]
    if search and search["right"] < search["questions"]:
        found.append({"id": "measure:search", "area": "dvs", "from": "measure",
                      "text": f"El buscador interno acierta {search['right']} de {search['questions']} preguntas."})
    if improve:
        step = improve.get("next") if type(improve) is dict else None
        require(type(step) is dict and is_text(step.get("text")), "improve_report")
        found.append({"id": "measure:improve", "area": "dvs", "text": step["text"], "from": "measure"})
    known = capabilities.load()
    for row in data_contract.availability(data_contract.load_connectors(known=known), today):
        if not row["usable"]:
            found.append({"id": f"connector:{row['id']}", "area": "dvs", "from": "connector",
                          "text": f"Fuente de datos sin poder usarse: {row['id']} ({', '.join(row['blockers'])})."})
    for name, entry in sorted(known.items()):
        if entry["status"] != "verified":
            found.append({"id": f"capability:{name}", "area": "dvs", "from": "capability",
                          "text": f"Capacidad sin acreditar: {entry['name']} ({entry['status']})."})
    return found


# --- which proposals are ready ----------------------------------------------

def confidence(entry):
    best = max((TRUST[e["kind"]] for e in entry["evidence"]), default=1)
    if entry["moves"] == "income" and not any(e["paid"] for e in entry["evidence"]):
        best = min(best, UNPAID)
    return best


def blockers(entry, needs, today, unmeasured=()):
    """Everything that keeps a proposal away from the owner; empty means ready. `needs` is {id: area}."""
    terms, data, found = entry["terms"], entry["data"], []
    # What was not measured this time is not known to be solved.
    if entry["need"] not in needs and entry["need"] not in unmeasured:
        found.append("unknown_need")
    if not entry["evidence"]:
        found.append("no_evidence")
    if not entry["counterevidence"]:
        found.append("no_counterevidence")
    # DVS is a tool of its owner and is not sold: only what a project sells, or an income, needs the commercial use.
    own = needs.get(entry["need"], "dvs") == "dvs" and entry["moves"] != "income"
    if terms["commercial"] == "unknown" or (terms["commercial"] == "forbidden" and not own):
        found.append(f"terms_{terms['commercial']}")
    if terms["read_at"] is not None and terms["commercial"] in ("allowed", "forbidden"):
        age = (today - parse_date(terms["read_at"])).days
        if not -1 <= age <= TERMS_MAX_AGE_DAYS:  # a day of slack: the date may come from another time zone
            found.append("terms_stale")
    if entry["monthly_cost_eur"] is None or entry["test"]["cost_eur"] is None:
        found.append("cost_unknown")
    if not data["available"]:
        found.append("data_missing")
    if data["personal"]:
        found.append("personal_data")
    return found


def comes_back(entry, today):
    again = entry["decision"] and entry["decision"]["again"]
    return bool(again) and parse_date(again) <= today


def review(register, today, search=None, improve=None, cards=(), most=MOST, outside=(), asked=()):
    check(register)
    missing = gaps(register, today, search, improve, cards, outside)
    needs = {g["id"]: g["area"] for g in missing}
    unmeasured = [name for name, seen in (("measure:search", search), ("measure:improve", improve)) if seen is None]
    # Its novelty leaves the gaps when it is closed as proposed, and the proposal goes on waiting for an answer.
    # A function already covered, or a novelty adopted or discarded, is solved: nothing to propose for it.
    unmeasured += asked
    waiting, blocked, held = {}, [], []
    for entry in register["proposals"]:
        if entry["status"] == "rejected" and not comes_back(entry, today):
            held.append({"id": entry["id"], "title": entry["title"], **entry["decision"]})
        elif entry["status"] in ("open", "rejected"):
            why = blockers(entry, needs, today, unmeasured)
            if why:
                blocked.append({"id": entry["id"], "title": entry["title"], "blockers": why})
            else:
                waiting[entry["id"]] = entry
    order = priority.rank([{"id": name, "impact": e["impact"], "confidence": confidence(e), "effort": e["effort"],
                            "rule": None} for name, e in waiting.items()])["ranked"]
    ready = [{**{k: waiting[r["id"]][k] for k in _PROPOSAL - {"status", "decision"}},
              "area": needs.get(waiting[r["id"]]["need"], "dvs"),  # only what DVS measures of itself can be unmeasured
              "confidence": confidence(waiting[r["id"]]), "score": r["score"]} for r in order]
    # Any proposal counts, a rejected one too: that gap has already been looked into. The step of `improve`
    # is a different problem each time, so it is never taken as covered. A job with nobody is still missing after
    # a rejected proposal: only somebody doing it, or a day to look again, takes it out.
    covered = {e["need"] for e in register["proposals"]
               if e["status"] != "rejected" or not e["need"].startswith("agent:")} - {"measure:improve"}

    def having(status):
        return [{"id": e["id"], "title": e["title"], "test": e["test"], "reason": e["decision"]["reason"]}
                for e in register["proposals"] if e["status"] == status]
    return {"date": today.isoformat(), "gaps": missing, "ready": ready[:most], "more_ready": len(ready[most:]),
            "empty_areas": [a for a in AREAS if a not in {e["area"] for e in ready}],
            "blocked": blocked, "accepted": having("accepted"), "adopted": having("adopted"),
            "rejected": held, "research": [g for g in missing if g["id"] not in covered]}


def text(report):
    """For the owner: short, in Spanish, and what is only an estimate is called so."""
    lines = [f"Propuestas de mejora, {report['date']}", ""]
    if not report["ready"]:
        lines += ["Ninguna propuesta está lista para decidir.", ""]
    for number, entry in enumerate(report["ready"], 1):
        cost, test = entry["monthly_cost_eur"], entry["test"]
        lines += [f"{number}. {entry['title']}", f"   Para: {AREAS[entry['area']]}", f"   Qué es: {entry['what']}",
                  f"   Qué mueve: {MOVES[entry['moves']]}. {entry['benefit']}",
                  f"   Confianza en las pruebas: {entry['confidence']} de 5",
                  *(f"   En contra: {c}" for c in entry["counterevidence"]),
                  f"   Coste: {cost:g} € al mes (estimado). Riesgo: {entry['risk']}",
                  f"   Prueba: {test['what']} {test['days']} día(s), {test['cost_eur']:g} €.",
                  f"   Se sigue solo si: {test['pass']}", ""]
    if report["more_ready"]:
        lines += [f"Hay {report['more_ready']} más listas, con menos puntuación.", ""]
    for title, name in (("En prueba", "accepted"), ("En uso", "adopted"), ("Todavía no", "blocked"), ("Descartadas", "rejected")):
        if report[name]:
            lines.append(f"{title}:")
            for entry in report[name]:
                why = ("; ".join(BLOCKERS[b] for b in entry["blockers"]) if name == "blocked"
                       else entry["test"]["pass"] if name == "accepted" else entry["reason"])
                lines.append(f"- {entry['title']}: {why}")
            lines.append("")
    if report["empty_areas"]:
        lines += [f"Sin propuesta lista: {', '.join(AREAS[a] for a in report['empty_areas'])}", ""]
    lines.append(f"Carencias sin ninguna propuesta: {len(report['research'])}")
    lines += [f"- {g['text']}" for g in report["research"][:MOST_GAPS]]
    if len(report["research"]) > MOST_GAPS:
        lines.append(f"- y {len(report['research']) - MOST_GAPS} más")
    return "\n".join(lines)


def save(path, register):
    """Write the whole file or nothing."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(check(register), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.radar", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--register", type=Path, default=REGISTER)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--improve", type=Path, help="output of `orchestrator.improve --json`")
    parser.add_argument("--one", action="store_true", help="only the best proposal")
    parser.add_argument("--also", type=Path, action="append", default=[], help="another register, read only")
    parser.add_argument("--project-cards", type=Path, action="append", default=[], help="cards of current projects")
    parser.add_argument("--new-cards", type=Path, action="append", default=[], help="cards of new business")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("add").add_argument("proposal", type=Path)
    deciding = commands.add_parser("decide")
    deciding.add_argument("id")
    deciding.add_argument("status", choices=STATUSES[1:])
    deciding.add_argument("--reason", required=True)
    deciding.add_argument("--again", help="when a rejected proposal may come back")
    args = parser.parse_args(argv)
    today = datetime.datetime.now(datetime.timezone.utc).date()

    def load(path):
        return read_json(path.read_text(encoding="utf-8"))
    try:
        register = check(load(args.register))
        if args.command == "add":
            save(args.register, add(register, load(args.proposal)))
        elif args.command == "decide":
            save(args.register, decide(register, args.id, args.status, args.reason, today, args.again))
        else:
            search = knowledge_eval.evaluate(knowledge_eval.load(SEARCH_BATTERY))[0]
            cards = [gap for area, paths in (("project", args.project_cards), ("new", args.new_cards))
                     for path in paths for gap in card_gaps(load(path), area, today)]
            news = novelties.load()
            report = review(join([register, *map(load, args.also)]), today, search,
                            load(args.improve) if args.improve else None, cards, 1 if args.one else MOST,
                            novelties.gaps(news, today), novelties.asked(news))
            report["outside"] = novelties.score(news, today)
            print(json.dumps(report, indent=1, ensure_ascii=False) if args.json
                  else f"{text(report)}\n\n{novelties.summary(news, today)}")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"radar refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
