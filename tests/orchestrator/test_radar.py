import contextlib
import copy
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import radar

TODAY = datetime.date(2026, 12, 25)
NEED = {"id": "need-one", "area": "dvs", "text": "Falta algo.", "source": "Carlos", "date": "2026-12-24"}


def proposal(**changes):
    entry = {"id": "one", "need": "need-one", "title": "Una", "what": "Hace algo.", "moves": "quality",
             "benefit": "Mejora.", "counterevidence": ["Puede no servir."],
             "evidence": [{"source": "https://example.org/a", "date": "2026-12-01", "kind": "independent",
                           "paid": False, "claim": "Funciona."}],
             "terms": {"commercial": "allowed", "url": "https://example.org/terms", "read_at": "2026-12-20"},
             "data": {"what": "Inventados.", "available": True, "personal": False}, "monthly_cost_eur": 0,
             "impact": 3, "effort": 2, "risk": "Poco.", "exit": "Quitarlo.",
             "test": {"what": "Probar.", "pass": "Mejora un 10 %.", "days": 1, "cost_eur": 0},
             "created_at": "2026-12-24", "status": "open", "decision": None}
    entry.update(copy.deepcopy(changes))
    return entry


def register(*proposals):
    return {"schema": 1, "needs": [dict(NEED)], "proposals": list(proposals)}


