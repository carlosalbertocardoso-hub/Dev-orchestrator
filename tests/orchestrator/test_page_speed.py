import contextlib
import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from orchestrator import browser
from orchestrator import page_speed as speed

NEEDS_BROWSER = unittest.skipUnless(browser.find() or os.environ.get("GITHUB_ACTIONS") == "true", "no browser here")
HEAD = '<!doctype html><html lang="es"><meta name="viewport" content="width=device-width"><title>Demo</title>'
SITE = {
    "/quick.html": HEAD + "<p>Texto</p>",
    "/heavy.html": HEAD + '<link rel="stylesheet" href="big.css"><p>Texto</p>',
    "/shift.html": HEAD + '<div id="a"></div><p style="height:400px">Texto</p>'
                          # Only after the first paint: a jump that nobody has seen yet does not count.
                          "<script>new PerformanceObserver(() => setTimeout(() => a.style.height = '300px', 50))"
                          ".observe({type: 'paint', buffered: true})</script>",
    "/empty.html": HEAD,
    "/outside.html": HEAD + '<p>Texto</p><img src="http://example.invalid/a.png">',
    "/big.css": "/*" + "x" * 700_000 + "*/",
}
SITE = {path: text.encode() for path, text in SITE.items()}


def statuses(result):
    return {c["id"]: c["status"] for c in result["checks"]}


class JudgeTest(unittest.TestCase):
    def test_every_load_must_agree(self):
        for values, expected in (([1, 2], "pass"), ([2, 2], "pass"), ([3, 4], "fail"), ([1, 3], "unknown"),
                                 ([1, None], "unknown"), ([], "unknown")):
            with self.subTest(values=values):
                self.assertEqual(speed.judge(values, 2), expected)
        self.assertEqual(speed.judge([1], None), "unknown")

    def test_shifts_are_grouped_in_bursts(self):
        for shifts, expected in (([], 0), ([[0, .1], [500, .1]], .2), ([[0, .1], [1000, .1]], .1),
                                 ([[i * 900, .1] for i in range(8)], .6), ([[5000, .05], [0, .3]], .3)):
            with self.subTest(shifts=shifts):
                self.assertAlmostEqual(speed.shift_score(shifts), expected)


@NEEDS_BROWSER
class MeasureTest(unittest.TestCase):
    def test_pages(self):
        good = {"perf.lcp": "pass", "perf.cls": "pass", "perf.weight": "pass", "perf.inp": "unknown"}
        cases = {"quick": good, "heavy": {**good, "perf.lcp": "fail", "perf.weight": "fail"},
                 "shift": {**good, "perf.cls": "fail"}, "empty": {**good, "perf.lcp": "unknown"},
                 "outside": dict.fromkeys(good, "unknown")}
        with ThreadPoolExecutor(3) as pool:
            results = dict(zip(cases, pool.map(lambda n: speed.audit(SITE, f"/{n}.html", 500_000, 2), cases)))
        for name, expected in cases.items():
            with self.subTest(page=name):
                self.assertEqual(statuses(results[name]), expected, results[name])
        self.assertEqual(len({load["bytes"] for load in results["heavy"]["loads"]}), 1)
        self.assertGreater(results["heavy"]["loads"][0]["bytes"], 700_000)
        self.assertEqual(results["outside"]["loads"], [])


class CommandTest(unittest.TestCase):
    def run_main(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return speed.main(list(arguments)), out.getvalue(), err.getvalue()

    def test_without_a_browser_everything_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(browser, "NAMES", ("no-such-browser",)):
            Path(folder, "index.html").write_bytes(SITE["/quick.html"])
            code, out, _ = self.run_main(folder)
        self.assertEqual(code, 0)
        self.assertEqual(set(statuses(json.loads(out)).values()), {"unknown"})
        self.assertEqual(json.loads(out)["conditions"]["kind"], "laboratory")

    def test_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "index.html").write_bytes(b"x")
            for extra in (["--runs", "1"], ["--runs", "10"], ["--max-bytes", "0"], ["--page", "no.html"]):
                with self.subTest(extra=extra):
                    self.assertEqual(self.run_main(folder, *extra), (2, "", "page speed refused\n"))


if __name__ == "__main__":
    unittest.main()
