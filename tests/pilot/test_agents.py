import copy
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from orchestrator import agents  # noqa: E402

EXAM = {"key": 6, "key_sha256": "a" * 64, "with": [{"found": 4, "false_alarms": 0}, {"found": 3, "false_alarms": 0}],
        "without": [{"found": 3, "false_alarms": 0}, {"found": 3, "false_alarms": 0}]}
AGENT = {"name": "one", "group": "projects", "method": "docs/one.md", "tools": ["Read", "Bash"], "exam": EXAM}
TEXT = "---\nname: one\ndescription: x\ntools: Read, Bash\n---\nbody\n"


def exam(found, false_alarms=0):
    changed = copy.deepcopy(EXAM)
    changed["with"][0] = {"found": found, "false_alarms": false_alarms}
    return changed


class AgentsTest(unittest.TestCase):
    """Here and not in tests/orchestrator: the executor's sandbox does not copy .claude."""

    def look(self, agent=AGENT, text=TEXT):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("orchestrator", ".claude/agents", "docs"):
                (root / name).mkdir(parents=True)
            (root / "docs/one.md").write_text("method", encoding="utf-8")
            (root / "orchestrator/agents.json").write_text(json.dumps({"agents": [agent] if agent else []}))
            if text:
                (root / ".claude/agents/one.md").write_text(text, encoding="utf-8")
            row, = agents.review(root)
            return row["state"], row["problems"]

    def test_the_agents_of_this_repository_are_consistent(self):
        self.assertEqual([], [r for r in agents.review() if r["problems"]])

    def test_the_rule_of_the_exam(self):
        for found, false_alarms, expected in ((4, 0, "adopt"), (4, 1, "adopt"), (4, 2, "reject"),
                                              (3, 0, "no_advantage"), (2, 0, "reject")):
            with self.subTest(found=found, false_alarms=false_alarms):
                self.assertEqual(expected, agents.verdict(exam(found, false_alarms)))

    def test_an_exam_that_cannot_be_right_is_refused(self):
        for bad in (exam(7), exam(-1), exam(True), {**EXAM, "with": EXAM["with"][:1]},
                    {**EXAM, "with": [], "without": []}, {**EXAM, "key_sha256": "x"}, {"key": 6}):
            with self.subTest(bad=bad):
                state, problems = self.look({**AGENT, "exam": bad})
                self.assertEqual("invalid_exam", state)
                self.assertTrue(problems)

    def test_only_an_agent_that_passed_is_in_use(self):
        self.assertEqual(("adopt", []), self.look())
        self.assertEqual(("adopt", ["file_missing"]), self.look(text=None))
        for found, state in ((3, "no_advantage"), (2, "reject")):
            self.assertEqual((state, ["in_use_without_passing"]), self.look({**AGENT, "exam": exam(found)}))
            self.assertEqual((state, []), self.look({**AGENT, "exam": exam(found)}, text=None))
        self.assertEqual(("unexamined", ["exam_needed"]), self.look({**AGENT, "exam": None}))
        self.assertEqual(("unregistered", ["not_registered"]), self.look(None))

    def test_a_role_without_method_needs_the_plain_model_to_do_the_job(self):
        role = {**AGENT, "method": None}
        self.assertEqual(("role", []), self.look(role))
        weak = copy.deepcopy(EXAM)
        weak["without"][0]["found"] = 2
        self.assertEqual(("reject", ["in_use_without_passing"]), self.look({**role, "exam": weak}))
        noisy = copy.deepcopy(EXAM)
        noisy["without"][0]["false_alarms"] = 3
        self.assertEqual("reject", self.look({**role, "exam": noisy})[0])

    def test_what_the_objective_needs_and_nobody_covers_is_proposed(self):
        everything = [{"id": f"{group}-{stage}", "group": group, "stage": stage, "text": "x", "agent": "one", "wait": None,
                       "look_again": None} for group, stages in agents.STAGES.items() for stage in stages]

        def missing(**changes):
            jobs = [{**everything[0], **changes}, *everything[1:]]
            return [m["id"] for m in agents.missing({"agents": [AGENT], "jobs": jobs}, datetime.date(2026, 12, 25))]
        first = everything[0]["id"]
        self.assertEqual([], missing())
        self.assertEqual([], missing(agent="executor"))
        self.assertEqual([first], missing(agent=None))
        self.assertEqual([], missing(agent=None, wait="x", look_again="2026-12-26"))
        self.assertEqual([first], missing(agent=None, wait="x", look_again="2026-12-25"))
        for bad in ({"agent": "nobody"}, {"group": "x"}, {"stage": "x"}, {"wait": "x", "look_again": "2026-12-26"},
                    {"agent": None, "wait": "x"}, {"agent": None, "wait": "x", "look_again": "x"},
                    {"agent": None, "wait": "", "look_again": "2026-12-26"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                missing(**bad)
        failed = {**AGENT, "exam": exam(2)}  # it failed and left, but the register still names it
        self.assertEqual(len(everything), len(agents.missing({"agents": [failed], "jobs": everything},
                                                             datetime.date(2026, 12, 25))))
        with self.assertRaises(ValueError):
            agents.missing({"agents": [AGENT], "jobs": [*everything, everything[0]]}, datetime.date(2026, 12, 25))
        # Growth was never in the register because nobody had done it: a stage with no job shows by itself.
        no_growth = [job for job in everything if job["stage"] != "attract"]
        self.assertEqual(["projects-attract"], [m["id"] for m in agents.missing(
            {"agents": [AGENT], "jobs": no_growth}, datetime.date(2026, 12, 25))])

    def test_the_permissions_are_those_registered(self):
        self.assertEqual(["tools_differ"], self.look(text=TEXT.replace("Bash", "Bash, Write"))[1])
        self.assertEqual(["tool_not_allowed"],
                         self.look({**AGENT, "tools": ["Read", "Agent"]}, TEXT.replace("Bash", "Agent"))[1])
        self.assertEqual(["agent_without_tools_gets_all"], self.look(text=TEXT.replace("tools: Read, Bash\n", ""))[1])

    def test_the_file_is_short_and_carries_its_name(self):
        self.assertEqual(["too_long"], self.look(text=TEXT + "x\n" * 30)[1])
        self.assertEqual(["agent_name"], self.look(text=TEXT.replace("name: one", "name: two"))[1])
        self.assertEqual(["method_missing"], self.look({**AGENT, "method": "docs/none.md"})[1])
        self.assertEqual(["group"], self.look({**AGENT, "group": "other"})[1])


if __name__ == "__main__":
    unittest.main()
