import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import portfolio


def project(name="demo", status="active", phase="growth", **changes):
    """A project with nothing to report; `card_*` changes its card."""
    card = {"project": name, "phase": phase, "status": status, "goal": "Vender", "cash_collected_eur": 300,
            "next_action": {"text": "Llamar", "owner": "Carlos", "due": "2026-03-01"}, "cost_eur": 100}
    card.update({k[5:]: changes.pop(k) for k in list(changes) if k.startswith("card_")})
    return {"card": card, "previous": {"cash_collected_eur": 200, "cost_eur": 90}, "last_activity": "2026-02-28",
            "exit_met": False, "incidents": [], "failed_charges": [], "kpi": kpi(), **changes}


def kpi(**changes):
    return {"name": "reservas", "value": 5, "min": 3, "max": None, "sample": 30, "min_sample": 30, **changes}


def work(name, project_name="demo", impact=3, confidence=3, effort=3, rule=None):
    return {"id": name, "project": project_name, "text": f"Hacer {name}", "impact": impact,
            "confidence": confidence, "effort": effort, "rule": rule}


def review(*projects, seen=(), items=()):
    return portfolio.review({"kind": "synthetic", "as_of": "2026-03-01", "seen": list(seen),
                             "projects": list(projects), "work": list(items)})


def alerts(*projects, **options):
    return [(a["level"], a["id"]) for a in review(*projects, **options)["alerts"]]


def incident(name="i1", **changes):
    return {"id": name, "type": "outage", "opened": "2026-02-20", "closed": None, **changes}


class AlertTest(unittest.TestCase):
    def test_nothing_to_say_about_a_healthy_project(self):
        self.assertEqual(alerts(project()), [])

    def test_each_condition_alone(self):
        charge = {"id": "f1", "opened": "2026-02-20", "closed": None}
        action = {"text": "Llamar", "owner": "Carlos", "due": "2026-02-28"}
        cases = (
            ({"incidents": [incident()]}, ("now", "demo:outage:i1")),
            ({"failed_charges": [charge]}, ("today", "demo:charge_failed:f1")),
            ({"exit_met": True}, ("stop", "demo:exit_criterion_met")),
            ({"exit_met": None}, ("gap", "demo:exit_criterion_unknown")),
            ({"last_activity": "2026-02-15"}, ("question", "demo:inactive:2026-02-15")),
            ({"last_activity": None}, ("gap", "demo:activity_unknown")),
            ({"kpi": kpi(value=2)}, ("week", "demo:kpi_outside_limits")),
            ({"kpi": kpi(max=4)}, ("week", "demo:kpi_outside_limits")),
            ({"kpi": kpi(value=None)}, ("gap", "demo:kpi_unknown")),
            ({"kpi": kpi(value=0, sample=29)}, ("gap", "demo:kpi_sample_too_small")),
            ({"kpi": kpi(value=0, sample=None)}, ("gap", "demo:kpi_sample_too_small")),
            ({"kpi": kpi(min=None, max=4)}, ("week", "demo:kpi_outside_limits")),
            ({"kpi": None}, ("gap", "demo:kpi_missing")),
            ({"card_next_action": action}, ("week", "demo:next_action_overdue:2026-02-28")),
            ({"card_cost_eur": None}, ("gap", "demo:field_missing:cost_eur")),
        )
        for change, expected in cases:
            with self.subTest(expected):
                self.assertEqual(alerts(project(**change)), [expected])

    def test_edges_that_do_not_alert(self):
        closed = incident(closed="2026-03-01")
        for change in ({"last_activity": "2026-02-16"}, {"incidents": [closed]}, {"kpi": kpi(value=3)},
                       {"kpi": kpi(min=None, max=5)}, {"kpi": kpi(min=5, max=5)}, {"last_activity": "2026-03-01"},
                       {"kpi": kpi(sample=0, min_sample=0)},
                       {"incidents": [incident(opened="2026-03-01", closed="2026-03-01")]}):
            with self.subTest(change):
                self.assertEqual(alerts(project(**change)), [])

    def test_a_pause_silences_routine_but_not_damage(self):
        for status in ("paused", "frozen"):
            quiet = project(status=status, last_activity="2025-01-01", kpi=None, exit_met=None, card_cost_eur=None)
            self.assertEqual(alerts(quiet), [])
            self.assertEqual(alerts({**quiet, "incidents": [incident(type="security")]}),
                             [("now", "demo:security:i1")])

    def test_most_urgent_first(self):
        found = alerts(project("a", kpi=None), project("b", exit_met=True), project("c", incidents=[incident()]))
        self.assertEqual([level for level, _ in found], ["now", "stop", "gap"])

    def test_an_alert_is_new_once_and_a_new_episode_is_new_again(self):
        def new(last, seen):
            return [a["new"] for a in review(project(last_activity=last), seen=seen)["alerts"]]
        self.assertEqual(new("2026-02-01", []), [True])
        self.assertEqual(new("2026-02-01", ["demo:inactive:2026-02-01"]), [False])
        self.assertEqual(new("2026-02-10", ["demo:inactive:2026-02-01"]), [True])

    def test_change_is_unknown_when_either_side_is(self):
        known, unknown = review(project(), project("b", card_cash_collected_eur=None))["projects"]
        self.assertEqual((known["cash_change_eur"], known["cost_change_eur"], known["margin_eur"]), (100, 10, 200))
        self.assertEqual((unknown["cash_change_eur"], unknown["margin_eur"]), (None, None))


