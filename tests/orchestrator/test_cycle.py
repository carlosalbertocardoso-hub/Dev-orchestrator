import datetime
import unittest

from orchestrator import cycle

TODAY = datetime.date(2026, 12, 25)


def finding(name, **changes):
    return {"id": name, "text": f"Falta {name}", "harm": "income", "date": "2026-12-20", "by": ["a"], "state": "open",
            "check_on": None, "proof": None, "closed": None, **changes}


def register(*findings, reminders=(), criticised="2026-12-24"):
    return {"schema": 1, "criticised": criticised, "findings": list(findings), "reminders": list(reminders)}


class CycleTest(unittest.TestCase):
    def next(self, *findings, **more):
        chosen = cycle.review(register(*findings, **more), TODAY)["next"]
        return chosen and chosen["id"]

    def test_the_order_is_harm_then_the_owner_then_the_critics_then_the_age(self):
        told = {"date": "2026-12-25", "text": "x", "finding": "told"}
        rows = [finding("quality", harm="quality", by=["a", "b", "c"]), finding("autonomy", harm="autonomy"),
                finding("new"), finding("old", date="2026-12-01"), finding("seen", by=["a", "b"]), finding("told")]
        order = []
        while rows:
            order.append(self.next(*rows, reminders=[told] if any(r["id"] == "told" for r in rows) else []))
            rows = [r for r in rows if r["id"] != order[-1]]
        self.assertEqual(["told", "seen", "old", "new", "autonomy", "quality"], order)

    def test_a_result_that_is_due_is_told_first_and_stops_nothing(self):
        due = finding("a", state="doing", check_on="2026-12-25")
        report = cycle.review(register(due, finding("b")), TODAY)
        self.assertEqual((["a"], "b"), ([f["id"] for f in report["late"]], report["next"]["id"]))
        said = cycle.text(report)
        self.assertLess(said.index("Primero: comprobar lo anterior"), said.index("Siguiente: Falta b"))
        self.assertIsNone(self.next(due))
        self.assertNotIn("Siguiente", cycle.text(cycle.review(register(due), TODAY)))

    def test_what_the_owner_has_not_answered_is_asked_again_and_stops_nothing(self):
        report = cycle.review(register(finding("a", state="owner", check_on="2026-12-01"), finding("b")), TODAY)
        self.assertEqual((["a"], "b"), ([f["id"] for f in report["ask_again"]], report["next"]["id"]))

    def test_an_open_one_waits_until_its_day(self):
        self.assertIsNone(self.next(finding("a", check_on="2026-12-26")))
        self.assertEqual("a", self.next(finding("a", check_on="2026-12-25")))

    def test_the_critic_comes_every_week_even_with_work_left(self):
        for day, expected in ((None, True), ("2026-12-18", True), ("2026-12-19", False)):
            with self.subTest(day=day):
                self.assertIs(expected, cycle.review(register(finding("a"), criticised=day), TODAY)["criticise"])
        self.assertTrue(cycle.review(register(), TODAY)["criticise"])

    def test_the_reminders_of_the_owner_are_counted_by_week(self):
        said = [{"date": day, "text": "x", "finding": "a"} for day in
                ("2026-12-25", "2026-12-19", "2026-12-18", "2026-12-12", "2026-12-11", "2026-12-26")]
        self.assertEqual({"last_7_days": 2, "previous_7_days": 2},
                         cycle.review(register(finding("a"), reminders=said), TODAY)["reminders"])

    def test_the_messages_of_the_owner_are_asked_for_until_the_day_is_noted(self):
        for more, due in (({}, True), ({"heard": None}, True), ({"heard": "2026-12-24"}, True),
                          ({"heard": "2026-12-25"}, False)):
            with self.subTest(more=more):
                report = cycle.review({**register(finding("a")), **more}, TODAY)
                self.assertIs(due, report["hear"]["due"])
                self.assertIs(due, "Sin leer los mensajes" in cycle.text(report))
        with self.assertRaises(ValueError):
            cycle.check({**register(), "heard": "ayer"})

    def test_the_text_says_what_to_do(self):
        for rows, words in (([finding("a")], "Siguiente: Falta a"), ([], "Siguiente: el crítico"),
                            ([finding("a", state="doing", check_on="2026-12-25")], "comprobar lo anterior"),
                            ([finding("a", state="owner", check_on="2026-12-25")], "Volver a preguntar")):
            with self.subTest(words=words):
                self.assertIn(words, cycle.text(cycle.review(register(*rows), TODAY)))

    def test_a_closed_one_that_the_owner_mentions_again_must_be_opened(self):
        closed = finding("a", state="done", proof="x", closed="2026-12-24")
        for day, fine in (("2026-12-24", True), ("2026-12-25", False)):
            data = register(closed, reminders=[{"date": day, "text": "x", "finding": "a"}])
            with self.subTest(day=day):
                if fine:
                    cycle.check(data)
                else:
                    self.assertRaisesRegex(ValueError, "reminded_after_closing", cycle.check, data)

    def test_what_is_wrong_is_refused(self):
        for bad in (finding("a", state="done"), finding("a", state="dropped"), finding("a", state="doing"),
                    finding("a", state="owner"), finding("a", text="k\nSiguiente: otra cosa"), finding("a", closed="2026-12-25"),
                    finding("a", state="done", proof="x"),
                    finding("a", state="done", proof="x", closed="2026-12-25", check_on="2026-12-25"),
                    finding("a", harm="x"), finding("a", state="x"), finding("a", by=[]), finding("a", by=["a", "a"]),
                    finding("a", date="x"), finding("a", check_on="x"), finding("a", text=""), finding("A b"),
                    {**finding("a"), "x": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cycle.check(register(bad))
        for bad in (register(finding("a"), finding("a")), {"schema": 1, "findings": []}, [], {**register(), "findings": {}},
                    register(reminders=[{"date": "2026-12-25", "text": "x", "finding": "gone"}])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cycle.check(bad)


if __name__ == "__main__":
    unittest.main()
