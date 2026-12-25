"""Fill in the form of a local page as a visitor would, and watch what the page then says about it.

It is used through `orchestrator.quality`. Every value is invented and every other server is out of
reach: submissions get a made-up "received" answer, and once an error, so this tests the page and
never the service behind it. Events are read from `dataLayer`, the queue that Google's tags use.
"""

import json
import time
from urllib.parse import unquote_plus

from . import browser

IDS = ("cro.form_works", "cro.error_messages", "analytics.event_once", "analytics.no_personal_data", "analytics.consent")
WAIT = 3.0
_LISTEN = """(() => {
  const plain = i => JSON.stringify(Object.prototype.toString.call(i) === '[object Arguments]' ? [...i] : i,
    (k, v) => v instanceof Node || v === window ? null : v) || '';
  const tell = i => { try { dvsSay(plain(i)); } catch (e) { dvsSay('"unreadable"'); } };
  const watch = list => { const push = list.push;
    list.push = function(...items) { items.forEach(tell); return push.apply(this, items); }; return list; };
  let layer = watch([]);
  Object.defineProperty(window, 'dataLayer', {configurable: true, get: () => layer,
    set: v => { if (v !== layer && Array.isArray(v)) { v.forEach(tell); layer = watch(v); } }});
})()"""
_SHOWN = "(() => { const e = document.querySelector(%s); return !!e && e.checkVisibility({visibilityProperty: true}) && e.getClientRects().length > 0; })()"
_PLACE = """(() => { const e = document.querySelector(%s); if (!e) return null;
  e.scrollIntoView({block: 'center', behavior: 'instant'}); const r = e.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height / 2, top = document.elementFromPoint(x, y);
  return r.width && top && (e.contains(top) || top.contains(e)) ? [x, y] : null; })()"""
_WARNED = """[...document.querySelectorAll('input,select,textarea')].some(e => {
  const text = (e.getAttribute('aria-describedby') || '').split(' ').concat(e.getAttribute('aria-errormessage') || [])
    .map(i => document.getElementById(i)).some(o => o && o.textContent.trim() && o.checkVisibility());
  return e.getAttribute('aria-invalid') === 'true' ? text : e.form && !e.form.noValidate && !e.checkValidity(); })"""


def validate(form):
    """{"fields": {selector: text or true}, "submit", "success", "event"} and maybe "consent"."""
    if type(form) is not dict or not {"fields", "submit", "success", "event"} <= set(form) <= {
            "fields", "submit", "success", "event", "consent"}:
        raise ValueError("form_keys")
    if not all(type(form[k]) is str and form[k].strip() for k in form if k != "fields"):
        raise ValueError("form_texts")
    fields = form["fields"]
    if type(fields) is not dict or not fields or not all(
            k.strip() and (v is True or (type(v) is str and len(v.strip()) >= 4)) for k, v in fields.items()):
        raise ValueError("form_fields")  # a shorter text would appear by chance and accuse the page


def _click(view, selector, times=1):
    place = view.evaluate(_PLACE % json.dumps(selector))
    if place is None:
        return False
    if times > 1:
        # Every click takes effect before the server answers. Otherwise luck decides what the second one finds.
        view.browser.answering.clear()
    try:
        for count in range(1, times + 1):
            for kind in ("mousePressed", "mouseReleased"):
                view.send("Input.dispatchMouseEvent", {"type": kind, "x": place[0], "y": place[1], "button": "left",
                                                       "clickCount": count})
        if times > 1:
            time.sleep(0.3)  # a click is acknowledged before the form it sends has left
    finally:
        view.browser.answering.set()
    return True


def _shown(view, selector, wait=WAIT):
    end = time.monotonic() + wait
    while True:
        try:
            if view.evaluate(_SHOWN % json.dumps(selector)):
                return True
        except browser.Unavailable as error:
            if str(error) in ("browser_timeout", "browser_closed"):
                raise  # anything else: the page is being replaced by the next one
        if time.monotonic() > end:
            return False
        time.sleep(0.05)


def _outside(view):
    return [r for r in view.http() if not r["url"].startswith(view.browser.origin + "/")]


def _fill(view, fields):
    for selector, value in fields.items():
        if not _click(view, selector):
            return f"{selector} cannot be used"
        if value is not True:
            kind = view.evaluate(f"document.querySelector({json.dumps(selector)}).localName")
            if kind == "select":
                chosen = view.evaluate("(() => { const e = document.querySelector(%s); e.value = %s;"
                                       " e.dispatchEvent(new Event('change', {bubbles: true})); return e.value; })()"
                                       % (json.dumps(selector), json.dumps(value)))
                if chosen != value:
                    return f"{selector} has no such option"
            else:
                view.send("Input.insertText", {"text": value})
    return None


def _names(said):
    """The event names in both usual forms: {event: name} and gtag('event', name)."""
    for text in said:
        item = json.loads(text) if text else None
        if type(item) is dict and type(item.get("event")) is str:
            yield item["event"]
        elif type(item) is list and len(item) > 1 and item[0] == "event":
            yield item[1]