class FocusTest(unittest.TestCase):
    def test_one_main_project_one_in_validation_and_the_rest_waits(self):
        focus = review(project("a"), project("b"), project("c", phase="validation"),
                       items=[work("a1", "a", 5), work("a2", "a", 4), work("b1", "b", 3), work("c1", "c", 1),
                              work("c2", "c", effort=None)])["focus"]
        self.assertEqual((focus["main"]["id"], focus["validation"]["id"]), ("a1", "c1"))
        self.assertEqual([step["id"] for step in focus["later"]], ["a2", "b1"])
        self.assertEqual(focus["incomplete"], [{"project": "c", "text": "Hacer c2", "id": "c2"}])

    def test_no_score_or_rule_revives_a_stopped_project(self):
        items = [work("w1", "a", 5, 5, 1, "incident"), work("w2", "b", 5, 5, 1, "owner"), work("w3", "c", 5, 5, 1)]
        focus = review(project("a", "frozen"), project("b", "paused"), project("c", exit_met=True),
                       items=items)["focus"]
        self.assertEqual((focus["main"], focus["validation"], focus["later"]), (None, None, []))
        self.assertEqual([step["id"] for step in focus["held"]], ["w1", "w2", "w3"])


class RefusalTest(unittest.TestCase):
    def test_projects(self):
        cases = {
            "project_card": {"card_phase": "SENTINEL"}, "project_previous": {"previous": {}},
            "exit_met": {"exit_met": 1}, "last_activity": {"last_activity": "2026-03-02"},
            "incidents": {"incidents": [incident(), incident()]},
            "failed_charges": {"failed_charges": [{"id": "f1", "opened": "2026-02-20", "closed": "2026-02-19"}]},
            "kpi_keys": {"kpi": {}}, "kpi_without_limits": {"kpi": kpi(min=None)},
            "kpi_limits": {"kpi": kpi(max=2)}, "kpi_number": {"kpi": kpi(value=True)}, "project_keys": {"extra": 1},
        }
        for code, change in cases.items():
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                review(project(**change))
        with self.assertRaisesRegex(ValueError, "project_name"):
            review(project(), project())

    def test_rows_and_figures_that_would_hide_a_problem(self):
        cases = (("incidents", {"incidents": [incident(type="rumour")]}),
                 ("incidents", {"incidents": [incident(opened="2026-03-02")]}), ("incidents", {"incidents": {}}),
                 ("incidents", {"incidents": [incident("Not a slug")]}), ("incidents", {"incidents": ["x"]}),
                 ("failed_charges", {"failed_charges": [{"id": "f1", "opened": "2026-02-20", "closed": "2026-03-02"}]}),
                 ("kpi_sample", {"kpi": kpi(sample=-1)}), ("kpi_sample", {"kpi": kpi(sample="30")}),
                 ("kpi_sample", {"kpi": kpi(min_sample=-1)}), ("kpi_sample", {"kpi": kpi(min_sample=None)}),
                 ("kpi_keys", {"kpi": kpi(name=" ")}), ("exit_met", {"exit_met": "no"}),
                 ("project_previous", {"previous": {"cash_collected_eur": "200", "cost_eur": 90}}))
        for code, change in cases:
            with self.subTest(code=code, change=change), self.assertRaisesRegex(ValueError, f"^{code}$"):
                review(project(**change))

    def test_the_portfolio_itself(self):
        good = {"kind": "synthetic", "as_of": "2026-03-01", "seen": [], "projects": [project()], "work": []}
        self.assertEqual(portfolio.review(good)["alerts"], [])
        for code, change in (("portfolio_kind", {"kind": "guess"}), ("portfolio_seen", {"seen": "demo:inactive"}),
                             ("portfolio_seen", {"seen": [1]}), ("portfolio_projects", {"projects": {}}),
                             ("work_list", {"work": {}}), ("portfolio_as_of", {"as_of": None})):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                portfolio.review({**good, **change})

    def test_work(self):
        for code, item in (("work_project", work("w1", "nobody")), ("work_item", work("w1", impact=6)),
                           ("work_id", work("W 1")), ("work_keys", {}), ("work_text", {**work("w1"), "text": " "})):
            with self.subTest(code), self.assertRaisesRegex(ValueError, f"^{code}$"):
                review(project(), items=[item])


class CommandTest(unittest.TestCase):
    def test_accepted_and_refused_without_repeating_the_input(self):
        def run(content):
            out, err = io.StringIO(), io.StringIO()
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, "portfolio.json")
                path.write_text(content, encoding="utf-8")
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = portfolio.main([str(path)])
            return code, out.getvalue(), err.getvalue()
        data = {"kind": "synthetic", "as_of": "2026-03-01", "seen": [], "projects": [project()], "work": []}
        code, out, err = run(json.dumps(data))
        self.assertEqual((code, json.loads(out)["alerts"], err), (0, [], ""))
        for bad in ("SENTINEL", '{"SENTINEL": 1}', json.dumps({**data, "projects": [project(card_phase="SENTINEL")]})):
            code, out, err = run(bad)
            self.assertEqual((code, out), (2, ""))
            self.assertRegex(err, r"\Aportfolio refused: \w+\n\Z")
            self.assertNotIn("SENTINEL", err)


if __name__ == "__main__":
    unittest.main()
