"""Reproductions of the five review findings on the Phase 2B engine (PR #10)."""

import json
import sqlite3
import threading
import unittest
from unittest.mock import patch

from orchestrator.adapters import Report
from orchestrator.engine import Rejected
from test_engine import Base, Crash, done, failing, reviewed


class Helpers(Base):
    def attempt(self, task_id="T-1", role="execute"):
        return self.engine.store.attempts(task_id, role)[-1]

    def steps(self, task_id, count):
        for _ in range(count):
            self.engine.advance(task_id)
        return self.engine.store.get(task_id)

    def kinds(self, task_id="T-1"):
        return [e["kind"] for e in self.engine.store.events(task_id)]


class IncidentRaceTests(Helpers):
    """An incident committed after the gate but before the intent is reserved."""

    def race(self, role):
        self.claude.reports = [done(actual_cents=5), done()]
        self.approved(task_id="COST")
        self.engine.dispatch("COST")
        self.approved()
        if role == "review":
            self.assertEqual(self.steps("T-1", 3).state, "review")
        calls = self.calls()
        other, gate = self.restart(), self.engine._gate

        def interleaved(spec):
            result = gate(spec)
            other.advance("COST")  # records the incident
            return result

        self.engine._gate = interleaved
        task = self.engine.advance("T-1")
        self.assertEqual((task.state, task.reason), ("blocked", "unacknowledged spend incident"))
        self.assertEqual(self.calls(), calls)
        self.assertEqual(self.engine.store.attempts("T-1", role), [])

    def test_execution(self):
        self.race("execute")

    def test_review(self):
        self.race("review")


class AtomicSpendTests(Helpers):
    def fail_incident_writes(self):
        db = sqlite3.connect(self.db)
        db.execute("CREATE TRIGGER boom BEFORE INSERT ON incidents "
                   "BEGIN SELECT RAISE(ABORT, 'crash'); END")
        db.commit()
        db.close()

    def test_cost_and_incident_commit_together_or_not_at_all(self):
        self.claude.reports = [done(actual_cents=5)]
        self.approved()
        self.engine.dispatch("T-1")
        self.fail_incident_writes()
        with self.assertRaises(sqlite3.IntegrityError):
            self.engine.advance("T-1")
        self.engine = self.restart()
        self.assertIsNone(self.attempt()["actual_cents"])
        self.assertEqual(self.engine.store.open_incidents(), [])

    def test_restart_after_recording_keeps_the_global_block(self):
        for role in ("execute", "review"):
            with self.subTest(role=role):
                self.setUp()
                agent = self.claude if role == "execute" else self.codex
                agent.reports = [(done if role == "execute" else reviewed)(actual_cents=5)]
                self.approved()
                self.steps("T-1", 1 if role == "execute" else 4)
                with patch.object(type(self.engine), "_block", side_effect=Crash()):
                    with self.assertRaises(Crash):
                        self.engine.advance("T-1")
                self.engine = self.restart()
                self.assertEqual(self.attempt(role=role)["actual_cents"], 5)
                self.assertEqual(len(self.engine.store.open_incidents()), 1)
                self.assertEqual(self.engine.submit(self.spec("NEXT")).state, "blocked")


