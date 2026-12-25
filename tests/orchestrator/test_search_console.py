import contextlib
import datetime
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from orchestrator import data_contract, search_console as gsc

META = {"project": "demo-shop", "kind": "synthetic", "period_start": "2026-11-01", "period_end": "2026-11-28",
        "collected_at": "2026-12-05T10:00:00+01:00"}
HEAD = "Clicks,Impressions,CTR,Position"
CABECERA = "Clics,Impresiones,CTR,Posición"


def row(key, clicks, impressions, position):
    ctr = 100 * clicks / impressions if impressions else 0
    return f"{key},{clicks},{impressions},{ctr:.2f}%,{position}"


def days(start="2026-11-01", count=28, clicks=2, impressions=50, position=10):
    first = datetime.date.fromisoformat(start)
    return "\n".join([f"Date,{HEAD}"] + [row(first + datetime.timedelta(n), clicks, impressions, position)
                                         for n in range(count)])


FILES = {
    "Chart.csv": days(),
    "Queries.csv": "\n".join([f"Top queries,{HEAD}", row("red shoes", 10, 400, 9.5), row("blue shoes", 20, 300, 3),
                              row("green shoes", 0, 500, 15.25), row("rare shoes", 0, 5, 12)]),
    "Pages.csv": "\n".join([f"Top pages,{HEAD}", row("https://example.com/", 40, 1000, 8)]),
    "Filters.csv": "Filter,Value\nSearch type,Web\nDate,Last 28 days",
}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.count = Path(folder.name), 0

    def export(self, **files):
        """The standard export with some files replaced; None removes one."""
        self.count += 1
        folder = self.root / str(self.count)
        folder.mkdir()
        for name, text in {**FILES, **{f"{k}.csv": v for k, v in files.items()}}.items():
            if text is not None:
                (folder / name).write_text(text, encoding="utf-8")
        return folder

    def refused(self, code, meta=META, **files):
        with self.assertRaisesRegex(ValueError, f"^{code}$"):
            gsc.build(meta, self.export(**files))


class Import(Base):
    def test_totals_come_from_the_days(self):
        built = gsc.build(META, self.export())
        self.assertEqual(data_contract.totals(built["total"]),
                         {"clicks": 56, "impressions": 1400, "ctr": 0.04, "position": 10})
        self.assertTrue(built["total"]["complete"])
        self.assertEqual(built["query"]["limits"], ["rare_queries_omitted"])
        self.assertEqual(built["total"]["timezone"], "America/Los_Angeles")

    def test_position_is_weighted_by_impressions(self):
        text = "\n".join([f"Date,{HEAD}", row("2026-11-01", 0, 100, 10), row("2026-11-02", 0, 300, 2),
                          row("2026-11-03", 0, 0, 0)])
        built = gsc.build({**META, "period_end": "2026-11-03"}, self.export(Chart=text))
        self.assertEqual(data_contract.totals(built["total"])["position"], 4)

    def test_spanish_zip_with_decimal_commas(self):
        path = self.root / "export.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Consultas.csv", f'\ufeffConsultas principales,{CABECERA}\nzapatos,1,8,"12,5%","9,25"\n')
            archive.writestr("Filtros.csv", "Filtro,Valor\nTipo de búsqueda,Web\n")
        built = gsc.build(META, path)
        self.assertEqual(built["query"]["values"][3]["value"], 9.25)
        self.assertNotIn("total", built)
        self.assertIsNone(gsc.report(built)["totals"])

    def test_a_missing_day_leaves_the_totals_unknown(self):
        built = gsc.build(META, self.export(Chart=days(count=27)))
        self.assertEqual(data_contract.totals(built["total"]), {"clicks": None, "impressions": None})
        self.assertEqual(built["total"]["limits"], ["days_missing"])

    def test_limits_are_declared(self):
        many = "\n".join([f"Top queries,{HEAD}"] + [row(f"q{n}", 0, 1, 5) for n in range(1000)])
        self.assertIn("row_limit_reached", gsc.build(META, self.export(Queries=many))["query"]["limits"])
        built = gsc.build(META, self.export(Filters="Filter,Value\nSearch type,Web\nQuery,+shoes"))
        self.assertEqual(built["total"]["limits"], ["filtered_export"])
        self.assertEqual(gsc.build(META, self.export(Filters=None))["total"]["limits"], ["filters_unknown"])
        recent = {**META, "collected_at": "2026-11-30T10:00:00+01:00"}
        self.assertEqual(gsc.build(recent, self.export())["total"]["limits"], ["last_days_may_change"])

    def test_contact_data_is_removed_and_counted(self):
        text = "\n".join([f"Top queries,{HEAD}", row("shoes", 1, 10, 5), row("ana@example.com", 1, 10, 5),
                          row("612345678", 1, 10, 5)])
        built = gsc.build(META, self.export(Queries=text))
        self.assertIn("rows_removed_for_privacy: 2", built["query"]["limits"])
        self.assertNotIn("ana@", json.dumps(built))

    def test_a_real_export_in_spanish(self):
        # Shapes seen in an export of 25/12/2026; the numbers here are invented.
        chart = days().replace("Date,", "Fecha,").replace(HEAD, CABECERA).replace("2026-11-02,2,50,4.00%,10", "2026-11-02,0,0,,")
        built = gsc.build(META, self.export(Chart=chart, Filters="Filtrar,Valor\nTipo de búsqueda,Web (basada en texto)\n"
                                            "Fecha,Últimos 28 días", Look=f"Aparición en búsquedas,{CABECERA}"))
        self.assertEqual(built["total"]["limits"], [])
        self.assertEqual(data_contract.totals(built["total"])["impressions"], 27 * 50)
        self.refused("unexpected_ctr", Chart=chart.replace("2026-11-02,0,0,,", "2026-11-02,0,5,,"))

    def test_refuses_instead_of_guessing(self):
        def query(text):
            return f"Top queries,{HEAD}\n{text}"
        self.refused("unexpected_header", Queries="Top queries,Clicks\nshoes,1")
        self.refused("unexpected_header", Queries="<html>")
        self.refused("uneven_rows", Queries=query("shoes,1"))
        self.refused("unexpected_count", Queries=query('shoes,"1,234",5000,24.68%,5'))
        self.refused("unexpected_count", Queries=query("shoes,-1,10,0%,5"))
        self.refused("ctr_does_not_match", Queries=query("shoes,1,10,50%,5"))
        self.refused("unexpected_ctr", Queries=query("shoes,1,10,0.1,5"))
        self.refused("more_clicks_than_impressions", Queries=query("shoes,11,10,110%,5"))
        self.refused("unexpected_position", Queries=query("shoes,1,10,10%,0"))
        self.refused("value_repeated", Queries=query("shoes,1,10,10%,5\nshoes,1,10,10%,5"))
        self.refused("repeated_table", Other=FILES["Queries.csv"])
        self.refused("only_web_search", Filters="Filter,Value\nSearch type,Image")
        self.refused("day_outside_the_period", Chart=days(start="2026-10-31"))
        self.refused("repeated_day", Chart=days() + "\n" + row("2026-11-01", 0, 1, 1))
        self.refused("empty_table", Queries="")

    def test_meta(self):
        with self.assertRaisesRegex(ValueError, "^real_data_not_authorized$"):
            gsc.build({**META, "kind": "real"}, self.export(), {gsc.CONNECTOR: {"authorization": None}})
        self.refused("meta_kind", meta={**META, "kind": "estimated"})
        self.refused("meta_keys", meta={})
        self.refused("meta_period", meta={**META, "period_end": "2026-10-01"})
        self.refused("dataset_project", meta={**META, "project": "Demo Shop"})
        allowed = {gsc.CONNECTOR: {"authorization": "ref"}}
        self.assertEqual(gsc.build({**META, "kind": "real"}, self.export(), allowed)["total"]["kind"], "real")


