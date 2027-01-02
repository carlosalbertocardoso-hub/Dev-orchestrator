import unittest
from dataclasses import fields

from orchestrator.policies import TRAITS, validate
from orchestrator.task_spec import Budget, Limits, ProviderCost, TaskSpec
from test_task_spec import task


class PolicyTests(unittest.TestCase):
    def check_blocked(self, **changes):
        self.assertTrue(validate(task(**changes), claude_available=True), changes)

    def test_missing_fields(self):
        for field in fields(TaskSpec):
            if field.name not in ("preferred_model", "xhigh_justification"):  # optional
                self.check_blocked(**{field.name: None})
        self.check_blocked(expected_result=" ")
        self.check_blocked(objective=" ")
        self.check_blocked(acceptance_criteria=())
        self.check_blocked(verification_commands=(" ",))

    def test_limits(self):
        for value in (True, 0, -1, 0.5):
            self.check_blocked(max_turns=value)
            self.check_blocked(timeout_seconds=value)
            self.check_blocked(prompt_version=value)

    def test_economics(self):
        for budget in (Budget(1), Budget(None), Budget(api_used_cents=True), Budget(api_used_cents=-1),
                       Budget(claude_subscription_units=-1), Budget(additional_usage_cents=1)):
            self.check_blocked(budget=budget)

    def test_paths(self):
        for path in ("/etc", "src/../file", "src//x", ".git/config", "C:\\file", ".", "*"):
            self.check_blocked(allowed_paths=(path,))
            self.check_blocked(excluded_paths=(path,))

    def test_exclusion_precedence(self):
        self.check_blocked(allowed_paths=("src/private/key",))
        self.check_blocked(allowed_paths=("src/private",))
        self.assertFalse(validate(task(allowed_paths=("src/private2",)), claude_available=True))

    def test_permissions(self):
        self.check_blocked(permissions=("read",))
        self.check_blocked(permissions=("read", "write", "push"))
        self.check_blocked(restrictions=("write",))
        self.check_blocked(task_type="review")
        self.check_blocked(task_type="review", permissions=("read",), required_capabilities=("write",))

    def test_conflicting_capabilities(self):
        self.check_blocked(restrictions=("Read-only",))
        self.check_blocked(required_capabilities=("deploy",))

    def test_roles(self):
        self.check_blocked(executor="codex")
        self.check_blocked(reviewer="claude-code")
        self.check_blocked(coordinator="codex")

    def test_metadata(self):
        for key, value in dict(repository="../repo", branch="bad..name", base_sha="abc",
                               task_type="../review", risk="?", complexity="huge").items():
            self.check_blocked(**{key: value})

    def test_review_write_message(self):
        spec = task(task_type="review", permissions=("read",), required_capabilities=("write",))
        self.assertEqual(validate(spec), ("review is read-only; write is not allowed",))

    def test_ceilings(self):
        self.assertEqual(validate(task(max_turns=50, timeout_seconds=14_400),
                                  claude_available=True), ())
        for name, value in (("max_turns", 51), ("timeout_seconds", 14_401)):
            self.assertEqual(validate(task(**{name: value}), claude_available=True),
                             (name + " exceeds limit",))

    def test_configured_limits(self):
        lower = Limits(max_turns=4, timeout_seconds=90)
        self.assertEqual(validate(task(), claude_available=True, limits=lower), ())
        for limits in (Limits(max_turns=3), Limits(timeout_seconds=89)):
            self.assertTrue(validate(task(), claude_available=True, limits=limits))
        for value in (True, 0, -1, 0.5, None):
            for limits in (Limits(max_turns=value), Limits(timeout_seconds=value)):
                self.assertEqual(validate(task(), limits=limits), ("invalid limits",))
        for limits in (None, Limits(max_turns=51), Limits(timeout_seconds=14_401)):
            self.assertEqual(validate(task(), limits=limits), ("invalid limits",))

    def test_no_agent_substitution(self):
        for task_type, permissions in (("development", ("read", "write")), ("review", ("read",))):
            for roles in (dict(executor="codex"), dict(reviewer="claude-code"),
                          dict(executor="codex", reviewer="claude-code")):
                self.check_blocked(task_type=task_type, permissions=permissions, **roles)
        for policy in ("substitute", "codex", "auto", ""):
            self.check_blocked(fallback_policy=policy)
        self.assertEqual(validate(task(fallback_policy="escalate-to-dot"), claude_available=True), ())
        # No fallback policy lifts the availability requirement.
        for policy in ("block", "escalate-to-dot"):
            self.assertIn("Claude Code unavailable", validate(task(fallback_policy=policy)))

    def test_preferred_model(self):
        review = dict(task_type="review", permissions=("read",))
        self.assertEqual(validate(task(preferred_model="claude-sonnet-5-6"), claude_available=True), ())
        self.assertEqual(validate(task(preferred_model="gpt-example", **review)), ())
        for model in ("gpt-example", "codex-example", "", 1):
            self.check_blocked(preferred_model=model)
        self.check_blocked(preferred_model="claude-sonnet-5-6", **review)

    def test_provider_costs(self):
        zero = (ProviderCost("anthropic", 0, 0), ProviderCost("openai"))
        self.assertEqual(validate(task(provider_costs=zero), claude_available=True), ())
        other = ProviderCost("openai")
        for costs in ((), (other,), (other, other), (ProviderCost("other"), other)):
            self.check_blocked(provider_costs=costs)
        self.check_blocked(provider_costs=(ProviderCost("anthropic", estimated_cents=1), other))
        for value in (-1, True, 0.5):
            self.check_blocked(provider_costs=(ProviderCost("anthropic", estimated_cents=value), other))
            self.check_blocked(provider_costs=(ProviderCost("anthropic", actual_cents=value), other))

    def test_artifact_references(self):
        self.assertEqual(validate(task(artifact_references=("issue-7",)), claude_available=True), ())
        for value in ((" ",), ["issue-7"], ("a\nb",)):
            self.check_blocked(artifact_references=value)

    def test_reversibility(self):
        for value in ("reversible", "partially-reversible", "irreversible"):
            self.assertEqual(validate(task(reversibility=value), claude_available=True), ())
        for value in ("unknown", "Reversible", "", None):
            self.check_blocked(reversibility=value)

    def test_iteration_limit(self):
        for value in (True, 0, -1, 0.5, 4):
            self.check_blocked(max_iterations=value)
            self.assertEqual(validate(task(), limits=Limits(max_iterations=value)), ("invalid limits",))
        self.assertEqual(validate(task(), claude_available=True, limits=Limits(max_iterations=2)),
                         ("max_iterations exceeds limit",))

    def test_past_costs_are_history_not_authorization(self):
        spent = (ProviderCost("anthropic", actual_cents=7), ProviderCost("openai"))
        history = dict(provider_costs=spent, budget=Budget(api_used_cents=7))
        self.assertEqual(validate(task(**history), claude_available=True), ())
        for budget in (Budget(7, api_used_cents=7), Budget(api_used_cents=7, additional_usage_cents=1)):
            self.check_blocked(provider_costs=spent, budget=budget)

    def test_multiline_context_only(self):
        spec = task(context="Line one\n\n\t- item\r\nLine two")
        self.assertEqual(validate(spec, claude_available=True), ())
        for value in ("a\x00b", "a\x1b[2Jb", "a\rb", "a\u2028b", "a\u202eb", "\n\t"):
            self.check_blocked(context=value)
        for changes in (dict(task_id="a\nb"), dict(branch="a\nb"), dict(repository="owner/repo\n"),
                        dict(allowed_paths=("src\n",)), dict(objective="a\nb")):
            self.check_blocked(**changes)


