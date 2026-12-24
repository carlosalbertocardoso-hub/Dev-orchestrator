import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import ml_contract, ml_data, ml_forecast, ml_registry as reg

EXPERIMENT = json.loads(Path(reg.__file__).with_name("experiments").joinpath("demand-001.json").read_text())
NOW = "2026-12-24T12:00:00+00:00"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card, cls.rows = ml_data.synthetic()
        cls.report, cls.models = ml_forecast.run(EXPERIMENT, cls.card, cls.rows)
        cls.first = reg.register(reg.empty("synthetic-lab"), cls.report, cls.models, NOW)
        cls.promoted = reg.promote(cls.first, 2, NOW)

    def names(self, registry):
        return {e["model"]["name"]: e["status"] for e in registry["entries"]}


class Decide(Base):
    def decision(self, name="linear", observations=None, **changes):
        report = copy.deepcopy(self.report)
        report["results"][name].update(changes)
        if observations:
            report["test_observations"] = observations
        return reg.decide(report, name)

    def test_all_outcomes(self):
        self.assertEqual(self.decision(), ("propose", []))
        self.assertEqual(self.decision("average"), ("reject", [
            "worse_than_the_model_in_use", "worse_than_the_simple_rule", "worse_in_a_segment"]))
        self.assertEqual(self.decision(gain=0.04), ("keep", ["gain_too_small"]))
        self.assertEqual(self.decision(gain_90=[-0.01, 0.9]), ("keep", ["gain_may_be_noise"]))
        self.assertEqual(self.decision(observations=29), ("unknown", ["too_few_observations"]))
        self.assertEqual(self.decision(gain_90=None), ("unknown", ["gain_cannot_be_measured"]))

    def test_a_better_average_does_not_hide_a_worse_segment(self):
        segments = copy.deepcopy(self.report["results"]["linear"]["segments"])
        segments[2]["mae"] = 1.2 * self.report["results"]["same_week_last_year"]["segments"][2]["mae"]
        self.assertEqual(self.decision(segments=segments), ("reject", ["worse_in_a_segment"]))


