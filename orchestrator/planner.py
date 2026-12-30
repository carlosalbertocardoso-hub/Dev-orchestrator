"""Assign each subtask of a request to a resource. Pure: it dispatches nothing.

    python3 -m orchestrator.planner PLAN.json

PLAN.json: {"subtasks": [{"id", "kind", "data", "complexity", "risk", "traits", "actions"}]}
"""

import argparse
import json
import sys
from types import SimpleNamespace

from .capabilities import load
from .router import load_catalog
from .selection import select
from .toolbox import CATEGORIES, choose

# kind -> (capability, uses an LLM). Agent kinds are confirmed against catalog.json.
KINDS = {
    "deterministic": ("local-tooling", False),
    "verification": ("github-actions", False),
    "research": ("chatgpt-dot", True),
    "strategy": ("chatgpt-dot", True),
    "implementation": ("claude-code-actions", True),
    "tests": ("claude-code-actions", True),
    "review": ("codex-review", True),
    "ml_experiment": ("kaggle-compute", False),
    "llm_evaluation": ("kaggle-benchmarks", True),
    "model_discovery": ("huggingface", False),
    "deploy": ("vercel", False),
    "hosting_read": ("vercel-inspect", False),
    "gsc_read": ("analytics-gsc", False),
    "ga4_read": ("analytics-ga4", False),
}
# kind -> (skill category, surface) used when the subtask names no "category".
SKILLS = {"implementation": ("prompt", "dispatcher"), "tests": ("prompt", "dispatcher"),
          "review": ("qa", "github"), "research": ("research", "claude-code-cloud"),
          "strategy": ("planning", "claude-code-cloud"), "verification": ("qa", "claude-code-cloud")}
DATA = ("public", "synthetic", "internal", "confidential", "personal")
PUBLIC_ONLY = {"ml_experiment", "llm_evaluation", "model_discovery"}
# Connector evidence is surface-specific; the planner cannot invoke these tools.
MANUAL_CONNECTORS = {"vercel-inspect", "analytics-gsc", "analytics-ga4"}
APPROVAL_ACTIONS = {"spend", "widen_permissions", "sensitive_data", "irreversible", "merge", "production_dispatch"}


def assign(subtask, registry=None, catalog=None):
    registry, catalog = registry or load(), catalog or load_catalog()
    kind, data = subtask.get("kind"), subtask.get("data", "internal")
    if kind not in KINDS or data not in DATA:
        raise ValueError(f"unknown kind or data class: {kind}/{data}")
    name, uses_llm = KINDS[kind]
    capability = registry[name]
    actions = set(subtask.get("actions", []))
    if not actions <= APPROVAL_ACTIONS:
        raise ValueError("unknown action")
    if kind in ("implementation", "tests", "ml_experiment", "llm_evaluation"):
        actions.add("production_dispatch")  # these spend a quota
    result = {"id": subtask.get("id"), "kind": kind, "capability": name, "uses_llm": uses_llm,
              "model": None, "effort": None, "status": "blocked", "reason": None,
              "approval": sorted(actions), "skills": [], "accelerator": None}
    category, surface = SKILLS.get(kind, (None, "claude-code-cloud"))
    category = subtask.get("category", category)
    if category is not None:
        if category not in CATEGORIES:
            raise ValueError(f"unknown category: {category}")
        result["skills"] = choose(category, subtask.get("surface", surface))
    if kind == "ml_experiment":  # CPU unless the work really benefits; TPU is not accredited
        result["accelerator"] = next((a for a in ("tpu", "gpu") if a in subtask.get("traits", ())), "cpu")

    if data == "personal" and name != "local-tooling":
        result["reason"] = "personal data stays local without specific authorization"
    elif name in MANUAL_CONNECTORS and data == "confidential":
        result["reason"] = "confidential data needs specific authorization"
    elif kind in PUBLIC_ONLY and data not in ("public", "synthetic"):
        result["reason"] = "only public or synthetic data goes to this service"
    elif data == "confidential" and uses_llm:
        result["reason"] = "confidential data needs specific authorization"
    elif capability["status"] != "verified":
        result["reason"] = f"capability is {capability['status']}: {capability['access']}"
    elif result["accelerator"] == "tpu":
        result["reason"] = "TPU has no accredited run"
    elif subtask.get("quota") == "exhausted":
        result["reason"] = "quota exhausted"
    elif capability["incremental_cost_eur"] != 0:
        result["reason"] = "incremental cost is not zero or unknown"
    elif kind in ("implementation", "tests", "review"):
        spec = SimpleNamespace(
            task_id=subtask.get("id") or kind, task_type="review" if kind == "review" else "development",
            complexity=subtask.get("complexity", "low"), risk=subtask.get("risk", "low"),
            traits=tuple(subtask.get("traits", ())), preferred_model=None, xhigh_justification=None,
            fallback_policy="block",
            required_capabilities=("review",) if kind == "review" else ("code", "tests"),
            acceptance_criteria=("defined in the task brief",))
        selection, _ = select(spec, catalog, subtask.get("context", "small"), subtask.get("quota"))
        if selection is None:
            result["reason"] = "no authorized profile: escalate to Dot"
        else:
            result.update(status="ready", model=selection["requested"]["model"],
                          effort=selection["requested"]["effort"], reason=selection["reason"])
    else:
        # Dot is the coordinator: the router cannot call it.
        result.update(status="manual" if name == "chatgpt-dot" or name in MANUAL_CONNECTORS else "ready", reason=capability["evidence"])
    return result


def plan(request, registry=None, catalog=None):
    registry, catalog = registry or load(), catalog or load_catalog()
    return [assign(subtask, registry, catalog) for subtask in request["subtasks"]]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.planner", description=__doc__)
    parser.add_argument("plan")
    path = parser.parse_args(argv).plan
    try:
        request = load_catalog(path)
        if type(request) is not dict or type(request.get("subtasks")) is not list:
            raise ValueError("a plan is an object with a list of subtasks")
        result = plan(request)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        print(f"planner refused: {type(error).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
