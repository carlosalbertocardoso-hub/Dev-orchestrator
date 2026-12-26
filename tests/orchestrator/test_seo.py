import os
import unittest

from orchestrator import browser, seo

ROOT = "https://a.test/"
LD = '{"@context": "https://schema.org", "@type": "WebPage"}'
MAP = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">%s</urlset>'


def page(**changes):
    return {"title": "Inicio", "base": False, "robots": [], "description": ["Una"], "canonical": [ROOT], "languages": [],
            "h1": 1, "data": [LD], "links": ["/dos.html", "#x", "mailto:x@a.test", "https://other.test/"], **changes}


def second(**changes):
    return page(**{"title": "Dos", "description": ["Otra"], "canonical": [ROOT + "dos.html"], "links": ["./", "a.pdf"],
                   **changes})


def sitemap(*urls):
    return (MAP % "".join(f"<url><loc>{u}</loc></url>" for u in urls)).encode()


def judge(first=None, other=None, files=None, answers=None, private=()):
    pages = {"/index.html": first or page(), "/dos.html": other or second()}
    site = {"/index.html": b"", "/dos.html": b"", "/a.pdf": b"", "/sitemap.xml": sitemap(ROOT, ROOT + "dos.html"),
            **(files or {})}
    if answers is None:
        answers = {url: {"status": 200, "headers": {}} for url in (ROOT, ROOT + "dos.html")}
    result = seo.judge(pages, {k: v for k, v in site.items() if v is not None}, ROOT, answers, private)
    return {c["id"]: c["status"] for c in result["checks"]}, result["details"]


