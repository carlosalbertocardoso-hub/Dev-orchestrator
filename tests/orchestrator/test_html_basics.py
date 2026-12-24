import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import orchestrator.html_basics

ROOT = Path(__file__).resolve().parents[2]
IDS = ["html.lang", "html.title", "html.description", "html.h1"]
GOOD = (
    '<!DOCTYPE html><html lang="en"><head><title>T</title>'
    '<meta name="Description" content="D"></head>'
    "<body><h1>H</h1></body></html>"
)


def statuses(text):
    return [item["status"] for item in orchestrator.html_basics.check(text)]


class CheckTests(unittest.TestCase):
    def test_pass_and_shape(self):
        result = orchestrator.html_basics.check(GOOD)
        self.assertEqual([item["id"] for item in result], IDS)
        self.assertEqual(
            [item["required"] for item in result], [True, True, False, False]
        )
        for item in result:
            self.assertEqual(set(item), {"id", "required", "status"})
            self.assertEqual(item["status"], "pass")

    def test_fail(self):
        for text in (
            "",
            '<html lang=" "><title> </title><meta name=description content="">',
            '<html lang="" lang="en">',
            GOOD.replace("<h1>H</h1>", "") * 2,
        ):
            with self.subTest(text=text):
                self.assertEqual(statuses(text)[:3], ["fail"] * 3)

    def test_comments_and_scripts_are_ignored(self):
        hidden = '<html lang=en><title>x</title><h1>x</h1>'
        for text in (
            f"<!-- {hidden} -->",
            f"<script>var a = '{hidden.replace('</', '<' + chr(92) + '/')}';"
            "</script><!-- </title> -->",
            "<style>/* <h1> <!-- */</style>",
        ):
            with self.subTest(text=text):
                self.assertEqual(statuses(text), ["fail"] * 4)

    def test_unknown(self):
        cases = [
            "<SVG></SVG>", "<math>", "<template>", "<iframe>", "<noscript>",
            "<textarea>", "<xmp>", "<noembed>", "<noframes>", "<plaintext>",
            "<frameset>", "<![CDATA[x]]>", "<title>x", "<script>x",
            "<style>x", "<!-- x", "<!--> <h1> -->", "<script/></script>",
            "<title><b></b></title>", "<script></script x>",
            '<script a="</script>">', '<div a="', "<h1",
            '<p a="<!--"><script></p>-->',
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(statuses(GOOD + case), ["unknown"] * 4)

    def test_rejected_inputs(self):
        for value in (None, b"<html>", "x" * 1_000_001):
            with self.assertRaises(ValueError):
                orchestrator.html_basics.check(value)
        self.assertEqual(len(statuses("x" * 1_000_000)), 4)


class CommandTests(unittest.TestCase):
    def run_cli(self, path):
        return subprocess.run(
            [sys.executable, "-m", "orchestrator.html_basics", str(path)],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )

    def test_exit_codes_and_output(self):
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "page.html"
            for text in (GOOD, "", "<svg>"):
                page.write_text(text, encoding="utf-8")
                done = self.run_cli(page)
                self.assertEqual(done.returncode, 0)
                self.assertEqual(
                    done.stdout,
                    json.dumps(orchestrator.html_basics.check(text)) + "\n",
                )
            bad = Path(folder) / "bad.html"
            bad.write_bytes(b"\xff")
            big = Path(folder) / "big.html"
            big.write_text("x" * 1_000_001, encoding="utf-8")
            for path in (bad, big, Path(folder) / "missing.html"):
                done = self.run_cli(path)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertEqual(done.stderr.strip(), "html check refused")


if __name__ == "__main__":
    unittest.main()
