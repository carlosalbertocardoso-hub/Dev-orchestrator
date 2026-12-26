"""Technical SEO of every page of a local site, read after its scripts have run.

It is used through `orchestrator.quality`. The site is a folder; `address` is where it will be
public, for example https://example.test/. Nothing is requested from that address: whether the real
server answers well is only known from saved `responses`, and whether Google indexes a page is not
known at all. Missing evidence is `unknown`.
"""

import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urljoin, urlsplit

from . import browser, sitemap_check

IDS = ("seo.indexable", "seo.canonical", "seo.title", "seo.description", "seo.headings", "seo.links",
       "seo.structured_data", "seo.hreflang", "seo.status", "seo.sitemap")
MAX_PAGES, MAX_DETAILS = 200, 20
_LANGUAGE = re.compile(r"x-default|[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|[0-9]{3}))?", re.I)
_READ = """(() => {
  const all = (q, f) => [...document.querySelectorAll(q)].map(f), low = s => (s || '').toLowerCase();
  const metas = names => all('meta[name]', e => e).filter(e => names.includes(low(e.name))).map(e => e.content);
  return {title: document.title, base: !!document.querySelector('base[href]'),
    robots: metas(['robots', 'googlebot']), description: metas(['description']),
    canonical: all('link[rel~="canonical" i]', e => e.getAttribute('href') || ''),
    languages: all('link[rel~="alternate" i][hreflang]', e => [e.hreflang, e.getAttribute('href') || '']),
    h1: all('h1', e => e.textContent.trim()).filter(Boolean).length,
    data: all('script[type="application/ld+json" i]', e => e.textContent),
    links: all('a[href]', e => e.getAttribute('href'))};
})()"""


def address(text):
    """The root of the public site; anything else would make robots.txt and paths ambiguous."""
    parts = urlsplit(text)
    if parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/") \
            or parts.query or parts.fragment or "@" in parts.netloc:
        raise ValueError("address")
    return f"https://{parts.netloc.lower()}/"


def public(root, path, answers=()):
    """/a/index.html is published as /a/, or as /a when that is the address whose response was saved."""
    url = urljoin(root, path[:-len("index.html")] if path.endswith("/index.html") else path)
    bare = url.rstrip("/")
    return bare if url != root and url not in answers and bare in answers else url


def sitemap_addresses(text):
    """The addresses a sitemap lists; none if it cannot be read safely."""
    if "<!doctype" in text.lower() or "<!entity" in text.lower():
        return []
    try:
        found = ET.fromstring(text).findall("{*}url/{*}loc")
    except ET.ParseError:
        return []
    return [_rooted(loc.text.strip()) for loc in found if loc.text and loc.text.strip()]


def join(base, href):
    """`urljoin`, with nothing for an address so badly written that it cannot be read."""
    try:
        url = urljoin(base, href.strip())
        urlsplit(url).hostname
        return url
    except ValueError:
        return ""


def _rooted(url):
    """https://example.test and https://example.test/ are the same page."""
    return url + "/" if re.fullmatch(r"https?://[^/?#]+", url, re.I) else url


def blocked(robots, path, agent="googlebot"):
    """Does robots.txt forbid this path? Longest rule wins and a tie allows, as RFC 9309 says."""
    groups, names, rules = {}, [], None
    for line in robots.splitlines():
        key, colon, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if not colon:
            continue
        if key == "user-agent":
            if rules is not None:
                names, rules = [], None
            names.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif key in ("allow", "disallow") and names:
            rules = True
            if value:
                for name in names:
                    groups[name].append((key == "allow", value))
    chosen = groups.get(agent, groups.get("*", []))
    matching = []
    for allow, rule in chosen:
        end = rule.endswith("$")
        pattern = ".*".join(re.escape(unquote(part)) for part in rule.rstrip("$").split("*"))
        if re.match(pattern + ("$" if end else ""), unquote(path)):
            matching.append((len(rule), allow))
    return bool(matching) and not max(matching)[1]


