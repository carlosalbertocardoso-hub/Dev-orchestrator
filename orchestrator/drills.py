"""Harder exercises to measure the orchestrator with: modules of this repository to be rebuilt.

    python3 -m orchestrator.drills make --variant NAME --times 1 --out DIR [--spec CHANGES.json]
    python3 -m orchestrator.drills check        # every exercise fails as it stands and has a solution

Each batch of drill_battery.json is one run of the executor with up to five exercises, each judged alone by the
whole suite. The base is a commit of main and the emptied modules never reach it. `make` writes measuring tasks for
`coordinator.py enqueue`; `orchestrator.repeats compare` reads them. In each exercise every function
body of one module is gone: names, constants, docstrings and comments outside the bodies stay. The agent also sees
the module's tests, the other tests that fail without it and the modules it imports, so nothing has to be guessed.
How hard they are for the model is unknown until they run.
"""

import argparse
import ast
import datetime
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import board, repeats
from .data_contract import read_json, require

BATTERY = Path(__file__).with_name("drill_battery.json")
TEMPLATE = board.ROOT / ".github/pilot/tasks/r-priority-1.json"
ROUTING = ("route_evidence_run", "manifest_version")
TURNS_BEYOND_READING, MAX_TURNS = 4, 20  # each file read has cost one turn
dispatch = board.dispatch
TEST_ID = re.compile(r"test_\w+\.\w+\.test_\w+")


def load(path=BATTERY):
    battery = read_json(path.read_text(encoding="utf-8"))
    require(set(battery) == {"schema", "base_sha", "baseline_tests", "batches"} and battery["schema"] == 2, "battery")
    names = [e["id"] for batch in battery["batches"] for e in batch]
    require(len(set(names)) == len(names), "repeated_exercise")
    return battery


def original(clone, commit, path):
    return board.git(clone, "show", f"{commit}:{path}")


def emptied(text):
    """The one replacement that takes every function body out of a module; `old` starts at the first of them."""
    lines, bodies = text.splitlines(keepends=True), []
    for node in ast.parse(text).body:
        for function in node.body if isinstance(node, ast.ClassDef) else [node]:
            if isinstance(function, ast.FunctionDef):
                body = function.body[1:] if ast.get_docstring(function) is not None else function.body
                if body and body[0].lineno > function.lineno:
                    bodies.append((body[0].lineno - 1, function.end_lineno, body[0].col_offset))
    require(bodies, "nothing_to_empty")
    left = lines[:]
    for start, end, indent in reversed(bodies):
        left[start:end] = [" " * indent + "raise NotImplementedError\n"]
    first = bodies[0][0]
    return [{"old": "".join(lines[first:]), "new": "".join(left[first:])}]


def manifest_of(battery, batch, clone=board.ROOT):
    """An ordinary task manifest for one batch; `repeats.make` turns it into the measuring runs of a variant."""
    template, commit = json.loads(TEMPLATE.read_text(encoding="utf-8")), battery["base_sha"]
    outputs = [e["path"] for e in batch]
    names = outputs + sorted({name for e in batch for name in e["shown"]})
    sources = {name: original(clone, commit, name) for name in names}
    context = {name: dispatch.sha256(raw) for name, raw in sources.items()}
    spec = {**template["spec"], "base_sha": commit, "allowed_paths": names, 
            "max_turns": min(len(names) + TURNS_BEYOND_READING, MAX_TURNS),
            "objective": "Rebuild the function bodies missing from existing modules of the project",
            "context": "Maintenance of existing modules. Each file is a separate correction.",
            "expected_result": "Only corrections in: " + ", ".join(outputs),
            "acceptance_criteria": [
                "Every test listed as failing passes",
                "Every other test of the project still passes",
                "Each correction removes the cause and does not special-case the tests",
                "No file other than the listed modules changes"],
            "restrictions": ["Change only what each correction needs", "Do not change dependencies", "No network access"]}
    faults = {p: emptied(sources[p].decode()) for p in outputs}
    return {**{k: template[k] for k in ROUTING}, "task_id": template["task_id"], "expires_at": template["expires_at"],
            "spec": spec, "context_files": context, "output_files": outputs,
            "update_files": {p: context[p] for p in outputs}, "edit_format": dispatch.EDIT_FORMAT,
            "limits": {"max_file_bytes": dispatch.MAX_UPDATE_BYTES, "max_total_bytes": 100_000,
                       "baseline_tests": battery["baseline_tests"], "min_new_tests": 1},
            "acceptance": {"module": "orchestrator", "suite": "tests/orchestrator", "never_echo": [], "cli": [],
                           "sandbox_paths": ["orchestrator", "tests"]},
            "drill": [{"id": e["id"], "path": e["path"], "faults": faults[e["path"]], "failing": e["failing"],
                       "view_sha256": dispatch.sha256(dispatch.replace_exact(
                           sources[e["path"]].decode(), faults[e["path"]]).encode())} for e in batch]}


def make(battery, variant, times, now, changes=None, clone=board.ROOT):
    made = {}
    for number, batch in enumerate(battery["batches"], 1):
        made.update(repeats.make(manifest_of(battery, batch, clone), f"drill-{number}", variant, times, now, changes))
    return made


def failing(tree, exercise):
    """The tests of its own file that fail now. Runs our own code with our own faults, never a model's.

    A class that cannot even start names no test, so it is left out.
    """
    code = ("import json, sys, unittest\nr = unittest.TextTestRunner(stream=sys.stderr).run("
            "unittest.defaultTestLoader.discover('tests/orchestrator', pattern=sys.argv[1]))\n"
            "print(json.dumps(sorted({getattr(t, 'test_case', t).id()"
            " for t, _ in r.failures + r.errors})))")
    reply = subprocess.run([sys.executable, "-B", "-c", code, f"test_{Path(exercise['path']).stem}.py"], cwd=tree,
                           capture_output=True, text=True, timeout=60)
    return [name for name in json.loads(reply.stdout.splitlines()[-1]) if TEST_ID.fullmatch(name)]


def check(battery, clone=board.ROOT):
    """IDs of the exercises that do not fail as noted, or whose untouched module does not pass."""
    wrong = []
    with tempfile.TemporaryDirectory() as tree:
        archive = board.git(clone, "archive", battery["base_sha"], "orchestrator", "tests")
        subprocess.run(["tar", "-x", "-C", tree], input=archive, check=True)
        for exercise in (e for batch in battery["batches"] for e in batch):
            path = Path(tree, exercise["path"])
            clean = path.read_text(encoding="utf-8")
            before = failing(tree, exercise)
            path.write_text(dispatch.replace_exact(clean, emptied(clean)), encoding="utf-8")
            if before or failing(tree, exercise) != exercise["failing"]:
                wrong.append(exercise["id"])
            path.write_text(clean, encoding="utf-8")
    return wrong


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.drills", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    making = commands.add_parser("make")
    making.add_argument("--variant", required=True)
    making.add_argument("--times", type=int, default=1)
    making.add_argument("--out", type=Path, required=True)
    making.add_argument("--spec", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            wrong = check(load())
            print(json.dumps({"wrong": wrong}))
            return 1 if wrong else 0
        made = make(load(), args.variant, args.times, datetime.datetime.now(datetime.timezone.utc),
                    read_json(args.spec.read_text(encoding="utf-8")) if args.spec else None)
        repeats.write(made, args.out)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"drills refused: {error if isinstance(error, ValueError) else type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