class BoundaryTests(unittest.TestCase):
    """Limits that a deliberate error could move without any other test noticing."""

    BIG = 2**63 - 1

    def errors(self, limits=Limits(), **changes):
        return validate(task(**changes), claude_available=True, limits=limits)

    def test_the_smallest_limits_are_valid(self):
        self.assertEqual(self.errors(limits=Limits(1, 1, 1), max_turns=1, timeout_seconds=1, max_iterations=1), ())
        self.assertEqual(self.errors(prompt_version=1), ())

    def test_the_largest_integer_is_the_last_one_accepted(self):
        self.assertEqual(self.errors(prompt_version=self.BIG), ())
        self.assertEqual(self.errors(prompt_version=self.BIG + 1), ("invalid prompt_version",))
        for amount, invalid in ((0, False), (self.BIG, False), (self.BIG + 1, True)):
            costs = tuple(ProviderCost(c.provider, amount, amount) for c in task().provider_costs)
            self.assertEqual("invalid provider_costs" in self.errors(provider_costs=costs), invalid, amount)
        for amount, expected in ((0, ()), (self.BIG, ()), (self.BIG + 1, ("invalid budget",))):
            self.assertEqual(self.errors(budget=Budget(claude_subscription_units=amount)), expected, amount)

    def test_traits(self):
        self.assertEqual(self.errors(traits=("mechanical",)), ())
        self.assertIn("invalid traits", self.errors(traits=("made-up",)))
        other = sorted(TRAITS - {"mechanical"})
        self.assertEqual(self.errors(traits=tuple(other[:2])), ())
        self.assertIn("invalid traits", self.errors(traits=("mechanical", other[0])))

    def test_repository_and_branch_parts(self):
        self.assertIn("invalid repository", self.errors(repository="owner/.git"))
        for branch in ("feature/.hidden", "feature/x.lock", "x.lock/y"):
            self.assertIn("invalid branch", self.errors(branch=branch), branch)
