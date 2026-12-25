import ast
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import board, drills
from test_loop import NOW


class Battery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.battery = drills.load()

    def test_every_exercise_fails_as_noted_and_its_module_was_right(self):
        self.assertEqual([], drills.check(self.battery))

    def test_nothing_has_to_be_guessed(self):
        """What a module imports is shown whole: neither missing nor emptied in the same batch."""
        for batch in self.battery["batches"]:
            emptied = {e["path"] for e in batch}
            for exercise in batch:
                text = drills.original(board.ROOT, self.battery["base_sha"], exercise["path"]).decode()
                needed = set()
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith("orchestrator")):
                        name = (node.module or "").removeprefix("orchestrator").strip(".")
                        needed |= {name} if name else {alias.name for alias in node.names}
                needed = {f"orchestrator/{name}.py" for name in needed}
                self.assertLessEqual(needed, set(exercise["shown"]), exercise["id"])
                self.assertFalse(emptied & set(exercise["shown"]), exercise["id"])

    def test_only_function_bodies_go(self):
        text = ('"""Doc."""\nLIMIT = 3\n\n\ndef one(a):\n    """Says."""\n    # why\n    return a + LIMIT\n\n\n'
                'class Two:\n    size = 1\n\n    def three(self): return 1\n\n    def four(self):\n        return 2\n')
        self.assertEqual(text.replace("return a + LIMIT", "raise NotImplementedError")
                         .replace("return 2", "raise NotImplementedError"),
                         board.dispatch.replace_exact(text, drills.emptied(text)))
        with self.assertRaisesRegex(ValueError, "nothing_to_empty"):
            drills.emptied("LIMIT = 3\n")

    def test_a_wrong_note_is_found(self):
        changed = copy.deepcopy(self.battery)
        changed["batches"] = [changed["batches"][0][:1]]
        changed["batches"][0][0]["failing"] = ["test_x.X.test_y"]
        self.assertEqual([changed["batches"][0][0]["id"]], drills.check(changed))

    def test_the_executor_takes_every_batch_and_the_agent_learns_nothing_else(self):
        made = drills.make(self.battery, "secretvariant", 1, NOW)
        self.assertEqual((4, 18), (len(made), sum(len(m["drill"]) for m in made.values())))
        for name, manifest in made.items():
            board.dispatch.check_options(manifest)
            _, compiled = board.dispatch.preflight(manifest, str(board.ROOT))
            import drill_run
            prompt = compiled.prompt + drill_run.delivery(manifest)
            self.assertLess(len(manifest["context_files"]) + 2, manifest["spec"]["max_turns"])
            for exercise in manifest["drill"]:
                self.assertNotIn(exercise["faults"][0]["old"], prompt)
                self.assertIn(f"tests/orchestrator/test_{Path(exercise['path']).stem}.py", manifest["context_files"])
            self.assertNotIn("secretvariant", prompt)

    def test_the_untouched_module_is_a_solution(self):
        import drill_run
        manifest = drills.manifest_of(self.battery, self.battery["batches"][0])
        with tempfile.TemporaryDirectory() as directory:
            for item in manifest["drill"]:
                text = drills.original(board.ROOT, self.battery["base_sha"], item["path"]).decode()
                path = Path(directory, item["path"])
                path.parent.mkdir(exist_ok=True)
                path.write_text(text)
                edits = [{"old": drill_run.faulty(directory, item), "new": text}]
                self.assertEqual(text, drill_run.corrected(directory, item, edits, 20_000))

    def test_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            for code, spec in ((0, None), (2, '{"risk": "high"}')):
                arguments = ["make", "--variant", "a", "--out", str(Path(directory, "out"))]
                if spec:
                    Path(directory, "spec.json").write_text(spec)
                    arguments += ["--spec", str(Path(directory, "spec.json"))]
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(code, drills.main(arguments))
            self.assertEqual(4, len(list(Path(directory, "out").iterdir())))


if __name__ == "__main__":
    unittest.main()
