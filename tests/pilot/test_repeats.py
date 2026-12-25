import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import board, failures, improve, loop, repeats
import dispatch  # its directory is on the path since orchestrator.board
from test_loop import NOW, failed, receipt

TASKS = Path(__file__).resolve().parents[2] / ".github/pilot/tasks"
BASE = json.loads((TASKS / "r-priority-1.json").read_text())


def snapshot(*runs):
    """A queue with (case, variant, number, cause of failure or None, expected); cause "wait" has no receipt."""
    data = failed()
    for case, variant, number, cause, expect in runs:
        name = f"m-{case}-{variant}-{number}"
        manifest = copy.deepcopy(BASE)
        manifest.update(measure={"case": case, "variant": variant, "number": number, "expect": expect},
                        limits={**BASE["limits"], "baseline_tests": 2, "min_new_tests": 1})
        data["tasks"][name] = {"digest": "d", "manifest": manifest, "queued_at": NOW, "problem": None,
                               "expires_at": "2027-01-06T00:00:00Z"}
        if cause != "wait":
            text = receipt(name, "proposal_invalid" if cause == "contradictory" else cause)
            if cause == "contradictory":
                text = text.replace('"using_overage"', '"proposal_refused": "contradiction_claimed", "using_overage"')
            data["results"][name] = {"text": text, "stored_at": NOW}
    return data


def series(variant, *causes, case="a", expect="solved"):
    return [(case, variant, n, cause, expect) for n, cause in enumerate(causes, 1)]


