import contextlib
import copy
import io
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from orchestrator import knowledge_eval as ev

BATTERY = ev.load()


class Battery(unittest.TestCase):
    def test_it_is_balanced(self):
        self.assertEqual(Counter(q["split"] for q in BATTERY["questions"]), {"tune": 25, "test": 25})
        self.assertEqual(Counter(q["kind"] for q in BATTERY["questions"]),
                         {"answerable": 24, "unanswerable": 14, "ambiguous": 5, "contradictory": 4, "outdated": 3})

    def test_a_broken_battery_is_refused(self):
        def broken(change):
            battery = copy.deepcopy(BATTERY)
            change(battery["questions"])
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, "b.json")
                path.write_text(json.dumps(battery))
                with self.assertRaisesRegex(ValueError, "^battery_"):
                    ev.load(path)
        broken(lambda q: q[0].update(expected=[["horarios.md", "not in the document"]]))
        broken(lambda q: q[0].update(expected=[]))
        broken(lambda q: q[0].update(kind="easy"))
        broken(lambda q: q[1].update(id=q[0]["id"]))


class Judge(unittest.TestCase):
    DOCS = {"a": "One.", "b": "Two.", "old": "---\nstatus: superseded\n---\nOne."}

    def judge(self, kind, expected, *found):
        passages = [{"source": s, "text": self.DOCS[s]} for s in found]
        return ev.judge({"kind": kind, "expected": expected}, passages, self.DOCS)

    def test_rules(self):
        one, both = [["a", "One"]], [["a", "One"], ["b", "Two"]]
        self.assertEqual(self.judge("answerable", one, "b", "a"), (True, False))
        self.assertEqual(self.judge("answerable", one), (False, False))
        self.assertEqual(self.judge("unanswerable", []), (True, True))
        self.assertEqual(self.judge("unanswerable", [], "a"), (False, False))
        self.assertEqual(self.judge("contradictory", both, "a"), (False, True))
        self.assertEqual(self.judge("contradictory", both, "b", "a"), (True, True))
        self.assertEqual(self.judge("outdated", one, "a", "old"), (False, True))

    def test_answering_everything_is_not_a_good_score(self):
        summary, _ = ev.evaluate(BATTERY, search=lambda q, d, n: [
            {"source": s, "text": t} for s, t in list(d.items())[:n]])
        self.assertEqual(summary["false_answers"], 14)
        summary, _ = ev.evaluate(BATTERY, search=lambda q, d, n: [])
        self.assertEqual((summary["right"], summary["false_answers"]), (14, 0))


class Result(unittest.TestCase):
    def test_the_search_does_not_get_worse(self):
        """Recorded result. Raise it with an improvement; lowering it needs an explanation."""
        for split, right in (("tune", 21), ("test", 18)):
            summary, _ = ev.evaluate(BATTERY, split)
            self.assertGreaterEqual(summary["right"], right, split)
            self.assertEqual(summary["false_answers"], 0, split)

    def test_the_confirmation_battery(self):
        """Measured once, with the search finished. It is for comparing searches, not for adjusting one."""
        battery = ev.load(ev.BATTERY.with_name("knowledge_battery_2.json"))
        self.assertEqual(Counter(q["kind"] for q in battery["questions"]),
                         {"answerable": 16, "unanswerable": 9, "ambiguous": 2, "contradictory": 2, "outdated": 1})
        summary, _ = ev.evaluate(battery)
        self.assertGreaterEqual(summary["right"], 16)
        self.assertLessEqual(summary["false_answers"], 1)

    def test_cli(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(ev.main(["--split", "tune", "--details"]), 0)
            self.assertEqual(ev.main(["--battery", "/nowhere"]), 2)
        result = json.loads(out.getvalue())
        self.assertEqual(result["questions"] - result["right"], len(result["wrong"]))


if __name__ == "__main__":
    unittest.main()
