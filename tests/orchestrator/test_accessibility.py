import contextlib
import http.server
import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest import mock

from orchestrator import accessibility as a11y
from orchestrator import browser

# On GitHub the browser must be there: a silent skip would look like a pass.
NEEDS_BROWSER = unittest.skipUnless(browser.find() or os.environ.get("GITHUB_ACTIONS") == "true", "no browser here")

PIXEL = b"<svg xmlns='http://www.w3.org/2000/svg' width='9' height='9'><rect width='9' height='9'/></svg>"
STYLE = "body{color:#222;background:#fff;margin:8px}"


def html(body, style="", lang=' lang="es"', title="<title>Demo</title>", viewport=True):
    meta = '<meta name="viewport" content="width=device-width">' if viewport else ""
    return f"<!doctype html><html{lang}><head>{meta}{title}<style>{STYLE}{style}</style></head><body>{body}</body></html>"


GOOD = """<h1>Hola</h1><p>Texto</p><img src="a.svg" alt="Logo"><img src="a.svg" alt="">
<form><label>Nombre <input placeholder="Ana"></label><label for="s">Tipo</label><select id="s"><option>A</select>
<label><input type="checkbox"> Acepto</label><button>Enviar</button></form><a href="#x">Ver</a>"""
# name: (page, {check: status}); every other check must pass.
CASES = {
    "good": (html(GOOD), {}),
    "no_lang": (html(GOOD, lang=""), {"a11y.lang": "fail"}),
    "bad_lang": (html(GOOD, lang=' lang="español de aquí"'), {"a11y.lang": "fail"}),
    "blank_title": (html(GOOD, title="<title> </title>"), {"a11y.title": "fail"}),
    "script_title": (html(GOOD + "<script>document.title = 'Demo'</script>", title=""), {}),
    "image": (html('<img src="a.svg">'), {"a11y.images": "fail"}),
    "hidden_image": (html('<p>Texto</p><img src="a.svg" style="display:none">'), {}),
    "field": (html("<input>"), {"a11y.labels": "fail"}),
    "hint_is_not_a_label": (html('<input placeholder="Nombre">'), {"a11y.labels": "fail"}),
    "aria_label": (html('<input aria-label="Nombre">'), {}),
    "button": (html("<button></button>"), {"a11y.names": "fail"}),
    "icon_link": (html('<a href="#x"><img src="a.svg" alt=""></a>'), {"a11y.names": "fail"}),
    "grey": (html("<p>Texto</p>", "p{color:#999}"), {"a11y.contrast": "fail"}),
    "grey_and_small": (html("<p>Texto</p>", "p{color:#888}"), {"a11y.contrast": "fail"}),
    "grey_but_large": (html("<p>Texto</p>", "p{color:#888;font-size:30px}"), {}),
    "grey_bold": (html("<p>Texto</p>", "p{color:#888;font-size:19px;font-weight:700}"), {}),
    "translucent": (html("<p>Texto</p>", "p{color:rgba(0,0,0,.3)}"), {"a11y.contrast": "fail"}),
    "layers": (html("<div><p>Texto</p></div>", "div{background:#000}p{color:#fff;background:rgba(255,255,255,.1)}"), {}),
    "light_layers": (html("<div><p>Texto</p></div>", "div{background:#000}p{color:#fff;background:rgba(255,255,255,.8)}"),
                     {"a11y.contrast": "fail"}),
    "hint_colour": (html('<input aria-label="N" placeholder="Ana">', "::placeholder{color:#ccc}"), {"a11y.contrast": "fail"}),
    "over_image": (html("<p>Texto</p>", "body{background-image:url(a.svg)}"), {"a11y.contrast": "unknown"}),
    "faded": (html("<p>Texto</p>", "p{opacity:.9}"), {"a11y.contrast": "unknown"}),
    "generated": (html("<p>Texto</p>", "p::after{content:'Nuevo'}"), {"a11y.contrast": "unknown"}),
    "covered": (html("<p>Texto</p><i></i>", "i{position:fixed;inset:0;background:#fff}"), {"a11y.contrast": "unknown"}),
    "desktop_only": (html("<p>Texto</p>", "@media(min-width:900px){p{color:#999}}"), {"a11y.contrast": "fail"}),
    "off_screen": (html('<p>Texto</p><a href="#x">Saltar</a>', "a{position:absolute;left:-9999px;color:#fff}"
                        "a:focus{left:0;color:#000}"), {}),
    "no_ring": (html('<a href="#x">Ver</a>', ":focus{outline:none}"), {"a11y.focus": "fail"}),
    "own_ring": (html('<a href="#x">Ver</a>', ":focus{outline:none;background:#ff0}"), {}),
    "trap": (html('<input aria-label="N" onkeydown="event.preventDefault()"><button>Ir</button>'), {"a11y.focus": "fail"}),
    "roving": (html('<button>A</button><button tabindex="-1">B</button>'), {"a11y.focus": "unknown"}),
    "wide": (html("<div>x</div>", "div{width:900px}"), {"ux.mobile_overflow": "fail"}),
    "no_viewport": (html("<p>Texto</p>", viewport=False), {"ux.mobile_overflow": "fail"}),
    "frame": (html('<iframe title="t" src="good.html"></iframe>'),
              dict.fromkeys(("a11y.images", "a11y.labels", "a11y.names", "a11y.contrast", "a11y.focus"), "unknown")),
    "shadow": (html("<div></div><script>document.querySelector('div').attachShadow({mode:'closed'}).innerHTML ="
                    "'<p>Texto</p><button></button>'</script>"),
               {"a11y.names": "fail", "a11y.contrast": "unknown", "a11y.focus": None}),
    "dialog": (html(GOOD + "<script>alert(1)</script>"), {}),
    "outside": (html('<img alt="x" src="http://PEER/a.svg">'), dict.fromkeys(a11y.IDS, "unknown")),
    "missing": (html('<link rel="stylesheet" href="no.css"><p>Texto</p>'), dict.fromkeys(a11y.IDS, "unknown")),
    "leaves": (html("<p>Texto</p><script>setTimeout(() => location = 'good.html', 0)</script>"),
               dict.fromkeys(a11y.IDS, "unknown")),
}


