"""Authorized-profile selection. Pure: it only says what may be requested."""

import re

from .model_policy import CRITICAL_TRAITS, candidates
from .router import route

REPAIR = re.compile(r"-r([0-9]+)$")  # the names that `coordinator.repair` gives
UNPROVEN = "route_not_validated:partial"
FAMILIES, EFFORTS = ("haiku", "sonnet", "opus"), ("low", "medium", "high", "xhigh")


def _weaker(choice, preferred):
    """True when a fallback asks for less than the policy preferred: a lower model, or less effort on the same one."""
    def rank(item):
        return FAMILIES.index(item.family), EFFORTS.index(item.effort_requested)

    return choice.family is not None and rank(choice) < rank(preferred)


def select(spec, catalog, context="small", quota=None):
    """The first policy candidate with an authorized profile. Never changes agent.

    ``model_policy`` says what the task needs; the catalog says what is accredited.
    Hard work and repairs may use the strongest profile before a run accredits it: the owner decided it on 2026-12-26,
    the answer passes the same checks, and that is how it gets accredited. No other unproven profile may be used.
    Returns (selection or None, rejections).
    """
    repair = REPAIR.search(spec.task_id)
    decision = route({"id": spec.task_id, "type": spec.task_type, "difficulty": spec.complexity,
                      "risk": spec.risk, "context": context,
                      "required_capabilities": list(spec.required_capabilities),
                      "acceptance_criteria": list(spec.acceptance_criteria)}, catalog)
    routes = {item["id"]: item for item in catalog["routes"]}
    # Critical work keeps waiting for an accredited profile: the owner's decision was about hard work, not dangerous work.
    hard = repair or (spec.complexity == "high" and spec.risk not in ("high", "critical")
                      and not CRITICAL_TRAITS.intersection(spec.traits))
    rejected = []
    options = candidates(spec, int(repair[1]) if repair else 0)
    for choice in options:
        wanted = [choice.family, choice.effort_requested]
        # No fallback_policy allows asking for less: "block" refuses and "escalate-to-dot" leaves it to the coordinator.
        if _weaker(choice, options[0]):
            rejected.append({"candidate": "/".join(filter(None, (choice.agent, *wanted))),
                             "reasons": ["fallback_blocked:" + spec.fallback_policy]})
            continue
        for item in routes.values():
            profile = item.get("profile", {})
            if item["agent"] != choice.agent or [profile.get("family"), profile.get("effort")] != wanted:
                continue
            reasons = next((r["reasons"] for r in decision["rejected"] if r["route_id"] == item["id"]), [])
            reasons = [r for r in reasons if r != "lower_priority"]
            if choice.family is None:  # a GitHub review has no model or effort to raise
                reasons = [r for r in reasons if r != "insufficient_tier"]
            if wanted == ["opus", "high"] and hard:
                reasons = [r for r in reasons if r != UNPROVEN]
            state = quota or item["quota"]
            if state == "exhausted":
                reasons.append("quota_exhausted")
            if spec.preferred_model not in (None, item["model"]):
                reasons.append("preferred_model_not_authorized")
            if reasons:
                rejected.append({"route_id": item["id"], "reasons": reasons})
                continue
            return {
                "agent": choice.agent, "route_id": item["id"], "surface": item["surface"],
                "reason": choice.reason, "fallback_from": choice.fallback_from,
                "requested": {"model": item["model"], "effort": choice.effort_requested},
                "effective": {"model": None, "effort": None},
                "availability": item["status"], "evidence": item["evidence"],
                "evidence_run": item.get("evidence_run"), "context": context,
                "quota": state, "incremental_cost_eur": item["incremental_cost_eur"],
            }, rejected
        rejected.append({"candidate": "/".join(filter(None, (choice.agent, *wanted))),
                         "reasons": ["no_eligible_profile"]})
    return None, rejected
