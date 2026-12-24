"""Offline conversion rates between the stages of the commercial funnel.

Stage names and order follow docs/medicion-comercial.md.
"""

import json
import sys

STAGES = ("contactos", "respuestas", "reuniones", "propuestas", "clientes")

# (result key, earlier stage, later stage)
STEPS = (
    ("respuestas_por_contacto", "contactos", "respuestas"),
    ("reuniones_por_respuesta", "respuestas", "reuniones"),
    ("propuestas_por_reunion", "reuniones", "propuestas"),
    ("clientes_por_propuesta", "propuestas", "clientes"),
)


def rates(counts):
    """Return the conversion rate of each funnel step.

    ``counts`` maps every stage to a non-negative int, or None if unknown.
    A rate is None when either count is unknown or the earlier one is 0.
    Raises ValueError for invalid input.
    """
    if not isinstance(counts, dict) or set(counts) != set(STAGES):
        raise ValueError("counts must be a dict with exactly the funnel stages")
    for value in counts.values():
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("each count must be a non-negative int or None")

    result = {}
    for name, earlier, later in STEPS:
        base = counts[earlier]
        reached = counts[later]
        if base is None or reached is None or base == 0:
            result[name] = None
            continue
        try:
            result[name] = round(reached / base, 4)
        except OverflowError:
            raise ValueError("counts are out of range") from None
    return result


def _unique_object(pairs):
    """Build a JSON object, refusing repeated keys instead of dropping them."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("repeated key")
    return result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            counts = json.load(handle, object_pairs_hook=_unique_object)
        output = json.dumps(rates(counts), sort_keys=True)
    except (OSError, ValueError, RecursionError):
        print("funnel refused", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
