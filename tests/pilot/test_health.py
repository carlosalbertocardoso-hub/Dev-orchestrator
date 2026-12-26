import contextlib
import datetime
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import board, health

spec = importlib.util.spec_from_file_location("board_cases", Path(__file__).with_name("test_board.py"))
cases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases)

NOW = cases.NOW
HOUR = datetime.timedelta(hours=1)
FINDING = {"id": "a", "text": "Falta algo", "harm": "income", "date": "2026-12-25", "by": ["owner"], "state": "open",
           "check_on": None, "proof": None, "closed": None}
REGISTER = {"schema": 1, "criticised": None, "findings": [FINDING], "reminders": []}
LESSON = {"task": "t", "sha": "a" * 40, "outcome": "passed", "turns": None, "cost_cents": None, "lesson": "Mide."}


def judged(pushed=NOW - HOUR, **changes):
    snapshot = cases.data(**changes)
    return health.judge(snapshot, board.build(snapshot), pushed)


def of(found, name):
    return [f["status"] for f in found if f["id"] == name]


def pull(created="2026-12-24T08:00:00Z", **changes):
    return {**cases.pull(**changes), "created_at": created}


class Judge(unittest.TestCase):
    healthy = {"tasks": {"t-2": cases.task()}, "results": {"t-1": cases.result()}, "pulls": [pull(merged="x", state="closed")]}

    def test_healthy(self):
        found = judged(**self.healthy)
        self.assertEqual({f["status"] for f in found}, {"ok"}, found)
        self.assertEqual(health.code(found), 0)
        self.assertTrue(health.text(found).startswith("DVS está en marcha."))

    def test_main(self):
        for conclusion, expected in (("failure", "fail"), ("cancelled", "unknown")):
            self.assertEqual(of(judged(**{**self.healthy, "main_checks": [cases.check(conclusion)]}), "main"), [expected])
        self.assertEqual(of(judged(**{**self.healthy, "main_checks": None}), "main"), ["unknown"])
        running = judged(**{**self.healthy, "main_checks": [cases.check(None, "in_progress")]})
        self.assertEqual((of(running, "main"), health.code(running)), (["warn"], 0))

    def test_a_silent_executor_fails(self):
        late = {"tasks": {"t-2": cases.task(queued="2026-12-23T07:30:00Z")}, "results": {}}
        self.assertEqual(of(judged(**late), "executor"), ["fail"])

    def test_an_empty_queue_is_only_a_warning(self):
        found = judged(**{**self.healthy, "tasks": {}})
        self.assertEqual((of(found, "queue"), of(found, "executor"), health.code(found)), (["warn"], ["ok"], 0))

    def test_a_failure_counts_until_somebody_takes_it(self):
        failed = {**self.healthy, "results": {"t-1": cases.result(status="external_case_failed")}}
        self.assertEqual(of(judged(**failed), "tasks"), ["warn"])
        self.assertEqual(of(judged(**failed, decisions={"t-1": {"next_task": "t-1-r1"}}), "tasks"), [])

    def test_an_expired_task_is_told(self):
        self.assertEqual(of(judged(**{**self.healthy, "tasks": {"t-2": cases.task(problem="expired")}}), "tasks"), ["warn"])

    def test_activity(self):
        for pushed, expected in ((NOW - 24 * HOUR, "ok"), (NOW - 25 * HOUR, "fail"), (None, "unknown")):
            self.assertEqual(of(judged(pushed, **self.healthy), "activity"), [expected])

    def test_old_pull_requests(self):
        for created, state, expected in (("2026-12-23T08:00:00Z", "open", "warn"), ("2026-12-23T10:00:00Z", "open", "ok"),
                                         ("2026-12-20T08:00:00Z", "closed", "ok")):
            found = judged(**{**self.healthy, "pulls": [pull(created, state=state, merged="x" if state == "closed" else None)],
                              "checks": {cases.HEAD: [cases.check()]}})
            self.assertEqual(of(found, "pulls"), [expected], created)

    def test_what_was_not_read_is_unknown(self):
        found = judged(**{**self.healthy, "pulls": None, "unknown": ["pull requests"]})
        self.assertEqual((of(found, "pulls"), of(found, "reading"), health.code(found)), ([], ["unknown"], 3))


