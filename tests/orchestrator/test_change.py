import contextlib
import io
import os
import tempfile
import unittest

from orchestrator import change


class CompareTest(unittest.TestCase):
    def test_accepted(self):
        self.assertEqual(
            change.compare({"before": 80, "after": 100}),
            {"difference": 20, "percent": 25.0},
        )
        self.assertEqual(
            change.compare({"before": 3, "after": 2}),
            {"difference": -1, "percent": -33.33},
        )

    def test_zero_before_has_no_percent(self):
        self.assertEqual(
            change.compare({"before": 0, "after": 5}),
            {"difference": 5, "percent": None},
        )

    def test_unknown_stays_unknown(self):
        for before, after in ((None, 5), (5, None), (None, None), (0, None)):
            with self.subTest(before=before, after=after):
                self.assertEqual(
                    change.compare({"before": before, "after": after}),
                    {"difference": None, "percent": None},
                )

    def test_rejected(self):
        cases = [
            None,
            [],
            {},
            {"before": 1},
            {"before": 1, "after": 2, "extra": 3},
            {"before": True, "after": 2},
            {"before": 1, "after": "2"},
            {"before": -1, "after": 2},
            {"before": None, "after": -2},
            {"before": float("nan"), "after": 2},
            {"before": 1, "after": float("inf")},
            {"before": 5e-324, "after": 1e308},
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    change.compare(data)


class MainTest(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = change.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_bytes(self, raw):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "input.json")
            with open(path, "wb") as handle:
                handle.write(raw)
            return self.run_main([path])

    def test_accepted(self):
        self.assertEqual(
            self.run_bytes(b'{"before": 80, "after": 100}'),
            (0, '{"difference": 20, "percent": 25.0}\n', ""),
        )

    def test_unknown(self):
        self.assertEqual(
            self.run_bytes(b'{"before": null, "after": 100}'),
            (0, '{"difference": null, "percent": null}\n', ""),
        )

    def test_rejected(self):
        cases = [
            b"not json",
            b"\xff",
            b'{"before": 1, "before": 2, "after": 3}',
            b'{"before": NaN, "after": 3}',
            b'{"before": 1, "after": 2}' + b" " * change.MAX_INPUT_BYTES,
        ]
        for raw in cases:
            with self.subTest(raw=raw[:40]):
                self.assertEqual(
                    self.run_bytes(raw), (2, "", "change refused\n")
                )

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = os.path.join(directory, "missing.json")
            self.assertEqual(
                self.run_main([missing]), (2, "", "change refused\n")
            )


if __name__ == "__main__":
    unittest.main()
