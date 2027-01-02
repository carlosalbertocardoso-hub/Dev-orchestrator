import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import load_catalog, route
from orchestrator.__main__ import main


def task(**overrides):
    base = {
        "id": "T-1",
        "type": "development",
        "difficulty": "medium",
        "risk": "low",
        "context": "small",
        "required_capabilities": ["code"],
        "acceptance_criteria": ["tests pass"],
    }
    return {**base, **overrides}


def validated_catalog():
    """Hypothetical catalog with every route validated, to exercise the policy."""
    catalog = load_catalog()
    for item in catalog["routes"]:
        item["status"] = "verified"
    return catalog


def entry(catalog, route_id):
    return next(item for item in catalog["routes"] if item["id"] == route_id)


def chosen(decision):
    return decision["selected"] and decision["selected"]["route_id"]


def rejected(decision, route_id):
    return next(r["reasons"] for r in decision["rejected"] if r["route_id"] == route_id)


def failed(route_id, outcome="tests_failed"):
    return {"route_id": route_id, "outcome": outcome}


class SelectionTests(unittest.TestCase):
    def test_different_tasks_get_different_justified_routes(self):
        cases = [
            (task(type="mechanical", difficulty="low"), "claude-code-light"),
            (task(), "claude-code-balanced"),
            (task(type="debugging", difficulty="high"), "claude-code-high"),
            (task(risk="critical"), "claude-code-high"),
            (task(type="review", required_capabilities=["review"]), "codex-review"),
            (task(type="research", required_capabilities=["research"]), "chatgpt-coordination"),
        ]
        catalog = validated_catalog()
        for item, expected in cases:
            with self.subTest(expected=expected, type=item["type"]):
                decision = route(item, catalog)
                self.assertEqual(chosen(decision), expected)
                self.assertTrue(decision["reasons"])

    def test_shipped_catalog_selects_only_validated_routes(self):
        self.assertEqual(chosen(route(task(), load_catalog())), "claude-code-balanced")
        review = task(type="review", required_capabilities=["review"])
        self.assertEqual(chosen(route(review, load_catalog())), "codex-review")
        decision = route(task(type="architecture"), load_catalog())
        self.assertEqual(decision["block_reason"], "no_eligible_route")
        self.assertIn("route_not_validated:partial", rejected(decision, "claude-code-high"))

    def test_decision_is_deterministic_and_independent_of_route_order(self):
        catalog, reversed_catalog = validated_catalog(), validated_catalog()
        reversed_catalog["routes"].reverse()
        self.assertEqual(route(task(), catalog), route(task(), reversed_catalog))

    def test_capability_and_context_are_enforced(self):
        catalog = load_catalog()
        for item in (task(required_capabilities=["gpu"]), task(context="large")):
            self.assertEqual(route(item, catalog)["block_reason"], "no_eligible_route")

    def test_model_name_comes_from_the_catalog(self):
        catalog = load_catalog()
        entry(catalog, "claude-code-balanced")["model"] = "another-model"
        self.assertEqual(route(task(), catalog)["selected"]["model_requested"], "another-model")


class SafetyTests(unittest.TestCase):
    def test_paid_or_unverified_cost_is_blocked(self):
        for cost, reason in (
            (0.01, "paid_route_blocked"),
            (None, "cost_unverified"),
            ("0", "cost_unverified"),
            (False, "cost_unverified"),
        ):
            with self.subTest(cost=cost):
                catalog = load_catalog()
                entry(catalog, "claude-code-balanced")["incremental_cost_eur"] = cost
                decision = route(task(), catalog)
                self.assertEqual(decision["status"], "blocked")
                self.assertIn(reason, rejected(decision, "claude-code-balanced"))

    def test_exhausted_quota_uses_validated_alternative_or_blocks(self):
        catalog = validated_catalog()
        entry(catalog, "claude-code-balanced")["quota"] = "exhausted"
        self.assertEqual(chosen(route(task(), catalog)), "codex-cloud-dev")
        entry(catalog, "codex-cloud-dev")["status"] = "partial"
        self.assertEqual(route(task(), catalog)["status"], "blocked")

    def test_reported_quota_exhaustion_discards_the_whole_pool(self):
        attempts = [failed("claude-code-balanced", "quota_exhausted")]
        decision = route(task(), validated_catalog(), attempts)
        self.assertEqual(chosen(decision), "codex-cloud-dev")
        self.assertIn("quota_exhausted", rejected(decision, "claude-code-high"))

    def test_unknown_quota_blocks_unless_policy_allows_it(self):
        catalog = load_catalog()
        del catalog["policy"]["allow_unknown_quota"]
        self.assertIn("quota_unknown", rejected(route(task(), catalog), "claude-code-balanced"))

    def test_unavailable_model(self):
        catalog = load_catalog()
        entry(catalog, "claude-code-balanced")["available"] = False
        decision = route(task(), catalog)
        self.assertEqual(decision["status"], "blocked")
        self.assertIn("model_unavailable", rejected(decision, "claude-code-balanced"))

    def test_invalid_inputs_block_instead_of_crashing(self):
        catalog = load_catalog()
        for item in (None, {}, task(type="unknown"), task(risk=["low"]),
                     task(acceptance_criteria=[]), task(max_attempts=True)):
            with self.subTest(item=item):
                self.assertEqual(route(item, catalog)["block_reason"], "invalid_task")
        for attempts in (None, ["x"], [failed("missing")], [failed("codex-review", "other")]):
            with self.subTest(attempts=attempts):
                self.assertEqual(route(task(), catalog, attempts)["block_reason"], "invalid_history")
        catalog["routes"].append(dict(catalog["routes"][0]))
        self.assertEqual(route(task(), catalog)["block_reason"], "invalid_catalog")

    def test_duplicate_tier_names_invalidate_the_catalog(self):
        catalog = load_catalog()
        catalog["policy"]["tiers"] = ["light", "balanced", "balanced", "high"]
        decision = route(task(), catalog, [failed("claude-code-balanced")])
        self.assertEqual(decision["block_reason"], "invalid_catalog")
        self.assertIn("policy.tiers must not contain duplicates", decision["reasons"])


