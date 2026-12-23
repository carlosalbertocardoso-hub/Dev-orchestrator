import sqlite3
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from orchestrator import load_catalog
from orchestrator.adapters import (DispatchRejected, FakeAgent, FakeVerifier, Receipt,
                                   Report, Verdict)
from orchestrator.demo import SCENARIOS, demo_spec, main
from orchestrator.engine import Approval, Engine, Rejected
from orchestrator.store import TERMINAL
from orchestrator.task_spec import Budget, Limits, ProviderCost

SHA = "a" * 40


class Crash(BaseException):
    """Simulates the process dying; nothing in the engine may catch it."""


def done(n=1, **changes):
    base = Report("succeeded", SHA, turns=3, output=f"diff {n}", changed_paths=("src/a.py",))
    return replace(base, **changes)


def reviewed(**changes):
    base = Report("succeeded", SHA, turns=1, approved=True, evidence=("review log",))
    return replace(base, **changes)


def failing(feedback):
    return Verdict(False, ("failed test",), feedback)


PASS = Verdict(True, ("test log",))


def validated_catalog():
    catalog = load_catalog()
    for item in catalog["routes"]:
        item["status"] = "verified"
    return catalog


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "state.db"
        self.claude = FakeAgent("claude-code", SHA, [done()])
        self.codex = FakeAgent("codex", SHA, [reviewed()])
        self.verifier = FakeVerifier([PASS])
        self.now = 1_000.0
        self.engine = self.restart()

    def restart(self, **options):
        return Engine(self.db, {"claude-code": self.claude, "codex": self.codex},
                      self.verifier, clock=lambda: self.now, **options)

    def spec(self, task_id="T-1", **changes):
        return replace(demo_spec(task_id), **changes)

    def approval(self, task_id="T-1", engine=None, **changes):
        digest = (engine or self.engine).approval_request(task_id)["digest"]
        return replace(Approval(digest, "owner", "human", accept_unknown_usage=True), **changes)

    def approved(self, **changes):
        spec = self.spec(**changes)
        task = self.engine.submit(spec)
        self.assertEqual(task.state, "awaiting_approval", task.reason)
        return self.engine.approve(spec.task_id, self.approval(spec.task_id))

    def states(self, task_id="T-1"):
        return [e["state"] for e in self.engine.store.events(task_id) if e["kind"] == "transition"]

    def calls(self):
        return len(self.claude.requests), len(self.codex.requests)


class FlowTests(Base):
    def test_happy_path(self):
        self.approved()
        task = self.engine.run("T-1")
        self.assertEqual(task.state, "completed", task.reason)
        self.assertEqual(self.states(), [
            "queued", "specified", "prompt_validated", "awaiting_approval", "dispatched",
            "running", "verifying", "review", "completed"])
        self.assertEqual(self.calls(), (1, 1))
        execute, review = self.claude.requests[0], self.codex.requests[0]
        self.assertEqual((execute.sandbox, execute.writable_paths, execute.network, execute.secrets),
                         ("workspace-write", ("src",), False, False))
        self.assertEqual((review.sandbox, review.writable_paths, review.review_of),
                         ("read-only", (), "job-claude-code-1"))
        self.assertIn('"recipient_agent":"claude-code"', execute.prompt)
        self.assertIn('"recipient_agent":"codex"', review.prompt)
        attempt = self.engine.store.attempts("T-1")[0]
        self.assertEqual((attempt["job_id"], attempt["session_id"], attempt["actual_cents"]),
                         ("job-claude-code-1", "session-job-claude-code-1", None))
        self.assertIn("diff 1", attempt["report"])
        self.assertEqual(self.verifier.seen, [("python -m unittest",)])

    def test_review_task_goes_to_codex_only(self):
        self.codex.reports = [done(changed_paths=())]
        self.approved(task_type="review", permissions=("read",), required_capabilities=("review",))
        self.assertEqual(self.engine.run("T-1").state, "completed")
        self.assertEqual(self.calls(), (0, 1))
        self.assertNotIn("review", self.states())

    def test_terminal_tasks_stay_terminal(self):
        self.approved()
        self.engine.run("T-1")
        version = self.engine.store.get("T-1").version
        for action in (self.engine.advance, self.engine.dispatch, self.engine.recover):
            self.assertEqual(action("T-1").state, "completed")
        self.assertEqual(self.engine.cancel("T-1", "owner").state, "completed")
        self.assertEqual(self.engine.submit(self.spec()).version, version)
        self.assertEqual(self.calls(), (1, 1))
        with self.assertRaises(ValueError):
            self.engine.store.move(self.engine.store.get("T-1"), "dispatched")

    def test_transitions_cannot_skip_authorization(self):
        task = self.engine.submit(self.spec())
        for state in ("running", "verifying", "review", "completed"):
            with self.assertRaises(ValueError):
                self.engine.store.move(task, state)
        self.assertEqual(self.engine.run("T-1").state, "awaiting_approval")
        self.assertEqual(self.calls(), (0, 0))

    def test_adapter_failure_and_rejection(self):
        self.claude.dispatch_errors = [(False, DispatchRejected())]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "failed")
        self.assertEqual(self.calls(), (1, 0))


