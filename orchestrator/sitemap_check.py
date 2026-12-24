"""Offline check of one saved sitemap.xml, in the quality gate's check format."""
import json
import sys
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

_MAX_CHARS = 5_000_000
_NAMESPACE = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
_REFUSED = 2


def _result(format_status, urls_status, unique_status):
    return [
        {"id": "seo.sitemap.format", "required": True, "status": format_status},
        {"id": "seo.sitemap.urls", "required": True, "status": urls_status},
        {"id": "seo.sitemap.unique", "required": False, "status": unique_status},
    ]


def _is_web_url(value):
    # urlsplit silently drops tabs and newlines, so reject them beforehand.
    if any(char.isspace() or not char.isprintable() for char in value):
        return False
    try:
        parts = urlsplit(value)
        parts.port  # raises ValueError for a malformed port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def check(text):
    """Return the three sitemap checks for the given XML text."""
    if type(text) is not str:
        raise ValueError("text must be a str")
    if len(text) > _MAX_CHARS:
        raise ValueError("text is too long")
    # Refuse DTDs and entities before parsing, to rule out entity expansion.
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise ValueError("DTD and entity declarations are not accepted")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError, LookupError):
        return _result("fail", "unknown", "unknown")
    if root.tag != _NAMESPACE + "urlset":
        return _result("fail", "unknown", "unknown")

    urls = root.findall(_NAMESPACE + "url")
    if not urls:
        return _result("pass", "fail", "unknown")
    values = []
    for url in urls:
        locs = url.findall(_NAMESPACE + "loc")
        # A loc with child elements is not a plain URL.
        if len(locs) != 1 or len(locs[0]):
            return _result("pass", "fail", "unknown")
        value = (locs[0].text or "").strip()
        if not _is_web_url(value):
            return _result("pass", "fail", "unknown")
        values.append(value)
    unique = "pass" if len(set(values)) == len(values) else "fail"
    return _result("pass", "pass", unique)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("expected one file")
        with open(args[0], encoding="utf-8") as handle:
            # One character over the limit is enough for check() to refuse.
            text = handle.read(_MAX_CHARS + 1)
        result = check(text)
    except Exception:
        # A traceback could leak the input.
        print("sitemap check refused", file=sys.stderr)
        return _REFUSED
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
