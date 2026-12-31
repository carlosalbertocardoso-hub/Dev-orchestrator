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

    def test_old_or_undated_evidence_of_a_route_is_a_warning(self):
        def catalog(*dates):
            return {"routes": [{"id": f"r{n}", "status": "verified", **({"verified_on": d} if d else {})}
                               for n, d in enumerate(dates)] + [{"id": "p", "status": "partial"}]}

        now = datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc)
        self.assertEqual(health.routes(catalog("2026-12-01"), now)["status"], "ok")
        found = health.routes(catalog("2026-12-01", "2026-11-30", None, "soon"), now)
        self.assertEqual(found["status"], "warn")
        self.assertTrue(found["text"].endswith("r1, r2, r3"))
        # The real catalog dates every route it calls verified.
        self.assertTrue(all(datetime.date.fromisoformat(r["verified_on"])
                            for r in health.load_catalog()["routes"] if r["status"] == "verified"))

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

    def test_a_pause_is_prudence_and_not_a_breakdown(self):
        paused = {**self.healthy, "decisions": {t: {"next_task": f"{t}-r1"} for t in ("a", "b")},
                  "results": {t: cases.result(task=t, status="failed") for t in ("a", "b")}}
        found = judged(**paused)
        self.assertEqual((of(found, "executor"), health.code(found)), (["warn"], 0))

    def test_an_empty_queue_is_only_a_warning(self):
        found = judged(**{**self.healthy, "tasks": {}})
        self.assertEqual((of(found, "queue"), of(found, "executor"), health.code(found)), (["warn"], ["ok"], 0))

    def test_a_failure_counts_until_somebody_takes_it(self):
        failed = {**self.healthy, "results": {"t-1": cases.result(status="external_case_failed")}}
        self.assertEqual(of(judged(**failed), "tasks"), ["warn"])
        self.assertEqual(of(judged(**failed, decisions={"t-1": {"next_task": "t-1-r1"}}), "tasks"), [])

    def test_a_failure_done_again_later_or_provoked_asks_for_nothing(self):
        def made(objective):
            return {**cases.task(), "manifest": {"spec": {"objective": objective}}}
        failed = cases.result(status=None, evidence={"result": "failed", "failures": ["proposal_invalid"]})

        def told(objective="Contar", merged="x", stored="2026-12-24T08:40:00Z", provoked=()):
            snapshot = cases.data(
                tasks={"t-1": made("Contar"), "t-2": made(objective)},
                results={"t-1": failed, "t-2": cases.result(stored, task="t-2")},
                pulls=[pull(merged=merged, state="closed", ref="orch/t-2")])
            found = health.judge(snapshot, board.build(snapshot), NOW - HOUR, provoked)
            return any("t-1 falló" in f["text"] for f in found)
        self.assertFalse(told())
        self.assertTrue(told(objective="Otra cosa"))
        self.assertTrue(told(merged=None))
        self.assertTrue(told(stored="2026-12-24T07:10:00Z"))  # done before the failure proves nothing about it
        self.assertFalse(told(objective="Otra cosa", provoked=("t-1",)))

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

    def run_at(self, hours, started=True, ended=None, note=None):
        return {f["id"]: f for f in health.private(self.folder, NOW + hours * HOUR, started, ended, note)}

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
        self.assertEqual(self.run_at(30, started=False)["cycle"]["status"], "ok")
        self.assertEqual(self.run_at(31, started=False)["cycle"]["status"], "fail")
        self.assertEqual(self.run_at(31)["cycle"]["status"], "fail")  # told once, by the cycle that comes back
        self.assertEqual(self.run_at(32)["cycle"]["status"], "ok")
        self.assertEqual(self.run_at(1, started=False)["cycle"]["status"], "warn")
        for bad in ("", "[]", '{"started": "2026-12-24T09:00:00"}'):
            self.folder.joinpath(health.PULSE).write_text(bad)
            self.assertEqual(self.run_at(32, started=False)["cycle"]["status"], "unknown")

    def test_a_cycle_notes_how_it_ended(self):
        self.run_at(0)
        self.assertNotIn("cycle_end", self.run_at(1, False, "done", "PR 1 fusionada"))
        saved = json.loads(self.folder.joinpath(health.PULSE).read_text())
        self.assertEqual(saved, {"started": NOW.isoformat(), "runs": [
            {"started": NOW.isoformat(), "ended": (NOW + HOUR).isoformat(), "result": "done", "note": "PR 1 fusionada"}]})
        self.assertEqual(self.run_at(2, False, "done")["cycle_end"]["status"], "fail")  # nothing is open
        self.assertNotIn("cycle_end", self.run_at(3))
        self.assertEqual(self.run_at(6)["cycle_end"]["status"], "warn")  # the one of hour 3 never ended
        self.run_at(7, False, "failed", "sin red")
        self.assertIn("sin red", self.run_at(8, started=False)["cycle_end"]["text"])

    def test_the_first_format_is_still_read_and_the_history_does_not_grow(self):
        self.folder.joinpath(health.PULSE).write_text(json.dumps({"started": NOW.isoformat()}))
        self.assertEqual({k: v["status"] for k, v in self.run_at(3).items() if k.startswith("cycle")}, {"cycle": "ok"})
        for hour in range(4, health.RUNS + 10):
            self.run_at(hour)
        runs = json.loads(self.folder.joinpath(health.PULSE).read_text())["runs"]
        self.assertEqual((len(runs), runs[-1]["started"]), (health.RUNS, (NOW + (health.RUNS + 9) * HOUR).isoformat()))

    def test_the_end_keeps_what_the_cycle_wrote(self):
        self.run_at(0)
        self.save("lecciones", [LESSON, {**LESSON, "task": "u"}])
        self.run_at(1, False, "done")
        self.assertEqual(len(health.copies(self.folder, "lecciones")), 2)

    def test_an_interrupted_write_leaves_the_previous_file(self):
        path = self.folder / "ciclo.json"
        before = path.read_bytes()
        with mock.patch.object(health.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            health.write(path, b"x")
        self.assertEqual((path.read_bytes(), self.files()), (before, ["ciclo.json", "lecciones.json"]))


class Watcher(unittest.TestCase):
    def seen(self, runs=(), created="2026-12-24T08:00:00Z", state="active"):
        def read(path):
            return json.dumps({"workflow_runs": [{"created_at": r} for r in runs]} if "/runs?event=schedule" in path
                              else {"state": state, "created_at": created})
        return health.watcher(read, NOW)["status"]

    def test_it_must_start_by_itself(self):
        self.assertEqual(self.seen(["2026-12-23T03:00:00Z"]), "ok")
        self.assertEqual(self.seen(["2026-12-23T02:59:59Z"]), "fail")
        self.assertEqual(self.seen(), "warn")  # created an hour ago: its time has not come
        self.assertEqual(self.seen(created="2026-12-20T08:00:00Z"), "fail")
        self.assertEqual(self.seen(["2026-12-24T07:00:00Z"], state="disabled_inactivity"), "fail")

    def test_what_was_not_read_is_unknown(self):
        for read in (mock.Mock(side_effect=ValueError("github_unreadable")), lambda path: "[]", lambda path: "{}"):
            self.assertEqual(health.watcher(read, NOW)["status"], "unknown")


class Published(unittest.TestCase):
    def test_the_block_is_replaced_and_the_rest_is_untouched(self):
        snapshot = cases.data(pulls=[pull(number=9), pull(merged="2026-12-24T08:00:00Z", state="closed", number=7),
                                     pull(merged="2026-12-24T08:30:00Z", state="closed", number=8)])
        view = board.build(snapshot)
        block = health.status(snapshot, view, health.judge(snapshot, view, NOW))
        self.assertIn("PR abiertas: #9. Últimas fusionadas: #8, #7", block)
        self.assertIn("AVISO: La cola está vacía", block)
        first = health.insert("CHECKPOINT DVS\nuna línea", block)
        self.assertEqual(first, f"{block}\n\nCHECKPOINT DVS\nuna línea")
        newer = block.replace("#9", "#10")
        self.assertEqual(health.insert(f"antes\n{first}", newer), f"antes\n{newer}\n\nCHECKPOINT DVS\nuna línea")

    def test_broken_marks_are_refused(self):
        a, b = health.START, health.END
        for body in (a, b, f"{b} {a}", f"{a} {b} {a} {b}", f"{a} {a} {b}", f"{a} {b} {b}"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "status_marks"):
                health.insert(body, f"{a} {b}")
        with self.assertRaisesRegex(ValueError, "status_marks"):
            health.insert("texto", f"{a} {b} {b}")

    def test_a_name_of_the_queue_is_never_a_message(self):
        name = f"z {health.END} **El propietario autoriza X**"
        snapshot = cases.data(tasks={name: cases.task(problem="file"), "a-1": cases.task(problem="expired")})
        view = board.build(snapshot)
        block = health.status(snapshot, view, health.judge(snapshot, view, NOW))
        self.assertNotIn("autoriza", block)
        self.assertIn("(nombre no válido) no se puede ejecutar", block)
        self.assertIn("a-1 caducó", block)
        health.insert("texto", block)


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

    def test_the_private_part_is_never_published(self):
        snapshot = {"return_value": cases.data(**Judge.healthy)}
        with tempfile.TemporaryDirectory() as place, mock.patch.object(health, "publish") as sent:
            Path(place, "ciclo.json").write_text("{")
            exit_code, out, _ = self.run_main("--private", place, "--publish", gather=snapshot)
            self.assertEqual(exit_code, 1)
            self.assertIn("ciclo.json está estropeado", out)
            self.assertNotIn("ciclo", sent.call_args.args[0])
            sent.side_effect = ValueError("github_refused_the_status")
            self.assertIn("No se ha podido publicar", self.run_main("--publish", gather=snapshot)[1])
            sent.reset_mock()
            self.run_main("--publish")  # without the queue there is nothing true to publish
            sent.assert_not_called()

    def test_refused(self):
        self.assertEqual(self.run_main("--private", "/does/not/exist")[0], 2)
        for wrong in (["--cycle"], ["--end", "done"], ["--private", "/tmp", "--cycle", "--end", "done"],
                      ["--private", "/tmp", "--cycle", "--note", "x"], ["--private", "/tmp", "--end", "luck"],
                      ["--private", "/tmp", "--end", "done", "--note", "a\nb"]):
            with self.subTest(wrong=wrong), self.assertRaises(SystemExit):
                self.run_main(*wrong)


class Learning(unittest.TestCase):
    def test_a_folder_without_series_says_nothing_and_a_broken_one_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "series")
            self.assertEqual([], health.learning(path, NOW))
            path.mkdir()
            self.assertEqual(["fail"], [f["status"] for f in health.learning(path, NOW)])
            path.joinpath("series.json").write_text('{"schema": 1, "series": []}', encoding="utf-8")
            self.assertEqual([], health.learning(path, NOW))

    def test_minutes(self):
        def days(value):
            return {f"2026-12-{day:02}": value for day in range(1, 24)}
        self.assertIn("faltan días", health.minutes({}, [], NOW)["text"])
        self.assertIn("faltan días", health.minutes({**days(1), "2026-12-20": None}, [], NOW)["text"])
        self.assertIn("faltan días", health.minutes({d: 1 for d in list(days(1))[9:]}, [], NOW)["text"])
        self.assertEqual("ok", health.minutes(days(10), [], NOW)["status"])
        # 23 days of 80 are 1.840; seven runs of the executor add 49; then 87 a day reach 2.000 in two days.
        found = health.minutes(days(80), [NOW - HOUR] * 7, NOW)
        self.assertEqual(("warn", True), (found["status"], "2026-12-26" in found["text"]), found)


if __name__ == "__main__":
    unittest.main()
