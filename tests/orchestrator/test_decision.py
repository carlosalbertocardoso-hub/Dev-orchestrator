import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import decision


def facts(**changes):
    """A healthy business; `money`, `unit`, `funnel` and `experiment` are changed key by key."""
    unit = {"ltv_to_cac": 4.0, "payback_months": 5.0}
    base = {
        "experiment": {"project": "demo", "kind": "synthetic", "verdict": "continue", "measures": "payment"},
        "funnel": {"contactos": 40, "respuestas": 10, "reuniones": 4, "propuestas": 3, "clientes": 2},
        "money": {"project": "demo", "kind": "synthetic", "collected_eur": 900.0, "net_cash_eur": 100.0, "overdue_eur": 0.0,
                  "overdue_share": 0.0, "monthly_churn": 0.05, "customer_months": 20, "gross_margin": 0.8,
                  "gross_margin_full": 0.6, "unit": dict(unit), "unit_full": dict(unit)},
        "channel": "works", "blocker": None,
    }
    for key, change in changes.items():
        if key == "unit":
            base["money"]["unit_full"].update(change)
        elif isinstance(base[key], dict) and isinstance(change, dict):
            base[key].update(change)
        else:
            base[key] = change
    return base


def answer(**changes):
    result = decision.decide(facts(**changes))
    return result["decision"], result["reasons"], result["missing"]


