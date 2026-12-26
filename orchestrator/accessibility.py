"""Automatic accessibility signals of one local page, as Chrome itself computes them.

    python3 -m orchestrator.accessibility FOLDER [--page index.html]

Passing is not WCAG conformance: it does not judge whether a text alternative is right, the reading
order or the use with a screen reader. What cannot be decided is `unknown`. Details name elements by
position and never repeat the page's text.
"""

import argparse
import json
import re
import sys

from . import browser

IDS = ("a11y.lang", "a11y.title", "a11y.images", "a11y.labels", "a11y.names", "a11y.contrast", "a11y.focus",
       "ux.mobile_overflow")
_FIELDS = {"textbox", "searchbox", "combobox", "listbox", "checkbox", "radio", "switch", "slider", "spinbutton"}
_CONTROLS = {"button", "link", "menuitem", "tab"}
_LANG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*")
MAX_TEXTS, MAX_STOPS, MAX_DETAILS = 1500, 150, 20

_WHERE = """function where(e) {
  const parts = [];
  for (; e && e.nodeType === 1; e = e.parentNode instanceof ShadowRoot ? e.parentNode.host : e.parentElement) {
    const same = e.parentNode ? [...e.parentNode.children].filter(o => o.localName === e.localName) : [e];
    parts.unshift(e.localName + (same.length > 1 ? `:nth-of-type(${same.indexOf(e) + 1})` : ''));
  }
  return parts.join('>').slice(-200);
}"""
_SHOWN = """function shown(e) {
  const r = e.getBoundingClientRect();
  return r.width > 1 && r.height > 1 && e.checkVisibility({visibilityProperty: true, opacityProperty: true});
}"""
# The colours under the middle line of each piece of text, from its own element down to the page.
_TEXT = """function() {
  %s %s
  const s = getComputedStyle(this), field = ['input', 'textarea', 'select'].includes(this.localName);
  if (!shown(this) || this.closest(':disabled,[aria-disabled=true]')) return null;
  if (this.localName === 'input' && ['checkbox', 'radio', 'range', 'color', 'hidden', 'image'].includes(this.type)) return null;
  let doubtful = this.getRootNode() !== document;
  for (let e = this; e; e = e.parentElement) {
    const c = getComputedStyle(e);
    if (c.opacity !== '1' || c.filter !== 'none' || c.mixBlendMode !== 'normal') doubtful = true;
  }
  if (s.textShadow !== 'none' || s.webkitTextFillColor !== s.color || s.backgroundClip === 'text') doubtful = true;
  this.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  let rects = [this.getBoundingClientRect()];
  if (!field) {
    rects = [];
    for (const child of this.childNodes) if (child.nodeType === 3 && child.nodeValue.trim()) {
      const range = document.createRange(); range.selectNodeContents(child); rects.push(...range.getClientRects());
    }
  }
  const paints = e => getComputedStyle(e).backgroundImage !== 'none' ||
    ['img', 'picture', 'canvas', 'video', 'iframe', 'object', 'embed', 'svg'].includes(e.localName);
  const clear = e => getComputedStyle(e).backgroundColor === 'rgba(0, 0, 0, 0)';
  const under = [], roots = [document.body, document.documentElement];
  for (const r of rects) for (const part of [0.1, 0.5, 0.9]) {
    const x = r.left + r.width * part, y = r.top + r.height / 2;
    if (r.width < 1 || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
    const stack = document.elementsFromPoint(x, y), at = stack.indexOf(this);
    if (at < 0 || stack.slice(0, at).some(e => paints(e) || !clear(e))) { doubtful = true; continue; }
    const layers = stack.slice(at).concat(roots.filter(e => !stack.includes(e)));
    const solid = layers.findIndex(e => /^rgb\\(/.test(getComputedStyle(e).backgroundColor));
    const seen = solid < 0 ? layers : layers.slice(0, solid + 1);
    if (seen.some(paints)) doubtful = true;
    under.push(seen.filter(e => !clear(e)).map(e => getComputedStyle(e).backgroundColor));
  }
  if (!under.length && !doubtful) return null;
  if (/dark/.test(getComputedStyle(document.documentElement).colorScheme)) doubtful = true;
  const hint = field && !this.value && this.placeholder;
  return {where: where(this), color: hint ? getComputedStyle(this, '::placeholder').color : s.color, doubtful,
          under, size: parseFloat(s.fontSize), weight: parseInt(s.fontWeight)};
}""" % (_WHERE, _SHOWN)
_STYLE = """const style = e => ['', '::before', '::after'].map(p => { const s = getComputedStyle(e, p || null);
  return ['outlineStyle', 'outlineWidth', 'outlineColor', 'boxShadow', 'borderColor', 'borderWidth', 'backgroundColor',
          'backgroundImage', 'color', 'textDecoration', 'content', 'opacity', 'transform'].map(k => s[k]).join(';');
}).join('|');"""
# Every native control that a person can see and use, with its look before it has the focus.
_BEFORE = """(() => { %s %s %s
  const all = [], walk = root => { for (const e of root.querySelectorAll('*')) {
    if (e.matches('a[href],button,input:not([type=hidden]),select,textarea,summary,[tabindex]')) all.push(e);
    if (e.shadowRoot) walk(e.shadowRoot); } };
  walk(document);
  window.__dvs = {style, where, seen: new Set(), last: null, items: new Map(all.filter(
    e => shown(e) && !e.disabled && !e.closest('[inert]')).map(e => [e, style(e)]))};
  return __dvs.items.size;
})()""" % (_WHERE, _SHOWN, _STYLE)
_STOP = """(() => { let e = document.activeElement;
  while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
  if (!e || e === document.body || e === document.documentElement) return {end: true};
  const d = __dvs, again = d.seen.has(e), stuck = d.last === e; d.seen.add(e); d.last = e;
  const s = getComputedStyle(e), ring = s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0;
  const known = d.items.has(e);
  return {again, stuck, where: d.where(e), known, visible: ring || (known && d.items.get(e) !== d.style(e))};
})()"""
_MISSED = """[...__dvs.items.keys()].filter(e => !__dvs.seen.has(e)).map(
  e => ({where: __dvs.where(e), planned: e.tabIndex < 0 || e.type === 'radio'}))"""


