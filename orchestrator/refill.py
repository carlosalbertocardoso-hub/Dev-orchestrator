"""When the queue runs dry, queue the next tasks of the mandate.

    python3 -m orchestrator.refill            # show what it would queue, and why not the rest; changes nothing
    python3 -m orchestrator.refill --apply    # queue them

The tasks come from `orchestrator/backlog.json` as merged in main, in its order: what nobody reviewed is never
queued. Each entry says which part of the mandate it covers. This module chooses, prepares and checks; it does
not invent work, so when the backlog itself runs low it says so (`write_more`). The limits are constants of this
code: no entry can raise them. It never runs, approves, publishes or merges anything.
"""

import argparse
import datetime
import json
import re
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from . import board, ledger, loop
from .pr_quality import _SENSITIVE

import coordinator  # noqa: E402  (board adds its directory to the path)
import prepare  # noqa: E402

BACKLOG = "orchestrator/backlog.json"
BATCH = 4  # tasks waiting for a run or for a merge at any time
# A task takes about 17 billed minutes of GitHub: seven jobs of the executor, five of its PR and four of main.
MONTH, WINDOW = 50, datetime.timedelta(days=30)  # tasks queued by anyone, measurements included
REQUIRED = {"phase", "covers", "brief"}
OPTIONAL = {"after", "cli", "never_echo", "max_turns"}
WAITING = ("PENDIENTE", "SIN_RESPUESTA")
UNMERGED = ("VERIFICADA_SIN_PR", "EN_REVISION", "LISTA", "DESCONOCIDO")
COUNT = "import sys, unittest; print(unittest.defaultTestLoader.discover(sys.argv[1]).countTestCases())"


def first(task_id):
    """The task a repair or a recount comes from."""
    return loop.round_of(task_id.removesuffix(loop.RECOUNTED))[0]


def check(backlog):
    """The entries of a backlog, or ValueError."""
    if type(backlog) is not dict or set(backlog) != {"version", "tasks"} or backlog["version"] != 1 \
            or type(backlog["tasks"]) is not list:
        raise ValueError("backlog_schema")
    seen = set()
    for entry in backlog["tasks"]:
        if type(entry) is not dict or not REQUIRED <= set(entry) <= REQUIRED | OPTIONAL \
                or type(entry["brief"]) is not dict:
            raise ValueError("backlog_entry")
        brief, name = entry["brief"], entry["brief"].get("task_id")
        if type(name) is not str or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,36}", name) or name in seen \
                or name.startswith("m-") or first(name) != name:
            raise ValueError("backlog_task_id")  # room is left for the suffix of a repair
        if not re.fullmatch(r"P[0-6]", str(entry["phase"])) or type(entry["covers"]) is not str \
                or not entry["covers"].strip():
            raise ValueError(f"backlog_mandate: {name}")
        after = entry.get("after", [])
        if type(after) is not list or not set(after) <= seen:  # only earlier entries: no cycle is possible
            raise ValueError(f"backlog_after: {name}")
        outputs = brief.get("output_files")
        if type(outputs) is not list or not all(type(path) is str for path in outputs):
            raise ValueError(f"backlog_outputs: {name}")
        if any(_SENSITIVE.search(path) for path in outputs):
            raise ValueError(f"backlog_sensitive_file: {name}")  # those are the owner's, one by one
        if "baseline_tests" in brief:
            raise ValueError(f"backlog_count: {name}")  # counted on the commit it will start from
        seen.add(name)
    return backlog["tasks"]


def decide(data, entries, touched):
    """What to queue now. Pure: the input of `board.build`, the backlog and the files of the open PRs."""
    view = board.build(data)
    rows, alerts = view["tasks"], {alert["id"].split(":")[0] for alert in view["alerts"]}
    used = {first(name) for name in set(data["tasks"]) | {r["task_id"] for r in rows + data["records"]}}
    merged = {first(row["task_id"]) for row in rows if row["state"] == "FUSIONADA"}
    left = [entry for entry in entries if entry["brief"]["task_id"] not in used]
    unmerged = [row["task_id"] for row in rows if row["state"] in UNMERGED]
    recent = sum(data["now"] - task["queued_at"] < WINDOW for task in data["tasks"].values())
    room = min(BATCH - len(unmerged), MONTH - recent)
    result = {"queue": [], "skipped": [], "left": len(left), "write_more": len(left) < BATCH, "reason": None}
    stops = (("queue_has_work", any(row["state"] in WAITING for row in rows)),
             ("quota", "quota" in alerts), ("executor_paused", "executor_paused" in alerts),
             ("failure_untreated", bool(loop.decide(data))),
             ("github_unreadable", data["pulls"] is None or touched is None),
             (f"main_ci_{view['main_ci']}", view["main_ci"] != "green"),
             ("merges_pending", len(unmerged) >= BATCH), ("monthly_limit", recent >= MONTH),
             ("backlog_empty", not left))
    result["reason"] = next((reason for reason, true in stops if true), None)
    if result["reason"]:
        return result
    taken = set(touched)
    for entry in left:
        name, outputs = entry["brief"]["task_id"], set(entry["brief"]["output_files"])
        missing = sorted(set(entry.get("after", [])) - merged)
        if missing:
            result["skipped"].append({"task_id": name, "reason": "waits_for: " + ", ".join(missing)})
        elif outputs & taken:
            result["skipped"].append({"task_id": name, "reason": "another_change_has_its_files"})
        else:
            taken |= outputs
            result["queue"].append(entry)
    result["room"] = room
    return result