@NEEDS_BROWSER
class PageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.asked = asked = []

        class Peer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_error(404)

        cls.peer = http.server.HTTPServer(("127.0.0.1", 0), Peer)
        threading.Thread(target=cls.peer.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.peer.server_close)
        cls.addClassCleanup(cls.peer.shutdown)
        address = "127.0.0.1:%d" % cls.peer.server_address[1]
        site = {f"/{name}.html": text.replace("PEER", address).encode() for name, (text, _) in CASES.items()}
        cls.site = {**site, "/a.svg": PIXEL}
        cls.chrome = cls.enterClassContext(browser.Browser(cls.site))

    def results(self):
        """Most of the time is waiting for pages to settle, so a few browsers share the list."""
        def share(names):
            with browser.Browser(self.site) as chrome:
                return {name: a11y.examine(chrome, f"/{name}.html") for name in names}
        names, workers = list(CASES), 4
        with ThreadPoolExecutor(workers) as pool:
            return {k: v for part in pool.map(share, [names[i::workers] for i in range(workers)]) for k, v in part.items()}

    def test_each_page(self):
        results = self.results()
        for name, (_, expected) in CASES.items():
            with self.subTest(page=name):
                result = results[name]
                statuses = {c["id"]: c["status"] for c in result["checks"]}
                wanted = {**dict.fromkeys(a11y.IDS, "pass"), **expected}
                for check in [c for c, status in wanted.items() if status is None]:
                    del statuses[check], wanted[check]
                self.assertEqual(statuses, wanted, result["details"])
        self.assertEqual(self.asked, [], "a page reached another server")

    def test_same_page_same_answer(self):
        first = a11y.examine(self.chrome, "/good.html")
        self.assertEqual(a11y.examine(self.chrome, "/good.html"), first)
        self.assertTrue(all(c["required"] for c in first["checks"]))

    def test_details_point_at_the_element_without_its_text(self):
        result = a11y.examine(self.chrome, "/grey.html")
        self.assertEqual(result["details"], {"a11y.contrast": ["html>body>p"]})


class ArithmeticTest(unittest.TestCase):
    def test_contrast_against_published_values(self):
        black, white, grey = (0, 0, 0, 1), (255, 255, 255, 1), (119, 119, 119, 1)
        self.assertAlmostEqual(a11y.contrast(black, white), 21)
        self.assertAlmostEqual(a11y.contrast(white, black), 21)
        self.assertAlmostEqual(a11y.contrast(grey, white), 4.48, places=2)  # #777, the classic near miss
        self.assertAlmostEqual(a11y.contrast((0, 0, 0, 0), white), 1)

    def test_colours_it_cannot_read_are_not_guessed(self):
        self.assertIsNone(a11y.rgba("oklch(0.5 0.1 20)"))
        self.assertEqual(a11y.rgba("rgba(1, 2, 3, 0.5)"), (1, 2, 3, 0.5))


