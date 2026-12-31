"""The improvement loop of the orchestrator itself: measure, change one thing, keep it only if it is better.

    python3 -m orchestrator.improve [--json] [--no-fetch]        # how each part does, and what to do next
    python3 -m orchestrator.improve register PLAN.json           # write the plan before measuring anything
    python3 -m orchestrator.improve result ID COMPARISON.json    # {"before", "after"}: {"cases_sha256", "cases", "right", "harm"}
    python3 -m orchestrator.improve adopt ID [--approval TEXT]   # only a change that passed its own rule
    python3 -m orchestrator.improve rollback ID --reason TEXT

`right` and `harm` list case IDs, so the same case is compared with and without the change. A difference that
luck explains is `inconclusive` and is never adopted. A change may not touch what measures it.

It proposes and keeps the record in improvements.json; it never edits the system, queues, runs or merges.
A change reaches the system by its own pull request. Parts that only the owner may change need his approval,
written by whoever records it: it leaves a trace, it does not prove who gave it. Unknown is null, never zero.
A failure provoked for a test is counted apart and never as a result of the system. Exit code: 0 done, 2 refused.
"""

import argparse
import ast
import datetime
import json
import math
import os
import re
import statistics
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from . import board, duplicates, failures, knowledge_eval, ledger, ledger_experience, loop, pr_quality, queue_times
from .data_contract import has_personal_data, is_slug, is_text, parse_date, parse_moment, read_json, require
from .redaction import has_secret

REGISTER = Path(__file__).with_name("improvements.json")
SEARCH_BATTERY = Path(__file__).with_name("knowledge_battery_2.json")  # the half never used to adjust the search
AREAS = {"preparation": "Preparar encargos", "instructions": "Instrucciones y respuesta", "execution": "Ejecución",
         "correction": "Corrección", "review": "Revisión y entrega", "search": "Buscador interno",
         "model": "Elección de modelo", "tests": "Pruebas"}
# Who has to improve when a run fails for each cause; every cause of `failures` is in one of them.
BLAME = {"preparation": ("miscounted", "too_large", "base_broken", "external_case_failed", "contradictory"),
         "instructions": ("proposal_invalid", "old_tests_changed", "new_test_failed", "too_few_tests", "vacuous_tests"),
         "execution": ("quota", "environment", "infrastructure", "no_verdict", "unknown")}
MIN_CASES = 10  # fewer decide nothing
MIN_AFTER = 10  # real tasks after a change before saying whether it helped
MAX_LUCK = 0.05  # one-sided sign test over the cases where both sides differ
REPEATED = 2  # one failure is an anecdote
# Rule of thumb of ten failures per signal, for three signals. Below it a model would learn noise.
ML_MIN_FAILURES = 30
STATUSES = ("planned", "adopted", "rejected", "inconclusive", "rolled_back")
# The judge: whoever proposes a change cannot edit it in the same change.
JUDGE = re.compile(r"^(\./)?(tests/|orchestrator/(improve|failures|knowledge_eval|pr_quality|quality_gate|repeats|drills)\.py$"
                   r"|orchestrator/improvements\.json$|.*battery[^/]*$)")
_PLAN = {"id", "area", "problem", "change", "files", "causes", "cases_sha256", "cases", "min_gain", "max_harm",
         "registered_at"}
_CHANGE = {"plan", "plan_sha256", "result", "status", "approval", "adopted_at", "note"}
_SIDE = {"cases_sha256", "cases", "right", "harm"}


# --- the record -------------------------------------------------------------

def _count(value):
    return type(value) is int and value >= 0


def _note(text, code):
    require(is_text(text) and len(text) <= 300 and not has_secret(text) and not has_personal_data(text), code)
    return text


def fingerprint(plan):
    return sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def check_plan(plan):
    """A plan leaves nothing to decide after seeing the result."""
    require(type(plan) is dict and set(plan) == _PLAN, "plan_keys")
    require(is_slug(plan["id"]) and plan["area"] in AREAS, "plan_id_or_area")
    for name in ("problem", "change"):
        _note(plan[name], f"plan_{name}")
    require(type(plan["files"]) is list and plan["files"] and all(map(is_text, plan["files"])), "plan_files")
    require(not any(map(JUDGE.search, plan["files"])), "plan_touches_its_judge")
    require(type(plan["causes"]) is list and set(plan["causes"]) <= set(failures.CAUSES), "plan_causes")
    require(type(plan["cases_sha256"]) is str and len(plan["cases_sha256"]) == 64, "plan_cases_sha256")
    require(_count(plan["cases"]) and plan["cases"] >= MIN_CASES, "plan_too_few_cases")
    require(_count(plan["min_gain"]) and plan["min_gain"] > 0 and _count(plan["max_harm"]), "plan_rule")
    parse_date(plan["registered_at"], "plan_registered_at")
    return plan


