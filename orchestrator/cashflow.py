"""Cash, recurring revenue, acquisition cost and break-even of one project, from its records.

    python3 -m orchestrator.cashflow BOOK.json

BOOK.json covers whole calendar months. Every amount is in euros without VAT; an unknown one is null, and
a whole list may be null when nobody has the records:

    {"project": "demo", "kind": "synthetic", "period_start": "2026-01-01", "period_end": "2026-01-31",
     "as_of": "2026-02-01", "opening_cash": 500,
     "customers": [{"id": "c1", "since": "2026-01-10", "until": null, "monthly_eur": 90}],
     "invoices": [{"id": "f1", "customer": "c1", "date": "2026-01-10", "due": "2026-01-20", "amount": 90}],
     "receipts": [{"invoice": "f1", "date": "2026-01-12", "type": "collection", "amount": 90}],
     "payments": [{"date": "2026-01-15", "category": "delivery", "amount": 20}],
     "owner": {"acquisition_hours": 4, "delivery_hours": 2, "hour_eur": null}}

Contracted (customers), invoiced and collected never mix. A figure that needs an unknown one is null.
The owner's time is counted only in the figures ending in `_full`: without the price of an hour those are
null and the others flatter the business. Exit code: 0 accepted, 2 refused.
"""

import argparse
import datetime
import json
import sys
from decimal import Decimal
from fractions import Fraction
from math import ceil
from pathlib import Path

from . import unit_economics
from .data_contract import KINDS, is_number, is_slug, parse_date, read_json, require

CATEGORIES = ("acquisition", "delivery", "fixed", "tax", "other")
_BOOK = {"project", "kind", "period_start", "period_end", "as_of", "opening_cash", "customers", "invoices",
         "receipts", "payments", "owner"}
_ROWS = {"customers": {"id", "since", "until", "monthly_eur"},
         "invoices": {"id", "customer", "date", "due", "amount"},
         "receipts": {"invoice", "date", "type", "amount"},
         "payments": {"date", "category", "amount"}}
_OWNER = {"acquisition_hours", "delivery_hours", "hour_eur"}
_LIMIT = 10 ** 12


def _cents(value, code, negative=False):
    """Whole cents, so that sums are exact; None stays None."""
    if value is None:
        return None
    require(is_number(value) and abs(value) <= _LIMIT and (negative or value >= 0), code)
    cents = Decimal(repr(value)) * 100
    require(cents == int(cents), f"{code}_decimals")
    return int(cents)


def _sum(values):
    """None when the list or any value is unknown: a partial sum would look like a total."""
    if values is None:
        return None
    values = list(values)
    return None if None in values else sum(values)


def _minus(a, b):
    return None if a is None or b is None else a - b


def _ratio(a, b):
    # Exact: a float a hair above 3 would ask for a fourth customer.
    return None if a is None or not b else Fraction(a) / b


def _eur(cents):
    return None if cents is None else round(float(cents / 100), 2)


def _round(value, digits=4):
    return None if value is None else round(float(value), digits)