class IncidentIncreaseTests(Helpers):
    """Spend that grows after a person acknowledged the incident (PR #10)."""

    def pending_cancel(self):
        """A blocked task whose job could not be confirmed stopped, at 5 cents."""
        self.claude.reports = [Report("running", actual_cents=5)]
        self.approved()
        self.approved(task_id="OTHER")
        self.engine.dispatch("T-1")
        with self.observing(5):
            self.assertEqual(self.engine.advance("T-1").state, "blocked")

    def observing(self, cents):
        return patch.object(self.claude, "cancel",
                            return_value=Report("running", actual_cents=cents))

    def incident(self):
        db = sqlite3.connect(self.db)
        try:
            return db.execute("SELECT id, actual_cents, acknowledged_by FROM incidents").fetchone()
        finally:
            db.close()

    def acknowledge(self, cents):
        self.engine.acknowledge_incident(self.incident()[0], "owner", "human", actual_cents=cents)

    def recover(self, cents):
        with self.observing(cents):
            self.engine.recover("T-1")

    def test_increase_reopens_and_blocks_another_task(self):
        self.pending_cancel()
        self.acknowledge(5)
        self.engine = self.restart()
        self.recover(10)
        self.assertEqual(self.incident()[1:], (10, None))
        self.assertEqual(self.attempt()["actual_cents"], 10)
        calls = self.calls()
        task = self.engine.dispatch("OTHER")
        self.assertEqual((task.state, task.reason), ("blocked", "unacknowledged spend incident"))
        self.assertEqual(self.calls(), calls)
        audit = {e["kind"]: e["detail"] for e in self.engine.store.events("T-1")
                 if e["kind"].startswith("incident")}
        self.assertEqual(audit["incident_acknowledged"]["actual_cents"], 5)
        self.assertEqual(audit["incident_increased"],
                         {"key": "T-1:execute:1", "actual_cents": 10, "previous_cents": 5,
                          "previously_acknowledged_by": "owner"})

    def test_same_or_lower_amount_stays_acknowledged(self):
        self.pending_cancel()
        self.acknowledge(5)
        self.recover(10)
        self.acknowledge(10)
        for cents in (10, 7, 0, None):
            self.recover(cents)
            self.assertEqual(self.incident()[1:], (10, "owner"), cents)
            self.assertEqual(self.attempt()["actual_cents"], 10, cents)
        # The first job is still unaccounted for, so OTHER waits until a person checks.
        self.assertEqual(self.engine.dispatch("OTHER").state, "awaiting_approval")
        self.assertEqual(self.engine.confirm_stopped("T-1", "owner", "human"), ["T-1:execute:1"])
        self.assertEqual(self.engine.dispatch("OTHER").state, "running")

    def test_acknowledging_a_stale_amount_is_refused(self):
        self.pending_cancel()
        self.recover(10)  # arrives while the person is still looking at 5
        with self.assertRaises(Rejected):
            self.acknowledge(5)
        self.assertEqual(self.incident()[1:], (10, None))

    def test_increase_is_atomic(self):
        self.pending_cancel()
        self.acknowledge(5)
        db = sqlite3.connect(self.db)
        db.execute("CREATE TRIGGER boom BEFORE UPDATE ON incidents "
                   "BEGIN SELECT RAISE(ABORT, 'crash'); END")
        db.commit()
        db.close()
        with self.assertRaises(sqlite3.IntegrityError):
            self.recover(10)
        self.assertEqual((self.attempt()["actual_cents"], self.incident()[1:]), (5, (5, "owner")))
        self.assertNotIn("incident_increased", self.kinds())

    def test_concurrent_observations_keep_the_highest(self):
        self.pending_cancel()
        self.acknowledge(5)
        start, errors = threading.Barrier(8), []

        def record(cents):
            try:
                start.wait(5)
                self.restart().store.record_usage(
                    "T-1:execute:1", actual_cents=cents, subscription_units=None, turns=None)
            except BaseException as error:
                errors.append(error)

        threads = [threading.Thread(target=record, args=(c,)) for c in (6, 12, 7, 11, 8, 10, 9, 5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual((self.attempt()["actual_cents"], self.incident()[1:]), (12, (12, None)))


class SchemaTests(Helpers):
    def test_version_1_database_is_migrated_without_losing_rows(self):
        self.approved()
        self.engine.run("T-1")
        db = sqlite3.connect(self.db)
        db.executescript("ALTER TABLE attempts DROP COLUMN turns; PRAGMA user_version = 1;")
        db.close()
        self.engine = self.restart()
        self.assertEqual([a["turns"] for a in self.engine.store.attempts("T-1")], [None, None])
        self.assertEqual(self.engine.store.get("T-1").state, "completed")


class LegacyReportTests(Helpers):
    """A version 2 database: reports have no result_ref at all."""

    def downgrade(self, state, steps):
        self.approved()
        for _ in range(steps):
            task = self.engine.advance("T-1")
        self.assertEqual(task.state, state)
        db = sqlite3.connect(self.db)
        report = json.loads(db.execute("SELECT report FROM attempts WHERE role='execute'").fetchone()[0])
        spec = json.loads(db.execute("SELECT spec FROM tasks").fetchone()[0])
        for name in ("result_ref", "model_effective", "effort_effective"):
            del report[name]
        for name in ("traits", "xhigh_justification"):
            del spec[name]
        db.execute("UPDATE attempts SET report=? WHERE role='execute'", (json.dumps(report),))
        db.execute("UPDATE tasks SET spec=?", (json.dumps(spec),))
        db.commit()
        db.executescript("DROP TABLE nonces; PRAGMA user_version = 2;")
        db.close()
        self.engine = self.restart()
        self.engine.recover("T-1")

    def assert_blocked(self):
        task = self.engine.run("T-1")
        self.assertEqual(task.state, "blocked")
        self.assertIn("new verifiable evidence is needed", task.reason)

    def test_review_already_sent(self):
        for result_ref in (None, "r@1"):
            with self.subTest(result_ref):
                self.setUp()
                self.codex.reports = [reviewed(result_ref=result_ref, subscription_units=2)]
                self.downgrade("review", 4)
                self.assertEqual(self.calls(), (1, 1))
                self.assert_blocked()
                note, = [e["detail"] for e in self.engine.store.events("T-1") if e["kind"] == "unusable_review"]
                self.assertEqual((note["approved"], note["evidence"]), (True, ["review log"]))
                review = self.engine.store.attempts("T-1")[-1]
                self.assertEqual((review["status"], review["subscription_units"]), ("succeeded", 2))
                self.assertEqual(self.calls(), (1, 1))

    def test_not_yet_reviewed(self):
        for state, steps in (("verifying", 2), ("review", 3)):
            with self.subTest(state):
                self.setUp()
                self.downgrade(state, steps)
                self.assert_blocked()
                self.assertEqual(self.calls(), (1, 0))


class CancelDuringReconcileTests(Helpers):
    def ambiguous(self, role="execute"):
        agent = self.claude if role == "execute" else self.codex
        agent.dispatch_errors = [(True, TimeoutError())]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "dispatch_unknown")
        return agent

    def reconcile_while_cancelling(self, agent):
        find, other = agent.find, self.restart()

        def late(key):
            receipt = find(key)
            other.cancel("T-1", "owner")
            return receipt

        with patch.object(agent, "find", late):
            return self.engine.reconcile("T-1", "dot")

    def test_late_receipt_is_cancelled(self):
        for role in ("execute", "review"):
            with self.subTest(role=role):
                self.setUp()
                agent = self.ambiguous(role)
                self.assertEqual(self.reconcile_while_cancelling(agent).state, "cancelled")
                attempt = self.attempt(role=role)
                self.assertEqual(agent.cancelled, [attempt["job_id"]])
                self.assertEqual(attempt["status"], "cancelled")
                self.assertIn("cancel", self.kinds())

    def test_unconfirmed_cancel_stays_pending(self):
        agent = self.ambiguous()
        with patch.object(agent, "cancel", return_value=Report("running")):
            self.reconcile_while_cancelling(agent)
        self.assertEqual(self.attempt()["status"], "sent")
        self.assertEqual(self.kinds()[-1], "cancel_unconfirmed")
        self.engine = self.restart()
        self.engine.recover("T-1")
        self.assertEqual(self.attempt()["status"], "cancelled")
        self.assertEqual(agent.cancelled, [self.attempt()["job_id"]])

    def test_crash_before_compensation_is_recoverable(self):
        agent = self.ambiguous()
        with patch.object(type(self.engine), "_stop_job", side_effect=Crash()):
            with self.assertRaises(Crash):
                self.engine.cancel("T-1", "owner")
        self.engine = self.restart()
        self.assertEqual(self.engine.reconcile("T-1", "dot").state, "cancelled")
        self.assertEqual(agent.cancelled, [self.attempt()["job_id"]])


class RunningLimitTests(Helpers):
    def assert_stopped(self, agent, role="execute"):
        task = self.engine.run("T-1")
        self.assertEqual(task.state, "blocked", task.reason)
        self.assertEqual(agent.cancelled, [self.attempt(role=role)["job_id"]])

    def test_known_excess_while_running(self):
        for changes in (dict(turns=11), dict(changed_paths=("other",)), dict(base_sha="b" * 40)):
            with self.subTest(**changes):
                self.setUp()
                self.claude.reports = [Report("running", **changes)]
                self.approved()
                self.assert_stopped(self.claude)

    def test_running_review_counts_earlier_turns(self):
        self.claude.reports = [done(turns=8)]
        self.codex.reports = [Report("running", turns=3)]
        self.approved()
        self.assert_stopped(self.codex, "review")
        self.assertEqual(self.codex.requests[0].max_turns, 2)

    def test_repairs_share_the_turn_budget(self):
        self.claude.reports = [done(1, turns=8), Report("running", turns=3)]
        self.verifier.verdicts = [failing("a")]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "blocked")
        self.assertEqual(self.claude.requests[1].max_turns, 2)

    def test_exhausted_budget_stops_before_activation(self):
        self.claude.reports = [done(turns=10)]
        self.approved()
        task = self.engine.run("T-1")
        self.assertEqual((task.state, task.reason), ("blocked", "turn budget exhausted"))
        self.assertEqual(self.calls(), (1, 0))

    def test_unknown_turns_are_not_zero(self):
        self.claude.reports = [Report("running")]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "running")
        self.assertIsNone(self.attempt()["turns"])
        self.setUp()
        self.claude.reports = [Report("failed", output="x")]
        self.approved()
        task = self.engine.run("T-1")
        self.assertEqual((task.state, task.reason), ("blocked", "earlier turn usage is unknown"))