class JudgeTest(unittest.TestCase):
    def expect(self, expected, **arguments):
        statuses, details = judge(**arguments)
        self.assertEqual({k: v for k, v in statuses.items() if v != "pass"}, expected, details)

    def test_good_site(self):
        self.expect({})
        self.assertEqual(judge(), judge())

    def test_the_root_with_or_without_its_slash_is_the_same_page(self):
        bare = ROOT.rstrip("/")
        self.expect({}, first=page(canonical=[bare]), files={"/sitemap.xml": sitemap(bare, ROOT + "dos.html")})

    def test_an_address_without_html_is_the_one_that_answered(self):
        pages = {"/index.html": page(links=["/dos"]), "/dos/index.html": second(canonical=[ROOT + "dos"], links=["/"])}
        files = {**dict.fromkeys(pages, b""), "/sitemap.xml": sitemap(ROOT, ROOT + "dos")}
        for name, expected in (("dos", set()), ("dos/", {"seo.canonical", "seo.links", "seo.sitemap"})):
            answers = {url: {"status": 200, "headers": {}} for url in (ROOT, ROOT + name)}
            result = seo.judge(pages, files, ROOT, answers)
            self.assertEqual({c["id"] for c in result["checks"] if c["status"] != "pass"}, expected, result["details"])

    def test_one_problem_at_a_time(self):
        hidden = {"seo.indexable": "fail", "seo.sitemap": "fail"}
        cases = [
            ({"other": second(robots=["NOINDEX, follow"])}, hidden), ({"other": second(robots=["none"])}, hidden),
            ({"files": {"/robots.txt": b"User-agent: *\nDisallow: /dos"}}, hidden),
            ({"other": second(robots=["index"])}, {}),
            ({"other": second(canonical=[])}, {"seo.canonical": "fail"}),
            ({"other": second(canonical=[ROOT, ROOT])}, {"seo.canonical": "fail"}),
            ({"other": second(canonical=["dos.html"])}, {"seo.canonical": "fail"}),
            ({"other": second(canonical=["https://other.test/"])}, {"seo.canonical": "fail"}),
            ({"first": page(canonical=[ROOT + "index.html"])}, {"seo.canonical": "fail"}),
            ({"other": second(title="inicio ")}, {"seo.title": "fail"}), ({"other": second(title="")}, {"seo.title": "fail"}),
            ({"other": second(description=[])}, {"seo.description": "fail"}),
            ({"other": second(description=["Una"])}, {"seo.description": "fail"}),
            ({"other": second(description=["Otra", "Más"])}, {"seo.description": "fail"}),
            ({"other": second(h1=0)}, {"seo.headings": "fail"}),
            ({"other": second(links=["no.html"])}, {"seo.links": "fail"}),
            ({"other": second(links=["/dos"])}, {"seo.links": "unknown"}),
            ({"other": second(links=["/dos.html?a=1#b"])}, {}),
            ({"other": second(data=["{"])}, {"seo.structured_data": "fail"}),
            ({"other": second(data=["{}"])}, {"seo.structured_data": "fail"}),
            ({"other": second(data=[])}, {}),
            ({"files": {"/sitemap.xml": None}}, {"seo.sitemap": "unknown"}),
            ({"files": {"/sitemap.xml": sitemap(ROOT)}}, {"seo.sitemap": "fail"}),
            ({"files": {"/sitemap.xml": sitemap(ROOT, ROOT + "dos.html", ROOT + "old.html")}}, {"seo.sitemap": "fail"}),
            ({"files": {"/sitemap.xml": b"<!DOCTYPE x>"}}, {"seo.sitemap": "fail"}),
            ({"answers": {}}, {"seo.status": "unknown"}),
            ({"answers": {ROOT: {"status": 200, "headers": {}}, ROOT + "dos.html": {"status": 404, "headers": {}}}},
             {"seo.status": "fail"}),
            ({"other": second(base=True)}, {"seo.canonical": "unknown", "seo.links": "unknown", "seo.hreflang": "unknown"}),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                self.expect(expected, **arguments)

    def test_noindex_sent_by_the_server(self):
        cases = [("noindex", "fail"), ("googlebot: noindex, nofollow", "fail"), ("otherbot: noindex", "pass")]
        for header, expected in cases:
            answers = {ROOT: {"status": 200, "headers": {}},
                       ROOT + "dos.html": {"status": 200, "headers": {"x-robots-tag": header}}}
            with self.subTest(header=header):
                self.assertEqual(judge(answers=answers)[0]["seo.indexable"], expected)

    def test_private_pages(self):
        only_home = {"/sitemap.xml": sitemap(ROOT)}
        self.expect({}, other=second(robots=["noindex"], canonical=[]), files=only_home, private=["/dos.html"])
        self.expect({"seo.indexable": "fail"}, files=only_home, private=["/dos.html"])
        # Forbidding the crawl hides the noindex itself.
        self.expect({"seo.indexable": "fail"}, other=second(robots=["noindex"]), private=["/dos.html"],
                    files={**only_home, "/robots.txt": b"User-agent: *\nDisallow: /dos.html"})

    def test_languages_must_name_each_other(self):
        both = [["es", ROOT], ["en", ROOT + "dos.html"]]
        self.expect({}, first=page(languages=both), other=second(languages=both))
        bad = [(both, []), (both, both[1:]), (both[1:], both), ([["es", ROOT], ["es", ROOT + "dos.html"]], both),
               ([["español", ROOT], both[1]], both)]
        for one, two in bad:
            with self.subTest(one=one, two=two):
                self.expect({"seo.hreflang": "fail"}, first=page(languages=one), other=second(languages=two))
        outside = [["es", ROOT], ["en", "https://other.test/"]]
        self.expect({"seo.hreflang": "unknown"}, first=page(languages=outside))


class TextTest(unittest.TestCase):
    def test_robots(self):
        cases = [("", False), ("User-agent: *\nDisallow:", False), ("User-agent: *\nDisallow: /", True),
                 ("Disallow: /", False), ("User-agent: bingbot\nDisallow: /", False),
                 ("User-agent: *\nDisallow: /\nUser-agent: Googlebot\nAllow: /", False),
                 ("User-agent: a\nUser-agent: *\nDisallow: /a # x", True),
                 ("User-agent: *\nDisallow: /a\nAllow: /a/b", False), ("User-agent: *\nDisallow: /a/b\nAllow: /a/b", False),
                 ("User-agent: *\nDisallow: /*.html$", True), ("User-agent: *\nDisallow: /a/b$", False),
                 ("User-agent: *\nDisallow: /A", False)]
        for robots, expected in cases:
            with self.subTest(robots=robots):
                self.assertIs(seo.blocked(robots, "/a/b/c.html"), expected)

    def test_address(self):
        self.assertEqual(seo.address("https://A.test"), ROOT)
        for bad in ("http://a.test/", "https://a.test/x", "https://a.test/?x", "https://u:p@a.test/", "a.test", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                seo.address(bad)


@unittest.skipUnless(browser.find() or os.environ.get("GITHUB_ACTIONS") == "true", "no browser here")
class BrowserTest(unittest.TestCase):
    def test_reads_what_the_scripts_leave(self):
        html = ("<!doctype html><html lang=es><head><title>T</title><meta name=Description content=D>"
                "<link rel=canonical href='https://a.test/'><script type='application/ld+json'>%s</script></head><body>"
                "<svg><title>x</title></svg><h1>H</h1><script>if (FLAG) document.head.insertAdjacentHTML('beforeend',"
                "'<meta name=robots content=noindex>')</script></body></html>") % LD
        for flag, expected in (("false", "pass"), ("true", "fail")):
            site = {"/index.html": html.replace("FLAG", flag).encode()}
            with self.subTest(flag=flag), browser.Browser(site) as chrome:
                result = seo.examine(chrome, ROOT)
                statuses = {c["id"]: c["status"] for c in result["checks"]}
                self.assertEqual(statuses["seo.indexable"], expected, result)
                if flag == "false":
                    self.assertEqual({k for k, v in statuses.items() if v != "pass"}, {"seo.status", "seo.sitemap"})
                with self.assertRaises(ValueError):
                    seo.examine(chrome, ROOT, private=["/no.html"])

    def test_no_pages(self):
        with browser.Browser({}) as chrome:
            self.assertEqual({c["status"] for c in seo.examine(chrome, ROOT)["checks"]}, {"unknown"})


if __name__ == "__main__":
    unittest.main()
