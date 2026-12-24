import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import ml_contract, ml_data, ml_forecast, ml_monitor as monitor, ml_registry

EXPERIMENT = json.loads(Path(monitor.__file__).with_name("experiments").joinpath("demand-001.json").read_text())
SEED = 7  # one of the four in five series where noise alone raises no warning
NOW = "2026-12-24T12:00:00+00:00"


class Watch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        card, rows = ml_data.synthetic(seed=SEED)
        first = ml_registry.register(ml_registry.empty("synthetic-lab"), *ml_forecast.run(EXPERIMENT, card, rows), NOW)
        cls.registry = ml_registry.promote(first, 2, NOW)
        cls.linear, cls.rule = ml_registry.champion(cls.registry), ml_registry.champion(first)

    def watch(self, entry=None, unknown=(), **series):
        card, rows = ml_data.synthetic(**{"weeks": 234, "version": "2", "seed": SEED, **series})
        for week in unknown:
            rows[week]["requests"] = None
        return monitor.watch(entry or self.linear, {**card, "sha256": ml_contract.digest(rows)}, rows)

    def test_no_change_is_normal(self):
        result = self.watch()
        self.assertEqual((result["state"], result["reasons"], result["proposals"]), ("normal", [], []))
        self.assertLess(result["evidence"]["ratio"], monitor.LOOK)
        self.assertEqual(result["evidence"]["weeks_judged"], 13)

    def test_a_simulated_fall_is_detected(self):
        result = self.watch(shift_at=208, shift_factor=0.6)
        self.assertEqual(result["state"], "degraded")
        self.assertIn("train_a_new_candidate", result["proposals"])
        self.assertEqual(result["changes_made"], [])
        self.assertGreater(result["evidence"]["bias"], 0)

    def test_a_fall_is_seen_early_but_not_with_too_few_weeks(self):
        early = self.watch(weeks=216, shift_at=208, shift_factor=0.6)
        self.assertEqual((early["state"], early["evidence"]["weeks_judged"]), ("degraded", 8))
        self.assertNotIn("train_a_new_candidate", early["proposals"])
        soon = self.watch(weeks=215, shift_at=208, shift_factor=0.6)
        # No error is claimed yet, but the values already look strange.
        self.assertEqual((soon["reasons"], soon["evidence"]["ratio"]), (["values_unlike_the_past"], None))
        self.assertEqual(self.watch(weeks=215)["state"], "waiting")

    def test_the_simple_rule_is_proposed_only_when_it_does_better(self):
        entry = copy.deepcopy(self.linear)
        entry["model"]["parameters"]["center"] += 100
        self.assertIn("go_back_to_the_simple_rule", self.watch(entry)["proposals"])
        self.assertNotIn("go_back_to_the_simple_rule", self.watch(self.rule, shift_at=208, shift_factor=0.6)["proposals"])

    def test_results_not_known_yet_are_waited_for(self):
        result = self.watch(unknown=range(208, 234))
        self.assertEqual((result["state"], result["evidence"]["weeks_waiting"], result["evidence"]["recent"]),
                         ("waiting", 26, None))
        self.assertEqual(self.watch(weeks=208, version="1")["state"], "waiting")

    def test_holes_are_bad_data(self):
        result = self.watch(unknown=range(210, 230, 2))
        self.assertEqual((result["state"], result["proposals"]),
                         ("bad_data", ["repair_the_data_before_judging_the_model"]))

    def test_values_unlike_the_past(self):
        for entry in (self.linear, self.rule):
            # The series grows without end, and that alone is not a warning.
            self.assertEqual(self.watch(entry)["evidence"]["values_unlike_the_past"], 0)
            self.assertIn("values_unlike_the_past", self.watch(entry, shift_at=208, shift_factor=0.6)["reasons"])

    def test_a_slightly_higher_error_only_asks_for_a_look(self):
        entry = copy.deepcopy(self.linear)
        recent = self.watch()["evidence"]["recent"]
        entry["result"]["test"]["mae"] = recent / 1.3
        self.assertEqual(self.watch(entry)["state"], "look")

    def test_other_series_are_refused(self):
        with self.assertRaisesRegex(ValueError, "other_dataset"):
            self.watch(dataset_id="another")

    def test_cli(self):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            path = Path(folder, "registry.json")
            ml_registry.save(path, self.registry)
            files = [str(path), str(Path(folder, "card.json")), str(Path(folder, "rows.json"))]
            ml_data.main([folder, "--weeks", "234", "--seed", str(SEED), "--version", "2"])
            self.assertEqual(monitor.main(files), 0)
            ml_data.main([folder, "--weeks", "234", "--seed", str(SEED), "--version", "2", "--shift-at", "208"])
            self.assertEqual(monitor.main(files), 1)
            path.write_text("SENTINEL")
            self.assertEqual(monitor.main(files), 2)
        self.assertNotIn("SENTINEL", err.getvalue())


if __name__ == "__main__":
    unittest.main()
