import contextlib
import datetime
import io
import json
import random
import tempfile
import unittest
from pathlib import Path

from orchestrator import ml_forecast, ml_projects, ml_registry

NOW = datetime.datetime(2026, 12, 31, 9, tzinfo=datetime.timezone.utc)
ONE = {"id": "web-visits", "project": "web", "what": "visitas", "fresh_days": 5, "collect": "exportar",
       "waits_for": None}


def series(count, value=lambda n: 20 + n % 7, last=datetime.date(2026, 12, 30)):
    return {(last - datetime.timedelta(count - 1 - n)).isoformat(): value(n) for n in range(count)}


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.write([ONE])

    def write(self, entries):
        (self.folder / "series.json").write_text(json.dumps({"schema": 1, "series": entries}), encoding="utf-8")

    def review(self, days=None, write=True, now=NOW, **changes):
        if days is not None:
            ml_projects.save(self.folder / "web-visits.json", days)
        return ml_projects.review(self.folder, {**ONE, **changes}, now, write)

    def registry(self):
        return json.loads((self.folder / "web-visits.registry.json").read_text(encoding="utf-8"))


class Days(Case):
    def test_the_newest_reading_wins_and_an_unknown_erases_nothing(self):
        def add(days):
            return ml_projects.add(self.folder, "web-visits", days, NOW.date())
        add({"2026-12-29": 3, "2026-12-30": 4})
        self.assertEqual({"2026-12-28": 1, "2026-12-29": 5, "2026-12-30": 4},
                         add({"2026-12-29": 5, "2026-12-30": None, "2026-12-28": 1}))

    def test_refused(self):
        for name, days in (("other", {}), ("web-visits", {"2026-12-31": 1}), ("web-visits", {"ayer": 1}),
                           ("web-visits", {"2026-12-30": -1}), ("web-visits", {"2026-12-30": True}), ("web-visits", [])):
            with self.subTest(days), self.assertRaises(ValueError):
                ml_projects.add(self.folder, name, days, NOW.date())
        for broken in ([{**ONE, "extra": 1}], [ONE, ONE], [{**ONE, "fresh_days": 0}], [{**ONE, "id": "../x"}]):
            self.write(broken)
            with self.subTest(broken), self.assertRaises(ValueError):
                ml_projects.catalog(self.folder)

    def test_a_missing_day_is_unknown_and_not_zero(self):
        rows = ml_projects.dataset(ONE, {"2026-12-28": 2, "2026-12-30": 4})[1]
        self.assertEqual([2, None, 4], [row["value"] for row in rows])


class Loop(Case):
    def test_without_data(self):
        self.assertEqual("warn", self.review()[0])
        status, text = self.review(waits_for="la primera venta")
        self.assertEqual(("ok", True), (status, "la primera venta" in text))

    def test_collecting_and_stale(self):
        self.assertIn("20 de 70", self.review(series(20))[1])
        status, text = self.review(series(20, last=datetime.date(2026, 12, 20)))
        self.assertEqual(("warn", True), (status, "hace 11 días" in text))

    def test_only_learning_writes(self):
        self.assertEqual("warn", self.review(series(91), write=False)[0])
        self.assertFalse((self.folder / "web-visits.registry.json").exists())
        self.assertEqual("ok", self.review(write=True)[0])
        self.assertEqual("same_day_last_week", self.registry()["entries"][0]["model"]["name"])

    def test_it_compares_again_only_with_enough_new_days(self):
        self.review(series(91))
        entries = len(self.registry()["entries"])
        for extra, more in ((27, False), (28, True)):
            last = datetime.date(2026, 12, 30) + datetime.timedelta(extra)
            self.review(series(91 + extra, last=last), now=NOW + datetime.timedelta(extra))
            self.assertEqual(more, len(self.registry()["entries"]) > entries, extra)

    def test_a_winner_is_proposed_and_never_put_in_use_alone(self):
        noise = random.Random(3)
        # Pure noise around a level: averaging a week beats copying one day of it.
        status, text = self.review(series(150, lambda n: 100 + noise.randrange(-40, 41)))
        self.assertEqual(("warn", True), (status, "lo decide el propietario" in text))
        registry = self.registry()
        self.assertEqual(1, ml_registry.champion(registry)["number"])
        with self.assertRaisesRegex(ValueError, "needs_the_owner"):
            ml_registry.promote(registry, ml_projects.pending(registry)["number"], NOW.isoformat())

    def test_a_fall_warns_and_growth_does_not(self):
        status, text = self.review(series(91, lambda n: 20 if n < 84 else 4))
        self.assertEqual(("warn", True), (status, "cae un 80%" in text))
        self.assertNotIn("cae", self.review(series(91, lambda n: 5 + n // 3))[1])

    def test_a_broken_file_does_not_hide_the_others(self):
        self.write([ONE, {**ONE, "id": "other", "waits_for": "algo"}])
        (self.folder / "web-visits.json").write_text("{", encoding="utf-8")
        self.assertEqual(["fail", "ok"], [f["status"] for f in ml_projects.states(self.folder, NOW)])


class RecentMean(unittest.TestCase):
    def test_it_uses_only_what_was_known(self):
        model = {"schema": 1, "name": "r", "family": "recent_mean", "features": [], "horizon": 7, "season": 7,
                 "parameters": {}, "residuals": None}
        history = {n: n for n in range(1, 94)}
        self.assertEqual(90, ml_forecast.predict(model, 100, history)["value"])
        self.assertIsNone(ml_forecast.raw_forecast(model, 100, {**history, 90: None}))


class Command(Case):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ml_projects.main([str(self.folder), *map(str, args)])
        return code, out.getvalue() + err.getvalue()

    def test_add_and_show(self):
        days = self.folder / "new.json"
        days.write_text('{"2026-01-01": 1}', encoding="utf-8")
        self.assertEqual(0, self.run_main("add", "web-visits", days)[0])
        self.assertEqual(3, self.run_main()[0])
        self.assertEqual(2, self.run_main("add", "other", days)[0])

    def test_a_search_console_export(self):
        export = self.folder / "export"
        export.mkdir()
        (export / "Chart.csv").write_text("Date,Clicks,Impressions,CTR,Position\n2026-01-01,1,10,10%,5\n"
                                          "2026-01-02,0,7,0%,6\n", encoding="utf-8")
        meta = self.folder / "meta.json"
        meta.write_text(json.dumps({"project": "web", "kind": "synthetic", "period_start": "2026-01-01",
                                    "period_end": "2026-01-02", "collected_at": "2026-01-09T10:00:00+01:00"}),
                        encoding="utf-8")
        code, text = self.run_main("add", "web-visits", meta, export)
        self.assertEqual((0, {"2026-01-01": 10, "2026-01-02": 7}),
                         (code, ml_projects.read_days(self.folder, "web-visits")), text)
