import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


class VerdictJobTest(unittest.TestCase):
    flow = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())
    job = flow["jobs"]["verdict"]

    def test_it_cannot_write_and_runs_only_the_code_of_main(self):
        self.assertEqual(self.flow["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.flow["jobs"]["unit"])
        self.assertEqual(self.job["permissions"], {"contents": "read", "pull-requests": "read", "checks": "read"})
        checkout, verdict = self.job["steps"]
        self.assertEqual(checkout["with"], {"ref": "main", "persist-credentials": False})
        self.assertNotIn("${{", verdict["run"])
        self.assertNotIn("--publish", verdict["run"])
        self.assertNotIn("secrets.", str(self.flow))

    def test_only_a_verdict_that_cannot_be_given_is_red(self):
        for code, text, expected, mark in ((0, "v", 0, "::notice"), (1, "v", 0, "::error"), (3, "v", 0, "::warning"),
                                           (2, "", 1, ""), (1, "", 1, ""), (2, "v", 2, "")):
            with self.subTest(code=code, text=text), tempfile.TemporaryDirectory() as folder:
                fake = Path(folder, "python3")
                fake.write_text(f"#!/bin/sh\nprintf '%s' '{text}'\nexit {code}\n")
                fake.chmod(0o755)
                summary = Path(folder, "summary")
                run = subprocess.run(["bash", "-e", "-c", self.job["steps"][1]["run"]], capture_output=True, text=True, env={
                    "PATH": f"{folder}:{os.environ['PATH']}", "RUNNER_TEMP": folder, "NUMBER": "1",
                    "GITHUB_STEP_SUMMARY": str(summary)})
                self.assertEqual(run.returncode, expected, run.stderr)
                self.assertEqual([m for m in ("::notice", "::warning", "::error") if f"\n{m}" in run.stdout], [mark] if mark else [])
                self.assertTrue(run.stdout.startswith(text))
                self.assertEqual(summary.exists() and summary.read_text() == text, bool(text))


if __name__ == "__main__":
    unittest.main()
