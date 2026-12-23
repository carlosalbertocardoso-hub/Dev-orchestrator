"""Offline preflight of a serialized TaskSpec. Reads one file; dispatches nothing.

Exit codes: 0 the preflight passed, 1 no correctly typed TaskSpec could be read
(or the command line is wrong), 2 a readable TaskSpec is blocked. No message
repeats anything taken from the input or the command line.
"""

import argparse
import json
import math
import sys
from dataclasses import fields
from pathlib import Path

from .model_policy import candidates
from .policies import validate
from .prompt_compiler import compile_prompt
from .task_spec import Budget, ProviderCost, TaskSpec

MAX_INPUT_BYTES = 65536
NOTICE = "preflight only: dispatch not authorized"
BLOCKED = "preflight blocked"
UNREADABLE = "preflight failed: input is not a readable TaskSpec"
USAGE = "usage: python -m orchestrator.task_preflight [--claude-available] PATH"


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _reject_constant(_):
    raise ValueError("non-finite number")


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def _build(cls, data):
    """Build a dataclass from a JSON object that has exactly its fields."""
    if type(data) is not dict or set(data) != {field.name for field in fields(cls)}:
        raise ValueError("unknown or missing field")
    return cls(**{field.name: _convert(field.type, data[field.name]) for field in fields(cls)})


def _convert(expected, value):
    """Check types only. Whether a value is acceptable is for validate to say."""
    if expected in (str, int):
        if type(value) is expected:
            return value
    elif expected == str | None:
        if value is None or type(value) is str:
            return value
    elif expected == int | None:
        if value is None or type(value) is int:
            return value
    elif expected == tuple[str, ...]:
        if type(value) is list:
            return tuple(_convert(str, item) for item in value)
    elif expected == tuple[ProviderCost, ...]:
        if type(value) is list:
            return tuple(_build(ProviderCost, item) for item in value)
    elif expected is Budget:
        return _build(Budget, value)
    raise ValueError("wrong type")


def read_task(path):
    """Return the TaskSpec stored at path, or raise without reading past the limit."""
    path = Path(path)
    # Refuses FIFOs and devices, which could block or never end.
    if not path.is_file():
        raise ValueError("not a regular file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("input too large")
    data = json.loads(
        raw.decode("utf-8"), object_pairs_hook=_unique_object,
        parse_constant=_reject_constant, parse_float=_finite_float)
    return _build(TaskSpec, data)


def preflight(spec, *, claude_available=False):
    """Return (exit code, output lines) for a correctly typed TaskSpec."""
    errors = validate(spec, claude_available=claude_available)
    if errors:
        return 2, (BLOCKED, *errors)
    compiled = compile_prompt(spec, claude_available=claude_available)
    if compiled.prompt is None:
        return 2, (BLOCKED, *compiled.incidents)
    choices = candidates(spec)
    if not choices:
        return 2, (BLOCKED, "no model selection")
    choice = choices[0]
    return 0, (
        NOTICE,
        f"fingerprint: {compiled.fingerprint}",
        f"executor: {spec.executor}",
        f"reviewer: {spec.reviewer}",
        f"recipient: {compiled.recipient}",
        f"requested family: {choice.family or 'none'}",
        f"requested effort: {choice.effort_requested or 'none'}",
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # The default message echoes arguments and exits with 2, which means blocked.
        self.exit(1, USAGE + "\n")


def main(argv=None):
    parser = _Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("--claude-available", action="store_true")
    parser.add_argument("path")
    args = parser.parse_args(argv)
    try:
        spec = read_task(args.path)
    except (OSError, ValueError, RecursionError):
        print(UNREADABLE, file=sys.stderr)
        return 1
    try:
        code, lines = preflight(spec, claude_available=args.claude_available)
    except Exception:
        # For example a missing template. Block without a traceback or details.
        code, lines = 2, (BLOCKED, "preflight checks could not be completed")
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
