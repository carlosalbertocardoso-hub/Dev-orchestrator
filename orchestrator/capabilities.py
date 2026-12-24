"""Capability registry: what exists, what is really usable and what needs rechecking.

    python3 -m orchestrator.capabilities [--stale-days 30]

It accredits nothing by itself: agent profiles stay in catalog.json.
"""

import argparse
import datetime
import json
from pathlib import Path

from .router import load_catalog

REGISTRY = Path(__file__).with_name("capabilities.json")
STATUSES = ("verified", "pending", "unavailable", "blocked")
FIELDS = {"id", "name", "function", "use_cases", "access", "status", "evidence", "quota", "restrictions",
          "incremental_cost_eur", "compatible_with", "risks", "data_handling", "last_verified", "source"}


def load(path=REGISTRY):
    """Return {id: entry}; a claim without evidence and date is never 'verified'."""
    entries = {}
    for entry in load_catalog(path)["capabilities"]:
        name = entry.get("id")
        if set(entry) != FIELDS or name in entries or entry["status"] not in STATUSES:
            raise ValueError(f"invalid capability: {name}")
        if entry["last_verified"] is not None:
            datetime.date.fromisoformat(entry["last_verified"])
        if entry["status"] == "verified" and not (entry["evidence"] and entry["last_verified"]):
            raise ValueError(f"verified without evidence: {name}")
        entries[name] = entry
    return entries


def stale(entries, today, days):
    """What to recheck on demand: never verified, or verified too long ago."""
    if days < 0:
        raise ValueError("days must not be negative")
    limit = today - datetime.timedelta(days=days)
    return sorted(name for name, e in entries.items()
                  if e["last_verified"] is None or datetime.date.fromisoformat(e["last_verified"]) < limit)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.capabilities", description=__doc__)
    parser.add_argument("--stale-days", type=int, help="list only entries to recheck")
    args = parser.parse_args(argv)
    if args.stale_days is not None and args.stale_days < 0:
        parser.error("--stale-days must not be negative")
    entries = load()
    if args.stale_days is None:
        result = {status: sorted(n for n, e in entries.items() if e["status"] == status) for status in STATUSES}
    else:
        result = stale(entries, datetime.date.today(), args.stale_days)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
