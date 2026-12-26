import copy
import datetime
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import seo_expert, site_crawl

ROOT = "https://www.example.test/"
TODAY = datetime.date(2026, 12, 25)
CATALOG = seo_expert.load()
TEXT = {name: " ".join(f"{name}{n}" for n in range(120)) for name in ("home", "uno", "dos")}


def page(name, links, head="", title=None, text=None):
    path = "" if name == "home" else name
    return (f"<html lang='es'><head><title>{title or name}</title><meta name='description' content='sobre {name}'>"
            f"<meta name='viewport' content='width=device-width'><link rel='canonical' href='{ROOT}{path}'>"
            f"<meta property='og:title' content='t'><meta property='og:image' content='i'>{head}</head><body><h1>{name}</h1>"
            f"<p>{text or TEXT[name]}</p>" + "".join(f"<a href='/{to}'>{words}</a>" for to, words in links)
            + "</body></html>")


ARTICLE = ("<script type='application/ld+json'>" + json.dumps({
    "@context": "https://schema.org", "@type": "BlogPosting", "headline": "h", "author": {"@type": "Person", "name": "A"},
    "datePublished": "2026-12-01", "image": "i"}) + "</script>")


def snapshot(**changes):
    """A healthy site of three pages; `changes` replaces pages (html), robots or dates, or adds whole answers."""
    pages = {"": page("home", [("uno", "la página uno")]), "uno": page("uno", [("dos", "la página dos")], ARTICLE),
             "dos": page("dos", [("", "la portada")])}
    pages.update(changes.get("pages", {}))
    dates = changes.get("dates", {"": "2026-12-01", "uno": "2026-12-02", "dos": "2026-12-03"})
    answers = {"http://www.example.test/": (301, {"location": ROOT}, ""), "https://example.test/": (301, {"location": ROOT}, ""),
               ROOT + "robots.txt": (200, {}, changes.get("robots", f"Sitemap: {ROOT}sitemap.xml")),
               ROOT + "sitemap.xml": (200, {}, '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
                   f"<url><loc>{(ROOT + p).rstrip('/')}</loc>" + (f"<lastmod>{d}</lastmod>" if d else "") + "</url>"
                   for p, d in dates.items()) + "</urlset>")}
    answers.update({ROOT + p: (200, {"content-type": "text/html"}, text) for p, text in pages.items()})
    answers.update(changes.get("answers", {}))

    def fetch(url):
        status, headers, body = answers.get(url, (404, {}, ""))
        return status, headers, body.encode(), 1
    return site_crawl.crawl(ROOT, pause=0, fetch=fetch, now=datetime.datetime(2026, 12, 25, tzinfo=datetime.timezone.utc))


def result(name, snap=None, **options):
    report = seo_expert.audit(snap or snapshot(), today=TODAY, catalog=CATALOG, **options)
    return next(r for r in report["levers"] if r["id"] == name)


def review(**entry):
    return {"schema": 1, "address": ROOT, "date": "2026-12-25", "entries": [
        {"lever": "authority.links", "status": "improve", "seen": ["Solo un enlace: https://dir.test/x"],
         "action": "Pedir dos", "impact": None, "effort": None, **entry}]}


class Catalogue(unittest.TestCase):
    def test_every_lever_has_who_checks_it(self):
        by = {kind: {l["id"] for l in CATALOG["levers"] if l["by"] == kind} for kind in seo_expert.READERS}
        self.assertEqual(by["crawl"], set(seo_expert.CRAWL))
        self.assertEqual(by["search"], set(seo_expert.SEARCH))
        self.assertGreater(len(by["session"]), 20)

    def test_refuses_a_lever_without_source(self):
        bad = copy.deepcopy(CATALOG)
        bad["levers"][0]["source"]["url"] = "me lo han dicho"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "l.json")
            path.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "lever_source"):
                seo_expert.load(path)


