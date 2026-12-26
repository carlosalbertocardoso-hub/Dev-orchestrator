import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import cashflow


def customer(name, since="2025-12-01", until=None, monthly=100):
    return {"id": name, "since": since, "until": until, "monthly_eur": monthly}


def book(**changes):
    """Two months. Worked out by hand: four old customers, two new ones, one lost in February."""
    return copy.deepcopy({
        "project": "demo", "kind": "synthetic", "period_start": "2026-01-01", "period_end": "2026-02-28",
        "as_of": "2026-03-01", "opening_cash": 1000,
        "customers": [customer("c1"), customer("c2"), customer("c3"), customer("c4", until="2026-02-15"),
                      customer("c5", "2026-01-10"), customer("c6", "2026-02-10")],
        "invoices": [
            {"id": "f0", "customer": "c1", "date": "2025-12-01", "due": "2025-12-15", "amount": 100},
            {"id": "f1", "customer": "c1", "date": "2026-01-01", "due": "2026-01-15", "amount": 600},
            {"id": "f2", "customer": "c2", "date": "2026-02-01", "due": "2026-02-15", "amount": 200},
            {"id": "f3", "customer": "c3", "date": "2026-02-20", "due": "2026-03-20", "amount": 50}],
        "receipts": [
            {"invoice": "f0", "date": "2025-12-10", "type": "collection", "amount": 100},
            {"invoice": "f1", "date": "2026-01-10", "type": "collection", "amount": 600},
            {"invoice": "f1", "date": "2026-02-10", "type": "refund", "amount": 100}],
        "payments": [
            {"date": "2026-01-05", "category": "acquisition", "amount": 80},
            {"date": "2026-01-06", "category": "delivery", "amount": 100},
            {"date": "2026-02-06", "category": "fixed", "amount": 480},
            {"date": "2026-02-07", "category": "tax", "amount": 40}],
        "owner": {"acquisition_hours": 6, "delivery_hours": 10, "hour_eur": 20},
        **changes})