class DecisionTest(unittest.TestCase):
    def test_healthy_continues_and_may_grow(self):
        result = decision.decide(facts())
        self.assertEqual((result["decision"], result["reasons"], result["missing"], result["may_grow"]),
                         ("continue", ["collects_with_margin"], [], True))
        self.assertEqual(result["criteria_status"], "proposed")

    def test_good_figures_never_rescue_the_experiment(self):
        self.assertEqual(answer(experiment={"verdict": "stop"}), ("stop", ["experiment_failed"], []))
        self.assertEqual(answer(experiment={"verdict": "insufficient"}), ("gather", [], ["experiment.result"]))
        self.assertEqual(answer(experiment={"verdict": "change"}), ("change", ["experiment_between_thresholds"], []))

    def test_blockers_win_over_everything(self):
        self.assertEqual(answer(blocker="legal"), ("stop", ["blocked_legal"], []))
        self.assertEqual(answer(channel="none"), ("stop", ["no_channel"], []))

    def test_unknown_income_is_not_zero_income(self):
        self.assertEqual(answer(money={"collected_eur": None}), ("gather", [], ["money.collected_eur"]))
        self.assertEqual(answer(money={"collected_eur": 0}), ("change", ["clients_not_paying"], []))

    def test_without_sales_it_says_where_they_get_stuck(self):
        stages = ("clientes", "propuestas", "reuniones", "respuestas", "contactos")
        reasons = ("offer_not_accepted", "meetings_without_offer", "replies_without_meeting",
                   "contacts_without_reply")
        counts = {}
        for stage, reason in zip(stages, reasons):
            counts[stage] = 0
            self.assertEqual(answer(money={"collected_eur": 0}, funnel=counts), ("change", [reason], []))
        counts["contactos"] = 0
        self.assertEqual(answer(money={"collected_eur": 0}, funnel=counts), ("gather", ["nobody_contacted"], []))
        self.assertEqual(answer(money={"collected_eur": 0}, funnel={"clientes": None}),
                         ("gather", [], ["funnel.clientes"]))

    def test_interest_leads_to_a_payment_test_only_while_nobody_was_asked_to_pay(self):
        asked = {"money": {"collected_eur": 0}, "experiment": {"measures": "interest"}}
        self.assertEqual(answer(**asked, funnel={"clientes": 0, "propuestas": 0}),
                         ("continue", ["interest_is_not_payment"], []))
        self.assertEqual(answer(**asked, funnel={"clientes": 0}), ("change", ["offer_not_accepted"], []))
        self.assertEqual(answer(**asked, funnel={"propuestas": 0}), ("change", ["clients_not_paying"], []))

    def test_an_interest_test_between_its_thresholds_does_not_go_on_to_payment(self):
        asked = {"money": {"collected_eur": 0}, "experiment": {"measures": "interest", "verdict": "change"}}
        self.assertEqual(answer(**asked, funnel=dict.fromkeys(("contactos", "respuestas", "reuniones", "propuestas",
                                                               "clientes"), 0)),
                         ("change", ["experiment_between_thresholds", "nobody_contacted"], []))

    def test_it_may_not_grow_without_knowing_what_was_paid(self):
        result = decision.decide(facts(money={"net_cash_eur": None}))
        self.assertEqual((result["decision"], result["missing"], result["may_grow"]),
                         ("continue", ["money.net_cash_eur"], False))

    def test_each_limit_and_its_edge(self):
        cases = (
            ("money", "net_cash_eur", 0, -0.01, "spends_more_than_it_collects"),
            ("money", "overdue_share", 0.2, 0.21, "collects_late"),
            ("money", "gross_margin_full", 0.5, 0.49, "delivery_too_expensive"),
            ("money", "monthly_churn", 0.1, 0.11, "customers_leave"),
            ("unit", "payback_months", 12, 12.1, "acquisition_too_expensive"),
            ("unit", "ltv_to_cac", 3, 2.99, "acquisition_too_expensive"),
        )
        for group, name, allowed, wrong, reason in cases:
            with self.subTest(name):
                self.assertEqual(answer(**{group: {name: allowed}})[0], "continue")
                self.assertEqual(answer(**{group: {name: wrong}}), ("change", [reason], []))

    def test_a_missing_figure_is_asked_for_and_stops_growth(self):
        result = decision.decide(facts(money={"customer_months": 19}))
        self.assertEqual((result["decision"], result["missing"], result["may_grow"]),
                         ("continue", ["money.monthly_churn"], False))
        # Too few customer-months: even a terrible rate is not a conclusion.
        self.assertEqual(answer(money={"customer_months": 3, "monthly_churn": 0.5})[0], "continue")
        self.assertFalse(decision.decide(facts(channel="unproven"))["may_grow"])
        self.assertEqual(answer(money={"gross_margin": None, "gross_margin_full": None})[0], "gather")

    def test_without_the_price_of_the_owner_time_it_may_not_grow(self):
        result = decision.decide(facts(money={"gross_margin_full": None}))
        self.assertEqual((result["decision"], result["missing"], result["may_grow"]),
                         ("continue", ["money.owner_time"], False))

    def test_free_acquisition_and_no_losses_are_not_missing_data(self):
        self.assertEqual(answer(unit={"payback_months": 0, "ltv_to_cac": None}),
                         ("continue", ["collects_with_margin"], []))
        self.assertEqual(answer(money={"monthly_churn": 0}, unit={"ltv_to_cac": None}),
                         ("continue", ["collects_with_margin"], []))

    def test_unknown_customer_months_are_not_enough_to_judge_losses(self):
        self.assertEqual(answer(money={"customer_months": None, "monthly_churn": 0.5}),
                         ("continue", ["collects_with_margin"], ["money.monthly_churn"]))

    def test_a_stuck_sale_is_the_reason_even_between_thresholds(self):
        self.assertEqual(answer(money={"collected_eur": 0}, experiment={"verdict": "change"}),
                         ("change", ["clients_not_paying"], []))

    def test_one_client_and_one_euro_already_count(self):
        self.assertEqual(answer(money={"collected_eur": 0}, funnel={"clientes": 1}), ("change", ["clients_not_paying"], []))
        self.assertEqual(answer(money={"collected_eur": 0.5}), ("continue", ["collects_with_margin"], []))

    def test_the_experiment_is_the_first_reason(self):
        self.assertEqual(answer(experiment={"verdict": "change"}, money={"net_cash_eur": -1, "overdue_share": 1}),
                         ("change", ["experiment_between_thresholds", "spends_more_than_it_collects", "collects_late"], []))

    def test_criteria_are_the_owners_to_change(self):
        criteria = copy.deepcopy(decision.load_criteria())
        criteria.update(status="approved", approved_at="2026-12-25")
        criteria["values"]["min_gross_margin"] = 0.7
        result = decision.decide(facts(), criteria)
        self.assertEqual((result["decision"], result["criteria_status"]), ("change", "approved"))


