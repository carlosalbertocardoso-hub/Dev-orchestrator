import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import ml_contract as ml, ml_data

EXPERIMENT = json.loads(Path(ml.__file__).with_name("experiments").joinpath("demand-001.json").read_text())


class Data(unittest.TestCase):
    def setUp(self):
        self.card, self.rows = ml_data.synthetic(weeks=60)

    def refused(self, code, **changes):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            ml.check_rows({**copy.deepcopy(self.card), **changes}, self.rows)

    def test_card(self):
        self.refused("card_personal_data", personal_data=True)
        self.refused("card_license", license="unknown")
        self.refused("card_target", target="week")
        self.refused("card_target", target="missing")
        self.refused("card_created_at", created_at="2026-12-24")
        self.refused("card_hides_that_it_is_synthetic", known_limits=[])
        self.refused("card_column_without_definition",
                     columns={**self.card["columns"], "requests": {"type": "integer", "definition": " "}})
        self.refused("card_keys", owner="x")
        self.refused("rows_are_not_the_declared_ones", sha256="0" * 64)

    def test_rows(self):
        def refused(code, rows):
            with self.assertRaisesRegex(ValueError, f"^{code}$"):
                ml.check_rows({**self.card, "sha256": ml.digest(rows)}, rows)
        refused("rows_time_not_consecutive", self.rows[:5] + self.rows[6:])
        refused("rows_time_not_consecutive", [self.rows[0], self.rows[0]])
        refused("rows_columns", [{"week": 0}])
        refused("rows_type", [{"week": 0, "requests": 1.5}])
        refused("rows_type", [{"week": 0, "requests": True}])
        refused("rows_time", [{"week": None, "requests": 1}])
        refused("rows_without_target", [{"week": 0, "requests": None}])
        refused("rows_size", [])

    def test_quality_summary_counts_what_is_missing(self):
        rows = copy.deepcopy(self.rows)
        rows[3]["requests"], rows[4]["requests"] = None, 9999
        summary = ml.check_rows({**self.card, "sha256": ml.digest(rows)}, rows)
        self.assertEqual((summary["missing"]["requests"], summary["target_outliers"]), (1, 1))


class Synthetic(unittest.TestCase):
    def test_same_seed_same_data(self):
        self.assertEqual(ml_data.synthetic(), ml_data.synthetic())
        self.assertNotEqual(ml_data.synthetic()[0]["sha256"], ml_data.synthetic(seed=43)[0]["sha256"])

    def test_a_later_shift_does_not_touch_the_past(self):
        _, plain = ml_data.synthetic(weeks=208)
        card, shifted = ml_data.synthetic(weeks=234, shift_at=208, shift_factor=0.6, version="2")
        self.assertEqual(shifted[:208], plain)
        self.assertIn("known shift: x0.6 from week 208", card["known_limits"])

    def test_split_keeps_the_order_of_time(self):
        parts = ml_data.split(EXPERIMENT, ml_data.synthetic(weeks=234)[1])
        self.assertEqual([len(parts[k]) for k in ("train", "validation", "test")], [130, 26, 52])
        self.assertEqual((parts["train"][-1]["week"], parts["validation"][0]["week"], parts["test"][0]["week"]),
                         (129, 130, 156))
        with self.assertRaisesRegex(ValueError, "not_enough_rows"):
            ml_data.split(EXPERIMENT, ml_data.synthetic(weeks=207)[1])


class Experiment(unittest.TestCase):
    def refused(self, code, card=None, **changes):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            ml.check_experiment({**copy.deepcopy(EXPERIMENT), **changes}, card)

    def test_the_first_case_is_valid(self):
        ml.check_experiment(EXPERIMENT, ml_data.synthetic()[0])

    def test_nothing_from_the_future(self):
        self.refused("experiment_feature_from_the_future", features=["lag_3"])
        self.refused("experiment_unknown_feature", features=["requests"])
        self.refused("experiment_unknown_feature", features=["lag_0"])
        self.refused("experiment_split_not_temporal", split={**EXPERIMENT["split"], "kind": "random"})
        self.refused("experiment_split", split={**EXPERIMENT["split"], "validation_end": 130})
        self.refused("experiment_horizon", horizon=53)

    def test_models(self):
        base, linear, mean = EXPERIMENT["models"]
        self.refused("experiment_models", models=[base])
        self.refused("experiment_needs_one_baseline", models=[linear, mean])
        self.refused("experiment_baseline_not_simple", models=[{**linear, "role": "baseline"}, mean])
        self.refused("experiment_params", models=[base, {**linear, "params": {"ridge": [0]}}])
        self.refused("experiment_params", models=[base, {**mean, "params": {"x": 1}}])
        self.refused("experiment_family", models=[base, {**mean, "family": "import os"}])
        self.refused("experiment_model_name", models=[base, base])
        self.refused("experiment_model_name", models=[base, {**mean, "name": "champion"}])

    def test_limits(self):
        self.refused("experiment_cost_not_authorized", incremental_cost_eur=1)
        self.refused("experiment_compute", compute="gpu")
        self.refused("experiment_max_seconds", max_seconds=9999)
        self.refused("experiment_promotion", promotion={**EXPERIMENT["promotion"], "min_relative_gain": 0})
        self.refused("experiment_other_dataset", card=ml_data.synthetic(version="2")[0])
        self.refused("experiment_other_project", card=ml_data.synthetic(project="other")[0])


class Cli(unittest.TestCase):
    def test_both_commands(self):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(ml_data.main([folder, "--weeks", "60"]), 0)
            files = [str(Path(folder, n)) for n in ("card.json", "rows.json")]
            self.assertEqual(ml.main(["dataset", *files]), 0)
            Path(files[1]).write_text('[{"week": 0, "requests": "SENTINEL"}]')
            self.assertEqual(ml.main(["dataset", *files]), 2)
            self.assertEqual(ml.main(["experiment", files[0]]), 2)
            self.assertEqual(ml_data.main([folder, "--weeks", "0"]), 2)
        self.assertNotIn("SENTINEL", out.getvalue() + err.getvalue())
        self.assertIn("rows_type", err.getvalue())


if __name__ == "__main__":
    unittest.main()
