import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from orchestrator import board

ROOT = Path(__file__).resolve().parents[2]


class WatchWorkflow(unittest.TestCase):
    flow = yaml.safe_load((ROOT / ".github/workflows/watch.yml").read_text())
    job = flow["jobs"]["health"]

    def test_the_board_knows_its_name(self):
        self.assertEqual(list(self.flow["jobs"]), [board.WATCHER])
        self.assertNotIn("name", self.job)

    def test_it_only_reads(self):
        self.assertEqual(set(self.flow["permissions"].values()), {"read"})
        self.assertNotIn("permissions", self.job)
        self.assertNotIn("secrets.", str(self.flow))
        checkout, check = self.job["steps"]
        self.assertEqual(checkout["with"], {"fetch-depth": 0, "persist-credentials": False})
        self.assertNotIn("${{", check["run"])

    def test_red_only_when_something_is_broken_or_refused(self):
        for code, expected, mark in ((0, 0, ""), (3, 0, "::warning"), (1, 1, "::error"), (2, 1, "::error")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                fake = Path(folder, "python3")
                fake.write_text(f"#!/bin/sh\necho estado\nexit {code}\n")
                fake.chmod(0o755)
                summary = Path(folder, "summary")
                run = subprocess.run(["bash", "-e", "-c", self.job["steps"][1]["run"]], capture_output=True, text=True,
                                     env={"PATH": f"{folder}:{os.environ['PATH']}", "RUNNER_TEMP": folder,
                                          "GITHUB_STEP_SUMMARY": str(summary)})
                self.assertEqual((run.returncode, summary.read_text()), (expected, "estado\n"), run.stderr)
                self.assertEqual([m for m in ("::warning", "::error") if m in run.stdout], [mark] if mark else [])


if __name__ == "__main__":
    unittest.main()