class Crawled(unittest.TestCase):
    def test_a_healthy_site_has_nothing_to_improve(self):
        report = seo_expert.audit(snapshot(), today=TODAY, catalog=CATALOG)
        self.assertEqual({r["id"]: r["seen"] for r in report["levers"] if r["by"] == "crawl" and r["status"] == "improve"}, {})
        self.assertEqual({r["id"] for r in report["levers"] if r["by"] == "crawl" and r["status"] == "unknown"}, set())
        self.assertEqual(result("page.languages")["status"], "not_applicable")

    def broken(self, name, expected, **changes):
        found = result(name, snapshot(**changes))
        self.assertEqual(found["status"], "improve", found)
        self.assertIn(expected, " ".join(found["seen"]))

    def test_each_fault_is_found(self):
        uno = [("dos", "la página dos")]
        old = ARTICLE.replace("2026-12-01", "2025-06-01")
        cases = [
            ("crawl.indexable", "/uno", {"pages": {"uno": page("uno", uno, "<meta name='robots' content='noindex'>")}}),
            ("crawl.indexable", "robots.txt", {"robots": "User-agent: Googlebot\nDisallow: /uno\n"}),
            ("crawl.status", "/roto responde 404, enlazada desde /uno", {"pages": {"uno": page("uno", uno + [("roto", "x y")])}}),
            ("crawl.redirects", "temporal", {"answers": {"https://example.test/": (302, {"location": ROOT}, "")}}),
            ("crawl.redirects", "acaba en http://", {"answers": {"http://www.example.test/": (200, {}, "")}}),
            ("crawl.missing", "responde 200", {"answers": {ROOT[:-1] + site_crawl.MISSING: (200, {}, "")}}),
            ("crawl.canonical", "/uno", {"pages": {"uno": page("uno", uno).replace("rel='canonical'", "rel='x'")}}),
            ("crawl.sitemap", "/dos not listed", {"dates": {"": "2026-12-01", "uno": "2026-12-02"}}),
            ("crawl.sitemap", "robots.txt no lo cita", {"robots": ""}),
            ("crawl.lastmod", "1 de 3 páginas sin fecha: /uno", {"dates": {"": "2026-12-01", "uno": "", "dos": "2026-12-02"}}),
            ("crawl.rendering", "/uno", {"pages": {"uno": page("uno", uno, text="cargando")}}),
            ("links.orphans", "/uno no recibe", {"pages": {"": page("home", [("dos", "la dos")])}}),
            ("links.context", "/uno solo recibe", {"pages": {"": page("home", []).replace(
                "</body>", "<nav><a href='/uno'>uno</a></nav></body>")}}),
            ("links.anchors", "«Leer más →» lleva a /uno", {"pages": {"": page("home", [("uno", "Leer más →")])}}),
            ("page.title", "repeats", {"pages": {"uno": page("uno", uno, title="dos")}}),
            ("page.images", "/i.png", {"pages": {"uno": page("uno", uno, text=TEXT["uno"] + "<img src='/i.png'>")}}),
            ("page.structured", "sin author", {"pages": {"uno": page("uno", uno, ARTICLE.replace('"author"', '"x"'))}}),
            ("page.structured", "no válido", {"pages": {"uno": page("uno", uno, "<script type='application/ld+json'>{</script>")}}),
            ("page.snippet", "/uno", {"pages": {"uno": page("uno", uno, "<meta name='robots' content='max-snippet: 0'>")}}),
            ("page.social", "/uno", {"pages": {"uno": page("uno", uno).replace("og:image", "x")}}),
            ("page.mobile", "/uno", {"pages": {"uno": page("uno", uno).replace("viewport", "x")}}),
            ("content.duplicates", "/dos y /uno", {"pages": {"uno": page("uno", uno, text=TEXT["dos"])}}),
            ("content.fresh", "2025-06-01", {"pages": {"uno": page("uno", uno, old)}}),
            ("ai.crawlers", "OAI-SearchBot", {"robots": "User-agent: OAI-SearchBot\nDisallow: /\n"}),
        ]
        for name, expected, changes in cases:
            with self.subTest(name, expected=expected):
                self.broken(name, expected, **changes)

    def test_a_page_hidden_on_purpose_is_not_a_fault(self):
        legal = page("uno", [], "<meta name='robots' content='noindex'>")
        snap = snapshot(pages={"": page("home", [("uno", "la uno"), ("dos", "la dos")]), "uno": legal},
                        dates={"": "2026-12-01", "dos": "2026-12-02"})
        self.assertEqual(result("crawl.indexable", snap)["status"], "good")
        self.assertEqual(result("crawl.sitemap", snap)["status"], "good")

    def test_a_closed_site_is_said_even_if_nothing_could_be_read(self):
        report = seo_expert.audit(snapshot(robots="User-agent: *\nDisallow: /"), today=TODAY)
        self.assertEqual(report["pages"], 0)
        self.assertEqual([a["id"] for a in report["actions"]], ["crawl.indexable"])
        everything = {name: page(name or "home", [("", "la portada")], "<meta name='robots' content='noindex'>")
                      for name in ("", "uno", "dos")}
        found = result("crawl.indexable", snapshot(pages=everything, dates={}))
        self.assertEqual((found["status"], found["seen"]), ("improve", ["/ hidden by noindex"]))
        hidden = {"": page("home", [("uno", "la uno")]), "uno": page("uno", [], "<meta name='robots' content='noindex'>")}
        self.assertEqual(result("crawl.indexable", snapshot(pages=hidden, dates={}))["status"], "unknown")

    def test_accents_are_one_address_however_they_are_written(self):
        snap = snapshot(pages={"": page("home", [("uno", "la uno"), ("dise\u00f1o", "el diseño")]),
                               "dise%C3%B1o": page("diseño", [("uno", "la uno")], text=TEXT["home"][::-1])},
                        dates={"": "2026-12-01", "uno": "2026-12-02", "dos": "2026-12-03", "dise\u00f1o": "2026-12-04"})
        self.assertIn("/dise%C3%B1o", snap["pages"])
        for name in ("crawl.canonical", "crawl.sitemap", "links.orphans", "crawl.status"):
            self.assertEqual(result(name, snap)["seen"], [], name)

    def test_a_link_through_a_redirect_counts_and_an_island_does_not(self):
        moved = {"answers": {ROOT + "vieja": (301, {"location": "/uno"}, "")}}
        self.assertEqual(result("links.orphans", snapshot(
            pages={"": page("home", [("vieja", "la uno")])}, **moved))["status"], "good")
        island = snapshot(pages={"": page("home", []), "dos": page("dos", [("uno", "la uno")])})
        self.assertIn("/uno no se alcanza desde la portada", result("links.orphans", island)["seen"])

    def test_a_badly_written_link_is_not_a_crash(self):
        snap = snapshot(pages={"": page("home", [("uno", "la uno")]).replace("</body>", "<a href='http://[x'>m</a></body>")})
        self.assertEqual(result("crawl.status", snap)["status"], "good")

    def test_articles_with_the_same_picture(self):
        texts = {n: " ".join(f"{n}{i}" for i in range(80)) for n in ("a", "b", "c")}
        snap = snapshot(pages={n: page(n, [], ARTICLE, text=t) for n, t in texts.items()} | {
            "": page("home", [(n, f"la {n}") for n in texts])})
        self.assertIn("4 artículos comparten la imagen", result("page.social", snap)["seen"][0])

    def test_a_list_that_summarises_other_pages_is_not_a_copy(self):
        snap = snapshot(pages={"dos": page("dos", [("", "la portada")], text=TEXT["dos"] * 2 + " " + TEXT["uno"][:500])})
        self.assertEqual(result("content.duplicates", snap)["status"], "good")

    def test_what_was_not_read_is_unknown_and_not_good(self):
        snap = snapshot()
        snap["left"] = 3
        self.assertEqual(result("crawl.status", snap)["status"], "unknown")
        self.assertEqual(result("links.orphans", snap)["status"], "unknown")
        snap["pages"]["/uno"] = {"status": "TimeoutError"}
        self.assertIn("TimeoutError", result("crawl.status", snap)["seen"][0])
        snap["pages"] = {}
        self.assertEqual({r["status"] for r in seo_expert.audit(snap, today=TODAY)["levers"]}, {"unknown"})