def _hidden(directives):
    # A header may name its robot first: "googlebot: noindex".
    return any(word.strip().lower().removeprefix("googlebot:").strip() in ("noindex", "none")
               for text in directives for word in text.split(","))


def _structured(text):
    """Valid JSON-LD that says what it describes. Whether it is true, a person must judge."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return False
    items = data if type(data) is list else [data]
    return bool(items) and all(type(i) is dict and "@context" in i and ("@type" in i or "@graph" in i) for i in items)


class _Findings:
    def __init__(self):
        self.failed, self.unknown = {i: [] for i in IDS}, {i: [] for i in IDS}

    def report(self, extra=()):
        checks = [{"id": i, "required": i == "seo.indexable",
                   "status": "fail" if self.failed[i] else "unknown" if self.unknown[i] else "pass"} for i in IDS]
        details = {i: list(dict.fromkeys(self.failed[i] or self.unknown[i]))[:MAX_DETAILS]
                   for i in IDS if self.failed[i] or self.unknown[i]}
        return {"checks": checks + list(extra), "details": details}


def _repeated(found, check, texts):
    seen = {}
    for path, text in texts.items():
        if not text.strip():
            found.failed[check].append(f"{path} has none")
        elif text.strip().lower() in seen:
            found.failed[check].append(f"{path} repeats {seen[text.strip().lower()]}")
        else:
            seen[text.strip().lower()] = path


def judge(pages, files, root, responses=None, private=()):
    """`pages`: {path: what the browser read}; `files`: {path: bytes} of the whole site."""
    found = _Findings()
    answers = responses or {}
    where = {**{urljoin(root, path): path for path in files}, **{public(root, path, answers): path for path in pages}}
    robots = files.get("/robots.txt", b"").decode("utf-8", "replace")
    hidden = set()
    for path, page in pages.items():
        url = public(root, path, answers)
        header = [v for k, v in answers.get(url, {}).get("headers", {}).items() if k.lower() == "x-robots-tag"]
        reasons = [reason for reason, bad in (("noindex", _hidden(page["robots"] + header)),
                                              ("robots.txt", blocked(robots, urlsplit(url).path))) if bad]
        if reasons:
            hidden.add(path)
        if path in private:
            if "noindex" not in reasons or "robots.txt" in reasons:
                # A crawler that may not read the page never sees its noindex.
                found.failed["seo.indexable"].append(f"{path} should be hidden with a readable noindex")
        elif reasons:
            found.failed["seo.indexable"].append(f"{path} hidden by {' and '.join(reasons)}")
    shown = {path: page for path, page in pages.items() if path not in hidden and path not in private}
    if not shown:
        for check in IDS[2:5]:
            found.unknown[check].append("no page to index")

    def target(page, path, href):
        """The file behind a link: a path, None if outside, or a reason to doubt."""
        url = _rooted(join(public(root, path, answers), href).split("#")[0])
        if not url.lower().startswith(("http:", "https:")) or urlsplit(url).netloc.lower() != urlsplit(root).netloc:
            return None, url
        url = url.split("?")[0]
        return where.get(unquote(url), False), url

    for path, page in pages.items():
        if page["base"]:
            for check in ("seo.canonical", "seo.links", "seo.hreflang"):
                found.unknown[check].append(f"{path} uses <base>")
            continue
        for href in page["links"]:
            file, url = target(page, path, href)
            if file is False:
                near = unquote(url).rstrip("/") + ".html" in where or unquote(url) + "/" in where
                (found.unknown if near else found.failed)["seo.links"].append(
                    f"{path} links to {urlsplit(url).path}" + (", which depends on the server" if near else ""))
    for path, page in shown.items():
        if not page["base"]:
            canonical = page["canonical"]
            if len(canonical) != 1:
                found.failed["seo.canonical"].append(f"{path} has {len(canonical)}")
            else:
                file, url = target(page, path, canonical[0])
                if not canonical[0].lower().startswith("https://") or file not in shown or unquote(url) != public(root, file, answers):
                    found.failed["seo.canonical"].append(f"{path} points to a wrong address")
        if not page["h1"]:
            found.failed["seo.headings"].append(f"{path} has no h1")
        if len(page["description"]) > 1:
            found.failed["seo.description"].append(f"{path} has several")
    _repeated(found, "seo.title", {p: page["title"] for p, page in shown.items()})
    _repeated(found, "seo.description", {p: (page["description"] or [""])[0] for p, page in shown.items()})
    for path, page in pages.items():
        if not all(map(_structured, page["data"])):
            found.failed["seo.structured_data"].append(path)
    _languages(found, shown, root, target)
    for path in shown:
        answer = answers.get(public(root, path, answers))
        if answer is None:
            found.unknown["seo.status"].append(f"{path} without a saved response")
        elif answer["status"] != 200:
            found.failed["seo.status"].append(f"{path} answers {answer['status']}")
    return found.report(_sitemap(found, files, shown, root, answers))


def _languages(found, shown, root, target):
    """Each language version must name itself and be named back by the others."""
    sets = {}
    for path, page in shown.items():
        if page["languages"] and not page["base"]:
            codes = [code.lower() for code, _ in page["languages"]]
            if len(set(codes)) != len(codes) or not all(_LANGUAGE.fullmatch(code) for code in codes):
                found.failed["seo.hreflang"].append(f"{path} has a wrong or repeated language")
            files = [target(page, path, href) for _, href in page["languages"]]
            if any(file is None for file, _ in files):
                found.unknown["seo.hreflang"].append(f"{path} names another site")
            sets[path] = {file for file, _ in files if file is not None}
    for path, others in sets.items():
        if path not in others:
            found.failed["seo.hreflang"].append(f"{path} does not name itself")
        for other in others - {path}:
            if path not in sets.get(other, ()):
                found.failed["seo.hreflang"].append(f"{path} is not named back")


def _sitemap(found, files, shown, root, answers=()):
    raw = files.get("/sitemap.xml")
    if raw is None:
        found.unknown["seo.sitemap"].append("no sitemap.xml")
        return []
    try:
        text = raw.decode("utf-8")
        checks = sitemap_check.check(text)
    except ValueError:
        found.failed["seo.sitemap"].append("unreadable sitemap.xml")
        return []
    if any(c["status"] != "pass" for c in checks[:2]):
        found.failed["seo.sitemap"].append("invalid sitemap.xml")
        return checks
    listed = {unquote(url) for url in sitemap_addresses(text)}
    wanted = {public(root, path, answers) for path in shown}
    found.failed["seo.sitemap"] += [f"{urlsplit(u).path} listed but not a page to index" for u in sorted(listed - wanted)]
    found.failed["seo.sitemap"] += [f"{urlsplit(u).path} not listed" for u in sorted(wanted - listed)]
    return checks


def unavailable(error):
    found = _Findings()
    for check in IDS:
        found.unknown[check].append(str(error))
    return found.report()


def examine(chrome, root, responses=None, private=()):
    """{"checks": [...], "details": {...}} for all the pages of the site that `chrome` serves."""
    paths = [path for path in chrome.site if path.endswith((".html", ".htm"))]
    if not set(private) <= set(paths):
        raise ValueError("private_page_not_in_site")
    if not paths or len(paths) > MAX_PAGES:
        return unavailable("no pages" if not paths else "too many pages")
    pages = {}
    try:
        for path in paths:
            view = chrome.open(path, browser.MOBILE)
            if view.incomplete():
                raise browser.Unavailable(f"{path} has resources outside the folder or missing")
            pages[path] = view.evaluate(_READ)
            if view.moved():
                raise browser.Unavailable(f"{path} went elsewhere")
            view.close()
    except browser.Unavailable as error:
        return unavailable(error)
    return judge(pages, chrome.site, root, responses, private)
