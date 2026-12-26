"""Deterministic model and effort selection. It never changes the agent.

This only says what to *request*. What is available, and what actually ran, has
to come from an adapter; until then it stays None.
"""

from dataclasses import dataclass

# Kinds of work the policy reserves for the strongest model.
CRITICAL_TRAITS = frozenset({
    "architecture", "concurrency", "persistence", "security", "permissions", "provider-integration"})
TRAITS = CRITICAL_TRAITS | {"mechanical"}
REPEATED_FAILURES = 1  # the second attempt already goes to the strongest: repeating the same one costs a turn

# Within Claude only, and never to something weaker than Sonnet/high for hard work.
_FALLBACK = {
    ("haiku", "low"): (("sonnet", "medium"),),
    ("sonnet", "medium"): (("sonnet", "high"),),
    ("sonnet", "high"): (),
    ("opus", "high"): (("sonnet", "high"),),
    ("opus", "xhigh"): (("opus", "high"), ("sonnet", "high")),
}


@dataclass(frozen=True)
class Selection:
    agent: str
    family: str | None
    effort_requested: str | None
    reason: str
    fallback_from: str | None = None
    model_requested: str | None = None  # exact ID, only from an authorized profile
    profile: str | None = None  # which authorized cloud task would run it
    model_effective: str | None = None
    effort_effective: str | None = None
    quota: str | None = None
    incremental_cost_cents: int | None = None


def candidates(spec, failures=0):
    """Return the preferred selection followed by the allowed fallbacks."""
    if spec.task_type == "review":
        return (Selection("codex", None, None,
                          "a GitHub review neither accepts nor reports a model or effort"),)
    critical = sorted(CRITICAL_TRAITS.intersection(spec.traits))
    if failures >= REPEATED_FAILURES:
        choice, reason = ("opus", "high"), f"earlier failed attempts: {failures}"
    elif critical:
        choice, reason = ("opus", "high"), "traits: " + ", ".join(critical)
    elif spec.risk in ("high", "critical"):
        choice, reason = ("opus", "high"), f"risk: {spec.risk}"
    elif spec.complexity == "high":
        choice, reason = ("opus", "high"), "complexity: high"  # the owner, 2026-12-26: hard work goes to Opus
    elif "mechanical" in spec.traits and spec.complexity == spec.risk == "low":
        choice, reason = ("haiku", "low"), "mechanical, low complexity and risk"
    else:
        choice, reason = ("sonnet", "medium"), "ordinary development"
    if spec.xhigh_justification and choice == ("opus", "high"):
        choice, reason = ("opus", "xhigh"), reason + "; xhigh justified in the TaskSpec"
    first = Selection("claude-code", *choice, reason)
    return (first,) + tuple(
        Selection("claude-code", family, effort, reason, fallback_from="/".join(choice))
        for family, effort in _FALLBACK[choice])
