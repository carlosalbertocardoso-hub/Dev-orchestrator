import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from orchestrator.sample_size import main, sample_size


def data(**changes):
    return {"stop_below": 0.05, "continue_from": 0.2, "per_week": 5, **changes}


class SampleSizeTest(unittest.TestCase):
    def test_results(self):
        self.assertEqual(sample_size(data()), {"sample": 22, "weeks": 5})
        self.assertEqual(sample_size(data(stop_below=0.1, continue_from=0.3)), {"sample": 20, "weeks": 4})
        self.assertEqual(sample_size(data(stop_below=0.4, continue_from=0.6)), {"sample": 38, "weeks": 8})

    def test_weeks_are_rounded_up(self):
        for per_week, weeks in ((1, 22), (21, 2), (22, 1), (1000, 1)):
            with self.subTest(per_week=per_week):
                self.assertEqual(sample_size(data(per_week=per_week))["weeks"], weeks)

    def test_unknown_per_week(self):
        self.assertEqual(sample_size(data(per_week=None)), {"sample": 22, "weeks": None})

    def test_refused_keys(self):
        missing = data()
        del missing["per_week"]
        for value in (missing, data(extra=1), {}, [], None, "text"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sample_size(value)

    def test_refused_thresholds(self):
        bad = (0, 1, -0.1, 1.5, True, False, None, "0.1", float("nan"), float("inf"), 10 ** 400)
        for name in ("stop_below", "continue_from"):
            for value in bad:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    sample_size(data(**{name: value}))
        for low, high in ((0.2, 0.2), (0.3, 0.2), (5e-324, 1e-323)):
            with self.subTest(low=low, high=high), self.assertRaises(ValueError):
                sample_size(data(stop_below=low, continue_from=high))

    def test_refused_per_week(self):
        for value in (0, -1, 1.5, 2.0, True, "5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sample_size(data(per_week=value))


class CommandLineTest(unittest.TestCase):
    def run_main(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.json"
            if content is not None:
                path.write_bytes(content)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main([str(path)])
        return code, out.getvalue(), err.getvalue()

    def test_accepted(self):
        code, out, err = self.run_main(json.dumps(data()).encode())
        self.assertEqual((code, out, err), (0, '{"sample": 22, "weeks": 5}\n', ""))

    def test_refused(self):
        cases = {
            "unreadable": None,
            "invalid_json": b"{marker",
            "invalid_encoding": b"\xffmarker",
            "extra_key": json.dumps(data(marker=1)).encode(),
            "bad_value": json.dumps(data(per_week="marker")).encode(),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                code, out, err = self.run_main(content)
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(len(err.splitlines()), 1)
                self.assertNotIn("marker", err)


if __name__ == "__main__":
    unittest.main()
