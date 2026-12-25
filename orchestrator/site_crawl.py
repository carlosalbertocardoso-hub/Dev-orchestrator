"""Read a public website the way a search engine does, and save what it says in one file.

    python3 -m orchestrator.site_crawl https://www.example.com/ SNAPSHOT.json [--pages 200] [--pause 0.3]

It only reads: plain GET requests, one at a time, to that host (with and without www), never a form. It obeys the
robots.txt of the site and does not run its scripts, so a page that needs them is seen empty, which is itself worth
knowing. The text of the pages is somebody else's: it is data, never an instruction.
Exit code: 0 done, 2 refused.
"""

import argparse
import datetime
import gzip
import http.client
import io
import ipaddress
import json
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

from . import seo

AGENT = "dvs-seo"
MAX_PAGES, MAX_BYTES, MAX_TEXT, MAX_HOPS, MAX_SITEMAPS = 200, 5_000_000, 20_000, 5, 20
TIMEOUT, PAUSE = 20, 0.3
MISSING = "/dvs-seo-pagina-que-no-existe"  # an address nobody publishes: the site must say so
_VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())
_AROUND = frozenset(("nav", "header", "footer", "aside"))  # repeated on every page
_IN_HEAD = frozenset("title meta link script style base noscript template".split())
_SILENT = frozenset(("script", "style", "template", "noscript", "svg"))
_BREAKS = frozenset("p div li ul ol h1 h2 h3 h4 h5 h6 section article main tr td th br figure blockquote dt dd".split())


class Unreachable(Exception):
    """No answer from the server: unknown, not a fault of the page."""


# --- one page ---------------------------------------------------------------

