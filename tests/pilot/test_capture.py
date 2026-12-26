"""orchestrator/capture.cjs against two servers of this machine: a site, and another that it must never reach."""

import http.server
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

from orchestrator import browser, quality

SCRIPT = Path(__file__).resolve().parents[2] / "orchestrator/capture.cjs"
PAGE = ("<!doctype html><html lang=es><head><title>T</title><meta name=viewport content='width=device-width'>%s</head>"
        "<body><h1>Hola</h1></body></html>")


def ready():
    try:
        return subprocess.run(["node", "-e", "require('playwright')"], cwd=SCRIPT.parent, capture_output=True).returncode == 0
    except OSError:
        return False


def serve(answers, asked):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            status, kind, body = answers.get(self.path, (404, "text/plain", ""))
            self.send_response(status)
            self.send_header("Location" if status == 302 else "Content-Type", kind)
            self.send_header("Set-Cookie", "a=b")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *arguments):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@unittest.skipUnless(ready(), "no Playwright here: it runs in the sessions, not in CI")
class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.answers, self.asked, self.reached = {}, [], []
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()), "copy")
        for name, answers, asked in (("site", self.answers, self.asked), ("other", {}, self.reached)):
            server, address = serve(answers, asked)
            setattr(self, name, address)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def page(self, path, head=""):
        self.answers[quote(path)] = 200, "text/html; charset=utf-8", PAGE % head

    def capture(self, *arguments):
        done = subprocess.run(["node", str(SCRIPT), self.site, str(self.folder), *arguments], capture_output=True, text=True)
        return done.returncode, json.loads(done.stdout) if done.returncode == 0 else done.stderr

    def read(self, name):
        return json.loads((self.folder / name).read_text(encoding="utf-8"))

    def test_the_copy_can_be_judged(self):
        image = "/i?u=" + quote("https://cdn.example.test/a.png", safe="")
        self.page("/política", f"<script>fetch('{image}')</script><script src='https://count.example.test/c.js'></script>")
        self.answers[image] = 200, "image/png", "x"
        self.answers["/"] = 302, quote("/política"), ""
        code, said = self.capture("/", "--without=count.example.test")
        self.assertEqual((code, said["outside"], said["not_copied"]), (0, ["count.example.test"], []), said)
        self.assertEqual(self.read("objetivo.json")["page"], "política/index.html")
        self.assertNotIn("set-cookie", (self.folder / "responses.json").read_text() + (self.folder / "headers.json").read_text())
        quality.validate(self.read("objetivo.json"))
        site = browser.read_site(self.folder / "web")
        with browser.Browser(site, without=["count.example.test"]) as chrome:
            view = chrome.open("/política/index.html", browser.MOBILE)
            self.assertEqual(view.incomplete(), 0, view.http())

    def test_it_never_reaches_another_server(self):
        away = self.other + "/secret"
        self.page("/", "<link rel=icon href='/icon.svg'><script src='/js'></script>"
                       f"<link rel=stylesheet href='{self.other}/s.css'>")
        for name in ("/robots.txt", "/icon.svg", "/js"):
            self.answers[name] = 302, away, ""
        code, said = self.capture("/")
        self.assertEqual((code, said["outside"], said["without"]), (0, ["127.0.0.1"], []), said)
        self.assertEqual(self.reached, [])
        self.assertEqual(sorted(browser.read_site(self.folder / "web")), ["/index.html"])
        self.answers["/"] = 302, away, ""
        self.folder = self.folder.with_name("again")
        code, said = self.capture("/")
        self.assertEqual((code, self.reached), (2, []))
        self.assertIn("another site", said)

    def test_a_map_of_maps(self):
        def urls(*paths):
            return "".join(f"<loc>{self.site}{path}</loc>" for path in paths)
        self.page("/")
        self.page("/dos")
        self.answers["/sitemap.xml"] = 200, "text/xml", f"<sitemapindex>{urls('/s-0.xml')}</sitemapindex>"
        self.answers["/s-0.xml"] = 200, "text/xml", f"<urlset>{urls('/', '/dos')}</urlset>"
        self.assertEqual(self.capture()[1]["pages"], 2)

    def test_the_browser_gets_no_credential(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("chromium.launch({ env: { PATH: process.env.PATH, HOME: home, LANG: 'C.UTF-8' } })", text)

    def test_refused(self):
        self.assertEqual(self.capture("/none")[0], 2)
        self.folder.mkdir(exist_ok=True)
        (self.folder / "mine.txt").write_text("x")
        self.assertEqual(self.capture("/")[0], 2)
        self.assertEqual(os.listdir(self.folder), ["mine.txt"])


if __name__ == "__main__":
    unittest.main()
