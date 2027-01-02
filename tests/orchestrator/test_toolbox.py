import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orchestrator import toolbox
from orchestrator.planner import assign


class SkillSelectionTests(unittest.TestCase):
    def test_only_accepted_entries_are_offered_and_at_most_two(self):
        entries = toolbox.load()
        refused = {e["id"] for e in entries if e["decision"] in ("evaluate", "discard", "adapt")}
        for category in toolbox.CATEGORIES:
            for surface in toolbox.SURFACES:
                chosen = toolbox.choose(category, surface, entries)
                self.assertLessEqual(len(chosen), toolbox.MAX_LOADED)
                self.assertFalse(set(chosen) & refused, (category, surface))
        self.assertIn("superpowers", refused)

    def test_the_dispatcher_only_gets_our_own_contract(self):
        own = {e["id"] for e in toolbox.load() if e["origin"] == "own"}
        for category in toolbox.CATEGORIES:
            self.assertLessEqual(set(toolbox.choose(category, "dispatcher")), own)
        self.assertEqual(["prompt-contract"], toolbox.choose("prompt", "dispatcher"))
        with self.assertRaises(ValueError):
            toolbox.choose("unknown", "codex")

    def test_an_unknown_category_is_refused_in_one_line(self):
        reply = subprocess.run([sys.executable, "-B", "-m", "orchestrator.toolbox", "nothing", "claude"],
                               capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2])
        self.assertEqual((reply.returncode, reply.stdout, len(reply.stderr.splitlines())), (2, "", 1))

    def test_the_planner_refuses_a_broken_plan_in_one_line(self):
        with tempfile.TemporaryDirectory() as place:
            plan = Path(place, "plan.json")
            for bad in ("", "null", "[]", "{}", '{"subtasks": [null]}', '{"subtasks": [{}]}', "[" * 100000):
                plan.write_text(bad)
                reply = subprocess.run([sys.executable, "-B", "-m", "orchestrator.planner", str(plan)],
                                       capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2])
                self.assertEqual((reply.returncode, reply.stdout, len(reply.stderr.splitlines())), (2, "", 1), bad[:20])

    def test_the_planner_names_skills_and_the_smallest_accelerator(self):
        self.assertEqual(["codex-review"], assign({"kind": "review"})["skills"])
        front = assign({"kind": "implementation", "category": "frontend", "surface": "claude-code-cloud"})
        self.assertEqual(["frontend-design", "web-checklist"], front["skills"])
        base = {"kind": "ml_experiment", "data": "synthetic"}
        self.assertEqual("cpu", assign(base)["accelerator"])
        self.assertEqual("gpu", assign(dict(base, traits=["gpu"]))["accelerator"])
        tpu = assign(dict(base, traits=["tpu"]))
        self.assertEqual(("blocked", "tpu"), (tpu["status"], tpu["accelerator"]))


class CatalogEntryTests(unittest.TestCase):
    def load(self, entries):
        with tempfile.TemporaryDirectory() as place:
            path = Path(place, "catalog.json")
            path.write_text(json.dumps({"skills": entries}))
            return toolbox.load(path)

    def test_a_broken_entry_is_refused(self):
        good = toolbox.load()[0]
        self.assertEqual(self.load([good]), [good])
        for bad in ({**good, "extra": 1}, {**good, "category": "made-up"}, {**good, "decision": "maybe"},
                    {**good, "surfaces": ["nowhere"]}, {**good, "reason": ""}, {**good, "evidence": ""}):
            with self.assertRaises(ValueError):
                self.load([bad])
        with self.assertRaises(ValueError):
            self.load([good, good])

    def test_adopted_ones_come_first_and_only_two_are_loaded(self):
        base = {**toolbox.load()[0], "category": "prompt", "surfaces": ["codex"], "origin": "own"}
        entries = [{**base, "id": name, "decision": decision}
                   for name, decision in (("later", "on_demand"), ("a", "adopt"), ("b", "adopt"))]
        self.assertEqual(toolbox.choose("prompt", "codex", entries), ["a", "b"])
        self.assertEqual(toolbox.choose("prompt", "codex", entries[:2]), ["a", "later"])

    def test_command_exit_codes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(toolbox.main([]), 1)
            self.assertEqual(toolbox.main(["prompt", "dispatcher"]), 0)


if __name__ == "__main__":
    unittest.main()
