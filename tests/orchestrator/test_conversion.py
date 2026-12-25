import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from orchestrator import browser, conversion

FORM = {"fields": {"#n": "Ana Sintética", "#e": "ana@example.test", "#t": "consulta", "#ok": True},
        "submit": "#go", "success": "#thanks", "event": "lead"}
GOOD = """<!doctype html><html lang="es"><title>T</title><body><form id="f">
<input id="n" name="n" required><input id="e" name="e" type="email" required>
<select id="t" name="t"><option value="">-</option><option value="consulta">Consulta</option></select>
<input id="ok" type="checkbox" required><button id="go">Enviar</button></form><p id="thanks" hidden>Gracias</p>
<script>
window.dataLayer = window.dataLayer || []; let sent = false;
f.addEventListener('submit', async e => { e.preventDefault(); if (sent) return; sent = true;
  const r = await fetch('/api/lead', {method: 'POST', body: new FormData(f)}); if (!r.ok) return; /*DONE*/ thanks.hidden = false;
  dataLayer.push({event: 'lead', kind: t.value.length}); });
/*LOAD*/
</script></body></html>"""
FAIL, UNKNOWN = "fail", "unknown"
CASES = {
    "good": (GOOD, {}),
    "gtag": (GOOD.replace("dataLayer.push({event: 'lead', kind: t.value.length})",
                          "(function() { dataLayer.push(arguments) })('event', 'lead', {})"), {}),
    "new_layer": (GOOD.replace("window.dataLayer || []", "[]"), {}),
    "never_ends": (GOOD.replace("thanks.hidden = false;", ""), {
        "cro.form_works": FAIL, "analytics.event_once": UNKNOWN, "analytics.no_personal_data": UNKNOWN}),
    "no_event": (GOOD.replace("dataLayer.push(", "void ("), {"analytics.event_once": FAIL}),
    "twice": (GOOD.replace("if (sent) return;", ""), {"analytics.event_once": FAIL}),
    # Both clicks land before the answer, so what the page allows after it cannot change the count.
    "again_after_answer": (GOOD.replace("/*DONE*/", "sent = false;"), {}),
    "on_load": (GOOD.replace("/*LOAD*/", "dataLayer.push({event: 'lead'})"), {"analytics.event_once": FAIL}),
    "mail_in_event": (GOOD.replace("kind: t.value.length", "who: e.target.e.value"), {"analytics.no_personal_data": FAIL}),
    "name_in_event": (GOOD.replace("kind: t.value.length", "who: e.target.n.value.toUpperCase()"),
                      {"analytics.no_personal_data": FAIL}),
    "mail_in_address": (GOOD.replace("/*DONE*/", "history.pushState({}, '', '?e=' + encodeURIComponent(f.e.value));"),
                        {"analytics.no_personal_data": FAIL}),
    "mail_elsewhere": (GOOD.replace("/*DONE*/", "fetch('https://other.invalid/', {method: 'POST', body: f.e.value})"
                                    ".catch(() => 0);"), {"analytics.no_personal_data": FAIL}),
    "accepts_empty": (GOOD.replace('id="f"', 'id="f" novalidate'), {"cro.error_messages": FAIL}),
    "silent": (GOOD.replace('id="f"', 'id="f" novalidate').replace("if (sent)", "if (!f.checkValidity() || sent)"),
               {"cro.error_messages": FAIL}),
    "tracks_first": (GOOD.replace("/*LOAD*/", "new Image().src = 'https://other.invalid/p'"), {"analytics.consent": FAIL}),
    "cookie_first": (GOOD.replace("/*LOAD*/", "document.cookie = 'id=1'"), {"analytics.consent": FAIL}),
    # The server fails and the page still says thanks, or only counts it.
    "ignores_refusal": (GOOD.replace("if (!r.ok) return;", ""), {
        "cro.form_works": FAIL, "analytics.event_once": FAIL}),
    "late_thanks": (GOOD.replace("if (!r.ok) return;", "await new Promise(d => setTimeout(d, 1800));"), {
        "cro.form_works": FAIL, "analytics.event_once": FAIL}),
    "counts_refusal": (GOOD.replace("if (!r.ok) return;", "if (!r.ok) { dataLayer.push({event: 'lead'}); return; }"),
                       {"analytics.event_once": FAIL}),
    "covered": (GOOD.replace("<p id", "<div style='position:fixed;inset:0'></div><p id"), {
        "cro.form_works": FAIL, **dict.fromkeys(conversion.IDS[1:], UNKNOWN)}),
    "already_shown": (GOOD.replace(" hidden>", ">"), dict.fromkeys(conversion.IDS, UNKNOWN)),
    "classic": (GOOD.replace('id="f"', 'id="f" method="post" action="done.html"').replace("f.addEventListener", "0 && f.x"),
                {}),
    "classic_get": (GOOD.replace('id="f"', 'id="f" action="done.html"').replace("f.addEventListener", "0 && f.x"),
                    {"analytics.no_personal_data": FAIL}),
}
DONE = '<!doctype html><title>T</title><p id="thanks">Gracias</p><script>dataLayer.push({event: "lead"})</script>'


@unittest.skipUnless(browser.find() or os.environ.get("GITHUB_ACTIONS") == "true", "no browser here")
class FormTest(unittest.TestCase):
    def test_pages(self):
        site = {f"/{name}.html": html.encode() for name, (html, _) in CASES.items()} | {"/done.html": DONE.encode()}

        def share(names):
            with browser.Browser(site) as chrome:
                return {name: conversion.examine(chrome, f"/{name}.html", FORM) for name in names}
        with ThreadPoolExecutor(4) as pool:
            results = {k: v for part in pool.map(share, [list(CASES)[i::4] for i in range(4)]) for k, v in part.items()}
        for name, (_, expected) in CASES.items():
            with self.subTest(page=name):
                statuses = {c["id"]: c["status"] for c in results[name]["checks"]}
                self.assertEqual({k: v for k, v in statuses.items() if v != "pass"}, expected, results[name]["details"])
                self.assertNotIn("example.test", str(results[name]))

    def test_consent_is_given_before_filling_in(self):
        wall = "<div id='wall' style='position:fixed;inset:0'><button id='yes' onclick='wall.remove()'>Sí</button></div>"
        with browser.Browser({"/index.html": GOOD.replace("<p id", wall + "<p id").encode()}) as chrome:
            result = conversion.examine(chrome, "/index.html", {**FORM, "consent": "#yes"})
        self.assertEqual({c["status"] for c in result["checks"]}, {"pass"}, result["details"])


class ValidateTest(unittest.TestCase):
    def test_refused(self):
        conversion.validate(FORM)
        for bad in (None, {}, {**FORM, "x": "y"}, {**FORM, "event": " "}, {**FORM, "fields": {}},
                    {**FORM, "fields": {"#n": "Ana"}}, {**FORM, "fields": {"#n": False}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                conversion.validate(bad)


if __name__ == "__main__":
    unittest.main()
