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
        checkout, check, beat = self.job["steps"]
        self.assertNotIn("secrets.", str({**self.flow, "jobs": [checkout, check]}))
        self.assertEqual(beat["env"], {"BEAT": "${{ secrets.ILERT_BEAT_URL }}"})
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

    def test_it_says_it_is_alive_only_after_a_good_check(self):
        beat = self.job["steps"][2]
        self.assertNotIn("if", beat)  # the default: not after a red step
        self.assertNotIn("${{", beat["run"])
        for url, curl, said in (("", 0, "::notice"), ("https://beat.example/x", 0, ""), ("https://beat.example/x", 22, "::warning")):
            with self.subTest(url=url, curl=curl), tempfile.TemporaryDirectory() as folder:
                fake, seen = Path(folder, "curl"), Path(folder, "seen")
                fake.write_text(f'#!/bin/sh\necho "$@" > {seen}\nexit {curl}\n')
                fake.chmod(0o755)
                run = subprocess.run(["bash", "-e", "-c", beat["run"]], capture_output=True, text=True,
                                     env={"PATH": f"{folder}:{os.environ['PATH']}", "BEAT": url})
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(seen.exists() and url in seen.read_text(), bool(url))
                self.assertEqual([m for m in ("::notice", "::warning") if m in run.stdout], [said] if said else [])


if __name__ == "__main__":
    unittest.main()
