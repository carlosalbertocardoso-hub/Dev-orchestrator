"""The notebook of vectors against a simulated Kaggle: no network, no account and no model."""

import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kaggle"))
import run_search  # noqa: E402

base = run_search.base
WANTED = run_search.prepare()[1]
DENIED = (1, "Cannot access kernel 'me/x' (Permission 'kernels.get' was denied).")
COMPLETE = (0, 'me/x has status "KernelWorkerStatus.COMPLETE"')


def answer(**changes):
    angles = [i * 0.011 for i in range(len(WANTED))]
    return {"schema": 1, "error": None, "versions": {"keras": "3"},
            "vectors": [[math.cos(a), math.sin(a)] for a in angles], **changes}


class Kaggle:
    def __init__(self, status, result):
        self.status, self.result, self.calls, self.meta = list(status), result, [], None

    def __call__(self, *arguments):
        self.calls.append(arguments[1])
        if arguments[1] == "view":
            return 0, "- username: me\n"
        if arguments[1] == "status":
            return self.status.pop(0)
        if arguments[1] == "list":
            return 0, "Not found\n"
        folder = Path(arguments[arguments.index("-p") + 1])
        if arguments[1] == "push":
            self.meta = json.loads((folder / "kernel-metadata.json").read_text())
            return 0, "Kernel version 1 successfully pushed."
        (folder / "experiment.json").write_text(json.dumps(self.result))
        return 0, ""


def run(kaggle):
    with tempfile.TemporaryDirectory() as folder:
        return run_search.execute(Path(folder), kaggle, sleep=lambda _: None, clock=lambda: 0)


class Search(unittest.TestCase):
    def test_it_launches_once_private_and_without_internet(self):
        kaggle = Kaggle([DENIED, COMPLETE], answer())
        with mock.patch.object(run_search, "LAUNCHED", frozenset()):
            summary = run(kaggle)
        self.assertEqual((kaggle.calls.count("push"), summary["launched"]), (1, True))
        self.assertEqual((kaggle.meta["is_private"], kaggle.meta["enable_internet"], kaggle.meta["enable_gpu"]),
                         (True, False, False))
        self.assertEqual(kaggle.meta["model_sources"], [run_search.MODEL])
        self.assertIsNone(summary["comparison"]["adopt"])

    def test_an_existing_notebook_is_only_collected(self):
        kaggle = Kaggle([COMPLETE, COMPLETE], answer())
        self.assertFalse(run(kaggle)["launched"])
        self.assertNotIn("push", kaggle.calls)

    def test_a_spent_launch_is_never_repeated(self):
        self.assertIn(run_search.prepare()[3], run_search.LAUNCHED)
        kaggle = Kaggle([DENIED], answer())
        with self.assertRaisesRegex(base.KaggleFailed, "already_launched_and_not_found"):
            run(kaggle)
        self.assertNotIn("push", kaggle.calls)

    def test_a_model_that_did_not_load_or_bad_vectors_give_no_comparison(self):
        for result, code in ((answer(error="ImportError: x", vectors=[]), "could_not_use_the_model"),
                             (answer(vectors=[[1.0, 0.0]]), "vectors_count"), ({"schema": 1}, "unreadable_result")):
            with self.assertRaisesRegex(base.ExperimentFailed, code):
                run(Kaggle([COMPLETE, COMPLETE], result))

    def test_the_notebook_reports_its_own_failure(self):
        """Here there is no model: it must end and say so, not disappear."""
        code = run_search.prepare()[2].replace("/kaggle/", "/nowhere/")
        compile(code, "notebook", "exec")
        with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder), \
                contextlib.redirect_stdout(io.StringIO()):
            exec(code, {"__name__": "notebook"})
            result = json.loads(Path("experiment.json").read_text())
        self.assertTrue(result["error"])
        self.assertEqual(result["vectors"], [])

    def test_only_the_invented_batteries_are_sent(self):
        allowed = {q["question"] for b in run_search.semantic.load_batteries() for q in b["questions"]}
        self.assertTrue(all(t.startswith("passage: ") or t.removeprefix("query: ") in allowed for t in WANTED))

    def test_the_second_search_has_its_own_model_and_questions(self):
        model, confirmation = run_search.SEARCHES["search-002"]
        batteries, wanted, _, name = run_search.prepare("search-002")
        self.assertTrue(name.startswith("dvs-search-002-") and len(name) <= 50)
        self.assertEqual((confirmation.name, len(batteries[1]["questions"])), ("knowledge_battery_3.json", 30))
        old = {q["question"] for b in run_search.semantic.load_batteries() for q in b["questions"]}
        self.assertFalse(old & {q["question"] for q in batteries[1]["questions"]})
        angles = [i * 0.011 for i in range(len(wanted))]
        kaggle = Kaggle([DENIED, COMPLETE], answer(vectors=[[math.cos(a), math.sin(a)] for a in angles]))
        with tempfile.TemporaryDirectory() as folder:
            summary = run_search.execute(Path(folder), kaggle, "search-002", sleep=lambda _: None, clock=lambda: 0)
        self.assertEqual((summary["experiment"], summary["model"], kaggle.meta["model_sources"]),
                         ("search-002", model, [model]))

    def test_dry_run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(run_search.main(["--dry-run"]), 0)
        self.assertFalse(json.loads(out.getvalue())["launched"])


if __name__ == "__main__":
    unittest.main()