class _Page(HTMLParser):
    """The same fields `seo` reads in a browser, plus the main text and where each link is."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open, self.link, self.heading, self.script, self.words = [], None, None, None, []
        self.page = {"title": "", "base": False, "robots": [], "description": [], "canonical": [], "languages": [],
                     "h1": 0, "data": [], "links": [], "anchors": [], "images": 0, "images_without_alt": [],
                     "headings": [], "social": {}, "lang": None, "viewport": False}

    def _inside(self, names):
        return any(tag in names for tag in self.open)

    def handle_starttag(self, tag, attrs):
        page, attrs = self.page, {name: value or "" for name, value in reversed(attrs)}
        if "head" in self.open and tag not in _IN_HEAD and not self._inside(_SILENT):
            self.open = ["html"]  # </head> and <body> may be left out: anything visible ends the head
        if tag == "html":
            page["lang"] = attrs.get("lang") or page["lang"]
        elif tag == "base" and "href" in attrs:
            page["base"] = True
        elif tag == "meta":
            name, text = attrs.get("name", "").lower(), attrs.get("content", "")
            if name in ("robots", "googlebot"):
                page["robots"].append(text)
            elif name == "description":
                page["description"].append(text)
            elif name == "viewport":
                page["viewport"] = True
            elif attrs.get("property", "").lower() in ("og:title", "og:image"):
                page["social"][attrs["property"].lower()] = text
        elif tag == "link":
            rel = attrs.get("rel", "").lower().split()
            if "canonical" in rel:
                page["canonical"].append(attrs.get("href", ""))
            elif "alternate" in rel and "hreflang" in attrs:
                page["languages"].append([attrs["hreflang"], attrs.get("href", "")])
        elif tag == "a" and "href" in attrs:
            page["links"].append(attrs["href"])
            self.link = {"href": attrs["href"], "text": attrs.get("aria-label", ""),
                         "around": self._inside(_AROUND), "label": "aria-label" in attrs}
            page["anchors"].append(self.link)
        elif tag == "img" and not self._inside(("noscript",)):
            page["images"] += 1
            if "alt" not in attrs:
                page["images_without_alt"].append(attrs.get("src", "")[:200])
            elif self.link and not self.link["label"]:
                self.link["text"] += " " + attrs["alt"]
        elif tag == "script" and attrs.get("type", "").strip().lower() == "application/ld+json":
            self.script = []
        elif tag in ("h1", "h2", "h3") and not self._inside(_SILENT):
            self.heading = [tag, ""]
        if tag in _BREAKS:
            self.words.append(" ")
        if tag not in _VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and tag in _SILENT | {"path"}:  # <svg/> closes itself; <div/> does not
            self.open.pop()

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            self.page["data"].append("".join(self.script))
            self.script = None
        elif tag == "a" and self.link:
            self.link = None
        elif self.heading and tag == self.heading[0]:
            text = " ".join(self.heading[1].split())
            if text:
                self.page["h1"] += tag == "h1"
                self.page["headings"].append([tag, text[:200]])
            self.heading = None
        if tag in _BREAKS:
            self.words.append(" ")
        if tag in self.open:  # whatever was left open inside is closed with it
            while self.open.pop() != tag:
                pass

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)
        if self._inside(_SILENT):
            return
        if "title" in self.open:
            self.page["title"] += data
            return
        if self.heading:
            self.heading[1] += data
        if self.link and not self.link["label"]:
            self.link["text"] += data
        if "head" not in self.open and not self._inside(_AROUND):
            self.words.append(data)


def read_page(text):
    parser = _Page()
    parser.feed(text)
    parser.close()
    page = parser.page
    words = " ".join("".join(parser.words).split())
    page.update(title=" ".join(page["title"].split()), words=len(words.split()), text=words[:MAX_TEXT])
    for anchor in page["anchors"]:
        anchor["text"] = " ".join(anchor["text"].split())[:200]
        del anchor["label"]
    return page


# --- the network ------------------------------------------------------------

class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # each hop is followed, and written down, by `follow`


_OPENER = urllib.request.build_opener(_Stay)


def get(url):
    """(status, {header: value}, bytes, milliseconds) of one GET. Redirects are answers, not followed."""
    request = urllib.request.Request(url, headers={"User-Agent": f"Mozilla/5.0 (compatible; {AGENT}/1.0)",
                                                   "Accept": "text/html,application/xml;q=0.9,*/*;q=0.5"})
    start = time.monotonic()
    try:
        try:
            answer = _OPENER.open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as error:
            answer = error
        with answer:
            waited = round((time.monotonic() - start) * 1000)
            body = answer.read(MAX_BYTES + 1)
            # A header may come several times; the last one alone could hide a noindex.
            headers = {k.lower(): ", ".join(answer.headers.get_all(k)) for k in answer.headers}
            return answer.status, headers, body, waited
    except (OSError, http.client.HTTPException) as error:
        raise Unreachable(type(error).__name__) from None


def _site(address):
    """The root and both of its names. An address inside a private network is refused."""
    root = seo.address(address)
    host = urlsplit(root).hostname
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("address")
    if "." not in host or host.endswith((".local", ".internal", ".localhost")) or urlsplit(root).port:
        raise ValueError("address")
    return root, {host, host.removeprefix("www."), "www." + host.removeprefix("www.")}


def clean(url):
    """One spelling for each page: no fragment, never an empty path, accents encoded."""
    parts = urlsplit(url)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}" + (f"?{parts.query}" if parts.query else "")


def follow(url, hosts, fetch):
    """[[address, status], ...] until something that is not a redirect, leaves the site or repeats."""
    chain = []
    for _ in range(MAX_HOPS):
        try:
            status, headers, _, _ = fetch(url)
        except Unreachable as error:
            return chain + [[url, str(error)]]
        chain.append([url, status])
        if status not in (301, 302, 303, 307, 308) or "location" not in headers:
            break
        url = clean(seo.join(url, headers["location"]))
        if urlsplit(url).hostname not in hosts or url in [u for u, _ in chain]:
            return chain + [[url, "outside" if urlsplit(url).hostname not in hosts else "loop"]]
    return chain


def _sitemaps(root, robots, hosts, fetch):
    """The sitemaps robots.txt names, or the usual one, with the ones inside an index."""
    named = [line.split(":", 1)[1].strip() for line in robots.splitlines() if line.lower().startswith("sitemap:")]
    waiting, found = deque(named or [root + "sitemap.xml"]), []
    while waiting and len(found) < MAX_SITEMAPS:
        url = waiting.popleft()
        if urlsplit(seo.join(url, "")).hostname not in hosts or url in [s["url"] for s in found]:
            continue
        try:
            status, _, body, _ = fetch(url)
        except Unreachable as error:
            found.append({"url": url, "status": str(error), "text": ""})
            continue
        if url.endswith(".gz") and status == 200:
            try:
                with gzip.open(io.BytesIO(body)) as packed:
                    body = packed.read(MAX_BYTES + 1)
            except (OSError, EOFError):
                body = b""
        text = body[:MAX_BYTES].decode("utf-8", "replace") if status == 200 else ""
        found.append({"url": url, "status": status, "text": text, "named": url in named})
        if "<sitemapindex" in text and "<!doctype" not in text.lower() and "<!entity" not in text.lower():
            try:
                waiting.extend((loc.text or "").strip() for loc in ET.fromstring(text).findall(".//{*}loc"))
            except ET.ParseError:
                pass
    return found


def crawl(address, most=MAX_PAGES, pause=PAUSE, fetch=get, now=None):
    """The snapshot of the site. `fetch` can be replaced, so that the tests need no network."""
    root, hosts = _site(address)
    if type(most) is not int or not 0 < most <= 2000 or pause < 0:
        raise ValueError("limits")

    def ask(url):
        time.sleep(pause)
        return fetch(url)

    status, _, body, _ = ask(root + "robots.txt")  # without an answer here there is nothing to say
    if status >= 500:
        raise Unreachable("robots.txt")  # a crawler must take this as a closed door
    robots = body.decode("utf-8", "replace") if status == 200 else ""
    maps = _sitemaps(root, robots, hosts, ask)
    listed = [clean(loc) for sitemap in maps if "<urlset" in sitemap["text"]
              for loc in seo.sitemap_addresses(sitemap["text"]) if seo.join(loc, "")]
    host = urlsplit(root).hostname
    other = next(iter(hosts - {host, host.removeprefix("www.")}), None) or host.removeprefix("www.")
    probes = {"http": follow(f"http://{host}/", hosts, ask), "other_name": follow(f"https://{other}/", hosts, ask),
              "missing": follow(urljoin(root, MISSING), hosts, ask)}
    waiting, seen, pages, skipped = deque([root] + listed), {root}, {}, []
    seen.update(listed)
    waiting = deque(dict.fromkeys(waiting))
    while waiting and len(pages) < most:
        url = waiting.popleft()
        parts = urlsplit(url)
        if parts.netloc != urlsplit(root).netloc or parts.scheme != "https" or parts.query:
            skipped.append(url)  # another name of the site, or endless variants of the same page
            continue
        if seo.blocked(robots, parts.path, AGENT):
            pages[parts.path] = {"status": "robots"}
            continue
        try:
            status, headers, body, waited = ask(url)
        except Unreachable as error:
            pages[parts.path] = {"status": str(error)}
            continue
        entry = pages[parts.path] = {"status": status, "ms": waited, "bytes": len(body),
                                     "type": headers.get("content-type", "").split(";")[0].strip().lower(),
                                     "headers": {k: headers[k] for k in ("x-robots-tag",) if k in headers}}
        found = []
        if 300 <= status < 400 and "location" in headers:
            entry["to"] = clean(seo.join(url, headers["location"]))
            found = [entry["to"]]
        elif status == 200 and entry["type"] in ("text/html", "application/xhtml+xml"):
            entry["page"] = read_page(body[:MAX_BYTES].decode("utf-8", "replace"))
            if not entry["page"]["base"]:
                found = [seo.join(url, a["href"]) for a in entry["page"]["anchors"]]
        for link in found:
            link = clean(link)
            inside = link.startswith(("https:", "http:")) and urlsplit(link).hostname in hosts
            if inside and link not in seen and not urlsplit(link).path.startswith("/cdn-cgi/"):
                seen.add(link)
                waiting.append(link)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return {"schema": 1, "address": root, "taken_at": now.isoformat(timespec="seconds"), "robots": robots,
            "sitemaps": maps, "listed": list(dict.fromkeys(listed)), "probes": probes, "pages": pages,
            "skipped": sorted(set(skipped))[:100], "left": len(waiting)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.site_crawl", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("address")
    parser.add_argument("snapshot")
    parser.add_argument("--pages", type=int, default=MAX_PAGES)
    parser.add_argument("--pause", type=float, default=PAUSE)
    args = parser.parse_args(argv)
    try:
        result = crawl(args.address, args.pages, args.pause)
        Path(args.snapshot).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except (ValueError, OSError, Unreachable) as error:
        print(f"crawl refused: {type(error).__name__} {error}", file=sys.stderr)
        return 2
    print(f"{len(result['pages'])} pages read, {result['left']} left")
    return 0


if __name__ == "__main__":
    sys.exit(main())
