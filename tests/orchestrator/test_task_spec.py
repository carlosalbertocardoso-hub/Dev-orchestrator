import json
import unittest
from dataclasses import FrozenInstanceError, replace

from orchestrator.task_spec import Budget, TaskSpec


def task(**changes):
    spec = TaskSpec(
        task_id="T-7", objective="Añadir pruebas", context="Issue 7",
        task_type="development", complexity="medium", risk="low", impact="local",
        repository="owner/repo", branch="feature/7", base_sha="a" * 40,
        allowed_paths=("src",), excluded_paths=("src/private",),
        restrictions=("no network",), permissions=("read", "write"),
        required_capabilities=("code",), acceptance_criteria=("All tests pass",),
        verification_commands=("python -m unittest",), max_turns=4, timeout_seconds=90,
        stop_conditions=("missing approval",), expected_result="Tests added and passing",
        reversibility="reversible", max_iterations=3,
    )
    return replace(spec, **changes)


class TaskSpecTests(unittest.TestCase):
    def test_frozen(self):
        with self.assertRaises(FrozenInstanceError):
            task().task_id = "other"

    def test_reproducible(self):
        self.assertEqual(task().serialize(), task().serialize())
        self.assertEqual(json.loads(task().serialize())["task_id"], "T-7")

    def test_unknown_costs(self):
        budget = json.loads(task().serialize())["budget"]
        self.assertEqual(budget.pop("api_budget_cents"), 0)
        self.assertTrue(all(value is None for value in budget.values()))

    def test_completion_defaults(self):
        data = json.loads(task().serialize())
        self.assertEqual((data["artifact_references"], data["preferred_model"],
                          data["fallback_policy"]), ([], None, "block"))
        self.assertEqual(data["provider_costs"], [
            {"provider": name, "estimated_cents": None, "actual_cents": None}
            for name in ("anthropic", "openai")
        ])

    def test_distinct_usage(self):
        usage = Budget(api_used_cents=0, claude_subscription_units=5,
                       chatgpt_codex_subscription_units=3, additional_usage_cents=1)
        self.assertEqual(json.loads(task(budget=usage).serialize())["budget"], vars(usage))
