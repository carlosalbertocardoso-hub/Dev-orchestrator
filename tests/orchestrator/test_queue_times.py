import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator.queue_times import main, measure

START = "2026-01-01T10:00:00Z"


def task(finished_at, queued_at=START):
    return {"queued_at": queued_at, "finished_at": finished_at}


class MeasureTest(unittest.TestCase):
    def test_odd_number_and_pending(self):
        tasks = [task("2026-01-01T10:10:00Z"), task("2026-01-01T10:01:40Z"),
                 task("2026-01-01T10:02:00Z"), task(None)]
        self.assertEqual(measure(tasks), {"finished": 3, "pending": 1,
                                          "median_minutes": 2.0, "longest_minutes": 10.0})

    def test_even_number_takes_mean_of_middle(self):
        result = measure([task("2026-01-01T10:01:00Z"), task("2026-01-01T10:10:00Z")])
        self.assertEqual(result["median_minutes"], 5.5)

    def test_seconds_are_a_fraction_rounded(self):
        result = measure([task("2026-01-01T10:01:40Z")])
        self.assertEqual(result["median_minutes"], 1.7)
        self.assertEqual(result["longest_minutes"], 1.7)

    def test_zero_wait_is_a_float(self):
        result = measure([task(START)])
        self.assertIsInstance(result["median_minutes"], float)
        self.assertIsInstance(result["longest_minutes"], float)
        self.assertEqual(result["finished"], 1)

    def test_nothing_finished(self):
        for tasks, pending in (([], 0), ([task(None)], 1)):
            self.assertEqual(measure(tasks), {"finished": 0, "pending": pending,
                                              "median_minutes": None, "longest_minutes": None})

    def test_rejected_inputs(self):
        bad_times = ["2026-01-01 10:00:00Z", "2026-01-01T10:00:00", "2026-01-01T10:00:00+00:00",
                     "2026-1-01T10:00:00Z", "2026-02-30T10:00:00Z", "2026-01-01T24:00:00Z",
                     START + "\n", "", 0, True, [], {}]
        cases = [None, {}, "x", [None], [[]], [{}], [{"queued_at": START}],
                 [{"finished_at": None}], [dict(task(None), extra=1)],
                 [task(None, queued_at=None)], [task("2026-01-01T09:59:59Z")]]
        cases += [[task(value)] for value in bad_times]
        cases += [[task(None, queued_at=value)] for value in bad_times]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                measure(case)


class CommandLineTest(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_file(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tasks.json"
            path.write_bytes(data)
            return self.run_main([str(path)])

    def assert_refused(self, outcome):
        code, out, err = outcome
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotIn("SENTINEL", err)

    def test_prints_one_sorted_line(self):
        code, out, err = self.run_file(json.dumps([task(None)]).encode())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, '{"finished": 0, "longest_minutes": null, '
                              '"median_minutes": null, "pending": 1}\n')

    def test_refused_files(self):
        for data in (b"SENTINEL", b"\xffSENTINEL", b'[{"SENTINEL": 1}]',
                     json.dumps([task("SENTINEL")]).encode(),
                     b'[{"queued_at": "SENTINEL", "queued_at": "2026-01-01T10:00:00Z", '
                     b'"finished_at": null}]',
                     b"[" * 100000):
            with self.subTest(data=data[:40]):
                self.assert_refused(self.run_file(data))

    def test_unreadable_file_and_wrong_arguments(self):
        for argv in (["/nonexistent/SENTINEL"], [], ["SENTINEL", "SENTINEL"]):
            with self.subTest(argv=argv):
                self.assert_refused(self.run_main(argv))


if __name__ == "__main__":
    unittest.main()
