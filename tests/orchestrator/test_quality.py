import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import accessibility, conversion, quality, seo

HEADERS = {"Strict-Transport-Security": "max-age=9", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "x"}
FORM = {"fields": {"#e": "ana@example.test"}, "submit": "#go", "success": "#ok", "event": "lead"}
SIGNED = {"status": "pass", "by": "Ana", "date": "2026-12-24"}


def code(**changes):
    statuses = {**dict.fromkeys(quality._CODE, "pass"), **changes}
    return {"pr": 1, "head": "a" * 40, "checks": [{"id": i, "required": True, "status": s} for i, s in statuses.items()]}


def web(**changes):
    """What both browser evaluators would answer, without a browser."""
    def result(ids):
        return {"checks": [{"id": i, "required": True, "status": changes.get(i, "pass")} for i in ids], "details": {},
                "loads": [], "conditions": {}}
    return result(accessibility.IDS), result(("perf.lcp", "perf.cls")), result(seo.IDS), result(conversion.IDS)


class QualityTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "web").mkdir()
        (self.folder / "web/index.html").write_text("x", encoding="utf-8")
        self.write("headers.json", HEADERS)
        self.write("code.json", code())

    def write(self, name, data):
        (self.folder / name).write_text(data if type(data) is str else json.dumps(data), encoding="utf-8")

    def run_main(self, target, *options, browsers=None):
        self.write("target.json", target)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(quality, "_web", return_value=browsers or web()), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = quality.main([str(self.folder / "target.json"), *options])
        stamp = json.loads(out.getvalue())["timestamp"] if status != 2 and not options else ""
        self.assertTrue(status == 2 or options or stamp.endswith("+00:00"))
        return status, out.getvalue(), err.getvalue()

    def landing(self, **changes):
        human = {i: SIGNED for i in ("privacy.notice",)}
        return {"project": "demo", "profile": "landing", "site": "web", "address": "https://a.test/", "form": FORM, "headers": "headers.json", "code": "code.json",
                "human": human, **changes}

    def test_complete_landing_passes_and_repeats(self):
        status, out, _ = self.run_main(self.landing(task="t-1", source="abc123"))
        self.assertEqual(status, 0, out)
        report = json.loads(out)
        self.assertEqual((report["not_evaluated"], report["task"], report["source"]), ([], "t-1", "abc123"))
        now = datetime.datetime(2026, 12, 24, tzinfo=datetime.timezone.utc)
        with mock.patch.object(quality, "_web", return_value=web()):
            first, second = (quality.evaluate(self.folder / "target.json", now) for _ in range(2))
        self.assertEqual(first, second)

    def test_the_written_page_is_only_a_warning(self):
        pages = {b"<html lang='es'><head><title>T</title></head><body><h1>H</h1></body></html>": ["html.description"],
                 b"<svg></svg>": ["html.description", "html.h1", "html.lang", "html.title"],
                 b"\xff": ["html.description", "html.h1", "html.lang", "html.title"]}
        for page, warned in pages.items():
            with self.subTest(page=page):
                (self.folder / "web/index.html").write_bytes(page)
                status, out, _ = self.run_main(self.landing())
                # The browser already judges language and title after the scripts have run.
                self.assertEqual((status, json.loads(out)["result"]["advisory"]), (0, ["headers.referrer", *warned]))

    def test_one_failure_is_never_offset(self):
        cases = [{"browsers": web(**{"a11y.contrast": "fail"})}, {"browsers": web(**{"perf.lcp": "fail"})}]
        for case in cases:
            status, out, _ = self.run_main(self.landing(), **case)
            self.assertEqual((status, json.loads(out)["result"]["verdict"]), (1, "fail"))
        self.write("headers.json", {})
        self.assertEqual(self.run_main(self.landing())[0], 1)
        self.write("headers.json", HEADERS)
        self.write("code.json", code(**{"code.secrets": "fail"}))
        self.assertEqual(self.run_main(self.landing())[0], 1)

    def test_each_missing_part_is_unknown(self):
        for part in ("site", "headers", "code", "human"):
            with self.subTest(part=part):
                target = self.landing()
                del target[part]
                if part == "site":
                    del target["address"]
                    del target["form"]
                status, out, _ = self.run_main(target)
                self.assertEqual(status, 3)
                self.assertTrue(json.loads(out)["not_evaluated"])

    def test_profiles_ask_for_more(self):
        self.assertEqual(self.run_main({"project": "d", "profile": "module", "code": "code.json"})[0], 0)
        for profile, extra in (("app", "sec.auth"), ("health_landing", "content.professional_review"),
                               ("health_app", "content.professional_review")):
            status, out, _ = self.run_main(self.landing(profile=profile))
            self.assertEqual(status, 3)
            self.assertIn(extra, json.loads(out)["not_evaluated"])

    def test_code_report_can_only_waive_the_review(self):
        report = code(**{"code.review": "unknown", "code.tests": "unknown"})
        for check in report["checks"]:
            check["required"] = False
        self.write("code.json", report)
        _, out, _ = self.run_main({"project": "d", "profile": "module", "code": "code.json"})
        self.assertEqual(json.loads(out)["result"]["unknown"], ["code.tests"])

    def test_a_person_cannot_replace_an_automatic_check(self):
        for check in ("cro.form_works", "seo.indexable", "a11y.contrast", "code.tests", "perf.lcp", "invented"):
            with self.subTest(check=check):
                self.assertEqual(self.run_main(self.landing(human={check: SIGNED}))[0], 2)

    def test_refused_without_repeating_the_input(self):
        secret = "SENTINEL"
        bad = [[], {"project": secret}, self.landing(extra=secret), self.landing(profile=secret), self.landing(project=" "), self.landing(source=""),
               self.landing(address="http://a.test/"), self.landing(address="https://a.test/x"), self.landing(private="x"),
               self.landing(responses="headers.json"), self.landing(form={}), {"project": "d", "profile": "module", "address": "https://a.test/"},
               {"project": "d", "profile": "module", "private": []},
               self.landing(max_bytes=0), self.landing(max_bytes=True), self.landing(headers="no.json"),
               {"project": "d", "profile": "module", "page": "x"}, "{" + secret,
               '{"project":"d","project":"e","profile":"module"}']
        bad += [self.landing(human={"privacy.notice": {**SIGNED, **change}}) for change in (
            {"status": "unknown"}, {"by": ""}, {"date": "ayer"}, {"note": secret})]
        for target in bad:
            with self.subTest(target=target):
                self.assertEqual(self.run_main(target), (2, "", "quality refused\n"))
        self.write("code.json", {**code(), "checks": [{"id": "perf.lcp", "required": True, "status": "pass"}]})
        self.assertEqual(self.run_main(self.landing())[0], 2)

    def test_a_code_check_of_the_report_cannot_be_dropped(self):
        for required, expected in ((True, 1), (False, 0)):
            report = code()
            report["checks"].append({"id": "code.receipt", "required": required, "status": "fail"})
            self.write("code.json", report)
            with self.subTest(required=required):
                self.assertEqual(self.run_main({"project": "d", "profile": "module", "code": "code.json"})[0], expected)

    def test_saved_responses_with_another_shape_are_refused(self):
        good = {"status": 200, "headers": {"location": "/"}}
        self.assertEqual(quality._responses({"/": good}), {"/": good})
        for bad in ([], {"/": []}, {"/": {"status": 200}}, {"/": {**good, "status": "200"}},
                    {"/": {**good, "headers": []}}, {"/": {**good, "headers": {"a": 1}}}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^responses$"):
                quality._responses(bad)

    def test_without_a_browser_only_what_was_asked_is_unknown(self):
        site, missing = {"/index.html": b"x"}, quality.browser.Unavailable("no_browser")
        with mock.patch.object(quality.browser, "Browser", side_effect=missing):
            self.assertEqual(len(quality._web(site, "/index.html", None)), 2)
            for options, ids in (({"search": ("https://a.test/", None, [])}, seo.IDS), ({"form": FORM}, conversion.IDS)):
                *_, last = quality._web(site, "/index.html", None, **options)
                self.assertEqual([(c["id"], c["status"]) for c in last["checks"]], [(i, "unknown") for i in ids])

    def test_a_missing_page_is_refused(self):
        with self.assertRaises(ValueError):
            quality._web({}, "/index.html", None)

    def test_what_the_copy_lacks_is_said(self):
        text = self.run_main(self.landing(without=["b.test", "a.test"]), "--markdown")[1]
        self.assertIn("Copia sin lo que carga de a.test, b.test: su efecto no está medido", text)
        for bad in ("a.test", ["https://a.test"], ["a test"], [1], [""]):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_main(self.landing(without=bad))[0], 2)

    def test_readable_report(self):
        text = self.run_main(self.landing(project="a|b<script>"), "--markdown", browsers=web(**{"a11y.focus": "fail"}))[1]
        rows = [line for line in text.splitlines() if line.startswith("| `")]
        self.assertTrue(rows[0].startswith("| `a11y.focus` | ❌ falla | sí"))
        self.assertNotIn("<script>", text)
        self.assertIn("declarado por Ana, 2026-12-24", text)
        self.assertIn("no equivale a cumplir WCAG", text)
        self.assertIn("en laboratorio, no con visitantes reales", text)
        module = self.run_main({"project": "d", "profile": "landing", "code": "code.json"}, "--markdown")[1]
        self.assertIn("nadie lo ha comprobado", module)
        for claim in ("WCAG", "laboratorio"):
            self.assertNotIn(claim, module)


if __name__ == "__main__":
    unittest.main()
