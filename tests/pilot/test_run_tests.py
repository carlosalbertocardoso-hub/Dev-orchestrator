import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("run_tests", ROOT / ".github/run_tests.py")
run_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_tests)

CASE = "import unittest\nclass T(unittest.TestCase):\n"
GOOD = CASE + "    def test_a(self): pass\n    def test_b(self): pass\n"


class RunTests(unittest.TestCase):
    def run_with(self, **files):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in {"one/test_good": GOOD, "two/test_good": GOOD, **files}.items():
                path = Path(folder, name + ".py")
                path.parent.mkdir(exist_ok=True)
                path.write_text(text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = run_tests.main(folder, ("one", "two"), 2)
        return code, out.getvalue()

    def test_everything_runs(self):
        code, out = self.run_with()
        self.assertEqual(code, 0, out)
        self.assertIn("Ran 4 of 4 tests in 2 files, 0 skipped", out)

    def test_what_makes_it_fail(self):
        for name, text in {
            "a failure": CASE + "    def test_a(self): self.fail('seen here')\n",
            "a crash": CASE + "    def test_a(self): import os; os._exit(0)\n",
            "a file that cannot be read": "import nothing_like_this\n",
            "no tests": "x = 1\n",
            "a changing number of tests": "import sys\n" + CASE + "    def test_a(self): pass\n"
                                          "if '-p' in sys.argv:\n    T.test_c = lambda self: None\n",
        }.items():
            with self.subTest(name):
                code, out = self.run_with(**{"two/test_bad": text})
                self.assertEqual(code, 1, out)
        self.assertIn("seen here", self.run_with(**{"one/test_bad": CASE + "    def test_a(self): self.fail('seen here')\n"})[1])

    def test_a_skipped_test_is_shown(self):
        code, out = self.run_with(**{"one/test_skip": CASE + "    @unittest.skip('x')\n    def test_a(self): pass\n"})
        self.assertEqual(code, 0)
        self.assertIn("1 tests, 1 skipped  one/test_skip.py", out)

    def test_the_workflow_uses_it_with_both_suites(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())
        commands = [step.get("run") for step in flow["jobs"]["unit"]["steps"]]
        self.assertIn("python3 -B .github/run_tests.py", commands)
        self.assertEqual(run_tests.SUITES, ("tests/orchestrator", "tests/pilot"))
        self.assertEqual({p.parent.name for p in (ROOT / "tests").rglob("test*.py")}, {"orchestrator", "pilot"})


if __name__ == "__main__":
    unittest.main()