def count(clone, commit):
    """The tests the executor will count on that commit. Only merged code runs, without our environment."""
    with tempfile.TemporaryDirectory() as parent:
        tree = Path(parent).resolve() / "base"
        coordinator.git(clone, "worktree", "add", "--quiet", "--detach", str(tree), commit)
        try:
            reply = subprocess.run([sys.executable, "-B", "-c", COUNT, "tests/orchestrator"], cwd=tree,
                                   capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": parent})
        finally:
            coordinator.git(clone, "worktree", "remove", "--force", str(tree))
    if reply.returncode or not reply.stdout.strip().isdigit():
        raise ValueError("tests_not_counted")
    return int(reply.stdout)


def prepared(entry, data, clone, tests):
    """The bytes of the task, accepted by the same rules the executor will apply."""
    now, name = data["now"], entry["brief"]["task_id"]
    request = prepare.expand({**entry["brief"], "baseline_tests": tests}, clone, now=now, records=data["records"])
    request["acceptance"].update({key: entry[key] for key in ("cli", "never_echo") if key in entry})
    if "max_turns" in entry:
        request["spec"]["max_turns"] = entry["max_turns"]
    plan, raw = prepare.prepare(request, clone, now=now, records=data["records"])
    if raw is None or plan["status"] != "awaiting_human_approval":
        raise ValueError("not_prepared: " + "; ".join(plan["blockers"])[:200])
    if plan["advice"]:  # nobody is there to read it
        raise ValueError("needs_rewriting: " + "; ".join(plan["advice"])[:200])
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, f"{name}.json").write_bytes(raw)
        problem = board.problem(name, sha256(raw).hexdigest(), directory, clone, now, data["records"])
    if problem:
        raise ValueError(f"queue_would_skip_it: {problem}")
    return raw


def fill(data, entries, touched, clone, apply=False):
    """Decide, prepare and, only with ``apply``, queue every chosen task in one commit."""
    result, files = decide(data, entries, touched), {}
    room = result.pop("room", 0)
    chosen, result["queue"] = result["queue"], []
    tests = count(clone, data["main"]) if chosen else None
    for entry in chosen:
        name = entry["brief"]["task_id"]
        if len(files) == room:
            break
        try:
            files[f"tasks/{name}.json"] = prepared(entry, data, clone, tests)
        except (ValueError, KeyError, TypeError) as error:
            reason = str(error) if isinstance(error, ValueError) else type(error).__name__
            result["skipped"].append({"task_id": name, "reason": reason})
        else:
            result["queue"].append({"task_id": name, "phase": entry["phase"], "covers": entry["covers"]})
    if not files and not result["reason"]:
        result["reason"] = "nothing_ready"
    result["applied"] = loop.commit(clone, files, "Refill with " + ", ".join(
        task["task_id"] for task in result["queue"])) if apply and files else None
    return result


def gather(clone=board.ROOT, read=board.gh, now=None, records=None):
    """(data of the board, merged backlog, files of the open PRs or None when GitHub does not answer)."""
    data = board.gather(clone, read, now, records=records)
    entries = check(json.loads(coordinator.git(clone, "show", f"{data['main']}:{BACKLOG}")))
    touched = set()
    try:
        for pull in data["pulls"] or ():
            if pull["state"] == "open":
                for file in board.pages(read, f"repos/{ledger.REPOSITORY}/pulls/{pull['number']}/files"):
                    touched |= {file["filename"], file.get("previous_filename") or file["filename"]}
    except (ValueError, KeyError, TypeError):
        touched = None
    return data, entries, touched


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.refill", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = fill(*gather(), board.ROOT, args.apply)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"refill refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
