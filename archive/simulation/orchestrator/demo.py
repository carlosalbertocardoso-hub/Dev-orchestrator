"""Local simulated flow with a readable trace: python -m orchestrator.demo

No network, providers, spend or repository changes. Approvals are simulated.
"""

import argparse
import tempfile
from pathlib import Path

from .adapters import FakeAgent, FakeVerifier, Report, Verdict
from .engine import Approval, Engine
from .task_spec import TaskSpec

SHA = "a" * 40
SCENARIOS = ("happy", "repair", "ambiguous", "spend", "no-claude")


def demo_spec(task_id):
    return TaskSpec(
        task_id=task_id, objective="Add a unit test", context="Simulated request",
        task_type="development", complexity="medium", risk="low", impact="local",
        repository="example/repo", branch="feature/demo", base_sha=SHA,
        allowed_paths=("src",), excluded_paths=("src/private",), restrictions=("no network",),
        permissions=("read", "write"), required_capabilities=("code",),
        acceptance_criteria=("Tests pass",), verification_commands=("python -m unittest",),
        max_turns=10, timeout_seconds=600, stop_conditions=("missing approval",),
        expected_result="One passing test", reversibility="reversible", max_iterations=3,
    )


def run(scenario, database):
    done = Report("succeeded", SHA, turns=3, output="simulated diff", changed_paths=("src/a.py",))
    reviewed = Report("succeeded", SHA, turns=1, approved=True, evidence=("simulated review",))
    claude = FakeAgent("claude-code", SHA, [done], up=scenario != "no-claude")
    codex = FakeAgent("codex", SHA, [reviewed])
    verifier = FakeVerifier()
    if scenario == "repair":
        verifier.verdicts.insert(0, Verdict(False, ("1 test failed",), "test_a failed"))
    if scenario == "ambiguous":
        claude.dispatch_errors.append((True, TimeoutError()))
    if scenario == "spend":
        claude.reports = [Report("succeeded", SHA, turns=3, actual_cents=5)]
    engine = Engine(database, {"claude-code": claude, "codex": codex}, verifier)
    task = engine.submit(demo_spec("DEMO-" + scenario))
    if task.state == "awaiting_approval":
        request = engine.approval_request(task.task_id)
        engine.approve(task.task_id, Approval(request["digest"], "demo-operator", "human",
                                              accept_unknown_usage=True))
        task = engine.run(task.task_id)
    if task.state == "dispatch_unknown":
        engine.reconcile(task.task_id, "demo-operator")
        task = engine.run(task.task_id)
    for event in engine.store.events(task.task_id):
        detail = {k: v for k, v in event["detail"].items() if k not in ("approval", "digest", "fingerprint")}
        print(f"  v{event['version']:<3} {event['kind']:<11} {event['state']:<18} {detail or ''}")
    print(f"  final={task.state} reason={task.reason} "
          f"activations: claude-code={len(claude.requests)} codex={len(codex.requests)}")
    return task


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m orchestrator.demo", description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, action="append")
    args = parser.parse_args(argv)
    for scenario in args.scenario or SCENARIOS:
        print(f"SIMULATION scenario={scenario}")
        with tempfile.TemporaryDirectory() as folder:
            run(scenario, Path(folder) / "state.db")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
