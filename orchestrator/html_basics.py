"""Conservative offline check of four basic signals in one HTML page.

Anything that cannot be read with certainty is "unknown", never "pass".
"""
import json
import re
import sys
from html.parser import HTMLParser

MAX_CHARS = 1_000_000
_SIGNALS = (
    ("html.lang", True),
    ("html.title", True),
    ("html.description", False),
    ("html.h1", False),
)
_UNSUPPORTED = (
    "<svg", "<math", "<template", "<iframe", "<noscript", "<textarea", "<xmp",
    "<noembed", "<noframes", "<plaintext", "<frameset", "<![cdata[",
)
_OPENER = re.compile(r"<(!--|(?:title|script|style)(?=[\s/>]|\Z))", re.I | re.A)


def _blocks_are_clear(text):
    """Return False if a comment, title, script or style is unclosed or odd."""
    position = 0
    while True:
        opener = _OPENER.search(text, position)
        if opener is None:
            return True
        name = opener.group(1).lower()
        start = opener.end()
        if name == "!--":
            # Parsers disagree about "<!-->", "<!--->" and "--!>".
            if text.startswith((">", "->"), start):
                return False
            end = text.find("-->", start)
            if end < 0 or "--!>" in text[start:end]:
                return False
            position = end + 3
            continue
        closer = re.compile(r"</\s*" + name, re.I | re.A).search(text, start)
        if closer is None:
            return False
        strict = re.compile(
            "</" + name + r"[ \t\r\n\f]*>", re.I | re.A
        ).match(text, closer.start())
        if strict is None:
            return False
        block = text[start:closer.start()].lower()
        # A title holding "<" is read differently by different parsers.
        if name == "title" and "<" in block:
            return False
        # HTML's escaped script state can move the real end of a script.
        if name == "script" and "<!--" in block and "<script" in block:
            return False
        position = strict.end()


class _Signals(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.langs = []
        self.titles = []
        self.descriptions = []
        self.h1_count = 0
        self.in_title = False
        self.raw_element = None
        self.uncertain = False

    def handle_starttag(self, tag, attrs):
        first = {}
        for name, value in attrs:
            first.setdefault(name, value or "")
        if tag == "html":
            self.langs.append(first.get("lang", ""))
        elif tag == "title":
            self.titles.append("")
            self.in_title = True
        elif tag == "meta" and first.get("name", "").lower() == "description":
            self.descriptions.append(first.get("content", ""))
        elif tag == "h1":
            self.h1_count += 1
        elif tag in ("script", "style"):
            self.raw_element = tag

    def handle_startendtag(self, tag, attrs):
        # Browsers ignore the slash here, so what follows is ambiguous.
        if tag in ("title", "script", "style"):
            self.uncertain = True
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == self.raw_element:
            self.raw_element = None

    def handle_data(self, data):
        if self.in_title:
            self.titles[-1] += data


def _parse(text):
    """Return the parsed signals, or None when the page is not certain."""
    lowered = text.lower()
    if any(marker in lowered for marker in _UNSUPPORTED):
        return None
    if not _blocks_are_clear(text):
        return None
    parser = _Signals()
    try:
        parser.feed(text)
        # Markup still buffered here was never completed. Check before
        # close(), which may silently drop it.
        unfinished = "<" in parser.rawdata
        parser.close()
    except Exception:  # any parser failure means the page is unreadable
        return None
    if unfinished or parser.uncertain or parser.in_title or parser.raw_element:
        return None
    return parser


def check(text):
    """Return the four signal results for one HTML page."""
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        raise ValueError("text must be a string of at most 1000000 characters")
    page = _parse(text)
    if page is None:
        statuses = ["unknown"] * len(_SIGNALS)
    else:
        passed = (
            len(page.langs) == 1 and bool(page.langs[0].strip()),
            len(page.titles) == 1 and bool(page.titles[0].strip()),
            len(page.descriptions) == 1 and bool(page.descriptions[0].strip()),
            page.h1_count >= 1,
        )
        statuses = ["pass" if ok else "fail" for ok in passed]
    return [
        {"id": signal, "required": required, "status": status}
        for (signal, required), status in zip(_SIGNALS, statuses)
    ]


def main(argv):
    try:
        if len(argv) != 1:
            raise ValueError("expected one file")
        with open(argv[0], encoding="utf-8", newline="") as handle:
            text = handle.read(MAX_CHARS + 1)
        result = check(text)
    except (OSError, ValueError):
        print("html check refused", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
