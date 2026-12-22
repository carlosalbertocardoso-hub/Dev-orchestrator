"""Deterministic, dry-run routing decisions. Nothing here dispatches work."""

import json
from pathlib import Path

DEFAULT_CATALOG = Path(__file__).with_name("catalog.json")

# Outcomes that require a more capable tier on the next attempt.
ESCALATING = {"tests_failed", "insufficient_quality", "complexity_detected"}
# Outcomes that require an alternative at the same tier.
REROUTING = {"quota_exhausted", "model_unavailable"}
OUTCOMES = ESCALATING | REROUTING | {"succeeded"}

STATUSES = {"verified", "partial", "pending"}
QUOTAS = {"available", "unknown", "exhausted"}


def load_catalog(path=DEFAULT_CATALOG):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _is_str_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_positive_int(value):
    return type(value) is int and value > 0


def _is_one_of(value, allowed):
    return isinstance(value, str) and value in allowed


def _check_catalog(catalog):
    _require(isinstance(catalog, dict), "catalog must be an object")
    policy, routes = catalog.get("policy"), catalog.get("routes")
    _require(isinstance(policy, dict), "policy must be an object")
    _require(isinstance(routes, list), "routes must be a list")
    tiers, levels = policy.get("tiers"), policy.get("context_levels")
    _require(_is_str_list(tiers) and tiers, "policy.tiers must be a list of names")
    _require(len(set(tiers)) == len(tiers), "policy.tiers must not contain duplicates")
    _require(_is_str_list(levels) and levels, "policy.context_levels must be a list of names")
    _require(_is_positive_int(policy.get("max_attempts")), "policy.max_attempts must be >= 1")
    for key in ("task_types", "difficulty_tier", "risk_tier"):
        table = policy.get(key)
        _require(
            isinstance(table, dict) and all(_is_one_of(v, tiers) for v in table.values()),
            f"policy.{key} must map names to known tiers",
        )
    preference = policy.get("agent_preference")
    _require(
        isinstance(preference, dict) and all(map(_is_str_list, preference.values())),
        "policy.agent_preference must map task types to agent lists",
    )
    seen = set()
    for route in routes:
        _require(isinstance(route, dict), "each route must be an object")
        for key in ("id", "agent", "quota_pool"):
            _require(isinstance(route.get(key), str) and route[key], f"route.{key} is required")
        name = route["id"]
        _require(name not in seen, f"duplicate route id: {name}")
        seen.add(name)
        _require(_is_one_of(route.get("tier"), tiers), f"{name}: unknown tier")
        _require(_is_one_of(route.get("max_context"), levels), f"{name}: unknown max_context")
        _require(_is_one_of(route.get("status"), STATUSES), f"{name}: unknown status")
        _require(_is_one_of(route.get("quota"), QUOTAS), f"{name}: unknown quota state")
        _require(type(route.get("cost_rank")) is int, f"{name}: cost_rank must be an integer")
        for key in ("task_types", "capabilities"):
            _require(_is_str_list(route.get(key)), f"{name}: {key} must be a list of names")


def _check_task(task, policy):
    _require(isinstance(task, dict), "task must be an object")
    _require(isinstance(task.get("id"), str) and task["id"], "task.id is required")
    for key, allowed in (
        ("type", policy["task_types"]),
        ("difficulty", policy["difficulty_tier"]),
        ("risk", policy["risk_tier"]),
        ("context", policy["context_levels"]),
    ):
        _require(_is_one_of(task.get(key), allowed), f"task.{key} is missing or unknown")
    _require(_is_one_of(task.get("urgency", "normal"), {"low", "normal", "high"}), "unknown urgency")
    _require(_is_str_list(task.get("required_capabilities", [])), "required_capabilities must be a list")
    criteria = task.get("acceptance_criteria")
    _require(_is_str_list(criteria) and criteria, "task.acceptance_criteria is required")
    if "max_attempts" in task:
        _require(_is_positive_int(task["max_attempts"]), "task.max_attempts must be >= 1")


def _rejections(route, task, policy, required, tried, exhausted):
    """Every reason why a route cannot serve this attempt (empty when eligible)."""
    tiers, levels = policy["tiers"], policy["context_levels"]
    cost = route.get("incremental_cost_eur")
    reasons = []
    if route["status"] != "verified":
        reasons.append(f"route_not_validated:{route['status']}")
    if route.get("available") is not True:
        reasons.append("model_unavailable")
    if route["quota_pool"] in exhausted:
        reasons.append("quota_exhausted")
    elif route["quota"] == "unknown" and policy.get("allow_unknown_quota") is not True:
        reasons.append("quota_unknown")
    if type(cost) not in (int, float):
        reasons.append("cost_unverified")
    elif cost != 0:
        reasons.append("paid_route_blocked")
    if task["type"] not in route["task_types"]:
        reasons.append("task_type_not_covered")
    if not set(task.get("required_capabilities", [])) <= set(route["capabilities"]):
        reasons.append("missing_capability")
    if levels.index(route["max_context"]) < levels.index(task["context"]):
        reasons.append("insufficient_context")
    if tiers.index(route["tier"]) < tiers.index(required):
        reasons.append("insufficient_tier")
    if route["id"] in tried:
        reasons.append("already_attempted")
    return reasons