class TimeoutDuringPollTests(Helpers):
    def slow(self, agent, then=None):
        poll = agent.poll

        def late(job_id):
            self.now += 601
            if then:
                raise then
            return poll(job_id)

        return patch.object(agent, "poll", late)

    def test_late_success_is_not_completed_and_evidence_is_kept(self):
        for role in ("execute", "review"):
            with self.subTest(role=role):
                self.setUp()
                agent = self.claude if role == "execute" else self.codex
                self.approved()
                self.steps("T-1", 1 if role == "execute" else 4)
                with self.slow(agent):
                    self.assertEqual(self.engine.advance("T-1").state, "failed")
                self.assertEqual(self.attempt(role=role)["status"], "succeeded")
                self.assertEqual(agent.cancelled, [])  # it had already finished
                self.assertIn("late_report", self.kinds())

    def test_late_cost_is_still_an_incident(self):
        self.claude.reports = [done(actual_cents=5)]
        self.approved()
        self.engine.dispatch("T-1")
        with self.slow(self.claude):
            self.assertEqual(self.engine.advance("T-1").state, "blocked")
        self.assertEqual(len(self.engine.store.open_incidents()), 1)

    def test_late_error_times_out(self):
        self.approved()
        self.engine.dispatch("T-1")
        with self.slow(self.claude, then=ConnectionError()):
            self.assertEqual(self.engine.advance("T-1").state, "failed")
        self.assertEqual(self.claude.cancelled, ["job-claude-code-1"])


if __name__ == "__main__":
    unittest.main()