class RoutingTests(Base):
    def assert_blocked(self, text, **changes):
        task = self.engine.submit(self.spec(**changes))
        self.assertEqual(task.state, "blocked")
        self.assertIn(text, task.reason)
        self.assertEqual(self.calls(), (0, 0))

    def test_claude_unavailable(self):
        self.claude.up = False
        self.assert_blocked("Claude Code unavailable")

    def test_router_selecting_codex_is_never_a_substitute(self):
        catalog = validated_catalog()
        for route in catalog["routes"]:
            if route["agent"] == "claude-code":
                route["available"] = False
        self.engine = self.restart(catalog=catalog)
        self.assert_blocked("router selected codex, prompt is for claude-code")

    def test_no_route(self):
        self.assert_blocked("no_eligible_route", complexity="high")

    def test_sha_mismatch(self):
        self.claude.head = "b" * 40
        self.assert_blocked("base_sha")

    def test_head_moves_after_approval(self):
        self.approved()
        self.claude.head = "b" * 40
        self.assertEqual(self.engine.dispatch("T-1").state, "blocked")
        self.assertEqual(self.calls(), (0, 0))

    def test_result_from_another_sha_or_outside_scope(self):
        cases = [dict(base_sha="b" * 40), dict(changed_paths=("src/private/key",)),
                 dict(changed_paths=("other",)), dict(changed_paths=("src/../x",)),
                 dict(turns=11), dict(turns=None)]
        for number, changes in enumerate(cases):
            self.claude.reports = [done(**changes)]
            name = f"T-{number}"
            self.approved(task_id=name)
            self.assertEqual(self.engine.run(name).state, "blocked", changes)
        self.assertEqual(len(self.codex.requests), 0)

    def test_failed_job_outside_scope_is_not_repaired(self):
        self.claude.reports = [Report("failed", changed_paths=("other",))]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "blocked")
        self.assertEqual(self.calls(), (1, 0))

    def test_adapters_cannot_be_swapped(self):
        with self.assertRaises(Rejected):
            Engine(self.db, {"claude-code": self.codex, "codex": self.claude}, self.verifier)


class ApprovalTests(Base):
    def test_dispatch_needs_approval(self):
        self.engine.submit(self.spec())
        self.assertEqual(self.engine.dispatch("T-1").state, "awaiting_approval")
        self.assertEqual(self.calls(), (0, 0))

    def test_approval_is_exact_and_explicit(self):
        self.engine.submit(self.spec())
        for bad in (dict(digest="0" * 64), dict(accept_unknown_usage=False),
                    dict(accept_unknown_usage=1), dict(approver=" "), dict(approver_kind="agent")):
            with self.assertRaises(Rejected):
                self.engine.approve("T-1", self.approval(**bad))
        request = self.engine.approval_request("T-1")
        self.assertEqual((request["agent"], request["base_sha"]), ("claude-code", SHA))
        self.assertIsNone(request["budget"]["providers"][0]["actual_cents"])
        self.assertIsNone(request["budget"]["money"]["claude_subscription_units"])

    def test_revision_invalidates_approval(self):
        self.approved()
        old = self.engine.store.get("T-1").approval["digest"]
        task = self.engine.revise(self.spec(allowed_paths=("src", "docs")))
        self.assertEqual((task.state, task.approval), ("awaiting_approval", None))
        with self.assertRaises(Rejected):
            self.engine.approve("T-1", self.approval(digest=old))
        self.assertEqual(self.calls(), (0, 0))

    def test_change_outside_the_spec_invalidates_approval(self):
        self.approved()
        catalog = load_catalog()
        catalog["routes"].append(dict(catalog["routes"][0], id="claude-code-cheaper", cost_rank=0))
        task = self.restart(catalog=catalog).dispatch("T-1")
        self.assertEqual((task.state, task.approval), ("awaiting_approval", None))
        self.assertIn("invalidated", task.reason)
        self.assertEqual(self.calls(), (0, 0))

    def test_critical_work_without_a_high_tier_reviewer_is_blocked(self):
        self.engine = self.restart(catalog=validated_catalog())
        task = self.engine.submit(self.spec(risk="critical"))
        self.assertEqual((task.state, task.reason),
                         ("blocked", "router selected claude-code, prompt is for codex"))

    def test_critical_and_irreversible_need_a_person(self):
        catalog = validated_catalog()  # hypothetical: also a high-tier Codex reviewer
        for route in catalog["routes"]:
            if route["id"] == "codex-review":
                route["tier"] = "high"
        self.engine = self.restart(catalog=catalog)
        for number, changes in enumerate((dict(reversibility="irreversible"), dict(risk="critical"))):
            name = f"H-{number}"
            self.assertEqual(self.engine.submit(self.spec(name, **changes)).state, "awaiting_approval")
            for bad in (dict(), dict(approver_kind="dot", authorize_high_impact=True)):
                with self.assertRaises(Rejected):
                    self.engine.approve(name, self.approval(name, **bad))
            self.engine.approve(name, self.approval(name, authorize_high_impact=True))

    def test_secrets_and_malformed_specs_are_not_stored(self):
        for changes in (dict(context="token=abcdef123456"), dict(objective="ghp_" + "a" * 30),
                        dict(budget=None), dict(provider_costs=None)):
            with self.assertRaises(Rejected):
                self.engine.submit(self.spec(**changes))
        with self.assertRaises(KeyError):
            self.engine.store.get("T-1")

    def test_adapter_text_is_redacted(self):
        self.claude.reports = [done(output="password=hunter2222")]
        self.approved()
        self.engine.run("T-1")
        self.assertNotIn(b"hunter2222", self.db.read_bytes())


