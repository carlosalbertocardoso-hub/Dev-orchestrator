"""Immutable inputs for local prompt compilation. Unknown usage stays null."""

import json
from dataclasses import asdict, dataclass


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Budget:
    api_budget_cents: int = 0
    api_used_cents: int | None = None
    claude_subscription_units: int | None = None
    chatgpt_codex_subscription_units: int | None = None
    additional_usage_cents: int | None = None


PROVIDERS = ("anthropic", "openai")
MAX_TURNS = 50
MAX_TIMEOUT_SECONDS = 14_400
# One initial attempt plus two repair rounds. Unrelated to prompt revisions.
MAX_ITERATIONS = 3


@dataclass(frozen=True)
class Limits:
    """Set by the trusted caller, never by the task. May only lower the ceilings."""

    max_turns: int = MAX_TURNS
    timeout_seconds: int = MAX_TIMEOUT_SECONDS
    max_iterations: int = MAX_ITERATIONS


@dataclass(frozen=True)
class ProviderCost:
    provider: str
    estimated_cents: int | None = None
    actual_cents: int | None = None


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    objective: str
    context: str
    task_type: str
    complexity: str
    risk: str
    impact: str
    repository: str
    branch: str
    base_sha: str
    allowed_paths: tuple[str, ...]
    excluded_paths: tuple[str, ...]
    restrictions: tuple[str, ...]
    required_capabilities: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    verification_commands: tuple[str, ...]
    max_turns: int
    timeout_seconds: int
    stop_conditions: tuple[str, ...]
    expected_result: str
    reversibility: str
    max_iterations: int
    artifact_references: tuple[str, ...] = ()
    preferred_model: str | None = None
    fallback_policy: str = "block"
    traits: tuple[str, ...] = ()
    xhigh_justification: str | None = None
    provider_costs: tuple[ProviderCost, ...] = tuple(map(ProviderCost, PROVIDERS))
    permissions: tuple[str, ...] = ("read",)
    budget: Budget = Budget()
    executor: str = "claude-code"
    reviewer: str = "codex"
    coordinator: str = "dot"
    prompt_version: int = 1

    def serialize(self):
        return canonical_json(asdict(self))
