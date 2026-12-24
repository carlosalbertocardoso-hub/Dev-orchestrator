import json
import os
import subprocess
import sys
import tempfile
import unittest

from orchestrator import opportunity

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def item(kind="complaint", url="https://a.example/post", **changes):
    result = {"url": url, "date": "2026-01-31", "kind": kind, "claim": "claim"}
    result.update(changes)
    return result


def card(*evidence, **changes):
    result = {
        "id": "op-1",
        "segment": "segment",
        "problem": "problem",
        "evidence": list(evidence),
        "counterevidence": ["against"],
        "decision": "pending",
    }
    result.update(changes)
    return result


class AssessTest(unittest.TestCase):
    def strength(self, *evidence):
        return opportunity.assess(card(*evidence))["strength"]

    def test_result_and_missing(self):
        self.assertEqual(
            opportunity.assess(card()),
            {"id": "op-1", "strength": 0, "missing": []},
        )
        result = opportunity.assess(card(counterevidence=[]))
        self.assertEqual(result["missing"], ["counterevidence"])

    def test_levels(self):
        self.assertEqual(self.strength(item()), 1)
        levels = (
            ("paid_alternative", 3),
            ("commitment", 4),
            ("payment", 5),
            ("repeat_payment", 6),
        )
        for kind, level in levels:
            with self.subTest(kind=kind):
                self.assertEqual(self.strength(item(kind), item()), level)

    def test_complaints_need_two_hosts(self):
        same = item(url="https://A.example:443/other")
        self.assertEqual(self.strength(item(), same), 1)
        other = item(url="https://b.example/post")
        self.assertEqual(self.strength(item(), other), 2)

    def test_kinds_that_never_raise(self):
        for kind in ("competitor", "price", "official", "vendor"):
            with self.subTest(kind=kind):
                self.assertEqual(self.strength(item(kind)), 0)

    def test_decisions_and_leap_day(self):
        for decision in ("pending", "discard", "experiment"):
            opportunity.assess(card(decision=decision))
        self.assertEqual(self.strength(item(date="2024-02-29")), 1)

    def test_rejected(self):
        missing_key = card()
        del missing_key["decision"]
        bad = [
            None,
            [],
            missing_key,
            card(extra=1),
            card(id=" "),
            card(segment=1),
            card(problem=""),
            card(evidence={}),
            card(counterevidence="text"),
            card(counterevidence=[" "]),
            card(decision="yes"),
            card(decision=[]),
            card("text"),
            card(item(extra=1)),
            card(item(kind="opinion")),
            card(item(kind=[])),
            card(item(claim=" ")),
            card(item(url="http://a.example")),
            card(item(url="https:///path")),
            card(item(url="https://:443")),
            card(item(url="https://[bad")),
            card(item(url="https://a.example:port")),
            card(item(url="https://a b.example")),
            card(item(url=None)),
            card(item(date="2026-02-29")),
            card(item(date="20260131")),
            card(item(date="2026-1-31")),
            card(item(date=None)),
        ]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    opportunity.assess(value)


class CommandTest(unittest.TestCase):
    def run_command(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "card.json")
            if text is not None:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)
            return subprocess.run(
                [sys.executable, "-m", "orchestrator.opportunity", path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )

    def test_accepted(self):
        done = self.run_command(json.dumps(card(item())))
        self.assertEqual(done.returncode, 0)
        self.assertEqual(
            done.stdout, '{"id": "op-1", "missing": [], "strength": 1}\n'
        )
        self.assertEqual(done.stderr, "")

    def test_refused(self):
        repeated = '{"id": "other", ' + json.dumps(card())[1:]
        for text in (None, "not json", "{}", repeated, "[" * 100000):
            with self.subTest(text=text and text[:20]):
                done = self.run_command(text)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertEqual(done.stderr, "opportunity refused\n")


if __name__ == "__main__":
    unittest.main()
