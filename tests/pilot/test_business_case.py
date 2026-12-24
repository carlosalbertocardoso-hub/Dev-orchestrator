import contextlib
import copy
import datetime
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from orchestrator import business_case, experiment  # noqa: E402

EXAMPLE = ROOT / "docs/ejemplos/negocio/caso.json"


class CaseTest(unittest.TestCase):
    """Here and not in tests/orchestrator: the executor's sandbox does not copy docs/."""

    def setUp(self):
        self.case = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def decide(self, case=None):
        chosen = business_case.run(case or self.case)["decision"]
        return chosen["decision"], chosen["reasons"], chosen["missing"]

    def refuse(self, code):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            business_case.run(self.case)

    def test_the_documented_example_by_hand(self):
        report = business_case.run(self.case)
        self.assertEqual(report["opportunity"]["strength"], 3)
        self.assertEqual((report["experiment"]["verdict"], report["experiment"]["rate"]), ("continue", 0.4))
        self.assertEqual(report["funnel"], {"contactos": 40, "respuestas": 18, "reuniones": 12, "propuestas": 10,
                                            "clientes": 5})
        money = report["money"]
        # Eight payments of 90; 48 of delivery and 12 hours at 20; 100 of selling and 20 hours, for five customers.
        self.assertEqual((money["collected_eur"], money["overdue_eur"], money["net_cash_eur"]), (720, 90, 452))
        self.assertEqual((money["gross_margin_full"], money["cac_full_eur"], money["break_even_customers"]),
                         (0.6, 100, 2))
        self.assertEqual(self.decide(), ("continue", ["collects_with_margin"], ["money.monthly_churn"]))
        self.assertFalse(report["decision"]["may_grow"])
        self.assertEqual(report["lesson"]["expires_at"], "2026-08-28")
        self.assertEqual(len(report["earlier_lessons"]), 1)

    def test_same_data_same_answer(self):
        before = copy.deepcopy(self.case)
        self.assertEqual(business_case.run(self.case), business_case.run(self.case))
        self.assertEqual(self.case, before)

    def test_missing_payments_are_not_zero_payments(self):
        self.case["book"]["receipts"] = None
        self.assertEqual(self.decide(), ("gather", [], ["money.collected_eur"]))
        self.case["book"]["receipts"] = []
        self.case["result"]["successes"] = 0
        self.assertEqual(self.decide(), ("stop", ["experiment_failed"], []))

    def test_the_rule_cannot_be_lowered_afterwards(self):
        self.case["result"]["successes"] = 1  # 10 %: between the two thresholds
        self.assertEqual(self.decide(), ("change", ["experiment_between_thresholds"], ["money.monthly_churn"]))
        self.case["plan"]["continue_from"] = 0.1
        self.refuse("result_of_another_plan")

    def test_the_owner_time_changes_the_answer(self):
        self.case["book"]["owner"]["hour_eur"] = 30
        self.assertEqual(self.decide()[:2], ("change", ["delivery_too_expensive"]))

    def test_only_synthetic(self):
        self.case["kind"] = "real"
        self.refuse("only_synthetic_cases")
        self.case["kind"] = "synthetic"
        self.case["book"]["kind"] = "real"
        self.refuse("case_mixes_kinds")

    def test_pieces_that_contradict_each_other(self):
        def lose_a_customer(case):
            case["weeks"][3]["counts"]["clientes"] = 1

        def invent_payments(case):
            case["result"]["successes"] = 5  # the fifth never paid

        def skip_a_week(case):
            del case["weeks"][1]

        def not_chosen(case):
            case["opportunity"]["decision"] = "pending"

        def before_it_happened(case):
            case["as_of"] = "2026-02-20"

        def short_book(case):
            case["book"].update(period_start="2026-02-01")
            case["book"]["payments"] = []

        for change, code in ((lose_a_customer, "clients_do_not_match_the_book"),
                             (invent_payments, "payments_do_not_match_the_book"),
                             (skip_a_week, "weeks_not_consecutive"), (not_chosen, "opportunity_not_chosen"),
                             (before_it_happened, "case_as_of"), (short_book, "book_does_not_cover_the_experiment")):
            with self.subTest(code):
                self.setUp()
                change(self.case)
                self.refuse(code)

    def test_weeks_outside_the_experiment(self):
        for move in (-7, 7):
            self.setUp()
            for week in self.case["weeks"]:
                day = datetime.date.fromisoformat(week["start"]) + datetime.timedelta(days=move)
                week["start"] = day.isoformat()
            with self.subTest(move=move):
                self.refuse("weeks_outside_the_experiment")

    def test_weeks_that_cannot_be_added(self):
        for weeks, code in (([], "weeks"), ({}, "weeks"), ([{"start": "2026-01-05"}], "weeks_keys"), (["x"], "weeks_keys")):
            self.case["weeks"] = weeks
            with self.subTest(weeks=weeks):
                self.refuse(code)

    def test_the_book_may_cover_exactly_the_days_of_the_experiment(self):
        plan, book = self.case["plan"], self.case["book"]
        for start, end, accepted in (("2026-01-01", "2026-02-28", True), ("2026-01-02", "2026-02-28", False),
                                     ("2026-01-01", "2026-02-27", False)):
            counts = {"clientes": None}
            result = {**self.case["result"], "successes": None}
            dates = {**plan, "start": "2026-01-01", "end": "2026-02-28"}
            covered = {**book, "period_start": start, "period_end": end}
            with self.subTest(start=start, end=end):
                if accepted:
                    business_case._agree(dates, result, counts, covered)
                else:
                    with self.assertRaisesRegex(ValueError, "^book_does_not_cover_the_experiment$"):
                        business_case._agree(dates, result, counts, covered)

    def test_only_a_payment_seen_by_the_reading_date_is_a_success(self):
        fourth = next(r for r in self.case["book"]["receipts"] if r["invoice"] == "f4-1")
        fourth["date"] = "2026-02-02"  # the day it was read
        business_case.run(self.case)
        fourth["date"] = "2026-02-03"
        self.refuse("payments_do_not_match_the_book")

    def test_interest_is_not_checked_against_the_payments(self):
        self.case["plan"]["measures"] = "interest"
        self.case["result"].update(plan=experiment.fingerprint(self.case["plan"]), successes=10)
        self.assertEqual(business_case.run(self.case)["experiment"]["verdict"], "continue")

    def test_a_case_can_be_read_the_day_its_result_was(self):
        self.case["result"]["read_at"] = self.case["as_of"]
        business_case.run(self.case)
        self.case["result"]["read_at"] = "2026-03-02"
        self.refuse("case_as_of")

    def test_without_a_list_of_customers_there_is_nothing_to_contradict(self):
        self.case["book"]["customers"] = None
        self.assertIsNone(business_case.run(self.case)["money"]["new_customers"])
        self.setUp()
        for week in self.case["weeks"]:
            week["counts"]["clientes"] = None
        self.assertIsNone(business_case.run(self.case)["funnel"]["clientes"])

    def test_nothing_comes_from_the_future(self):
        evidence = self.case["opportunity"]["evidence"][0]
        evidence["date"] = self.case["as_of"]
        business_case.run(self.case)
        evidence["date"] = "2026-03-02"
        self.refuse("evidence_in_the_future")

    def test_a_lesson_says_what_was_missing(self):
        self.case["book"]["receipts"] = None
        self.assertEqual(business_case.run(self.case)["lesson"]["reasons"], ["money.collected_eur"])

    def test_lessons_that_cannot_be_trusted(self):
        lesson = self.case["lessons"][0]
        for lessons, code in (({}, "lessons"), ([{}], "lesson_keys"), ([{**lesson, "project": "Mi Taller"}], "lesson_keys"),
                              ([{**lesson, "decision": "grow"}], "lesson_decision"),
                              ([{**lesson, "reasons": "x"}], "lesson_decision"),
                              ([{**lesson, "expires_at": lesson["created_at"]}], "lesson_dates")):
            self.case["lessons"] = lessons
            with self.subTest(code):
                self.refuse(code)

    def test_an_unknown_week_leaves_the_total_unknown(self):
        self.case["weeks"][0]["counts"]["respuestas"] = None
        report = business_case.run(self.case)
        self.assertIsNone(report["funnel"]["respuestas"])
        self.assertIsNone(report["rates"]["respuestas_por_contacto"])

    def test_lessons_expire_and_stay_in_their_project(self):
        lesson = self.case["lessons"][0]
        self.case["lessons"] = [lesson, dict(lesson), {**lesson, "expires_at": "2026-03-01"},
                                {**lesson, "project": "otro"}, {**lesson, "kind": "real"},
                                {**lesson, "created_at": "2026-03-02"}]
        self.assertEqual(business_case.run(self.case)["earlier_lessons"], [lesson])
        today = {**lesson, "created_at": self.case["as_of"]}
        self.case["lessons"] = [today]
        self.assertEqual(business_case.run(self.case)["earlier_lessons"], [today])

    def test_the_plan_of_the_example_was_not_touched(self):
        self.assertEqual(self.case["result"]["plan"], experiment.fingerprint(self.case["plan"]))

    def test_command(self):
        def run(path):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return business_case.main([str(path)]), out.getvalue(), err.getvalue()
        code, out, err = run(EXAMPLE)
        self.assertEqual((code, json.loads(out), err), (0, business_case.run(self.case), ""))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "case.json")
            self.case["opportunity"]["decision"] = "SENTINEL"
            for bad in ("SENTINEL", '{"SENTINEL": 1}', json.dumps(self.case)):
                path.write_text(bad, encoding="utf-8")
                code, out, err = run(path)
                self.assertEqual((code, out), (2, ""))
                self.assertRegex(err, r"\Abusiness case refused: \w+\n\Z")
                self.assertNotIn("SENTINEL", err)


if __name__ == "__main__":
    unittest.main()
