"""Preparation of real tasks, on a throwaway repository. No network or dispatch."""

import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / ".github/pilot"), str(ROOT)]
import prepare  # noqa: E402

NOW = datetime.datetime(2026, 12, 23, tzinfo=datetime.timezone.utc)
CENTRAL = "carlosalbertocardoso-hub/Dev-orchestrator"


class PrepareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.repo = cls.temporary.name
        Path(cls.repo, "orchestrator").mkdir()
        Path(cls.repo, "orchestrator/thing.py").write_text("VALUE = 1\n")
        for command in (["init", "-q"], ["remote", "add", "origin", f"https://github.com/{CENTRAL}.git"],
                        ["add", "."],
                        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"]):
            subprocess.run(["git", "-C", cls.repo, *command], check=True)
        cls.base = prepare.git(cls.repo, "rev-parse", "HEAD").decode().strip()

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def request(self, project="dev-orchestrator", spec=(), **changes):
        data = json.loads((ROOT / ".github/pilot/tasks/preflight-cli-1.json").read_text())["spec"]
        data.update(task_id="toy-1", base_sha=self.base, preferred_model=None,
                    allowed_paths=["orchestrator", "tests"], excluded_paths=[])
        data.update(dict(spec))
        request = {"project": project, "spec": data, "context_files": ["orchestrator/thing.py"],
                   "output_files": ["tests/orchestrator/test_thing.py"], "expires_at": "2026-12-30T00:00:00Z",
                   "acceptance": {"module": "orchestrator.thing"}, "limits": {"max_file_bytes": 1000}}
        request.update(changes)
        return request

    def prepare(self, request, **options):
        return prepare.prepare(request, self.repo, now=NOW, **options)

    def test_a_task_is_prepared_for_human_approval_and_never_overwritten(self):
        plan, raw = self.prepare(self.request(compute="kaggle"))
        self.assertEqual((plan["status"], plan["dispatched"], plan["approved"]),
                         ("awaiting_human_approval", False, False))
        self.assertEqual(plan["selection"]["requested"], {"model": "claude-sonnet-5-6", "effort": "medium"})
        self.assertEqual(plan["selection"]["effective"], {"model": None, "effort": None})
        self.assertEqual(plan["selection"]["quota"], "unknown")
        self.assertFalse(plan["compute"]["usable"])  # reported, never blocking
        self.assertEqual(json.loads(raw)["spec"]["preferred_model"], "claude-sonnet-5-6")
        self.assertTrue(plan["approval"]["command"].endswith(plan["manifest_sha256"]))
        with tempfile.TemporaryDirectory() as out:
            prepare.write(out, plan, raw)
            prepare.write(out, plan, raw)
            with self.assertRaises(prepare.Refused):
                prepare.write(out, plan, raw + b" ")

    def test_only_accredited_profiles_are_selected(self):
        mechanical = {"traits": ["mechanical"], "complexity": "low", "risk": "low"}
        plan, _ = self.prepare(self.request(spec=mechanical))
        self.assertEqual(plan["selection"]["fallback_from"], "haiku/low")
        for spec, extra in (({"complexity": "high"}, {}), ({"traits": ["security"]}, {}),
                            ({}, {"quota": "exhausted"}),
                            ({"preferred_model": "claude-opus-5-6"}, {})):
            with self.subTest(spec=spec, extra=extra):
                plan, raw = self.prepare(self.request(spec=spec, **extra))
                self.assertEqual((plan["status"], plan["selection"], raw), ("blocked", None, None))

    def test_review_stays_with_codex_without_a_model(self):
        spec = {"task_type": "review", "permissions": ["read"], "required_capabilities": ["review"],
                "risk": "high"}
        plan, raw = self.prepare(self.request(spec=spec, output_files=[]))
        self.assertIsNone(raw)
        self.assertEqual(plan["status"], "awaiting_human_approval")
        self.assertEqual((plan["selection"]["agent"], plan["selection"]["requested"]),
                         ("codex", {"model": None, "effort": None}))

    def test_paid_usage_identity_limits_and_expiry(self):
        budget = {"api_budget_cents": 0, "additional_usage_cents": 1, "api_used_cents": None,
                  "claude_subscription_units": None, "chatgpt_codex_subscription_units": None}
        plan, _ = self.prepare(self.request(spec={"budget": budget}))
        self.assertEqual(plan["blockers"], ["paid usage prohibited"])
        for reason, request in (
                ("repository_not_registered_for_project", self.request(project="iclinicas")),
                ("dispatch_gate: limits", self.request(spec={"max_turns": 30})),
                ("expiry", self.request(expires_at="2027-03-01T00:00:00Z")),
                ("output_already_exists", self.request(output_files=["orchestrator/thing.py"])),
                ("context_missing_at_base", self.request(context_files=["orchestrator/none.py"]))):
            with self.subTest(reason=reason), self.assertRaisesRegex(prepare.Refused, reason):
                self.prepare(request)
        projects = prepare.load_catalog(prepare.PROJECTS)
        other = projects["projects"][2]
        request = self.request(project=other["alias"], spec={"repository": other["repository"]})
        with self.assertRaisesRegex(prepare.Refused, "checkout_is_another_repository"):
            self.prepare(request)

    def test_a_project_without_access_is_planned_but_blocked(self):
        projects = prepare.load_catalog(prepare.PROJECTS)
        projects["projects"][0].update(confirmed=False, runner_access=False, harness=None)
        plan, raw = self.prepare(self.request(), projects=projects)
        self.assertEqual([b.split(":")[0] for b in plan["blockers"]],
                         ["project_not_confirmed", "runner_lacks_repository_access", "no_verification_harness"])
        self.assertIsNotNone(raw)
        self.assertNotIn("command", plan["approval"])


if __name__ == "__main__":
    unittest.main()
