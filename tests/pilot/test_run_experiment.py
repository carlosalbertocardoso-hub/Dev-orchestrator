"""The Kaggle launcher against a simulated client: nothing here uses the network or an account."""

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("run_experiment", ROOT / "kaggle/run_experiment.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

DENIED = (1, "Cannot access kernel 'me/x' (Permission 'kernels.get' was denied).")
ABSENT = (0, "Not found\n")


class Kaggle:
    """A client whose answers are written beforehand; it runs the notebook it receives."""

    def __init__(self, status=(), listing=ABSENT, push=(0, "Kernel version 1 successfully pushed."), change=None):
        self.status, self.listing, self.push, self.change = list(status), listing, push, change
        self.calls, self.notebook, self.meta = [], None, None

    def __call__(self, *arguments):
        self.calls.append(arguments[1])
        if arguments[:2] == ("config", "view"):
            return 0, "Configuration values\n- username: me\n"
        if arguments[1] == "status":
            return self.status.pop(0) if len(self.status) > 1 else self.status[0]
        if arguments[1] == "list":
            return self.listing
        folder = Path(arguments[arguments.index("-p") + 1])
        if arguments[1] == "push":
            self.notebook = (folder / "experiment.py").read_text()
            self.meta = json.loads((folder / "kernel-metadata.json").read_text())
            return self.push
        notebook = self.notebook or launcher.prepare("demand-001")[1]
        (folder / "notebook.py").write_text(notebook)
        subprocess.run([sys.executable, "-I", "notebook.py"], cwd=folder, check=True, capture_output=True, timeout=60)
        if self.change:
            path = folder / launcher.OUTPUT
            path.write_text(self.change(path.read_text()))
        return 0, ""


def has(state):
    return 0, f'me/x has status "KernelWorkerStatus.{state}"'


class Launcher(unittest.TestCase):
    def run_with(self, kaggle, clock=lambda: 0):
        with tempfile.TemporaryDirectory() as folder:
            summary = launcher.execute("demand-001", Path(folder), kaggle, lambda _: None, clock)
            self.assertTrue(Path(folder, launcher.OUTPUT).is_file())
        return summary

    def test_a_new_experiment_runs_once_and_is_reproduced(self):
        kaggle = Kaggle([DENIED, has("QUEUED"), has("RUNNING"), has("COMPLETE")])
        summary = self.run_with(kaggle)
        self.assertEqual((summary["launched"], summary["reproduced"], summary["identical"]), (True, True, True))
        self.assertEqual(kaggle.calls.count("push"), 1)
        self.assertEqual({k: kaggle.meta[k] for k in ("is_private", "enable_gpu", "enable_internet")},
                         {"is_private": True, "enable_gpu": False, "enable_internet": False})
        self.assertEqual(kaggle.meta["title"], summary["notebook"])

    def test_an_existing_one_is_collected_not_launched(self):
        for states in ([has("COMPLETE")], [has("RUNNING"), has("RUNNING"), has("COMPLETE")]):
            kaggle = Kaggle(states)
            self.assertFalse(self.run_with(kaggle)["launched"])
            self.assertNotIn("push", kaggle.calls)

    def test_a_doubt_never_launches(self):
        name = launcher.prepare("demand-001")[2]
        for kaggle in (Kaggle([(1, "connection reset")]), Kaggle([(0, "something else")]),
                       Kaggle([DENIED], listing=(1, "")), Kaggle([DENIED], listing=(0, "<html>")),
                       Kaggle([DENIED], listing=(0, f"ref,title\nme/{name},x\n"))):
            with self.assertRaises(launcher.KaggleFailed):
                self.run_with(kaggle)
            self.assertNotIn("push", kaggle.calls)

    def test_failures_of_kaggle_and_of_the_experiment_are_different(self):
        with self.assertRaisesRegex(launcher.KaggleFailed, "launch_refused_by_a_limit"):
            self.run_with(Kaggle([DENIED], push=(0, "Kernel push error: Maximum batch CPU session count reached")))
        with self.assertRaisesRegex(launcher.ExperimentFailed, "notebook_ended_as_error"):
            self.run_with(Kaggle([has("ERROR")]))
        ticks = iter(range(0, 10 ** 6, 500))
        with self.assertRaisesRegex(launcher.KaggleFailed, "still_unfinished.*last: running"):
            self.run_with(Kaggle([has("RUNNING")]), clock=lambda: next(ticks))

    def test_a_different_or_broken_result_is_not_accepted(self):
        for change, code in ((lambda t: t.replace('"mae": 3.', '"mae": 2.'), "result_differs"),
                             (lambda t: "SENTINEL", "unreadable_result"), (lambda t: '{"schema": 1}', "unreadable")):
            with self.assertRaisesRegex(launcher.ExperimentFailed, code):
                self.run_with(Kaggle([has("COMPLETE")], change=change))

    def test_only_listed_experiments(self):
        for name in ("missing", "../projects", "demand-001.json", ""):
            with self.assertRaisesRegex(ValueError, "unknown_experiment"):
                launcher.prepare(name)

    def test_the_name_depends_on_the_content(self):
        self.assertEqual(launcher.prepare("demand-001")[1:3], launcher.prepare("demand-001")[1:3])

    def test_numbers_may_differ_only_in_the_last_digits(self):
        self.assertTrue(launcher.same({"a": [1.0, "x"], "model_sha256": "1"}, {"a": [1.00001, "x"], "model_sha256": "2"}))
        for other in ({"a": [1.01, "x"]}, {"a": [1.0, "y"]}, {"a": [1.0]}, {"a": [None, "x"]}, {}):
            self.assertFalse(launcher.same({"a": [1.0, "x"]}, other))

    def test_dry_run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(launcher.main(["demand-001", "--dry-run"]), 0)
        self.assertFalse(json.loads(out.getvalue())["launched"])


if __name__ == "__main__":
    unittest.main()
