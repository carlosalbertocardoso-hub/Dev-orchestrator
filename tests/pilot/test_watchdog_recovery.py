import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".github/pilot"))
import coordinator

class RecoveryTests(unittest.TestCase):
    def test_recovery_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(coordinator, "repair", return_value={"spec":{"task_id":"a-r1"}}):
            rows = [{"task_id":"a","state":"failed"}]
            self.assertEqual(len(coordinator.recover_failed([], rows, Path(tmp))["recovery"]), 1)
            self.assertEqual(coordinator.recover_failed([], rows, Path(tmp))["recovery"], [])
    def test_live_never_retried(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(coordinator, "repair") as repair:
            coordinator.recover_failed([], [{"task_id":"a","state":"failed","watchdog_alerts":[{}]}], Path(tmp))
            repair.assert_not_called()
    def test_escalation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(coordinator, "repair", side_effect=ValueError("repair_budget_exhausted")):
            result = coordinator.recover_failed([], [{"task_id":"a-r2","state":"failed"}], Path(tmp))
            self.assertEqual(result["recovery"][0]["action"], "escalate")

    def test_fresh_active_run_blocks_failed_record_recovery(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(coordinator, "repair") as repair:
            rows = [{"task_id":"a","state":"failed","watchdog_alerts":[],"active_run_ids":[123]}]
            self.assertEqual(coordinator.recover_failed([], rows, Path(tmp))["recovery"], [])
            repair.assert_not_called()