class Report(Base):
    def test_opportunities_need_enough_data(self):
        result = gsc.report(gsc.build(META, self.export()))
        self.assertEqual([q["query"] for q in result["near_first_page"]], ["green shoes", "red shoes"])
        self.assertEqual(result["queries_with_too_little_data"], 1)
        self.assertAlmostEqual(result["clicks_with_known_query"], 30 / 56)
        self.assertEqual(result["kind"], "synthetic")

    def test_change_against_the_previous_period(self):
        before = {**META, "period_start": "2026-10-04", "period_end": "2026-10-31"}
        previous = gsc.build(before, self.export(Chart=days(start="2026-10-04", clicks=1)))
        result = gsc.report(gsc.build(META, self.export()), previous)
        self.assertEqual(result["change"]["clicks"], {"before": 28, "after": 56, "change": 28, "relative": 1.0})
        with self.assertRaisesRegex(ValueError, "not_comparable_length"):
            shorter = gsc.build({**before, "period_start": "2026-10-05"},
                                self.export(Chart=days(start="2026-10-05", count=27)))
            gsc.report(gsc.build(META, self.export()), shorter)


class Cli(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gsc.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_cli(self):
        meta = self.root / "meta.json"
        meta.write_text(json.dumps(META))
        code, out, _ = self.run_cli(meta, self.export())
        self.assertEqual((code, json.loads(out)["totals"]["clicks"]), (0, 56))
        code, out, _ = self.run_cli(meta, self.export(), "--datasets")
        self.assertEqual(sorted(json.loads(out)), ["page", "query", "total"])
        code, out, err = self.run_cli(meta, self.export(Queries="SENTINEL,x"))
        self.assertEqual((code, out, err), (2, "", "search console refused: unexpected_header\n"))
        (self.root / "bad.zip").write_text("SENTINEL")
        self.assertEqual(self.run_cli(meta, self.root / "bad.zip")[0], 2)
        self.assertEqual(self.run_cli(meta, self.root / "missing.zip")[0], 2)


if __name__ == "__main__":
    unittest.main()
