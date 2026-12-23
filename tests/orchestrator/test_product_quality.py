import hashlib
import unittest

from orchestrator.product_quality import MAX_BYTES, audit_html, gate


class ProductQualityTests(unittest.TestCase):
    def audit(self, raw):
        return audit_html(raw, project="fixture-project", task="quality-1", source="fixture.html")

    def test_valid_static_signals_with_evidence(self):
        raw = b'<html lang="es"><head><title>Example</title><meta name="description" content="Test"></head><body><h1>Example</h1></body></html>'
        result = self.audit(raw)
        self.assertEqual(result["gate"], "pass")
        self.assertEqual(result["source"]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["project"], "fixture-project")
        self.assertTrue(all(x["status"] == "pass" for x in result["checks"]))

    def test_missing_required_signal_blocks(self):
        self.assertEqual(self.audit(b'<html><title>Example</title></html>')["gate"], "fail")
        self.assertEqual(self.audit(b'<html lang="es"><title> </title></html>')["gate"], "fail")
        self.assertEqual(self.audit(b'<html lang="es"><title>Unclosed')["gate"], "fail")

    def test_advisory_missing_does_not_block(self):
        result = self.audit(b'<html lang="es"><title>Example</title></html>')
        self.assertEqual(result["gate"], "pass")
        self.assertEqual([x["status"] for x in result["checks"] if not x["required"]], ["fail", "fail"])

    def test_duplicate_title_blocks(self):
        self.assertEqual(self.audit(b'<html lang="es"><title>One</title><title>Two</title></html>')["gate"], "fail")

    def test_template_signals_are_not_counted(self):
        self.assertEqual(self.audit(b'<html lang="es"><template><title>Hidden</title></template></html>')["gate"], "fail")

    def test_foreign_titles_do_not_affect_document_title(self):
        svg = b'<svg><title>Icon</title></svg>'
        math = b'<math><title>Symbol</title></math>'
        page = b'<html lang="en"><head><title>Page</title></head><body>'
        self.assertEqual(self.audit(page + svg + math + b'</body></html>')["gate"], "pass")
        self.assertEqual(self.audit(b'<html lang="en"><body>' + svg + b'</body></html>')["gate"], "fail")
        self.assertEqual(self.audit(b'<html lang="en"><svg/><title>Page</title></html>')["gate"], "pass")

    def test_duplicate_attributes_follow_first_occurrence(self):
        self.assertEqual(self.audit(b'<html lang="" lang="en"><title>Page</title></html>')["gate"], "fail")
        self.assertEqual(self.audit(b'<html lang="en" lang=""><title>Page</title></html>')["gate"], "pass")
        result = self.audit(b'<html lang="en"><title>Page</title><meta name="description" content="" content="Second"></html>')
        self.assertEqual(next(x for x in result["checks"] if x["id"] == "html.description")["status"], "fail")

    def test_text_only_elements_do_not_supply_document_signals(self):
        for tag in (b"textarea", b"xmp", b"iframe", b"noembed", b"noframes"):
            with self.subTest(tag=tag):
                hidden = b"<" + tag + b'><title>Fake</title><h1>Fake</h1><meta name="description" content="Fake"></' + tag + b">"
                result = self.audit(b'<html lang="en">' + hidden + b"</html>")
                self.assertEqual(result["gate"], "fail")
                self.assertEqual(next(x for x in result["checks"] if x["id"] == "html.h1")["status"], "fail")
                self.assertEqual(next(x for x in result["checks"] if x["id"] == "html.description")["status"], "fail")
                self.assertEqual(self.audit(b'<html lang="en"><title>Real</title>' + hidden + b"</html>")["gate"], "pass")

    def test_title_rcdata_is_not_markup_and_decodes_entities_once(self):
        for text in (b"Using <template>", b"<h1>Title text</h1>", b"<svg>Title text</svg>"):
            with self.subTest(text=text):
                result = self.audit(b'<html lang="en"><head><title>' + text + b"</title></head></html>")
                self.assertEqual(result["gate"], "pass")
                self.assertEqual(next(x for x in result["checks"] if x["id"] == "html.h1")["status"], "fail")
        self.assertEqual(self.audit(b'<html lang="en"><title>&nbsp;</title></html>')["gate"], "fail")
        self.assertEqual(self.audit(b'<html lang="en"><title>&amp;nbsp;</title></html>')["gate"], "pass")

    def test_html_self_closing_slash_does_not_close_nonvoid_elements(self):
        for hidden in (b"<template/><title>Hidden</title></template>",
                       b"<textarea/><title>Hidden</title></textarea>"):
            with self.subTest(hidden=hidden):
                self.assertEqual(self.audit(b'<html lang="en">' + hidden + b"</html>")["gate"], "fail")
                self.assertEqual(self.audit(b'<html lang="en">' + hidden + b"<title>Real</title></html>")["gate"], "pass")
        result = self.audit(b'<html lang="en"><title/>Literal <h1>text</h1></title></html>')
        self.assertEqual(result["gate"], "pass")
        self.assertEqual(next(x for x in result["checks"] if x["id"] == "html.h1")["status"], "fail")

    def test_foreign_content_inside_template_cannot_swallow_document_title(self):
        for hidden in (b"<template><svg><title/></svg></template>",
                       b"<template><svg><title>Icon</title></svg></template>",
                       b"<template><math><title/></math></template>",
                       b"<template><svg/><title>Hidden</title></template>"):
            with self.subTest(hidden=hidden):
                self.assertEqual(self.audit(b'<html lang="en"><head>' + hidden + b"</head></html>")["gate"], "fail")
                self.assertEqual(self.audit(b'<html lang="en"><head>' + hidden + b"<title>Real</title></head></html>")["gate"], "pass")

    def test_invalid_encoding_is_unknown(self):
        self.assertEqual(self.audit(b'\xff')["gate"], "unknown")

    def test_unknown_required_never_passes(self):
        self.assertEqual(gate([]), "unknown")
        self.assertEqual(gate([{"required": True, "status": "unknown"}]), "unknown")
        self.assertEqual(gate([{"required": True, "status": "fail"}, {"required": True, "status": "unknown"}]), "fail")

    def test_input_limit_and_identifiers(self):
        with self.assertRaises(ValueError):
            self.audit(b"x" * (MAX_BYTES + 1))
        with self.assertRaises(ValueError):
            audit_html(b"", project="", task="t", source="f")


if __name__ == "__main__":
    unittest.main()
