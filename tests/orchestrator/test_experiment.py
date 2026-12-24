import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import experiment


def plan(**changes):
    return {"id": "exp-1", "project": "demo", "kind": "synthetic", "segment": "Talleres ficticios",
            "offer": "Aviso de citas", "price_eur": 90, "because": "Dos quejas repetidas", "method": "manual_service",
            "measures": "payment", "success": "Paga el primer mes", "registered_at": "2026-01-02",
            "start": "2026-01-05", "end": "2026-02-01", "min_sample": 10, "continue_from": 0.2,
            "stop_below": 0.1, "max_cost_eur": 100, **changes}


def result(of=None, **changes):
    return {"plan": experiment.fingerprint(of or plan()), "read_at": "2026-02-02", "sample": 10, "successes": 2,
            "cost_eur": 40, **changes}


class VerdictTest(unittest.TestCase):
    def verdict(self, **changes):
        answer = experiment.evaluate(plan(), result(**changes))
        return answer["verdict"], answer["reasons"]

    def test_the_limits_belong_to_the_better_side(self):
        self.assertEqual(self.verdict(successes=2), ("continue", ["reached_continue"]))
        self.assertEqual(self.verdict(successes=1), ("change", ["between_thresholds"]))
        self.assertEqual(self.verdict(successes=0), ("stop", ["below_stop"]))

    def test_a_confirmed_zero_and_an_unknown_are_different(self):
        self.assertEqual(self.verdict(successes=0)[0], "stop")
        self.assertEqual(self.verdict(successes=None), ("insufficient", ["result_unknown"]))
        self.assertEqual(self.verdict(sample=None), ("insufficient", ["result_unknown"]))

    def test_too_few_or_too_early_gives_no_conclusion(self):
        self.assertEqual(self.verdict(sample=9, successes=9), ("insufficient", ["sample_too_small"]))
        self.assertEqual(self.verdict(sample=0, successes=0), ("insufficient", ["sample_too_small"]))
        # The last day still counts: the result is read when it is over.
        self.assertEqual(self.verdict(read_at="2026-02-01", successes=9), ("insufficient", ["not_finished"]))

    def test_the_rule_cannot_change_after_the_result(self):
        with self.assertRaisesRegex(ValueError, "result_of_another_plan"):
            experiment.evaluate(plan(continue_from=0.1), result())

    def test_budget_is_reported_apart_and_unknown_stays_unknown(self):
        for cost, expected in ((100, False), (100.01, True), (None, None)):
            answer = experiment.evaluate(plan(), result(cost_eur=cost))
            self.assertIs(answer["over_budget"], expected)
            self.assertEqual(answer["verdict"], "continue")

    def test_interval_against_published_values(self):
        # Wilson score interval, 95 %: 2 of 10 is 5.7 % to 51.0 %; 0 of 10 is 0 % to 27.8 %.
        self.assertEqual(experiment.interval(2, 10), [0.0567, 0.5098])
        self.assertEqual(experiment.interval(0, 10), [0.0, 0.2775])
        self.assertEqual(experiment.interval(10, 10)[1], 1.0)


class RefusalTest(unittest.TestCase):
    def test_plans(self):
        cases = {
            "plan_keys": {"extra": 1}, "plan_alias": {"id": "Exp 1"}, "plan_kind": {"kind": "demo"},
            "plan_segment": {"segment": " "}, "plan_offer_private": {"offer": "Escribe a ana@example.com"},
            "plan_method": {"method": "ads"}, "plan_measures": {"measures": "likes"},
            "plan_price_eur": {"price_eur": None}, "plan_max_cost_eur": {"max_cost_eur": -1},
            "plan_dates": {"registered_at": "2026-01-06"}, "plan_end": {"end": "2026-02-30"},
            "plan_min_sample": {"min_sample": 0}, "plan_thresholds": {"stop_below": 0.3},
        }
        for code, change in cases.items():
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                experiment.check_plan(plan(**change))
        for bad in (True, "0.2", float("nan"), 0, 1.1):  # 0 would call any result a success
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "plan_thresholds"):
                experiment.check_plan(plan(continue_from=bad, stop_below=0))

    def test_what_a_plan_may_say_at_its_edges(self):
        edge = plan(registered_at="2026-01-05", end="2026-01-05", min_sample=1, price_eur=0, max_cost_eur=0,
                    stop_below=1, continue_from=1)
        self.assertEqual(experiment.check_plan(edge), edge)
        for code, change in (("plan_alias", {"project": "Mi Taller"}), ("plan_dates", {"end": "2026-01-04"}),
                             ("plan_min_sample", {"min_sample": 1.5}), ("plan_min_sample", {"min_sample": True}),
                             ("plan_thresholds", {"stop_below": None}), ("plan_thresholds", {"stop_below": -0.1}),
                             ("plan_because_private", {"because": "gh" + "p_" + "A" * 24})):
            with self.subTest(change), self.assertRaisesRegex(ValueError, f"^{code}$"):
                experiment.check_plan(plan(**change))
        with self.assertRaisesRegex(ValueError, "^result_successes$"):
            experiment.evaluate(plan(), result(successes=-1))

    def test_results(self):
        cases = {
            "result_keys": {"extra": 1}, "result_read_at": {"read_at": None}, "result_sample": {"sample": True},
            "result_successes": {"successes": 1.0}, "result_cost_eur": {"cost_eur": float("inf")},
            "result_more_successes_than_sample": {"successes": 11},
        }
        for code, change in cases.items():
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                experiment.evaluate(plan(), result(**change))


class CommandTest(unittest.TestCase):
    def run_command(self, *contents, command="result"):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for number, content in enumerate(contents):
                paths.append(str(Path(folder, f"{number}.json")))
                Path(paths[-1]).write_text(content, encoding="utf-8")
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = experiment.main([command, *paths])
        return code, out.getvalue(), err.getvalue()

    def test_plan_then_result(self):
        code, out, _ = self.run_command(json.dumps(plan()), command="plan")
        self.assertEqual((code, json.loads(out)["plan"]), (0, experiment.fingerprint(plan())))
        code, out, _ = self.run_command(json.dumps(plan()), json.dumps(result()))
        self.assertEqual((code, json.loads(out)["verdict"]), (0, "continue"))

    def test_refused_without_repeating_the_input(self):
        for bad in ("SENTINEL", '{"SENTINEL": 1}', '{"plan": 1, "plan": "SENTINEL"}', "[" * 100000):
            code, out, err = self.run_command(json.dumps(plan()), bad)
            self.assertEqual((code, out), (2, ""))
            self.assertRegex(err, r"\Aexperiment refused: \w+\n\Z")
            self.assertNotIn("SENTINEL", err)


if __name__ == "__main__":
    unittest.main()
