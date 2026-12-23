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

    def test_failure_to_recovery_request_with_real_ledger_and_repair(self):
        """End-to-end offline: GitHub response -> ledger -> CLI -> repair request."""
        import datetime
        import hashlib
        import json
        from contextlib import redirect_stdout
        from io import StringIO

        task = "preflight-cli-1"
        manifest_bytes = (coordinator.TASKS / (task + ".json")).read_bytes()
        manifest = json.loads(manifest_bytes)
        digest = hashlib.sha256(manifest_bytes).hexdigest()
        now = datetime.datetime(2026, 12, 23, tzinfo=datetime.timezone.utc)
        event = {"pilot_id": task, "digest": digest, "run_id": 7,
                 "base_sha": manifest["spec"]["base_sha"], "comment_id": 1}
        log = "2026-12-23T00:00:00.0Z PILOT_EVENT " + json.dumps(event) + "\n"

        def read(path):
            if "/workflows/" in path:
                return json.dumps({"workflow_runs": [{
                    "id": 7, "status": "completed", "conclusion": "failure",
                    "display_title": f"orch attempt /dispatch {task} {digest}",
                }]})
            if path.endswith("/jobs?per_page=50"):
                return json.dumps({"jobs": [{"id": 8, "conclusion": "failure"}]})
            if path.endswith("/jobs/8/logs"):
                return log
            self.fail(f"unexpected GitHub request: {path}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tasks = root / "tasks"
            tasks.mkdir()
            (tasks / (task + ".json")).write_bytes(manifest_bytes)
            ledger_path, out = root / "ledger.json", root / "recovery"
            real_status, real_repair = coordinator.status, coordinator.repair

            def status(records):
                return real_status(records, tasks=tasks, read=read, today=now)

            def repair(task_id, records):
                return real_repair(task_id, records, tasks=tasks, now=now)

            args = ["--ledger", str(ledger_path), "recover", "--out", str(out)]
            with patch.object(coordinator, "status", side_effect=status), \
                 patch.object(coordinator, "repair", side_effect=repair), \
                 patch.object(coordinator, "run_command") as send:
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(coordinator.main(args), 0)
                actions = json.loads(stdout.getvalue())["recovery"]
                self.assertEqual(actions[0]["action"], "prepare_and_approve")
                self.assertEqual(json.loads(ledger_path.read_text())[0]["state"], "failed")
                request_path = out / (task + "-r1.json")
                request = json.loads(request_path.read_text())
                self.assertEqual(request["spec"]["task_id"], task + "-r1")
                self.assertEqual(request["spec"]["repository"], manifest["spec"]["repository"])
                self.assertEqual(request["limits"], manifest["limits"])
                before = request_path.read_bytes()
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(coordinator.main(args), 0)
                self.assertEqual(json.loads(stdout.getvalue())["recovery"], [])
                self.assertEqual(before, request_path.read_bytes())
                send.assert_not_called()
