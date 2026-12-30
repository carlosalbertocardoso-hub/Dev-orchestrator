import contextlib
import copy
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import capabilities, novelties, radar

TODAY = datetime.date(2026, 12, 30)
FINDING = {"id": "new-thing", "function": "talk", "text": "Sale algo.", "url": "https://example.org/a",
           "kind": "vendor", "released": "2026-12-18", "found_at": "2026-12-20", "by": "dvs", "outcome": None}
KNOWN = {"ready": {"status": "verified"}, "stuck": {"status": "pending"}}


def register(**changes):
    base = {"schema": 1,
            "sources": [{"id": "news", "what": "Novedades", "url": "https://example.org/news", "every_days": 7,
                         "read_at": "2026-12-28"}],
            "functions": [{"id": "talk", "text": "Hablar.", "covered": "yes", "have": "Texto.", "outside": "Voz.",
                           "reviewed_at": "2026-12-28"}],
            "findings": [], "waiting": [{"id": "stuck", "who": "dvs", "step": "Probarlo.", "by": "2027-01-10"}]}
    base.update(copy.deepcopy(changes))
    return base


def ids(data, today=TODAY, known=KNOWN):
    return [g["id"] for g in novelties.gaps(novelties.check(data), today, known)]


class NoveltiesTest(unittest.TestCase):
    def test_nothing_due_is_silent(self):
        self.assertEqual([], ids(register()))

    def test_a_source_is_due_on_its_day_and_when_it_was_never_read(self):
        data = register()
        self.assertEqual([], ids(data, datetime.date(2027, 1, 3)))
        self.assertEqual(["watch:sources"], ids(data, datetime.date(2027, 1, 4)))
        data["sources"][0]["read_at"] = None
        self.assertEqual(["watch:sources"], ids(data))
        self.assertEqual([], ids(novelties.read(data, ["news"], TODAY)))
        with self.assertRaisesRegex(ValueError, "no_such_source"):
            novelties.read(data, ["other"], TODAY)

    def test_an_old_finding_has_to_be_decided(self):
        data = register(findings=[FINDING])
        self.assertNotIn("Lleva", novelties.gaps(data, datetime.date(2027, 1, 2), KNOWN)[0]["text"])
        self.assertIn("Lleva 14 días", novelties.gaps(data, datetime.date(2027, 1, 3), KNOWN)[0]["text"])

    def test_what_is_proposed_comes_back_and_what_is_discarded_does_not(self):
        data = novelties.close(register(findings=[FINDING]), "new-thing", "proposed", "Preguntado.", TODAY, "2027-01-02")
        self.assertEqual([], ids(data))
        self.assertEqual(["finding:new-thing"], ids(data, datetime.date(2027, 1, 2)))
        novelties.close(data, "new-thing", "discarded", "No sirve.", datetime.date(2027, 1, 2))
        self.assertEqual([], ids(data, datetime.date(2027, 1, 3)))
        with self.assertRaisesRegex(ValueError, "no_such_open_finding"):
            novelties.close(data, "new-thing", "adopted", "Sí.", datetime.date(2027, 1, 3))
        with self.assertRaisesRegex(ValueError, "proposed_without_date"):
            novelties.close(register(findings=[FINDING]), "new-thing", "proposed", "Preguntado.", TODAY)

    def test_the_answer_to_a_proposal_is_recorded_before_its_reminder(self):
        for answer in ("adopted", "discarded"):
            with self.subTest(answer=answer):
                data = novelties.close(register(findings=[FINDING]), "new-thing", "proposed", "Preguntado.", TODAY, "2027-01-20")
                self.assertEqual(["finding:new-thing"], novelties.asked(data))
                novelties.close(data, "new-thing", answer, "Respondido.", TODAY)
                self.assertEqual(answer, data["findings"][0]["outcome"]["what"])
                self.assertEqual([], novelties.asked(data))
                with self.assertRaisesRegex(ValueError, "no_such_open_finding"):
                    novelties.close(data, "new-thing", "adopted", "Otra vez.", TODAY)

    def test_what_is_pending_has_a_day_or_is_called_forgotten(self):
        self.assertEqual(["watch:undated"], ids(register(waiting=[])))
        self.assertEqual(["waiting:stuck"], ids(register(), datetime.date(2027, 1, 10))[1:])
        solved = {"stuck": {"status": "verified"}}
        self.assertNotIn("waiting:stuck", ids(register(), datetime.date(2027, 1, 10), solved))

    def test_a_function_is_a_gap_when_badly_covered_or_not_compared_lately(self):
        data = register()
        data["functions"][0]["covered"] = "partly"
        self.assertEqual(["function:talk"], ids(data))
        old = register(sources=[])
        old["functions"][0]["reviewed_at"] = "2026-10-31"
        self.assertEqual(["function:talk"], ids(old))

    def test_the_score_counts_what_the_owner_saw_first_in_a_month(self):
        findings = [FINDING, {**FINDING, "id": "b", "by": "owner"},
                    {**FINDING, "id": "c", "by": "owner", "released": None, "found_at": "2026-11-30"}]
        self.assertEqual({"found": 2, "owner_first": 1}, novelties.score(register(findings=findings), TODAY))

    def test_malformed_registers_are_refused(self):
        for changes in ({"extra": []}, {"findings": [{**FINDING, "function": "fly"}]},
                        {"findings": [{**FINDING, "url": "http://example.org"}]},
                        {"findings": [{**FINDING, "released": "2026-12-21"}]},
                        {"findings": [{**FINDING, "text": "Una.\nOtra."}]},
                        {"findings": [{**FINDING, "text": "Escribe a persona@example.org"}]},
                        {"findings": [FINDING, FINDING]}, {"findings": [{**FINDING, "by": "nobody"}]},
                        {"waiting": [{"id": "stuck", "who": "dvs", "step": "Algo.", "by": None}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                novelties.check(register(**changes))

    def test_command_line_writes_only_what_is_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            path, new = Path(folder, "novelties.json"), Path(folder, "new.json")
            path.write_text(json.dumps(register()), encoding="utf-8")
            new.write_text(json.dumps(FINDING), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                def run(*words):
                    return novelties.main(["--register", str(path), *words])
                self.assertEqual(0, run("add", str(new)))
                before = path.read_text(encoding="utf-8")
                self.assertEqual(2, run("add", str(new)))
                self.assertEqual(2, run("close", "new-thing", "proposed", "--reason", "Sin fecha."))
                self.assertEqual(before, path.read_text(encoding="utf-8"))
                self.assertEqual(0, run("close", "new-thing", "discarded", "--reason", "No."))
                self.assertEqual(0, run("read", "news"))
                self.assertEqual(0, run("--json"))

    def test_the_real_register_forgets_no_pending_capability(self):
        data = novelties.load()
        self.assertEqual([], novelties.undated(data, capabilities.load()))
        proposals = json.loads(radar.REGISTER.read_text(encoding="utf-8"))["proposals"]
        known = {f"{kind}:{e['id']}" for kind, name in (("finding", "findings"), ("function", "functions"))
                 for e in data[name]}
        self.assertLessEqual({p["need"] for p in proposals if p["need"].startswith(radar.OUTSIDE)}, known)

    def test_on_the_20th_the_radar_would_have_sent_somebody_to_look(self):
        data = novelties.load()
        for source in data["sources"]:
            source["read_at"] = None
        data["findings"] = []
        day = datetime.date(2026, 12, 20)
        report = radar.review({"schema": 1, "needs": [], "proposals": []}, day, outside=novelties.gaps(data, day))
        first = report["research"][0]
        self.assertEqual("watch:sources", first["id"])
        self.assertIn("ai-news", first["text"])
        self.assertIn("free-tiers", first["text"])


if __name__ == "__main__":
    unittest.main()