class Make(unittest.TestCase):
    def test_only_the_name_the_date_and_what_the_variant_says_change(self):
        made = repeats.make(BASE, "priority", "short", 3, NOW, {"context": "Other"}, True)
        self.assertEqual(3, len(made))
        for name, new in made.items():
            self.assertRegex(name, r"^m-[0-9a-f]{12}$")
            self.assertEqual((name, name, f"orch/{name}", "Other", True),
                             (new["task_id"], new["spec"]["task_id"], new["spec"]["branch"], new["spec"]["context"],
                              new["may_object"]))
            dispatch.check_options(new)
            for key in ("acceptance", "limits", "context_files", "output_files"):
                self.assertEqual(BASE[key], new[key])
        self.assertEqual("r-priority-1", BASE["task_id"])
        self.assertEqual([1, 2, 3], sorted(m["measure"]["number"] for m in made.values()))
        self.assertNotIn("may_object", next(iter(repeats.make(next(iter(made.values())), "x", "y", 1, NOW).values())))

    def test_the_agent_cannot_tell_which_variant_it_is(self):
        for variant in ("before", "after"):
            for new in repeats.make(BASE, "secretcase", variant, 2, NOW, expect="contradiction").values():
                _, compiled = dispatch.preflight(new, str(board.ROOT))
                for word in ("secretcase", '"before"', '"after"', "contradiction"):
                    self.assertNotIn(word, compiled.prompt)

    def test_a_variant_cannot_change_its_judge(self):
        for bad in ({"changes": {"risk": "high"}}, {"changes": {"base_sha": "b" * 40}}, {"changes": ["x"]}, {"times": 0},
                    {"times": repeats.MAX_TIMES + 1}, {"times": True}, {"expect": "luck"}, {"case": "A b"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                repeats.make(**{"manifest": BASE, "case": "a", "variant": "b", "times": 1, "now": NOW, **bad})


class Compare(unittest.TestCase):
    def test_runs_are_paired_and_feed_the_improvement_cycle(self):
        good, bad = [None] * 10, ["new_test_failed"] * 8 + [None] * 2
        found = repeats.compare(snapshot(*series("old", *bad), *series("new", *good)), "old", "new")
        self.assertEqual((10, [], 2, 10), (found["cases"], found["missing"], found["summary"]["before"]["right"],
                                           found["summary"]["after"]["right"]))
        self.assertEqual({"new_test_failed": 8}, found["summary"]["before"]["causes"])
        self.assertEqual(3, found["summary"]["after"]["median_turns"])
        plan = {"id": "x", "area": "instructions", "problem": "p", "change": "c", "files": ["docs/x.md"], "causes": [],
                "cases_sha256": found["cases_sha256"], "cases": 10, "min_gain": 3, "max_harm": 0,
                "registered_at": "2026-12-24"}
        self.assertEqual("adopt", improve.judge(plan, **found["comparison"])[0])

    def test_the_fingerprint_is_known_before_the_runs_and_covers_the_exam(self):
        waiting = repeats.compare(snapshot(*series("old", "wait"), *series("new", None)), "old", "new")
        self.assertEqual((None, ["m-a-old-1"]), (waiting["comparison"], waiting["missing"]))
        done = snapshot(*series("old", None), *series("new", None))
        self.assertEqual(waiting["cases_sha256"], repeats.compare(done, "old", "new")["cases_sha256"])
        for manifest in (done["tasks"][n]["manifest"] for n in ("m-a-old-1", "m-a-new-1")):
            manifest["acceptance"] = {**manifest["acceptance"], "cli": []}
        self.assertNotEqual(waiting["cases_sha256"], repeats.compare(done, "old", "new")["cases_sha256"])

    def test_a_contradiction_is_right_only_when_there_is_one(self):
        for expect, cause, right, harm in (("contradiction", "contradictory", 1, 0), ("contradiction", None, 0, 0),
                                           ("contradiction", "new_test_failed", 0, 0), ("solved", "contradictory", 0, 1),
                                           ("solved", None, 1, 0)):
            with self.subTest(expect=expect, cause=cause):
                data = snapshot(*series("old", "new_test_failed", expect=expect), *series("new", cause, expect=expect))
                after = repeats.compare(data, "old", "new")["comparison"]["after"]
                self.assertEqual((right, harm), (len(after["right"]), len(after["harm"])))

    def test_what_cannot_be_compared_is_refused(self):
        other = snapshot(*series("old", None), *series("new", None))
        other["tasks"]["m-a-new-1"]["manifest"]["limits"]["min_new_tests"] = 9
        mixed = snapshot(*series("old", None, None), *series("new", None, None))
        text = mixed["results"]["m-a-new-2"]["text"]
        mixed["results"]["m-a-new-2"]["text"] = text.replace('"executor"', f'"control_sha": "{"c" * 40}", "executor"')
        twice = snapshot(*series("old", None), *series("new", None))
        twice["tasks"]["m-again"] = twice["tasks"]["m-a-old-1"]
        for data, pair, reason in (
                (snapshot(*series("old", None), *series("new", None, None)), ("old", "new"), "other_cases"),
                (snapshot(), ("old", "new"), "other_cases"), (other, ("old", "new"), "another_exam"),
                (snapshot(*series("old", None)), ("old", "old"), "same_variant"),
                (mixed, ("old", "new"), "changed_in_the_middle"), (twice, ("old", "new"), "repeated_run")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                repeats.compare(data, *pair)

    def test_each_exercise_of_a_run_is_a_case_and_what_got_worse_is_shown(self):
        data = snapshot(*series("old", None), *series("new", None))
        exercises = [{"id": name, "path": f"{name}.py", "faults": [], "failing": []} for name in ("x", "y", "z")]
        for variant, right in (("old", ("x", "y")), ("new", ("y", "z"))):
            name = f"m-a-{variant}-1"
            data["tasks"][name]["manifest"]["drill"] = exercises
            results = [{"id": e["id"], "ok": e["id"] in right, "refused": None} for e in exercises]
            text = data["results"][name]["text"].replace('"status": "passed"', f'"status": "drill", "drill": {json.dumps(results)}')
            data["results"][name]["text"] = text
        self.assertEqual({"MEDIDA"}, {r["state"] for r in board.build(data)["tasks"]})
        found = repeats.compare(data, "old", "new")
        self.assertEqual((3, ["a/x#1"], ["a/z#1"]), (found["cases"], found["now_wrong"], found["now_right"]))
        self.assertEqual({"still_failing": 1}, found["summary"]["after"]["causes"])
        del data["results"]["m-a-new-1"]
        self.assertEqual(["m-a-new-1"], repeats.compare(data, "old", "new")["missing"])

    def test_a_broken_executor_is_not_an_answer(self):
        for cause in ("quota", "infrastructure", "no_verdict", "miscounted"):
            data = snapshot(*series("old", None), *series("new", cause))
            self.assertEqual(["m-a-new-1"], repeats.compare(data, "old", "new")["missing"], cause)


class ApartFromRealWork(unittest.TestCase):
    def test_the_board_neither_asks_for_a_pr_nor_counts_a_failure(self):
        data = snapshot(*series("a", None, "new_test_failed", "contradictory"))
        built = board.build(data)
        self.assertEqual([("MEDIDA", None, None, [])] * 3,
                         [(r["state"], r["next_action"], r["owner"], r["flags"]) for r in built["tasks"]])
        self.assertNotIn("executor_paused", [a["id"] for a in built["alerts"]])
        self.assertEqual([], loop.decide(data))

    def test_a_problem_of_the_machine_still_stops_everything(self):
        data = snapshot(*series("a", "quota", "miscounted"))
        self.assertIn("quota:m-a-a-1", [a["id"] for a in board.build(data)["alerts"]])
        self.assertEqual({"escalate"}, {d["action"] for d in loop.decide(data)})  # and is never repeated by itself

    def test_measurements_wait_for_real_tasks(self):
        data = snapshot(*series("a", "wait"))
        data["tasks"]["t-1"] = {**data["tasks"]["m-a-a-1"], "manifest": None}
        self.assertEqual([("t-1", 1), ("m-a-a-1", 2)],
                         [(r["task_id"], r["position"]) for r in board.build(data)["tasks"]])

    def test_the_improvement_loop_measures_only_real_work(self):
        data = {**snapshot(*series("a", None, "new_test_failed"))}
        self.assertEqual([], improve.runs_of(data, {"provoked": {}}))

    def test_every_cause_that_judges_the_answer_exists(self):
        self.assertLessEqual(failures.ANSWERED, set(failures.CAUSES))
        self.assertNotIn("miscounted", failures.ANSWERED)


class Command(unittest.TestCase):
    def run_main(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return repeats.main([str(a) for a in arguments]), out.getvalue(), err.getvalue()

    def test_make_writes_files_the_executor_can_load(self):
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory, "spec.json")
            spec.write_text('{"max_turns": 9}')
            arguments = ("make", TASKS / "r-priority-1.json", "--case", "a", "--variant", "b", "--times", 2,
                         "--spec", spec, "--out", Path(directory, "new"))
            code, out, _ = self.run_main(*arguments)
            self.assertEqual((0, 2), (code, len(json.loads(out))))
            for name in json.loads(out):
                raw = Path(directory, "new", f"{name}.json").read_bytes()
                found = dispatch.load_manifest(str(Path(directory, "new")), name, dispatch.sha256(raw))
                self.assertEqual(9, found["spec"]["max_turns"])
            self.assertEqual(2, self.run_main(*arguments)[0])  # never written over

    def test_compare_says_when_runs_are_missing(self):
        for cause, code in ((None, 0), ("wait", 3)):
            data = snapshot(*series("old", None), *series("new", cause))
            with mock.patch.object(board, "gather", return_value=data):
                self.assertEqual(code, self.run_main("compare", "old", "new")[0])
        with mock.patch.object(board, "gather", return_value=snapshot()):
            self.assertEqual((2, "", "repeats refused: variants_with_other_cases\n"), self.run_main("compare", "a", "b"))


if __name__ == "__main__":
    unittest.main()
