import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import orchestrator.quality_gate

verdict = orchestrator.quality_gate.verdict
ROOT = Path(orchestrator.quality_gate.__file__).resolve().parents[1]


def check(check_id, status, required=True):
    return {"id": check_id, "required": required, "status": status}


class VerdictTests(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(
            verdict([check("a", "pass")]),
            {"verdict": "pass", "failed": [], "unknown": [], "advisory": []},
        )

    def test_fail_outranks_unknown_and_ids_are_sorted(self):
        result = verdict([
            check("d", "unknown"), check("c", "fail"),
            check("b", "unknown"), check("a", "fail"),
        ])
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["failed"], ["a", "c"])
        self.assertEqual(result["unknown"], ["b", "d"])

    def test_required_unknown(self):
        result = verdict([check("a", "pass"), check("b", "unknown")])
        self.assertEqual(result["verdict"], "unknown")
        self.assertEqual(result["unknown"], ["b"])

    def test_no_required_check_is_unknown(self):
        for checks in ([], [check("a", "pass", False)]):
            with self.subTest(checks=checks):
                self.assertEqual(verdict(checks)["verdict"], "unknown")

    def test_advisory_never_changes_verdict(self):
        result = verdict([
            check("r", "pass"), check("z", "fail", False),
            check("y", "unknown", False), check("x", "pass", False),
        ])
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["advisory"], ["y", "z"])

    def test_rejected_inputs(self):
        good = check("a", "pass")
        cases = [
            None, {}, (good,), "[]", [None], [[]],
            [{"id": "a", "required": True}],
            [dict(good, extra=1)],
            [check("", "pass")],
            [check(1, "pass")],
            [check("a", "pass", 1)],
            [check("a", "PASS")],
            [check("a", [])],
            [good, check("a", "fail", False)],
        ]
        for checks in cases:
            with self.subTest(checks=checks):
                with self.assertRaises(ValueError):
                    verdict(checks)


class CommandTests(unittest.TestCase):
    def run_gate(self, content):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checks.json"
            if content is not None:
                path.write_bytes(content)
            return subprocess.run(
                [sys.executable, "-B", "-m", "orchestrator.quality_gate", str(path)],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )

    def test_verdict_exit_codes_and_output(self):
        for status, code in (("pass", 0), ("fail", 1), ("unknown", 3)):
            with self.subTest(status=status):
                checks = [check("a", status)]
                done = self.run_gate(json.dumps(checks).encode())
                self.assertEqual(done.returncode, code)
                self.assertEqual(
                    done.stdout,
                    json.dumps(verdict(checks), sort_keys=True) + "\n",
                )
                self.assertEqual(done.stderr, "")

    def test_refused_input(self):
        cases = {
            "missing file": None,
            "not json": b"secret-marker",
            "not utf-8": b"\xff\xfe",
            "not a list": b"{}",
            "too deep": b"[" * 100000,
            "duplicate key": (
                b'[{"id":"a","required":true,'
                b'"status":"fail","status":"pass"}]'
            ),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                done = self.run_gate(content)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertEqual(done.stderr, "quality gate refused\n")


if __name__ == "__main__":
    unittest.main()