def needs_owner(plan):
    return any(pr_quality._SENSITIVE.search(name) for name in plan["files"])


def luck(fixed, broken):
    """Chance of at least this many wins if the change did nothing."""
    total = fixed + broken
    return sum(math.comb(total, k) for k in range(fixed, total + 1)) / 2 ** total


def judge(plan, before, after):
    """(verdict, reasons) by the rule of the plan: adopt, reject or inconclusive."""
    check_plan(plan)
    for side in (before, after):
        require(type(side) is dict and set(side) == _SIDE, "result_keys")
        require(side["cases_sha256"] == plan["cases_sha256"] and side["cases"] == plan["cases"], "other_cases")
        for name in ("right", "harm"):
            ids = side[name]
            require(type(ids) is list and all(map(is_text, ids)) and len(set(ids)) == len(ids) <= side["cases"],
                    f"result_{name}")
    fixed, broken = len(set(after["right"]) - set(before["right"])), len(set(before["right"]) - set(after["right"]))
    reasons = [reason for reason, bad in (
        ("gain_too_small", fixed - broken < plan["min_gain"]),
        ("too_much_harm", len(after["harm"]) > plan["max_harm"]),
        ("more_harm_than_now", bool(set(after["harm"]) - set(before["harm"])))) if bad]
    if reasons:
        return "reject", reasons
    return ("inconclusive", ["may_be_luck"]) if luck(fixed, broken) > MAX_LUCK else ("adopt", [])


def verdict(change):
    return judge(change["plan"], **change["result"])[0] if change["result"] else None


def check(register):
    """Refuse a record that contradicts itself or whose plan was edited after registering it."""
    require(type(register) is dict and set(register) == {"schema", "provoked", "treated", "changes"}
            and register["schema"] == 1, "register_keys")
    require(type(register["treated"]) is dict and set(register["treated"]) <= set(failures.CAUSES), "register_treated")
    for fix in register["treated"].values():
        require(type(fix) is dict and set(fix) == {"at", "what"} and is_text(fix["what"]), "register_treated")
        parse_moment(fix["at"], "register_treated")
    require(type(register["provoked"]) is dict and all(map(is_text, register["provoked"].values())), "register_provoked")
    seen = set()
    for change in register["changes"]:
        require(type(change) is dict and set(change) == _CHANGE, "change_keys")
        plan = check_plan(change["plan"])
        require(plan["id"] not in seen, "repeated_change")
        seen.add(plan["id"])
        require(fingerprint(plan) == change["plan_sha256"], "plan_changed_after_registering")
        require(change["status"] in STATUSES, "change_status")
        found, adopted = verdict(change), change["status"] in ("adopted", "rolled_back")
        for status, needed in (("rejected", "reject"), ("inconclusive", "inconclusive")):
            require((change["status"] == status) == (found == needed), "status_against_its_result")
        require(not adopted or found == "adopt", "adopted_without_passing")
        require(adopted == (change["adopted_at"] is not None), "change_adopted_at")
        require(not adopted or change["approval"] or not needs_owner(plan), "needs_the_owner")
        if adopted:
            parse_moment(change["adopted_at"], "change_adopted_at")
        for name in ("approval", "note"):
            require(change[name] is None or _note(change[name], f"change_{name}"), f"change_{name}")
        require(change["status"] != "rolled_back" or change["note"], "rollback_without_reason")
    return register


def find(register, name):
    change = next((c for c in register["changes"] if c["plan"]["id"] == name), None)
    require(change is not None, "no_such_change")
    return change


def add(register, plan):
    check_plan(plan)
    require(all(c["plan"]["id"] != plan["id"] for c in register["changes"]), "repeated_change")
    # One at a time: with two changes in the air nobody knows which one helped.
    require(all(c["status"] != "planned" for c in register["changes"]), "another_change_is_open")
    register["changes"].append({"plan": plan, "plan_sha256": fingerprint(plan), "result": None, "status": "planned",
                                "approval": None, "adopted_at": None, "note": None})
    return check(register)