class FiguresTest(unittest.TestCase):
    def test_the_whole_book_by_hand(self):
        self.assertEqual(cashflow.compute(book()), {
            "project": "demo", "kind": "synthetic", "period": ["2026-01-01", "2026-02-28"], "months": 2,
            "invoiced_eur": 850.0, "collected_eur": 500.0,  # December is neither
            "overdue_eur": 300.0, "overdue_share": 0.3333,  # f1 lacks 100 and f2 200, of 900 due
            "paid_eur": 700.0, "net_cash_eur": -200.0, "closing_cash_eur": 800.0, "runway_months": 8.0,
            "active_customers": 5, "new_customers": 2, "mrr_eur": 500.0,
            "monthly_churn": 0.1111, "customer_months": 9,  # one lost of 4 in January plus 5 in February
            "gross_margin": 0.8, "gross_margin_full": 0.4, "cac_eur": 40.0, "cac_full_eur": 100.0,
            "monthly_fixed_eur": 240.0, "break_even_customers": 6, "break_even_possible": True,
            "break_even_basis": "full",
            "unit": {"monthly_contribution": 80.0, "lifetime_value": 720.0, "ltv_to_cac": 18.0, "payback_months": 0.5},
            "unit_full": {"monthly_contribution": 40.0, "lifetime_value": 360.0, "ltv_to_cac": 3.6,
                          "payback_months": 2.5},
        })

    def test_a_missing_list_is_not_an_empty_one(self):
        unknown = cashflow.compute(book(receipts=None))
        for name in ("collected_eur", "net_cash_eur", "closing_cash_eur", "overdue_eur", "gross_margin"):
            self.assertIsNone(unknown[name], name)
        nothing = cashflow.compute(book(receipts=[]))
        self.assertEqual((nothing["collected_eur"], nothing["net_cash_eur"], nothing["overdue_eur"]), (0, -700, 900))
        self.assertIsNone(nothing["gross_margin"])

    def test_one_unknown_amount_makes_the_total_unknown(self):
        data = book()
        data["payments"][1]["amount"] = None
        figures = cashflow.compute(data)
        for name in ("paid_eur", "net_cash_eur", "gross_margin", "gross_margin_full"):
            self.assertIsNone(figures[name], name)
        self.assertEqual((figures["collected_eur"], figures["cac_eur"]), (500, 40))

    def test_the_owner_time_is_never_free_by_omission(self):
        figures = cashflow.compute(book(owner={"acquisition_hours": 6, "delivery_hours": None, "hour_eur": None}))
        self.assertEqual((figures["cac_eur"], figures["break_even_basis"], figures["break_even_customers"]),
                         (40, "paid", 3))  # 240 / 80 is exactly three
        for name in ("cac_full_eur", "gross_margin_full"):
            self.assertIsNone(figures[name], name)
        none = cashflow.compute(book(owner={"acquisition_hours": 0, "delivery_hours": 0, "hour_eur": None}))
        self.assertEqual((none["cac_full_eur"], none["gross_margin_full"]), (40, 0.8))

    def test_no_new_customers_no_losses_and_no_history(self):
        steady = cashflow.compute(book(customers=[customer("c1"), customer("c2"), customer("c3")]))
        self.assertIsNone(steady["cac_eur"])
        self.assertEqual(steady["monthly_churn"], 0)
        self.assertIsNone(steady["unit"]["lifetime_value"])  # nobody left yet: not an endless customer
        self.assertEqual(steady["unit"]["monthly_contribution"], 80)
        fresh = [customer(c, "2026-02-10") for c in ("c1", "c2", "c3")]
        figures = cashflow.compute(book(customers=fresh))
        self.assertEqual((figures["monthly_churn"], figures["customer_months"]), (None, 0))

    def test_who_comes_and_leaves_within_a_month_is_lost_too(self):
        steady = [customer("c1"), customer("c2"), customer("c3")]
        brief = cashflow.compute(book(customers=[*steady, customer("c4", "2026-01-10", "2026-01-20")]))
        self.assertEqual((brief["customer_months"], brief["monthly_churn"]), (7, 0.1429))  # one of 4 + 3
        boundary = cashflow.compute(book(customers=[*steady, customer("c4", "2026-01-10", "2026-02-01")]))
        self.assertEqual(boundary["monthly_churn"], 0.1429)
        stays = cashflow.compute(book(customers=[*steady, customer("c4", "2026-01-10", "2026-02-02")]))
        self.assertEqual(stays["monthly_churn"], 0.1429)  # there on 1 February and lost in February, once

    def test_a_customer_leaving_on_the_first_of_a_month_is_lost_once(self):
        def churn(until):
            rows = [customer("c1", until=until), customer("c2"), customer("c3")]
            return cashflow.compute(book(customers=rows))
        self.assertEqual(churn("2026-02-01")["monthly_churn"], 0.2)  # one of three plus two
        self.assertEqual(churn("2026-03-01")["monthly_churn"], 0.1667)
        self.assertEqual(churn("2026-03-01")["active_customers"], 3)  # served until the last day
        self.assertEqual(churn("2026-03-02")["monthly_churn"], 0)

    def test_selling_below_cost_never_breaks_even(self):
        data = book()
        data["payments"][1]["amount"] = 600
        figures = cashflow.compute(data)
        self.assertEqual((figures["gross_margin"], figures["break_even_possible"]), (-0.2, False))
        self.assertIsNone(figures["break_even_customers"])
        self.assertIsNone(figures["unit"]["lifetime_value"])

    def test_one_off_customers_do_not_dilute_the_recurring_fee(self):
        data = book()
        data["customers"].append(customer("once", "2026-01-05", monthly=0))
        figures = cashflow.compute(data)
        self.assertEqual((figures["mrr_eur"], figures["active_customers"], figures["new_customers"]), (500, 6, 3))
        self.assertEqual(figures["unit"]["monthly_contribution"], 80)

    def test_cents_add_up_exactly(self):
        payments = [{"date": "2026-01-05", "category": "other", "amount": 0.1}] * 3
        self.assertEqual(cashflow.compute(book(payments=payments))["paid_eur"], 0.3)

    def test_the_first_and_the_last_day_of_the_period_count(self):
        figures = cashflow.compute(book(
            customers=[customer("c1", "2026-01-01"), customer("c2", "2026-02-28"), customer("c3", until="2026-03-01")],
            invoices=[{"id": "f1", "customer": "c1", "date": "2026-01-01", "due": "2026-01-01", "amount": 100},
                      {"id": "f2", "customer": "c2", "date": "2026-02-28", "due": "2026-02-28", "amount": 40}],
            receipts=[{"invoice": "f1", "date": "2026-01-01", "type": "collection", "amount": 60},
                      {"invoice": "f1", "date": "2026-02-28", "type": "collection", "amount": 40}],
            payments=[{"date": "2026-01-01", "category": "fixed", "amount": 10},
                      {"date": "2026-02-28", "category": "fixed", "amount": 20}]))
        self.assertEqual((figures["invoiced_eur"], figures["collected_eur"], figures["paid_eur"], figures["overdue_eur"]),
                         (140, 100, 30, 40))
        self.assertEqual((figures["new_customers"], figures["active_customers"]), (2, 3))
        # c1 was there on the first day of both months, and so was c3, who left after the last one.
        self.assertEqual((figures["customer_months"], figures["monthly_churn"]), (4, 0.25))

    def test_a_period_across_two_years(self):
        figures = cashflow.compute(book(period_start="2025-11-01", customers=[customer("c1", "2025-11-01")],
                                        invoices=[], receipts=[], payments=[]))
        self.assertEqual((figures["months"], figures["customer_months"]), (4, 4))

    def test_no_income_has_no_margin(self):
        data = book()
        data["receipts"][2]["amount"] = 600  # everything collected was given back
        figures = cashflow.compute(data)
        self.assertEqual((figures["collected_eur"], figures["gross_margin"], figures["break_even_possible"]), (0, None, None))

    def test_each_cost_without_its_payments_is_unknown(self):
        figures = cashflow.compute(book(payments=None))
        for name in ("paid_eur", "cac_eur", "cac_full_eur", "gross_margin", "gross_margin_full", "monthly_fixed_eur",
                     "break_even_customers", "net_cash_eur", "runway_months"):
            self.assertIsNone(figures[name], name)

    def test_only_a_missing_list_of_customers_is_unknown(self):
        unknown = cashflow.compute(book(customers=None))
        for name in ("active_customers", "new_customers", "mrr_eur", "monthly_churn", "cac_eur", "customer_months"):
            self.assertIsNone(unknown[name], name)
        self.assertEqual(unknown["collected_eur"], 500)
        fee = book()
        fee["customers"][0]["monthly_eur"] = None
        figures = cashflow.compute(fee)
        self.assertEqual((figures["mrr_eur"], figures["active_customers"], figures["break_even_customers"]), (None, 5, None))

    def test_an_unknown_refund_leaves_the_income_unknown(self):
        data = book()
        data["receipts"][2]["amount"] = None
        figures = cashflow.compute(data)
        self.assertEqual((figures["collected_eur"], figures["overdue_eur"]), (None, None))

    def test_selling_at_cost_never_breaks_even(self):
        data = book()
        data["payments"][1]["amount"] = 500
        self.assertIs(cashflow.compute(data)["break_even_possible"], False)

    def test_runway_only_when_money_is_being_lost(self):
        self.assertIsNone(cashflow.compute(book(payments=[]))["runway_months"])
        self.assertEqual(cashflow.compute(book(opening_cash=-50))["runway_months"], 0)
        self.assertIsNone(cashflow.compute(book(opening_cash=None))["runway_months"])

    def test_one_cent_a_month_already_counts(self):
        nobody = {"acquisition_hours": 0, "delivery_hours": 0, "hour_eur": None}
        tiny = cashflow.compute(book(
            opening_cash=0, owner=nobody, customers=[customer("c1", monthly=0.01)],
            invoices=[{"id": "f1", "customer": "c1", "date": "2026-01-01", "due": "2026-01-01", "amount": 0.01}],
            receipts=[{"invoice": "f1", "date": "2026-01-01", "type": "collection", "amount": 0.01}],
            payments=[{"date": "2026-01-02", "category": "fixed", "amount": 0.03}]))
        self.assertEqual((tiny["gross_margin"], tiny["break_even_possible"], tiny["break_even_customers"]), (1, True, 2))
        self.assertEqual((tiny["closing_cash_eur"], tiny["runway_months"]), (-0.02, 0))  # loses one cent a month
        self.assertEqual(tiny["unit"]["monthly_contribution"], 0.01)

        half = book(customers=[customer("c1", monthly=0.01), customer("c2", monthly=0), customer("c3", monthly=0)],
                    owner=nobody)
        half["payments"][1]["amount"] = 250
        self.assertIs(cashflow.compute(half)["break_even_possible"], True)  # half a cent of contribution

    def test_a_margin_of_zero_is_known(self):
        data = book(owner={"acquisition_hours": 0, "delivery_hours": 0, "hour_eur": None})
        data["payments"][1]["amount"] = 500
        figures = cashflow.compute(data)
        self.assertEqual((figures["gross_margin"], figures["break_even_possible"]), (0, False))
        self.assertEqual(figures["unit"]["monthly_contribution"], 0)

    def test_what_is_due_and_what_is_late(self):
        def share(amount, paid):
            return cashflow.compute(book(
                invoices=[{"id": "f1", "customer": "c1", "date": "2026-01-01", "due": "2026-01-01", "amount": amount}],
                receipts=[{"invoice": "f1", "date": "2026-01-01", "type": "collection", "amount": paid}]))["overdue_share"]
        self.assertEqual((share(1, 1), share(1, 0.99), share(1, 0)), (0, 0.01, 1))
        self.assertEqual(cashflow.compute(book(invoices=[], receipts=[]))["overdue_share"], 0)

    def test_the_first_day_without_service_may_be_the_last_of_the_period(self):
        figures = cashflow.compute(book(customers=[customer("c1", until="2026-02-28"), customer("c2"), customer("c3")]))
        self.assertEqual((figures["active_customers"], figures["mrr_eur"]), (2, 200))

    def test_figures_keep_their_decimals(self):
        three = [customer(name, "2026-01-10") for name in ("c1", "c2", "c3")]
        self.assertEqual(cashflow.compute(book(customers=three))["cac_eur"], 26.67)
        self.assertEqual(cashflow.compute(book(opening_cash=533))["runway_months"], 3.3)

    def test_the_months_of_a_period_across_two_years(self):
        months = cashflow.read(book(period_start="2025-11-01"))["months"]
        self.assertEqual([str(month) for month in months], ["2025-11-01", "2025-12-01", "2026-01-01", "2026-02-01"])


