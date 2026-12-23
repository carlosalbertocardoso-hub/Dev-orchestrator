"""Offline product-quality checks for a supplied HTML artifact.

Usage: python -m orchestrator.product_quality page.html --project PROJECT --task TASK
No network, LLM, browser, or publication. Static signals are not a full SEO/UX audit.
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

MAX_BYTES = 1_000_000


class PageSignals(HTMLParser):
    # Explicitly keep raw-text/RCDATA bodies opaque on supported Python versions.
    # Their contents are not document metadata or headings.
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "xmp", "iframe", "noembed", "noframes", "title")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.langs = []
        self.titles = []
        self.descriptions = []
        self.h1_count = 0
        self._title = None
        self._template_depth = 0
        self._foreign_roots = []

    def handle_starttag(self, tag, attrs):
        if self._foreign_roots:
            if tag in ("svg", "math"):
                self._foreign_roots.append(tag)
            return
        # Track foreign roots even inside suppressed template content.
        if tag in ("svg", "math"):
            self._foreign_roots.append(tag)
            return
        if tag == "template":
            self._template_depth += 1
        if self._template_depth:
            return
        # HTML retains the first occurrence of duplicate attributes.
        first_attrs = {}
        for name, value in attrs:
            first_attrs.setdefault(name, value)
        attrs = first_attrs
        if tag == "html":
            self.langs.append(attrs.get("lang") or "")
        elif tag == "title":
            if self._title is not None:
                self.titles.append("")
            self._title = []
        elif tag == "meta" and (attrs.get("name") or "").lower() == "description":
            self.descriptions.append(attrs.get("content") or "")
        elif tag == "h1":
            self.h1_count += 1

    def set_cdata_mode(self, elem, *args, **kwargs):
        # Python 3.14 adds escapable; preserve the parser's version-specific
        # arguments. Our explicit title CDATA mode decodes entities once below.
        # HTML raw-text/RCDATA rules must not consume foreign markup.
        if not self._foreign_roots:
            super().set_cdata_mode(elem, *args, **kwargs)

    def handle_startendtag(self, tag, attrs):
        # The slash closes a foreign element, not a non-void HTML element.
        if self._foreign_roots or tag in ("svg", "math"):
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)
            return
        self.handle_starttag(tag, attrs)
        if tag in self.CDATA_CONTENT_ELEMENTS:
            # HTMLParser does not enter text mode for the start/end callback.
            self.set_cdata_mode(tag)

    def handle_endtag(self, tag):
        if self._foreign_roots:
            if tag == self._foreign_roots[-1]:
                self._foreign_roots.pop()
            return
        if self._template_depth:
            if tag == "template":
                self._template_depth -= 1
            return
        if tag == "title" and self._title is not None:
            self.titles.append("".join(self._title))
            self._title = None

    def handle_data(self, data):
        if self._title is not None and not self._template_depth and not self._foreign_roots:
            # HTMLParser delivers raw title text in this explicit RCDATA context.
            self._title.append(unescape(data))


def _check(identifier, domain, required, passed, evidence):
    return {"id": identifier, "domain": domain, "required": required,
            "status": "unknown" if passed is None else "pass" if passed else "fail",
            "evidence": evidence}


def gate(checks):
    """Unknown required evidence never passes; advisory failures do not block."""
    required = [check for check in checks if check["required"]]
    if any(check["status"] == "fail" for check in required):
        return "fail"
    if not required or any(check["status"] != "pass" for check in required):
        return "unknown"
    return "pass"


def audit_html(raw, *, project, task, source):
    if not all(isinstance(value, str) and value.strip() for value in (project, task, source)):
        raise ValueError("project, task and source must be nonempty strings")
    if len(raw) > MAX_BYTES:
        raise ValueError("HTML exceeds offline audit size limit")
    report = {"schema_version": 1, "project": project, "task": task,
              "timestamp": datetime.now(timezone.utc).isoformat(),
              "source": {"kind": "local_html", "name": source,
                         "sha256": hashlib.sha256(raw).hexdigest()},
              "scope": "static HTML signals only; not rendered, indexed or live-verified"}
    page = PageSignals()
    try:
        page.feed(raw.decode("utf-8-sig"))
        page.close()
    except (UnicodeError, ValueError, AssertionError):
        page = None
    if page is None:
        checks = [_check("html.parse", "technical", True, None, "unable to parse UTF-8 HTML")]
    else:
        checks = [
            _check("html.lang", "accessibility", True,
                   len(page.langs) == 1 and bool(page.langs[0].strip()),
                   {"html_elements": len(page.langs), "nonempty_lang": sum(bool(x.strip()) for x in page.langs)}),
            _check("html.title", "seo", True,
                   len(page.titles) == 1 and bool(page.titles[0].strip()) and page._title is None,
                   {"closed_titles": len(page.titles), "nonempty_titles": sum(bool(x.strip()) for x in page.titles),
                    "unclosed_title": page._title is not None}),
            _check("html.description", "seo", False,
                   len(page.descriptions) == 1 and bool(page.descriptions[0].strip()),
                   {"description_tags": len(page.descriptions),
                    "nonempty_descriptions": sum(bool(x.strip()) for x in page.descriptions)}),
            _check("html.h1", "content", False, page.h1_count >= 1,
                   {"h1_elements": page.h1_count}),
        ]
    report.update(checks=checks, gate=gate(checks))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args(argv)
    try:
        with args.html.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        report = audit_html(raw, project=args.project, task=args.task, source=args.html.name)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"audit input unavailable: {exc}\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["gate"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
