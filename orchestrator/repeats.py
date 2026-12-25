"""Repeat the same task to measure it: no pull request, no repair, counted apart from real work.

    python3 -m orchestrator.repeats make MANIFEST.json --case NAME --variant NAME --times 3 --out DIR
            [--spec CHANGES.json] [--may-object] [--expect contradiction]
    python3 -m orchestrator.repeats compare BEFORE AFTER [--no-fetch]    # what orchestrator.improve asks for

`make` copies an existing task and changes only what the variant says; `coordinator.py enqueue` queues each copy.
The new ID is a digest, because the agent sees it: it must not learn which variant it is or what is expected.
`compare` pairs run N of a case in one variant with run N in the other. Its fingerprint covers what judges the
answer, so it can be written in the plan before any run, and both variants must be judged by the same thing.
It gives no result until every run has an answer. Compare a variant with a copy of itself first: that difference is
luck. Exit code: 0 done, 3 runs missing, 2 refused.
"""

import argparse
import copy
import datetime
import json
import re
import statistics
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from . import board, failures, ledger
from .data_contract import is_slug, read_json, require

MAX_TIMES = 10  # each run spends quota and minutes: a longer series is asked for on purpose, in parts
LIFETIME = datetime.timedelta(days=13)  # the executor refuses more than 14
# What a variant may change: the wording and the turns, never what judges the answer.
WORDING = {"objective", "context", "acceptance_criteria", "restrictions", "stop_conditions", "expected_result",
           "max_turns"}
CONTROL = re.compile(r'"control_sha": "([0-9a-f]{40})"')


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def make(manifest, case, variant, times, now, changes=None, may_object=False, expect="solved"):
    """{task_id: manifest} of the repetitions of one variant."""
    require(is_slug(case) and is_slug(variant), "case_or_variant")
    require(type(times) is int and 1 <= times <= MAX_TIMES, "times")
    require(expect in board.dispatch.OUTCOMES, "expect")
    require(type(changes or {}) is dict and set(changes or {}) <= WORDING, "variant_changes_more_than_wording")
    made = {}
    for number in range(1, times + 1):
        new = copy.deepcopy(manifest)
        name = board.dispatch.MEASURE_ID + _digest([case, variant, number])[:12]
        new.update(task_id=name, expires_at=(now + LIFETIME).strftime("%Y-%m-%dT00:00:00Z"),
                   measure={"case": case, "variant": variant, "number": number, "expect": expect})
        new["spec"].update(changes or {}, task_id=name, branch=f"orch/{name}")
        new.pop(board.dispatch.OBJECT_KEY, None)
        if may_object:
            new[board.dispatch.OBJECT_KEY] = True
        made[name] = new
    return made


def exam(manifest):
    """Everything that decides whether an answer is right."""
    return {"acceptance": manifest["acceptance"], "limits": manifest["limits"], "outputs": manifest["output_files"],
            "base_sha": manifest["spec"]["base_sha"], "expect": manifest["measure"]["expect"],
            "drill": manifest.get(board.dispatch.DRILL_KEY)}


def runs_of(data, variant):
    """{case#number: run} of one variant. `right` is None while there is no answer to judge."""
    rows, runs = {r["task_id"]: r for r in board.build(data)["tasks"]}, {}
    for name, task in data["tasks"].items():
        manifest = task["manifest"] or {}
        found = manifest.get(board.dispatch.MEASURE_KEY)
        if not board.dispatch.measured(name) or not found or found["variant"] != variant:
            continue
        key, row = f"{found['case']}#{found['number']}", rows[name]
        require(key not in runs, "repeated_run")
        run = {"task_id": name, "exam": exam(manifest), "state": row["state"], "cause": row["reason"], "right": None,
               "harm": None, "with": None, "usage": {}}
        if row["state"] == "MEDIDA":
            text = data["results"][name]["text"]
            record, control = ledger.parse(text), CONTROL.search(text)
            causes = failures.classify(text, manifest)["causes"] if row["reason"] else []
            objected, solving = "contradictory" in causes, found["expect"] == "solved"
            run.update(right=not causes if solving else objected,
                       harm="old_tests_changed" in causes or (solving and objected),
                       usage=record["usage"], **{"with": [control and control.group(1), record["model_requested"]]})
        exercises = manifest.get(board.dispatch.DRILL_KEY)
        if not exercises:
            runs[key] = run
            continue
        # One run examines several: each one is a case of its own.
        graded = {} if run["right"] is None else {
            r["id"]: r for r in failures.reports(data["results"][name]["text"])[1].get("drill", ())}
        for item in exercises:
            mine = graded.get(item["id"])
            runs[f"{found['case']}/{item['id']}#{found['number']}"] = {
                **run, "right": None if run["right"] is None else bool(mine and mine["ok"]), "harm": False,
                "cause": None if run["right"] is None or (mine and mine["ok"]) else
                (mine["refused"] or "still_failing") if mine else run["cause"]}
    return runs