def rgba(text):
    match = re.fullmatch(r"rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)", text or "")
    return tuple(float(v) if v else 1.0 for v in match.groups()) if match else None


def over(front, back):
    """A colour, possibly translucent, painted on an opaque one."""
    return tuple(f * front[3] + b * (1 - front[3]) for f, b in zip(front[:3], back[:3])) + (1.0,)


def contrast(front, back):
    """WCAG 2 ratio of two colours; `back` is opaque."""
    def light(colour):
        parts = [c / 255 for c in colour[:3]]
        parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    high, low = sorted((light(over(front, back)), light(back)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _text_status(text):
    """pass, fail or unknown for one element, at the worst of the points looked at."""
    front, stacks = rgba(text["color"]), [[rgba(c) for c in layers] for layers in text["under"]]
    if text["doubtful"] or not front or any(None in layers for layers in stacks):
        return "unknown"
    large = text["size"] >= 24 or (text["size"] >= 18.66 and text["weight"] >= 700)
    for layers in stacks:
        back = (255.0, 255.0, 255.0, 1.0)
        for colour in reversed(layers):
            back = over(colour, back)
        if contrast(front, back) < (3 if large else 4.5):
            return "fail"
    return "pass"


def _walk(node):
    yield node
    for child in node.get("children", []):
        yield from _walk(child)
    for root in node.get("shadowRoots", []):
        if root.get("shadowRootType") != "user-agent":  # the inside of a native control
            yield from _walk(root)


class _Findings:
    def __init__(self):
        self.failed, self.unknown = {i: [] for i in IDS}, {i: [] for i in IDS}

    def add(self, check, status, detail):
        if status != "pass":
            (self.failed if status == "fail" else self.unknown)[check].append(detail)

    def report(self):
        checks = [{"id": i, "required": True,
                   "status": "fail" if self.failed[i] else "unknown" if self.unknown[i] else "pass"} for i in IDS]
        details = {i: list(dict.fromkeys(self.failed[i] or self.unknown[i]))[:MAX_DETAILS]
                   for i in IDS if self.failed[i] or self.unknown[i]}
        return {"checks": checks, "details": details}


def _names(page, found):
    """Accessible names as Chrome computes them for a screen reader."""
    for node in page.send("Accessibility.getFullAXTree")["nodes"]:
        role = node.get("role", {}).get("value")
        check = ("a11y.images" if role in ("image", "img") else "a11y.labels" if role in _FIELDS
                 else "a11y.names" if role in _CONTROLS else None)
        if node.get("ignored") or not check or "backendDOMNodeId" not in node:
            continue
        name = node.get("name", {})
        good = bool((name.get("value") or "").strip())
        if good and check == "a11y.labels":
            # A hint disappears while typing: it names the field for Chrome, but it is not a label.
            used = next((s for s in name.get("sources", []) if s.get("value", {}).get("value")
                         and not s.get("superseded")), {})
            good = used.get("type") != "placeholder" and used.get("nativeSource") != "placeholder" \
                and used.get("attribute") not in ("placeholder", "aria-placeholder")
        if not good:
            where = page.call({"backendNodeId": node["backendDOMNodeId"]},
                              "function() { %s return where(this.nodeType === 1 ? this : this.parentElement); }" % _WHERE)
            found.add(check, "fail", where)


def _contrast(page, found):
    root = page.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
    texts = []
    for node in _walk(root):
        name = node.get("localName", "")
        if name in ("iframe", "frame", "object", "embed"):
            for check in ("a11y.images", "a11y.labels", "a11y.names", "a11y.contrast", "a11y.focus"):
                found.add(check, "unknown", f"{name} not examined")
        elif name in ("canvas", "video", "text"):
            found.add("a11y.contrast", "unknown", f"{name} may contain text")
        elif name in ("script", "style", "noscript", "template", "title", "option"):
            continue
        elif name in ("input", "textarea", "select") or any(
                c["nodeType"] == 3 and c["nodeValue"].strip() for c in node.get("children", [])):
            texts.append(node["nodeId"])
        if any(c.get("pseudoType") in ("before", "after") for c in node.get("pseudoElements", [])):
            generated = page.call({"nodeId": node["nodeId"]}, "function() { return ['::before', '::after'].some(p => "
                                  "/[\\p{L}\\p{N}]/u.test(getComputedStyle(this, p).content.replace(/^(none|normal)$/, '')))}")
            if generated:
                found.add("a11y.contrast", "unknown", "generated text not examined")
    if len(texts) > MAX_TEXTS:
        found.add("a11y.contrast", "unknown", "too many texts")
    for node in texts[:MAX_TEXTS]:
        text = page.call({"nodeId": node}, _TEXT)
        if text is None:
            continue
        found.add("a11y.contrast", _text_status(text), text["where"])


def _focus(page, found):
    """Press Tab as a person would: every control must be reached, look different and let go."""
    total = page.evaluate(_BEFORE)
    stops = 0
    # Not `total`: a menu may open under the focus and add stops that nobody saw at the start.
    for _ in range(MAX_STOPS + 5):
        for kind in ("rawKeyDown", "keyUp"):
            page.send("Input.dispatchKeyEvent", {"type": kind, "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
        stop = page.evaluate(_STOP)
        if stop.get("end") or (stop["again"] and not stop["stuck"]):
            break
        if stop["stuck"]:
            if total > 1:
                found.add("a11y.focus", "fail", stop["where"] + " keeps the focus")
            break
        stops += 1
        if not stop["visible"]:
            found.add("a11y.focus", "fail" if stop["known"] else "unknown", stop["where"] + " shows no focus")
    if stops > MAX_STOPS:
        found.add("a11y.focus", "unknown", "too many controls")
    for missed in page.evaluate(_MISSED):
        found.add("a11y.focus", "unknown" if missed["planned"] or stops > MAX_STOPS else "fail",
                  missed["where"] + " not reached")


def _examine(chrome, page, found):
    for screen in (browser.MOBILE, browser.DESKTOP):
        view = chrome.open(page, screen)
        missing = view.incomplete()
        if missing:
            # Without its styles or scripts this is another page: neither good nor bad.
            raise browser.Unavailable(f"{missing} resources outside the folder or missing")
        lang, title, width = view.evaluate("[document.documentElement.lang, document.title,"
                                           " Math.max(innerWidth, document.documentElement.scrollWidth)]")
        found.add("a11y.lang", "pass" if _LANG.fullmatch(lang) else "fail", "html")
        found.add("a11y.title", "pass" if title.strip() else "fail", "title")
        if screen["mobile"]:
            found.add("ux.mobile_overflow", "pass" if width <= screen["width"] else "fail",
                      f"{width} px wide on a {screen['width']} px screen")
        _names(view, found)
        _contrast(view, found)
        _focus(view, found)
        if view.moved():
            raise browser.Unavailable("the page went elsewhere")
        view.close()


def examine(chrome, page):
    """{"checks": [...], "details": {...}} for one page, on a phone and on a desktop screen."""
    found = _Findings()
    try:
        _examine(chrome, page, found)
    except browser.Unavailable as error:
        return unavailable(error)
    return found.report()


def unavailable(error):
    found = _Findings()
    for check in IDS:
        found.add(check, "unknown", str(error))
    return found.report()


def audit(site, page="/index.html"):
    if page not in site:
        raise ValueError("page_not_in_site")
    try:
        with browser.Browser(site) as chrome:
            return examine(chrome, page)
    except browser.Unavailable as error:
        return unavailable(error)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.accessibility", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--page", default="index.html")
    args = parser.parse_args(argv)
    try:
        result = audit(browser.read_site(args.folder), "/" + args.page.lstrip("/"))
    except (ValueError, OSError):
        print("accessibility check refused", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
