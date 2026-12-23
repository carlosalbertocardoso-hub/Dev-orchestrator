import copy
import datetime
import json
import unittest

from orchestrator import capabilities, ledger, planner


def log(run=7, result="passed", status="passed", cost=0.05):
    event = {"pilot_id": "t-1", "run_id": run, "base_sha": "a" * 40, "digest": "d" * 64, "comment_id": 9,
             "model_requested": "m", "effort_requested": "medium"}
    evidence = {"run_id": str(run), "digest": "d" * 64, "result": result, "cost_usd_estimate": cost,
                "num_turns": 3, "using_overage": False, "prompt": "never stored"}
    check = {"run_id": str(run), "digest": "d" * 64, "status": status,
             "existing_tests": {"ran": 4}, "files": [{"path": "tests/x.py"}]}
    stamp = "2026-12-23T00:00:00.0Z "
    return "".join(f"{stamp}{label} {json.dumps(data)}\n" for label, data in
                   (("PILOT_EVENT", event), ("PILOT_EVIDENCE", evidence), ("PILOT_VERIFICATION", check)))


class LedgerTests(unittest.TestCase):
    def test_reconciliation_is_idempotent_and_keeps_only_listed_fields(self):
        record = ledger.parse(log() + log() + "print('PILOT_EVENT {')\n")
        records = ledger.merge(ledger.merge([], record), record)
        self.assertEqual((len(records), records[0]["state"]), (1, "verified"))
        self.assertNotIn("never stored", json.dumps(records))
        report = ledger.report(records)
        self.assertEqual(report["totals"]["cost_usd_estimate"], 0.05)
        self.assertIsNone(report["totals"]["cost_usd_charged"])
        self.assertIsNone(report["totals"]["input_tokens"])
        self.assertEqual(report["totals"]["input_tokens_unknown_runs"], 1)
        self.assertIn("publishes the draft PR", report["tasks"][0]["next_action"])

    def test_a_partial_log_is_completed_and_contradictions_are_refused(self):
        partial = ledger.parse(log().split("\n")[0])
        self.assertEqual(partial["state"], "accepted")
        records = ledger.merge(ledger.merge([], partial), ledger.parse(log()))
        self.assertEqual(records[0]["state"], "verified")
        self.assertEqual(ledger.merge(records, partial), records)
        with self.assertRaises(ValueError):
            ledger.merge(records, ledger.parse(log(cost=0.5)))
        with self.assertRaises(ValueError):
            ledger.parse(log() + log(run=8))


class CapabilityAndPlannerTests(unittest.TestCase):
    def test_registry_needs_evidence_and_reports_what_to_recheck(self):
        entries = capabilities.load()
        for name, _ in planner.KINDS.values():
            self.assertIn(name, entries)
        today = datetime.date(2026, 12, 23)
        self.assertIn("huggingface", capabilities.stale(entries, today, 30))
        self.assertNotIn("github", capabilities.stale(entries, today, 30))
        self.assertIn("github", capabilities.stale(entries, today + datetime.timedelta(60), 30))

    def test_each_subtask_gets_a_resource_or_a_reason(self):
        kinds = ("deterministic", "research", "tests", "review", "ml_experiment")
        result = {r["kind"]: r for r in planner.plan(
            {"subtasks": [{"id": k, "kind": k, "data": "synthetic"} for k in kinds]})}
        self.assertEqual([result[k]["status"] for k in kinds], ["ready", "manual", "ready", "ready", "ready"])
        self.assertFalse(result["deterministic"]["uses_llm"])
        self.assertEqual((result["tests"]["model"], result["tests"]["effort"]), ("claude-sonnet-5-6", "medium"))
        self.assertEqual(result["tests"]["approval"], ["production_dispatch"])
        self.assertIsNone(result["review"]["model"])
        self.assertEqual(result["ml_experiment"]["approval"], ["production_dispatch"])

    def test_verified_connector_reads_are_manual_not_deployment_authority(self):
        for kind in ("hosting_read", "gsc_read"):
            result = planner.assign({"kind": kind, "data": "internal"})
            self.assertEqual(result["status"], "manual")
            self.assertFalse(result["uses_llm"])
            for data in ("personal", "confidential"):
                self.assertEqual(planner.assign({"kind": kind, "data": data})["status"], "blocked")
            self.assertEqual(planner.assign({"kind": kind, "quota": "exhausted"})["status"], "blocked")
        for kind in ("ga4_read", "deploy"):
            self.assertEqual(planner.assign({"kind": kind})["status"], "blocked")

    def test_privacy_cost_and_unaccredited_profiles_block(self):
        for subtask in ({"kind": "tests", "data": "personal"}, {"kind": "review", "data": "confidential"},
                        {"kind": "ml_experiment", "data": "internal"},
                        {"kind": "implementation", "risk": "high"}, {"kind": "tests", "quota": "exhausted"},
                        {"kind": "verification", "quota": "exhausted"}):
            self.assertEqual(planner.assign(subtask)["status"], "blocked", subtask)
        registry = copy.deepcopy(capabilities.load())
        registry["codex-review"]["incremental_cost_eur"] = None
        self.assertEqual(planner.assign({"kind": "review"}, registry)["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
