"""Evidence record of a quality run: who, what, from where, when and the verdict."""
import json
import sys
from datetime import datetime, timezone

from orchestrator import quality_gate

_TEXTS = ("project", "task", "source")
_KEYS = {*_TEXTS, "checks"}
_EXIT_CODES = {"pass": 0, "fail": 1, "unknown": 3}
_REFUSED = 2


def report(data, now):
    """Build the record of one quality run from its data and the time."""
    if type(data) is not dict or set(data) != _KEYS:
        raise ValueError("data must be a dict with project, task, source, checks")
    for key in _TEXTS:
        if type(data[key]) is not str or not data[key].strip():
            raise ValueError(key + " must be a non-blank string")
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("now must be a timezone aware datetime")
    return {
        "project": data["project"],
        "task": data["task"],
        "source": data["source"],
        "timestamp": now.isoformat(),
        "checks": data["checks"],
        "result": quality_gate.verdict(data["checks"]),
    }


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            # Duplicate keys are refused: the last one could hide a "fail".
            data = json.load(handle, object_pairs_hook=quality_gate._unique_object)
        record = report(data, datetime.now(timezone.utc))
        line = json.dumps(record, sort_keys=True)
    except Exception:
        # An uncaught error would exit 1, which means "fail", and leak details.
        print("quality report refused", file=sys.stderr)
        return _REFUSED
    print(line)
    return _EXIT_CODES[record["result"]["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
