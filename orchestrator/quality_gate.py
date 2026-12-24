"""Offline quality gate: missing or doubtful evidence never passes."""
import json
import sys

_KEYS = {"id", "required", "status"}
_STATUSES = ("pass", "fail", "unknown")
_EXIT_CODES = {"pass": 0, "fail": 1, "unknown": 3}
_REFUSED = 2


def verdict(checks):
    """Turn a list of check results into one verdict."""
    if type(checks) is not list:
        raise ValueError("checks must be a list")
    seen = set()
    failed, unknown, advisory = [], [], []
    has_required = False
    for check in checks:
        if type(check) is not dict or set(check) != _KEYS:
            raise ValueError("each check must be a dict with id, required, status")
        check_id, required, status = check["id"], check["required"], check["status"]
        if type(check_id) is not str or not check_id:
            raise ValueError("id must be a non-empty string")
        if type(required) is not bool:
            raise ValueError("required must be a bool")
        if type(status) is not str or status not in _STATUSES:
            raise ValueError("status must be pass, fail or unknown")
        if check_id in seen:
            raise ValueError("ids must be unique")
        seen.add(check_id)
        if not required:
            if status != "pass":
                advisory.append(check_id)
            continue
        has_required = True
        if status == "fail":
            failed.append(check_id)
        elif status == "unknown":
            unknown.append(check_id)
    if failed:
        result = "fail"
    elif unknown or not has_required:
        result = "unknown"
    else:
        result = "pass"
    return {
        "verdict": result,
        "failed": sorted(failed),
        "unknown": sorted(unknown),
        "advisory": sorted(advisory),
    }


def _unique_object(pairs):
    # json keeps the last duplicate key, which could hide an earlier "fail".
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            checks = json.load(handle, object_pairs_hook=_unique_object)
        result = verdict(checks)
    except Exception:
        # An uncaught error would exit 1, which means "fail", and leak details.
        print("quality gate refused", file=sys.stderr)
        return _REFUSED
    print(json.dumps(result, sort_keys=True))
    return _EXIT_CODES[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
