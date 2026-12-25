import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import duplicates

BODY = "    y = x + 1\n    z = y * 2\n    return z\n"
PLAIN = "def f(x):\n" + BODY
EMPTY = {"groups": [], "repeated_functions": 0}


class FindTests(unittest.TestCase):
    def test_names_comments_docstrings_and_decorators_do_not_matter(self):
        other = '@dec\ndef g(x):\n    """Doc."""\n    # note\n\n' + BODY
        self.assertEqual(
            duplicates.find({"b.py": other, "a.py": PLAIN}),
            {"groups": [["a.py:f", "b.py:g"]], "repeated_functions": 1},
        )

    def test_same_source_and_sorted_groups(self):
        second = "def {}(q):\n    a = q\n    b = a\n    return b\n"
        sources = {
            "z.py": second.format("n") + second.format("m"),
            "a.py": PLAIN + "def h(x):\n" + BODY + "def i(x):\n" + BODY,
        }
        self.assertEqual(
            duplicates.find(sources),
            {
                "groups": [
                    ["a.py:f", "a.py:h", "a.py:i"],
                    ["z.py:m", "z.py:n"],
                ],
                "repeated_functions": 3,
            },
        )

    def test_async_functions(self):
        source = "async def f(x):\n" + BODY
        self.assertEqual(
            duplicates.find({"a": source, "b": source})["groups"],
            [["a:f", "b:f"]],
        )
        self.assertEqual(duplicates.find({"a": source, "b": PLAIN}), EMPTY)

    def test_different_arguments_or_bodies(self):
        for other in (
            "def f(x, w=1):\n" + BODY,
            "def f(x: int):\n" + BODY,
            PLAIN.replace("* 2", "* 3"),
        ):
            with self.subTest(other=other):
                self.assertEqual(
                    duplicates.find({"a": PLAIN, "b": other}), EMPTY
                )

    def test_short_functions_are_ignored(self):
        source = 'def f(x):\n    """Doc."""\n    y = x\n    return y\n'
        self.assertEqual(duplicates.find({"a": source, "b": source}), EMPTY)

    def test_methods_and_nested_functions_do_not_count(self):
        indented = "".join(
            "    " + line for line in PLAIN.splitlines(keepends=True)
        )
        for source in ("class C:\n" + indented, "def o():\n" + indented):
            with self.subTest(source=source):
                self.assertEqual(
                    duplicates.find({"a": source, "b": PLAIN}), EMPTY
                )

    def test_sources_are_not_executed(self):
        source = "import no_such_module\nraise SystemExit(1)\n" + PLAIN
        self.assertEqual(
            duplicates.find({"a": source, "b": PLAIN})["repeated_functions"], 1
        )

    def test_rejected_inputs(self):
        for value in (
            None,
            [],
            "text",
            {"a": 1},
            {"a": b"x = 1"},
            {1: "x = 1"},
            {"a": "def ("},
            {"a": "x = 1\0"},
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    duplicates.find(value)


class MainTests(unittest.TestCase):
    def run_main(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "input.json")
            if content is not None:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out):
                with contextlib.redirect_stderr(err):
                    code = duplicates.main([path])
        return code, out.getvalue(), err.getvalue()

    def test_success(self):
        code, out, err = self.run_main(json.dumps({"a": PLAIN, "b": PLAIN}))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            out,
            '{"groups": [["a:f", "b:f"]], "repeated_functions": 1}\n',
        )

    def test_refusals_do_not_repeat_the_input(self):
        for content in (
            None,
            "SECRET{",
            '["SECRET"]',
            '{"a": 1}',
            '{"SECRET": "x = 1", "SECRET": "x = 1"}',
            '{"SECRET": "def SECRET("}',
        ):
            with self.subTest(content=content):
                code, out, err = self.run_main(content)
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(err.count("\n"), 1)
                self.assertNotIn("SECRET", err)

    def test_wrong_argument_count(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(duplicates.main([]), 2)


if __name__ == "__main__":
    unittest.main()
