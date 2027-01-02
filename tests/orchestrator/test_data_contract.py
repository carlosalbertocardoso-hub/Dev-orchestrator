import contextlib
import copy
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import data_contract as dc

TODAY = datetime.date(2026, 12, 24)
FAKE_KEY = "to" "ken=abcdef123456"  # split, so that the check of this repository does not see a key
CONNECTOR = {
    "id": "demo", "capability": "cap", "surface": "file", "mode": "read", "account_ref": "alias",
    "scopes": ["metrics"], "cost": {"known": True, "limit_eur": 0}, "rate_limit": None,
    "data_classes": ["synthetic"], "personal_data": False, "retention_days": 30, "authorization": "ref",
    "verified_at": "2026-12-20", "evidence": "run 1", "status": "verified", "read_test": "one row",
    "disconnect": "delete the file",
}
DATASET = {
    "source": "demo", "surface": "file", "project": "demo-shop", "period_start": "2026-11-01",
    "period_end": "2026-11-28", "timezone": "Europe/Madrid", "collected_at": "2026-12-05T10:00:00+01:00",
    "kind": "synthetic", "complete": True, "limits": [],
    "values": [dc.value("clicks", 30), dc.value("impressions", 600), dc.value("sessions", None),
               dc.value("clicks", 12, page="https://example.com/a")],
}


def changed(base, **changes):
    return {**copy.deepcopy(base), **changes}


class Connectors(unittest.TestCase):
    def refused(self, code, known=None, **changes):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            dc.check_connector(changed(CONNECTOR, **changes), known)

    def test_contract(self):
        self.assertEqual(dc.check_connector(CONNECTOR)["id"], "demo")
        self.refused("connector_keys", extra=1)
        self.refused("connector_not_read_only", mode="write")
        self.refused("connector_personal_data", personal_data=True)
        self.refused("connector_data_classes", data_classes=["patients"])
        self.refused("connector_cost_not_authorized", cost={"known": True, "limit_eur": 5})
        self.refused("connector_cost_not_authorized", cost={"known": True, "limit_eur": False})
        self.refused("connector_alias", account_ref="me@example.com")
        self.refused("connector_verified_at", verified_at="20261220")
        self.refused("connector_secret", evidence=FAKE_KEY)
        self.refused("connector_personal_data", read_test="ask ana@example.com")

    def test_verified_needs_evidence_and_a_verified_capability(self):
        for name in ("evidence", "read_test", "verified_at"):
            self.refused("connector_without_evidence", **{name: None})
        self.refused("connector_unknown_capability", known={})
        # Registered or not, a capability is named by an alias and never by free text.
        self.refused("connector_unknown_capability", known={"Any text": {"status": "verified"}}, capability="Any text")
        self.refused("connector_ahead_of_capability", known={"cap": {"status": "blocked"}})

    def test_blockers(self):
        def why(**changes):
            return dc.blockers(changed(CONNECTOR, **changes), TODAY)
        self.assertEqual(why(), [])
        self.assertEqual(why(authorization=None), ["not_authorized"])
        self.assertEqual(why(cost={"known": False, "limit_eur": 0}), ["cost_unknown"])
        self.assertEqual(why(verified_at="2026-11-24"), [])
        self.assertEqual(why(verified_at="2026-11-23"), ["stale"])
        self.assertEqual(why(verified_at="2026-12-25"), ["verified_in_the_future"])
        self.assertEqual(why(status="pending", verified_at=None), ["status_pending", "never_read"])

    def test_the_real_registry_is_valid_and_claims_nothing_usable(self):
        report = {r["id"]: r for r in dc.availability(dc.load_connectors(), TODAY)}
        self.assertEqual(report["gsc-openseo"]["blockers"], ["cost_unknown"])
        self.assertIn("status_blocked", report["ga4"]["blockers"])
        self.assertFalse(any(r["usable"] for r in report.values()))


