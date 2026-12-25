import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from orchestrator import experience


def _record(task, lesson, **extra):
    record = {
        "task": task,
        "sha": "a" * 40,
        "outcome": "passed",
        "turns": 1,
        "cost_cents": None,
        "lesson": lesson,
    }
    record.update(extra)
    return record


class RecallTest(unittest.TestCase):
    def test_only_valid_lessons_of_the_project(self):
        records = [
            _record("t1", " beta ", project="p"),
            _record("t2", "alpha", project="p", expires="2030-01-02"),
            _record("t3", "beta", project="p", expires=None, model="m"),
            _record("t4", "old", project="p", expires="2030-01-01"),
            _record("t5", "other", project="q"),
            _record("t6", "none"),
            _record("t7", "null", project=None),
            _record("t8", "  ", project="p"),
        ]
        self.assertEqual(
            experience.recall(records, "p", "2030-01-02"),
            {"project": "p", "lessons": ["alpha", "beta"]},
        )

    def test_empty_records(self):
        self.assertEqual(
            experience.recall([], "p", "2030-01-01"),
            {"project": "p", "lessons": []},
        )

    def test_summary_ignores_optional_keys(self):
        extra = _record(
            "t", "x", project="p", model="m", expires="2000-01-01"
        )
        self.assertEqual(
            experience.summarize([extra]),
            experience.summarize([_record("t", "x")]),
        )
        self.assertEqual(
            experience.KEYS,
            {"task", "sha", "outcome", "turns", "cost_cents", "lesson"},
        )

    def test_rejected_records(self):
        bad = [
            {"other": 1},
            {"project": " "},
            {"project": 1},
            {"model": ""},
            {"expires": "2030-02-30"},
            {"expires": "20300101"},
            {"expires": "2030-01-01\n"},
            {"expires": 20300101},
        ]
        for extra in bad:
            records = [_record("t", "x", **extra)]
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError):
                    experience.summarize(records)
                with self.assertRaises(ValueError):
                    experience.recall(records, "p", "2030-01-01")

    def test_secret_in_project_or_model(self):
        with mock.patch.object(
            experience, "has_secret", lambda text: text == "hidden"
        ):
            for key in ("project", "model"):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    experience.summarize(
                        [_record("t", "x", **{key: "hidden"})]
                    )

    def test_rejected_arguments_and_repeats(self):
        for project, today in (
            ("", "2030-01-01"),
            (None, "2030-01-01"),
            ("p", None),
            ("p", "2030-13-01"),
        ):
            with self.subTest(project=project, today=today):
                with self.assertRaises(ValueError):
                    experience.recall([], project, today)
        with self.assertRaises(ValueError):
            experience.recall(
                [_record("t", "x"), _record("t", "y")], "p", "2030-01-01"
            )


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "records.json")
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump([_record("t", "x", project="p")], handle)

    def _run(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = experience.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_recall(self):
        code, out, _ = self._run(
            ["--project", "p", "--today", "2030-01-01", self.path]
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, '{"lessons": ["x"], "project": "p"}\n')

    def test_refused(self):
        for args in (
            ["--project", "p", self.path],
            ["--today", "2030-01-01", self.path],
            ["--project", "p", "--today", "private", self.path],
            [self.path + ".missing"],
        ):
            with self.subTest(args=args):
                self.assertEqual(
                    self._run(args), (2, "", "experience refused\n")
                )


if __name__ == "__main__":
    unittest.main()
