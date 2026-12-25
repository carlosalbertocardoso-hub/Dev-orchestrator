import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import actions_minutes


def job(name="build", runner="ubuntu-24.04", seconds=60):
    return {"name": name, "runner": runner, "seconds": seconds}


class CountTest(unittest.TestCase):
    def test_empty(self):
        result = actions_minutes.count([])
        self.assertEqual(result, {"minutes": 0.0, "unknown_jobs": 0, "by_name": {}})
        self.assertIsInstance(result["minutes"], float)

    def test_each_job_rounds_up(self):
        for seconds, minutes in ((0, 0.0), (1, 1.0), (60, 1.0), (61, 2.0)):
            with self.subTest(seconds=seconds):
                self.assertEqual(actions_minutes.count([job(seconds=seconds)])["minutes"], minutes)

    def test_sums_are_rounded_only_at_the_end(self):
        slim = job("lint", "ubuntu-slim", 1)
        self.assertEqual(actions_minutes.count([slim])["minutes"], 0.33)
        self.assertEqual(actions_minutes.count([slim, slim]),
                         {"minutes": 0.67, "unknown_jobs": 0, "by_name": {"lint": 0.67}})
        self.assertEqual(actions_minutes.count([slim] * 3)["minutes"], 1.0)

    def test_by_name_and_unknown(self):
        jobs = [job("a", seconds=61), job("a", seconds=None), job("b", seconds=None),
                job("c", "ubuntu-slim", 120), job("d", seconds=0)]
        self.assertEqual(actions_minutes.count(jobs),
                         {"minutes": 2.67, "unknown_jobs": 2,
                          "by_name": {"a": 2.0, "c": 0.67, "d": 0.0}})

    def test_refused(self):
        missing = job()
        del missing["seconds"]
        cases = [None, {}, "jobs", [None], [[]], [missing], [{**job(), "extra": 1}],
                 [job(name="")], [job(name="  ")], [job(name=1)],
                 [job(runner="ubuntu-latest")], [job(runner=None)], [job(runner=[])],
                 [job(seconds=True)], [job(seconds=1.0)], [job(seconds=-1)],
                 [job(seconds="60")], [job(seconds=10 ** 400)],
                 [job(runner="other", seconds=None)]]
        for jobs in cases:
            with self.subTest(jobs=jobs), self.assertRaises(ValueError):
                actions_minutes.count(jobs)


class CommandLineTest(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = actions_minutes.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_file(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jobs.json"
            path.write_bytes(data)
            return self.run_main([str(path)])

    def assert_refused(self, result):
        code, out, err = result
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotIn("SENTINEL", err)

    def test_result(self):
        code, out, err = self.run_file(json.dumps([job()]).encode())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, '{"by_name": {"build": 1.0}, "minutes": 1.0, "unknown_jobs": 0}\n')

    def test_bad_content(self):
        repeated = b'[{"name": "SENTINEL", "runner": "ubuntu-24.04", "seconds": 600, "seconds": 0}]'
        for data in (repeated, b"SENTINEL", b"\xffSENTINEL", b"[" * 100000,
                     json.dumps([job(runner="SENTINEL")]).encode(),
                     json.dumps([{**job(), "SENTINEL": 1}]).encode()):
            with self.subTest(data=data[:40]):
                self.assert_refused(self.run_file(data))

    def test_unreadable_file_and_wrong_arguments(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assert_refused(self.run_main([str(Path(folder) / "SENTINEL")]))
            self.assert_refused(self.run_main([folder]))
        self.assert_refused(self.run_main([]))
        self.assert_refused(self.run_main(["SENTINEL", "SENTINEL"]))


if __name__ == "__main__":
    unittest.main()