def dataset(table, rows, limits=()):
    return {"kind": "synthetic", "project": "demo", "limits": list(limits), "values": [
        {"metric": m, "value": v, "by": {table: key}} for key, *numbers in rows
        for m, v in zip(("clicks", "impressions", "position"), numbers)]}


class Searched(unittest.TestCase):
    def test_pages_seen_without_clicks_and_never_seen(self):
        data = {"page": dataset("page", [(ROOT, 9, 200, 3.0), (ROOT + "uno", 0, 400, 6.0)])}
        self.assertIn("/uno: 400 impresiones", result("search.no_clicks", search=data)["seen"][0])
        self.assertEqual(result("search.invisible", search=data)["seen"], ["/dos no salió ni una vez"])
        data["page"]["limits"] = ["row_limit_reached"]
        self.assertEqual(result("search.invisible", search=data)["status"], "unknown")

    def test_the_other_names_of_the_domain_do_not_hide_a_page(self):
        rows = [(ROOT, 9, 200, 3.0), (ROOT + "uno", 0, 40, 6.0), (ROOT + "dos", 1, 5, 9.0), ("http://example.test/uno", 0, 0, None)]
        self.assertEqual(result("search.invisible", search={"page": dataset("page", rows)})["status"], "good")
        self.assertEqual(result("search.invisible", search={"page": dataset("page", rows[3:])})["status"], "unknown")

    def test_only_periods_of_the_same_length_are_compared(self):
        def total(start, end, shown):
            return {"total": {"source": "gsc-export", "surface": "file", "timezone": "America/Los_Angeles",
                              "project": "demo", "kind": "synthetic", "period_start": start, "period_end": end,
                              "collected_at": "2026-12-24T10:00:00+01:00", "complete": True, "limits": [], "values": [
                                  contract.value("clicks", 3), contract.value("impressions", shown)]}}
        contract = seo_expert.data_contract
        now, before = total("2026-12-08", "2026-12-14", 100), total("2026-12-01", "2026-12-07", 400)
        found = result("search.trend", search=now, before=before)
        self.assertEqual((found["status"], found["seen"]), ("improve", ["impresiones de 400 a 100, clics de 3 a 3"]))
        with self.assertRaisesRegex(ValueError, "not_comparable_length"):
            result("search.trend", search=now, before=total("2026-11-01", "2026-11-28", 400))

    def test_searches_near_the_first_page(self):
        data = {"query": dataset("query", [("marketing dental", 0, 300, 12.0), ("otra", 5, 300, 2.0)])}
        found = result("search.near", search=data)
        self.assertEqual(found["seen"], ["«marketing dental»: 300 impresiones en la posición 12.0"])
        self.assertEqual(result("search.no_clicks", search=data)["status"], "unknown")

    def test_a_site_far_from_the_first_page_is_not_doing_well(self):
        data = {"query": dataset("query", [("marketing dental", 0, 300, 90.0), ("marca", 1, 4, 1.0)]),
                "page": dataset("page", [(ROOT, 0, 300, 76.0)])}
        for name in ("search.near", "search.no_clicks"):
            self.assertEqual(result(name, search=data)["status"], "not_applicable")
        data = {"query": dataset("query", [("marca", 90, 300, 1.0)])}
        self.assertEqual(result("search.near", search=data)["status"], "good")

    def test_without_the_export_nothing_is_said(self):
        for name in seo_expert.SEARCH:
            self.assertEqual(result(name)["status"], "unknown")


