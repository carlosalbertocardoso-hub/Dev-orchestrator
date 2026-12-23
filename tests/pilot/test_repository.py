"""Properties of this repository that the dispatcher relies on."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orchestrator import ledger

ROOT = Path(__file__).resolve().parents[2]


class Repository(unittest.TestCase):
    def test_the_suite_passes_with_only_what_the_sandbox_copies(self):
        """A Python task sees orchestrator/ and tests/ only; anything else would waste its attempt."""
        with tempfile.TemporaryDirectory() as directory:
            for name in ("orchestrator", "tests"):
                shutil.copytree(ROOT / name, Path(directory, name), ignore=shutil.ignore_patterns("__pycache__"))
            reply = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/orchestrator"],
                                   cwd=directory, capture_output=True, text=True, timeout=300)
        self.assertEqual(reply.returncode, 0, reply.stderr[-2000:])

    def test_the_committed_runs_are_recorded(self):
        records = {r["task_id"]: r for r in ledger.load()}
        self.assertEqual(records["ibf-cookie-tests-1"]["verification"]["total_tests"], 115)
        for record in records.values():
            self.assertEqual(ledger.repository_of(record), record["repository"])


if __name__ == "__main__":
    unittest.main()
