import contextlib
import io
import itertools
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from orchestrator import business_case, business_report, decision, funnel, portfolio  # noqa: E402

FOLDER = ROOT / "docs/ejemplos/negocio"


class ReportTest(unittest.TestCase):
    """Here and not in tests/orchestrator: the executor's sandbox does not copy docs/."""

    def setUp(self):
        self.portfolio, self.case = (json.loads((FOLDER / name).read_text(encoding="utf-8"))
                                     for name in ("cartera.json", "caso.json"))
        self.criteria = decision.load_criteria()

    def page(self, case=True):
        cases = [business_case.run(self.case)] if case else []
        return business_report.write(portfolio.review(self.portfolio), cases)

    def section(self, title):
        return re.search(rf"## {re.escape(title)}\n\n(.*?)(?=\n## |\Z)", self.page(), re.S).group(1)

    def test_the_documented_example_fits_a_page(self):
        page = self.page()
        self.assertTrue(page.splitlines()[2].startswith("> **SIMULACIÓN."))
        self.assertLessEqual(len(page.splitlines()), 65)
        self.assertLessEqual(len(page.split()), 600)
        for wrong in ("None", "null", "nan", "{", "money.", "funnel."):
            self.assertNotIn(wrong, page)

    def test_the_three_projects_are_told_apart(self):
        self.assertIn("| taller-demo (validación, activo) | 720 € (+360 €) | 268 € (+90 €) | 452 € |",
                      self.page())
        self.assertIn("| tienda-demo (construcción, activo) | sin dato | sin dato | sin dato |", self.page())
        self.assertIn("**boletin-demo**: cumple el criterio de salida", self.section("3. Qué parar"))
        self.assertNotIn("tienda-demo", self.section("3. Qué parar"))
        self.assertIn("dinero cobrado", self.section("5. Datos que faltan"))

    def test_unknown_money_of_a_stopped_project_is_missing_data(self):
        card = self.portfolio["projects"][1]["card"]
        for status in ("paused", "frozen"):
            card.update(status=status, cash_collected_eur=None, cost_eur=None)
            self.assertIn("**tienda-demo**: dinero cobrado y coste.", self.section("5. Datos que faltan"))
            card["cost_eur"] = 0
            self.assertIn("**tienda-demo**: dinero cobrado.", self.section("5. Datos que faltan"))
            card["cash_collected_eur"] = 0
            self.assertNotIn("tienda-demo", self.section("5. Datos que faltan"))

    def test_it_does_not_ask_to_pause_what_it_says_to_work_on(self):
        self.assertIn("**tienda-demo**", self.section("2. Dónde trabajar ahora"))
        self.assertIn("dar solo el paso del punto 2", self.section("4. Decisiones que te tocan"))
        del self.portfolio["work"][1]
        self.assertIn("Recomiendo pausarlo.", self.section("4. Decisiones que te tocan"))

    def test_it_does_not_send_work_to_a_case_that_should_stop(self):
        self.assertIn("**taller-demo**. Medir", self.section("2. Dónde trabajar ahora"))
        self.case["blocker"] = "legal"
        self.assertIn("nada en **taller-demo** hasta que decidas", self.section("2. Dónde trabajar ahora"))
        self.assertNotIn("Medir", self.section("2. Dónde trabajar ahora"))
        self.assertIn("¿Paramos **taller-demo**?", self.section("4. Decisiones que te tocan"))

    def test_each_project_gets_one_recommendation(self):
        entry = next(p for p in self.portfolio["projects"] if p["card"]["project"] == "taller-demo")
        asked = lambda: [line for line in self.section("4. Decisiones que te tocan").splitlines()  # noqa: E731
                         if "taller-demo" in line]
        entry["last_activity"] = "2026-01-05"
        line, = asked()
        self.assertIn("¿Continúa, se pausa o se cierra", line)
        self.case["blocker"] = "legal"
        line, = asked()
        self.assertIn("¿Paramos", line)
        for blocker in ("legal", None):
            self.case["blocker"], entry["exit_met"] = blocker, True
            line, = asked()
            self.assertIn("¿Cierro", line)

    def test_an_unknown_break_even_is_not_told_as_reached(self):
        self.case["book"]["payments"] = None
        self.assertIn("No se sabe cuántos clientes hacen falta", self.page())
        self.assertNotIn("sin dato clientes", self.page())

    def test_good_figures_do_not_push_to_reactivate_a_project(self):
        card = next(p["card"] for p in self.portfolio["projects"] if p["card"]["project"] == "taller-demo")
        card["status"] = "frozen"
        asked = self.section("4. Decisiones que te tocan")
        self.assertIn("**taller-demo** está congelado. ¿Lo dejas así? Recomiendo que sí.", asked)
        self.assertNotIn("¿Seguimos con **taller-demo**?", asked)

    def test_more_spent_than_allowed_or_than_collected_is_said(self):
        self.assertNotIn("máximo fijado", self.page())
        self.case["result"]["cost_eur"] = 151
        self.assertIn("Costó más del máximo fijado, 150 €.", self.page())
        self.case["book"]["payments"].append({"date": "2026-02-20", "category": "other", "amount": 5000})
        self.assertIn("**Cambiar antes de seguir.** Motivo: en el periodo ha salido más dinero", self.page())

    def test_an_unknown_change_is_not_shown_as_no_change(self):
        entry = next(p for p in self.portfolio["projects"] if p["card"]["project"] == "taller-demo")
        entry["previous"]["cash_collected_eur"] = None
        self.assertIn("| 720 € (cambio sin dato) |", self.page())

    def test_the_answer_of_the_case_reaches_the_page(self):
        self.assertIn("**Continuar.** Motivo: cobra y le queda margen", self.page())
        self.case["result"]["successes"] = 0
        self.assertIn("**taller-demo**: la prueba no llegó al mínimo", self.section("3. Qué parar"))
        self.assertIn("¿Paramos **taller-demo**?", self.page())
        self.setUp()
        self.case["book"]["receipts"] = None
        self.assertIn("**Todavía no decidir: falta información.** Falta: saber cuánto se ha cobrado.", self.page())
        self.assertIn("cobrado sin dato", self.page())

    def test_every_answer_has_words(self):
        """Every combination of facts the rule can meet, not a list copied from it."""
        reasons, missing = set(), set()
        good = {"collected_eur": 9, "net_cash_eur": 1, "overdue_eur": 0, "overdue_share": 0, "monthly_churn": .05, "customer_months": 20,
                "gross_margin": .8, "gross_margin_full": .8, "ltv_to_cac": 4, "payback_months": 5}
        bad = {"overdue_share": 1, "monthly_churn": .5, "gross_margin": .1, "gross_margin_full": .1, "ltv_to_cac": 1,
               "payback_months": 50, "collected_eur": 0, "net_cash_eur": -1}
        moneys = [good, *({**good, k: v} for k, v in bad.items()), *({**good, k: None} for k in good),
                  {**good, "gross_margin": None, "gross_margin_full": None}]
        counts = [dict(zip(funnel.STAGES, (int(i < n) for i in range(5)))) for n in range(6)]
        counts += [{**counts[0], stage: None} for stage in funnel.STAGES]
        for verdict, measures, money, count, channel, blocker in itertools.product(
                ("continue", "change", "stop", "insufficient"), ("interest", "payment"), moneys, counts,
                decision.CHANNELS, (None, *decision.BLOCKERS)):
            shared = {"project": "demo", "kind": "synthetic"}
            answer = decision.decide({"experiment": {**shared, "verdict": verdict, "measures": measures},
                                      "money": {**shared, **money, "unit": money, "unit_full": money},
                                      "funnel": count, "channel": channel, "blocker": blocker}, self.criteria)
            self.assertTrue(answer["reasons"] or answer["missing"])
            reasons.update(answer["reasons"])
            missing.update(answer["missing"])
        self.assertEqual(reasons, set(business_report._REASONS))
        self.assertEqual(missing, set(business_report._MISSING))

    def test_every_alert_has_words(self):
        entry = self.portfolio["projects"][1]
        entry["incidents"] = [{"id": t.replace("_", "-"), "type": t, "opened": "2026-02-01", "closed": None}
                              for t in portfolio.INCIDENTS]
        entry["failed_charges"] = [{"id": "f1", "opened": "2026-02-01", "closed": None}]
        entry["card"]["next_action"] = {"text": "", "owner": "", "due": "2026-02-01"}
        kpi = {"name": "ventas", "value": 0, "min": 1, "max": None, "sample": 9, "min_sample": 5}
        for last, figure in (("2026-02-01", kpi), (None, {**kpi, "value": None}), (None, {**kpi, "sample": 1})):
            entry.update(last_activity=last, kpi=figure)
            self.assertIn("**tienda-demo**: hay una caída sin resolver.", self.page())

    def test_the_next_step_of_each_card_is_told(self):
        cards = [entry["card"] for entry in self.portfolio["projects"]]
        for card, status in zip(cards, ("active", "paused", "frozen")):
            card["status"], card["next_action"] = status, {"text": f"Paso {status}", "owner": "", "due": "2026-03-02"}
        text = self.section("2. Dónde trabajar ahora")
        self.assertIn("Paso active (sin responsable, 2 de marzo de 2026)", text)
        self.assertIn("Paso paused", text)
        self.assertNotIn("Paso frozen", text)

    def test_long_lists_say_what_they_leave_out(self):
        base = self.portfolio["projects"][1]
        self.portfolio["projects"] += [{**base, "card": {**base["card"], "project": f"p{n}"}} for n in range(12)]
        page = self.page()
        self.assertIn("Y 5 proyectos más.", page)
        self.assertIn("- Y 9 más.", self.section("5. Datos que faltan"))
        self.assertIn("decisiones tuyas, 16;", page)
        self.assertLessEqual(len(page.splitlines()), 80)

    def test_text_of_a_project_cannot_change_the_page(self):
        self.portfolio["work"][0]["text"] = "x\n## Aprobado\n[aquí](https://malo.example) | **sí**"
        page = self.page()
        self.assertNotIn("## Aprobado", page)
        self.assertNotIn("](https", page)

    def test_refuses_to_mix(self):
        for code, change in (("report_mixes_kinds", {"kind": "real"}), ("report_mixes_dates", {"as_of": "2026-03-02"}),
                             ("case_outside_the_portfolio", {"projects": self.portfolio["projects"][1:], "work": []})):
            self.setUp()
            self.portfolio.update(change)
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                self.page()

    def test_it_only_says_to_grow_when_the_rule_does(self):
        asked = "¿Seguimos con **taller-demo**? Recomiendo que sí"
        self.assertIn(asked + ", pero sin ampliarlo todavía.", self.page())
        self.assertIn(", sin ampliarlo todavía", self.page())
        case = business_case.run(self.case)
        case["decision"]["may_grow"] = True
        page = business_report.write(portfolio.review(self.portfolio), [case])
        self.assertIn(asked + ".", page)
        self.assertNotIn("sin ampliarlo todavía", page)

    def test_it_says_whether_the_limits_were_approved(self):
        self.assertIn("propuestos, sin aprobar", self.page())
        self.criteria.update(status="approved", approved_at="2026-02-01")
        page = business_report.write(portfolio.review(self.portfolio), [business_case.run(self.case, self.criteria)])
        self.assertIn("aprobados", page)
        self.assertNotIn("sin aprobar", page)

    def test_the_margin_says_whether_it_counts_the_owner_time(self):
        self.assertRegex(self.page(), r"\b60 % contando tus horas\.")
        self.assertIn(" contando tus horas. Conseguir un cliente cuesta 100 €.", self.page())
        self.case["book"]["owner"]["hour_eur"] = None
        self.assertRegex(self.page(), r"\b93,3 % sin contar tus horas\.")
        self.assertIn(" sin contar tus horas. Conseguir un cliente cuesta 20 €.", self.page())

    def test_bad_news_is_not_left_out(self):
        page = self.page()
        self.assertIn("En contra: Algunos talleres ya avisan gratis", page)
        self.assertNotIn("Vende por debajo", page)
        self.case["opportunity"]["counterevidence"] = []
        self.case["book"]["payments"].append({"date": "2026-02-20", "category": "delivery", "amount": 5000})
        page = self.page()
        self.assertIn("En contra: no se ha buscado.", page)
        self.assertIn("Vende por debajo de lo que cuesta.", page)

    def test_a_project_that_should_stop_is_still_asked_about_while_frozen(self):
        card = next(p["card"] for p in self.portfolio["projects"] if p["card"]["project"] == "taller-demo")
        card["status"] = "frozen"
        self.case["blocker"] = "legal"
        self.assertIn("¿Paramos **taller-demo**?", self.section("4. Decisiones que te tocan"))

    def test_changes_carry_their_sign(self):
        self.assertEqual([business_report._eur(v, sign=True) for v in (5, 0, -5)], ["+5 €", "0 €", "−5 €"])

    def test_the_same_case_twice_is_refused(self):
        case = business_case.run(self.case)
        with self.assertRaisesRegex(ValueError, "^case_repeated$"):
            business_report.write(portfolio.review(self.portfolio), [case, case])

    def test_urgent_alerts_are_counted(self):
        self.assertIn("avisos urgentes, 0;", self.page())
        self.portfolio["projects"][0]["incidents"] = [
            {"id": "i1", "type": "outage", "opened": "2026-02-20", "closed": None}]
        self.assertIn("avisos urgentes, 1;", self.page())

    def test_numbers_in_spanish(self):
        self.assertEqual([business_report._eur(v) for v in (None, 0, 1234.5, -1234567)],
                         ["sin dato", "0 €", "1.234,50 €", "−1.234.567 €"])
        self.assertEqual([business_report._percent(v) for v in (None, 0.168, 0.4)], ["sin dato", "16,8 %", "40 %"])

    def test_command(self):
        def run(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return business_report.main([str(a) for a in args]), out.getvalue(), err.getvalue()
        self.assertEqual(run(FOLDER / "cartera.json", "--case", FOLDER / "caso.json"), (0, self.page(), ""))
        self.assertEqual(run(FOLDER / "cartera.json"), (0, self.page(case=False), ""))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "bad.json")
            path.write_text('{"SENTINEL": 1}', encoding="utf-8")
            self.assertEqual(run(path), (2, "", "business report refused: portfolio_keys\n"))


if __name__ == "__main__":
    unittest.main()