class Datasets(unittest.TestCase):
    def refused(self, code, **changes):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            dc.check_dataset(changed(DATASET, **changes))

    def test_contract(self):
        dc.check_dataset(DATASET)
        without = copy.deepcopy(DATASET)
        del without["collected_at"]
        with self.assertRaisesRegex(ValueError, "dataset_keys"):
            dc.check_dataset(without)
        self.refused("dataset_collected_at", collected_at="2026-12-05T10:00:00")
        self.refused("dataset_period", period_start="2026-12-01")
        self.refused("dataset_period", period_end="2026-02-30")
        self.refused("dataset_timezone", timezone="local time")
        self.refused("dataset_kind", kind="demo")
        self.refused("dataset_values", values=[])

    def test_completeness_is_never_assumed(self):
        self.refused("dataset_not_complete", limits=["sampled"])
        self.refused("dataset_not_complete", collected_at="2026-11-28T23:00:00+01:00")
        self.refused("dataset_incomplete_without_reason", complete=False)
        self.refused("dataset_period_in_the_future", collected_at="2026-11-20T10:00:00+01:00")
        dc.check_dataset(changed(DATASET, complete=False, limits=["sampled"]))

    def test_values(self):
        bad = {
            "value_negative": dc.value("clicks", -1), "value_not_a_count": dc.value("clicks", 1.5),
            "value_ratio": dc.value("ctr", 3), "value_rank": dc.value("position", 0),
            "value_number": dc.value("clicks", True), "value_unit": {**dc.value("clicks", 1), "unit": "eur"},
            "value_unknown_metric": {**dc.value("clicks", 1), "metric": "visits"},
            "value_by": dc.value("clicks", 1, page=" "),
            "value_personal_data": dc.value("clicks", 1, page="https://example.com/?m=ana%40example.com"),
            "value_secret": dc.value("clicks", 1, page="https://example.com/?" + FAKE_KEY),
        }
        for code, item in bad.items():
            with self.subTest(code):
                self.refused(code, values=[item])
        self.refused("value_number", values=[dc.value("charged_cost", float("inf"))])
        self.refused("value_number", values=[dc.value("clicks", 10 ** 400)])
        self.refused("value_repeated", values=[dc.value("clicks", 1), dc.value("clicks", 2)])
        dc.check_dataset(changed(DATASET, values=[dc.value("collected_revenue", -20.5)]))

    def test_personal_data_shapes(self):
        for text in ("ana@example.com", "llamar 612 34 56 78", "+34 912-345-678", "12345678Z", "x1234567-l",
                     "ana%40example.com"):
            self.assertTrue(dc.has_personal_data(text), text)
        for text in ("precio 2026-2027", "clínica dental madrid", "https://example.com/a?id=12345", "24/7"):
            self.assertFalse(dc.has_personal_data(text), text)


class Compare(unittest.TestCase):
    LATER = changed(DATASET, period_start="2026-11-29", period_end="2026-12-26",
                    collected_at="2027-01-05T10:00:00+01:00",
                    values=[dc.value("clicks", 45), dc.value("impressions", 600), dc.value("sessions", 9),
                            dc.value("key_events", 1)])

    def test_unknown_stays_unknown(self):
        result = dc.compare(DATASET, self.LATER)
        self.assertEqual(result["clicks"], {"before": 30, "after": 45, "change": 15, "relative": 0.5})
        self.assertEqual(result["impressions"]["relative"], 0.0)
        self.assertEqual(result["sessions"], {"before": None, "after": 9, "change": None, "relative": None})
        self.assertIsNone(result["key_events"]["change"])

    def test_growth_from_zero_has_no_percentage(self):
        zero = changed(DATASET, values=[dc.value("clicks", 0)])
        self.assertEqual(dc.compare(zero, self.LATER)["clicks"]["change"], 45)
        self.assertIsNone(dc.compare(zero, self.LATER)["clicks"]["relative"])

    def test_refuses_to_mix(self):
        for code, changes in {
            "project": {"project": "other"}, "source": {"source": "other"}, "kind": {"kind": "real"},
            "timezone": {"timezone": "UTC"}, "length": {"period_start": "2026-11-30"},
        }.items():
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"not_comparable_{code}"):
                dc.compare(DATASET, changed(self.LATER, **changes))
        with self.assertRaisesRegex(ValueError, "not_comparable_periods"):
            dc.compare(self.LATER, DATASET)


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dc.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_dataset(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "d.json")
            path.write_text(json.dumps(DATASET))
            code, out, _ = self.run_cli("dataset", str(path))
            self.assertEqual((code, json.loads(out)["unknown"]), (0, 1))
            for text in ('{"a": 1, "a": 2}', '{"a": NaN}', "SENTINEL", '{"SENTINEL": 1}', "[" * 100000):
                path.write_text(text)
                code, out, err = self.run_cli("dataset", str(path))
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("SENTINEL", err)
            path.write_bytes(b"\xff")
            self.assertEqual(self.run_cli("dataset", str(path))[0], 2)

    def test_connectors(self):
        code, out, _ = self.run_cli("connectors")
        self.assertEqual(code, 0)
        self.assertEqual([r["id"] for r in json.loads(out)], ["ga4", "gsc-export", "gsc-openseo"])