def _blocked(decision, reason, detail=None):
    decision.update(status="blocked", selected=None, block_reason=reason)
    if detail:
        decision["reasons"].append(detail)
    return decision


def route(task, catalog, attempts=()):
    """Return a JSON-serialisable decision for the next attempt at ``task``.

    ``attempts`` lists earlier attempts as {"route_id", "outcome"}, oldest first.
    The function is pure: equal inputs give equal decisions.
    """
    decision = {
        "schema_version": 1,
        "dry_run": True,
        "dispatched": False,
        "task_id": task.get("id") if isinstance(task, dict) else None,
        "catalog_version": catalog.get("version") if isinstance(catalog, dict) else None,
        "task": task,
        "status": None,
        "selected": None,
        "block_reason": None,
        "required_tier": None,
        "attempt": None,
        "reasons": [],
        "rejected": [],
        "escalations": [],
        # Nothing is executed, so nothing is observed. Never estimate these.
        "result": None,
        "evidence": [],
        "metrics": dict.fromkeys(
            ("duration_s", "tokens", "quota_before", "quota_after", "incremental_cost_eur", "rework")
        ),
    }
    try:
        _check_catalog(catalog)
    except ValueError as error:
        return _blocked(decision, "invalid_catalog", str(error))
    policy = catalog["policy"]
    try:
        _check_task(task, policy)
    except ValueError as error:
        return _blocked(decision, "invalid_task", str(error))

    tiers = policy["tiers"]
    routes = {item["id"]: item for item in catalog["routes"]}
    floors = [
        ("type", policy["task_types"][task["type"]]),
        ("difficulty", policy["difficulty_tier"][task["difficulty"]]),
        ("risk", policy["risk_tier"][task["risk"]]),
    ]
    required_index = max(tiers.index(tier) for _, tier in floors)
    decision["reasons"] += [f"{name}={task[name]} requires at least {tier}" for name, tier in floors]

    if not isinstance(attempts, (list, tuple)):
        return _blocked(decision, "invalid_history", "attempts must be a list")
    tried = set()
    exhausted = {item["quota_pool"] for item in routes.values() if item["quota"] == "exhausted"}
    for number, attempt in enumerate(attempts, 1):
        route_id = attempt.get("route_id") if isinstance(attempt, dict) else None
        outcome = attempt.get("outcome") if isinstance(attempt, dict) else None
        if not (_is_one_of(route_id, routes) and _is_one_of(outcome, OUTCOMES)):
            return _blocked(decision, "invalid_history", f"attempt {number}: unknown route or outcome")
        if outcome == "succeeded":
            return _blocked(decision, "already_succeeded")
        previous = routes[route_id]
        tried.add(route_id)
        # The next attempt never drops below the previous tier; only escalation raises it.
        step, effect = (1, "raise_tier") if outcome in ESCALATING else (0, "use_alternative")
        required_index = max(required_index, tiers.index(previous["tier"]) + step)
        if outcome == "quota_exhausted":
            exhausted.add(previous["quota_pool"])
        decision["escalations"].append(
            {"attempt": number, "route_id": route_id, "outcome": outcome, "effect": effect}
        )

    decision["attempt"] = len(attempts) + 1
    limit = min(policy["max_attempts"], task.get("max_attempts", policy["max_attempts"]))
    if len(attempts) >= limit:
        return _blocked(decision, "attempt_limit_reached", f"limit={limit}")
    if required_index >= len(tiers):
        return _blocked(decision, "no_higher_tier")
    required = tiers[required_index]
    decision["required_tier"] = required

    preference = policy["agent_preference"].get(task["type"], [])

    def priority(item):
        agent = item["agent"]
        position = preference.index(agent) if agent in preference else len(preference)
        return (position, tiers.index(item["tier"]), item["cost_rank"], item["id"])

    eligible = []
    for item in sorted(routes.values(), key=priority):
        reasons = _rejections(item, task, policy, required, tried, exhausted)
        if reasons:
            decision["rejected"].append({"route_id": item["id"], "reasons": reasons})
        else:
            eligible.append(item)
    if not eligible:
        return _blocked(decision, "no_eligible_route")

    chosen = eligible[0]
    decision["rejected"] += [
        {"route_id": item["id"], "reasons": ["lower_priority"]} for item in eligible[1:]
    ]
    decision["status"] = "selected"
    decision["selected"] = {
        "route_id": chosen["id"],
        "agent": chosen["agent"],
        "surface": chosen.get("surface"),
        "tier": chosen["tier"],
        "model_requested": chosen.get("model"),
        "model_effective": None,
        "quota": chosen["quota"],
        "catalog_evidence": chosen.get("evidence"),
    }
    decision["reasons"].append(
        f"selected {chosen['id']}: first eligible by agent preference, tier, cost_rank, id"
    )
    return decision
