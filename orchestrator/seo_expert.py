"""The SEO expert: every lever that can improve the free visits of a site, reviewed, with proof and in order.

    python3 -m orchestrator.site_crawl https://www.example.com/ SNAPSHOT.json
    python3 -m orchestrator.seo_expert SNAPSHOT.json [--search META.json EXPORT] [--search-before META.json EXPORT]
            [--review REVIEW.json] [--previous REPORT.json] [--news NEWS.json] [--json REPORT.json]
    python3 -m orchestrator.seo_expert --template    # an empty review, with what has to be looked at in each lever

The levers are in seo_levers.json, each with an official source. The program checks by itself the ones that can be
read in the site or in a Search Console export. The rest need judgement: a session looks at them, following
docs/seo-metodo.md, and writes what it saw in REVIEW.json. A lever nobody looked at is listed as such; it
never counts as good. The order is impact by confidence divided by effort; the first two are estimates.
Golden rule: search engines change, so the official sources in "watch" are read every week and written in NEWS.json.
The report says so at the top when one of them was not read in the last 7 days; it never presents old advice as current.
It changes nothing, contacts nobody and promises no position: nobody outside Google knows how it orders results.
Exit code: 0 done, 2 refused.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from . import data_contract, priority, search_console, seo, sitemap_check
from .data_contract import has_personal_data, is_text, parse_date, read_json, require
from .radar import TRUST
from .redaction import has_secret

LEVERS = Path(__file__).with_name("seo_levers.json")
STATUSES = ("good", "improve", "unknown", "not_applicable")
READERS = {"crawl": "rastreo", "search": "Search Console", "session": "experto"}
_LEVER = {"id", "area", "name", "by", "impact", "effort", "who", "source", "how", "action"}
_ENTRY = {"lever", "status", "seen", "action", "impact", "effort"}
MOST_ACTIONS, MOST_DETAILS = 10, 8
# The owner asked on 26/12/2026 that the expert is never more than a week behind.
NEWS_DAYS, NEWS_SHOWN = 7, 31
# Proposed limits, not rules of any search engine.
MIN_WORDS, MAX_DEPTH, SAME_TEXT, OLD_DAYS, FIRST_PAGE = 50, 3, 0.5, 365, 10.0
LOW_CTR = 0.01
ANSWERING = ("OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Claude-SearchBot", "Bingbot")
EMPTY_ANCHORS = {"", "aquí", "aqui", "haz clic aquí", "clic aquí", "leer más", "leer mas", "ver más", "ver mas", "más",
                 "más información", "saber más", "click here", "here", "read more", "learn more", "more"}
_PERMANENT = (301, 308)
_ARTICLES = {"Article", "BlogPosting", "NewsArticle"}


def load(path=LEVERS):
    data = read_json(Path(path).read_text(encoding="utf-8"))
    require(set(data) == {"schema", "watch", "levers", "myths"} and data["schema"] == 1, "levers_schema")
    require(data["watch"] and all(set(w) == {"name", "url"} and w["url"].startswith("https://") for w in data["watch"]),
            "watch_sources")
    for lever in data["levers"]:
        require(set(lever) == _LEVER and lever["by"] in READERS and lever["who"] in ("dvs", "owner"), "lever_keys")
        require(all(type(lever[k]) is int and 1 <= lever[k] <= 5 for k in ("impact", "effort")), "lever_numbers")
        source = lever["source"]
        require(set(source) == {"kind", "url", "read_at"} and source["kind"] in TRUST
                and source["url"].startswith("https://"), "lever_source")
        parse_date(source["read_at"], "lever_read_at")
    require(len({lever["id"] for lever in data["levers"]}) == len(data["levers"]), "repeated_levers")
    return data


# --- what the crawl says ----------------------------------------------------

class _Site:
    """The snapshot, with the questions the checks ask it."""

    def __init__(self, snapshot, today):
        require(type(snapshot) is dict and snapshot.get("schema") == 1, "snapshot_schema")
        self.root, self.today = seo.address(snapshot["address"]), today
        self.robots, self.probes, self.left = snapshot["robots"], snapshot["probes"], snapshot["left"]
        # One spelling, the readable one, as `seo` uses.
        self.sitemaps, self.pages = snapshot["sitemaps"], {unquote(path): e for path, e in snapshot["pages"].items()}
        self.html = {path: e["page"] for path, e in self.pages.items() if "page" in e}
        host = urlsplit(self.root).netloc
        self.listed = {unquote(urlsplit(url).path) for url in snapshot["listed"] if urlsplit(url).netloc == host}
        self.strange = [url for url in snapshot["listed"] if urlsplit(url).netloc != host or urlsplit(url).query]
        hidden = {path for path, page in self.html.items()
                  if seo._hidden(page["robots"] + list(self.pages[path]["headers"].values()))}
        # Hidden with noindex and left out of the sitemap: on purpose. Never the home page.
        self.private = hidden - self.listed - {"/"}
        self.shown = {path: page for path, page in self.html.items()
                      if path not in hidden and not seo.blocked(self.robots, path) and self._own(path, page)}
        files = {path: b"" for path, e in self.pages.items() if e["status"] == 200}
        files["/robots.txt"] = self.robots.encode()
        single = [s for s in self.sitemaps if "<urlset" in s["text"]]
        if single:  # several are read as one
            files["/sitemap.xml"] = _joined(snapshot["listed"]) if len(self.sitemaps) > 1 else single[0]["text"].encode()
        answers = {urljoin(self.root, path): {"status": e["status"], "headers": e.get("headers", {})}
                   for path, e in self.pages.items() if type(e["status"]) is int}
        # A canonical to another page is judged; that page, not this one, is the one to look at afterwards.
        self.technical = seo.judge(self.html, files, self.root, answers, sorted(self.private)) if self.html \
            else seo.unavailable("no page could be read")
        self.into = self._incoming()

    def _own(self, path, page):
        """False when it says that another page is the main one."""
        named = [seo._rooted(seo.join(urljoin(self.root, path), href)) for href in page["canonical"]]
        return len(named) != 1 or unquote(named[0]) == unquote(urljoin(self.root, path))

    def _incoming(self):
        """{path: [(from, text, inside the content)]} of the internal links, also through a redirection."""
        into = {path: [] for path in self.pages}
        for path, page in self.html.items():
            for anchor in page["anchors"]:
                url, passed = seo.join(urljoin(self.root, path), anchor["href"]), set()
                while urlsplit(url).netloc.lower() == urlsplit(self.root).netloc:
                    target = unquote(urlsplit(url).path) or "/"
                    if target not in into or target in passed:
                        break
                    passed.add(target)
                    if target != path:
                        into[target].append((path, anchor["text"], not anchor["around"]))
                    url = self.pages[target].get("to", "")
        return into

    def depths(self):
        """How many clicks each page is from the home page."""
        out = {}
        for target, links in self.into.items():
            for origin, _, _ in links:
                out.setdefault(origin, set()).add(target)
        depth, waiting = {"/": 0}, ["/"]
        for path in waiting:
            for target in out.get(path, ()):
                if target not in depth:
                    depth[target] = depth[path] + 1
                    waiting.append(target)
        return depth

    def technical_result(self, check):
        status = {c["id"]: c["status"] for c in self.technical["checks"]}[check]
        details = self.technical["details"].get(check, [])
        return ("good" if status == "pass" else "improve" if status == "fail" else "unknown"), details


def _joined(urls):
    from xml.sax.saxutils import escape
    return ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>{escape(u)}</loc></url>" for u in urls) + "</urlset>").encode()


def _found(problems, unknown=()):
    """Problems win; without them, what could not be read keeps it from being good."""
    return ("improve", list(problems)) if problems else ("unknown", list(unknown)) if unknown else ("good", [])


def _indexable(site):
    """Works even when nothing could be read, because a closed door is then the reason."""
    problems = [f"robots.txt cierra {path} a Google" for path in sorted(site.listed | {"/"})
                if seo.blocked(site.robots, path)]
    if not site.html:
        return _found(problems, ["no se pudo leer ninguna página"])
    status, details = site.technical_result("seo.indexable")
    problems += [d for d in details if status == "improve" and "robots.txt" not in d]
    doubts = [] if site.listed else [f"{path} lleva noindex y no hay sitemap que diga si es a propósito"
                                     for path in sorted(site.private)]
    return _found(problems, doubts)


def _status(site):
    problems, unknown = [], []
    for path, entry in site.pages.items():
        status = entry["status"]
        if type(status) is not int or status in (429, 503):
            if status != "robots":
                unknown.append(f"{path}: sin respuesta útil ({status})")
        elif status != 200:
            origins = [o for o, _, _ in site.into[path]]
            where = [f"enlazada desde {origins[0]}" + (f" y {len(set(origins)) - 1} más" if len(set(origins)) > 1 else "")
                     ] if origins else []
            where += ["en el sitemap"] if path in site.listed else []
            if where:
                problems.append(f"{path} responde {status}"
                                + (f" hacia {urlsplit(entry['to']).path}" if "to" in entry else "") + f", {', '.join(where)}")
    if site.left:
        unknown.append(f"quedaron {site.left} direcciones sin leer")
    return _found(problems, unknown)


def _redirects(site):
    problems, unknown = [], []
    for name in ("http", "other_name"):
        chain = site.probes[name]
        first, last = chain[0], chain[-1]
        if type(first[1]) is not int:
            unknown.append(f"{first[0]} no respondió")  # the other name may simply not exist
        elif last[0] != site.root or last[1] != 200:
            problems.append(f"{first[0]} acaba en {last[0]} ({last[1]})")
        elif len(chain) > 2:
            problems.append(f"{first[0]} da {len(chain) - 1} saltos")
        elif len(chain) == 2 and first[1] not in _PERMANENT:
            problems.append(f"{first[0]} usa una redirección temporal ({first[1]})")
    return _found(problems, unknown)


def _missing(site):
    status = site.probes["missing"][-1][1]
    if status in (404, 410):
        return "good", []
    return ("improve", [f"una dirección inventada responde {status}"]) if type(status) is int else ("unknown", [])


def _sitemap(site):
    if not site.sitemaps or not site.listed:
        return "improve", ["no hay un sitemap que se pueda leer"]
    problems = [f"{s['url']} responde {s['status']}" for s in site.sitemaps if s["status"] != 200]
    if not any(s.get("named") for s in site.sitemaps):
        problems.append("robots.txt no lo cita")
    problems += [f"{url} no es una página de esta web" for url in site.strange]
    status, details = site.technical_result("seo.sitemap")
    if site.left:  # what was not read cannot be called missing
        details = [d for d in details if not d.startswith("/") or "not listed" in d]
    return _found(problems + (details if status == "improve" else []), details if status == "unknown" else ())


def _lastmod(site):
    import xml.etree.ElementTree as ET
    dates = {}
    for sitemap in site.sitemaps:
        if seo.sitemap_addresses(sitemap["text"]):
            for url in ET.fromstring(sitemap["text"]).findall("{*}url"):
                loc, date = url.find("{*}loc"), url.find("{*}lastmod")
                if loc is not None and loc.text:
                    dates[loc.text.strip()] = (date.text or "").strip() if date is not None else ""
    if not dates:
        return "unknown", ["no hay sitemap que leer"]
    without = [urlsplit(url).path or "/" for url, date in dates.items() if not date]
    if without:
        return "improve", [f"{len(without)} de {len(dates)} páginas sin fecha: " + ", ".join(without[:5])]
    if len(dates) > 3 and len(set(dates.values())) == 1:
        return "improve", ["todas las páginas tienen la misma fecha"]
    return "good", []


def _orphans(site):
    depth, problems = site.depths(), []
    for path in site.shown:
        if path == "/":
            continue
        if not site.into[path]:
            problems.append(f"{path} no recibe ningún enlace")
        elif path not in depth:
            problems.append(f"{path} no se alcanza desde la portada")
        elif depth[path] > MAX_DEPTH:
            problems.append(f"{path} está a {depth[path]} pulsaciones de la portada")
    # With pages left to read, the missing link may be in one of them.
    return ("unknown", [f"quedaron {site.left} direcciones sin leer"]) if site.left else _found(problems)


def _context(site):
    return _found([f"{path} solo recibe enlaces del menú o del pie" for path in site.shown
                   if path != "/" and site.into[path] and not any(inside for _, _, inside in site.into[path])])


def _anchors(site):
    found = {}
    for path, links in site.into.items():
        for origin, text, inside in links:
            if inside and text.strip(" .…→›»>").lower() in EMPTY_ANCHORS:
                found.setdefault((path, text or "vacío"), []).append(origin)
    return _found([f"«{text}» lleva a {path}, desde {origins[0]}" + (f" y {len(origins) - 1} más" if len(origins) > 1 else "")
                   for (path, text), origins in found.items()])


def _types(page):
    """Every (type, object) of the structured data, at any depth."""
    found, waiting = [], []
    for text in page["data"]:
        try:
            waiting.append(json.loads(text))
        except (ValueError, RecursionError):
            continue
    while waiting:
        item = waiting.pop()
        if type(item) is list:
            waiting.extend(item)
        elif type(item) is dict:
            names = item.get("@type")
            found += [(name, item) for name in (names if type(names) is list else [names]) if type(name) is str]
            waiting.extend(item.values())
    return found


def _structured(site):
    status, details = site.technical_result("seo.structured_data")
    problems = [f"{path} tiene JSON-LD no válido" for path in details] if status == "improve" else []
    if not any(page["data"] for page in site.shown.values()):
        problems.append("ninguna página tiene datos estructurados")
    for path, page in site.shown.items():
        articles = [(name, item) for name, item in _types(page) if name in _ARTICLES]
        if len(articles) == 1:  # several are a list of summaries, not the article itself
            for name, item in articles:
                lacks = [k for k in ("headline", "author", "datePublished", "image") if not item.get(k)]
                if lacks:
                    problems.append(f"{path}: {name} sin {', '.join(lacks)}")
    return _found(problems)


def _snippet(site):
    def closed(texts):
        words = [w.strip().lower().replace(" ", "") for text in texts for w in text.split(",")]
        return "nosnippet" in words or "max-snippet:0" in words
    return _found([f"{path} no deja mostrar un extracto" for path, page in site.shown.items()
                   if closed(page["robots"] + list(site.pages[path]["headers"].values()))])


def _duplicates(site):
    """Pairs that share half or more of their own words; what most pages repeat does not count."""
    sets = {}
    for path, page in site.shown.items():
        words = page["text"].lower().split()
        sets[path] = {" ".join(words[i:i + 5]) for i in range(len(words) - 4)}
    times = {}
    for pieces in sets.values():
        for piece in pieces:
            times[piece] = times.get(piece, 0) + 1
    common = max(3, len(sets) // 2)
    own = {path: {p for p in pieces if times[p] <= common} for path, pieces in sets.items()}
    problems, paths = [], sorted(own)
    for i, one in enumerate(paths):
        for other in paths[i + 1:]:
            # Against the longer one: a list that repeats a summary of other pages is not a copy of them.
            if min(len(own[one]), len(own[other])) >= MIN_WORDS:
                same = len(own[one] & own[other]) / max(len(own[one]), len(own[other]))
                if same >= SAME_TEXT:
                    problems.append((-same, f"{one} y {other} comparten el {same:.0%} del texto propio"))
    return _found([text for _, text in sorted(problems)])


def _fresh(site):
    problems, dated = [], 0
    for path, page in site.shown.items():
        dates = [str(item.get("dateModified") or item.get("datePublished") or "")[:10]
                 for name, item in _types(page) if name in _ARTICLES]
        for text in dates if len(dates) == 1 else ():
            try:
                age = (site.today - datetime.date.fromisoformat(text)).days
            except ValueError:
                continue
            dated += 1
            if age > OLD_DAYS:
                problems.append((-age, f"{path} no se revisa desde {text}"))
    return _found([text for _, text in sorted(problems)], () if dated else ["ningún artículo declara su fecha"])


def _simple(test, text):
    return lambda site: _found([f"{path} {text}" for path, page in site.shown.items() if test(page)])


def _images(site):
    return _found([f"{path}: {len(page['images_without_alt'])} sin texto, por ejemplo {page['images_without_alt'][0]}"
                   for path, page in site.shown.items() if page["images_without_alt"]])


def _social(site):
    problems = [f"{path} sin og:title u og:image" for path, page in site.shown.items()
                if not (page["social"].get("og:title") and page["social"].get("og:image"))]
    images = {}
    for path, page in site.shown.items():
        if [name for name, _ in _types(page) if name in _ARTICLES] and page["social"].get("og:image"):
            images.setdefault(page["social"]["og:image"], []).append(path)
    return _found(problems + [f"{len(paths)} artículos comparten la imagen {urlsplit(seo.join(site.root, image)).path}, como {paths[0]}"
                              for image, paths in images.items() if len(paths) > 2])


def _answering(site):
    return _found([f"robots.txt cierra la portada a {name}" for name in ANSWERING
                   if seo.blocked(site.robots, "/", name.lower())])


def _languages(site):
    if not any(page["languages"] for page in site.shown.values()):
        return "not_applicable", []
    return site.technical_result("seo.hreflang")


def _from_seo(check):
    return lambda site: site.technical_result(check)


CRAWL = {
    "crawl.indexable": _indexable, "crawl.status": _status, "crawl.redirects": _redirects,
    "crawl.missing": _missing, "crawl.canonical": _from_seo("seo.canonical"), "crawl.sitemap": _sitemap,
    "crawl.lastmod": _lastmod, "crawl.rendering": _simple(lambda p: p["words"] < MIN_WORDS, "apenas trae texto propio"),
    "links.orphans": _orphans, "links.context": _context, "links.anchors": _anchors,
    "page.title": _from_seo("seo.title"), "page.description": _from_seo("seo.description"),
    "page.headings": _from_seo("seo.headings"), "page.images": _images, "page.structured": _structured,
    "page.snippet": _snippet, "page.languages": _languages,
    "page.social": _social,
    "page.mobile": _simple(lambda p: not p["viewport"], "sin viewport"),
    "content.duplicates": _duplicates, "content.fresh": _fresh, "ai.crawlers": _answering,
}


# --- what Search Console says -----------------------------------------------

def _count(number):
    return f"{number:.0f}"


def _near(site, now, before):
    if "query" not in now:
        return "unknown", ["la exportación no trae consultas"]
    rows = search_console.report(now)["near_first_page"]
    if not rows and not any(r["impressions"] >= search_console.MIN_IMPRESSIONS and r["position"] < search_console.NEAR[0]
                            for r in search_console._by(now["query"], "query").values()):
        return "not_applicable", ["ninguna búsqueda con bastantes apariciones está cerca de la primera página"]
    return _found([f"«{r['query']}»: {_count(r['impressions'])} impresiones en la posición {r['position']:.1f}" for r in rows])


def _pages(site, now):
    """The rows of this very site: an export of the whole domain also has its http and other names."""
    return {unquote(urlsplit(url).path) or "/": row for url, row in search_console._by(now["page"], "page").items()
            if url.startswith(site.root) or url + "/" == site.root}


def _no_clicks(site, now, before):
    if "page" not in now:
        return "unknown", ["la exportación no trae páginas"]
    first = [(path, r) for path, r in _pages(site, now).items()
             if r["impressions"] >= search_console.MIN_IMPRESSIONS and r["position"] <= FIRST_PAGE]
    if not first:
        return "not_applicable", ["ninguna página con bastantes apariciones está en la primera página"]
    rows = [(path, r) for path, r in first if r["clicks"] / r["impressions"] < LOW_CTR]
    return _found([f"{path}: {_count(r['impressions'])} impresiones, {_count(r['clicks'])} clics, posición {r['position']:.1f}"
                   for path, r in sorted(rows, key=lambda row: -row[1]["impressions"])])


def _invisible(site, now, before):
    if "page" not in now:
        return "unknown", ["la exportación no trae páginas"]
    if "row_limit_reached" in now["page"]["limits"]:
        return "unknown", ["la exportación está cortada"]
    seen = _pages(site, now)
    if not seen:
        return "unknown", ["la exportación no es de esta web"]
    return _found([f"{path} no salió ni una vez" for path in sorted(site.listed & set(site.shown))
                   if not seen.get(path, {}).get("impressions")])


def _trend(site, now, before):
    if before is None:
        return "unknown", ["falta la exportación del periodo anterior"]
    require("total" in now and "total" in before, "no_daily_table_to_compare")
    change = data_contract.compare(before["total"], now["total"])  # refuses periods that cannot be compared
    shown, clicks = change["impressions"], change["clicks"]
    if shown["change"] is None or clicks["change"] is None:
        return "unknown", ["faltan días en la exportación"]
    text = (f"impresiones de {_count(shown['before'])} a {_count(shown['after'])}, "
            f"clics de {_count(clicks['before'])} a {_count(clicks['after'])}")
    return ("improve" if shown["change"] < 0 or clicks["change"] < 0 else "good"), [text]


SEARCH = {"search.near": _near, "search.no_clicks": _no_clicks, "search.invisible": _invisible, "search.trend": _trend}


# --- what the expert says ---------------------------------------------------

def check_review(review, levers, today):
    """Judgements with something seen behind each one; without it, a lever stays unknown."""
    require(type(review) is dict and set(review) == {"schema", "address", "date", "entries"}
            and review["schema"] == 1 and type(review["entries"]) is list, "review_schema")
    require(parse_date(review["date"], "review_date") <= today + datetime.timedelta(1), "review_date_in_the_future")
    known = {lever["id"]: lever for lever in levers}
    for entry in review["entries"]:
        require(type(entry) is dict and set(entry) == _ENTRY, "review_keys")
        name = entry["lever"]
        require(type(name) is str and name in known, "review_lever")
        require(known[name]["by"] == "session", f"measured_not_judged: {name}")
        require(type(entry["status"]) is str and entry["status"] in STATUSES, "review_status")
        require(type(entry["seen"]) is list and all(is_text(text) and len(text) <= 1000 for text in entry["seen"]),
                f"review_seen: {name}")
        require(entry["status"] == "unknown" or entry["seen"], f"review_without_proof: {name}")
        require(entry["action"] is None or is_text(entry["action"]) and len(entry["action"]) <= 1000, "review_action")
        require(entry["status"] != "improve" or entry["action"], f"review_without_action: {name}")
        for text in entry["seen"] + [entry["action"] or ""]:
            # The number of a law in its address looks like a phone number.
            require(not has_secret(text) and not has_personal_data(re.sub(r"https://[^\s@]+(?=\s|$)", "", text)),
                    f"review_private: {name}")
        for key in ("impact", "effort"):
            require(entry[key] is None or type(entry[key]) is int and 1 <= entry[key] <= 5, "review_numbers")
    require(len({e["lever"] for e in review["entries"]}) == len(review["entries"]), "repeated_review")
    return review


def template(levers, address="https://www.example.com/", today=None):
    today = today or datetime.date.today()
    return {"schema": 1, "address": address, "date": today.isoformat(), "entries": [
        {"lever": lever["id"], "status": "unknown", "seen": [], "action": f"{lever['how']}. {lever['action']}",
         "impact": None, "effort": None} for lever in levers if lever["by"] == "session"]}


# --- what changed in the search engines --------------------------------------

def check_news(news, watch, today):
    """What the official sources said, and which of them nobody has read this week."""
    read, changes = {}, []
    if news is not None:
        require(type(news) is dict and set(news) == {"schema", "sources", "changes"} and news["schema"] == 1
                and type(news["sources"]) is list and type(news["changes"]) is list, "news_schema")
        for source in news["sources"]:
            require(type(source) is dict and set(source) == {"url", "read_at"}, "news_source")
            day = parse_date(source["read_at"], "news_read_at")
            require(day <= today + datetime.timedelta(1), "news_date_in_the_future")
            read[source["url"]] = day
        for change in news["changes"]:
            require(type(change) is dict and set(change) == {"date", "title", "url", "effect"}
                    and all(is_text(change[k]) and len(change[k]) <= 500 for k in ("title", "url", "effect"))
                    and change["url"].startswith("https://"), "news_change")
            require(not any(has_secret(change[k]) for k in ("title", "effect")), "news_private")
            if (today - parse_date(change["date"], "news_date")).days <= NEWS_SHOWN:
                changes.append(dict(change))
    stale = [w["name"] for w in watch if w["url"] not in read or (today - read[w["url"]]).days > NEWS_DAYS]
    return {"stale": stale, "changes": sorted(changes, key=lambda c: c["date"], reverse=True)}


# --- the report -------------------------------------------------------------

def audit(snapshot, search=None, before=None, review=None, previous=None, today=None, catalog=None, news=None):
    today = today or datetime.date.today()
    catalog = load() if catalog is None else catalog
    levers, site = catalog["levers"], _Site(snapshot, today)
    entries = {}
    if review is not None:
        check_review(review, levers, today)
        require(seo.address(review["address"]) == site.root, "review_of_another_site")
        entries = {e["lever"]: e for e in review["entries"]}
    results = []
    for lever in levers:
        name, entry = lever["id"], entries.get(lever["id"])
        impact, effort, action = lever["impact"], lever["effort"], lever["action"]
        if lever["by"] == "crawl":
            status, seen = CRAWL[name](site) if site.html or name == "crawl.indexable" else ("unknown", ["no se pudo leer ninguna página"])
        elif lever["by"] == "search":
            status, seen = SEARCH[name](site, search, before) if search else ("unknown", ["falta la exportación"])
        elif entry:
            status, seen = entry["status"], entry["seen"]
            impact, effort = entry["impact"] or impact, entry["effort"] or effort
            action = entry["action"] or action
        else:
            status, seen = "unknown", ["nadie lo ha mirado"]
        results.append({"id": name, "area": lever["area"], "name": lever["name"], "by": lever["by"], "who": lever["who"],
                        "status": status, "seen": seen[:MOST_DETAILS], "more": max(0, len(seen) - MOST_DETAILS),
                        "action": action, "impact": impact, "effort": effort,
                        "confidence": TRUST[lever["source"]["kind"]], "source": lever["source"]["url"]})
    pending = {r["id"]: r for r in results if r["status"] == "improve"}
    # Nothing else matters for a page that Google cannot index.
    order = priority.rank([{"id": n, "impact": r["impact"], "confidence": r["confidence"], "effort": r["effort"],
                            "rule": "unblock" if n in ("crawl.indexable", "authority.penalty") else None}
                           for n, r in pending.items()])["ranked"]
    report = {"schema": 1, "address": site.root, "date": today.isoformat(), "crawled_at": snapshot["taken_at"],
              "pages": len(site.html), "counts": {s: sum(r["status"] == s for r in results) for s in STATUSES},
              "actions": [{"id": o["id"], "score": o["score"]} for o in order], "levers": results, "change": None,
              "news": check_news(news, catalog["watch"], today)}
    if previous is not None:
        require(type(previous) is dict and previous.get("schema") == 1 and previous.get("address") == site.root,
                "previous_of_another_site")
        old = {r["id"]: r["status"] for r in previous["levers"]}
        report["change"] = {"since": previous["date"], "levers": [
            {"id": r["id"], "before": old[r["id"]], "now": r["status"]}
            for r in results if r["id"] in old and old[r["id"]] != r["status"]]}
    return report


_WORDS = {"good": "bien", "improve": "por mejorar", "unknown": "sin comprobar", "not_applicable": "no procede"}


def markdown(report, catalog=None):
    levers, counts = {r["id"]: r for r in report["levers"]}, report["counts"]

    def plain(text):  # words of the site must not become formatting
        return " ".join(str(text).replace("`", "'").replace("|", "/").replace("<", "‹").split())
    lines = [f"# SEO de {urlsplit(report['address']).netloc}, {report['date']}", "",
             f"{len(levers)} palancas en {report['pages']} páginas: " + ", ".join(
                 f"{counts[s]} {_WORDS[s]}" for s in STATUSES if counts[s]) + "."]
    news = report["news"]
    if news["stale"]:
        lines += ["", "**Aviso: sin revisar en los últimos 7 días: " + "; ".join(news["stale"]) +
                  ". No des por actuales los consejos hasta revisarlo.**"]
    if news["changes"]:
        lines += ["", "## Qué ha cambiado en los buscadores", ""]
        lines += [f"- {c['date']}: {plain(c['title'])}. {plain(c['effect'])} ([fuente]({c['url']}))." for c in news["changes"]]
    if report["change"]:
        moved = report["change"]["levers"]
        lines += ["", f"## Desde el {report['change']['since']}", ""]
        lines += [f"- {levers[m['id']]['name']}: de {_WORDS[m['before']]} a {_WORDS[m['now']]}." for m in moved] or ["Sin cambios."]
    lines += ["", "## Qué hacer, por orden", ""]
    for number, action in enumerate(report["actions"][:MOST_ACTIONS], 1):
        r = levers[action["id"]]
        lines += [f"{number}. **{r['name']}.** {plain(r['action'])}" + (" *(lo hace el propietario)*" if r["who"] == "owner" else ""),
                  f"   - {'; '.join(map(plain, r['seen']))}" + (f"; y {r['more']} más" if r["more"] else "")]
    if not report["actions"]:
        lines.append("Nada de lo comprobado necesita cambios.")
    if len(report["actions"]) > MOST_ACTIONS:
        lines += ["", "Después: " + "; ".join(levers[a["id"]]["name"] for a in report["actions"][MOST_ACTIONS:]) + "."]
    unknown = [r for r in report["levers"] if r["status"] == "unknown"]
    if unknown:
        lines += ["", "## Sin comprobar", ""]
        lines += [f"- {r['name']} ({READERS[r['by']]}): {plain(r['seen'][0]) if r['seen'] else 'sin datos'}" for r in unknown]
    lines += ["", "## Bien", "", "; ".join(r["name"] for r in report["levers"] if r["status"] == "good") + ".",
              "", "## En qué no gastar tiempo", ""]
    lines += [f"- {m['text']}: {m['why']} ([fuente]({m['url']}))." for m in (catalog or load())["myths"]]
    lines += ["", "El orden es impacto por confianza entre esfuerzo; impacto y esfuerzo son estimaciones. "
              "Nadie puede prometer una posición en Google."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.seo_expert", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("snapshot", nargs="?")
    parser.add_argument("--search", nargs=2, metavar=("META", "EXPORT"))
    parser.add_argument("--search-before", nargs=2, metavar=("META", "EXPORT"))
    parser.add_argument("--review")
    parser.add_argument("--previous")
    parser.add_argument("--news")
    parser.add_argument("--json", metavar="REPORT")
    parser.add_argument("--template", action="store_true")
    args = parser.parse_args(argv)

    def read(path):
        return read_json(Path(path).read_text(encoding="utf-8")) if path else None

    def export(pair):
        return search_console.build(read(pair[0]), pair[1]) if pair else None
    try:
        if args.template:
            print(json.dumps(template(load()["levers"]), indent=1, ensure_ascii=False))
            return 0
        require(args.snapshot, "snapshot_needed")
        report = audit(read(args.snapshot), export(args.search), export(args.search_before), read(args.review),
                       read(args.previous), news=read(args.news))
        if args.json:
            Path(args.json).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"seo expert refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    print(markdown(report), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
