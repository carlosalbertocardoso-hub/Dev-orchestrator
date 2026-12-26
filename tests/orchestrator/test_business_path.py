import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import business_path

STEPS = ["opportunity", "offer", "experiment", "payment", "delivery", "repeat"]


def build(*done):
    """A path with the given done values; the steps left over are not done."""
    values = list(done) + [False] * (len(STEPS) - len(done))
    return {name: {"done": value, "evidence": "proof" if value is True else None}
            for name, value in zip(STEPS, values)}


class AssessTest(unittest.TestCase):
    def check(self, path, reached, following, unknown=(), out_of_order=()):
        self.assertEqual(business_path.assess(path), {"reached": reached, "next": following,
                                                      "unknown": list(unknown), "out_of_order": list(out_of_order)})

    def test_nothing_done(self):
        self.check(build(), None, "opportunity")

    def test_partly_done(self):
        self.check(build(True, True), "offer", "experiment")

    def test_all_done(self):
        self.check(build(*[True] * 6), "repeat", None)

    def test_unknown_stops_the_run(self):
        self.check(build(True, None, True, False, None, True), "opportunity", "offer",
                   unknown=["offer", "delivery"], out_of_order=["experiment", "repeat"])

    def test_first_not_done_with_later_done(self):
        self.check(build(False, True), None, "opportunity", out_of_order=["offer"])

    def test_evidence_is_allowed_on_a_step_that_is_not_done(self):
        path = build()
        path["opportunity"] = {"done": None, "evidence": "a note"}
        self.check(path, None, "opportunity", unknown=["opportunity"])

    def test_refused_paths(self):
        missing = build()
        del missing["repeat"]
        extra = {**build(), "other": {"done": False, "evidence": None}}
        for path in (missing, extra, {}, [], None, "path"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                business_path.assess(path)

    def test_refused_steps(self):
        steps = (None, [], {}, {"done": False}, {"evidence": None},
                 {"done": False, "evidence": None, "other": 1},
                 {"done": 1, "evidence": "proof"}, {"done": 0, "evidence": None},
                 {"done": "yes", "evidence": "proof"}, {"done": True, "evidence": None},
                 {"done": True, "evidence": ""}, {"done": False, "evidence": "  "},
                 {"done": None, "evidence": 5})
        for step in steps:
            with self.subTest(step=step), self.assertRaises(ValueError):
                business_path.assess({**build(), "repeat": step})


class CommandLineTest(unittest.TestCase):
    def run_main(self, content):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "path.json"
            if content is not None:
                file.write_bytes(content)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = business_path.main([str(file)])
        return code, out.getvalue(), err.getvalue()

    def test_accepted(self):
        code, out, err = self.run_main(json.dumps(build(True)).encode())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, '{"next": "offer", "out_of_order": [], "reached": "opportunity", "unknown": []}\n')

    def test_refused(self):
        refused = json.dumps({**build(), "SECRET": 1}).encode()
        for content in (None, b"SECRET {", b"\xff SECRET", refused):
            with self.subTest(content=content):
                code, out, err = self.run_main(content)
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(len(err.splitlines()), 1)
                self.assertNotIn("SECRET", err)


if __name__ == "__main__":
    unittest.main()
