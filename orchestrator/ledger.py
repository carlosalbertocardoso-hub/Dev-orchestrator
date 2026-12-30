"""Reconcile dispatch runs from their logs and report consumption. No LLM, no network.

    gh run view RUN_ID --log | python3 -m orchestrator.ledger ingest -
    python3 -m orchestrator.ledger link TASK_ID RUN_ID https://github.com/OWNER/REPO/pull/N
    python3 -m orchestrator.ledger report

Only whitelisted fields are kept: no prompts, code or secrets. Unknown stays null.
"""

import argparse
import json
import re
import sys
from pathlib import Path

LEDGER = Path(__file__).with_name("ledger.json")
TASKS = Path(__file__).resolve().parents[1] / ".github/pilot/tasks"
REPOSITORY = "carlosalbertocardoso-hub/Dev-orchestrator"
# A real log line starts with a timestamp; the echoed script source does not match.
LINE = re.compile(r"^(?:[^\t]*\t[^\t]*\t)?\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z (PILOT_EVENT|PILOT_EVIDENCE|PILOT_VERIFICATION) (\{.*\})\s*$")
TOKENS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
SUMMED = TOKENS + ("duration_ms", "num_turns", "cost_usd_estimate")


def parse(text):
    """One record from the log of one run."""
    found = {}
    for line in text.splitlines():
        match = LINE.match(line)
        if match:
            label, data = match.group(1), json.loads(match.group(2))
            if found.setdefault(label, data) != data:
                raise ValueError(f"conflicting {label}")
    event = found.get("PILOT_EVENT")
    if not event:
        raise ValueError("no accepted dispatch in this log")
    evidence, check = found.get("PILOT_EVIDENCE", {}), found.get("PILOT_VERIFICATION", {})
    task, run = event["pilot_id"], int(event["run_id"])
    for other in (evidence, check):
        if other and (other.get("digest") != event["digest"] or int(other["run_id"]) != run):
            raise ValueError("records of different runs")
    state = ("verified" if check.get("status") == "passed" else
             "failed" if check or evidence.get("result") == "failed" else "accepted")
    existing, total = check.get("existing_tests") or {}, check.get("all_tests") or {}
    return {
        "task_id": task, "run_id": run, "repository": event.get("repository"), "base_sha": event["base_sha"],
        "digest": event["digest"], "state": state, "pr": None,
        # The private executor starts by hand: no comment, and its runs live in its own repository.
        "comment_id": None if event.get("executor") else int(event["comment_id"]),
        **({"executor": event["executor"]} if event.get("executor") else {}),
        # Older receipts carry none of this: their records stay as they were.
        **({k: event.get(k) for k in ("route_id", "route_reason", "fallback_from", "catalog_version", "control_sha")}
           if event.get("route_id") else {}),
        "model_requested": event.get("model_requested"), "models_served": evidence.get("models_served"),
        "effort_requested": event.get("effort_requested"), "effort_effective": evidence.get("effort_effective"),
        "usage": {**{k: evidence.get(k) for k in SUMMED},
                  "using_overage": evidence.get("using_overage"), "cost_usd_charged": None,
                  "quota_status": evidence.get("quota_status")},
        "verification": {"status": check.get("status"),
                         "baseline_tests": existing.get("tests", existing.get("ran")),
                         "total_tests": total.get("tests"),
                         "files": [f["path"] for f in check.get("files", [])] or None},
    }


def repository_of(record, tasks=TASKS):
    """From the manifest with exactly the approved digest; otherwise unknown."""
    from hashlib import sha256
    path = Path(tasks) / f"{record['task_id']}.json"
    if path.is_file() and sha256(path.read_bytes()).hexdigest() == record["digest"]:
        return json.loads(path.read_bytes())["spec"]["repository"]
    return None


def merge(records, new):
    """Idempotent by (task_id, run_id): fills unknowns, never rewrites a known value."""
    def combine(old, add):
        if old is None:
            return add
        if isinstance(old, dict) and isinstance(add, dict):
            return {k: combine(old.get(k), add.get(k)) for k in {**old, **add}}
        if add is None or add == old:
            return old
        raise ValueError("conflicts with the recorded run")

    key = (new["task_id"], new["run_id"])
    for index, record in enumerate(records):
        if (record["task_id"], record["run_id"]) == key:
            # A later log may complete an accepted run.
            if record["state"] == "accepted":
                record = {**record, "state": new["state"]}
            elif new["state"] == "accepted":
                new = {**new, "state": record["state"]}
            return records[:index] + [combine(record, new)] + records[index + 1:]
    return records + [new]


def load(path=LEDGER):
    return json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else []


def next_action(record):
    if record["state"] == "accepted":
        return "read the finished run log and ingest it again; never dispatch again"
    if record["state"] == "failed":
        return "inspect the run; a new attempt needs a new task_id and approval"
    if not record["pr"]:
        return "coordinator publishes the draft PR from PILOT_PATCH and links it"
    return "check Codex review on the head SHA; merge is human"


def report(records):
    tasks = [{**r, "next_action": next_action(r),
              "links": {"run": f"https://github.com/{r.get('executor') or REPOSITORY}/actions/runs/{r['run_id']}",
                        "comment": f"https://github.com/{REPOSITORY}/issues/19#issuecomment-{r['comment_id']}"
                        if r["comment_id"] else None,
                        "pr": r["pr"]}} for r in records]
    totals = {}
    for key in SUMMED:
        known = [r["usage"][key] for r in records if r["usage"][key] is not None]
        totals[key] = round(sum(known), 6) if known else None
        if len(known) != len(records):
            totals[key + "_unknown_runs"] = len(records) - len(known)
    totals.update(runs=len(records), cost_usd_charged=None,
                  runs_with_overage=sum(r["usage"]["using_overage"] is True for r in records),
                  runs_with_overage_unknown=sum(r["usage"]["using_overage"] is None for r in records))
    return {"tasks": tasks, "totals": totals}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ledger", description=__doc__)
    parser.add_argument("--ledger", default=LEDGER)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ingest").add_argument("logs", nargs="+", help="one log per run; - for stdin")
    link = commands.add_parser("link")
    link.add_argument("task_id")
    link.add_argument("run_id", type=int)
    link.add_argument("pr")
    commands.add_parser("report")
    args = parser.parse_args(argv)
    try:
        records = load(args.ledger)
        if args.command == "report":
            print(json.dumps(report(records), indent=2))
            return 0
        if args.command == "ingest":
            for name in args.logs:
                record = parse(sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8"))
                record["repository"] = repository_of(record) or record["repository"]
                records = merge(records, record)
        else:
            record = next((r for r in records if (r["task_id"], r["run_id"]) == (args.task_id, args.run_id)), None)
            if record is None or record["state"] != "verified":
                raise ValueError("only a recorded, verified run can be published")
            if not re.fullmatch(rf"https://github\.com/{re.escape(record['repository'] or '')}/pull/\d+", args.pr):
                raise ValueError("the PR is not in the task's repository")
            records = merge(records, {**record, "pr": args.pr})
        Path(args.ledger).write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError) as error:
        print(f"ledger refused: {error}", file=sys.stderr)
        return 1
    print(f"{len(records)} runs recorded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
