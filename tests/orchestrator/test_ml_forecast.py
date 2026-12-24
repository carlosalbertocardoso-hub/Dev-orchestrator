import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import ml_contract, ml_data, ml_forecast as mf

EXPERIMENT = json.loads(Path(mf.__file__).with_name("experiments").joinpath("demand-001.json").read_text())


def edited(rows, card, changes):
    rows = copy.deepcopy(rows)
    for week, value in changes.items():
        rows[week]["requests"] = value
    return rows, {**card, "sha256": ml_contract.digest(rows)}


class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card, cls.rows = ml_data.synthetic()
        cls.report, cls.models = mf.run(EXPERIMENT, cls.card, cls.rows)

    def test_the_candidate_finds_the_known_trend_and_the_average_does_not(self):
        results = self.report["results"]
        # Yearly growth of 13 is what last year's value misses; the noise alone costs about 4.
        self.assertAlmostEqual(results["same_week_last_year"]["test"]["bias"], -13, delta=1.5)
        self.assertLess(results["linear"]["test"]["mae"], 5)
        self.assertGreater(results["linear"]["gain_90"][0], 0.5)
        self.assertLess(results["average"]["gain"], 0)
        self.assertEqual((self.report["test_observations"], self.report["baseline"]), (52, "same_week_last_year"))
        self.assertEqual([s["observations"] for s in results["linear"]["segments"]], [13] * 4)

    def test_it_is_reproducible(self):
        again = mf.run(copy.deepcopy(EXPERIMENT), copy.deepcopy(self.card), copy.deepcopy(self.rows))
        self.assertEqual(json.dumps(again, sort_keys=True), json.dumps((self.report, self.models), sort_keys=True))

    def test_the_test_never_influences_the_model(self):
        rows, card = edited(self.rows, self.card, {week: 1000 for week in range(156, 208)})
        report, models = mf.run(EXPERIMENT, card, rows)
        self.assertEqual(models, self.models)
        for name, result in report["results"].items():
            self.assertEqual(result["tuning"], self.report["results"][name]["tuning"])
        self.assertNotEqual(report["results"]["linear"]["test"], self.report["results"]["linear"]["test"])

    def test_each_forecast_uses_only_what_was_known(self):
        history = {r["week"]: r["requests"] for r in self.rows}
        for name, model in self.models.items():
            for week in (156, 180, 207):
                past = {w: v for w, v in history.items() if w <= week - 4}
                self.assertEqual(mf.raw_forecast(model, week, history), mf.raw_forecast(model, week, past), name)

    def test_later_rows_are_ignored(self):
        card, rows = ml_data.synthetic(weeks=234, shift_at=208, shift_factor=0.1)
        report, models = mf.run(EXPERIMENT, card, rows)
        self.assertEqual((models, report["results"]), (self.models, self.report["results"]))

    def test_missing_weeks_are_counted_and_equal_for_all(self):
        rows, card = edited(self.rows, self.card, {170: None})
        report, _ = mf.run(EXPERIMENT, card, rows)
        # Week 170 has no reality, and week 174 has no lag_4.
        self.assertEqual((report["test_observations"], report["test_weeks_without_result"]), (50, 2))

    def test_the_model_in_use_competes_without_training(self):
        report, models = mf.run(EXPERIMENT, self.card, self.rows, champion=self.models["linear"])
        self.assertEqual((report["reference"], models["champion"]), ("champion", self.models["linear"]))
        self.assertEqual(report["results"]["linear"]["gain"], 0)
        self.assertEqual(report["results"]["linear"]["gain_over_simple_rule"], self.report["results"]["linear"]["gain"])
        with self.assertRaisesRegex(ValueError, "champion_with_other_horizon"):
            mf.run({**EXPERIMENT, "horizon": 3}, self.card, self.rows, champion=self.models["linear"])

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "time_limit"):
            ticks = iter(range(0, 10 ** 6, 100))
            mf.run(EXPERIMENT, self.card, self.rows, clock=lambda: next(ticks))
        with self.assertRaisesRegex(ValueError, "rows_are_not_the_declared_ones"):
            mf.run(EXPERIMENT, self.card, self.rows[:-1])
        rows, card = edited(self.rows, self.card, {week: None for week in range(130, 156)})
        with self.assertRaisesRegex(ValueError, "nothing_to_validate"):
            mf.run(EXPERIMENT, card, rows)

    def test_a_constant_series_has_no_gain_to_claim(self):
        rows, card = edited(self.rows, self.card, {week: 100 for week in range(208)})
        result = mf.run(EXPERIMENT, card, rows)[0]["results"]["linear"]
        self.assertIsNone(result["gain"])
        self.assertIsNone(result["gain_90"])


class Predict(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        card, rows = ml_data.synthetic()
        cls.models = mf.run(EXPERIMENT, card, rows)[1]
        cls.history = {r["week"]: r["requests"] for r in rows}

    def test_value_range_and_source(self):
        answer = mf.predict(self.models["linear"], 211, self.history)
        self.assertEqual(answer["source"], "linear")
        self.assertLess(answer["range"][0], answer["value"])
        self.assertLess(answer["value"], answer["range"][1])

    def test_the_saved_model_gives_the_same_forecast(self):
        saved = json.loads(json.dumps(self.models["linear"]))
        self.assertEqual(mf.predict(saved, 211, self.history), mf.predict(self.models["linear"], 211, self.history))

    def test_falls_back_and_says_so(self):
        answer = mf.predict(self.models["linear"], 211, {**self.history, 207: None})
        self.assertEqual(answer, {"week": 211, "value": self.history[159], "range": None,
                                  "source": "fallback_same_week_last_year"})
        self.assertEqual(mf.predict(self.models["linear"], 211, {}),
                         {"week": 211, "value": None, "range": None, "source": None})

    def test_refuses_the_future_and_broken_models(self):
        with self.assertRaisesRegex(ValueError, "predict_uses_the_future"):
            mf.predict(self.models["linear"], 210, self.history)
        with self.assertRaisesRegex(ValueError, "predict_input"):
            mf.predict(self.models["linear"], 211, {1: "x"})
        for change in ({"family": "code"}, {"features": ["lag_4"]}, {"features": ["trend", "season_sin", "lag_1"]},
                       {"parameters": {}}, {"residuals": -1}, {"extra": 1}, {"horizon": 0}):
            with self.subTest(change), self.assertRaisesRegex(ValueError, "^model_"):
                mf.predict({**self.models["linear"], **change}, 211, self.history)


class Cli(unittest.TestCase):
    def test_cli(self):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ml_data.main([folder])
            Path(folder, "experiment.json").write_text(json.dumps(EXPERIMENT))
            files = [str(Path(folder, n)) for n in ("experiment.json", "card.json", "rows.json")]
            self.assertEqual(mf.main([*files, "--out", str(Path(folder, "out"))]), 0)
            self.assertEqual(sorted(p.name for p in Path(folder, "out").iterdir()), ["models.json", "report.json"])
            Path(files[2]).write_text('"SENTINEL"')
            self.assertEqual(mf.main(files), 2)
        self.assertNotIn("SENTINEL", err.getvalue())


if __name__ == "__main__":
    unittest.main()
