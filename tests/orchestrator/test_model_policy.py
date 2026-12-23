import unittest
from dataclasses import replace
from unittest.mock import patch

from orchestrator.model_policy import CRITICAL_TRAITS, candidates
from orchestrator.policies import validate
from test_engine import Base, done, failing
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


class ApprovalBindingTests(Base):
    def test_a_different_model_or_effort_invalidates_the_approval(self):
        self.approved()
        with patch("orchestrator.engine.candidates", lambda spec, failures=0: tuple(
                replace(o, effort_requested="high") for o in candidates(spec, failures))):
            task = self.engine.dispatch("T-1")
        self.assertEqual((task.state, task.approval), ("awaiting_approval", None))
        self.assertEqual(self.calls(), (0, 0))

    def test_escalation_after_two_failures_asks_again(self):
        self.claude.reports = [done(1), done(2), done(3)]
        self.verifier.verdicts = [failing("a"), failing("b"), failing("c")]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "awaiting_approval")
        selection = self.engine.approval_request("T-1")["plan"]["selection"]
        self.assertEqual((selection["family"], selection["effort_requested"], selection["reason"]),
                         ("opus", "high", "2 failed attempts"))

    def test_effective_model_must_match_when_it_is_known(self):
        self.claude.reports = [done(model_effective="claude-other-1")]
        self.approved()
        task = self.engine.run("T-1")
        self.assertEqual((task.state, task.reason),
                         ("blocked", "model_effective differs from what was approved"))


if __name__ == "__main__":
    unittest.main()