class RefusalTest(unittest.TestCase):
    def test_facts(self):
        cases = {
            "facts_of_two_projects": {"money": {"project": "other"}}, "facts_of_two_kinds": {"money": {"kind": "real"}},
            "facts_funnel": {"funnel": {"clientes": -1}}, "facts_channel": {"channel": None},
            "facts_blocker": {"blocker": "mood"}, "facts_experiment": {"experiment": {"verdict": "yes"}},
            "facts_money": {"money": {"collected_eur": "900"}},
        }
        for code, change in cases.items():
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                decision.decide(facts(**change))
        with self.assertRaisesRegex(ValueError, "facts_keys"):
            decision.decide({})

    def test_facts_that_lack_a_figure_are_not_judged(self):
        for part, name, code in (("experiment", "measures", "facts_experiment"), ("experiment", "kind", "facts_experiment"),
                                 ("money", "net_cash_eur", "facts_money"), ("money", "unit_full", "facts_money")):
            broken = facts()
            del broken[part][name]
            with self.subTest(name), self.assertRaisesRegex(ValueError, f"^{code}$"):
                decision.decide(broken)
        broken = facts()
        del broken["money"]["unit"]["payback_months"]
        with self.assertRaisesRegex(ValueError, "^facts_money$"):
            decision.decide(broken)
        for change in ({"measures": "likes"}, {"kind": "guess"}):
            with self.subTest(change), self.assertRaisesRegex(ValueError, "^facts_experiment$"):
                decision.decide(facts(experiment=change))

    def test_limits_that_would_switch_the_rule_off(self):
        good = decision.load_criteria()
        for name, value in (("max_payback_months", -1), ("min_ltv_to_cac", None), ("min_customer_months", True),
                            ("max_overdue_share", 1.1)):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "^criteria_values$"):
                decision.check_criteria({**good, "values": {**good["values"], name: value}})
        edge = {**good, "values": {**good["values"], "min_gross_margin": 1, "min_customer_months": 0}}
        self.assertEqual(decision.check_criteria(edge), edge)
        with self.assertRaisesRegex(ValueError, "^criteria_approved_at$"):
            decision.check_criteria({**good, "status": "approved", "approved_at": "yesterday"})

    def test_criteria(self):
        good = decision.load_criteria()
        for code, change in (("criteria_keys", {"extra": 1}), ("criteria_status", {"status": "final"}),
                             ("criteria_approved_at", {"status": "approved"}), ("criteria_values", {"values": {}}),
                             ("criteria_values", {"values": {**good["values"], "min_gross_margin": 1.1}})):
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                decision.check_criteria({**good, **change})


class CommandTest(unittest.TestCase):
    def test_a_missing_file_is_named_as_such(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = decision.main(["/nonexistent/SENTINEL.json"])
        self.assertEqual((code, err.getvalue()), (2, "decision refused: FileNotFoundError\n"))

    def test_accepted_and_refused_without_repeating_the_input(self):
        def run(content):
            out, err = io.StringIO(), io.StringIO()
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, "facts.json")
                path.write_text(content, encoding="utf-8")
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = decision.main([str(path)])
            return code, out.getvalue(), err.getvalue()
        code, out, err = run(json.dumps(facts()))
        self.assertEqual((code, json.loads(out), err), (0, decision.decide(facts()), ""))
        for bad in ("SENTINEL", '{"SENTINEL": 1}', json.dumps(facts(funnel={"SENTINEL": 1}))):
            code, out, err = run(bad)
            self.assertEqual((code, out), (2, ""))
            self.assertRegex(err, r"\Adecision refused: \w+\n\Z")
            self.assertNotIn("SENTINEL", err)


if __name__ == "__main__":
    unittest.main()