class CostTests(Base):
    def test_observed_cost_is_recorded_and_blocks_new_activations(self):
        self.claude.reports = [done(actual_cents=5, subscription_units=2)]
        self.approved(task_id="T-0")
        self.approved()
        task = self.engine.run("T-0")
        self.assertEqual(task.state, "blocked")
        self.assertIn("spend incident", task.reason)
        attempt = self.engine.store.attempts("T-0")[0]
        self.assertEqual((attempt["actual_cents"], attempt["subscription_units"]), (5, 2))
        self.assertEqual(self.engine.dispatch("T-1").state, "blocked")
        self.assertEqual(self.engine.submit(self.spec("T-2")).state, "blocked")
        self.assertEqual(self.calls(), (1, 0))
        incident = self.engine.store.open_incidents()[0]["id"]
        with self.assertRaises(Rejected):
            self.engine.acknowledge_incident(incident, "dot", "dot", actual_cents=5)
        self.engine.acknowledge_incident(incident, "owner", "human", actual_cents=5)
        self.assertEqual(self.engine.submit(self.spec("T-3")).state, "awaiting_approval")

    def test_recorded_or_planned_spend_blocks(self):
        for number, changes in enumerate((
                dict(budget=Budget(api_used_cents=1)), dict(budget=Budget(1)),
                dict(provider_costs=(ProviderCost("anthropic", actual_cents=1), ProviderCost("openai"))),
                dict(provider_costs=(ProviderCost("anthropic", 1), ProviderCost("openai"))))):
            self.assertEqual(self.engine.submit(self.spec(f"C-{number}", **changes)).state, "blocked")

    def test_exhausted_quota_blocks(self):
        catalog = load_catalog()
        for route in catalog["routes"]:
            route["quota"] = "exhausted"
        self.engine = self.restart(catalog=catalog)
        self.assertEqual(self.engine.submit(self.spec()).state, "blocked")