def _leaks(view, values):
    """Where a typed value appears apart from the submission itself. Never returns the value."""
    texts = [("an event", text) for text in view.said]
    for request in view.http():
        own = request["url"].startswith(view.browser.origin + "/")
        texts.append(("an address", request["url"]))
        if not own:
            texts.append(("data sent elsewhere", request["body"]))
    texts.append(("the page address", view.evaluate("location.href")))
    plain = [(place, unquote_plus(text).lower()) for place, text in texts]
    # Events are JSON, where accents may be written as escapes.
    plain += [("an event", json.dumps(json.loads(t), ensure_ascii=False).lower()) for t in view.said if t]
    return sorted({place for place, text in plain for value in values if value.strip().lower() in text})


def _examine(chrome, page, form, found):
    def fresh():
        return chrome.open(page, browser.MOBILE, _LISTEN)

    event, values = form["event"], [v for v in form["fields"].values() if v is not True]
    quiet = fresh()
    if any(r["url"].startswith(chrome.origin + "/") and r["status"] != 200 for r in quiet.http()):
        raise browser.Unavailable("a resource of the page is missing")
    stored = quiet.evaluate("[document.cookie !== '', localStorage.length > 0]")
    if _outside(quiet):
        found["analytics.consent"].append(("fail", "calls another server before any choice"))
    if any(stored):
        found["analytics.consent"].append(("fail", "stores data before any choice"))
    if event in _names(quiet.said):
        found["analytics.event_once"].append(("fail", "counted on opening the page"))
    if _shown(quiet, form["success"], 0):
        raise browser.Unavailable("the success message is visible before sending")
    if "consent" in form and not _click(quiet, form["consent"]):
        raise browser.Unavailable("the consent button cannot be used")
    # An empty form must be stopped, explained and not counted.
    if not _click(quiet, form["submit"]):
        found["cro.form_works"].append(("fail", "the send button cannot be used"))
        raise browser.Unavailable("the send button cannot be used")
    accepted = _shown(quiet, form["success"], 1)
    quiet.settle(0.3)
    if accepted:
        found["cro.error_messages"].append(("fail", "an empty form is accepted"))
    else:
        if not quiet.evaluate(_WARNED):
            found["cro.error_messages"].append(("fail", "an empty form gets no explanation"))
        if event in _names(quiet.said):
            found["analytics.event_once"].append(("fail", "counted without a valid form"))
    quiet.close()

    for clicks in (1, 2):
        view = fresh()
        if "consent" in form and not _click(view, form["consent"]):
            raise browser.Unavailable("the consent button cannot be used")
        problem = _fill(view, form["fields"])
        if not problem and not (_click(view, form["submit"], clicks) and _shown(view, form["success"])):
            problem = "no success message after sending"
        view.settle(0.5)
        if problem:
            if clicks == 1:
                found["cro.form_works"].append(("fail", problem))
                for check in ("analytics.event_once", "analytics.no_personal_data"):
                    found[check].append(("unknown", "the form could not be sent"))
                view.close()
                return
            found["cro.form_works"].append(("fail", "a double click breaks it"))
        count = list(_names(view.said)).count(event)
        if count != 1:
            found["analytics.event_once"].append(("fail", f"counted {count} times with {clicks} click(s)"))
        found["analytics.no_personal_data"] += [("fail", f"a typed value appears in {place}") for place in _leaks(view, values)]
        view.close()
    _refused(chrome, fresh, form, found)


def _refused(chrome, fresh, form, found):
    """The server fails: a page that still says thanks loses the contact and nobody notices."""
    view = fresh()
    if "consent" in form and not _click(view, form["consent"]):
        raise browser.Unavailable("the consent button cannot be used")
    if _fill(view, form["fields"]):
        raise browser.Unavailable("the form could not be filled in again")
    chrome.refusing.set()
    try:
        thanked = _click(view, form["submit"]) and _shown(view, form["success"], 1)
        view.settle(0.3)
        refused = any(r["method"] == "POST" and r["status"] == 500 for r in view.http())
    finally:
        chrome.refusing.clear()
    if refused and thanked:
        found["cro.form_works"].append(("fail", "says it was received when the server fails"))
    if refused and form["event"] in _names(view.said):
        found["analytics.event_once"].append(("fail", "counted when the server fails"))
    view.close()


def _report(found):
    checks, details = [], {}
    for check in IDS:
        statuses = {status for status, _ in found[check]}
        status = "fail" if "fail" in statuses else "unknown" if statuses else "pass"
        checks.append({"id": check, "required": check == "cro.form_works", "status": status})
        if statuses:
            details[check] = list(dict.fromkeys(text for kind, text in found[check] if kind == status))
    return {"checks": checks, "details": details}


def unavailable(error, found=None):
    """What already failed stays failed; the rest was not finished."""
    found = found or {check: [] for check in IDS}
    for check in IDS:
        found[check].append(("unknown", str(error)))
    return _report(found)


def examine(chrome, page, form):
    found = {check: [] for check in IDS}
    try:
        _examine(chrome, page, form, found)
    except browser.Unavailable as error:
        return unavailable(error, found)
    return _report(found)