class CommandTest(unittest.TestCase):
    def run_main(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return a11y.main(list(arguments)), out.getvalue(), err.getvalue()

    def test_without_a_browser_everything_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(browser, "NAMES", ("no-such-browser",)):
            Path(folder, "index.html").write_text(html(GOOD), encoding="utf-8")
            code, out, _ = self.run_main(folder)
        self.assertEqual(code, 0)
        self.assertEqual({c["status"] for c in json.loads(out)["checks"]}, {"unknown"})

    def test_refused_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            link = Path(folder, "links")
            link.mkdir()
            Path(link, "index.html").symlink_to("/etc/hostname")
            for arguments in ((folder + "/none",), (folder, "--page", "no.html"), (str(link),)):
                with self.subTest(arguments=arguments):
                    self.assertEqual(self.run_main(*arguments), (2, "", "accessibility check refused\n"))


@NEEDS_BROWSER
class BrowserTest(unittest.TestCase):
    def test_nothing_is_left_behind(self):
        with browser.Browser({"/index.html": html(GOOD).encode(), "/a.svg": PIXEL}) as chrome:
            chrome.open("/index.html", browser.MOBILE)
            profile, process = chrome.profile, chrome.process
        self.assertFalse(os.path.exists(profile))
        self.assertIsNotNone(process.returncode)

    def test_a_page_that_never_ends_is_unknown(self):
        site = {"/index.html": html("<script>while (true) {}</script>").encode()}
        with browser.Browser(site, timeout=2) as chrome:
            result = a11y.examine(chrome, "/index.html")
        self.assertEqual({c["status"] for c in result["checks"]}, {"unknown"})

    def test_a_menu_that_opens_under_the_focus_does_not_hide_the_rest(self):
        items = "".join(f"<a href='#{n}'>Uno {n}</a> " for n in range(8))
        menu = ("<style>.m a{display:none}.m:focus-within a{display:inline-block}a{color:#000}</style>"
                f"<div class=m><button>Abrir</button>{items}</div><a href='#x'>Fin</a>")
        with browser.Browser({"/index.html": html(menu).encode()}) as chrome:
            result = a11y.examine(chrome, "/index.html")
        self.assertEqual({c["id"]: c["status"] for c in result["checks"]}["a11y.focus"], "pass", result["details"])

    def test_what_a_real_page_brings(self):
        """A counter from outside, an answer saved with its query, one left half read and a page without its .html."""
        body = ("<img src='/i?u=%2Fa.svg&w=1' alt=x><script src='https://count.example.test/c.js'></script>"
                "<script>fetch('/slow').then(r => { const read = r.body.getReader(); read.read(); });</script>")
        name = sha256(b"?u=%2Fa.svg&w=1").hexdigest()[:32]
        site = {"/uno/index.html": html(body).encode(), f"/i?{name}": PIXEL, "/slow": b"x" * 5_000_000}
        with browser.Browser(site, without=["count.example.test"]) as chrome:
            view = chrome.open("/uno/index.html", browser.MOBILE)
            self.assertEqual(view.incomplete(), 0, view.http())
            self.assertEqual(view.evaluate("fetch('/uno').then(r => r.status + ' ' + r.headers.get('content-type'))"),
                             "200 text/html; charset=utf-8")
        with browser.Browser(site) as chrome:
            self.assertEqual(chrome.open("/uno/index.html", browser.MOBILE).incomplete(), 1)

    def test_what_changes_the_page_is_never_excused(self):
        for lacks in ("<link rel=stylesheet href='https://cdn.example.test/s.css'>", "<script src='/gone.js'></script>",
                      "<img src='https://cdn.example.test/a.png' alt=x>"):
            with self.subTest(lacks=lacks), browser.Browser({"/index.html": html(lacks).encode()},
                                                            without=["cdn.example.test", "127.0.0.1"]) as chrome:
                self.assertEqual(chrome.open("/index.html", browser.MOBILE).incomplete(), 1)

    def test_a_slow_start_is_not_the_page_s_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            slow = Path(folder, "slow-chrome")
            slow.write_text(f'#!/bin/sh\nsleep 1.5\nexec "{browser.find()}" "$@"\n', encoding="utf-8")
            slow.chmod(0o755)
            with browser.Browser({}, executable=str(slow), timeout=1) as chrome:
                self.assertIn("Chrome", chrome.version)

    def test_a_program_that_is_not_a_browser(self):
        with self.assertRaises(browser.Unavailable):
            with browser.Browser({}, executable="/bin/false", timeout=5):
                pass


if __name__ == "__main__":
    unittest.main()
