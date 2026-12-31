import contextlib
import copy
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import actions_minutes, board, failures, hidden_cases, improve
from test_board import comment, data, pull, result, task  # noqa: F401  (the snapshots of the board)

SHA = "c" * 64
PLAN = {"id": "try-1", "area": "search", "problem": "Falla algo", "change": "Cambiar algo",
        "files": ["orchestrator/knowledge.py"], "causes": ["external_case_failed"], "cases_sha256": SHA, "cases": 20,
        "min_gain": 3, "max_harm": 1, "registered_at": "2026-12-24"}
WHEN = "2026-12-24T12:00:00+00:00"


def side(right=0, harm=0, start=0, **changes):
    return {"cases_sha256": SHA, "cases": 20, "right": [f"c{n}" for n in range(start, start + right)],
            "harm": [f"h{n}" for n in range(harm)], **changes}


def comparison(right=8, harm=0, **changes):
    return {"before": side(1), "after": side(right, harm, **changes)}


def empty():
    return {"schema": 1, "provoked": {}, "treated": {}, "changes": []}


def opened(**changes):
    return improve.add(empty(), {**PLAN, **changes})


def run(name="t-1", state="verified", cause=None, at="2026-12-24T07:00:00Z", **changes):
    return {"task_id": name, "first": name, "retry": False, "state": state, "cause": cause, "at": board.moment(at),
            "model": "m", "provoked": False, "turns": 3, "output_tokens": 10, "overage": False, "intact": None,
            "hours_to_merge": None, **changes}


SEARCH = {"questions": 30, "right": 16, "false_answers": 1}