def _months(start, end):
    """First day of each month of the period."""
    require(start.day == 1 and start <= end and (end + datetime.timedelta(days=1)).day == 1, "book_not_whole_months")
    count = (end.year - start.year) * 12 + end.month - start.month + 1
    return [datetime.date(start.year + (start.month - 1 + n) // 12, (start.month - 1 + n) % 12 + 1, 1)
            for n in range(count)]


def _rows(book, name):
    rows = book[name]
    require(rows is None or type(rows) is list, f"{name}_list")
    for row in rows or []:
        require(type(row) is dict and set(row) == _ROWS[name], f"{name}_keys")
    return None if rows is None else [dict(row) for row in rows]


def _unique(rows, code):
    ids = [row["id"] for row in rows or []]
    require(all(map(is_slug, ids)) and len(set(ids)) == len(ids), code)
    return set(ids)


def read(book):
    """Check the book and return it with dates and cents. Raises ValueError."""
    require(type(book) is dict and set(book) == _BOOK, "book_keys")
    require(is_slug(book["project"]), "book_project")
    require(book["kind"] in KINDS, "book_kind")
    start, end, as_of = (parse_date(book[k], f"book_{k}") for k in ("period_start", "period_end", "as_of"))
    require(as_of > end, "book_period_not_finished")
    data = {"start": start, "end": end, "months": _months(start, end),
            "opening": _cents(book["opening_cash"], "opening_cash", negative=True)}

    data["customers"] = customers = _rows(book, "customers")
    names = _unique(customers, "customers_id")
    for row in customers or []:
        row["since"] = parse_date(row["since"], "customers_since")
        require(row["since"] <= end, "customers_after_the_period")
        if row["until"] is not None:  # the first day without service
            row["until"] = parse_date(row["until"], "customers_until")
            require(row["until"] > row["since"], "customers_until")
        row["monthly_eur"] = _cents(row["monthly_eur"], "customers_monthly_eur")

    data["invoices"] = invoices = _rows(book, "invoices")
    _unique(invoices, "invoices_id")
    for row in invoices or []:
        row["date"], row["due"] = parse_date(row["date"], "invoices_date"), parse_date(row["due"], "invoices_due")
        require(row["date"] <= end, "invoices_after_the_period")
        require(row["due"] >= row["date"], "invoices_due")
        require(is_slug(row["customer"]) and (customers is None or row["customer"] in names), "invoices_customer")
        row["amount"] = _cents(row["amount"], "invoices_amount")

    data["receipts"] = receipts = _rows(book, "receipts")
    require(receipts is None or invoices is not None or not receipts, "receipts_without_invoices")
    by_id = {row["id"]: row for row in invoices or []}
    for row in receipts or []:
        require(type(row["invoice"]) is str and row["invoice"] in by_id, "receipts_invoice")
        require(row["type"] in ("collection", "refund"), "receipts_type")
        row["date"] = parse_date(row["date"], "receipts_date")
        require(row["date"] <= end, "receipts_after_the_period")
        amount = _cents(row["amount"], "receipts_amount")
        row["amount"] = -amount if row["type"] == "refund" and amount is not None else amount
    for name, invoice in by_id.items():
        invoice["paid"] = _sum(None if receipts is None else [r["amount"] for r in receipts if r["invoice"] == name])
        if invoice["paid"] is not None:
            require(invoice["paid"] >= 0, "receipts_refund_above_collection")
            require(invoice["amount"] is None or invoice["paid"] <= invoice["amount"], "receipts_above_invoice")

    data["payments"] = payments = _rows(book, "payments")
    for row in payments or []:
        row["date"] = parse_date(row["date"], "payments_date")
        require(start <= row["date"] <= end, "payments_outside_the_period")
        require(row["category"] in CATEGORIES, "payments_category")
        row["amount"] = _cents(row["amount"], "payments_amount")

    owner = book["owner"]
    require(type(owner) is dict and set(owner) == _OWNER, "owner_keys")
    require(all(v is None or (is_number(v) and 0 <= v <= _LIMIT) for v in owner.values()), "owner_number")
    data["owner"] = owner
    return data


def _time(owner, name):
    """Cost in cents of the owner's hours. No hours cost nothing; unpriced hours are unknown."""
    hours, price = owner[f"{name}_hours"], owner["hour_eur"]
    if hours == 0:
        return 0
    return None if hours is None or price is None else round(hours * price * 100)


def _losses(customers, months):
    """(customers lost, customer-months observed): who was there at the start of each month, and who came and
    left before it ended, who would otherwise never count as lost."""
    if customers is None:
        return None, None
    present = lost = 0
    for first in months:
        following = (first + datetime.timedelta(days=32)).replace(day=1)
        for row in customers:
            if row["since"] <= first and (row["until"] is None or row["until"] > first):
                present += 1
                lost += row["until"] is not None and row["until"] <= following
            elif first < row["since"] < following and row["until"] is not None and row["until"] <= following:
                present += 1
                lost += 1
    return lost, present


def _economics(revenue, margin, churn, cac):
    """`unit_economics` with what it accepts: neither a loss nor a churn of zero gives a lifetime value."""
    return unit_economics.compute({
        "revenue_per_customer_month": _eur(revenue),
        "gross_margin": None if margin is None or margin < 0 else float(margin),
        "monthly_churn": float(churn) if churn else None, "acquisition_cost": cac})


def compute(book):
    """Every figure of the period. Same book, same figures."""
    data = read(book)
    start, end, months = data["start"], data["end"], data["months"]
    customers, invoices, receipts, payments = (data[k] for k in ("customers", "invoices", "receipts", "payments"))

    def paid_for(category=None):
        return _sum(None if payments is None else
                    [p["amount"] for p in payments if category in (None, p["category"])])

    invoiced = _sum(None if invoices is None else [i["amount"] for i in invoices if i["date"] >= start])
    collected = _sum(None if receipts is None else [r["amount"] for r in receipts if r["date"] >= start])
    late = None if invoices is None else [i for i in invoices if i["due"] <= end]
    due = _sum(None if late is None else [i["amount"] for i in late])
    overdue = _sum(None if late is None else [_minus(i["amount"], i["paid"]) for i in late])
    spent = paid_for()
    net = _minus(collected, spent)
    closing = None if net is None or data["opening"] is None else data["opening"] + net

    active = None if customers is None else [c for c in customers if c["until"] is None or c["until"] > end]
    mrr = _sum(None if active is None else [c["monthly_eur"] for c in active])
    recurring = None if active is None or mrr is None else sum(c["monthly_eur"] > 0 for c in active)
    new = None if customers is None else sum(c["since"] >= start for c in customers)

    acquisition, delivery, fixed = (paid_for(k) for k in ("acquisition", "delivery", "fixed"))
    selling, serving = (_time(data["owner"], k) for k in ("acquisition", "delivery"))
    acquisition_full = None if acquisition is None or selling is None else acquisition + selling
    delivery_full = None if delivery is None or serving is None else delivery + serving
    # Of the money that came in, not of what was promised.
    income = collected if collected is not None and collected > 0 else None
    margin, margin_full = (_ratio(_minus(income, cost), income) for cost in (delivery, delivery_full))
    lost, observed = _losses(customers, months)
    churn = _ratio(lost, observed)
    revenue = _ratio(mrr, recurring)
    cac, cac_full = (_eur(_ratio(cost, new)) for cost in (acquisition, acquisition_full))

    monthly_fixed = _ratio(fixed, len(months))
    # The full figure when there is one; `break_even_basis` says which was used.
    basis = "full" if margin_full is not None else "paid" if margin is not None else None
    used = margin_full if basis == "full" else margin
    contribution = None if revenue is None or used is None else revenue * used
    possible = None if contribution is None else contribution > 0
    burn = None if net is None else Fraction(-net, len(months))
    return {
        "project": book["project"], "kind": book["kind"], "period": [book["period_start"], book["period_end"]],
        "months": len(months),
        "invoiced_eur": _eur(invoiced), "collected_eur": _eur(collected), "overdue_eur": _eur(overdue),
        "overdue_share": _round(0 if overdue == 0 else _ratio(overdue, due)),
        "paid_eur": _eur(spent), "net_cash_eur": _eur(net), "closing_cash_eur": _eur(closing),
        "runway_months": round(max(closing, 0) / float(burn), 1) if closing is not None and burn > 0 else None,
        "active_customers": None if active is None else len(active), "new_customers": new, "mrr_eur": _eur(mrr),
        "monthly_churn": _round(churn), "customer_months": observed,  # how much that rate rests on
        "gross_margin": _round(margin), "gross_margin_full": _round(margin_full),
        "cac_eur": cac, "cac_full_eur": cac_full,
        "monthly_fixed_eur": _eur(monthly_fixed),
        "break_even_customers": ceil(monthly_fixed / contribution) if possible and monthly_fixed is not None else None,
        "break_even_possible": possible, "break_even_basis": basis,
        "unit": _economics(revenue, margin, churn, cac),
        "unit_full": _economics(revenue, margin_full, churn, cac_full),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.cashflow", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("book")
    args = parser.parse_args(argv)
    try:
        output = json.dumps(compute(read_json(Path(args.book).read_text(encoding="utf-8"))), sort_keys=True)
    except (OSError, ValueError, TypeError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"cashflow refused: {reason}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
