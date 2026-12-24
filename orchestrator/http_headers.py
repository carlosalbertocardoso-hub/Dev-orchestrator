"""Offline check of the security headers of one saved HTTP response."""
import json
import re
import sys

_REFUSED = 2
# ASCII digits only, optionally quoted; int() is avoided so length never matters.
_DELTA = re.compile(r'[0-9]+|"[0-9]+"')


def _has_hsts(value):
    ages = []
    for directive in value.split(";"):
        name, _, argument = directive.partition("=")
        if name.strip().lower() == "max-age":
            ages.append(argument.strip())
    # A repeated directive makes the header invalid, so it never passes.
    if len(ages) != 1 or not _DELTA.fullmatch(ages[0]):
        return False
    return bool(ages[0].strip('"').lstrip("0"))


def _is_nosniff(value):
    return value.strip().lower() == "nosniff"


def _is_present(value):
    return bool(value.strip())


_RULES = (
    ("headers.hsts", True, "strict-transport-security", _has_hsts),
    ("headers.nosniff", True, "x-content-type-options", _is_nosniff),
    ("headers.csp", True, "content-security-policy", _is_present),
    ("headers.referrer", False, "referrer-policy", _is_present),
)


def check(headers):
    """Turn a dict of response headers into quality gate check results."""
    if type(headers) is not dict:
        raise ValueError("headers must be a dict")
    found = {}
    for name, value in headers.items():
        if type(name) is not str or type(value) is not str:
            raise ValueError("header names and values must be strings")
        key = name.lower()
        if key in found:
            raise ValueError("header names must be unique")
        found[key] = value
    return [
        {
            "id": check_id,
            "required": required,
            "status": "pass" if passes(found.get(name, "")) else "fail",
        }
        for check_id, required, name, passes in _RULES
    ]


def _unique_object(pairs):
    # json keeps the last duplicate key, which could hide a weaker header.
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
            headers = json.load(handle, object_pairs_hook=_unique_object)
        result = check(headers)
    except Exception:
        # A traceback could leak header values.
        print("header check refused", file=sys.stderr)
        return _REFUSED
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
