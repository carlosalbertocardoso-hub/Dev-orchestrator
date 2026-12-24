import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import orchestrator.experience as experience


def record(**changes):
    base = {
        "task": "task-1",
        "sha": "a" * 40,
        "outcome": "passed",
        "turns": 3,
        "cost_cents": 5,
        "lesson": "read first",
    }
    base.update(changes)
    return base


class SummarizeTest(unittest.TestCase):
    def test_summary(self):
        records = [
            record(lesson=" b "),
            record(task="task-2", outcome="passed", lesson="b"),
            record(task="task-3", outcome="failed", lesson="a"),
            record(sha="b" * 40, outcome="unknown", lesson="  "),
        ]
        self.assertEqual(
            experience.summarize(records),
            {
                "total": 4,
                "passed": 2,
                "failed": 1,
                "unknown": 1,
                "pass_rate": 0.6667,
                "turns_total": 12,
                "cost_cents_total": 20,
                "lessons": ["a", "b"],
            },
        )

    def test_empty_list(self):
        result = experience.summarize([])
        self.assertEqual(result["total"], 0)
        self.assertIsNone(result["pass_rate"])
        self.assertIsNone(result["turns_total"])
        self.assertIsNone(result["cost_cents_total"])
        self.assertEqual(result["lessons"], [])

    def test_unknown_is_not_zero(self):
        result = experience.summarize(
            [
                record(outcome="unknown", turns=None),
                record(task="task-2", outcome="unknown", cost_cents=0),
            ]
        )
        self.assertIsNone(result["pass_rate"])
        self.assertIsNone(result["turns_total"])
        self.assertEqual(result["cost_cents_total"], 5)

    def test_rejected_inputs(self):
        missing = record()
        del missing["lesson"]
        cases = [
            None,
            {},
            (record(),),
            [None],
            [missing],
            [record(extra=1)],
            [record(task="  ")],
            [record(task=1)],
            [record(sha="A" * 40)],
            [record(sha="a" * 39)],
            [record(sha="a" * 40 + "\n")],
            [record(sha=None)],
            [record(outcome="ok")],
            [record(outcome=[])],
            [record(turns=True)],
            [record(turns=-1)],
            [record(cost_cents=1.0)],
            [record(cost_cents=False)],
            [record(lesson=None)],
            [record(), record(outcome="failed")],
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    experience.summarize(case)

    def test_secret_in_task_or_lesson(self):
        for field in ("task", "lesson"):
            with self.subTest(field=field):
                with mock.patch.object(
                    experience,
                    "has_secret",
                    side_effect=lambda text: text == "flagged",
                ):
                    with self.assertRaises(ValueError):
                        experience.summarize([record(**{field: "flagged"})])


class MainTest(unittest.TestCase):
    def run_main(self, path):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = experience.main([path])
        return code, out.getvalue(), err.getvalue()

    def run_text(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "records.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            return self.run_main(path)

    def test_accepted_file(self):
        code, out, err = self.run_text(json.dumps([record()]))
        expected = json.dumps(experience.summarize([record()]), sort_keys=True)
        self.assertEqual((code, out, err), (0, expected + "\n", ""))

    def test_refused_files(self):
        repeated = json.dumps([record()]).replace(
            '"turns": 3', '"turns": 3, "turns": 3'
        )
        for text in ("not json", "{}", repeated):
            with self.subTest(text=text):
                self.assertEqual(
                    self.run_text(text), (2, "", "experience refused\n")
                )

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.run_main(os.path.join(folder, "absent.json"))
        self.assertEqual(result, (2, "", "experience refused\n"))


if __name__ == "__main__":
    unittest.main()
