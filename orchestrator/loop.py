"""Treat every failed receipt once: repair it within bounds, or stop and say why.

    python3 -m orchestrator.loop                 # show what it would do; changes nothing
    python3 -m orchestrator.loop --apply         # queue the repairs and note every decision
    python3 -m orchestrator.loop --clear TASK_ID # only after the owner says the quota is right

Each decision is one file, `decisions/ID.json`, in the queue branch. The new task and its decision enter
in the same commit, so an interrupted pass leaves neither, and a second pass finds nothing to do. The
limits are constants of this code and of the coordinator: no receipt, task or decision can raise them.
It never runs, approves, publishes or merges anything. The executor calls it after storing a failed receipt;
its own pause after two failures in a day decides when a queued repair may run.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from . import board, failures, ledger

import coordinator  # noqa: E402  (board adds its directory to the path)
import dispatch  # noqa: E402
import executor  # noqa: E402
import prepare  # noqa: E402

RECOUNTED = "-n1"  # a bad count is corrected once and is not a round of the model
ESCALATE, HOLD = "escalate", "hold"
ADVICE = {
    "quota": "comprobar la cuota y el uso extra en Claude antes de seguir",
    "environment": "leer la ejecución en dvs-executor antes de repetir nada",
    "infrastructure": "leer la ejecución en dvs-executor antes de repetir nada",
    "no_verdict": "leer la ejecución en dvs-executor antes de repetir nada",
    "unknown": "leer el recibo a mano y añadir su causa al diagnóstico",
    "too_large": "dividir el encargo en dos",
    "contradictory": "leer en el recibo qué ve contradictorio y reescribir el encargo con otro nombre",
    "base_broken": "arreglar main y preparar el encargo de nuevo",
    "miscounted": "preparar el encargo de nuevo sobre la main actual",
    "external_case_failed": "probar el caso con una implementación de referencia: quizá sobra el criterio",
}
REASONS = {
    "cause_not_repairable": "esta causa no se arregla repitiendo",
    "rounds_exhausted": f"ya se corrigió {coordinator.MAX_REPAIRS} veces",
    "cause_repeated": "la misma causa se repite tras corregir",
    "already_recounted": "la cuenta ya se corrigió una vez",
    "task_unreadable": "no se puede leer el encargo original",
}


def round_of(task_id):
    """(first task, corrections already made), with the names `coordinator.repair` gives."""
    stem, _, number = task_id.rpartition("-r")
    return (stem, int(number)) if stem and number.isdigit() else (task_id, 0)


def lineage(task_id):
    """The attempts up to this one, oldest first."""
    stem, done = round_of(task_id)
    return [stem] + [f"{stem}-r{n}" for n in range(1, done + 1)]


def decide(data):
    """What follows each failure without a decision. Pure: the input of `board.build`."""
    rows = {r["task_id"]: r for r in board.build(data)["tasks"]}
    failed = {name: row for name, row in rows.items() if row["state"] == "FALLIDA"}
    stopped = any(r["reason"] == "quota" and not (r["decision"] or {}).get("cleared") for r in failed.values())
    decisions = []
    for name, row in failed.items():
        stem, done = round_of(name)
        # A repair made by hand counts as treated too.
        if row["decision"] or {f"{stem}-r{done + 1}", name + RECOUNTED} & (set(data["tasks"]) | set(rows)):
            continue
        cause, allowed, following, reason = row["reason"], row["diagnosis"]["action"], None, None
        action = ESCALATE
        before = failed.get(lineage(name)[-2]) if done else None
        if allowed not in (failures.REPAIR, failures.RECOUNT) or dispatch.measured(name):
            reason = "cause_not_repairable"
        elif (data["tasks"].get(name) or {}).get("manifest") is None:
            reason = "task_unreadable"
        elif allowed == failures.RECOUNT and (done or name.endswith(RECOUNTED)):
            reason = "already_recounted"
        elif allowed == failures.REPAIR and done >= coordinator.MAX_REPAIRS:
            reason = "rounds_exhausted"
        elif before and before["reason"] == cause:
            reason = "cause_repeated"
        elif stopped:
            action, reason = HOLD, "quota_unconfirmed"
        else:
            action = allowed
            following = name + RECOUNTED if allowed == failures.RECOUNT else f"{stem}-r{done + 1}"
        decisions.append({"task_id": name, "run_id": row["run_id"], "round": done, "cause": cause,
                          "causes": row["diagnosis"]["causes"], "facts": row["diagnosis"]["facts"],
                          "action": action, "reason": reason, "next_task": following,
                          "owner": "carlos" if cause == "quota" else "claude"})
    for decision in decisions:
        if decision["action"] == ESCALATE:
            decision["report"] = report(decision, data, failed)
    return decisions


def report(decision, data, failed):
    """At most ten lines for whoever has to decide, in our own words."""
    name, cause = decision["task_id"], decision["cause"]
    manifest = (data["tasks"].get(name) or {}).get("manifest") or {}
    lines = [f"Encargo {name}: parado.",
             "Se quería: " + str((manifest.get("spec") or {}).get("objective", "desconocido"))[:200]]
    lines += [f"Intento {n}: {failures.CAUSES[failed[t]['reason']][1]}." if t in failed else f"Intento {n}: sin datos."
              for n, t in enumerate(lineage(name)[-3:], 1)]
    return lines + [f"Por qué no se repite: {REASONS.get(decision['reason'], decision['reason'])}.",
                    "Opciones: replantear el encargo, hacerlo en una sesión o descartarlo.",
                    f"Recomendación: {ADVICE.get(cause, 'replantear el encargo en vez de corregirlo otra vez')}."]


def request_for(decision, data, now):
    """The new request, built by the coordinator, with the machine diagnosis added."""
    name, new = decision["task_id"], decision["next_task"]
    record = ledger.parse(data["results"][name]["text"])
    if record["state"] == "accepted":  # it ended without a verdict of its own
        record["state"] = "failed"
    with tempfile.TemporaryDirectory() as tasks:
        manifest = data["tasks"][name]["manifest"]
        Path(tasks, f"{name}.json").write_text(json.dumps(manifest), encoding="utf-8")
        request = coordinator.repair(name, [record], tasks, now)
    spec = request["spec"]
    if decision["action"] == failures.RECOUNT:
        coordinator.require(len(new) <= 40, "task_id_too_long")
        spec.update(task_id=new, branch=f"orch/{new}", restrictions=list(manifest["spec"]["restrictions"]))
        request["limits"] = {**request["limits"], "baseline_tests": decision["facts"]["base_tests"]}
        if "update_files" in request:
            request["edit_format"] = manifest.get("edit_format", "full")
        return request
    coordinator.require(spec["task_id"] == new, "unexpected_task_id")
    diagnosis = {"previous_task": name, "round": decision["round"] + 1, "causes": decision["causes"],
                 **decision["facts"]}
    spec["restrictions"].append("Correct what this machine diagnosis of the previous attempt shows: "
                                + json.dumps(diagnosis, sort_keys=True))
    return request


def prepared(decision, data, clone):
    """The bytes of the next task, accepted by the same rules the executor will apply."""
    now, new = data["now"], decision["next_task"]
    plan, raw = prepare.prepare(request_for(decision, data, now), clone, now=now, records=data["records"])
    if raw is None or plan["status"] != "awaiting_human_approval":
        raise ValueError("not_prepared: " + "; ".join(plan["blockers"])[:200])
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, f"{new}.json").write_bytes(raw)
        problem = board.problem(new, sha256(raw).hexdigest(), directory, clone, now, data["records"],
                                data["results"])
    if problem:
        raise ValueError(f"queue_would_skip_it: {problem}")
    return raw


def commit(clone, files, message):
    """Add files to the queue branch in one commit. Never forced: a lost race changes nothing."""
    git = coordinator.git
    ref = f"refs/remotes/origin/{executor.QUEUE}"
    parent = git(clone, "rev-parse", ref)
    with tempfile.TemporaryDirectory() as directory:
        index = {**os.environ, "GIT_INDEX_FILE": str(Path(directory, "index"))}
        git(clone, "read-tree", parent, env=index)
        for name, raw in sorted(files.items()):
            path = Path(directory, "file")
            path.write_bytes(raw)
            blob = git(clone, "hash-object", "-w", "--no-filters", str(path))
            git(clone, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", env=index)
        tree = git(clone, "write-tree", env=index)
    new = git(clone, "commit-tree", tree, "-p", parent, "-m", message)
    git(clone, "push", "--quiet", "origin", f"{new}:refs/heads/{executor.QUEUE}")
    git(clone, "update-ref", ref, new)
    return new


def treat(data, clone, apply=False):
    """Decide, prepare and, only with ``apply``, write tasks and decisions together."""
    decisions, files = decide(data), {}
    for decision in decisions:
        if decision["next_task"]:
            try:
                files[f"tasks/{decision['next_task']}.json"] = prepared(decision, data, clone)
            except (ValueError, KeyError, TypeError) as error:
                decision.update(action=ESCALATE, next_task=None,
                                reason=str(error) if isinstance(error, ValueError) else type(error).__name__)
                failed = {r["task_id"]: r for r in board.build(data)["tasks"] if r["state"] == "FALLIDA"}
                decision["report"] = report(decision, data, failed)
        if decision["action"] != HOLD:
            noted = {**decision, "version": 1, "decided_at": board.stamp(data["now"]), "cleared": False}
            files[f"decisions/{decision['task_id']}.json"] = dump(noted)
    written = commit(clone, files, "Decide on " + ", ".join(
        d["task_id"] for d in decisions if d["action"] != HOLD)) if apply and files else None
    return {"applied": written, "decisions": decisions}


def dump(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def clear(data, clone, task_id):
    """The owner confirmed the quota: the queue and later repairs may continue. The failed task stays closed."""
    decision = data["decisions"].get(task_id)
    if not decision or decision.get("cause") != "quota" or decision.get("cleared"):
        raise ValueError("no open quota decision on that task")
    return {"applied": commit(clone, {f"decisions/{task_id}.json": dump(
        {**decision, "cleared": True, "cleared_at": board.stamp(data["now"])})},
                              f"Quota confirmed by the owner after {task_id}")}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.loop", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    chosen = parser.add_mutually_exclusive_group()
    chosen.add_argument("--apply", action="store_true")
    chosen.add_argument("--clear", metavar="TASK_ID")
    args = parser.parse_args(argv)
    try:
        data = board.gather()
        result = clear(data, board.ROOT, args.clear) if args.clear else treat(data, board.ROOT, args.apply)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"loop refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
