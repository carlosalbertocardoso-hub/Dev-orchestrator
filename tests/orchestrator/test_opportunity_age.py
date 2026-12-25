import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from orchestrator import opportunity

AS_OF = "2026-12-25"
EXACTLY_365 = "2025-12-25"
DAYS_366 = "2025-12-24"


def item(day, kind="payment", host="a.example"):
    return {
        "url": "https://%s/x" % host,
        "date": day,
        "kind": kind,
        "claim": "claim",
    }


def card(*evidence):
    return {
        "id": "o-1",
        "segment": "segment",
        "problem": "problem",
        "evidence": list(evidence),
        "counterevidence": ["counter"],
        "decision": "pending",
    }


class AssessAgeTest(unittest.TestCase):
    def test_without_as_of_is_unchanged(self):
        data = card(item("2000-01-01"), item("2999-01-01", "commitment"))
        expected = {"id": "o-1", "strength": 5, "missing": []}
        self.assertEqual(opportunity.assess(data), expected)
        self.assertEqual(opportunity.assess(data, as_of=None), expected)

    def test_age_boundary(self):
        fresh = opportunity.assess(card(item(EXACTLY_365)), as_of=AS_OF)
        self.assertEqual((fresh["strength"], fresh["stale"]), (5, 0))
        old = opportunity.assess(card(item(DAYS_366)), as_of=AS_OF)
        self.assertEqual((old["strength"], old["stale"]), (0, 1))

    def test_same_day_is_accepted(self):
        result = opportunity.assess(card(item(AS_OF)), as_of=AS_OF)
        self.assertEqual((result["strength"], result["stale"]), (5, 0))

    def test_stale_complaint_host_does_not_count(self):
        data = card(
            item(AS_OF, "complaint", "a.example"),
            item(DAYS_366, "complaint", "b.example"),
        )
        result = opportunity.assess(data, as_of=AS_OF)
        self.assertEqual((result["strength"], result["stale"]), (1, 1))
        self.assertEqual(opportunity.assess(data)["strength"], 2)

    def test_stale_item_is_still_validated(self):
        bad = item(DAYS_366)
        bad["claim"] = " "
        with self.assertRaises(ValueError):
            opportunity.assess(card(bad), as_of=AS_OF)

    def test_item_after_as_of_is_refused(self):
        with self.assertRaises(ValueError):
            opportunity.assess(card(item("2026-12-26")), as_of=AS_OF)

    def test_invalid_as_of_is_refused(self):
        for value in ("", "2026-02-30", "20261225", "2026-12-25\n", 20261225):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    opportunity.assess(card(), as_of=value)


class MainAgeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.path = self.write(json.dumps(card(item(DAYS_366))))

    def write(self, text):
        path = os.path.join(self.directory, "card.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = opportunity.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, *args):
        code, out, err = self.run_main(*args)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("opportunity refused", err)

    def test_with_and_without_as_of(self):
        code, out, _ = self.run_main("--as-of", AS_OF, self.path)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["stale"], 1)
        code, out, _ = self.run_main(self.path)
        self.assertEqual(code, 0)
        self.assertNotIn("stale", json.loads(out))

    def test_refused_arguments(self):
        self.assert_refused()
        self.assert_refused(self.path, self.path)
        self.assert_refused("--as-of", AS_OF)
        self.assert_refused("--as-of", "2026-13-01", self.path)
        self.assert_refused("--as-of", "2025-01-01", self.path)

    def test_refused_files(self):
        self.assert_refused(os.path.join(self.directory, "missing.json"))
        self.assert_refused("--as-of", AS_OF, self.write("{"))


if __name__ == "__main__":
    unittest.main()
