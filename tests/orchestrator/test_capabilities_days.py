import contextlib
import datetime
import io
import unittest

from orchestrator import capabilities

TODAY = datetime.date(2026, 1, 31)
ENTRIES = {
    "never": {"last_verified": None},
    "old": {"last_verified": "2026-01-01"},
    "yesterday": {"last_verified": "2026-01-30"},
    "today": {"last_verified": "2026-01-31"},
}


class StaleDaysTest(unittest.TestCase):
    def test_negative_days_raise(self):
        with self.assertRaises(ValueError):
            capabilities.stale(ENTRIES, TODAY, -1)

    def test_zero_days(self):
        self.assertEqual(capabilities.stale(ENTRIES, TODAY, 0), ["never", "old", "yesterday"])

    def test_positive_days(self):
        self.assertEqual(capabilities.stale(ENTRIES, TODAY, 7), ["never", "old"])

    def test_main_rejects_negative_days(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                capabilities.main(["--stale-days", "-1"])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("error:", stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