class Judged(unittest.TestCase):
    def test_a_judgement_enters_the_order(self):
        found = result("authority.links", review=review(impact=2, effort=1))
        self.assertEqual((found["status"], found["impact"], found["effort"], found["action"]), ("improve", 2, 1, "Pedir dos"))

    def test_the_address_of_a_law_is_not_a_phone_number(self):
        law = "RD 1277/2003, art. 6.2 https://www.boe.es/buscar/act.php?id=BOE-A-2003-19572"
        self.assertEqual(result("authority.links", review=review(seen=[law]))["seen"], [law])

    def test_a_judgement_without_proof_or_out_of_place_is_refused(self):
        for entry, code in (({"seen": []}, "review_without_proof"), ({"status": "good", "seen": [" "]}, "review_seen"),
                            ({"action": None}, "review_without_action"), ({"lever": "page.title"}, "measured_not_judged"),
                            ({"lever": "nada"}, "review_lever"), ({"impact": 9}, "review_numbers"),
                            ({"seen": ["escribir a ana@example.test"]}, "review_private"),
                            ({"seen": ["https://x.test/?a=ana@example.test"]}, "review_private")):
            with self.subTest(code), self.assertRaisesRegex(ValueError, code):
                seo_expert.audit(snapshot(), review=review(**entry), today=TODAY)
        other = review() | {"address": "https://other.test/"}
        with self.assertRaisesRegex(ValueError, "another_site"):
            seo_expert.audit(snapshot(), review=other, today=TODAY)

    def test_the_empty_template_is_valid_and_says_nothing(self):
        report = seo_expert.audit(snapshot(), review=seo_expert.template(CATALOG["levers"], ROOT, TODAY), today=TODAY)
        self.assertEqual({r["status"] for r in report["levers"] if r["by"] == "session"}, {"unknown"})