class EscalationTests(unittest.TestCase):
    def test_failure_raises_the_tier(self):
        for outcome in ("tests_failed", "insufficient_quality", "complexity_detected"):
            with self.subTest(outcome=outcome):
                attempts = [failed("claude-code-balanced", outcome)]
                decision = route(task(), validated_catalog(), attempts)
                self.assertEqual(chosen(decision), "claude-code-high")
                self.assertEqual(decision["escalations"][0]["effect"], "raise_tier")

    def test_rerouting_never_drops_below_the_previous_tier(self):
        for outcome in ("model_unavailable", "quota_exhausted"):
            with self.subTest(outcome=outcome):
                catalog = validated_catalog()
                entry(catalog, "claude-code-balanced")["available"] = False
                self.assertEqual(chosen(route(task(), catalog)), "claude-code-high")
                attempts = [failed("claude-code-high", outcome)]
                decision = route(task(), catalog, attempts)
                self.assertEqual(decision["required_tier"], "high")
                self.assertEqual(decision["block_reason"], "no_eligible_route")
                self.assertIn("insufficient_tier", rejected(decision, "codex-cloud-dev"))
                self.assertEqual(decision["escalations"][0]["effect"], "use_alternative")

    def test_rerouting_uses_an_alternative_at_the_previous_tier(self):
        for outcome in ("model_unavailable", "quota_exhausted"):
            with self.subTest(outcome=outcome):
                catalog = validated_catalog()
                alternative = {
                    **entry(catalog, "codex-cloud-dev"),
                    "id": "codex-cloud-high",
                    "tier": "high",
                }
                catalog["routes"].append(alternative)
                attempts = [failed("claude-code-high", outcome)]
                decision = route(task(), catalog, attempts)
                self.assertEqual(chosen(decision), "codex-cloud-high")
                self.assertEqual(decision["required_tier"], "high")

    def test_top_tier_failure_blocks(self):
        decision = route(task(), validated_catalog(), [failed("claude-code-high")])
        self.assertEqual(decision["block_reason"], "no_higher_tier")

    def test_attempt_limit_cannot_be_raised_by_the_task(self):
        attempts = [failed("claude-code-balanced", "model_unavailable")] * 3
        decision = route(task(max_attempts=99), validated_catalog(), attempts)
        self.assertEqual(decision["block_reason"], "attempt_limit_reached")
        decision = route(task(max_attempts=1), validated_catalog(), attempts[:1])
        self.assertEqual(decision["block_reason"], "attempt_limit_reached")

    def test_success_is_not_retried(self):
        attempts = [failed("claude-code-balanced", "succeeded")]
        decision = route(task(), load_catalog(), attempts)
        self.assertEqual(decision["block_reason"], "already_succeeded")


class TraceTests(unittest.TestCase):
    def test_trace_is_json_with_no_invented_metrics(self):
        decision = json.loads(json.dumps(route(task(), load_catalog())))
        self.assertTrue(decision["dry_run"])
        self.assertFalse(decision["dispatched"])
        self.assertIsNone(decision["result"])
        self.assertIsNone(decision["selected"]["model_effective"])
        self.assertEqual(set(decision["metrics"].values()), {None})

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "task.json")
            for item, code in ((task(), 0), (task(type="architecture"), 2)):
                path.write_text(json.dumps(item), encoding="utf-8")
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(main([str(path)]), code)
                self.assertEqual(json.loads(output.getvalue())["task_id"], "T-1")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(Path(folder, "missing.json"))]), 1)


class CatalogShapeTests(unittest.TestCase):
    def refused(self, change):
        catalog = validated_catalog()
        change(catalog)
        self.assertEqual(route(task(), catalog)["block_reason"], "invalid_catalog")

    def test_a_policy_with_the_wrong_types_is_refused(self):
        self.refused(lambda c: c["policy"].update(tiers=[1, 2]))
        self.refused(lambda c: c["policy"].update(context_levels=[]))
        self.refused(lambda c: c["policy"].update(max_attempts=0))
        self.refused(lambda c: c["policy"].update(task_types=["development"]))
        self.refused(lambda c: c["policy"].update(agent_preference=["codex"]))
        self.refused(lambda c: c["policy"].update(agent_preference={"development": [1]}))
        self.refused(lambda c: c["routes"][0].update(agent=""))
        self.refused(lambda c: c["routes"][0].update(quota_pool=7))

    def test_one_attempt_is_a_valid_maximum(self):
        catalog = validated_catalog()
        catalog["policy"]["max_attempts"] = 1
        self.assertIsNotNone(chosen(route(task(), catalog)))

    def test_the_trace_numbers_attempts_and_says_why_the_others_lost(self):
        decision = route(task(), validated_catalog(), [failed("claude-code-balanced")])
        self.assertEqual((decision["schema_version"], decision["attempt"]), (1, 2))
        self.assertEqual([e["attempt"] for e in decision["escalations"]], [1])
        first = route(task(), validated_catalog())
        losers = [r for r in first["rejected"] if r["reasons"] == ["lower_priority"]]
        self.assertTrue(losers)
        self.assertNotIn(chosen(first), [r["route_id"] for r in losers])


if __name__ == "__main__":
    unittest.main()
