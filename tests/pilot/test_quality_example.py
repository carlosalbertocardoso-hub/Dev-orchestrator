import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from orchestrator import browser, page_speed, quality  # noqa: E402


@unittest.skipUnless(browser.find() or os.environ.get("GITHUB_ACTIONS") == "true", "no browser here")
class ExampleTest(unittest.TestCase):
    """Here and not in tests/orchestrator: the executor's sandbox does not copy docs/."""

    def test_the_documented_example_with_a_real_browser(self):
        report = quality.evaluate(ROOT / "docs/ejemplos/calidad/objetivo.json")
        self.assertEqual(report["result"]["verdict"], "unknown")
        self.assertEqual(report["result"]["failed"], [])
        self.assertEqual(report["result"]["unknown"], report["not_evaluated"], report["details"])
        self.assertEqual(len(report["speed"]["loads"]), page_speed.RUNS)


if __name__ == "__main__":
    unittest.main()