class RepairTests(Base):
    def test_repair_is_bounded(self):
        self.claude.reports = [done(1), done(2), done(3), done(4)]
        self.verifier.verdicts = [failing("a"), failing("b"), failing("c"), PASS]
        self.approved()
        task = self.engine.run("T-1")
        # Two failures raise the model, so the third attempt needs a new approval.
        self.assertEqual((task.state, task.approval), ("awaiting_approval", None))
        self.assertEqual(self.calls(), (2, 0))
        self.engine.approve("T-1", self.approval())
        task = self.engine.run("T-1")
        self.assertEqual((task.state, task.reason), ("failed", "iteration limit reached"))
        self.assertEqual(self.calls(), (3, 0))
        self.assertEqual([r.effort for r in self.claude.requests], ["medium", "medium", "high"])
        self.assertEqual([r.feedback for r in self.claude.requests], [None, "a", "b"])

    def test_lower_trusted_limit(self):
        self.engine = self.restart(limits=Limits(max_iterations=1))
        self.verifier.verdicts = [failing("a")]
        self.approved(max_iterations=1)
        self.assertEqual(self.engine.run("T-1").state, "failed")
        self.assertEqual(self.calls(), (1, 0))

    def test_failed_review_is_not_approval(self):
        self.claude.reports = [done(1), done(2)]
        self.codex.reports = [reviewed(approved=False, feedback="fix it"), reviewed()]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "completed")
        self.assertEqual(self.calls(), (2, 2))

    def test_no_progress(self):
        self.verifier.verdicts = [failing("same")]
        self.claude.reports = [done(1), done(2)]
        self.approved()
        task = self.engine.run("T-1")
        self.assertEqual((task.state, task.reason), ("blocked", "no progress: repeated result"))
        self.assertEqual(self.calls(), (2, 0))

    def test_repair_after_a_change_needs_new_approval(self):
        self.verifier.verdicts = [failing("a"), PASS]
        self.approved()
        for _ in range(3):
            self.engine.advance("T-1")
        self.assertEqual(self.engine.store.get("T-1").reason, "repair pending")
        self.assertIsNone(self.engine.revise(self.spec(objective="Wider change")).approval)
        self.assertEqual(self.engine.run("T-1").state, "awaiting_approval")
        self.assertEqual(self.calls(), (1, 0))

    def test_inconclusive_results_fail_closed(self):
        cases = [(Verdict(None), reviewed()), (Verdict(True, ()), reviewed()),
                 (PASS, reviewed(approved=None)), (PASS, reviewed(evidence=())),
                 (PASS, reviewed(changed_paths=("src/a.py",)))]
        for number, (verdict, review) in enumerate(cases):
            self.verifier.verdicts, self.codex.reports = [verdict], [review]
            name = f"I-{number}"
            self.approved(task_id=name)
            self.assertEqual(self.engine.run(name).state, "blocked", number)


