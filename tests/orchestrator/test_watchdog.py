import unittest
from datetime import datetime, timezone
from orchestrator.watchdog import classify

class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 23, 17, tzinfo=timezone.utc)
        self.run = {"id": 42, "status": "in_progress", "updated_at": "2026-12-23T16:00:00Z"}

    def test_stale(self):
        self.assertEqual(classify(self.run, self.now)["action"], "reconcile_run")

    def test_fresh(self):
        self.assertIsNone(classify(dict(self.run, updated_at="2026-12-23T16:59:00Z"), self.now))

    def test_completed(self):
        self.assertIsNone(classify(dict(self.run, status="completed"), self.now))

    def test_unknown_timestamp(self):
        self.assertEqual(classify(dict(self.run, updated_at=None), self.now)["reason"], "unknown_timestamp")

    def test_invalid_timeout(self):
        with self.assertRaises(ValueError):
            classify(self.run, self.now, timeout_seconds=0)
