import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import project_card


def make_card(**changes):
    card = {
        "project": "demo",
        "phase": "validation",
        "status": "active",
        "goal": "first sale",
        "next_action": {"text": "call", "owner": "ana", "due": "2026-12-31"},
        "cash_collected_eur": 100,
        "cost_eur": 40.5,
    }
    card.update(changes)
    return card


def make_action(**changes):
    action = {"text": "call", "owner": "ana", "due": None}
    action.update(changes)
    return action


class ValidateTest(unittest.TestCase):
    def test_complete_card(self):
        self.assertEqual(
            project_card.validate(make_card()),
            {"project": "demo", "missing": [], "margin_eur": 59.5},
        )

    def test_unknown_money_is_not_zero(self):
        for key in ("cash_collected_eur", "cost_eur"):
            with self.subTest(key=key):
                result = project_card.validate(make_card(**{key: None}))
                self.assertIsNone(result["margin_eur"])
                self.assertEqual(result["missing"], [key])

    def test_all_missing_sorted(self):
        result = project_card.validate(make_card(
            goal=" ",
            next_action=make_action(text="", owner="\t"),
            cash_collected_eur=None,
            cost_eur=None,
        ))
        self.assertEqual(result["missing"], [
            "cash_collected_eur", "cost_eur", "goal",
            "next_action.owner", "next_action.text",
        ])

    def test_money_bounds(self):
        result = project_card.validate(make_card(
            cash_collected_eur=0, cost_eur=1000000000000))
        self.assertEqual(result["margin_eur"], -1000000000000)
        self.assertEqual(result["missing"], [])

    def test_rejected_cards(self):
        extra = make_card(extra=1)
        short = make_card()
        del short["goal"]
        bad = [None, [], extra, short]
        changes = {
            "project": ["", "  ", None, 1],
            "phase": ["other", None, []],
            "status": ["done", None, {}],
            "goal": [None, 1],
            "next_action": [
                None,
                {"text": "a", "owner": "b"},
                make_action(extra=1),
                make_action(text=None),
                make_action(owner=1),
                make_action(due="2026-02-30"),
                make_action(due="20261231"),
                make_action(due="2026-12-31\n"),
                make_action(due=""),
                make_action(due=20261231),
            ],
        }
        money = [True, False, -1, -0.01, 1000000000001, 10 ** 400,
                 float("nan"), float("inf"), float("-inf"), "1"]
        changes["cash_collected_eur"] = money
        changes["cost_eur"] = money
        for key, values in changes.items():
            bad.extend(make_card(**{key: value}) for value in values)
        for card in bad:
            with self.subTest(card=card):
                with self.assertRaises(ValueError):
                    project_card.validate(card)


class MainTest(unittest.TestCase):
    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = project_card.main(args)
        return code, out.getvalue(), err.getvalue()

    def run_text(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "card.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            return self.run_main([path])

    def test_accepted_file(self):
        code, out, err = self.run_text(json.dumps(make_card(cost_eur=None)))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            out,
            '{"margin_eur": null, "missing": ["cost_eur"], '
            '"project": "demo"}\n',
        )

    def test_refused_input(self):
        repeated = json.dumps(make_card())[:-1] + ', "cost_eur": 1}'
        for text in ("", "{", "[]", repeated, "[" * 100000):
            with self.subTest(text=text[:40]):
                self.assertEqual(
                    self.run_text(text),
                    (2, "", "project card refused\n"),
                )

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "absent.json")
            self.assertEqual(
                self.run_main([path]),
                (2, "", "project card refused\n"),
            )


if __name__ == "__main__":
    unittest.main()
