"""Find top-level functions with the same body in several Python sources.

The sources are only parsed, never executed or imported.
"""
import ast
import json
import sys
import warnings

from .data_contract import read_json

MIN_STATEMENTS = 3


def _without_docstring(body):
    first = body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return body[1:]
    return body


def _functions(source):
    """Yield (name, key) for each top-level function that is long enough."""
    # A parser warning would print a piece of the source on stderr.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = _without_docstring(node.body)
        if len(body) < MIN_STATEMENTS:
            continue
        key = (
            isinstance(node, ast.AsyncFunctionDef),
            ast.dump(node.args),
            tuple(ast.dump(statement) for statement in body),
        )
        yield node.name, key


def find(sources):
    """Group equal functions in a dict from path to Python source text."""
    if not isinstance(sources, dict):
        raise ValueError("sources must be a dict")
    if not all(
        isinstance(path, str) and isinstance(source, str)
        for path, source in sources.items()
    ):
        raise ValueError("paths and sources must be strings")
    found = {}
    for path, source in sources.items():
        try:
            for name, key in _functions(source):
                found.setdefault(key, []).append(path + ":" + name)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            # The original error may quote the source, so drop it.
            raise ValueError("a source does not parse") from None
    groups = sorted(sorted(names) for names in found.values() if len(names) > 1)
    return {
        "groups": groups,
        "repeated_functions": sum(len(group) - 1 for group in groups),
    }


def main(argv):
    try:
        if len(argv) != 1:
            raise ValueError("expected one file")
        with open(argv[0], encoding="utf-8") as handle:
            sources = read_json(handle.read())
        result = find(sources)
    except (OSError, ValueError, RecursionError, MemoryError):
        print("duplicate check refused", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