class RefusalTest(unittest.TestCase):
    def test_books(self):
        cases = {
            "book_keys": {"extra": 1}, "book_project": {"project": "Mi negocio"}, "book_kind": {"kind": None},
            "book_not_whole_months": {"period_start": "2026-01-02"}, "opening_cash": {"opening_cash": True},
            "opening_cash_decimals": {"opening_cash": 1.005}, "book_period_not_finished": {"as_of": "2026-02-28"},
            "customers_list": {"customers": {}}, "receipts_without_invoices": {"invoices": None},
            "owner_keys": {"owner": {}},
            "owner_number": {"owner": {"acquisition_hours": -1, "delivery_hours": 0, "hour_eur": 0}},
        }
        for code, change in cases.items():
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                cashflow.compute(book(**change))
        with self.assertRaisesRegex(ValueError, "^opening_cash$"):
            cashflow.compute(book(opening_cash=10 ** 13))
        with self.assertRaisesRegex(ValueError, "^opening_cash$"):
            cashflow.compute(book(opening_cash=10 ** 12 + 1))
        self.assertEqual(cashflow.compute(book(opening_cash=10 ** 12))["closing_cash_eur"], 10 ** 12 - 200)

    def test_periods_that_are_not_whole_months(self):
        for start, end in (("2026-01-01", "2026-02-27"), ("2026-02-01", "2026-01-31"), ("2026-01-15", "2026-01-31")):
            with self.subTest(end=end), self.assertRaisesRegex(ValueError, "^book_not_whole_months$"):
                cashflow.compute(book(period_start=start, period_end=end))

    def test_rows(self):
        cases = [
            ("customers_keys", "customers", {"name": "x"}), ("customers_id", "customers", {"id": "c2"}),
            ("customers_until", "customers", {"until": "2025-12-01"}),
            ("customers_after_the_period", "customers", {"since": "2026-03-01"}),
            ("customers_monthly_eur", "customers", {"monthly_eur": -1}),
            ("invoices_customer", "invoices", {"customer": "nobody"}), ("invoices_id", "invoices", {"id": "f1"}),
            ("invoices_due", "invoices", {"due": "2025-11-30"}), ("invoices_amount", "invoices", {"amount": "100"}),
            ("invoices_after_the_period", "invoices", {"date": "2026-03-01"}),
            ("receipts_invoice", "receipts", {"invoice": "f9"}), ("receipts_type", "receipts", {"type": "promise"}),
            ("receipts_above_invoice", "receipts", {"amount": 100.01}),
            ("receipts_refund_above_collection", "receipts", {"type": "refund"}),
            ("receipts_after_the_period", "receipts", {"date": "2026-03-01"}),
            ("payments_outside_the_period", "payments", {"date": "2025-12-31"}),
            ("payments_category", "payments", {"category": "ads"}),
            ("payments_amount", "payments", {"amount": float("nan")}),
        ]
        for code, name, change in cases:
            data = book()
            data[name][0].update(change)
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                cashflow.compute(data)


class CommandTest(unittest.TestCase):
    def run_command(self, content):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "book.json")
            path.write_text(content, encoding="utf-8")
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cashflow.main([str(path)])
        return code, out.getvalue(), err.getvalue()

    def test_accepted(self):
        code, out, err = self.run_command(json.dumps(book()))
        self.assertEqual((code, json.loads(out), err), (0, cashflow.compute(book()), ""))

    def test_a_missing_file_is_named_as_such(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cashflow.main(["/nonexistent/SENTINEL.json"])
        self.assertEqual((code, err.getvalue()), (2, "cashflow refused: FileNotFoundError\n"))

    def test_refused_without_repeating_the_input(self):
        for bad in ("SENTINEL", '{"SENTINEL": 1}', json.dumps(book(project="SENTINEL")), "[" * 100000):
            code, out, err = self.run_command(bad)
            self.assertEqual((code, out), (2, ""))
            self.assertRegex(err, r"\Acashflow refused: \w+\n\Z")
            self.assertNotIn("SENTINEL", err)


if __name__ == "__main__":
    unittest.main()