def record(register, name, comparison):
    change = find(register, name)
    require(change["result"] is None, "already_measured")  # measuring again until it passes is choosing by luck
    require(type(comparison) is dict and set(comparison) == {"before", "after"}, "result_keys")
    change["result"] = comparison
    change["status"] = {"reject": "rejected", "inconclusive": "inconclusive"}.get(verdict(change), "planned")
    return check(register)


def adopt(register, name, now, approval=None):
    change = find(register, name)
    require(change["status"] == "planned" and verdict(change) == "adopt", "did_not_pass_its_rule")
    require(approval is not None or not needs_owner(change["plan"]), "needs_the_owner")
    change.update(status="adopted", adopted_at=now, approval=approval)
    return check(register)


def rollback(register, name, reason):
    change = find(register, name)
    require(change["status"] == "adopted", "not_in_use")
    change.update(status="rolled_back", note=_note(reason, "reason"))
    return check(register)


# --- the pieces -------------------------------------------------------------

# What starts a module without the owner asking: GitHub, the executor, the cycle or an agent.
STARTERS = (".github/workflows/*.yml", ".github/pilot/*.py", ".claude/agents/*.md", "AGENTS.md", "docs/ciclo.md")


def _imports(tree, names):
    """The modules of this package that a module uses, also when the import is inside a function."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            source = (node.module or "").removeprefix("orchestrator").lstrip(".")
            if node.level or (node.module or "").split(".")[0] == "orchestrator":
                found |= {source.split(".")[0]} if source else {alias.name for alias in node.names}
        elif isinstance(node, ast.Import):
            found |= {alias.name.split(".")[1] for alias in node.names if alias.name.startswith("orchestrator.")}
    return found & names


def pieces(root=board.ROOT):
    """Modules that nothing starts, and functions written more than once. It reads the text: it does not prove use."""
    sources = {path.stem: path.read_text(encoding="utf-8") for path in Path(root, "orchestrator").glob("*.py")
               if not path.stem.startswith("__")}
    names = set(sources)
    pending = set()
    for pattern in STARTERS:
        for path in Path(root).glob(pattern):
            content = path.read_text(encoding="utf-8")
            pending |= set(re.findall(r"\borchestrator[./](\w+)", content)) & names
            if path.suffix == ".py":
                pending |= _imports(ast.parse(content), names)
            else:
                pending |= set(re.findall(r"`(\w+)`", content)) & names
                # A workflow also starts what its scripts use: kaggle/run_experiment.py lives outside the package.
                for script in re.findall(r"\bkaggle/\w+\.py\b", content) if path.suffix == ".yml" else ():
                    if Path(root, script).is_file():
                        pending |= _imports(ast.parse(Path(root, script).read_text(encoding="utf-8")), names)
    started = set()
    while pending:
        name = pending.pop()
        started.add(name)
        pending |= _imports(ast.parse(sources[name]), names) - started
    return {"modules": len(names), "not_started": sorted(names - started),
            "repeated_functions": duplicates.find(sources)["repeated_functions"]}


# --- the measure ------------------------------------------------------------

def waits(data, days=7):
    """How long the tasks queued in the last days waited for their result; one that cannot run is not waiting."""
    since = data["now"] - datetime.timedelta(days=days)
    rows = []
    for name, task in data["tasks"].items():
        result = data["results"].get(name)
        if task["queued_at"] < since or (result is None and task["problem"] is not None):
            continue
        # A result stored before its task was a rewrite of the queue: it says nothing about the wait.
        if result is None or result["stored_at"] >= task["queued_at"]:
            rows.append({"queued_at": board.stamp(task["queued_at"]),
                         "finished_at": board.stamp(result["stored_at"]) if result else None})
    return {"days": days, **queue_times.measure(rows)}


def delivered(clone, pull, receipt):
    """Whether what was merged is, byte by byte, what the executor verified; None if it cannot be told."""
    try:
        files = failures.reports(receipt)[1]["files"]
        blobs = [board.git(clone, "rev-parse", f"{pull['merge_commit_sha']}:{f['path']}").decode().strip()
                 for f in files]
        return bool(files) and blobs == [f["blob"] for f in files]
    except (ValueError, KeyError, TypeError):
        return None


def runs_of(data, register, clone=board.ROOT):
    """One row per run with a receipt in the queue, oldest first."""
    rows = {r["task_id"]: r for r in board.build(data)["tasks"]}
    runs = []
    for name, receipt in data["results"].items():
        if board.dispatch.measured(name):
            continue  # a repeated task says nothing about real work; orchestrator.repeats reads it
        row, pull = rows[name], board.pull_of(data["pulls"] or [], name)
        if row["state"] == "DESCONOCIDO" and "run_id" not in row:
            state, usage, model = "unreadable", {}, None
        else:
            parsed = ledger.parse(receipt["text"])
            state = "verified" if parsed["state"] == "verified" else "failed"
            usage, model = parsed["usage"], parsed["model_requested"]
        first, rounds = loop.round_of(name)
        merged = pull and pull["merged_at"]
        runs.append({"task_id": name, "first": first.removesuffix(loop.RECOUNTED),
                     "retry": bool(rounds) or name.endswith(loop.RECOUNTED), "state": state,
                     "cause": row["reason"] if state == "failed" else None, "at": receipt["stored_at"], "model": model,
                     "provoked": first.removesuffix(loop.RECOUNTED) in register["provoked"],
                     "turns": usage.get("num_turns"), "output_tokens": usage.get("output_tokens"),
                     "overage": usage.get("using_overage"),
                     "intact": delivered(clone, pull, receipt["text"]) if merged else None,
                     "hours_to_merge": round((board.moment(merged) - receipt["stored_at"]).total_seconds() / 3600, 2)
                     if merged else None})
    return sorted(runs, key=lambda r: (r["at"], r["task_id"]))


def _median(runs, key):
    known = [r[key] for r in runs if r[key] is not None]
    return statistics.median(known) if known else None


def measure(runs, search):
    """Each part with its own numbers. Counts and not percentages: there are very few tasks."""
    # Claude refused these for lack of quota: nobody tried the task, so it is neither right nor wrong.
    refused = [r for r in runs if r["cause"] == "quota"]
    real = [r for r in runs if not r["provoked"] and r not in refused]
    first = [r for r in real if not r["retry"]]
    broken = [r for r in runs if r["state"] == "failed" and not r["retry"] and r not in refused]
    fixed = {r["first"] for r in runs if r["retry"] and r["state"] == "verified"}
    causes = {}
    for run in real:
        if run["cause"]:
            causes[run["cause"]] = causes.get(run["cause"], 0) + 1
    merged = [r for r in real if r["hours_to_merge"] is not None]
    areas = {area: {"failures": sum(causes.get(c, 0) for c in blamed), "of": len(real)}
             for area, blamed in BLAME.items()}
    areas["execution"]["extra_usage"] = sum(r["overage"] is True for r in runs)
    areas["correction"] = {"failed_tasks": len(broken), "corrected": sum(r["first"] in fixed for r in broken),
                           "provoked": sum(r["provoked"] for r in broken)}
    areas["review"] = {"merged": len(merged), "merged_untouched": sum(r["intact"] is True for r in merged),
                       "unknown": sum(r["intact"] is None for r in merged),
                       "median_hours_to_merge": _median(merged, "hours_to_merge")}
    areas["model"] = {"models": sorted({r["model"] for r in real if r["model"]}),
                      "median_turns": _median(real, "turns"), "median_output_tokens": _median(real, "output_tokens")}
    areas["search"] = search
    areas["tests"] = None  # nothing measures by itself how many errors the tests let through
    return {"tasks": len(first), "right_first_time": sum(r["state"] == "verified" for r in first),
            "unreadable": sum(r["state"] == "unreadable" for r in runs),
            "provoked": sorted({r["first"] for r in runs if r["provoked"]}), "causes": causes, "areas": areas,
            "refused": len(refused),
            "enough_for_ml": sum(causes.values()) >= ML_MIN_FAILURES}


def watch(change, runs):
    """What happened in real tasks since a change was adopted: wait, holds or worse."""
    since = parse_moment(change["adopted_at"], "change_adopted_at")
    real = [r for r in runs if not r["provoked"] and not r["retry"] and r["state"] != "unreadable"]

    def side(part):
        return len(part), sum(r["cause"] in change["plan"]["causes"] for r in part)
    (n_before, bad_before), (n_after, bad_after) = (side([r for r in real if r["at"] < since]),
                                                    side([r for r in real if r["at"] >= since]))
    # Two of them are already a pattern; without tasks before there is nothing to compare with.
    worse = bad_after >= REPEATED and n_before and bad_after * n_before > bad_before * n_after
    state = "worse" if worse else "wait" if n_after < MIN_AFTER or not n_before else "holds"
    return {"id": change["plan"]["id"], "state": state, "before": [bad_before, n_before], "after": [bad_after, n_after]}


def treated(register, runs):
    """What happened with each cause since it was corrected: a fix closes nothing until real tasks show it."""
    found = {}
    for cause, fix in register["treated"].items():
        after = [r for r in runs if not r["provoked"] and r["cause"] != "quota" and r["state"] != "unreadable"
                 and r["at"] >= parse_moment(fix["at"], "register_treated")]
        again = sum(r["cause"] == cause for r in after)
        found[cause] = {"what": fix["what"], "again": again, "of": len(after),
                        "state": "worse" if again >= REPEATED else "wait" if len(after) < MIN_AFTER else "holds"}
    return found


def next_step(measured, register, watched, fixes=None):
    """One thing to do, by fixed rules, the most urgent first."""
    def step(action, text, owner="claude"):
        return {"action": action, "text": text, "owner": owner}
    for seen in watched:
        if seen["state"] == "worse":
            return step("rollback", f"Deshacer {seen['id']}: hay más fallos de su tipo que antes "
                                    f"({seen['after'][0]} de {seen['after'][1]}; antes {seen['before'][0]} de "
                                    f"{seen['before'][1]}).")
    for change in register["changes"]:
        if change["status"] == "planned":
            name = change["plan"]["id"]
            if change["result"] is None:
                return step("measure", f"Medir {name} con sus casos, antes y después.")
            if needs_owner(change["plan"]):
                return step("ask_owner", f"{name} ha pasado su prueba. Toca una pieza protegida: decide Carlos.", "carlos")
            return step("adopt", f"Adoptar {name}: ha pasado su prueba.")
    causes = {c: fixes[c]["again"] if c in (fixes or {}) else n for c, n in measured["causes"].items()}
    worst = max(causes, key=lambda c: (causes[c], c), default=None)
    if worst and causes[worst] >= REPEATED:
        area = next(a for a, blamed in BLAME.items() if worst in blamed)
        return step("plan", f"Preparar un cambio en «{AREAS[area]}»: {failures.CAUSES[worst][1]} "
                            f"({causes[worst]} veces" + (" después de corregirlo)." if worst in (fixes or {}) else ")."))
    return step("collect", "No hay un fallo real repetido que corregir. Hacen falta encargos más "
                           "difíciles: si todo sale bien a la primera, ninguna mejora se nota.")


def cycle(data, register, search, clone=board.ROOT):
    check(register)
    runs = runs_of(data, register, clone)
    measured = measure(runs, search)
    watched = [watch(c, runs) for c in register["changes"] if c["status"] == "adopted"]
    fixes = treated(register, runs)
    noted = ledger_experience.summarize_ledger(data["records"])
    return {"at": board.stamp(data["now"]), **measured, "watched": watched, "treated": fixes, "pieces": pieces(clone),
            "waits": waits(data),
            "noted": {key: noted[key] for key in ("total", "passed", "failed", "turns_total")},
            "changes": [{"id": c["plan"]["id"], "area": c["plan"]["area"], "status": c["status"],
                         "verdict": verdict(c)} for c in register["changes"]],
            "next": next_step(measured, register, watched, fixes), "unknown": data["unknown"]}


def text(report):
    """The same report for the owner, short and without codes."""
    areas, search, wait = report["areas"], report["areas"]["search"], report["waits"]
    alone = report["pieces"]["not_started"]

    def hours(minutes):
        return "desconocida" if minutes is None else f"{minutes:.0f} min" if minutes < 90 else f"{minutes / 60:.1f} h".replace(".", ",")

    def share(area):
        return f"{areas[area]['failures']} fallos en {areas[area]['of']} ejecuciones"
    lines = [f"Medición del {report['at'][:10]}",
             f"Encargos de la cola que salieron bien a la primera: {report['right_first_time']} de {report['tasks']}"
             + (f" (aparte, {len(report['provoked'])} hecho para fallar)" if report["provoked"] else "")
             + (f"; {report['refused']} sin intentar por falta de cuota" if report["refused"] else ""), "",
             *(f"- {AREAS[a]}: {share(a)}" for a in BLAME),
             f"- {AREAS['correction']}: {areas['correction']['corrected']} de {areas['correction']['failed_tasks']} "
             f"corregidos ({areas['correction']['provoked']} provocados)",
             f"- {AREAS['review']}: {areas['review']['merged_untouched']} de {areas['review']['merged']} "
             "fusionados sin retoques",
             f"- {AREAS['model']}: {len(areas['model']['models'])} modelo en uso; sin otro no hay comparación"
             if len(areas["model"]["models"]) == 1 else f"- {AREAS['model']}: {len(areas['model']['models'])} modelos",
             f"- {AREAS['search']}: {search['right']} de {search['questions']} preguntas, "
             f"{search['false_answers']} respuestas falsas",
             f"- {AREAS['tests']}: desconocido, nada lo mide de forma automática",
             f"- Espera de la cola, últimos {wait['days']} días: mediana {hours(wait['median_minutes'])}, la mayor "
             f"{hours(wait['longest_minutes'])}, {wait['finished']} terminados y {wait['pending']} esperando",
             f"- Piezas: {len(alone)} de {report['pieces']['modules']} módulos sin nada que los arranque"
             + (f" ({', '.join(alone)})" if alone else "")
             + f"; {report['pieces']['repeated_functions']} funciones repetidas",
             f"- Encargos anotados en el registro: {report['noted']['passed']} de {report['noted']['total']} bien", ""]
    names = {"planned": "en prueba", "adopted": "en uso", "rejected": "descartado", "inconclusive": "no concluyente",
             "rolled_back": "deshecho"}
    lines += [f"Cambio {c['id']} ({AREAS[c['area']]}): {names[c['status']]}"
              + (", ha pasado su prueba" if c["status"] == "planned" and c["verdict"] == "adopt" else "")
              for c in report["changes"]]
    lines += [f"Arreglo de «{failures.CAUSES[cause][1]}»: {fix['again']} fallos iguales en {fix['of']} encargos desde "
              f"entonces; {dict(worse='no ha bastado', wait='aún son pocos para saberlo', holds='aguanta')[fix['state']]}"
              for cause, fix in report["treated"].items()]
    lines += [f"Desconocido: {name}" for name in report["unknown"]]
    lines += [f"Machine Learning: {'hay datos para probarlo' if report['enough_for_ml'] else 'todavía no hay datos'}",
              f"Siguiente paso: {report['next']['text']}"]
    return "\n".join(lines)


def save(path, register):
    """Write the whole file or nothing."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(check(register), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.improve", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--register", type=Path, default=REGISTER)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-fetch", action="store_true", help="use the local copy of main and the queue")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("register").add_argument("plan", type=Path)
    measuring = commands.add_parser("result")
    measuring.add_argument("id")
    measuring.add_argument("comparison", type=Path)
    adopting = commands.add_parser("adopt")
    adopting.add_argument("id")
    adopting.add_argument("--approval")
    undoing = commands.add_parser("rollback")
    undoing.add_argument("id")
    undoing.add_argument("--reason", required=True)
    args = parser.parse_args(argv)

    def load(path):
        return read_json(path.read_text(encoding="utf-8"))
    try:
        register = check(load(args.register))
        if args.command is None:
            search = knowledge_eval.evaluate(knowledge_eval.load(SEARCH_BATTERY))[0]
            report = cycle(board.gather(fetch=not args.no_fetch), register,
                           {k: search[k] for k in ("questions", "right", "false_answers")})
            print(json.dumps(report, indent=1, ensure_ascii=False) if args.json else text(report))
            return 0
        if args.command == "register":
            add(register, load(args.plan))
        elif args.command == "result":
            record(register, args.id, load(args.comparison))
        elif args.command == "adopt":
            now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
            adopt(register, args.id, now, args.approval)
        else:
            rollback(register, args.id, args.reason)
        save(args.register, register)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"improve refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    print(json.dumps([{"id": c["plan"]["id"], "status": c["status"], "verdict": verdict(c)}
                      for c in register["changes"]]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
