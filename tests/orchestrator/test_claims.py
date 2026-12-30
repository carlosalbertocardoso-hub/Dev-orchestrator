import contextlib
import io
import json
import os
import tempfile
import unicodedata
import unittest

from orchestrator import claims

PROMISES = (
    "garantía",
    "garantizado",
    "garantizada",
    "garantiza",
    "garantizamos",
    "aseguramos",
    "líder",
    "el mejor",
    "la mejor",
    "número uno",
)


def run(text, sources=None):
    return claims.check({"text": text, "sources": sources or {}})


def kinds(line):
    found = run(line)["without_source"]
    return found[0]["kinds"] if found else []


class CheckTest(unittest.TestCase):
    def test_reports_claims_without_source_in_order(self):
        text = "\n".join((
            "Garantía de 3 meses",
            "",
            "Somos el mejor equipo",
            "Hola",
            "Abierto desde 1990",
        ))
        self.assertEqual(
            run(text, {"Abierto desde 1990": "registro"}),
            {
                "claims": 3,
                "without_source": [
                    {"line": 1, "kinds": ["figure", "promise"]},
                    {"line": 3, "kinds": ["promise"]},
                ],
            },
        )

    def test_text_without_claims(self):
        for text in ("", "\n\n", "Hola\nAdiós"):
            with self.subTest(text=text):
                self.assertEqual(run(text), {"claims": 0, "without_source": []})

    def test_every_digit_is_a_figure(self):
        for digit in "0123456789":
            with self.subTest(digit=digit):
                self.assertEqual(kinds("a" + digit + "b"), ["figure"])

    def test_other_digits_are_not_a_figure(self):
        for code in (0x00B2, 0x0663, 0xFF13):
            with self.subTest(code=code):
                self.assertEqual(kinds("total " + chr(code)), [])

    def test_every_promise_in_any_case(self):
        for promise in PROMISES:
            for form in (promise, promise.upper(), promise.title()):
                with self.subTest(form=form):
                    self.assertEqual(kinds(form), ["promise"])
                    self.assertEqual(kinds("Hoy, " + form + "."), ["promise"])
                    self.assertEqual(kinds("_" + form + "_"), ["promise"])

    def test_promise_with_separate_accent(self):
        for promise in PROMISES:
            with self.subTest(promise=promise):
                line = unicodedata.normalize("NFD", promise)
                self.assertEqual(kinds(line), ["promise"])

    def test_part_of_a_longer_word_is_not_a_promise(self):
        for line in (
            "garantías",
            "garantizados",
            "garantizar",
            "liderazgo",
            "ciberlíder",
            "del mejor modo",
            "la mejora",
            "número unos",
            "garantizañ",
        ):
            with self.subTest(line=line):
                self.assertEqual(kinds(line), [])

    def test_splits_only_at_newlines(self):
        for code in (0x0B, 0x0C, 0x0D, 0x1C, 0x85, 0x2028, 0x2029):
            with self.subTest(code=code):
                self.assertEqual(
                    run("a" + chr(code) + "b\nc 1")["without_source"],
                    [{"line": 2, "kinds": ["figure"]}],
                )

    def test_source_ignores_surrounding_spaces(self):
        result = run("  Son 5 \nSon 5", {" Son 5   ": "acta"})
        self.assertEqual(result, {"claims": 2, "without_source": []})

    def test_source_needs_the_whole_line(self):
        for key in ("Son", "son 5", "Son 5 y", "Son  5"):
            with self.subTest(key=key):
                self.assertEqual(
                    run("Son 5", {key: "acta"}),
                    {
                        "claims": 1,
                        "without_source": [{"line": 1, "kinds": ["figure"]}],
                    },
                )

    def test_refuses_other_input(self):
        for data in (
            None,
            [],
            "text",
            {},
            {"text": "a"},
            {"sources": {}},
            {"text": "a", "sources": {}, "more": 1},
            {"text": None, "sources": {}},
            {"text": 1, "sources": {}},
            {"text": ["a"], "sources": {}},
            {"text": "a", "sources": None},
            {"text": "a", "sources": []},
            {"text": "a", "sources": {"": "acta"}},
            {"text": "a", "sources": {" ": "acta"}},
            {"text": "a", "sources": {1: "acta"}},
            {"text": "a", "sources": {"a": ""}},
            {"text": "a", "sources": {"a": " \t"}},
            {"text": "a", "sources": {"a": None}},
            {"text": "a", "sources": {"a": 1}},
        ):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    claims.check(data)


class MainTest(unittest.TestCase):
    def call(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = claims.main(args)
        return code, out.getvalue(), err.getvalue()

    def call_with(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "input.json")
            with open(path, "wb") as handle:
                handle.write(content)
            return self.call([path])

    def assert_refused(self, result):
        code, out, err = result
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err.count("\n"), 1)
        self.assertTrue(err.endswith("\n"))
        self.assertNotIn("SECRETO", err)

    def test_prints_one_sorted_line(self):
        data = {"text": "Hola\nLíder en 2 países", "sources": {}}
        for ascii_only in (True, False):
            with self.subTest(ascii_only=ascii_only):
                content = json.dumps(data, ensure_ascii=ascii_only)
                code, out, err = self.call_with(content.encode("utf-8"))
                self.assertEqual(code, 0)
                self.assertEqual(err, "")
                self.assertEqual(
                    out,
                    '{"claims": 1, "without_source": '
                    '[{"kinds": ["figure", "promise"], "line": 2}]}\n',
                )

    def test_refuses_bad_content(self):
        for content in (
            b"",
            b"SECRETO",
            b'{"text": "SECRETO"}',
            b'{"text": "a", "sources": {}, "SECRETO": 1}',
            b'{"text": "a", "sources": {"SECRETO": ""}}',
            b'{"text": "SECRETO", "text": "a", "sources": {}}',
            bytes([0xFF]) + b"SECRETO",
        ):
            with self.subTest(content=content):
                self.assert_refused(self.call_with(content))

    def test_refuses_unreadable_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assert_refused(self.call([os.path.join(folder, "SECRETO")]))
            self.assert_refused(self.call([folder]))

    def test_refuses_wrong_arguments(self):
        self.assert_refused(self.call([]))
        self.assert_refused(self.call(["SECRETO", "SECRETO"]))


if __name__ == "__main__":
    unittest.main()