class InterruptionTests(Base):
    def crash(self, agent, accepted):
        agent.dispatch_errors = [(accepted, Crash())]
        with self.assertRaises(Crash):
            self.engine.run("T-1")
        self.engine = self.restart()

    def test_restart_before_provider_accepted(self):
        self.approved()
        self.crash(self.claude, accepted=False)
        self.assertEqual(self.engine.run("T-1").state, "dispatched")
        self.assertEqual(self.engine.recover("T-1").state, "dispatch_unknown")
        self.assertEqual(self.engine.run("T-1").state, "dispatch_unknown")
        self.assertEqual(self.calls(), (1, 0))
        task = self.engine.reconcile("T-1", "dot")
        self.assertEqual((task.state, task.approval), ("awaiting_approval", None))
        self.assertEqual(self.engine.run("T-1").state, "awaiting_approval")
        self.engine.approve("T-1", self.approval())
        self.assertEqual(self.engine.run("T-1").state, "completed")
        self.assertEqual(self.claude.requests[1].key, "T-1:execute:2")

    def test_restart_after_provider_accepted(self):
        self.approved()
        self.crash(self.claude, accepted=True)
        self.engine.recover("T-1")
        self.assertEqual(self.engine.reconcile("T-1", "dot").state, "running")
        self.assertEqual(self.engine.run("T-1").state, "completed")
        self.assertEqual(self.calls(), (1, 1))

    def test_review_dispatch_interrupted(self):
        for accepted, expected in ((True, "completed"), (False, "blocked")):
            with self.subTest(accepted=accepted):
                self.setUp()
                self.approved()
                self.crash(self.codex, accepted)
                self.assertEqual(self.engine.recover("T-1").state, "dispatch_unknown")
                self.engine.reconcile("T-1", "dot")
                self.assertEqual(self.engine.run("T-1").state, expected)
                self.assertEqual(self.calls(), (1, 1))

    def test_restart_between_steps(self):
        self.approved()
        for _ in range(10):
            self.engine = self.restart()
            self.engine.advance("T-1")
        self.assertEqual(self.engine.store.get("T-1").state, "completed")
        self.assertEqual(self.calls(), (1, 1))

    def test_ambiguous_result_is_never_retried(self):
        self.claude.dispatch_errors = [(True, TimeoutError("lost"))]
        self.claude.find_error = ConnectionError()
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "dispatch_unknown")
        for action in (self.engine.dispatch, self.engine.run, self.engine.recover):
            action("T-1")
        self.assertEqual(self.engine.reconcile("T-1", "dot").state, "dispatch_unknown")
        self.assertEqual(self.calls(), (1, 0))

    def test_malformed_receipt_is_ambiguous(self):
        self.approved()
        with patch.object(self.claude, "dispatch", return_value=Receipt("")):
            self.assertEqual(self.engine.run("T-1").state, "dispatch_unknown")

    def test_late_acceptance_is_cancelled(self):
        self.approved()
        send = self.claude.dispatch

        def slow(request):
            other = self.restart()
            other.recover("T-1")
            other.reconcile("T-1", "dot")  # the provider has not seen it yet
            return send(request)

        with patch.object(self.claude, "dispatch", slow):
            self.assertEqual(self.engine.dispatch("T-1").state, "awaiting_approval")
        self.assertEqual(self.claude.cancelled, ["job-claude-code-1"])

    def test_late_acceptance_after_a_new_attempt_is_cancelled(self):
        self.claude.reports = [Report("running")]
        self.approved()
        send = self.claude.dispatch

        def slow(request):
            self.claude.dispatch = send
            other = self.restart()
            other.recover("T-1")
            other.reconcile("T-1", "dot")
            other.approve("T-1", self.approval(engine=other))
            other.dispatch("T-1")
            return send(request)

        self.claude.dispatch = slow
        self.assertEqual(self.engine.dispatch("T-1").state, "running")
        self.assertEqual([r.key for r in self.claude.requests], ["T-1:execute:2", "T-1:execute:1"])
        self.assertEqual(self.claude.cancelled, ["job-claude-code-2"])  # the late first attempt

    def test_two_concurrent_dispatches(self):
        self.approved()
        loaded, errors = threading.Barrier(2), []
        engines = [self.restart(), self.restart()]
        for engine in engines:
            gate = engine._gate

            def synced(spec, gate=gate):  # both pass every check before either commits
                result = gate(spec)
                loaded.wait(5)
                return result

            engine._gate = synced

        def go(engine):
            try:
                engine.dispatch("T-1")
            except BaseException as error:
                errors.append(error)

        threads = [threading.Thread(target=go, args=(engine,)) for engine in engines]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(self.calls(), (1, 0))
        self.assertEqual(len(self.engine.store.attempts("T-1")), 1)

    def test_attempts_are_unique_in_the_database(self):
        self.approved()
        self.engine.run("T-1")
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        for statement in ("INSERT INTO attempts SELECT * FROM attempts",
                          "INSERT INTO tasks SELECT * FROM tasks"):
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(statement)

    def test_cancel(self):
        self.approved(task_id="W")
        self.assertEqual(self.engine.cancel("W", "owner").state, "cancelled")
        self.claude.reports = [Report("running")]
        self.approved()
        self.assertEqual(self.engine.run("T-1").state, "running")
        self.assertEqual(self.engine.cancel("T-1", "owner").state, "cancelled")
        self.assertEqual(self.engine.run("T-1").state, "cancelled")
        self.assertEqual(self.claude.cancelled, ["job-claude-code-1"])
        self.assertEqual(self.calls(), (1, 0))

    def test_cancel_while_ambiguous_records_the_risk(self):
        self.claude.dispatch_errors = [(True, TimeoutError())]
        self.approved()
        self.engine.run("T-1")
        self.assertEqual(self.engine.cancel("T-1", "owner").state, "cancelled")
        self.assertEqual(self.engine.store.events("T-1")[-1]["kind"], "cancel_unconfirmed")

    def test_timeout(self):
        self.claude.reports = [Report("running")]
        self.approved()
        self.engine.run("T-1")
        self.now += 601
        self.assertEqual(self.engine.run("T-1").state, "failed")
        self.assertEqual(self.claude.cancelled, ["job-claude-code-1"])


class OfflineTests(Base):
    def test_no_network_processes_or_commits(self):
        forbidden = ["socket.socket", "socket.create_connection", "subprocess.Popen", "os.system"]
        patches = [patch(name, side_effect=AssertionError(name)) for name in forbidden]
        mocks = [p.start() for p in patches]
        self.addCleanup(patch.stopall)
        with patch("builtins.print"):
            self.assertEqual(main([]), 0)
        for mock in mocks:
            mock.assert_not_called()
        package = Path(__file__).parents[2] / "orchestrator"
        for source in package.glob("*.py"):
            text = source.read_text(encoding="utf-8")
            for module in ("subprocess", "socket", "urllib", "http", "requests"):
                self.assertNotIn(f"import {module}", text, source.name)

    def test_demo_outcomes(self):
        from orchestrator.demo import run
        with patch("builtins.print"):
            results = {name: run(name, self.db.with_name(name)).state for name in SCENARIOS}
        self.assertEqual(results, {"happy": "completed", "repair": "completed",
                                   "ambiguous": "completed", "spend": "blocked",
                                   "no-claude": "blocked"})
        self.assertLessEqual(set(results.values()), TERMINAL)


if __name__ == "__main__":
    unittest.main()
