"""One read-only view of the queue: what waits, what failed, what is ready and who acts next.

    python3 -m orchestrator.board [--json] [--no-fetch]

`gather` reads the queue branch, the ledger and GitHub; `build` is pure: the same input always gives
the same board. Nothing is queued, recorded, published or merged. What GitHub does not answer is
shown as unknown, never as fine. Runs of the private executor cannot be seen from here: only the
absence of a receipt after its schedule can.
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

from . import capabilities, failures, ledger

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github/pilot"))
import dispatch  # noqa: E402
import executor  # noqa: E402

UTC, HOUR = datetime.timezone.utc, datetime.timedelta(hours=1)
SLOT_MINUTES = (7, 27, 47)  # every hour: the cron of executor/execute.yml, in UTC; a test compares them
LATE = 3 * HOUR  # GitHub delivered real scheduled runs 1 h 22 min and 2 h 27 min late; that is not a failure
SILENT_SLOTS = 4  # one hour without a start, once each is past LATE
EXPIRES_SOON, READY_TOO_LONG, STALE_DAYS = 48 * HOUR, 24 * HOUR, 30
CODEX_ID = 199175422
CODEX_STATE = re.compile(r"<!-- codex-review-state:v1 (\{.*?\}) -->", re.S)
DIFF_READ = re.compile(r"<!-- dvs-diff-read:([0-9a-f]{40}) -->")  # declared by Claude, not independent
WATCHER = "health"  # the job of .github/workflows/watch.yml; a test compares them
GREEN = ("success", "skipped", "neutral")
SEVERITIES = ("critical", "high", "medium", "low")
NEXT = {  # state: (what follows, who does it)
    "PENDIENTE": ("wait for its turn", "executor"),
    "BLOQUEADA": ("prepare it again under a new task_id", "claude"),
    "CADUCADA": ("prepare it again or drop it", "claude"),
    "SIN_RESPUESTA": ("look at the scheduled runs of dvs-executor", "carlos"),
    "FALLIDA": ("diagnose the receipt", "claude"),  # replaced by what its cause allows
    "VERIFICADA_SIN_PR": ("publish the verified files", "claude"),
    "EN_REVISION": ("finish CI and the review of the head commit", "claude"),
    # Standing permission of the owner (2026-12-24); sensitive changes are still asked one by one.
    "LISTA": ("merge within the owner's conditions; ask first if the change is sensitive", "claude"),
    "FUSIONADA": (None, None),
    "DESCARTADA": (None, None),
    "MEDIDA": (None, None),  # a run that only measures: never a PR nor a repair; see orchestrator.repeats
    "DESCONOCIDO": ("read GitHub or the receipt by hand", "claude"),
}
AFTER_FAILURE = {
    failures.REPAIR: ("prepare a bounded repair", "claude"),
    failures.RECOUNT: ("prepare it again with the right count", "claude"),
    failures.STOP: ("do not retry: solve the cause first", "claude"),
    failures.STOP_QUEUE: ("stop the queue and check the quota", "carlos"),
}


def moment(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- pure part --------------------------------------------------------------

def slots(after):
    """The scheduled starts later than ``after``, in order and without end."""
    hour = after.replace(minute=0, second=0, microsecond=0)
    while True:
        for minute in SLOT_MINUTES:
            slot = hour.replace(minute=minute)
            if slot > after:
                yield slot
        hour += HOUR


def ci(checks):
    """'green', 'red', 'running', or 'unknown' when nothing was read, nothing ran or a run was cancelled."""
    if not checks:
        return "unknown"
    if any(c["status"] == "completed" and c["conclusion"] not in GREEN + ("cancelled",) for c in checks):
        return "red"
    if any(c["conclusion"] == "cancelled" for c in checks):
        return "unknown"  # another push replaced it: it says nothing about the code
    if any(c["status"] != "completed" for c in checks):
        return "running"
    return "green" if any(c["conclusion"] == "success" for c in checks) else "unknown"  # all skipped: nothing ran


def review(comments, head):
    """(who reviewed exactly this commit, when), or (None, None). Open findings of Codex outweigh any other reading."""
    answers, findings = [], False
    for comment in comments or ():
        user, body = comment["user"]["id"], comment["body"] or ""
        if user == dispatch.core.OWNER_ID and head in DIFF_READ.findall(body):
            answers.append(("claude", moment(comment["created_at"])))
        found = CODEX_STATE.search(body) if user == CODEX_ID else None
        if found:
            try:
                state = json.loads(found.group(1))["code_review"]
            except (ValueError, KeyError):
                continue
            if state.get("commit_sha") != head or state.get("status") != "completed":
                continue
            findings = state.get("has_unresolved_findings") is True  # its latest answer on this commit
            if state.get("has_unresolved_findings") is False:
                answers.append(("codex", moment(comment.get("updated_at") or comment["created_at"])))
    return answers[0] if answers and not findings else (None, None)


def pull_of(pulls, task_id):
    """The PR of orch/ID: a merged one wins over an open one, and that over a closed one."""
    mine = [p for p in pulls if p["head"]["ref"] == f"orch/{task_id}"
            and (p["head"]["repo"] or {}).get("full_name") == ledger.REPOSITORY]
    return max(mine, key=lambda p: (bool(p["merged_at"]), p["state"] == "open", p["number"]), default=None)


def delivered(row, data):
    """State of a verified task from its PR."""
    if data["pulls"] is None:
        return "DESCONOCIDO", "github_unreadable"
    pull = pull_of(data["pulls"], row["task_id"])
    if pull is None:
        return "VERIFICADA_SIN_PR", None
    head = pull["head"]["sha"]
    row.update(pr=pull["html_url"], head=head)
    if pull["merged_at"]:
        return "FUSIONADA", None
    if pull["state"] != "open":
        return "DESCARTADA", None
    checks = data["checks"].get(head)
    row["ci"] = ci(checks)
    row["reviewed_by"], when = review(data["comments"].get(pull["number"]), head)
    if row["ci"] == "green" and row["reviewed_by"]:
        row["ready_since"] = stamp(max([when] + [moment(c["completed_at"]) for c in checks if c["completed_at"]]))
        return "LISTA", None
    return "EN_REVISION", None


def build(data):
    """The board of one snapshot; see `gather` for its fields."""
    now, tasks, results = data["now"], data["tasks"], data["results"]
    recorded = {(r["task_id"], r["run_id"]) for r in data["records"]}
    rows, alerts, valid, failed_at, quota = [], [], [], [], []

    def alert(name, severity, owner, action, subject=None, since=None):
        alerts.append({"id": f"{name}:{subject}" if subject else name, "severity": severity, "owner": owner,
                       "action": action, "since": stamp(since) if since else None})

    for task_id in sorted(set(tasks) | set(results), key=lambda t: (dispatch.measured(t), t)):  # as the executor
        task, row = tasks.get(task_id), {"task_id": task_id, "reason": None, "flags": []}
        receipt = results.get(task_id)
        if receipt is None:
            row.update(queued_at=stamp(task["queued_at"]), expires_at=task["expires_at"])
            problem = task["problem"]
            row["state"] = "PENDIENTE" if problem is None else "CADUCADA" if problem == "expired" else "BLOQUEADA"
            row["reason"] = problem
            if problem is None:
                valid.append(row)
        else:
            try:
                record = ledger.parse(receipt["text"])
                if record["task_id"] != task_id or (task and record["digest"] != task["digest"]):
                    raise ValueError("receipt_of_another_task")
            except (ValueError, KeyError, TypeError) as error:
                known = str(error) == "receipt_of_another_task"
                row.update(state="DESCONOCIDO", reason=str(error) if known else "receipt_unreadable")
            else:
                row["run_id"] = record["run_id"]
                measured = dispatch.measured(task_id)
                if (task_id, record["run_id"]) not in recorded and not measured:
                    row["flags"].append("SIN_ANOTAR")
                graded = record["verification"]["status"] == dispatch.DRILL_KEY  # each exercise has its own result
                found = (None if record["state"] == "verified" or (measured and graded)
                         else failures.classify(receipt["text"], task and task["manifest"]))
                if measured and (found is None or found["cause"] in failures.ANSWERED):
                    row.update(state="MEDIDA", reason=found and found["cause"])
                elif found is None:
                    row["state"], row["reason"] = delivered(row, data)
                else:  # the receipt is written at the end: without a verdict the run is over too
                    row.update(state="FALLIDA", reason=found["cause"], diagnosis=found,
                               decision=data["decisions"].get(task_id))
                    if found["cause"] == "quota" and not (row["decision"] or {}).get("cleared"):
                        quota.append(task_id)
                    failed_at.append((task_id, receipt["stored_at"]))
        rows.append(row)

    def paused(when):
        return executor.paused(name for name, f in failed_at if f.date() == when.date() and f <= when)

    if valid and quota:
        pass  # the executor takes nothing until it is cleared: its silence is expected, and the alert below says why
    elif valid:
        reference = max([r["stored_at"] for r in results.values()]
                        + [moment(d["cleared_at"]) for d in data["decisions"].values() if d.get("cleared_at")]
                        + [min(tasks[r["task_id"]]["queued_at"] for r in valid)])
        missed, turns = [], []
        for slot in slots(reference):
            if paused(slot):
                continue
            (missed if slot + LATE <= now else turns).append(slot)
            if len(turns) == len(valid):
                break
        for position, (row, turn) in enumerate(zip(valid, turns), 1):
            row.update(position=position, expected_at=stamp(turn))
            # Its own turn passed, and one more start after it.
            if len(missed) >= position + SILENT_SLOTS - 1:
                row["state"] = "SIN_RESPUESTA"
            expires = moment(row["expires_at"])
            if expires - now < EXPIRES_SOON or expires <= turn:
                alert("expires_soon", "medium", "claude", "prepare it again if it will not run in time",
                      row["task_id"])
        if len(missed) >= SILENT_SLOTS:
            alert("schedule_silent", "high", "carlos", "look at the scheduled runs of dvs-executor",
                  since=missed[0])
    else:
        alert("queue_empty", "medium", "claude", "prepare the next tasks of the plan")
    if paused(now):
        alert("executor_paused", "high", "claude", "diagnose today's failures; the queue resumes tomorrow (UTC)",
              since=min(f for _, f in failed_at if f.date() == now.date() and paused(f)))
    for task_id in quota:
        alert("quota", "critical", "carlos", "stop the queue: a run had extra usage or an unconfirmed quota", task_id)
    # The watcher runs on main too, and its red says that DVS stopped, not that the code is broken.
    main_ci = ci([c for c in data["main_checks"] or () if c.get("name") != WATCHER])
    if main_ci == "red":
        alert("main_ci_red", "critical", "claude", "repair main before anything else")
    for row in rows:
        row["next_action"], row["owner"] = (AFTER_FAILURE[row["diagnosis"]["action"]] if row["state"] == "FALLIDA"
                                            else NEXT[row["state"]])
        following = (row.get("decision") or {}).get("next_task")
        if following:
            row["next_action"], row["owner"] = f"continues in {following}", None
        if row["next_action"] is None and "SIN_ANOTAR" in row["flags"]:
            row["next_action"], row["owner"] = "record the receipt in the ledger", "claude"
        since = row.get("ready_since")
        if since and now - moment(since) > READY_TOO_LONG:
            alert("ready_waiting", "medium", "claude", NEXT["LISTA"][0], row["task_id"], moment(since))
    if data["stale_capabilities"]:
        alert("stale_capabilities", "low", "claude",
              "check again: " + ", ".join(data["stale_capabilities"]))
    alerts.sort(key=lambda a: (SEVERITIES.index(a["severity"]), a["id"]))
    counts = {state: sum(r["state"] == state for r in rows) for state in NEXT}
    return {"generated_at": stamp(now), "main": data["main"], "main_ci": main_ci,
            "control_sha": data["control_sha"], "counts": {k: v for k, v in counts.items() if v},
            "tasks": rows, "alerts": alerts, "unknown": data["unknown"],
            "needs_owner": sorted({a["action"] for a in alerts if a["owner"] == "carlos"}
                                  | {r["next_action"] for r in rows if r["owner"] == "carlos"})}


def table(board):
    """The same board for a person."""
    lines = [f"{board['generated_at']}  main {board['main'][:7]}  CI {board['main_ci']}", ""]
    cells = [("ESTADO", "ENCARGO", "DETALLE", "SIGUIENTE", "QUIEN")]
    for row in board["tasks"]:
        detail = [row["reason"], row.get("pr"), f"CI {row['ci']}" if "ci" in row else None,
                  f"turno {row['position']}: {row['expected_at'][5:16]}" if "position" in row else None]
        cells.append((row["state"], row["task_id"], ", ".join([d for d in detail if d] + row["flags"]) or "-",
                      row["next_action"] or "-", row["owner"] or "-"))
    widths = [max(len(c[i]) for c in cells) for i in range(5)]
    lines += ["  ".join(v.ljust(w) for v, w in zip(c, widths)).rstrip() for c in cells]
    lines += ["", "AVISOS" if board["alerts"] else "Sin avisos"]
    lines += [f"  [{a['severity']}] {a['id']} ({a['owner']}): {a['action']}" for a in board["alerts"]]
    lines += [f"  desconocido: {name}" for name in board["unknown"]]
    return "\n".join(lines)


# --- reading ----------------------------------------------------------------

def git(clone, *arguments):
    reply = subprocess.run(["git", "-C", str(clone), *arguments], capture_output=True)
    if reply.returncode:
        raise ValueError(f"git_failed: {arguments[0]}")
    return reply.stdout


def gh(path):
    """One read-only GET on the GitHub API."""
    try:
        reply = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    except OSError:
        raise ValueError("github_unreadable") from None
    if reply.returncode:
        raise ValueError("github_unreadable")
    return reply.stdout


def pages(read, path, key=None):
    """Every item of a list endpoint."""
    found, page = [], 1
    while True:
        batch = json.loads(read(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}"))
        batch = batch[key] if key else batch
        found += batch
        if len(batch) < 100:
            return found
        page += 1


def added(clone, ref):
    """When each file entered the queue branch."""
    times, when = {}, None
    for line in git(clone, "log", "--diff-filter=A", "--no-renames", "--format=@%cI", "--name-only",
                    ref).decode().splitlines():
        if line.startswith("@"):
            when = moment(line[1:])
        elif line:
            times.setdefault(line, when)
    return times


def shown(name):
    """A name of the queue as it may be written in a report: agents write the queue, and it is not a message."""
    return name if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name) else "(nombre no válido)"


def problem(task_id, digest, directory, clone, now, records, failed=()):
    """Why the executor would skip this entry, by its own rules; None when it would take it."""
    try:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", task_id):
            return "file"
        executor.check_again(task_id, failed)
        _, spec, manifest = executor.check_task(task_id, digest, str(directory), str(ROOT), now, records)
        executor.check_automatic(spec)
        executor.check_sources(manifest, str(clone))
    except Exception as error:  # data written by agents, as in executor.from_queue
        return str(error) if isinstance(error, dispatch.Refused) else type(error).__name__
    return None


def gather(clone=ROOT, read=gh, now=None, fetch=True, records=None):
    """Everything `build` needs. A fetch updates the remote-tracking refs of the clone, nothing else."""
    now = now or datetime.datetime.now(UTC)
    records = ledger.load() if records is None else records
    main, queue = "refs/remotes/origin/main", f"refs/remotes/origin/{executor.QUEUE}"
    if fetch:
        # Bases and queue dates need the history, which cloud clones cut.
        shallow = git(clone, "rev-parse", "--is-shallow-repository").strip() == b"true"
        git(clone, "fetch", "--quiet", "--no-tags", *(["--unshallow"] if shallow else []), "origin",
            f"+refs/heads/main:{main}", f"+refs/heads/{executor.QUEUE}:{queue}")
    head, times = git(clone, "rev-parse", main).decode().strip(), added(clone, queue)
    tasks, results, decisions, unknown = {}, {}, {}, []
    with tempfile.TemporaryDirectory() as directory:
        names = git(clone, "ls-tree", "-r", "-z", "--name-only", queue).decode().split("\0")
        for name in names:
            folder, _, base = name.partition("/")
            if folder == "results" and base.endswith(".txt"):
                results[base[:-4]] = {"text": git(clone, "show", f"{queue}:{name}").decode("utf-8", "replace"),
                                      "stored_at": times[name]}
            elif folder == "decisions" and base.endswith(".json"):  # written by orchestrator.loop
                try:
                    decisions[base[:-5]] = dict(json.loads(git(clone, "show", f"{queue}:{name}")))
                except (ValueError, TypeError):
                    unknown.append(f"decision on {shown(base[:-5])}")
        for name in names:
            folder, _, base = name.partition("/")
            if folder != "tasks" or not base.endswith(".json") or "/" in base:
                continue
            raw, task_id = git(clone, "show", f"{queue}:{name}"), base[:-5]
            Path(directory, base).write_bytes(raw)
            digest = sha256(raw).hexdigest()
            try:
                manifest = json.loads(raw)
                expires = stamp(dispatch.expiry(manifest))
            except (ValueError, KeyError, TypeError):
                manifest = expires = None
            tasks[task_id] = {"digest": digest, "manifest": manifest, "queued_at": times[name], "expires_at": expires,
                              "problem": None if task_id in results
                              else problem(task_id, digest, directory, clone, now, records, results)}

    def ask(name, *arguments):
        try:
            return pages(read, *arguments)
        except (ValueError, KeyError, TypeError):
            unknown.append(name)
            return None

    repo, checks, comments = f"repos/{ledger.REPOSITORY}", {}, {}
    pulls = ask("pull requests", f"{repo}/pulls?state=all")
    for task_id in results:
        pull = pull_of(pulls or [], task_id)
        if pull and pull["state"] == "open":
            sha, number = pull["head"]["sha"], pull["number"]
            checks[sha] = ask(f"CI of PR {number}", f"{repo}/commits/{sha}/check-runs", "check_runs")
            comments[number] = ask(f"comments of PR {number}", f"{repo}/issues/{number}/comments")
    main_checks = ask("CI of main", f"{repo}/commits/{head}/check-runs", "check_runs")
    latest = max(results.values(), key=lambda r: r["stored_at"], default={"text": ""})
    control = re.search(r'"control_sha": "([0-9a-f]{40})"', latest["text"])
    return {"now": now, "main": head, "tasks": tasks, "results": results, "decisions": decisions,
            "records": records, "pulls": pulls,
            "checks": checks, "comments": comments, "main_checks": main_checks, "unknown": unknown,
            "control_sha": control.group(1) if control else None,
            "stale_capabilities": capabilities.stale(capabilities.load(), now.date(), STALE_DAYS)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.board", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-fetch", action="store_true", help="use the local copy of main and the queue")
    args = parser.parse_args(argv)
    try:
        board = build(gather(fetch=not args.no_fetch))
    except (OSError, ValueError) as error:
        print(f"board refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(board, indent=2) if args.json else table(board))
    return 0


if __name__ == "__main__":
    sys.exit(main())