class Rule(unittest.TestCase):
    def test_verdicts(self):
        for before, after, verdict, reasons in (
                (side(1), side(8), "adopt", []),
                (side(1), side(3), "reject", ["gain_too_small"]),
                (side(1), side(8, 2), "reject", ["too_much_harm", "more_harm_than_now"]),
                (side(1), side(8, 1), "reject", ["more_harm_than_now"]),
                (side(1, 1), side(8, 1), "adopt", []),
                (side(0), side(4), "inconclusive", ["may_be_luck"]),  # 4 of 4 happens by luck 1 time in 16
                (side(0), side(5), "adopt", []),
                # The same net gain, but it also breaks what worked: 9 against 5.
                (side(5), side(9, start=5), "inconclusive", ["may_be_luck"])):
            with self.subTest(after=after):
                self.assertEqual((verdict, reasons), improve.judge(PLAN, before, after))

    def test_results_of_other_cases_or_with_another_shape_are_refused(self):
        for bad in (side(8, cases_sha256="d" * 64), side(8, cases=21), {**side(8), "right": 8},
                    {**side(8), "right": ["a", "a"]}, {**side(8), "right": [1]}, {**side(8), "more": 1}, {**side(8), "harm": None}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                improve.judge(PLAN, side(1), bad)

    def test_a_plan_leaves_nothing_open(self):
        for change in ({"cases": 9}, {"min_gain": 0}, {"min_gain": True}, {"max_harm": -1}, {"area": "other"},
                       {"files": []}, {"causes": ["other"]}, {"registered_at": "ayer"}, {"problem": " "},
                       {"change": "escribe a ana@example.com"}, {"cases_sha256": "x"}, {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                improve.check_plan({**PLAN, **change})

    def test_a_change_cannot_touch_its_judge(self):
        for name in ("orchestrator/improve.py", "orchestrator/improvements.json", "tests/pilot/test_improve.py",
                     "orchestrator/hidden_cases_battery.json", "orchestrator/knowledge_battery_2.json",
                     "orchestrator/failures.py", "orchestrator/pr_quality.py", "./tests/x.py"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "plan_touches_its_judge"):
                improve.check_plan({**PLAN, "files": ["orchestrator/knowledge.py", name]})


class Record(unittest.TestCase):
    def test_adopt_and_go_back(self):
        register = improve.record(opened(), "try-1", comparison())
        self.assertEqual("planned", register["changes"][0]["status"])
        improve.adopt(register, "try-1", WHEN)
        self.assertEqual("adopted", register["changes"][0]["status"])
        with self.assertRaises(ValueError):
            improve.rollback(register, "try-1", " ")
        improve.rollback(register, "try-1", "Más fallos que antes")
        self.assertEqual("rolled_back", register["changes"][0]["status"])
        with self.assertRaisesRegex(ValueError, "not_in_use"):
            improve.rollback(register, "try-1", "otra vez")

    def test_what_does_not_pass_is_never_adopted(self):
        for right, status in ((2, "rejected"), (4, "inconclusive")):
            result = {"before": side(0), "after": side(right)}
            register = improve.record(opened(), "try-1", result)
            self.assertEqual(status, register["changes"][0]["status"])
            with self.assertRaisesRegex(ValueError, "did_not_pass"):
                improve.adopt(register, "try-1", WHEN)
        with self.assertRaisesRegex(ValueError, "did_not_pass"):
            improve.adopt(opened(), "try-1", WHEN)

    def test_it_is_measured_once(self):
        register = improve.record(opened(), "try-1", comparison(2))
        with self.assertRaisesRegex(ValueError, "already_measured"):
            improve.record(register, "try-1", comparison(9))

    def test_a_protected_part_needs_the_owner(self):
        register = improve.record(opened(files=["orchestrator/critic.py"]), "try-1", comparison())
        with self.assertRaisesRegex(ValueError, "needs_the_owner"):
            improve.adopt(register, "try-1", WHEN)
        self.assertEqual("adopted", improve.adopt(register, "try-1", WHEN, "Sí de Carlos")["changes"][0]["status"])

    def test_one_change_at_a_time(self):
        with self.assertRaisesRegex(ValueError, "another_change_is_open"):
            improve.add(opened(), {**PLAN, "id": "try-2"})
        done = improve.record(opened(), "try-1", comparison(2))
        self.assertEqual(2, len(improve.add(done, {**PLAN, "id": "try-2"})["changes"]))
        with self.assertRaisesRegex(ValueError, "repeated_change"):
            improve.add(done, PLAN)

    def test_an_edited_record_is_refused(self):
        good = improve.adopt(improve.record(opened(), "try-1", comparison()), "try-1", WHEN)

        def edit(**changes):
            register = copy.deepcopy(good)
            register["changes"][0].update(changes)
            return register
        softer = {**PLAN, "min_gain": 1}
        for bad, code in ((edit(plan=softer), "plan_changed"), (edit(result=comparison(2)), "status_against"),
                          (edit(result=None), "without_passing"), (edit(status="planned"), "adopted_at"),
                          (edit(status="rolled_back"), "without_reason"), (edit(status="other"), "change_status"),
                          (edit(adopted_at="ayer"), "adopted_at"),
                          ({**good, "changes": good["changes"] * 2}, "repeated_change")):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                improve.check(bad)

    def test_the_committed_record_matches_its_cases(self):
        register = improve.check(json.loads(improve.REGISTER.read_text(encoding="utf-8")))
        change = improve.find(register, "hidden-cases-1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            hidden_cases.main(["--battery", "test"])
        self.assertEqual(json.loads(out.getvalue()), change["result"])


class Measure(unittest.TestCase):
    def test_every_cause_has_someone_to_improve(self):
        self.assertEqual(sorted(failures.CAUSES), sorted(c for blamed in improve.BLAME.values() for c in blamed))
        self.assertLessEqual(set(improve.BLAME), set(improve.AREAS))

    def test_rows_from_the_queue(self):
        merged = {**pull("closed", "2026-12-24T08:40:00Z"), "merge_commit_sha": "f" * 40}
        snapshot = data(tasks={n: task() for n in ("t-1", "t-2", "t-2-r1", "t-3")},
                        results={"t-1": result(), "t-2": result("2026-12-24T07:41:00Z", task="t-2", status="failed"),
                                 "t-2-r1": result("2026-12-24T07:42:00Z", task="t-2-r1"),
                                 "t-3": {"text": "garbage", "stored_at": board.moment("2026-12-24T07:43:00Z")}},
                        pulls=[merged])
        with mock.patch.object(improve, "delivered", return_value=True):
            rows = {r["task_id"]: r for r in improve.runs_of(snapshot, {**empty(), "provoked": {"t-2": "a propósito"}})}
        self.assertEqual((True, 1.0, "verified"), tuple(rows["t-1"][k] for k in ("intact", "hours_to_merge", "state")))
        self.assertEqual(("t-2", True, True), tuple(rows["t-2-r1"][k] for k in ("first", "retry", "provoked")))
        self.assertEqual(("failed", "unknown"), (rows["t-2"]["state"], rows["t-2"]["cause"]))
        self.assertEqual(("unreadable", None), (rows["t-3"]["state"], rows["t-3"]["intact"]))

    def test_github_unreadable_is_unknown_and_the_run_still_counts(self):
        rows = improve.runs_of(data(tasks={"t-1": task()}, results={"t-1": result()}, pulls=None), empty())
        self.assertEqual(("verified", None), (rows[0]["state"], rows[0]["intact"]))

    def test_delivered_compares_the_merged_bytes(self):
        text = "receipt"
        with mock.patch.object(failures, "reports", return_value=({}, {"files": [{"path": "a", "blob": "x"}]})):
            for blob, expected in ((b"x\n", True), (b"y\n", False)):
                with mock.patch.object(board, "git", return_value=blob):
                    self.assertIs(expected, improve.delivered(".", {"merge_commit_sha": "f"}, text))
            with mock.patch.object(board, "git", side_effect=ValueError):
                self.assertIsNone(improve.delivered(".", {"merge_commit_sha": "f"}, text))
        with mock.patch.object(failures, "reports", return_value=({}, {"files": []})):
            self.assertIs(False, improve.delivered(".", {"merge_commit_sha": "f"}, text))

    def test_counts(self):
        runs = [run("a", intact=True, hours_to_merge=1.0), run("b", "failed", "new_test_failed"),
                run("b-r1", first="b", retry=True), run("s", "failed", "external_case_failed", provoked=True),
                run("u", "unreadable")]
        found = improve.measure(runs, SEARCH)
        self.assertEqual((3, 1, 1, ["s"]), tuple(found[k] for k in ("tasks", "right_first_time", "unreadable", "provoked")))
        self.assertEqual({"new_test_failed": 1}, found["causes"])  # the provoked one is not a result of the system
        self.assertEqual(1, found["areas"]["instructions"]["failures"])
        self.assertEqual(0, found["areas"]["preparation"]["failures"])
        self.assertEqual({"failed_tasks": 2, "corrected": 1, "provoked": 1}, found["areas"]["correction"])
        self.assertEqual((1, 1), tuple(found["areas"]["review"][k] for k in ("merged", "merged_untouched")))
        self.assertIsNone(found["areas"]["tests"])

    def test_what_claude_refused_for_quota_is_neither_right_nor_wrong(self):
        found = improve.measure([run("a"), run("b", "failed", "quota")], SEARCH)
        self.assertEqual((1, 1, 1, {}), tuple(found[k] for k in ("tasks", "right_first_time", "refused", "causes")))
        self.assertEqual(0, found["areas"]["correction"]["failed_tasks"])

    def test_a_fix_is_followed_until_real_tasks_show_it(self):
        register = {**empty(), "treated": {"proposal_invalid": {"at": "2026-12-24T08:00:00Z", "what": "Aviso nuevo"}}}
        improve.check(register)
        before = [run(f"b{n}", "failed", "proposal_invalid") for n in range(4)]

        def step(after):
            runs = [{**r, "at": improve.parse_moment(r["at"], "at") if type(r["at"]) is str else r["at"]}
                    for r in before + after]
            fixes = improve.treated(register, runs)
            return (fixes["proposal_invalid"]["state"],
                    improve.next_step(improve.measure(runs, SEARCH), register, [], fixes)["action"])
        late = {"at": "2026-12-24T09:00:00Z"}
        self.assertEqual(("wait", "collect"), step([]))
        self.assertEqual(("wait", "collect"), step([run("q", "failed", "quota", **late) for _ in range(12)]))
        self.assertEqual(("holds", "collect"), step([run(f"a{n}", **late) for n in range(improve.MIN_AFTER)]))
        self.assertEqual(("worse", "plan"), step([run(f"a{n}", "failed", "proposal_invalid", **late) for n in range(2)]))
        for broken in ({"other": {"at": "2026-12-24T08:00:00Z", "what": "x"}}, {"quota": {"at": "ayer", "what": "x"}},
                       {"quota": {}}):
            with self.subTest(broken), self.assertRaises(ValueError):
                improve.check({**empty(), "treated": broken})

    def test_nothing_measured_is_not_zero(self):
        found = improve.measure([], SEARCH)["areas"]
        self.assertIsNone(found["review"]["median_hours_to_merge"])
        self.assertIsNone(found["model"]["median_turns"])

    def test_machine_learning_waits_for_real_failures(self):
        failed = [run(f"t{n}", "failed", "new_test_failed") for n in range(improve.ML_MIN_FAILURES)]
        self.assertTrue(improve.measure(failed, SEARCH)["enough_for_ml"])
        self.assertFalse(improve.measure(failed[1:], SEARCH)["enough_for_ml"])
        self.assertFalse(improve.measure([{**r, "provoked": True} for r in failed], SEARCH)["enough_for_ml"])


class Watch(unittest.TestCase):
    def after(self, good, bad, before=10, bad_before=0, **changes):
        cause = {"state": "failed", "cause": "external_case_failed", **changes}
        runs = [run(f"b{n}") for n in range(before - bad_before)] + [run(f"c{n}", **cause) for n in range(bad_before)]
        late = {"at": "2026-12-25T07:00:00Z"}
        runs += [run(f"d{n}", **late) for n in range(good)] + [run(f"e{n}", **late, **cause) for n in range(bad)]
        change = improve.adopt(improve.record(opened(), "try-1", comparison()), "try-1", WHEN)["changes"][0]
        return improve.watch(change, runs)["state"]

    def test_states(self):
        self.assertEqual("wait", self.after(9, 0))
        self.assertEqual("wait", self.after(5, 1))
        self.assertEqual("holds", self.after(10, 0))
        self.assertEqual("worse", self.after(3, 2))
        self.assertEqual("holds", self.after(10, 2, bad_before=5))
        self.assertEqual("wait", self.after(10, 2, before=0))
        self.assertEqual("holds", self.after(10, 2, cause="new_test_failed"))  # not what this change was for
        self.assertEqual("wait", self.after(3, 2, provoked=True))


class Next(unittest.TestCase):
    def step(self, register, runs=(), watched=()):
        return improve.next_step(improve.measure(list(runs), SEARCH), register, watched)["action"]

    def test_order(self):
        twice = [run("a", "failed", "new_test_failed"), run("b", "failed", "new_test_failed")]
        worse = {"id": "try-1", "state": "worse", "before": [0, 10], "after": [2, 5]}
        passed = improve.record(opened(), "try-1", comparison())
        self.assertEqual("rollback", self.step(opened(), twice, [worse]))
        self.assertEqual("measure", self.step(opened(), twice))
        self.assertEqual("adopt", self.step(passed, twice))
        self.assertEqual("ask_owner", self.step(
            improve.record(opened(files=["orchestrator/critic.py"]), "try-1", comparison())))
        self.assertEqual("plan", self.step(empty(), twice))
        self.assertEqual("collect", self.step(empty(), twice[:1]))
        self.assertEqual("collect", self.step(empty(), [{**r, "provoked": True} for r in twice]))


class Command(unittest.TestCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return improve.main([str(a) for a in args]), out.getvalue(), err.getvalue()

    def test_the_whole_cycle_in_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            register, plan, result_file = (Path(folder, n) for n in ("r.json", "p.json", "c.json"))
            register.write_text(json.dumps(empty()))
            plan.write_text(json.dumps(PLAN))
            result_file.write_text(json.dumps(comparison()))
            base = ("--register", register)
            before = register.read_text()
            self.assertEqual(2, self.run_main(*base, "adopt", "try-1")[0])
            self.assertEqual(before, register.read_text())
            for command in (("register", plan), ("result", "try-1", result_file), ("adopt", "try-1"),
                            ("rollback", "try-1", "--reason", "Prueba de vuelta atrás")):
                self.assertEqual(0, self.run_main(*base, *command)[0], command)
            self.assertEqual("rolled_back", json.loads(register.read_text())["changes"][0]["status"])

    def test_the_report(self):
        snapshot = data(tasks={"t-1": task()}, results={"t-1": result()})
        with mock.patch.object(board, "gather", return_value=snapshot):
            code, out, _ = self.run_main()
            self.assertEqual(0, code)
            self.assertIn("Encargos de la cola que salieron bien a la primera: 1 de 1", out)
            self.assertIn("Siguiente paso: ", out)
            self.assertIn("Espera de la cola, últimos 7 días: mediana ", out)
            self.assertEqual(1, json.loads(self.run_main("--json")[1])["tasks"])
        with mock.patch.object(board, "gather", side_effect=ValueError("git_failed: fetch")):
            self.assertEqual((2, ""), self.run_main()[:2])


class Waits(unittest.TestCase):
    def test_only_what_could_run_in_the_last_days(self):
        def queued(at, problem=None):
            return {"queued_at": board.moment(at), "problem": problem}

        def stored(at):
            return {"stored_at": board.moment(at)}
        snapshot = {"now": board.moment("2026-12-26T12:00:00Z"), "tasks": {
            "old": queued("2026-12-01T00:00:00Z"), "one": queued("2026-12-26T08:00:00Z"),
            "two": queued("2026-12-26T09:00:00Z"), "next": queued("2026-12-26T11:00:00Z"),
            "expired": queued("2026-12-24T11:00:00Z", "expired"), "rewritten": queued("2026-12-26T10:00:00Z")},
            "results": {"old": stored("2026-12-20T00:00:00Z"), "one": stored("2026-12-26T08:30:00Z"),
                        "two": stored("2026-12-26T12:00:00Z"), "rewritten": stored("2026-12-25T10:00:00Z")}}
        self.assertEqual({"days": 7, "finished": 2, "pending": 1, "median_minutes": 105.0, "longest_minutes": 180.0},
                         improve.waits(snapshot))
        self.assertIsNone(improve.waits({**snapshot, "tasks": {}})["median_minutes"])


class Pieces(unittest.TestCase):
    def test_what_nothing_starts_and_what_is_repeated(self):
        body = "def same(a):\n    b = a\n    c = b\n    return c\n"
        files = {"orchestrator/__init__.py": "", "orchestrator/used.py": body,
                 "orchestrator/inside.py": "def f():\n    from . import used\n",
                 "orchestrator/alone.py": "from . import inside\n" + body,
                 "orchestrator/named.py": "", "orchestrator/pilot.py": "",
                 "docs/ciclo.md": "`python3 -m orchestrator.inside X` y `named`", "docs/other.md": "orchestrator.alone",
                 "orchestrator/far.py": "", "kaggle/go.py": "from orchestrator import far\n",
                 ".github/workflows/k.yml": "run: python kaggle/go.py x; python kaggle/gone.py",
                 ".github/pilot/run.py": "from orchestrator import pilot\n"}
        with tempfile.TemporaryDirectory() as folder:
            for name, content in files.items():
                path = Path(folder, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            self.assertEqual({"modules": 6, "not_started": ["alone"], "repeated_functions": 1}, improve.pieces(folder))

    def test_the_cycle_starts_what_it_names(self):
        waiting = improve.pieces()["not_started"]
        for name in ("actions_minutes", "business_path", "duplicates", "ledger_experience", "sample_size",
                     "business_report", "quality", "queue_times", "ml_forecast"):
            self.assertNotIn(name, waiting)

    def test_jobs_are_asked_to_github(self):
        def made(labels, end, conclusion="success"):
            return {"name": "unit", "labels": labels, "conclusion": conclusion,
                    "started_at": "2026-12-25T10:00:00Z", "completed_at": end}
        replies = {"runs?created": {"workflow_runs": [{"id": 7}]}, "runs/7/jobs": {"jobs": [
            made(["ubuntu-latest"], "2026-12-25T10:01:01Z"), made(["ubuntu-slim"], None, None),
            made([], "2026-12-25T10:00:00Z", "skipped")]}}

        def read(path):
            return next(reply for key, reply in replies.items() if key in path)
        jobs = actions_minutes.since("2026-12-25", read)
        self.assertEqual(jobs, [{"name": "unit", "runner": "ubuntu-24.04", "seconds": 61},
                                {"name": "unit", "runner": "ubuntu-slim", "seconds": None}])
        self.assertEqual(actions_minutes.count(jobs)["minutes"], 2.0)
        with self.assertRaises(ValueError):
            actions_minutes.since("ayer", read)


class Daily(unittest.TestCase):
    def test_a_quiet_day_is_zero_an_unknown_job_is_null_and_today_is_left_out(self):
        def read(path):
            if "/jobs" in path:
                number = path.split("/runs/")[1].split("/")[0]
                return {"jobs": [{"name": "unit", "conclusion": "success", "labels": ["ubuntu-latest"],
                                  "started_at": "2026-12-25T08:00:00Z",
                                  "completed_at": None if number == "2" else "2026-12-25T08:01:30Z"}]}
            return {"workflow_runs": [{"id": n, "created_at": f"2026-12-{day}T08:00:00Z"}
                                      for n, day in ((1, 25), (2, 27), (3, 28))]}
        self.assertEqual({"2026-12-25": 2.0, "2026-12-26": 0.0, "2026-12-27": None},
                         actions_minutes.daily("2026-12-25", datetime.date(2026, 12, 28), read))


if __name__ == "__main__":
    unittest.main()