class Private(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.folder = Path(place.name)
        self.save("ciclo", REGISTER)
        self.save("lecciones", [LESSON])

    def save(self, name, value):
        self.folder.joinpath(f"{name}.json").write_text(value if type(value) is str else json.dumps(value))

    def run_at(self, hours, started=True):
        return {f["id"]: f for f in health.private(self.folder, NOW + hours * HOUR, started)}

    def files(self):
        return sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob("*") if p.is_file())

    def test_reading_writes_nothing(self):
        before = self.files()
        found = self.run_at(0, started=False)
        self.assertEqual({k: f["status"] for k, f in found.items()}, {"cycle": "unknown", "ciclo": "ok", "lecciones": "ok"})
        self.assertIn("sin copiar", found["ciclo"]["text"])
        self.assertEqual(self.files(), before)

    def test_a_copy_only_when_it_changes(self):
        self.run_at(0)
        self.run_at(1)
        self.assertEqual(len(health.copies(self.folder, "ciclo")), 1)
        self.save("ciclo", {**REGISTER, "criticised": "2026-12-24"})
        self.run_at(2)
        first, second = health.copies(self.folder, "ciclo")
        self.assertEqual(json.loads(first.read_text()), REGISTER)
        self.assertEqual(second.read_bytes(), self.folder.joinpath("ciclo.json").read_bytes())
        self.assertEqual(len(health.copies(self.folder, "lecciones")), 1)

    def test_a_broken_record_fails_and_never_replaces_the_copy(self):
        self.run_at(0)
        for name in ("ciclo", "lecciones"):
            for bad in ("", "null", "[null]", "{", '{"schema": 1}', "3", "[" * 100000):
                self.save(name, bad)
                found = self.run_at(1)[name]
                self.assertEqual(found["status"], "fail", bad[:20])
                self.assertIn(health.copies(self.folder, name)[-1].name, found["text"])
            self.assertEqual(len(health.copies(self.folder, name)), 1)

    def test_a_lost_entry_stays_an_error_until_it_is_back(self):
        self.save("ciclo", {**REGISTER, "reminders": [{"date": "2026-12-25", "text": "Otra vez", "finding": "a"}]})
        self.run_at(0)
        for lost, name in ((REGISTER, "ciclo"), ([], "lecciones")):
            self.save(name, lost)
            self.assertEqual([self.run_at(h)[name]["status"] for h in (1, 2)], ["fail", "fail"])
            self.assertEqual(len(health.copies(self.folder, name)), 1)
        self.folder.joinpath("ciclo.json").write_bytes(health.copies(self.folder, "ciclo")[0].read_bytes())
        self.assertEqual(self.run_at(3)["ciclo"]["status"], "ok")

    def test_closing_a_finding_is_not_losing_it(self):
        self.run_at(0)
        self.save("ciclo", {**REGISTER, "findings": [{**FINDING, "state": "done", "proof": "PR 1", "closed": "2026-12-25"}]})
        self.assertEqual(self.run_at(1)["ciclo"]["status"], "ok")

    def test_a_missing_record(self):
        self.folder.joinpath("ciclo.json").unlink()
        self.assertEqual(self.run_at(0)["ciclo"]["status"], "unknown")
        self.folder.joinpath("lecciones.json").unlink()
        self.assertEqual(self.run_at(1)["lecciones"]["status"], "fail")

    def test_a_broken_copy_is_told(self):
        self.run_at(0)
        health.copies(self.folder, "ciclo")[0].write_text("{")
        self.assertEqual(self.run_at(1)["ciclo"]["status"], "fail")

    def test_the_gap_between_cycles(self):
        self.assertEqual(self.run_at(0)["cycle"]["status"], "ok")
        self.assertEqual(self.run_at(7, started=False)["cycle"]["status"], "ok")
        self.assertEqual(self.run_at(8, started=False)["cycle"]["status"], "fail")
        self.assertEqual(self.run_at(8)["cycle"]["status"], "fail")  # told once, by the cycle that comes back
        self.assertEqual(self.run_at(9)["cycle"]["status"], "ok")
        self.assertEqual(self.run_at(1, started=False)["cycle"]["status"], "warn")
        for bad in ("", "[]", '{"started": "2026-12-24T09:00:00"}'):
            self.folder.joinpath(health.PULSE).write_text(bad)
            self.assertEqual(self.run_at(9, started=False)["cycle"]["status"], "unknown")

    def test_an_interrupted_write_leaves_the_previous_file(self):
        path = self.folder / "ciclo.json"
        before = path.read_bytes()
        with mock.patch.object(health.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            health.write(path, b"x")
        self.assertEqual((path.read_bytes(), self.files()), (before, ["ciclo.json", "lecciones.json"]))


class CommandLine(unittest.TestCase):
    def run_main(self, *arguments, gather=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(board, "gather", **(gather or {"side_effect": ValueError("git_failed: fetch")})), \
                mock.patch.object(board, "gh", return_value=json.dumps({"pushed_at": "2026-12-24T08:00:00Z"})), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return health.main(list(arguments)), out.getvalue(), err.getvalue()

    def test_without_github_the_records_are_still_copied(self):
        with tempfile.TemporaryDirectory() as place:
            Path(place, "ciclo.json").write_text(json.dumps(REGISTER))
            Path(place, "lecciones.json").write_text(json.dumps([LESSON]))
            exit_code, out, _ = self.run_main("--private", place, "--cycle")
            self.assertEqual((exit_code, len(health.copies(Path(place), "ciclo"))), (3, 1))
            self.assertIn("NO SE SABE: No se ha podido leer la cola", out)

    def test_healthy_and_json(self):
        snapshot = {"return_value": cases.data(**Judge.healthy)}
        self.assertEqual(self.run_main(gather=snapshot)[0], 0)
        out = self.run_main("--json", gather=snapshot)[1]
        self.assertEqual({f["status"] for f in json.loads(out)}, {"ok"})

    def test_refused(self):
        self.assertEqual(self.run_main("--private", "/does/not/exist")[0], 2)
        with self.assertRaises(SystemExit):
            self.run_main("--cycle")


if __name__ == "__main__":
    unittest.main()
