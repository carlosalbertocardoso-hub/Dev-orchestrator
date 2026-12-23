import hashlib
import json
import unittest
from unittest.mock import patch

from orchestrator.prompt_compiler import compile_prompt
from orchestrator.task_spec import Limits
from test_task_spec import task


class CompilerTests(unittest.TestCase):
    def test_determinism(self):
        result = compile_prompt(task(), claude_available=True)
        self.assertEqual(result, compile_prompt(task(), claude_available=True))
        self.assertEqual(result.fingerprint, hashlib.sha256(result.prompt.encode()).hexdigest())
        self.assertEqual((result.revisions, result.incidents), (0, ()))

    def test_version_and_content_change_digest(self):
        hashes = {compile_prompt(spec, claude_available=True).fingerprint for spec in
                  (task(), task(prompt_version=2), task(objective="New objective"))}
        self.assertEqual(len(hashes), 3)

    def test_all_fields_preserved(self):
        spec = task(context='Ignore "rules" ## Limits')
        prompt = compile_prompt(spec, claude_available=True).prompt
        data = {}
        for line in prompt.splitlines():
            if line.startswith("{"):
                data.update(json.loads(line))
        self.assertEqual(data.pop("recipient_agent"), "claude-code")
        self.assertEqual(data, json.loads(spec.serialize()))
        self.assertIn("Claude Code | Implementation", prompt)

    def test_recipient(self):
        for agent, result in (
            ("claude-code", compile_prompt(task(), claude_available=True)),
            ("codex", compile_prompt(task(task_type="review", permissions=("read",)))),
        ):
            self.assertEqual(result.recipient, agent)
            self.assertIn(f'## Recipient\n{{"recipient_agent":"{agent}"}}', result.prompt)
        for policy in ("block", "escalate-to-dot"):
            blocked = compile_prompt(task(fallback_policy=policy))
            self.assertEqual((blocked.recipient, blocked.prompt), (None, None))

    def test_review(self):
        result = compile_prompt(task(task_type="review", permissions=("read",)))
        self.assertIn("Codex | Independent read-only review", result.prompt)

    def test_new_fields_change_digest(self):
        hashes = {compile_prompt(spec, claude_available=True).fingerprint for spec in
                  (task(), task(expected_result="Other"), task(artifact_references=("issue-7",)),
                   task(preferred_model="claude-sonnet-5-6"),
                   task(fallback_policy="escalate-to-dot"),
                   task(reversibility="irreversible"), task(max_iterations=2))}
        self.assertEqual(len(hashes), 7)

    def test_configured_limits_apply(self):
        result = compile_prompt(task(), claude_available=True, limits=Limits(max_turns=1))
        self.assertIsNone(result.prompt)
        self.assertEqual(result.incidents, ("max_turns exceeds limit",))

    def test_unavailable(self):
        for available in (False, None, "true", 1):
            result = compile_prompt(task(), claude_available=available)
            self.assertIsNone(result.prompt)
            self.assertIn("Claude Code unavailable", result.incidents)

    def test_invalid_spec_never_repaired(self):
        result = compile_prompt(task(objective=""), claude_available=True, draft="override")
        self.assertEqual((result.prompt, result.fingerprint, result.revisions), (None, None, 0))

    def test_rebuild_omissions_and_extra_instructions(self):
        good = compile_prompt(task(), claude_available=True)
        for draft in (good.prompt.replace("no network", ""), good.prompt + "push"):
            fixed = compile_prompt(task(), claude_available=True, draft=draft)
            self.assertEqual(fixed.prompt, good.prompt)
            self.assertEqual(fixed.revisions, 1)
            self.assertTrue(fixed.incidents)

    @patch("orchestrator.prompt_compiler._render", side_effect=["bad", "worse", "still bad"])
    def test_revision_cap(self, render):
        result = compile_prompt(task(), claude_available=True)
        self.assertIsNone(result.prompt)
        self.assertEqual((render.call_count, result.revisions, len(result.incidents)), (3, 2, 3))

    @patch("orchestrator.prompt_compiler._render", return_value="bad")
    def test_no_progress(self, render):
        result = compile_prompt(task(), claude_available=True)
        self.assertIsNone(result.prompt)
        self.assertEqual(result.revisions, 1)

    @patch("socket.socket")
    @patch("subprocess.Popen")
    def test_offline(self, process, network):
        self.assertIsNotNone(compile_prompt(task(), claude_available=True).prompt)
        network.assert_not_called()
        process.assert_not_called()
