"""How far a business has got from the opportunity to the repeated payment, and which step comes next.

    python3 -m orchestrator.business_path PATH.json

PATH.json has exactly the keys opportunity, offer, experiment, payment, delivery and repeat, each one:

    {"done": true | false | null, "evidence": "text" | null}

null in done means unknown: it counts neither as done nor as not done. A done step needs evidence.
Exit code: 0 accepted, 2 refused.
"""

import argparse
import json
import sys
from pathlib import Path

from .data_contract import read_json, require

STEPS = ("opportunity", "offer", "experiment", "payment", "delivery", "repeat")


def _check_step(step):
    require(type(step) is dict and set(step) == {"done", "evidence"}, "step_keys")
    done, evidence = step["done"], step["evidence"]
    require(done is None or type(done) is bool, "step_done")
    require(evidence is None or (type(evidence) is str and bool(evidence.strip())), "step_evidence")
    require(done is not True or evidence is not None, "done_without_evidence")


def assess(path):
    """Where the path stands. Raises ValueError for refused input."""
    require(type(path) is dict and set(path) == set(STEPS), "path_keys")
    for name in STEPS:
        _check_step(path[name])
    pending = next((i for i, name in enumerate(STEPS) if path[name]["done"] is not True), len(STEPS))
    return {"reached": STEPS[pending - 1] if pending else None,
            "next": STEPS[pending] if pending < len(STEPS) else None,
            "unknown": [name for name in STEPS if path[name]["done"] is None],
            "out_of_order": [name for name in STEPS[pending + 1:] if path[name]["done"] is True]}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.business_path", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path")
    args = parser.parse_args(argv)
    try:
        output = json.dumps(assess(read_json(Path(args.path).read_text(encoding="utf-8"))), sort_keys=True)
    except (OSError, ValueError, TypeError, RecursionError) as error:
        # Only the type of the error: its message could repeat the input.
        print(f"business path refused: {type(error).__name__}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
