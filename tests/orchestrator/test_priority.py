import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orchestrator import priority

ROOT = Path(__file__).resolve().parents[2]


def item(ident, impact=3, confidence=3, effort=3, rule=None):
    return {"id": ident, "impact": impact, "confidence": confidence,
            "effort": effort, "rule": rule}


class RankTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(priority.rank([]), {"ranked": [], "incomplete": []})

    def test_score_is_rounded(self):
        result = priority.rank([item("a", 5, 1, 3)])
        self.assertEqual(result["ranked"],
                         [{"id": "a", "score": 1.67, "rule": None}])

    def test_order(self):
        result = priority.rank([
            item("low", 1, 1, 5),
            item("tie-b", 4, 4, 2),
            item("own", 5, 5, 1, "owner"),
            item("unb", rule="unblock"),
            item("inc-b", rule="incident"),
            item("inc-a", impact=None, rule="incident"),
            item("tie-a", 4, 4, 2),
        ])
        self.assertEqual(
            [entry["id"] for entry in result["ranked"]],
            ["inc-a", "inc-b", "unb", "own", "tie-a", "tie-b", "low"])
        self.assertIsNone(result["ranked"][0]["score"])
        self.assertEqual(result["incomplete"], [])

    def test_missing_number_is_incomplete(self):
        result = priority.rank([
            item("c", effort=None),
            item("a", impact=None),
            item("b", confidence=None),
        ])
        self.assertEqual(result,
                         {"ranked": [], "incomplete": ["a", "b", "c"]})

    def test_refused(self):
        extra = dict(item("a"), note="x")
        short = item("a")
        del short["rule"]
        cases = [
            None, {}, (), [None], [extra], [short],
            [item("")], [item("  ")], [item(1)],
            [item("a"), item("a")],
            [item("a", rule="other")], [item("a", rule=[])],
        ]
        for key in ("impact", "confidence", "effort"):
            for value in (0, 6, True, False, 2.0, "3"):
                cases.append([dict(item("a"), **{key: value})])
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    priority.rank(case)


class CommandTests(unittest.TestCase):
    def run_file(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "items.json"
            if content is not None:
                path.write_text(content, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-m", "orchestrator.priority", str(path)],
                cwd=ROOT, capture_output=True, text=True, timeout=30)

    def test_accepted(self):
        items = [item("a")]
        done = self.run_file(json.dumps(items))
        self.assertEqual(done.returncode, 0)
        self.assertEqual(
            done.stdout,
            json.dumps(priority.rank(items), sort_keys=True) + "\n")
        self.assertEqual(done.stderr, "")

    def test_refused(self):
        repeated = ('[{"id": "a", "id": "b", "impact": 1, '
                    '"confidence": 1, "effort": 1, "rule": null}]')
        cases = {
            "unreadable": None,
            "invalid json": "secret-marker {",
            "repeated key": repeated,
            "refused input": '{"secret-marker": 1}',
            "deep nesting": "[" * 100000,
        }
        for name, content in cases.items():
            with self.subTest(name):
                done = self.run_file(content)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertEqual(done.stderr, "priority refused\n")


if __name__ == "__main__":
    unittest.main()
