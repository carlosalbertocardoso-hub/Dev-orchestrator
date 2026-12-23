"""CLI: print a dry-run decision as JSON. Exit 0 = selected, 2 = blocked."""

import argparse
import json
import sys

from .router import DEFAULT_CATALOG, load_catalog, route


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m orchestrator", description=__doc__)
    parser.add_argument("task", help="task JSON file")
    parser.add_argument("--catalog", default=DEFAULT_CATALOG, help="catalog JSON file")
    parser.add_argument("--attempts", help="JSON list of earlier attempts")
    args = parser.parse_args(argv)
    try:
        task = load_catalog(args.task)
        catalog = load_catalog(args.catalog)
        attempts = load_catalog(args.attempts) if args.attempts else []
    except (OSError, ValueError) as error:
        print(f"cannot read input: {error}", file=sys.stderr)
        return 1
    decision = route(task, catalog, attempts)
    print(json.dumps(decision, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if decision["status"] == "selected" else 2


if __name__ == "__main__":
    sys.exit(main())