class RadarTest(unittest.TestCase):
    def blocked(self, **changes):
        report = radar.review(register(proposal(**changes)), TODAY)
        self.assertEqual(report["ready"], [])
        return report["blocked"][0]["blockers"]

    def test_a_complete_proposal_is_ready(self):
        report = radar.review(register(proposal()), TODAY)
        self.assertEqual([p["id"] for p in report["ready"]], ["one"])
        self.assertEqual((report["ready"][0]["confidence"], report["ready"][0]["score"]), (4, 6.0))
        self.assertEqual(report["blocked"], [])

    def test_each_hole_keeps_it_from_the_owner(self):
        terms = proposal()["terms"]
        for changes, code in (
                ({"need": "other"}, "unknown_need"), ({"evidence": []}, "no_evidence"),
                ({"counterevidence": []}, "no_counterevidence"),
                ({"terms": {**terms, "commercial": "forbidden"}, "moves": "income"}, "terms_forbidden"),
                ({"terms": {"commercial": "unknown", "url": None, "read_at": None}}, "terms_unknown"),
                ({"terms": {**terms, "read_at": "2026-09-25"}}, "terms_stale"),
                ({"monthly_cost_eur": None}, "cost_unknown"),
                ({"test": {**proposal()["test"], "cost_eur": None}}, "cost_unknown"),
                ({"data": {"what": "Ventas.", "available": False, "personal": False}}, "data_missing"),
                ({"data": {"what": "Correos.", "available": True, "personal": True}}, "personal_data")):
            with self.subTest(code=code):
                self.assertEqual(self.blocked(**changes), [code])
                self.assertIn(code, radar.BLOCKERS)

    def test_terms_read_exactly_90_days_ago_still_count(self):
        entry = proposal(terms={**proposal()["terms"], "read_at": "2026-09-26"})
        self.assertEqual(len(radar.review(register(entry), TODAY)["ready"]), 1)

    def test_a_future_date_blocks_one_proposal_and_not_the_report(self):
        terms = proposal()["terms"]
        data = register(proposal(id="bad", terms={**terms, "read_at": "2027-12-20"}),
                        proposal(id="tomorrow", terms={**terms, "read_at": "2026-12-26"}))
        report = radar.review(data, TODAY)
        self.assertEqual([p["id"] for p in report["ready"]], ["tomorrow"])
        self.assertEqual(report["blocked"][0]["blockers"], ["terms_stale"])

    def test_a_blocked_proposal_cannot_be_accepted(self):
        data = register(proposal(terms={**proposal()["terms"], "commercial": "forbidden"}))
        data["needs"][0]["area"] = "project"
        with self.assertRaisesRegex(ValueError, "not_ready_terms_forbidden"):
            radar.decide(data, "one", "accepted", "Sí.", TODAY)
        self.assertEqual(data["proposals"][0]["status"], "open")
        radar.decide(data, "one", "rejected", "No se puede.", TODAY)

    def test_dvs_is_not_commercial_and_the_projects_are(self):
        forbidden = {**proposal()["terms"], "commercial": "forbidden"}
        for area, moves, expected in (("dvs", "quality", []), ("dvs", "income", ["terms_forbidden"]),
                                      ("project", "quality", ["terms_forbidden"]), ("new", "quality", ["terms_forbidden"])):
            data = register(proposal(terms=forbidden, moves=moves))
            data["needs"][0]["area"] = area
            with self.subTest(area=area, moves=moves):
                self.assertEqual(expected, radar.blockers(data["proposals"][0], {"need-one": area}, TODAY))
                if not expected:
                    radar.decide(data, "one", "accepted", "Sí.", TODAY)
        card = register(proposal(terms=forbidden, need="a-card"))
        with self.assertRaisesRegex(ValueError, "terms_forbidden"):
            radar.decide(card, "one", "accepted", "Sí.", TODAY)

    def test_what_was_not_measured_is_not_called_solved(self):
        data = register(proposal(need="measure:improve"))
        self.assertEqual(len(radar.review(data, TODAY)["ready"]), 1)
        step = {"next": {"text": "Corregir otra causa."}}
        self.assertIn("measure:improve", [g["id"] for g in radar.review(data, TODAY, None, step)["research"]])
        search = register(proposal(need="measure:search"))
        solved = radar.review(search, TODAY, {"questions": 30, "right": 30})
        self.assertEqual(solved["blocked"][0]["blockers"], ["unknown_need"])

    def test_income_without_anyone_paying_is_not_trusted(self):
        entry = proposal(moves="income")
        self.assertEqual(radar.confidence(entry), 2)
        entry["evidence"][0]["paid"] = True
        self.assertEqual(radar.confidence(entry), 4)

    def test_payment_does_not_raise_a_weak_source(self):
        entry = proposal(moves="income")
        entry["evidence"][0].update(kind="community", paid=True)
        self.assertEqual(radar.confidence(entry), 1)

    def test_only_three_are_shown_in_order(self):
        entries = [proposal(id=f"p{n}", impact=n) for n in range(1, 6)]
        report = radar.review(register(*entries), TODAY)
        self.assertEqual([p["id"] for p in report["ready"]], ["p5", "p4", "p3"])
        self.assertEqual(report["more_ready"], 2)

    def test_a_rejected_one_comes_back_only_on_its_date(self):
        data = register(proposal())
        radar.decide(data, "one", "rejected", "Ahora no.", TODAY, "2027-01-10")
        report = radar.review(data, TODAY)
        self.assertEqual((report["ready"], report["rejected"][0]["reason"]), ([], "Ahora no."))
        with self.assertRaisesRegex(ValueError, "already_decided"):
            radar.decide(data, "one", "accepted", "Sí.", TODAY)
        later = datetime.date(2027, 1, 10)
        self.assertEqual(len(radar.review(data, later)["ready"]), 1)
        radar.decide(data, "one", "accepted", "Sí.", later)
        self.assertEqual(radar.review(data, later)["accepted"][0]["id"], "one")

    def test_rejected_for_good_never_comes_back(self):
        data = radar.decide(register(proposal()), "one", "rejected", "No.", TODAY)
        self.assertEqual(radar.review(data, datetime.date(2026, 12, 31))["ready"], [])

    def test_gaps_come_from_the_records_and_uncovered_ones_are_to_research(self):
        search = {"questions": 30, "right": 16}
        improve = {"next": {"text": "Hacen falta encargos más difíciles."}}
        report = radar.review(register(proposal(need="measure:search")), TODAY, search, improve)
        ids = [g["id"] for g in report["gaps"]]
        self.assertEqual(ids[:3], ["need-one", "measure:search", "measure:improve"])
        self.assertIn("connector:ga4", ids)
        self.assertIn("capability:kaggle-benchmarks", ids)
        research = [g["id"] for g in report["research"]]
        self.assertIn("need-one", research)
        self.assertNotIn("measure:search", research)
        self.assertEqual(len(report["ready"]), 1)

    def test_a_job_that_nobody_covers_is_a_gap(self):
        jobs = [{"id": name, "group": group, "text": "Un trabajo"}
                for name, group in (("a", "projects"), ("b", "orchestrator"))]
        with mock.patch.object(radar.agents, "missing", return_value=jobs):
            found = [(g["id"], g["area"]) for g in radar.gaps(register(), TODAY) if g["from"] == "agent"]
            rejected = radar.decide(register(proposal(need="agent:a")), "one", "rejected", "No.", TODAY)
            still = [g["id"] for g in radar.review(rejected, TODAY)["research"]]
        self.assertEqual([("agent:a", "project"), ("agent:b", "dvs")], found)
        self.assertIn("agent:a", still)  # a rejected proposal does not do the job

    def test_what_is_born_outside_is_limited_each_month_and_waits_after_its_novelty_is_closed(self):
        data = register()
        for number in range(radar.MOST_A_MONTH):
            radar.add(data, proposal(id=f"new-{number}", need="finding:x"))
        with self.assertRaisesRegex(ValueError, "enough_this_month"):
            radar.add(data, proposal(id="one-more", need="function:y"))
        radar.add(data, proposal(id="next-month", need="finding:x", created_at="2027-01-01"))
        radar.add(data, proposal(id="inside"))  # what DVS measures of itself has no limit
        self.assertEqual([], radar.review(data, TODAY, asked=["finding:x"])["blocked"])
        self.assertEqual("accepted", radar.decide(data, "new-0", "accepted", "Sí.", TODAY)["proposals"][0]["status"])

    def test_a_need_from_outside_that_is_solved_is_not_proposed(self):
        for need in ("function:talk", "finding:x"):
            with self.subTest(need=need):
                data = register(proposal(need=need))
                gap = {"id": need, "area": "dvs", "from": "novelties", "text": "Falta."}
                self.assertEqual(["one"], [e["id"] for e in radar.review(data, TODAY, outside=[gap])["ready"]])
                solved = radar.review(data, TODAY)
                self.assertEqual([], solved["ready"])
                self.assertEqual(["unknown_need"], solved["blocked"][0]["blockers"])

    def test_a_perfect_search_is_not_a_gap(self):
        found = radar.gaps(register(), TODAY, {"questions": 30, "right": 30})
        self.assertNotIn("measure:search", [g["id"] for g in found])

    def test_malformed_records_are_refused(self):
        evidence = proposal()["evidence"][0]
        for changes in ({"extra": 1}, {"id": "Con Espacios"}, {"moves": "fama"}, {"moves": []}, {"impact": 6},
                        {"impact": True}, {"effort": 0}, {"monthly_cost_eur": -1}, {"title": ""},
                        {"what": "Escribe a persona@example.org"}, {"status": "accepted"},
                        {"decision": {"at": "2026-12-25", "reason": "x", "again": None}},
                        {"terms": {"commercial": "allowed", "url": None, "read_at": None}},
                        {"evidence": [{**evidence, "source": "http://example.org"}]},
                        {"evidence": [{**evidence, "kind": "rumour"}]},
                        {"evidence": [{**evidence, "date": "2026-12-25"}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                radar.check(register(proposal(**changes)))
        with self.assertRaisesRegex(ValueError, "repeated_proposals"):
            radar.check(register(proposal(), proposal()))
        with self.assertRaisesRegex(ValueError, "new_proposal_already_decided"):
            radar.add(register(), proposal(status="accepted",
                                           decision={"at": "2026-12-25", "reason": "x", "again": None}))

    def test_an_own_test_needs_no_link(self):
        entry = proposal()
        entry["evidence"][0].update(kind="own_synthetic", source="Simulación propia")
        self.assertEqual(radar.confidence(radar.check_proposal(entry)), 3)

    def test_command_line_adds_decides_and_refuses_without_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            path, new = Path(folder, "radar.json"), Path(folder, "new.json")
            path.write_text(json.dumps(register()), encoding="utf-8")
            new.write_text(json.dumps(proposal()), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(radar.main(["--register", str(path), "add", str(new)]), 0)
                before = path.read_text(encoding="utf-8")
                self.assertEqual(radar.main(["--register", str(path), "add", str(new)]), 2)
                self.assertEqual(path.read_text(encoding="utf-8"), before)
                self.assertEqual(radar.main(["--register", str(path), "decide", "one", "rejected",
                                             "--reason", "Ahora no."]), 0)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["proposals"][0]["status"], "rejected")

    def test_the_real_register_is_valid_and_readable(self):
        data = radar.check(json.loads(radar.REGISTER.read_text(encoding="utf-8")))
        page = radar.text(radar.review(data, TODAY, {"questions": 30, "right": 16}))
        self.assertNotIn("None", page)
        # The terms of Kaggle do not allow a commercial use: fine for DVS, not for a project that sells.
        exam = next(p for p in data["proposals"] if p["id"] == "kaggle-model-exam")
        self.assertEqual([], radar.blockers(exam, {exam["need"]: "dvs"}, TODAY))
        self.assertEqual(["terms_forbidden"], radar.blockers(exam, {exam["need"]: "project"}, TODAY))

    def test_the_three_areas_share_filters_and_one_order(self):
        needs = [{**NEED, "id": f"need-{area}", "area": area} for area in radar.AREAS]
        other = {"schema": 1, "needs": needs, "proposals": [
            proposal(id="mine", need="need-project", impact=5), proposal(id="hole", need="need-new", evidence=[])]}
        joined = radar.join([register(proposal()), other])
        report = radar.review(joined, TODAY, most=1)
        self.assertEqual([(p["id"], p["area"]) for p in report["ready"]], [("mine", "project")])
        self.assertEqual((report["more_ready"], report["empty_areas"]), (1, ["new"]))
        self.assertIn("Para: tus proyectos", radar.text(report))
        self.assertIn("Sin propuesta lista: negocios nuevos", radar.text(report))
        with self.assertRaisesRegex(ValueError, "repeated_needs"):
            radar.join([other, other])
        with self.assertRaisesRegex(ValueError, "need_area"):
            radar.check({"schema": 1, "needs": [{**NEED, "area": "other"}], "proposals": []})

    def test_a_card_is_a_gap_until_someone_develops_it(self):
        card = {"id": "shops", "segment": "Tiendas", "problem": "Pierden avisos", "counterevidence": [],
                "evidence": [{"url": "https://example.org/x", "date": "2026-12-26", "kind": "paid_alternative",
                              "claim": "Pagan."}], "decision": "pending"}
        cards = radar.card_gaps([card, {**card, "id": "gone", "decision": "discard"}], "new", TODAY)
        self.assertEqual([(g["id"], g["area"]) for g in cards], [("card:shops", "new")])
        self.assertIn("3 de 6", cards[0]["text"])
        self.assertIn(cards[0], radar.review(register(), TODAY, cards=cards)["research"])
        report = radar.review(register(proposal(need="card:shops")), TODAY, cards=cards)
        self.assertEqual(report["ready"][0]["area"], "new")
        self.assertNotIn(cards[0], report["research"])
        for bad in ([card, card], {}, [{**card, "extra": 1}]):
            with self.assertRaises(ValueError):
                radar.card_gaps(bad, "new", TODAY)

    def test_command_line_reads_what_stays_outside_the_repository(self):
        with tempfile.TemporaryDirectory() as folder:
            private, cards = Path(folder, "private.json"), Path(folder, "cards.json")
            private.write_text(json.dumps({"schema": 1, "needs": [{**NEED, "area": "project"}], "proposals": []}))
            cards.write_text("[]")
            shown = io.StringIO()
            with contextlib.redirect_stdout(shown):
                self.assertEqual(radar.main(["--one", "--json", "--also", str(private), "--new-cards", str(cards),
                                             "--project-cards", str(cards)]), 0)
            report = json.loads(shown.getvalue())
            self.assertLessEqual(len(report["ready"]), 1)
            self.assertIn("need-one", [g["id"] for g in report["gaps"]])
            cards.write_text("{}")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(radar.main(["--new-cards", str(cards)]), 2)

    def test_nothing_is_adopted_without_passing_by_its_test(self):
        data = register(proposal())
        with self.assertRaisesRegex(ValueError, "not_the_next_step"):
            radar.decide(data, "one", "adopted", "Va bien.", TODAY)
        radar.decide(data, "one", "accepted", "Probar.", TODAY)
        self.assertIn("En prueba:\n- Una: Mejora un 10 %.", radar.text(radar.review(data, TODAY)))
        failed = radar.decide(copy.deepcopy(data), "one", "rejected", "No pasó.", TODAY)
        self.assertEqual(radar.review(failed, TODAY)["rejected"][0]["reason"], "No pasó.")
        radar.decide(data, "one", "adopted", "Pasó.", TODAY)
        report = radar.review(data, TODAY)
        self.assertEqual((report["ready"], report["accepted"]), ([], []))
        self.assertIn("En uso:\n- Una: Pasó.", radar.text(report))
        with self.assertRaisesRegex(ValueError, "already_decided"):
            radar.decide(data, "one", "rejected", "No.", TODAY)


if __name__ == "__main__":
    unittest.main()
