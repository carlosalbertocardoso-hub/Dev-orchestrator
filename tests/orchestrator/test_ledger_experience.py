import json
import os
import subprocess
import sys
import tempfile
import unittest

from orchestrator import experience, ledger_experience

SHA = "a" * 40
ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


def run(task="t1", state="verified", turns=3, cost=0.25, sha=SHA):
    return {
        "task_id": task,
        "base_sha": sha,
        "state": state,
        "usage": {"num_turns": turns, "cost_usd_charged": cost},
    }


class ConvertTests(unittest.TestCase):
    def test_converts_in_order_and_ignores_other_keys(self):
        first = run()
        first["extra"] = 1
        first["usage"]["cost_usd_estimate"] = 9.0
        result = ledger_experience.convert([first, run("t2", "failed")])
        self.assertEqual(
            result[0],
            {
                "task": "t1",
                "sha": SHA,
                "outcome": "passed",
                "turns": 3,
                "cost_cents": 25,
                "lesson": "",
            },
        )
        self.assertEqual(result[1]["task"], "t2")
        self.assertEqual(result[1]["outcome"], "failed")

    def test_accepted_is_unknown(self):
        result = ledger_experience.convert([run(state="accepted")])
        self.assertEqual(result[0]["outcome"], "unknown")

    def test_estimate_is_not_counted_as_paid(self):
        record = run(cost=None)
        record["usage"]["cost_usd_estimate"] = 4.5
        summary = ledger_experience.summarize_ledger([record])
        self.assertIsNone(summary["cost_cents_total"])

    def test_cost_limits(self):
        for cost, cents in ((0, 0), (1000000000, 100000000000), (1.234, 123)):
            result = ledger_experience.convert([run(cost=cost)])
            self.assertEqual(result[0]["cost_cents"], cents)

    def test_rejects_bad_cost(self):
        bad = (True, -1, -0.01, 1000000001, float("nan"), float("inf"), "1")
        for cost in bad:
            with self.subTest(cost=cost), self.assertRaises(ValueError):
                ledger_experience.convert([run(cost=cost)])

    def test_rejects_bad_shapes_and_states(self):
        bad = [None, {}, "x", [None], [run(state="running")], [run(state=[])]]
        for key in ("task_id", "base_sha", "state", "usage"):
            record = run()
            del record[key]
            bad.append([record])
        for key in ("num_turns", "cost_usd_charged"):
            record = run()
            del record["usage"][key]
            bad.append([record])
        record = run()
        record["usage"] = None
        bad.append([record])
        for records in bad:
            with self.subTest(records=records), self.assertRaises(ValueError):
                ledger_experience.convert(records)


class SummarizeTests(unittest.TestCase):
    def test_matches_experience_summary(self):
        records = [run(), run("t2", "failed", 2, 0.5)]
        summary = ledger_experience.summarize_ledger(records)
        self.assertEqual(
            summary,
            experience.summarize(ledger_experience.convert(records)),
        )
        self.assertEqual(summary["turns_total"], 5)
        self.assertEqual(summary["cost_cents_total"], 75)
        self.assertEqual(summary["pass_rate"], 0.5)

    def test_experience_rules_apply(self):
        bad = ([run(), run()], [run(sha="xyz")], [run(turns=-1)])
        for records in bad:
            with self.subTest(records=records), self.assertRaises(ValueError):
                ledger_experience.summarize_ledger(records)


class CommandTests(unittest.TestCase):
    def call(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "ledger.json")
            if text is not None:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)
            return subprocess.run(
                [sys.executable, "-m", "orchestrator.ledger_experience", path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )

    def test_prints_sorted_summary(self):
        done = self.call(json.dumps([run()]))
        expected = ledger_experience.summarize_ledger([run()])
        self.assertEqual(done.returncode, 0)
        self.assertEqual(
            done.stdout, json.dumps(expected, sort_keys=True) + "\n"
        )

    def test_refuses_without_echoing_input(self):
        repeated = json.dumps([run()]).replace(
            '"state"', '"state": "failed", "state"'
        )
        bad = (None, "not json", repeated, json.dumps([run(state="odd")]))
        for text in bad:
            with self.subTest(text=text):
                done = self.call(text)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertEqual(done.stderr, "ledger experience refused\n")


if __name__ == "__main__":
    unittest.main()
