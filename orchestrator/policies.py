"""Static checks only. Paths denote literal repository-relative subtrees."""

import re
from dataclasses import fields

from .model_policy import TRAITS
from .task_spec import (MAX_ITERATIONS, MAX_TIMEOUT_SECONDS, MAX_TURNS, PROVIDERS,
                        Budget, Limits, ProviderCost, TaskSpec)

# Neither value changes the agent: there is deliberately no substitution option.
FALLBACK_POLICIES = ("block", "escalate-to-dot")
REVERSIBILITY = ("reversible", "partially-reversible", "irreversible")
MODEL_PATTERNS = {
    "development": r"claude-[a-z0-9.-]+",
    "review": r"(gpt|codex)-[a-z0-9.-]+",
}


def _text(value):
    return type(value) is str and bool(value.strip()) and value.isprintable()


def _multiline(value):
    """Ordinary prose: newlines and tabs, but no other non-printable character."""
    return type(value) is str and _text(
        value.replace("\r\n", " ").replace("\n", " ").replace("\t", " "))


def _path(value):
    return all(
        re.fullmatch(r"[a-zA-Z0-9_.-]+", part)
        and part not in (".", "..") and part.lower() != ".git"
        for part in value.split("/")
    )


def _bounded(value, ceiling):
    return type(value) is int and 0 < value <= ceiling


def _amount(value):
    return value is None or (type(value) is int and 0 <= value <= 2**63 - 1)


def validate(spec: TaskSpec, *, claude_available=False, limits=Limits()):
    """Return stable diagnostics without echoing untrusted values."""
    if type(spec) is not TaskSpec:
        return ("invalid TaskSpec",)
    if not (type(limits) is Limits
            and _bounded(limits.max_turns, MAX_TURNS)
            and _bounded(limits.timeout_seconds, MAX_TIMEOUT_SECONDS)
            and _bounded(limits.max_iterations, MAX_ITERATIONS)):
        return ("invalid limits",)
    errors = []
    for field in fields(spec):
        value = getattr(spec, field.name)
        if field.name == "context":
            valid = _multiline(value)
        elif field.type is str:
            valid = _text(value)
        elif field.name in ("preferred_model", "xhigh_justification"):
            valid = value is None or _text(value)
        elif field.name == "provider_costs":
            valid = type(value) is tuple and all(
                type(cost) is ProviderCost and _text(cost.provider)
                and _amount(cost.estimated_cents) and _amount(cost.actual_cents)
                for cost in value
            )
        elif field.type is int:
            valid = type(value) is int and 0 < value <= 2**63 - 1
        elif field.type is Budget:
            valid = type(value) is Budget and all(
                (amount is None and name != "api_budget_cents")
                or (type(amount) is int and 0 <= amount <= 2**63 - 1)
                for name, amount in vars(value).items()
            )
        else:
            valid = (type(value) is tuple and all(map(_text, value))
                     and (value or field.name in ("excluded_paths", "artifact_references", "traits")))
        if not valid:
            errors.append("invalid " + field.name)
    if errors:
        return tuple(errors)

    for name in ("max_turns", "timeout_seconds", "max_iterations"):
        if getattr(spec, name) > getattr(limits, name):
            errors.append(name + " exceeds limit")
    if spec.reversibility not in REVERSIBILITY:
        errors.append("invalid reversibility")
    traits = set(spec.traits)
    if traits - TRAITS or ("mechanical" in traits and len(traits) > 1):
        errors.append("invalid traits")
    if spec.fallback_policy not in FALLBACK_POLICIES:
        errors.append("invalid fallback_policy")
    pattern = MODEL_PATTERNS.get(spec.task_type)
    if spec.preferred_model is not None and pattern and not re.fullmatch(pattern, spec.preferred_model):
        errors.append("preferred_model does not match the assigned agent")
    if sorted(cost.provider for cost in spec.provider_costs) != sorted(PROVIDERS):
        errors.append("invalid provider_costs")
    if spec.task_type not in ("development", "review"):
        errors.append("unsupported task_type")
    if spec.complexity not in ("low", "medium", "high"):
        errors.append("invalid complexity")
    if spec.risk not in ("low", "medium", "high", "critical"):
        errors.append("invalid risk")
    if (spec.executor, spec.reviewer, spec.coordinator) != ("claude-code", "codex", "dot"):
        errors.append("invalid roles")
    if spec.task_type == "development" and claude_available is not True:
        errors.append("Claude Code unavailable")
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", spec.repository) or not _path(spec.repository):
        errors.append("invalid repository")
    if (not _path(spec.branch) or spec.branch.startswith("-") or ".." in spec.branch
            or spec.branch.endswith(".") or any(
                p.startswith(".") or p.endswith(".lock") for p in spec.branch.split("/")
            )):
        errors.append("invalid branch")
    if not re.fullmatch(r"[a-f0-9]{40}", spec.base_sha) or not spec.base_sha.strip("0"):
        errors.append("invalid base_sha")
    if not all(map(_path, spec.allowed_paths + spec.excluded_paths)):
        errors.append("unsafe path")
    # Narrow exclusions carve out exceptions. An excluded parent wins.
    if any((path + "/").startswith(excluded + "/")
           for path in spec.allowed_paths for excluded in spec.excluded_paths):
        errors.append("allowed path is excluded")
    permissions = set(spec.permissions)
    expected = {"read", "write"} if spec.task_type == "development" else {"read"}
    if permissions != expected:
        errors.append("incompatible permissions")
    restrictions = {rule.strip().casefold() for rule in spec.restrictions}
    if "write" in permissions and restrictions & {"read-only", "no write", "no edits"}:
        errors.append("read-only restriction conflicts with write")
    if permissions.intersection(restrictions):
        errors.append("permission explicitly forbidden")
    capabilities = {item.strip().casefold() for item in spec.required_capabilities}
    if capabilities & {"push", "merge", "commit", "deploy", "secrets", "paid-api"}:
        errors.append("prohibited capability")
    if spec.task_type == "review" and "write" in capabilities:
        errors.append("review is read-only; write is not allowed")
    # Only new spend is checked. api_used_cents and actual_cents are history:
    # recording them authorizes nothing.
    if (spec.budget.api_budget_cents or spec.budget.additional_usage_cents
            or any(c.estimated_cents for c in spec.provider_costs)):
        errors.append("paid usage prohibited")
    return tuple(errors)
