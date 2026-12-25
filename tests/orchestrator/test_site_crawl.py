import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import site_crawl

ROOT = "https://www.example.test/"


def html(body, head=""):
    return f"<!doctype html><html lang='es'><head><title>T</title>{head}</head><body>{body}</body></html>"


def site(pages, robots="Sitemap: https://www.example.test/sitemap.xml", listed=("",), extra=None):
    """A `fetch` that answers from a dictionary and remembers what it was asked."""
    asked = []
    answers = {ROOT + "robots.txt": (200, {"content-type": "text/plain"}, robots),
               ROOT + "sitemap.xml": (200, {"content-type": "application/xml"},
                                      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                      + "".join(f"<url><loc>{ROOT}{p}</loc></url>" for p in listed) + "</urlset>"),
               "http://www.example.test/": (301, {"location": ROOT}, ""),
               "https://example.test/": (308, {"location": ROOT}, "")}
    answers.update({ROOT + path: (200, {"content-type": "text/html; charset=utf-8"}, text) for path, text in pages.items()})
    answers.update(extra or {})

    def fetch(url):
        asked.append(url)
        found = answers.get(url, (404, {"content-type": "text/html"}, "no"))
        if isinstance(found, Exception):
            raise found
        return found[0], found[1], found[2].encode(), 5
    fetch.asked = asked
    return fetch


def crawl(fetch, **options):
    return site_crawl.crawl(ROOT, pause=0, fetch=fetch, **options)


class Pages(unittest.TestCase):
    def test_reads_what_a_search_engine_reads(self):
        page = site_crawl.read_page(html(
            "<header><a href='/menu'>Menú</a></header><main><h1>Hola <b>clínica</b></h1><p>uno dos</p><p>tres</p>"
            "<a href='/a'>leer <img src='x' alt='esto'></a><img src='/b.png'><script>malo()</script></main>"
            "<footer>pie</footer>",
            "<meta name='robots' content='noindex'><meta name='description' content='D'><link rel='canonical' href='/c'>"
            "<meta property='og:title' content='O'><meta name='viewport' content='w'>"
            "<script type='application/ld+json'>{\"@type\": \"Thing\"}</script>"))
        self.assertEqual((page["title"], page["h1"], page["lang"], page["viewport"]), ("T", 1, "es", True))
        self.assertEqual((page["robots"], page["description"], page["canonical"]), (["noindex"], ["D"], ["/c"]))
        self.assertEqual(page["text"], "Hola clínica uno dos tres leer")
        self.assertEqual(page["images_without_alt"], ["/b.png"])
        self.assertEqual([(a["href"], a["text"], a["around"]) for a in page["anchors"]],
                         [("/menu", "Menú", True), ("/a", "leer esto", False)])
        self.assertEqual(json.loads(page["data"][0]), {"@type": "Thing"})
        self.assertEqual(page["social"], {"og:title": "O"})

    def test_a_drawing_or_an_open_tag_does_not_swallow_the_page(self):
        page = site_crawl.read_page(html("<svg><title>dibujo</title><path/></svg><svg/><p>uno<p>dos <br/><div>tres"))
        self.assertEqual((page["title"], page["text"]), ("T", "uno dos tres"))

    def test_tags_that_html_lets_you_leave_out(self):
        for text in ("<title>A</title><p>hola mundo", "<html><head><title>A</title><meta name=viewport><p>hola mundo"):
            page = site_crawl.read_page(text)
            self.assertEqual((page["title"], page["text"], page["words"]), ("A", "hola mundo", 2))


