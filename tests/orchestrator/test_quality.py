import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import accessibility, browser, page_speed, quality

ROOT = Path(quality.__file__).resolve().parents[1]
EXAMPLE = ROOT / "docs/ejemplos/calidad/objetivo.json"
HEADERS = {"Strict-Transport-Security": "max-age=9", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "x"}
SIGNED = {"status": "pass", "by": "Ana", "date": "2026-12-24"}


def code(**changes):
    statuses = {**dict.fromkeys(quality._CODE, "pass"), **changes}
    return {"pr": 1, "head": "a" * 40, "checks": [{"id": i, "required": True, "status": s} for i, s in statuses.items()]}


def web(**changes):
    """What both browser evaluators would answer, without a browser."""
    def result(ids):
        return {"checks": [{"id": i, "required": True, "status": changes.get(i, "pass")} for i in ids], "details": {},
                "loads": [], "conditions": {}}
    return result(accessibility.IDS), result(("perf.lcp", "perf.cls"))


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
        return status, out.getvalue(), err.getvalue()

    def landing(self, **changes):
        human = {i: SIGNED for i in ("seo.indexable", "cro.form_works", "privacy.notice")}
        return {"project": "demo", "profile": "landing", "site": "web", "headers": "headers.json", "code": "code.json",
                "human": human, **changes}

    def test_complete_landing_passes_and_repeats(self):
        first = self.run_main(self.landing())
        self.assertEqual(first[0], 0, first)
        self.assertEqual(self.run_main(self.landing()), first)
        self.assertEqual(json.loads(first[1])["not_evaluated"], [])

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
        for check in ("a11y.contrast", "code.tests", "perf.lcp", "invented"):
            with self.subTest(check=check):
                self.assertEqual(self.run_main(self.landing(human={check: SIGNED}))[0], 2)

    def test_refused_without_repeating_the_input(self):
        secret = "SENTINEL"
        bad = [[], {"project": secret}, self.landing(extra=secret), self.landing(profile=secret), self.landing(project=" "),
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

    def test_readable_report(self):
        text = self.run_main(self.landing(project="a|b<script>"), "--markdown", browsers=web(**{"a11y.focus": "fail"}))[1]
        rows = [line for line in text.splitlines() if line.startswith("| `")]
        self.assertTrue(rows[0].startswith("| `a11y.focus` | ❌ falla | sí"))
        self.assertNotIn("<script>", text)
        self.assertIn("declarado por Ana, 2026-12-24", text)
        self.assertIn("no equivale a cumplir WCAG", text)


@unittest.skipUnless(browser.find() or os.environ.get("GITHUB_ACTIONS") == "true", "no browser here")
class ExampleTest(unittest.TestCase):
    def test_the_documented_example_with_a_real_browser(self):
        report = quality.evaluate(EXAMPLE)
        self.assertEqual(report["result"]["verdict"], "unknown")
        self.assertEqual(report["result"]["failed"], [])
        self.assertEqual(report["result"]["unknown"], report["not_evaluated"], report["details"])
        self.assertEqual(len(report["speed"]["loads"]), page_speed.RUNS)

    def test_a_missing_page_is_refused(self):
        with self.assertRaises(ValueError):
            quality._web({}, "/index.html", None)


if __name__ == "__main__":
    unittest.main()
