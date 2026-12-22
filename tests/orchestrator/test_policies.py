import unittest
from dataclasses import fields

from orchestrator.policies import validate
from orchestrator.task_spec import Budget, TaskSpec
from test_task_spec import task


class PolicyTests(unittest.TestCase):
    def check_blocked(self, **changes):
        self.assertTrue(validate(task(**changes), claude_available=True), changes)

    def test_missing_fields(self):
        for field in fields(TaskSpec):
            self.check_blocked(**{field.name: None})
        self.check_blocked(objective=" ")
        self.check_blocked(acceptance_criteria=())
        self.check_blocked(verification_commands=(" ",))

    def test_limits(self):
        for value in (True, 0, -1, 0.5):
            self.check_blocked(max_turns=value)
            self.check_blocked(timeout_seconds=value)
            self.check_blocked(prompt_version=value)

    def test_economics(self):
        for budget in (Budget(1), Budget(None), Budget(api_used_cents=True),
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
