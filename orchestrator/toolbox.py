"""Which skills may be loaded for a piece of work. Decides only; loads and runs nothing.

    python3 -m orchestrator.toolbox CATEGORY SURFACE

Only entries decided "adopt" or "on_demand" are ever offered; "evaluate" and "discard"
stay in the inventory with their reason. Instructions are read after this filter.
"""

import json
import sys
from pathlib import Path

from .router import load_catalog

CATALOG = Path(__file__).with_name("toolbox.json")
CATEGORIES = ("prompt", "context", "planning", "debugging", "qa", "security", "frontend", "data",
              "research", "media", "seo")
SURFACES = ("dispatcher", "claude-code-cloud", "claude-code-cli", "codex", "github")
DECISIONS = ("adopt", "adapt", "on_demand", "evaluate", "discard")
FIELDS = {"id", "category", "surfaces", "origin", "decision", "source", "version", "license",
          "runs_code", "reason", "evidence", "checked"}
MAX_LOADED = 2


def load(path=CATALOG):
    entries = load_catalog(path)["skills"]
    seen = set()
    for entry in entries:
        name = entry.get("id")
        if (set(entry) != FIELDS or name in seen or entry["category"] not in CATEGORIES
                or entry["decision"] not in DECISIONS or not set(entry["surfaces"]) <= set(SURFACES)
                or not (entry["reason"] and entry["evidence"])):
            raise ValueError(f"invalid skill entry: {name}")
        seen.add(name)
    return entries


def choose(category, surface, entries=None):
    """At most MAX_LOADED ids: adopted ones first. The dispatcher runs with skills disabled."""
    if category not in CATEGORIES or surface not in SURFACES:
        raise ValueError(f"unknown category or surface: {category}/{surface}")
    rank = {"adopt": 0, "on_demand": 1}
    found = [e for e in (load() if entries is None else entries)
             if e["category"] == category and surface in e["surfaces"] and e["decision"] in rank
             # The dispatcher only ever gets our own contract, never third-party instructions.
             and (surface != "dispatcher" or e["origin"] == "own")]
    return [e["id"] for e in sorted(found, key=lambda e: rank[e["decision"]])][:MAX_LOADED]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__)
        return 1
    try:
        chosen = choose(*argv)
    except ValueError as error:
        print(f"toolbox refused: {error}", file=sys.stderr)
        return 2
    print(json.dumps(chosen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
