import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from orchestrator.experiment_pace import main, pace


def data(**changes):
    base = {"start": "2026-01-01", "end": "2026-01-10", "today": "2026-01-03", "min_sample": 10, "sample": 2}
    return {**base, **changes}


def result(days_left, expected, needed, on_track):
    return {"days_left": days_left, "expected_sample": expected, "needed_per_day": needed, "on_track": on_track}


class PaceTest(unittest.TestCase):
    def test_results(self):
        cases = [
            ({}, result(7, 6, 2, False)),  # 20 / 3 down, 8 / 7 up
            ({"sample": 3}, result(7, 10, 1, True)),
            ({"sample": 12}, result(7, 40, 0, True)),
            ({"sample": None}, result(7, None, None, None)),
            ({"sample": 0}, result(7, 0, 2, False)),
            ({"today": "2025-12-31", "sample": 0}, result(10, None, 1, None)),
            ({"today": "2025-12-01", "sample": None}, result(10, None, None, None)),
            ({"today": "2026-01-01", "sample": 1}, result(9, 10, 1, True)),
            ({"today": "2026-01-10", "sample": 9}, result(0, 9, None, False)),
            ({"today": "2026-03-01", "sample": 10}, result(0, 10, 0, True)),
            ({"end": "2026-01-01", "today": "2026-01-01"}, result(0, 2, None, False)),
        ]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                self.assertEqual(pace(data(**changes)), expected)

    def test_a_sample_of_one_is_a_sample(self):
        self.assertEqual(pace(data(min_sample=1)), result(7, 6, 0, True))

    def test_rejected_inputs(self):
        missing = data()
        del missing["sample"]
        cases = [None, [], missing, data(extra=1)]
        for name in ("start", "end", "today"):
            for value in (None, 20260101, "20260101", "2026-1-1", "2026-02-30", "2026-01-01\n", "2026-W01-1"):
                cases.append(data(**{name: value}))
        cases += [data(min_sample=v) for v in (0, -1, True, 1.0, "1", None)]
        cases += [data(sample=v) for v in (-1, True, False, 1.0, "1")]
        cases += [data(start="2026-01-11"), data(today="2025-12-31", sample=1)]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    pace(case)


class CommandLineTest(unittest.TestCase):
    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(args)
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, args):
        code, out, err = self.run_main(args)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotIn("marker", err)

    def test_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.json"
            path.write_text(json.dumps(data()), encoding="utf-8")
            self.assertEqual(self.run_main([str(path)]),
                             (0, json.dumps(result(7, 6, 2, False), sort_keys=True) + "\n", ""))

    def test_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.json"
            self.assert_refused([str(Path(folder) / "marker.json")])
            self.assert_refused([folder])
            for text in ("marker {", json.dumps(data(marker=1)), json.dumps(data(today="marker"))):
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8")
                    self.assert_refused([str(path)])
            path.write_bytes(b"\xff\xfe")
            self.assert_refused([str(path)])
        self.assert_refused([])
        self.assert_refused(["marker", "marker"])


if __name__ == "__main__":
    unittest.main()
