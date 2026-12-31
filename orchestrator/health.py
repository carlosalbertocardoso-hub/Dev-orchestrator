"""One answer to "is DVS alive?": the executor, main, the queue, what waits and the private records.

    python3 -m orchestrator.health [--json] [--no-fetch] [--private DIR [--cycle | --end RESULT [--note TEXT]]]
                                   [--publish]

It reads the same snapshot as `orchestrator.board` and adds what no task shows: whether anybody pushed lately, which
pull requests wait, and whether the private records can still be read. What could not be read is `unknown`, never ok.

DIR holds `ciclo.json` (orchestrator.cycle) and `lecciones.json` (orchestrator.experience). With --cycle, only for the
scheduled cycle, it notes that the cycle started and keeps a dated copy in DIR/copias of each record that is valid and
has changed. A record that lost an entry of its last copy is an error and is not copied: entries are closed or expire,
they are not removed. The copies live in the same folder: they protect from a bad write, not from losing the folder.
DIR/series holds the daily data of every project (orchestrator.ml_projects): --cycle also trains what is due.
With --end, the cycle notes that it finished and how; one that never did is told by the next. With DIR it also checks
that the daily watcher of GitHub ran by itself, because nobody else looks at the watcher.

With --publish, the shared part, never the private one, replaces the block between two marks at the top of the
CHECKPOINT comment: that block is computed, and the rest of the comment is left as it was.
Nothing else is written, and nothing is queued, merged or sent.

Exit code: 0 nothing failed, 1 something failed, 2 refused, 3 nothing failed but something is unknown.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

from . import board, cycle, experience, improve, ledger, loop, minutes_forecast, ml_projects
from .data_contract import is_text, parse_moment, read_json, require
from .router import load_catalog

HOUR = datetime.timedelta(hours=1)
QUIET = 24 * HOUR  # nobody pushed anything to the repository, not even the executor
WAITING = 24 * HOUR  # a pull request that nobody closes
CYCLE_LATE = 30 * HOUR  # it starts once a day, and may start hours late
EVIDENCE_DAYS = 30  # a route that nobody has seen work for longer is no longer known to work
MARKS = {"ok": "BIEN", "warn": "AVISO", "fail": "FALLA", "unknown": "NO SE SABE"}
PULSE = "ultimo-ciclo.json"
RUNS = 60  # cycles that PULSE remembers: a week
RESULTS = ("done", "nothing", "waiting", "failed")  # how a cycle ended
WATCHER = f"repos/{ledger.REPOSITORY}/actions/workflows/watch.yml"
WATCHER_LATE = 30 * HOUR  # it starts once a day, and GitHub may start it hours late
CHECKPOINT = f"repos/{ledger.REPOSITORY}/issues/comments/8003328895"
START, END = "<!-- dvs-status:start -->", "<!-- dvs-status:end -->"
SERIES = "series"  # folder of orchestrator.ml_projects inside DIR
MINUTES = "dvs-minutos"  # its series with the minutes of this repository
# The executor lives in another repository: its runs are counted by their receipts, at an assumed cost.
RUN_MINUTES, NOTICE, ALLOWANCE = 7, 1500, 2000
MERGED = 5  # merges that the published status names
ALERTS = {  # alert of the board: (check, status, text)
    "schedule_silent": ("executor", "fail", "El ejecutor se ha saltado todos sus turnos de más de una hora"),
    # It works as designed and goes on by itself, so it is not a breakdown.
    "executor_paused": ("executor", "warn", "El ejecutor está en pausa prudente hasta mañana por los fallos de hoy"),
    "quota": ("executor", "fail", "Hay que revisar la cuota antes de seguir"),
    "queue_empty": ("queue", "warn", "La cola está vacía"),
    "expires_soon": ("queue", "warn", "Un encargo caduca pronto"),
}


def item(name, status, text):
    return {"id": name, "status": status, "text": text}


def ago(delta):
    hours = int(delta / HOUR)
    return "hace menos de 1 h" if hours < 1 else f"hace {hours} h" if hours < 48 else f"hace {hours // 24} días"


def settled(snapshot, view, provoked=()):
    """Failed tasks that ask for nothing: provoked on purpose, or whose same objective was merged later."""
    def objective(name):
        return (((snapshot["tasks"].get(name) or {}).get("manifest") or {}).get("spec") or {}).get("objective")
    stored = {name: result["stored_at"] for name, result in snapshot["results"].items()}
    good = [(objective(t["task_id"]), stored[t["task_id"]]) for t in view["tasks"]
            if t["task_id"] in stored and t["state"] == "FUSIONADA" and objective(t["task_id"])]
    return {t["task_id"] for t in view["tasks"] if t["state"] == "FALLIDA" and (
        loop.round_of(t["task_id"])[0] in provoked
        or any(what == objective(t["task_id"]) and when > stored[t["task_id"]] for what, when in good))}


def judge(snapshot, view, pushed_at, provoked=()):
    """The checks of the shared part. The same facts give the same answer."""
    now, found = snapshot["now"], []
    found.append({"green": item("main", "ok", "La versión principal pasa sus pruebas"),
                  "red": item("main", "fail", "La versión principal no pasa sus pruebas"),
                  "running": item("main", "warn", "Las pruebas de la versión principal están en marcha"),
                  }.get(view["main_ci"], item("main", "unknown", "No se sabe si la versión principal pasa sus pruebas")))
    seen = set()
    for alert in view["alerts"]:
        name, _, subject = alert["id"].partition(":")
        if name in ALERTS:
            check, status, text = ALERTS[name]
            seen.add(check)
            found.append(item(check, status, f"{text}{f': {board.shown(subject)}' if subject else ''}"))
    last = max((r["stored_at"] for r in snapshot["results"].values()), default=None)
    waiting = [t for t in view["tasks"] if t["state"] in ("PENDIENTE", "SIN_RESPUESTA")]
    if "executor" not in seen:
        found.append(item("executor", "ok", f"Último resultado del ejecutor, {ago(now - last)}") if last
                     else item("executor", "unknown", "El ejecutor no ha dejado ningún resultado"))
    if "queue" not in seen:
        found.append(item("queue", "ok", f"Encargos esperando turno: {len(waiting)}"))
    closed = settled(snapshot, view, provoked)
    for state, text in (("FALLIDA", "falló y nadie lo ha retomado"), ("CADUCADA", "caducó sin hacerse"),
                        ("BLOQUEADA", "no se puede ejecutar"), ("VERIFICADA_SIN_PR", "está hecho y sin publicar"),
                        ("DESCONOCIDO", "tiene un resultado que no se ha podido leer")):
        for task in view["tasks"]:
            if task["state"] == state and task["task_id"] not in closed and not (task.get("decision") or {}).get("next_task"):
                found.append(item("tasks", "unknown" if state == "DESCONOCIDO" else "warn", f"{board.shown(task['task_id'])} {text}"))
    if pushed_at is None:
        found.append(item("activity", "unknown", "No se ha podido leer la actividad del repositorio"))
    else:
        quiet = now - pushed_at
        found.append(item("activity", "fail" if quiet > QUIET else "ok", f"Último cambio subido, {ago(quiet)}"))
    if snapshot["pulls"] is not None:  # otherwise it is already in `unknown`
        old = sorted(p["number"] for p in snapshot["pulls"]
                     if p["state"] == "open" and now - board.moment(p["created_at"]) > WAITING)
        found.append(item("pulls", "warn", "Llevan más de un día abiertas las PR " + ", ".join(map(str, old))) if old
                     else item("pulls", "ok", "Ninguna PR lleva más de un día abierta"))
    return found + [item("reading", "unknown", f"No se ha podido leer: {name}") for name in snapshot["unknown"]]


# --- the private records ----------------------------------------------------

def _cycle_entries(record):
    cycle.check(record)
    return ({f["id"] for f in record["findings"]}
            | {json.dumps(r, sort_keys=True) for r in record["reminders"]})


def _lesson_entries(record):
    experience.summarize(record)
    return {f"{r['task']} {r['sha']}" for r in record}


RECORDS = {"ciclo": _cycle_entries, "lecciones": _lesson_entries}


def write(path, data):
    """All or nothing: an interrupted write leaves the previous file."""
    partial = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        partial.write_bytes(data)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def copies(folder, name):
    return sorted((folder / "copias").glob(f"{name}-[0-9]*.json"))


def record(folder, name, now, keep):
    """Read one private record, compare it with its last copy and, when asked, keep a new one."""
    path, entries, saved = folder / f"{name}.json", RECORDS[name], copies(folder, name)
    hint = f"; última copia buena: copias/{saved[-1].name}" if saved else ""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        # A record that never existed is not known; one that had copies was lost.
        return item(name, "fail" if saved else "unknown", f"Falta {path.name}{hint}")
    except OSError:
        return item(name, "unknown", f"No se ha podido leer {path.name}")
    try:
        present = entries(read_json(raw.decode("utf-8")))
    except (ValueError, KeyError, TypeError, AttributeError):
        return item(name, "fail", f"{path.name} está estropeado{hint}")
    try:
        before = saved[-1].read_bytes() if saved else None
        lost = entries(read_json(before.decode("utf-8"))) - present if saved else set()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return item(name, "fail", f"La última copia de {path.name} está estropeada: copias/{saved[-1].name}")
    if lost:
        return item(name, "fail", f"{path.name} ha perdido apuntes ({len(lost)}){hint}")
    if keep and raw != before:
        try:
            (folder / "copias").mkdir(exist_ok=True)
            write(folder / "copias" / f"{name}-{now:%Y%m%dT%H%M%SZ}.json", raw)
        except OSError:
            return item(name, "fail", f"{path.name} se lee bien, pero no se ha podido copiar")
        return item(name, "ok", f"{path.name} se lee bien y tiene copia nueva")
    return item(name, "ok", f"{path.name} se lee bien" + ("" if raw == before else "; tiene cambios sin copiar"))


def pulse(folder, now, started=False, ended=None, note=None):
    """When the scheduled cycle last started and whether it finished, judged before noting this start or this end."""
    path, last, runs = folder / PULSE, None, []
    try:
        saved = read_json(path.read_text(encoding="utf-8"))
        last, runs = parse_moment(saved["started"]), saved.get("runs", [])  # the first ones only had their start
        require(type(runs) is list and all(type(r) is dict and parse_moment(r["started"]) for r in runs), "runs")
        found = [item("cycle", "warn", "La hora del último ciclo está en el futuro") if last > now else
                 item("cycle", "fail" if now - last > CYCLE_LATE else "ok", f"Último ciclo, {ago(now - last)}")]
    except FileNotFoundError:
        found = [item("cycle", "ok" if started else "unknown",
                      "Primer ciclo anotado" if started else "Todavía no hay ningún ciclo anotado")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        last, runs = None, []
        found = [item("cycle", "unknown", f"No se ha podido leer {PULSE}")]
    if started and runs and runs[-1].get("ended") is None:
        found.append(item("cycle_end", "warn", "El ciclo anterior no anotó su final: mirar qué dejó a medias"))
    elif runs and runs[-1].get("result") == "failed":
        found.append(item("cycle_end", "warn", f"El último ciclo acabó mal: {runs[-1].get('note') or 'sin detalle'}"))
    moment = now.isoformat(timespec="seconds")
    if started:
        runs.append({"started": moment, "ended": None, "result": None, "note": None})
    elif ended:
        if not runs or runs[-1].get("ended") is not None:
            return [*found, item("cycle_end", "fail", "No hay ningún ciclo empezado que cerrar")]
        runs[-1].update(ended=moment, result=ended, note=note)
    if started or ended:
        try:
            write(path, json.dumps({"started": runs[-1]["started"], "runs": runs[-RUNS:]}, ensure_ascii=False,
                                   indent=1).encode())
        except OSError:
            return [item("cycle", "fail", "No se ha podido anotar este ciclo")]
    return found


def private(folder, now, started=False, ended=None, note=None):
    require(folder.is_dir(), "private_folder")
    return pulse(folder, now, started, ended, note) + [record(folder, name, now, started or ended is not None)
                                                       for name in RECORDS] + learning(folder / SERIES, now, started)


def learning(folder, now, started=False):
    """The daily series of every project. Only the start of the cycle trains; the rest just looks."""
    if not folder.exists():
        return []
    try:
        return [item("learning", one["status"], one["text"]) for one in ml_projects.states(folder, now, started)]
    except (OSError, ValueError, KeyError, TypeError):
        return [item("learning", "fail", "No se ha podido leer la lista de datos de los proyectos")]


def minutes(days, receipts, now):
    """When the GitHub allowance ends at the pace of the last week. An estimate: the account is not readable."""
    today = now.date()
    month = {day: value for day, value in days.items() if day[:7] == f"{today:%Y-%m}"}
    week = [days.get((today - datetime.timedelta(n)).isoformat()) for n in range(1, 8)]
    if len(month) < today.day - 1 or not month or None in week or None in month.values():
        return item("minutes", "ok", "Minutos de GitHub: faltan días para prever cuándo se acaban")
    tasks = [r for r in receipts if f"{r:%Y-%m}" == f"{today:%Y-%m}"]
    lately = sum(now - r <= datetime.timedelta(7) for r in tasks)
    used = sum(month.values()) + RUN_MINUTES * len(tasks)
    resets = (today.replace(day=28) + datetime.timedelta(4)).replace(day=1)
    seen = minutes_forecast.forecast({
        "used": round(used, 1), "per_day": round((sum(week) + RUN_MINUTES * lately) / 7, 1), "notice": NOTICE,
        "limit": ALLOWANCE, "today": today.isoformat(), "resets": resets.isoformat()})
    said = f"Minutos de GitHub, estimación: unos {used:.0f} de {ALLOWANCE} este mes"
    if seen["limit_on"]:
        return item("minutes", "warn", f"{said}; a este ritmo se acaban el {seen['limit_on']}")
    return item("minutes", "ok", f"{said}; a este ritmo llegan a fin de mes")


def routes(catalog, now):
    """Accredited routes whose last evidence is undated or old. It only warns: the selector does not change."""
    old = []
    for route in catalog["routes"]:
        if route["status"] != "verified":
            continue
        try:
            fresh = now.date() - datetime.date.fromisoformat(route["verified_on"]) <= datetime.timedelta(EVIDENCE_DAYS)
        except (KeyError, TypeError, ValueError):
            fresh = False
        if not fresh:
            old.append(route["id"])
    return item("routes", "warn" if old else "ok",
                f"Rutas sin prueba reciente (más de {EVIDENCE_DAYS} días o sin fecha): {', '.join(old)}" if old else
                f"Las rutas acreditadas tienen prueba de los últimos {EVIDENCE_DAYS} días")


# --- the watcher and the published status -----------------------------------

def watcher(read, now):
    """Whether the daily watcher starts by itself. It cannot tell that it never ran, so the cycle does."""
    try:
        flow = json.loads(read(WATCHER))
        runs = json.loads(read(f"{WATCHER}/runs?event=schedule&per_page=1"))["workflow_runs"]
        last = board.moment(runs[0]["created_at"] if runs else flow["created_at"])
        active = flow["state"] == "active"
    except (ValueError, KeyError, TypeError, AttributeError):
        return item("watcher", "unknown", "No se ha podido leer el vigilante diario")
    if not active:
        return item("watcher", "fail", "El vigilante diario está desactivado en GitHub")
    said = (f"El vigilante diario arrancó solo {ago(now - last)}" if runs
            else f"El vigilante diario todavía no ha arrancado solo; se creó {ago(now - last)}")
    return item("watcher", "fail" if now - last > WATCHER_LATE else "ok" if runs else "warn", said)


def status(snapshot, view, found):
    """The block for the CHECKPOINT. Only facts of the repository: never a private record."""
    def names(pulls):
        return ", ".join(f"#{p['number']}" for p in pulls) or "ninguna"
    lines = [START, f"**Estado calculado, {view['generated_at']}** (lo escribe `orchestrator.health --publish`; "
                    "si contradice al texto de abajo, vale este)",
             f"- `main` en `{view['main'][:7]}`, ejecutor con control `{(view['control_sha'] or 'desconocido')[:11]}`"]
    pulls = snapshot["pulls"]
    if pulls is not None:  # otherwise `found` says that they were not read
        merged = sorted((p for p in pulls if p["merged_at"]), key=lambda p: p["merged_at"], reverse=True)
        lines.append(f"- PR abiertas: {names([p for p in pulls if p['state'] == 'open'])}. "
                     f"Últimas fusionadas: {names(merged[:MERGED])}")
    return "\n".join([*lines, *text(found).splitlines(), END])


def insert(body, block):
    """The comment with its computed block replaced, or put first. Refused if the marks are not one clean pair."""
    require(block.count(START) == block.count(END) == 1, "status_marks")
    if START not in body and END not in body:
        return f"{block}\n\n{body}"
    before, start, rest = body.partition(START)
    old, end, after = rest.partition(END)
    require(start and end and START not in rest and END not in after, "status_marks")
    return before + block + after


def send(path, body):
    try:
        reply = subprocess.run(["gh", "api", "-X", "PATCH", path, "--input", "-"], input=json.dumps({"body": body}),
                               capture_output=True, text=True)
    except OSError:
        raise ValueError("github_unreadable") from None
    require(reply.returncode == 0, "github_refused_the_status")


def publish(block):
    # Read just before writing: other sessions edit the same comment.
    send(CHECKPOINT, insert(json.loads(board.gh(CHECKPOINT))["body"], block))


# --- all together -----------------------------------------------------------

def last_push(read):
    try:
        return board.moment(json.loads(read(f"repos/{ledger.REPOSITORY}"))["pushed_at"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def code(found):
    states = {f["status"] for f in found}
    return 1 if "fail" in states else 3 if "unknown" in states else 0


def text(found):
    verdict = {0: "DVS está en marcha.", 1: "DVS tiene algo roto o parado.",
               3: "Nada roto a la vista, pero hay cosas que no se han podido comprobar."}[code(found)]
    order = ("fail", "unknown", "warn", "ok")
    return "\n".join([verdict] + [f"- {MARKS[f['status']]}: {f['text']}"
                                  for f in sorted(found, key=lambda f: order.index(f["status"]))])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.health", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-fetch", action="store_true", help="use the local copy of main and the queue")
    parser.add_argument("--private", type=Path, metavar="DIR")
    parser.add_argument("--cycle", action="store_true", help="only the scheduled cycle: note its start and keep copies")
    parser.add_argument("--end", choices=RESULTS, help="only the scheduled cycle: note its end and how it went")
    parser.add_argument("--note", metavar="TEXT", help="one line about the end")
    parser.add_argument("--publish", action="store_true", help="update the computed status of the CHECKPOINT")
    args = parser.parse_args(argv)
    if (args.cycle or args.end) and not args.private:
        parser.error("--cycle and --end need --private")
    if args.cycle and args.end:
        parser.error("--cycle and --end are two moments")
    if args.note is not None and (not args.end or not is_text(args.note) or len(args.note.splitlines()) != 1):
        parser.error("--note is one line that goes with --end")
    found, now = [], datetime.datetime.now(datetime.timezone.utc)
    try:
        # First and apart: that GitHub does not answer must not leave the records without a copy.
        if args.private:
            found += private(args.private, now, args.cycle, args.end, args.note)
    except (OSError, ValueError) as error:
        print(f"health refused: {error}", file=sys.stderr)
        return 2
    try:
        snapshot = board.gather(fetch=not args.no_fetch)
        view = board.build(snapshot)
        provoked = improve.check(read_json(improve.REGISTER.read_text(encoding="utf-8")))["provoked"]
        shared = judge(snapshot, view, last_push(board.gh), provoked) + [routes(load_catalog(), now)]
        if args.private or args.publish:  # the watcher itself has no permission to read its own runs
            shared.append(watcher(board.gh, now))
        found = shared + found
        if args.private and (args.private / SERIES).exists():
            try:
                days = ml_projects.read_days(args.private / SERIES, MINUTES)
            except (OSError, ValueError):
                days = {}  # `learning` already says that the file is broken
            found.append(minutes(days, [r["stored_at"] for r in snapshot["results"].values()], now))
    except (OSError, ValueError) as error:
        found.append(item("board", "unknown", f"No se ha podido leer la cola ni GitHub ({error})"))
    else:
        if args.publish:
            try:
                publish(status(snapshot, view, shared))
            except (OSError, ValueError, KeyError, TypeError) as error:
                found.append(item("status", "fail", f"No se ha podido publicar el estado ({error})"))
    print(json.dumps(found, ensure_ascii=False, indent=1) if args.json else text(found))
    return code(found)


if __name__ == "__main__":
    sys.exit(main())
