"""Deterministic prompt critic: cheap checks before any quota is spent. No LLM.

A semantic second opinion is the independent reviewer's job: the manifest is
versioned, so Codex reads it in the pull request that adds it.
"""

import re

from . import hidden_cases

# Words that promise quality without saying how to check it.
VAGUE = re.compile(
    r"\b(correctamente|adecuad[oa]s?|mejorar|optimizar|robust[oa]|bien|etc"
    r"|properly|correctly|appropriate(ly)?|improve|optimi[sz]e|robust|nicely|as needed)\b", re.I)
MIN_OBJECTIVE_WORDS = 5


def review(spec, outputs=()):
    """Return (blocking, advice): contradictions block, weak wording only warns."""
    blocking, advice = [], []
    for path in spec.allowed_paths:
        if any((path + "/").startswith(x + "/") for x in spec.excluded_paths):
            blocking.append(f"contradiction: {path} is both allowed and excluded")
    criteria = [c.strip().lower() for c in spec.acceptance_criteria]
    if len(set(criteria)) != len(criteria):
        advice.append("duplicate acceptance criteria")
    for number, criterion in enumerate(spec.acceptance_criteria, 1):
        word = VAGUE.search(criterion)
        if word:
            advice.append(f"criterion {number} is not checkable as written: '{word.group(0)}'")
    if len(spec.objective.split()) < MIN_OBJECTIVE_WORDS:
        advice.append("objective too short to bound the work")
    if len(outputs or ()) and not spec.stop_conditions:
        advice.append("no stop condition")
    return blocking, advice


def review_cases(criteria, cases):
    """Advice on external cases that check something no criterion says. It never blocks."""
    return [f"case {found['case']} may check something no criterion names: {', '.join(found['needs'])}"
            for found in hidden_cases.review(criteria, cases)]
