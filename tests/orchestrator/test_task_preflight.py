import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

from orchestrator import task_preflight
from orchestrator.policies import validate
from orchestrator.prompt_compiler import Result, compile_prompt
from orchestrator.task_spec import Budget, ProviderCost, TaskSpec

SENTINEL = "SENTINEL-DO-NOT-ECHO"
ROOT = Path(__file__).resolve().parents[2]


def task(**changes):
    spec = TaskSpec(
        task_id="T-7", objective="Add tests", context="Issue 7",
        task_type="development", complexity="medium", risk="low", impact="local",
        repository="owner/repo", branch="feature/7", base_sha="a" * 40,
        allowed_paths=("src",), excluded_paths=("src/private",),
        restrictions=("no network",), permissions=("read", "write"),
        required_capabilities=("code",), acceptance_criteria=("All tests pass",),
        verification_commands=("python -m unittest",), max_turns=4, timeout_seconds=90,
        stop_conditions=("missing approval",), expected_result="Tests added",
        reversibility="reversible", max_iterations=3,
    )
    return replace(spec, **changes)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "task.json"

    def write(self, content):
        self.path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = task_preflight.main(list(argv))
            except SystemExit as exit_:
                code = exit_.code
        self.assertNotIn("Traceback", out.getvalue() + err.getvalue())
        self.assertNotIn(SENTINEL, out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def check(self, content, *flags):
        self.write(content)
        return self.run_main(*flags, str(self.path))

    def assert_unreadable(self, content):
        code, out, err = self.check(content, "--claude-available")
        self.assertEqual((code, out, err), (1, "", task_preflight.UNREADABLE + "\n"))

    def test_roundtrip_restores_types(self):
        spec = task(
            budget=Budget(api_used_cents=3, claude_subscription_units=5),
            provider_costs=(ProviderCost("anthropic", None, 7), ProviderCost("openai")),
            preferred_model="claude-test", traits=("security",))
        self.write(spec.serialize())
        loaded = task_preflight.read_task(self.path)
        self.assertEqual(loaded, spec)
        self.assertIs(type(loaded.budget), Budget)
        self.assertIs(type(loaded.allowed_paths), tuple)
        self.assertIs(type(loaded.provider_costs), tuple)
        self.assertTrue(all(type(c) is ProviderCost for c in loaded.provider_costs))

    def test_duplicate_keys(self):
        text = task().serialize()
        self.assert_unreadable(text.replace("{", '{"task_id":"%s",' % SENTINEL, 1))
        self.assert_unreadable(text.replace('"budget":{', '"budget":{"api_used_cents":null,'))

    def test_unknown_and_missing_fields(self):
        base = json.loads(task().serialize())
        for target in (lambda d: d, lambda d: d["budget"], lambda d: d["provider_costs"][0]):
            extra = json.loads(json.dumps(base))
            target(extra)[SENTINEL] = SENTINEL
            self.assert_unreadable(json.dumps(extra))
            for key in list(target(base)):
                with self.subTest(missing=key):
                    missing = json.loads(json.dumps(base))
                    del target(missing)[key]
                    self.assert_unreadable(json.dumps(missing))

    def test_wrong_types(self):
        changes = (
            ("task_id", 7), ("context", None), ("max_turns", True), ("max_turns", 4.0),
            ("max_turns", SENTINEL), ("allowed_paths", SENTINEL), ("allowed_paths", [1]),
            ("preferred_model", 1), ("budget", None), ("provider_costs", {}),
            ("provider_costs", [SENTINEL]),
            ("budget", {**vars(Budget()), "api_budget_cents": None}),
            ("budget", {**vars(Budget()), "api_used_cents": False}),
        )
        for name, value in changes:
            with self.subTest(name=name, value=value):
                data = json.loads(task().serialize())
                data[name] = value
                self.assert_unreadable(json.dumps(data))

    def test_non_finite_and_malformed(self):
        text = task().serialize()
        for number in ("NaN", "Infinity", "-Infinity", "1e999", "9" * 5000):
            with self.subTest(number=number[:10]):
                self.assert_unreadable(text.replace('"max_turns":4', '"max_turns":' + number))
        for content in ("", "[]", "null", SENTINEL, text + SENTINEL, "[" * 60000,
                        b"\xff" + SENTINEL.encode(), text.encode("utf-16")):
            with self.subTest(content=content[:10]):
                self.assert_unreadable(content)

    def test_size_limit(self):
        text = task().serialize()
        limit = task_preflight.MAX_INPUT_BYTES
        self.assertEqual(self.check(text.ljust(limit), "--claude-available")[0], 0)
        self.assert_unreadable(text.ljust(limit + 1))

    def test_missing_file_and_directory(self):
        for path in (self.path.with_name(SENTINEL), self.path.parent):
            code, out, _ = self.run_main("--claude-available", str(path))
            self.assertEqual((code, out), (1, ""))

    def test_usage_errors_do_not_echo(self):
        for argv in ((), ("--" + SENTINEL, "x"), ("x", SENTINEL), ("--claude", "x")):
            with self.subTest(argv=argv):
                code, out, err = self.run_main(*argv)
                self.assertEqual((code, out, err), (1, "", task_preflight.USAGE + "\n"))

    def test_success_is_deterministic(self):
        spec = task(objective=SENTINEL)
        first = self.check(spec.serialize(), "--claude-available")
        self.assertEqual(first, self.check(spec.serialize(), "--claude-available"))
        fingerprint = compile_prompt(spec, claude_available=True).fingerprint
        self.assertEqual(first, (0, "\n".join((
            "preflight only: dispatch not authorized",
            "fingerprint: " + fingerprint,
            "executor: claude-code",
            "reviewer: codex",
            "recipient: claude-code",
            "requested family: sonnet",
            "requested effort: medium",
        )) + "\n", ""))

    def test_review_has_no_requested_model(self):
        # validate only requires Claude availability for development tasks.
        spec = task(task_type="review", permissions=("read",))
        code, out, _ = self.check(spec.serialize())
        self.assertEqual(code, 0)
        self.assertIn("recipient: codex\n", out)
        self.assertIn("requested family: none\nrequested effort: none\n", out)

    def test_blocked_lists_every_validate_reason(self):
        cases = (
            (task(), False),
            (task(risk=SENTINEL, branch="-" + SENTINEL, base_sha=SENTINEL), True),
            (task(objective="", task_id="\ud800"), True),
        )
        for spec, available in cases:
            with self.subTest(spec=spec.task_id):
                errors = validate(spec, claude_available=available)
                self.assertTrue(errors)
                flags = ("--claude-available",) if available else ()
                code, out, _ = self.check(spec.serialize(), *flags)
                self.assertEqual(code, 2)
                self.assertEqual(out.splitlines(), [task_preflight.BLOCKED, *errors])

    def test_blocked_by_compiler(self):
        reason = "incomplete template or field coverage"
        blocked = Result(None, None, 0, (reason,))
        with mock.patch.object(task_preflight, "compile_prompt", return_value=blocked):
            code, out, _ = self.check(task().serialize(), "--claude-available")
        self.assertEqual((code, out.splitlines()), (2, [task_preflight.BLOCKED, reason]))

    def test_blocked_by_selection_or_failure(self):
        for name, behaviour in (("candidates", {"return_value": ()}),
                                ("compile_prompt", {"side_effect": OSError(SENTINEL)})):
            with self.subTest(name=name), mock.patch.object(task_preflight, name, **behaviour):
                code, out, _ = self.check(task().serialize(), "--claude-available")
                self.assertEqual(code, 2)
                self.assertNotIn(task_preflight.NOTICE, out)

    def test_module_command(self):
        self.write(task().serialize())
        command = [sys.executable, "-B", "-m", "orchestrator.task_preflight"]
        for flags, expected in ((["--claude-available"], 0), ([], 2)):
            done = subprocess.run(command + flags + [str(self.path)], cwd=ROOT,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stderr), (expected, ""))


if __name__ == "__main__":
    unittest.main()