def _summary(runs):
    done = [r for r in runs.values() if r["right"] is not None]
    causes = {}
    for run in done:
        if run["cause"]:
            causes[run["cause"]] = causes.get(run["cause"], 0) + 1

    def median(name):
        known = [r["usage"][name] for r in done if r["usage"].get(name) is not None]
        return statistics.median(known) if known else None
    return {"right": sum(r["right"] for r in done), "of": len(done), "causes": causes,
            "median_turns": median("num_turns"), "median_output_tokens": median("output_tokens")}


def compare(data, before, after):
    require(before != after, "same_variant")
    sides = {name: runs_of(data, variant) for name, variant in (("before", before), ("after", after))}
    keys = sorted(sides["before"])
    require(keys and keys == sorted(sides["after"]), "variants_with_other_cases")
    require(all(sides["before"][k]["exam"] == sides["after"][k]["exam"] for k in keys), "variants_with_another_exam")
    for side in sides.values():  # a change of executor or model in the middle is a second change
        require(len({json.dumps(r["with"]) for r in side.values() if r["with"]}) <= 1, "executor_changed_in_the_middle")
    missing = sorted({r["task_id"] for side in sides.values() for r in side.values() if r["right"] is None})
    mark = {"cases_sha256": _digest({k: sides["before"][k]["exam"] for k in keys}), "cases": len(keys)}
    lost, won = ([] if missing else [k for k in keys if sides[a][k]["right"] and not sides[b][k]["right"]]
                 for a, b in (("before", "after"), ("after", "before")))
    return {**mark, "missing": missing, "now_wrong": lost, "now_right": won, "summary": {name: _summary(side) for name, side in sides.items()},
            "comparison": None if missing else {
                name: {**mark, "right": [k for k in keys if side[k]["right"]], "harm": [k for k in keys if side[k]["harm"]]}
                for name, side in sides.items()}}


def write(made, directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, manifest in made.items():
        with open(directory / f"{name}.json", "x", encoding="utf-8") as handle:
            handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(sorted(made)))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.repeats", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    making = commands.add_parser("make")
    making.add_argument("manifest", type=Path)
    for name in ("--case", "--variant"):
        making.add_argument(name, required=True)
    making.add_argument("--times", type=int, required=True)
    making.add_argument("--out", type=Path, required=True)
    making.add_argument("--spec", type=Path)
    making.add_argument("--may-object", action="store_true")
    making.add_argument("--expect", default="solved")
    comparing = commands.add_parser("compare")
    comparing.add_argument("before")
    comparing.add_argument("after")
    comparing.add_argument("--no-fetch", action="store_true", help="use the local copy of main and the queue")
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            report = compare(board.gather(fetch=not args.no_fetch), args.before, args.after)
            print(json.dumps(report, indent=1))
            return 3 if report["missing"] else 0
        made = make(read_json(args.manifest.read_text(encoding="utf-8")), args.case, args.variant, args.times,
                    datetime.datetime.now(datetime.timezone.utc),
                    read_json(args.spec.read_text(encoding="utf-8")) if args.spec else None, args.may_object, args.expect)
        write(made, args.out)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"repeats refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
