import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import orchestrator.quality_report as quality_report
from orchestrator import quality_gate

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODES = {"pass": 0, "fail": 1, "unknown": 3}


def make_data(status="pass"):
    return {
        "project": "demo",
        "task": "t-1",
        "source": "ci",
        "checks": [{"id": "unit", "required": True, "status": status}],
    }


class ReportTest(unittest.TestCase):
    def test_record_for_each_verdict(self):
        for status in CODES:
            with self.subTest(status=status):
                data = make_data(status)
                record = quality_report.report(data, NOW)
                self.assertEqual(
                    record,
                    {
                        "project": "demo",
                        "task": "t-1",
                        "source": "ci",
                        "timestamp": NOW.isoformat(),
                        "checks": data["checks"],
                        "result": quality_gate.verdict(data["checks"]),
                    },
                )
                self.assertEqual(record["result"]["verdict"], status)

    def test_rejected_data(self):
        missing = make_data()
        del missing["task"]
        cases = [None, [], missing, dict(make_data(), extra=1)]
        for key in ("project", "task", "source"):
            for value in ("", "  \t\n", None, 1):
                cases.append(dict(make_data(), **{key: value}))
        cases.append(dict(make_data(), checks=None))
        cases.append(dict(make_data(), checks=[{"id": "unit"}]))
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    quality_report.report(data, NOW)

    def test_rejected_time(self):
        for now in (datetime(2026, 1, 2), None, "2026-01-02T00:00:00+00:00"):
            with self.subTest(now=now):
                with self.assertRaises(ValueError):
                    quality_report.report(make_data(), now)


class CommandTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "data.json")

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = quality_report.main(args)
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, args):
        self.assertEqual(self.run_main(args), (2, "", "quality report refused\n"))

    def test_verdicts(self):
        for status, expected in CODES.items():
            with self.subTest(status=status):
                self.write(json.dumps(make_data(status)))
                code, out, err = self.run_main([self.path])
                self.assertEqual((code, err), (expected, ""))
                self.assertEqual(out.count("\n"), 1)
                record = json.loads(out)
                self.assertEqual(out, json.dumps(record, sort_keys=True) + "\n")
                self.assertEqual(record["result"]["verdict"], status)
                stamp = datetime.fromisoformat(record["timestamp"])
                self.assertEqual(stamp.utcoffset(), timedelta(0))

    def test_refused_input(self):
        duplicate = json.dumps(make_data())[:-1] + ', "task": "other"}'
        blank = json.dumps(dict(make_data(), task=" "))
        for text in ("", "{secret", "[]", duplicate, blank):
            with self.subTest(text=text):
                self.write(text)
                self.assert_refused([self.path])

    def test_unreadable_file_and_wrong_arguments(self):
        self.assert_refused([self.path])
        self.assert_refused([])
        self.assert_refused([self.path, self.path])

    def test_module_command(self):
        self.write(json.dumps(make_data("fail")))
        done = subprocess.run(
            [sys.executable, "-m", "orchestrator.quality_report", self.path],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        self.assertEqual(json.loads(done.stdout)["result"]["verdict"], "fail")


if __name__ == "__main__":
    unittest.main()
