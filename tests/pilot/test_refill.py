import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import board, ledger, refill
import executor
from test_loop import NOW, ROOT, failed, run


def entry(name, after=(), **brief):
    module = name.replace("-", "_")
    return {"phase": "P3", "covers": "a part of the mandate", "after": list(after), "brief": {
        "project": "dev-orchestrator", "task_id": name, "class": "feature",
        "objective": "Add a small offline module that adds two integers and refuses anything else",
        "context_files": ["orchestrator/funnel.py"], "module": f"orchestrator.{module}",
        "output_files": [f"orchestrator/{module}.py", f"tests/orchestrator/test_{module}.py"],
        "criteria": [f"{module}.add(1, 2) returns 3 and add('1', 2) raises ValueError"], **brief}}


def pull(name, state="closed", merged=True, number=1):
    return {"head": {"ref": f"orch/{name}", "sha": "b" * 40, "repo": {"full_name": ledger.REPOSITORY}},
            "merged_at": "2026-12-24T08:00:00Z" if merged else None, "state": state, "number": number, "html_url": "u"}


def dry(**causes):
    """A snapshot with nothing waiting: every task there has a receipt, and main is green."""
    data = failed(**causes)
    data["main_checks"] = [{"status": "completed", "conclusion": "success"}]
    data["pulls"] = [pull(name) for name in data["tasks"]]
    return data


class Decide(unittest.TestCase):
    def names(self, data, *entries, touched=()):
        found = refill.decide(data, refill.check({"version": 1, "tasks": list(entries)}), set(touched))
        return found["reason"], [e["brief"]["task_id"] for e in found["queue"]], found

    def test_an_empty_queue_takes_the_backlog_in_its_order(self):
        reason, names, found = self.names(dry(old=None), entry("b-1"), entry("a-1"))
        self.assertEqual((None, ["b-1", "a-1"], 2, True), (reason, names, found["left"], found["write_more"]))

    def test_what_was_ever_queued_is_not_offered_again(self):
        used = dry(a_1=None, b_1_r1=None)
        used["records"] = [{"task_id": "c-1", "run_id": 1}]
        self.assertEqual("backlog_empty", self.names(used, entry("a-1"), entry("b-1"), entry("c-1"))[0])

    def test_when_it_stops(self):
        waiting = dry(old=None)
        waiting["tasks"]["w-1"] = {**waiting["tasks"]["old"], "digest": "e"}
        red, running, blind = dry(), dry(), dry()
        red["main_checks"][0]["conclusion"] = "failure"
        running["main_checks"][0].update(status="in_progress", conclusion=None)
        blind["pulls"] = None
        paused = {**dry(a_1="new_test_failed", b_1="new_test_failed")}
        for receipt in paused["results"].values():
            receipt["stored_at"] = NOW
        paused["decisions"] = {"a-1": {"action": "escalate"}, "b-1": {"action": "escalate"}}
        for reason, data in (("queue_has_work", waiting), ("quota", dry(old="quota")), ("executor_paused", paused),
                             ("failure_untreated", dry(old="new_test_failed")), ("github_unreadable", blind),
                             ("main_ci_red", red), ("main_ci_running", running)):
            with self.subTest(reason=reason):
                self.assertEqual((reason, []), self.names(data, entry("x-1"))[:2])

    def test_a_failure_already_decided_does_not_stop_the_rest(self):
        data = dry(old="new_test_failed")
        data["decisions"] = {"old": {"action": "escalate"}}
        self.assertEqual((None, ["x-2"]), self.names(data, entry("old"), entry("x-1", ["old"]), entry("x-2"))[:2])

    def test_an_entry_waits_until_what_it_needs_is_merged(self):
        both = entry("a-1"), entry("b-1", ["a-1"])
        self.assertEqual(["a-1"], self.names(dry(), *both)[1])
        self.assertEqual(["b-1"], self.names(dry(a_1=None), *both)[1])
        data = dry(a_1=None)
        data["pulls"] = [pull("a-1", merged=False)]  # closed without merging
        found = self.names(data, *both)
        self.assertEqual(([], "waits_for: a-1"), (found[1], found[2]["skipped"][0]["reason"]))

    def test_two_changes_never_share_a_file(self):
        shared = entry("b-1", output_files=entry("a-1")["brief"]["output_files"])
        self.assertEqual(["a-1"], self.names(dry(), entry("a-1"), shared)[1])
        self.assertEqual([], self.names(dry(), entry("a-1"), touched=["orchestrator/a_1.py"])[1])

    def test_the_limits_hold(self):
        many = dry(**{f"t_{n}": None for n in range(refill.BATCH)})
        many["pulls"] = [pull(f"t-{n}", "open", False, n) for n in range(refill.BATCH)]
        self.assertEqual("merges_pending", self.names(many, entry("x-1"))[0])
        many["pulls"] = [pull(f"t-{n}") for n in range(refill.BATCH)]
        many["pulls"][0] = pull("t-0", "open", False)
        self.assertEqual(refill.BATCH - 1, self.names(many, entry("x-1"))[2]["room"])
        spent = dry(**{f"m_{n}": None for n in range(refill.MONTH - 1)})  # measurements spend the same minutes
        self.assertEqual(1, self.names(spent, entry("x-1"))[2]["room"])
        spent = dry(**{f"m_{n}": None for n in range(refill.MONTH)})
        self.assertEqual("monthly_limit", self.names(spent, entry("x-1"))[0])
        spent["now"] += refill.WINDOW
        self.assertEqual(None, self.names(spent, entry("x-1"))[0])

    def test_deciding_changes_nothing(self):
        data, entries = dry(old=None), [entry("a-1")]
        before = copy.deepcopy((data, entries))
        self.assertEqual(refill.decide(data, entries, set()), refill.decide(data, entries, set()))
        self.assertEqual(before, (data, entries))