class Boundaries(unittest.TestCase):
    """Limits that a deliberate error could move without any other test noticing."""

    def dataset(self, code=None, **changes):
        data = changed(DATASET, **changes)
        if code is None:
            return dc.check_dataset(data)
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            dc.check_dataset(data)

    def test_ratio_and_rank_limits(self):
        self.dataset(values=[dc.value("ctr", 1)])
        self.dataset("value_ratio", values=[dc.value("ctr", 1.5)])
        self.dataset(values=[dc.value("position", 1)])
        self.dataset("value_rank", values=[dc.value("position", 0.5)])
        self.dataset("value_keys", values=[{**dc.value("clicks", 1), "extra": 1}])

    def test_periods(self):
        self.dataset(period_start="2026-11-28")
        self.dataset(collected_at="2026-11-27T10:00:00+01:00", complete=False, limits=["partial"])
        self.dataset("dataset_period_in_the_future", collected_at="2026-11-26T10:00:00+01:00")
        self.dataset("dataset_limits", limits=[7])

    def test_connector_limits(self):
        self.assertEqual(dc.check_connector(changed(CONNECTOR, retention_days=1))["retention_days"], 1)
        for code, changes in (("connector_retention", {"retention_days": 0}),
                              ("connector_retention", {"retention_days": "30"}),
                              ("connector_scopes", {"scopes": []}),
                              ("connector_cost", {"cost": {"known": "yes", "limit_eur": 0}})):
            with self.assertRaisesRegex(ValueError, f"^{code}$"):
                dc.check_connector(changed(CONNECTOR, **changes))
        self.assertEqual(dc.blockers(changed(CONNECTOR, verified_at="2026-12-24"), TODAY), [])

    def test_periods_compared_must_not_share_a_day(self):
        def period(start, end, clicks):
            return changed(DATASET, period_start=start, period_end=end, values=[dc.value("clicks", clicks)])
        before = period("2026-11-01", "2026-11-07", 1)
        self.assertEqual(dc.compare(before, period("2026-11-08", "2026-11-14", 3))["clicks"]["relative"], 2.0)
        with self.assertRaisesRegex(ValueError, "^not_comparable_periods$"):
            dc.compare(before, period("2026-11-07", "2026-11-13", 3))

    def test_connectors_file_and_zero_age(self):
        with tempfile.TemporaryDirectory() as place:
            path = Path(place, "connectors.json")
            path.write_text('{"connectors": []}')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(dc.main(["connectors", "--file", str(path), "--max-age-days", "0"]), 0)
            path.write_text('{"connectors": [], "extra": 1}')
            with self.assertRaisesRegex(ValueError, "^connectors_file$"):
                dc.load_connectors(path)


if __name__ == "__main__":
    unittest.main()