class Registry(Base):
    def refused(self, code, action, *args, **kwargs):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            action(*args, **kwargs)

    def test_every_attempt_is_kept_and_nothing_is_replaced_alone(self):
        self.assertEqual(self.names(self.first), {"same_week_last_year": "champion", "linear": "candidate",
                                                  "average": "rejected"})
        self.assertEqual(reg.champion(self.first)["model"]["name"], "same_week_last_year")

    def test_promote_and_go_back(self):
        self.assertEqual(self.names(self.promoted)["linear"], "champion")
        self.assertEqual(self.names(self.promoted)["same_week_last_year"], "retired")
        back = reg.rollback(self.promoted, "error went up", NOW)
        self.assertEqual(reg.champion(back)["model"], reg.champion(self.first)["model"])
        self.assertEqual([e["event"] for e in back["events"]], ["start", "promote", "rollback"])
        self.refused("nothing_to_go_back_to", reg.rollback, back, "again", NOW)
        self.refused("not_a_proposed_candidate", reg.promote, back, 2, NOW)

    def test_what_cannot_be_promoted(self):
        self.refused("not_a_proposed_candidate", reg.promote, self.first, 3, NOW)
        self.refused("no_such_model", reg.promote, self.first, 0, NOW)
        real = copy.deepcopy(self.first)
        real["entries"][1]["dataset"]["origin"] = "owner"
        self.refused("needs_the_owner", reg.promote, real, 2, NOW)
        self.refused("approval", reg.promote, real, 2, NOW, " ")
        self.assertEqual(reg.promote(real, 2, NOW, "Carlos, 24/12")["events"][-1]["note"], "Carlos, 24/12")

    def test_a_candidate_measured_against_an_old_champion_must_be_measured_again(self):
        registry = copy.deepcopy(self.first)
        registry["entries"][2].update(status="candidate")
        self.refused("the_model_in_use_has_changed", reg.promote, reg.promote(registry, 2, NOW), 3, NOW)

    def test_the_next_comparison_is_against_the_model_in_use(self):
        self.refused("not_compared_with_the_model_in_use", reg.register, self.promoted, self.report, self.models, NOW)
        report, models = ml_forecast.run(EXPERIMENT, self.card, self.rows, reg.champion(self.promoted)["model"])
        after = reg.register(self.promoted, report, models, NOW)
        # The same model again: it does not improve anything, and the test had already been used once.
        self.assertEqual((after["entries"][3]["decision"], after["entries"][3]["earlier_uses_of_this_test"]),
                         ("keep", 1))
        self.assertEqual(reg.champion(after)["number"], 2)
        self.refused("already_registered", reg.register, after, report, models, NOW)

    def test_mixtures_and_changes_are_refused(self):
        self.refused("other_project", reg.register, reg.empty("other"), self.report, self.models, NOW)
        models = copy.deepcopy(self.models)
        models["linear"]["parameters"]["center"] += 1
        self.refused("report_changed", reg.register, reg.empty("synthetic-lab"), self.report, models, NOW)
        report = copy.deepcopy(self.report)
        report["experiment"]["promotion"]["min_relative_gain"] = 0.01
        self.refused("report_changed", reg.register, reg.empty("synthetic-lab"), report, self.models, NOW)
        edited = copy.deepcopy(self.promoted)
        edited["entries"][0]["model"]["season"] = 51
        self.refused("registry_model_changed", reg.rollback, edited, "x", NOW)
        edited = copy.deepcopy(self.first)
        edited["entries"][1]["status"] = "champion"
        self.refused("registry_champion", reg.check, edited)

    def test_nothing_moves_without_a_working_way_back(self):
        broken = copy.deepcopy(self.first)
        # Valid as data, but it can never answer: it needs weeks older than any history.
        model = {**self.models["linear"], "features": ["trend", "season_sin", "season_cos", "lag_520"], "season": 520,
                 "horizon": 520}
        self.assertTrue(reg.works(self.models["linear"]))
        model["parameters"] = {**model["parameters"], "center": 1e308, "weights": [1e308] * 4}
        self.assertFalse(reg.works(model))
        broken["entries"][0].update(model=model, model_sha256=ml_contract.digest(model))
        broken["entries"][1]["reference_sha256"] = ml_contract.digest(model)
        self.refused("no_way_back", reg.promote, broken, 2, NOW)

    def test_a_model_that_does_not_answer_is_never_proposed_nor_used(self):
        with mock.patch.object(reg, "works", lambda model: model["name"] != "linear"):
            entry = next(e for e in reg.register(reg.empty("synthetic-lab"), self.report, self.models, NOW)["entries"]
                         if e["model"]["name"] == "linear")
            self.assertEqual((entry["status"], entry["decision"]), ("rejected", "reject"))
            self.assertIn("does_not_answer", entry["reasons"])
            self.refused("candidate_does_not_answer", reg.promote, self.first, 2, NOW)
        with mock.patch.object(reg, "works", lambda model: False):
            self.refused("simple_rule_does_not_work", reg.register, reg.empty("synthetic-lab"), self.report,
                         self.models, NOW)

    def test_a_refused_action_changes_nothing(self):
        before = copy.deepcopy(self.first)
        self.refused("moment", reg.promote, self.first, 2, "yesterday")
        reg.promote(self.first, 2, NOW)
        self.assertEqual(self.first, before)


class Cli(unittest.TestCase):
    def test_the_whole_cycle(self):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ml_data.main([folder])
            path = str(Path(folder, "registry.json"))
            Path(folder, "experiment.json").write_text(json.dumps(EXPERIMENT))
            files = [str(Path(folder, n)) for n in ("experiment.json", "card.json", "rows.json")]
            self.assertEqual(reg.main([path, "show"]), 2)
            self.assertEqual(reg.main([path, "register", *files]), 0)
            self.assertEqual(reg.main([path, "promote", "3"]), 2)
            self.assertEqual(reg.main([path, "promote", "2"]), 0)
            self.assertEqual(reg.main([path, "rollback", "--reason", "ask ana@example.com"]), 2)
            self.assertEqual(reg.main([path, "rollback", "--reason", "drill"]), 0)
            out.truncate(0), out.seek(0)
            self.assertEqual(reg.main([path, "show"]), 0)
            self.assertEqual(json.loads(out.getvalue())["in_use"], {"number": 1, "name": "same_week_last_year"})
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()),
                             ["card.json", "experiment.json", "registry.json", "rows.json"])


if __name__ == "__main__":
    unittest.main()
