import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import quality_gate, sitemap_check

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def urlset(body):
    return '<urlset xmlns="%s">%s</urlset>' % (NS, body)


def url(loc):
    return "<url><loc>%s</loc></url>" % loc


def statuses(text):
    return [item["status"] for item in sitemap_check.check(text)]


class CheckTests(unittest.TestCase):
    def test_accepted_sitemap(self):
        text = '<?xml version="1.0" encoding="UTF-8"?>' + urlset(
            url(" https://example.com/ ") + url("http://example.com/a")
        )
        result = sitemap_check.check(text)
        self.assertEqual(
            [(item["id"], item["required"]) for item in result],
            [
                ("seo.sitemap.format", True),
                ("seo.sitemap.urls", True),
                ("seo.sitemap.unique", False),
            ],
        )
        self.assertEqual([item["status"] for item in result], ["pass"] * 3)
        self.assertEqual(quality_gate.verdict(result)["verdict"], "pass")

    def test_bad_format(self):
        for text in (
            "",
            "<urlset>",
            "<urlset/>",
            '<sitemapindex xmlns="%s"/>' % NS,
            "\ud800",
        ):
            with self.subTest(text=text):
                self.assertEqual(statuses(text), ["fail", "unknown", "unknown"])

    def test_bad_urls(self):
        good = url("https://example.com/")
        for body in (
            "",
            "<url/>",
            url(""),
            url("/relative"),
            url("ftp://example.com/"),
            url("https:///path"),
            url("http://[bad"),
            url("http://example.com:x/"),
            url("https://exa mple.com/"),
            url("https://example.com/<x/>"),
            "<url><loc>https://a.test/</loc><loc>https://b.test/</loc></url>",
            good + "<url/>",
        ):
            with self.subTest(body=body):
                self.assertEqual(statuses(urlset(body)), ["pass", "fail", "unknown"])

    def test_repeated_loc(self):
        body = url("https://example.com/") + url(" https://example.com/ ")
        self.assertEqual(statuses(urlset(body)), ["pass", "pass", "fail"])

    def test_refused_input(self):
        for text in (
            None,
            b"<urlset/>",
            " " * 5_000_001,
            "<!DocType urlset>" + urlset(""),
            "<!ENTITY x 'y'>",
        ):
            with self.subTest(kind=type(text).__name__):
                with self.assertRaises(ValueError):
                    sitemap_check.check(text)


class MainTests(unittest.TestCase):
    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sitemap_check.main(args)
        return code, out.getvalue(), err.getvalue()

    def run_on_bytes(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "sitemap.xml")
            with open(path, "wb") as handle:
                handle.write(data)
            return self.run_main([path])

    def test_prints_one_json_line(self):
        text = urlset(url("https://example.com/"))
        code, out, err = self.run_on_bytes(text.encode("utf-8"))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.count("\n"), 1)
        self.assertEqual(json.loads(out), sitemap_check.check(text))

    def test_refusals(self):
        refused = (2, "", "sitemap check refused\n")
        for data in (b"\xff\xfe\x00", b"<!DOCTYPE secret>"):
            with self.subTest(data=data):
                self.assertEqual(self.run_on_bytes(data), refused)
        with tempfile.TemporaryDirectory() as directory:
            missing = os.path.join(directory, "missing.xml")
            self.assertEqual(self.run_main([missing]), refused)
        self.assertEqual(self.run_main([]), refused)


if __name__ == "__main__":
    unittest.main()