class News(unittest.TestCase):
    def news(self, read_at=TODAY, changes=()):
        return {"schema": 1, "changes": list(changes),
                "sources": [{"url": w["url"], "read_at": read_at.isoformat()} for w in CATALOG["watch"]]}

    def test_without_this_weeks_reading_the_report_says_so(self):
        for news in (None, self.news(TODAY - datetime.timedelta(8))):
            report = seo_expert.audit(snapshot(), today=TODAY, catalog=CATALOG, news=news)
            self.assertEqual(len(report["news"]["stale"]), len(CATALOG["watch"]))
            self.assertIn("No des por actuales", seo_expert.markdown(report))

    def test_a_week_old_is_current_and_one_source_missing_is_named(self):
        news = self.news(TODAY - datetime.timedelta(7))
        self.assertEqual(seo_expert.audit(snapshot(), today=TODAY, news=news)["news"]["stale"], [])
        news["sources"].pop()
        self.assertEqual(seo_expert.audit(snapshot(), today=TODAY, news=news)["news"]["stale"],
                         [CATALOG["watch"][-1]["name"]])

    def test_recent_changes_are_shown_and_old_ones_are_not(self):
        change = {"title": "Cambio reciente", "url": "https://example.com/a", "effect": "Revisar."}
        news = self.news(changes=[dict(change, date=TODAY.isoformat()),
                                  dict(change, title="Cambio viejo", date=(TODAY - datetime.timedelta(60)).isoformat())])
        text = seo_expert.markdown(seo_expert.audit(snapshot(), today=TODAY, news=news))
        self.assertIn("Cambio reciente", text)
        self.assertNotIn("Cambio viejo", text)
        self.assertNotIn("No des por actuales", text)

    def test_a_reading_from_the_future_or_without_address_is_refused(self):
        for news in (self.news(TODAY + datetime.timedelta(3)),
                     self.news(changes=[{"date": TODAY.isoformat(), "title": "x", "url": "nada", "effect": "x"}])):
            with self.assertRaises(ValueError):
                seo_expert.audit(snapshot(), today=TODAY, news=news)


class Report(unittest.TestCase):
    def test_what_keeps_a_page_out_of_google_goes_first(self):
        snap = snapshot(pages={"uno": page("uno", [("dos", "Aquí")], "<meta name='robots' content='noindex'>")})
        report = seo_expert.audit(snap, review=review(impact=5, effort=1), today=TODAY)
        self.assertEqual([a["id"] for a in report["actions"]][:2], ["crawl.indexable", "authority.links"])

    def test_change_since_the_last_time(self):
        before = seo_expert.audit(snapshot(robots=""), today=TODAY)
        now = seo_expert.audit(snapshot(), previous=before, today=TODAY)
        self.assertEqual(now["change"]["levers"], [{"id": "crawl.sitemap", "before": "improve", "now": "good"}])
        self.assertIn("de por mejorar a bien", seo_expert.markdown(now))

    def test_the_text_for_a_person(self):
        text = seo_expert.markdown(seo_expert.audit(snapshot(), review=review(), today=TODAY))
        self.assertIn("**Otras webs enlazan a esta.** Pedir dos *(lo hace el propietario)*", text)
        self.assertIn("nadie lo ha mirado", text)
        self.assertIn("llms.txt", text)

    def test_command(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("builtins.print"):
            snap, out = Path(folder, "s.json"), Path(folder, "r.json")
            snap.write_text(json.dumps(snapshot()))
            self.assertEqual(seo_expert.main([str(snap), "--json", str(out)]), 0)
            self.assertEqual(seo_expert.main([str(snap), "--previous", str(out)]), 0)
            self.assertEqual(seo_expert.main([str(out)]), 2)
            self.assertEqual(seo_expert.main([]), 2)
            self.assertEqual(seo_expert.main(["--template"]), 0)


if __name__ == "__main__":
    unittest.main()
