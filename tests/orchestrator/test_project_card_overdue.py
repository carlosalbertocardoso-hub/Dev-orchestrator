import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import project_card


def make_card(due="2026-03-10"):
    return {
        "project": "demo",
        "phase": "discovery",
        "status": "active",
        "goal": "learn",
        "next_action": {"text": "call", "owner": "ana", "due": due},
        "cash_collected_eur": 10,
        "cost_eur": 4,
    }


BASE_RESULT = {"project": "demo", "missing": [], "margin_eur": 6}
BAD_DATES = (
    "", "2026-3-10", "20260310", "2026-02-30", "2026-03-10\n",
    " 2026-03-10", "2026-W10-1", 20260310, False,
)


class ValidateAsOfTest(unittest.TestCase):
    def test_without_as_of_there_is_no_overdue_key(self):
        self.assertEqual(project_card.validate(make_card()), BASE_RESULT)
        self.assertEqual(
            project_card.validate(make_card(), as_of=None), BASE_RESULT)

    def test_overdue_values(self):
        cases = (
            ("2026-03-10", "2026-03-11", True),
            ("2026-03-10", "2026-03-10", False),
            ("2026-03-10", "2026-03-09", False),
            ("2025-12-31", "2026-01-01", True),
            (None, "2026-03-10", None),
        )
        for due, as_of, expected in cases:
            with self.subTest(due=due, as_of=as_of):
                result = project_card.validate(make_card(due), as_of=as_of)
                self.assertEqual(result, dict(BASE_RESULT, overdue=expected))

    def test_rejected_as_of(self):
        for as_of in BAD_DATES:
            with self.subTest(as_of=as_of):
                with self.assertRaises(ValueError):
                    project_card.validate(make_card(), as_of=as_of)

    def test_invalid_card_is_still_rejected(self):
        with self.assertRaises(ValueError):
            project_card.validate(make_card("2026-02-30"), "2026-03-10")


class MainTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.path = self.write("card.json", json.dumps(make_card()))

    def write(self, name, text):
        path = os.path.join(self.directory, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = project_card.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, *args):
        code, out, err = self.run_main(*args)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("project card refused", err)

    def test_without_as_of(self):
        code, out, err = self.run_main(self.path)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), BASE_RESULT)

    def test_with_as_of(self):
        code, out, err = self.run_main("--as-of", "2026-03-11", self.path)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), dict(BASE_RESULT, overdue=True))

    def test_refused_date(self):
        self.assert_refused("--as-of", "2026-02-30", self.path)
        self.assert_refused("--as-of", "", self.path)

    def test_wrong_arguments(self):
        self.assert_refused()
        self.assert_refused(self.path, self.path)
        self.assert_refused("--as-of", self.path)
        self.assert_refused("--as-of", "2026-03-11")
        self.assert_refused(self.path, "--as-of", "2026-03-11")

    def test_bad_files(self):
        invalid = self.write("bad.json", "{")
        missing = os.path.join(self.directory, "missing.json")
        for path in (invalid, missing):
            with self.subTest(path=path):
                self.assert_refused(path)
                self.assert_refused("--as-of", "2026-03-11", path)


if __name__ == "__main__":
    unittest.main()
