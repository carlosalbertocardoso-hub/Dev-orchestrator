import unittest

from orchestrator.model_policy import CRITICAL_TRAITS, candidates
from orchestrator.policies import validate
from test_task_spec import task


def chosen(failures=0, **changes):
    first = candidates(task(**changes), failures)[0]
    return first.family, first.effort_requested


class SelectionTests(unittest.TestCase):
    def test_policy_table(self):
        low = dict(complexity="low", risk="low", traits=("mechanical",))
        cases = [
            (chosen(**low), ("haiku", "low")),
            (chosen(1, **low), ("sonnet", "medium")),  # it was not that mechanical
            (chosen(**dict(low, risk="medium")), ("sonnet", "medium")),
            (chosen(), ("sonnet", "medium")),
            (chosen(1), ("sonnet", "medium")),
            (chosen(complexity="high"), ("sonnet", "high")),
            (chosen(risk="high"), ("opus", "high")),
            (chosen(2), ("opus", "high")),
            (chosen(traits=("security",), xhigh_justification="Key rotation"), ("opus", "xhigh")),
            (chosen(xhigh_justification="Because"), ("sonnet", "medium")),  # not hard enough
        ]
        for number, (actual, expected) in enumerate(cases):
            self.assertEqual(actual, expected, number)
        for trait in CRITICAL_TRAITS:
            self.assertEqual(chosen(traits=(trait,)), ("opus", "high"))

    def test_fallback_never_leaves_claude(self):
        for changes in (dict(), dict(complexity="high"), dict(risk="critical"),
                        dict(complexity="low", traits=("mechanical",)),
                        dict(risk="high", xhigh_justification="x")):
            for failures in range(4):
                options = candidates(task(**changes), failures)
                self.assertEqual({o.agent for o in options}, {"claude-code"})
                self.assertTrue(all(o.fallback_from for o in options[1:]))
        self.assertEqual([(o.family, o.effort_requested) for o in candidates(task(risk="high"))],
                         [("opus", "high"), ("sonnet", "high")])

    def test_nothing_unobserved_is_filled_in(self):
        for option in candidates(task()) + candidates(task(task_type="review")):
            self.assertEqual((option.model_requested, option.model_effective, option.effort_effective,
                              option.quota, option.incremental_cost_cents), (None,) * 5)

    def test_review_stays_with_codex_under_hard_conditions(self):
        cases = (
            dict(traits=(), risk="critical", xhigh_justification="Key rotation"),
            dict(traits=("architecture",), risk="low"),
            dict(traits=("architecture", "concurrency", "permissions", "persistence", "provider-integration", "security"), risk="critical", xhigh_justification="Key rotation"),
            dict(traits=("concurrency", "persistence"), risk="high"),
            dict(traits=("permissions", "provider-integration"), risk="medium", xhigh_justification="Key rotation"),
            dict(traits=("security",), risk="low", xhigh_justification="Key rotation"),
        )
        for changes in cases:
            options = candidates(task(task_type="review", **changes), failures=2)
            self.assertEqual([(o.agent, o.family, o.effort_requested) for o in options],
                             [("codex", None, None)], changes)

    def test_traits_are_validated(self):
        self.assertEqual(validate(task(traits=("security",)), claude_available=True), ())
        for traits in (("fast",), ("mechanical", "security"), ["security"]):
            self.assertTrue(validate(task(traits=traits), claude_available=True))


if __name__ == "__main__":
    unittest.main()