class Backlog(unittest.TestCase):
    def refused(self, reason, *entries):
        with self.assertRaisesRegex(ValueError, reason):
            refill.check({"version": 1, "tasks": list(entries)})

    def test_what_an_entry_cannot_ask(self):
        good = entry("a-1")
        self.refused("backlog_task_id", good, good)
        for name in ("m-abc", "a-1-r1", "a-1-n1", "x" * 38, "A", None):
            self.refused("backlog_task_id", {**good, "brief": {**good["brief"], "task_id": name}})
        self.refused("backlog_after", entry("a-1", ["b-1"]), entry("b-1"))
        self.refused("backlog_mandate", {**good, "phase": "P7"})
        self.refused("backlog_mandate", {**good, "covers": " "})
        self.refused("backlog_entry", {**good, "limits": {}})
        self.refused("backlog_count", entry("a-1", baseline_tests=5))
        for path in ("orchestrator/refill.py", "AGENTS.md", ".github/workflows/tests.yml", "orchestrator/loop.py"):
            self.refused("backlog_sensitive_file", entry("a-1", output_files=[path]))

    def test_the_backlog_of_the_repository_is_valid(self):
        refill.check(json.loads((ROOT / refill.BACKLOG).read_text(encoding="utf-8")))


class Refill(unittest.TestCase):
    """The real preparation, queue rules and git, on a local copy of this repository with its queue empty."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.remote = Path(directory.name, ledger.REPOSITORY)
        self.clone = Path(directory.name, "clone")
        self.remote.parent.mkdir()
        head = run("git", "-C", str(ROOT), "rev-parse", "HEAD").strip()
        run("git", "clone", "-q", "--bare", str(ROOT), str(self.remote))
        run("git", "-C", str(self.remote), "update-ref", "refs/heads/main", head)
        run("git", "clone", "-q", "--branch", "main", str(self.remote), str(self.clone))
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        empty = self.git("commit-tree", "-m", "queue", self.git("hash-object", "-t", "tree", "-w", "/dev/null"))
        self.git("push", "-q", "--force", "origin", f"{empty}:refs/heads/dvs-queue")
        self.backlog(entry("demo-one-1"), entry("demo-two-1", ["demo-one-1"]))

    def git(self, *arguments):
        return run("git", "-C", str(self.clone), *arguments).strip()

    def backlog(self, *entries):
        path = self.clone / refill.BACKLOG
        path.write_text(json.dumps({"version": 1, "tasks": list(entries)}), encoding="utf-8")
        self.git("add", refill.BACKLOG)
        self.git("commit", "-qm", "backlog")
        self.git("push", "-q", "origin", "HEAD:main")

    def queue(self):
        return run("git", "-C", str(self.remote), "ls-tree", "-r", "--name-only", "dvs-queue").split()

    def gather(self):
        def read(path):
            if "/check-runs" in path:
                return json.dumps({"check_runs": [{"status": "completed", "conclusion": "success"}]})
            return "[]"
        return refill.gather(self.clone, read, NOW, records=[])

    def test_an_empty_queue_gets_the_next_task_and_the_executor_takes_it(self):
        self.assertEqual([], self.queue())
        self.assertIn("queue_empty", {a["id"] for a in board.build(self.gather()[0])["alerts"]})
        shown = refill.fill(*self.gather(), self.clone)
        self.assertEqual((None, ["demo-one-1"]), (shown["applied"], [t["task_id"] for t in shown["queue"]]), shown)
        self.assertEqual([], self.queue())  # without --apply nothing changes
        done = refill.fill(*self.gather(), self.clone, apply=True)
        self.assertIsNotNone(done["applied"], done)
        self.assertEqual(["tasks/demo-one-1.json"], self.queue())

        # What the executor does with that queue, with its own code.
        proposed = Path(self.clone.parent, "proposed")
        run("git", "clone", "-q", "--branch", "dvs-queue", str(self.remote), str(proposed))
        found = executor.from_queue(str(proposed / "tasks"), str(ROOT), str(self.clone), NOW, [], [])
        self.assertEqual("demo-one-1", found[0]["pilot_id"])
        self.assertEqual(self.git("rev-parse", "origin/main"), found[1].base_sha)

        # Again: there is work now, so nothing is added.
        again = refill.fill(*self.gather(), self.clone, apply=True)
        self.assertEqual(("queue_has_work", None), (again["reason"], again["applied"]))
        self.assertEqual(["tasks/demo-one-1.json"], self.queue())

    def test_two_passes_at_once_leave_one_refill(self):
        first, second = self.gather(), self.gather()
        refill.fill(*first, self.clone, apply=True)
        won = run("git", "-C", str(self.remote), "rev-parse", "dvs-queue")
        # The other session had read the queue before.
        self.git("update-ref", "refs/remotes/origin/dvs-queue", "refs/remotes/origin/dvs-queue~1")
        # In the same second both would write the very same commit, which is one refill too.
        with mock.patch.dict("os.environ", {"GIT_COMMITTER_DATE": "2027-01-01T00:00:00Z"}), \
                self.assertRaises(ValueError):
            refill.fill(*second, self.clone, apply=True)
        self.assertEqual(won, run("git", "-C", str(self.remote), "rev-parse", "dvs-queue"))

    def test_a_bad_entry_is_skipped_and_the_next_one_enters(self):
        self.backlog(entry("taken-1", output_files=["orchestrator/funnel.py", "tests/orchestrator/test_taken_1.py"]),
                     entry("vague-1", criteria=["It works properly"]), entry("good-1"))
        found = refill.fill(*self.gather(), self.clone, apply=True)
        self.assertEqual(["tasks/good-1.json"], self.queue(), found)
        self.assertEqual(["output_already_exists", "needs_rewriting"],
                         [s["reason"].split(":")[0] for s in found["skipped"]])

    def test_only_the_merged_backlog_counts(self):
        (self.clone / refill.BACKLOG).write_text(json.dumps({"version": 1, "tasks": [entry("mine-1")]}))
        self.assertEqual(["demo-one-1", "demo-two-1"], [e["brief"]["task_id"] for e in self.gather()[1]])

    def test_the_count_is_the_one_of_that_commit_and_sees_no_credentials(self):
        test = self.clone / "tests/orchestrator/test_env_probe.py"
        test.write_text("import os, unittest\nassert 'GH_TOKEN' not in os.environ\n\n\n"
                        "class T(unittest.TestCase):\n    def test_a(self):\n        pass\n")
        before = refill.count(self.clone, "HEAD")
        self.git("add", str(test))
        self.git("commit", "-qm", "one more test")
        with mock.patch.dict("os.environ", {"GH_TOKEN": "x"}):
            self.assertEqual(before + 1, refill.count(self.clone, "HEAD"))
        self.assertEqual(1, len(self.git("worktree", "list").splitlines()))


if __name__ == "__main__":
    unittest.main()
