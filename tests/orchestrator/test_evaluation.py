import ast
import contextlib
import importlib.util
import io
import sys
import types
import unittest
from pathlib import Path

from orchestrator.planner import KINDS

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"kaggle/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_benchmarks():
    """Just enough of kaggle_benchmarks to import the task and score it offline."""
    module = types.ModuleType("kaggle_benchmarks")
    module.chats = types.SimpleNamespace(new=lambda name: contextlib.nullcontext())
    module.llm = None

    def task(name):
        def decorate(function):
            function.run = lambda llm: None
            return function
        return decorate

    module.task = task
    return module


class Evaluation(unittest.TestCase):
    def test_the_task_scores_every_kind_of_the_planner(self):
        sys.modules["kaggle_benchmarks"] = fake_benchmarks()
        try:
            task = load("eval_task_kinds")
        finally:
            del sys.modules["kaggle_benchmarks"]
        self.assertEqual(set(KINDS), set(task.KINDS))
        self.assertEqual(set(KINDS), {expected for _, expected in task.CASES})
        answers = dict(task.CASES)
        perfect = types.SimpleNamespace(prompt=lambda text: f"`{answers[text.rsplit('Request: ', 1)[1]]}`.")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(1.0, task.orch_subtask_kinds(perfect))

    def test_an_unreadable_or_used_quota_stops_it(self):
        evaluate = load("evaluate")
        self.assertEqual(0.5, evaluate.daily_used('Warning: x\n[{"period": "Daily", "used": "$0.50"}]'))
        for text in ("", "[]", '[{"period": "Daily"}]'):
            with self.assertRaises(SystemExit):
                evaluate.daily_used(text)

    def test_it_runs_only_when_it_surely_never_ran(self):
        evaluate = load("evaluate")
        real = evaluate.subprocess.run

        def answering(code, text):
            return lambda *a, **k: types.SimpleNamespace(returncode=code, stdout="", stderr=text)

        try:
            evaluate.subprocess.run = answering(1, "Task 'orch-subtask-kinds' not found. Verify the name")
            evaluate.require_unused()
            for code, text in ((0, "Task: orch-subtask-kinds"), (1, "429 Too Many Requests")):
                evaluate.subprocess.run = answering(code, text)
                with self.assertRaises(SystemExit):
                    evaluate.require_unused()
        finally:
            evaluate.subprocess.run = real

    def test_the_task_file_is_one_the_cli_accepts(self):
        source = (ROOT / "kaggle/eval_task_kinds.py").read_text()
        ast.parse(source)
        self.assertIn('@kbench.task(name="orch-subtask-kinds")', source)


if __name__ == "__main__":
    unittest.main()
