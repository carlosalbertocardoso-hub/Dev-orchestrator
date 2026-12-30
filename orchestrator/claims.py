"""Offline list of the lines of a Spanish text that claim without a source.

This is advice for a reviewer: a line it does not report is not thereby true.
"""
import json
import re
import sys
import unicodedata

_REFUSED = 2
_KEYS = {"text", "sources"}
_FIGURE = re.compile(r"[0-9]")
_PROMISES = (
    "garantía",
    "garantizado",
    "garantizada",
    "garantiza",
    "garantizamos",
    "aseguramos",
    "líder",
    "el mejor",
    "la mejor",
    "número uno",
)
# Only letters and digits extend a word, so _garantiza_ (emphasis) still counts.
_PROMISE = re.compile(
    r"(?<![^\W_])(?:" + "|".join(map(re.escape, _PROMISES)) + r")(?![^\W_])",
    re.IGNORECASE,
)


def _is_filled(value):
    return type(value) is str and bool(value.strip())


def _kinds(line):
    kinds = []
    if _FIGURE.search(line):
        kinds.append("figure")
    # An accent may be stored as a separate character; compose it first.
    if _PROMISE.search(unicodedata.normalize("NFC", line)):
        kinds.append("promise")
    return kinds


def check(data):
    """Count the claims of a text and list those without a recorded source.

    A source whose line is no longer in the text is accepted and has no effect:
    the line that replaced it is then reported as any other claim.
    """
    if type(data) is not dict or set(data) != _KEYS:
        raise ValueError("input must have exactly the keys text and sources")
    text, sources = data["text"], data["sources"]
    if type(text) is not str:
        raise ValueError("text must be a string")
    if type(sources) is not dict:
        raise ValueError("sources must be a dict")
    for line, origin in sources.items():
        if not _is_filled(line) or not _is_filled(origin):
            raise ValueError("sources must hold non-blank strings")
    sourced = {line.strip() for line in sources}
    claims = 0
    without_source = []
    # splitlines() would also split at other separators and shift the numbers.
    for number, line in enumerate(text.split("\n"), 1):
        kinds = _kinds(line)
        if not kinds:
            continue
        claims += 1
        if line.strip() not in sourced:
            without_source.append({"line": number, "kinds": kinds})
    return {"claims": claims, "without_source": without_source}


def _unique_object(pairs):
    # json keeps the last duplicate key, which could hide part of the input.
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
            data = json.load(handle, object_pairs_hook=_unique_object)
        result = check(data)
    except Exception:
        # A traceback could repeat the input.
        print("claims check refused", file=sys.stderr)
        return _REFUSED
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
