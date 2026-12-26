"""Preparation of real tasks, on a throwaway repository. No network or dispatch."""

import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / ".github/pilot"), str(ROOT)]
import prepare  # noqa: E402

NOW = datetime.datetime(2026, 12, 23, tzinfo=datetime.timezone.utc)
CENTRAL = "carlosalbertocardoso-hub/Dev-orchestrator"


class CommittedTaskTests(unittest.TestCase):
    def test_the_prepared_business_task_passes_the_gate_and_matches_the_runbook(self):
        raw = (ROOT / ".github/pilot/tasks/ibf-cookie-tests-1.json").read_bytes()
        spec, compiled = prepare.dispatch.preflight(json.loads(raw), str(ROOT))
        plan = json.loads((ROOT / "orchestrator/prepared/ibf-cookie-tests-1.plan.json").read_text())
        digest = prepare.sha256(raw).hexdigest()
        self.assertEqual((plan["manifest_sha256"], plan["prompt_fingerprint"]), (digest, compiled.fingerprint))
        self.assertIn(f"/dispatch {spec.task_id} {digest}\n", (ROOT / "docs/dispatch.md").read_text())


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
                   "output_files": ["orchestrator/other.py", "tests/orchestrator/test_thing.py"], "expires_at": "2026-12-30T00:00:00Z",
                   "acceptance": {"module": "orchestrator.thing", "suite": "tests/orchestrator",
                                  "sandbox_paths": ["orchestrator", "tests"], "never_echo": [], "cli": []},
                   "limits": {"max_file_bytes": 1000, "max_total_bytes": 1000,
                              "baseline_tests": 1, "min_new_tests": 1}}
        request.update(changes)
        return request

    def prepare(self, request, **options):
        return prepare.prepare(request, self.repo, now=NOW, **options)

    def test_context_size_thresholds_survive_simulator_archival(self):
        for size, expected in ((0, "small"), (4000, "small"), (4001, "medium"),
                               (20000, "medium"), (20001, "large")):
            with self.subTest(size=size):
                self.assertEqual(prepare._context_size("x" * size), expected)

    def test_a_task_is_prepared_for_human_approval_and_never_overwritten(self):
        plan, raw = self.prepare(self.request(compute="kaggle"))
        self.assertEqual((plan["status"], plan["dispatched"], plan["approved"]),
                         ("awaiting_human_approval", False, False))
        self.assertEqual(plan["selection"]["requested"], {"model": "claude-sonnet-5-6", "effort": "medium"})
        self.assertEqual(plan["selection"]["effective"], {"model": None, "effort": None})
        self.assertEqual(plan["selection"]["quota"], "unknown")
        self.assertTrue(plan["compute"]["usable"])  # accredited; still reported beside the task, never blocking
        self.assertEqual(json.loads(raw)["spec"]["preferred_model"], "claude-sonnet-5-6")
        self.assertTrue(plan["approval"]["command"].endswith(plan["manifest_sha256"]))
        # The recorded fingerprint is the one the dispatcher will compute from the manifest.
        _, compiled = prepare.dispatch.preflight(json.loads(raw), str(ROOT))
        self.assertEqual(plan["prompt_fingerprint"], compiled.fingerprint)
        with tempfile.TemporaryDirectory() as out:
            prepare.write(out, plan, raw)
            prepare.write(out, plan, raw)
            with self.assertRaises(prepare.Refused):
                prepare.write(out, plan, raw + b" ")

    def test_a_case_that_no_criterion_explains_is_pointed_at_and_blocks_nothing(self):
        def case(name, text, code, stdout=()):
            return {"name": name, "args": [], "exit": code, "input": text, "stdout": list(stdout)}
        acceptance = {**self.request()["acceptance"],
                      "cli": [case("good", '{"n": 5}', 0, ["ok"]), case("minus", '{"n": -5}', 2)]}
        for rule, warned in (("n is any number", True), ("n is not negative", False)):
            with self.subTest(rule=rule):
                plan, raw = self.prepare(self.request(
                    spec={"acceptance_criteria": ["It exits 0, or 2 for refused input", rule]}, acceptance=acceptance))
                self.assertEqual("awaiting_human_approval", plan["status"])
                self.assertIsNotNone(raw)
                self.assertEqual(["case minus may check something no criterion names: negative"] if warned else [],
                                 plan["advice"])

    def test_only_accredited_profiles_are_selected(self):
        mechanical = {"traits": ["mechanical"], "complexity": "low", "risk": "low"}
        plan, _ = self.prepare(self.request(spec=mechanical))
        self.assertEqual(plan["selection"]["fallback_from"], "haiku/low")
        for spec, extra in (({"preferred_model": "claude-haiku-5-5"}, {}),
                            ({"traits": ["security"]}, {}), ({"traits": ["security"], "complexity": "high"}, {}),
                            ({"risk": "high", "complexity": "high"}, {}),
                            ({}, {"quota": "exhausted"}),
                            ({"preferred_model": "claude-opus-5-6"}, {})):
            with self.subTest(spec=spec, extra=extra):
                plan, raw = self.prepare(self.request(spec=spec, **extra))
                self.assertEqual((plan["status"], plan["selection"], raw), ("blocked", None, None))

    def test_hard_work_and_repairs_use_the_strongest_profile(self):
        opus = {"model": "claude-opus-5-6", "effort": "high"}
        for asked in ({"complexity": "high"}, {"task_id": "toy-1-r1"}, {"task_id": "toy-1-r2"}):
            plan, raw = self.prepare(self.request(spec=asked))
            self.assertEqual((plan["selection"]["requested"], plan["selection"]["availability"]), (opus, "partial"))
            spec, _ = prepare.dispatch.preflight(json.loads(raw), str(ROOT))
            self.assertEqual(prepare.dispatch.requested(spec), opus)
        manifest = json.loads(raw)
        for wanted in ("claude-sonnet-5-6", "claude-haiku-5-5"):  # the queue cannot choose another one
            manifest["spec"]["preferred_model"] = wanted
            with self.assertRaisesRegex(prepare.dispatch.Refused, "policy_requires_another_route"):
                prepare.dispatch.preflight(manifest, str(ROOT))
        catalog = prepare.load_catalog(ROOT / "orchestrator/catalog.json")
        route = next(r for r in catalog["routes"] if r["id"] == "claude-code-high")
        spec = prepare.dispatch.preflight(json.loads(raw), str(ROOT))[0]
        for change in ({"status": "pending"}, {"available": False}, {"incremental_cost_eur": 1}, {"quota": "exhausted"}):
            with self.subTest(change=change), mock.patch.dict(route, change):
                self.assertIsNone(prepare.select(spec, catalog)[0])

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
        with self.assertRaisesRegex(prepare.Refused, "base_branch_required"):
            proximiti = projects["projects"][3]
            self.prepare(self.request(project="proximiti", spec={"repository": proximiti["repository"]}))
        other = projects["projects"][2]
        request = self.request(project=other["alias"], spec={"repository": other["repository"]})
        with self.assertRaisesRegex(prepare.Refused, "checkout_is_another_repository"):
            self.prepare(request)

    def test_an_incomplete_contract_is_refused_before_approval(self):
        good = self.request()
        for reason, changes in (
                ("limits_schema", {"limits": {"max_file_bytes": 1000}}),
                ("acceptance_schema", {"acceptance": {"module": "orchestrator.thing"}}),
                ("no_test_output", {"output_files": ["orchestrator/other.py"]}),
                ("tests_only_unsupported", {"output_files": ["tests/orchestrator/test_thing.py"]}),
                ("acceptance_schema", {"acceptance": dict(good["acceptance"], cli=[{"name": "x"}])})):
            with self.subTest(changes=changes), self.assertRaisesRegex(prepare.Refused, reason):
                self.prepare(self.request(**changes))

    def test_a_brief_is_expanded_prepared_and_not_repeated(self):
        branch = prepare.git(self.repo, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        brief = {"project": "dev-orchestrator", "task_id": "toy-2", "class": "feature", "base_branch": branch,
                 "objective": "Cover thing.", "module": "orchestrator.thing", "criteria": ["It is tested"],
                 "context_files": ["orchestrator/thing.py"],
                 "output_files": ["orchestrator/other.py", "tests/orchestrator/test_thing.py"]}
        with self.assertRaisesRegex(prepare.Refused, "baseline_tests_unknown"):
            prepare.expand(brief, self.repo, now=NOW, records=[])
        record = {"task_id": "old-1", "state": "verified", "repository": CENTRAL, "base_sha": self.base,
                  "verification": {"baseline_tests": 7, "files": ["tests/orchestrator/other.py"]}}
        request = prepare.expand(brief, self.repo, now=NOW, records=[record])
        self.assertEqual((request["spec"]["base_sha"], request["limits"]["baseline_tests"],
                          request["spec"]["max_turns"]), (self.base, 7, 8))
        plan, raw = self.prepare(request, records=[record])
        self.assertEqual(plan["status"], "awaiting_human_approval")
        self.assertEqual("claude-sonnet-5-6", plan["selection"]["requested"]["model"])
        hard, _ = self.prepare(prepare.expand({**brief, "complexity": "high"}, self.repo, now=NOW, records=[record]),
                               records=[record])
        self.assertEqual("claude-opus-5-6", hard["selection"]["requested"]["model"])
        with self.assertRaisesRegex(prepare.Refused, "complexity"):
            prepare.expand({**brief, "complexity": "extreme"}, self.repo, now=NOW, records=[record])
        for reason, changed in (("task_id_already_attempted", {"task_id": "toy-2"}),
                                ("already_delivered", {"verification": {
                                    "baseline_tests": 7, "files": brief["output_files"]}})):
            with self.subTest(reason=reason), self.assertRaisesRegex(prepare.Refused, reason):
                self.prepare(request, records=[{**record, **changed}])

    def test_a_maintenance_brief_binds_each_update_to_its_preimage(self):
        branch = prepare.git(self.repo, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        brief = {"project": "dev-orchestrator", "task_id": "toy-3", "class": "maintenance", "base_branch": branch,
                 "objective": "Fix thing.", "module": "orchestrator.thing", "criteria": ["VALUE is 2"],
                 "context_files": ["orchestrator/thing.py"], "update_files": ["orchestrator/thing.py"],
                 "output_files": ["orchestrator/thing.py", "tests/orchestrator/test_thing.py"], "baseline_tests": 1}
        plan, raw = self.prepare(prepare.expand(brief, self.repo, now=NOW, records=[]), records=[])
        manifest = json.loads(raw)
        self.assertEqual(manifest["update_files"], {"orchestrator/thing.py":
                                                    prepare.sha256(b"VALUE = 1\n").hexdigest()})
        self.assertEqual(plan["publication"]["updates"], ["orchestrator/thing.py"])
        self.assertEqual(manifest["edit_format"], "replace-v1")
        whole = prepare.expand(brief, self.repo, now=NOW, records=[])
        _, other = self.prepare(dict(whole, edit_format="full"), records=[])
        self.assertNotIn("edit_format", json.loads(other))
        prepare.dispatch.preflight(manifest, str(ROOT))
        with self.assertRaisesRegex(prepare.Refused, "output_already_exists"):
            request = prepare.expand(brief, self.repo, now=NOW, records=[])
            del request["update_files"]
            self.prepare(request, records=[])

    def test_an_unmatched_project_is_planned_but_blocked(self):
        projects = prepare.load_catalog(prepare.PROJECTS)
        projects["projects"][0].update(confirmed=False, harness=None)
        plan, raw = self.prepare(self.request(), projects=projects)
        self.assertEqual([b.split(":")[0] for b in plan["blockers"]],
                         ["project_not_confirmed", "no_verification_harness"])
        self.assertIsNotNone(raw)
        self.assertNotIn("command", plan["approval"])


if __name__ == "__main__":
    unittest.main()