class Crawl(unittest.TestCase):
    def test_follows_links_and_sitemap_inside_the_site_only(self):
        fetch = site({"": html("<a href='/a#x'>a</a><a href='https://other.test/'>o</a><a href='mailto:x'>m</a>"
                               "<a href='/a?page=2'>v</a><a href='/old'>v</a>"), "a": html("A"), "b": html("B")},
                     listed=("", "b"), extra={ROOT + "old": (301, {"location": "/a"}, "")})
        result = crawl(fetch)
        self.assertEqual(set(result["pages"]), {"/", "/a", "/b", "/old"})
        self.assertEqual(result["pages"]["/old"]["to"], ROOT + "a")
        self.assertEqual(result["skipped"], [ROOT + "a?page=2"])
        self.assertEqual((result["left"], result["listed"]), (0, [ROOT, ROOT + "b"]))
        self.assertFalse([url for url in fetch.asked if "other.test" in url])
        self.assertEqual(len(fetch.asked), len(set(fetch.asked)) + 2)  # the home page, at the end of both probes

    def test_probes(self):
        probes = crawl(site({"": html("x")}))["probes"]
        self.assertEqual(probes["http"], [["http://www.example.test/", 301], [ROOT, 200]])
        self.assertEqual(probes["other_name"][0], ["https://example.test/", 308])
        self.assertEqual(probes["missing"][-1][1], 404)

    def test_a_redirect_out_or_in_circles_is_written_down_and_not_followed(self):
        fetch = site({"": html("x")}, extra={"http://www.example.test/": (302, {"location": "https://other.test/"}, ""),
                                             "https://example.test/": (301, {"location": "https://example.test/"}, "")})
        probes = crawl(fetch)["probes"]
        self.assertEqual(probes["http"][-1], ["https://other.test/", "outside"])
        self.assertEqual(probes["other_name"][-1][1], "loop")
        self.assertNotIn("https://other.test/", fetch.asked)

    def test_obeys_robots(self):
        fetch = site({"": html("<a href='/private/x'>x</a>"), "private/x": html("no")},
                     robots="User-agent: *\nDisallow: /private/")
        self.assertEqual(crawl(fetch)["pages"]["/private/x"], {"status": "robots"})
        self.assertNotIn(ROOT + "private/x", fetch.asked)

    def test_stops_when_robots_cannot_be_read(self):
        for answer in (site_crawl.Unreachable("TimeoutError"), (503, {}, "")):
            with self.assertRaises(site_crawl.Unreachable):
                crawl(site({}, extra={ROOT + "robots.txt": answer}))

    def test_a_page_that_does_not_answer_is_not_a_missing_page(self):
        fetch = site({"": html("<a href='/slow'>x</a>")}, extra={ROOT + "slow": site_crawl.Unreachable("TimeoutError")})
        self.assertEqual(crawl(fetch)["pages"]["/slow"], {"status": "TimeoutError"})

    def test_a_badly_written_address_does_not_stop_the_crawl(self):
        fetch = site({"": html("<a href='http://[x'>x</a><a href='/a'>a</a>"), "a": html("A")}, listed=("", "a"),
                     extra={"https://example.test/": (301, {"location": "http://[x"}, ""),
                            ROOT + "a": (301, {"location": "http://[y"}, "")})
        result = crawl(fetch)
        self.assertEqual(set(result["pages"]), {"/", "/a"})
        self.assertEqual(result["probes"]["other_name"][-1][1], "outside")

    def test_a_repeated_header_keeps_all_its_values(self):
        import http.client
        import io
        headers = http.client.parse_headers(io.BytesIO(b"X-Robots-Tag: noindex\r\nX-Robots-Tag: otherbot: nofollow\r\n\r\n"))
        answer = mock.MagicMock(status=200, headers=headers)
        answer.__enter__.return_value = answer
        answer.read.return_value = b""
        with mock.patch.object(site_crawl._OPENER, "open", return_value=answer):
            self.assertEqual(site_crawl.get(ROOT)[1]["x-robots-tag"], "noindex, otherbot: nofollow")

    def test_limit_leaves_the_rest_counted(self):
        fetch = site({"": html("".join(f"<a href='/{n}'>x</a>" for n in range(5)))})
        self.assertEqual((crawl(fetch, most=2)["left"], len(crawl(fetch, most=2)["pages"])), (4, 2))

    def test_reads_the_sitemaps_of_an_index_but_not_a_dangerous_one(self):
        index = f"<sitemapindex><sitemap><loc>{ROOT}one.xml</loc></sitemap><sitemap><loc>https://other.test/s.xml</loc></sitemap></sitemapindex>"
        one = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{ROOT}a</loc></url></urlset>'
        self.assertEqual(crawl(site({"": html("x"), "a": html("A")}, extra={
            ROOT + "sitemap.xml": (200, {}, index), ROOT + "one.xml": (200, {}, one)}))["listed"], [ROOT + "a"])
        self.assertEqual(crawl(site({"": html("x")}, extra={
            ROOT + "sitemap.xml": (200, {}, "<!DOCTYPE x>" + one)}))["listed"], [])

    def test_refuses_addresses_that_are_not_a_public_site(self):
        for address in ("http://www.example.test/", "https://127.0.0.1/", "https://[::1]/", "https://localhost/",
                        "https://box.internal/", "https://www.example.test:8443/", "https://www.example.test/path"):
            with self.subTest(address), self.assertRaises(ValueError):
                site_crawl.crawl(address, pause=0, fetch=site({}))

    def test_command_writes_the_snapshot_or_says_why_not(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("builtins.print"):
            target = Path(folder, "s.json")
            with mock.patch.object(site_crawl, "crawl", return_value={"pages": {}, "left": 0}):
                self.assertEqual(site_crawl.main([ROOT, str(target)]), 0)
            self.assertEqual(json.loads(target.read_text()), {"pages": {}, "left": 0})
            with mock.patch.object(site_crawl, "crawl", side_effect=site_crawl.Unreachable("x")):
                self.assertEqual(site_crawl.main([ROOT, str(target)]), 2)


if __name__ == "__main__":
    unittest.main()
