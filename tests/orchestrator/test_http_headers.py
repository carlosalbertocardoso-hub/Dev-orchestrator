import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from orchestrator import http_headers

GOOD = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'",
    "Referrer-Policy": "no-referrer",
}
IDS = ["headers.hsts", "headers.nosniff", "headers.csp", "headers.referrer"]


def statuses(headers):
    return [item["status"] for item in http_headers.check(headers)]


class CheckTest(unittest.TestCase):
    def test_all_pass(self):
        result = http_headers.check(GOOD)
        self.assertEqual([item["id"] for item in result], IDS)
        self.assertEqual(
            [item["required"] for item in result], [True, True, True, False])
        for item in result:
            self.assertEqual(set(item), {"id", "required", "status"})
            self.assertEqual(item["status"], "pass")

    def test_missing_headers_fail(self):
        self.assertEqual(statuses({}), ["fail"] * 4)

    def test_blank_or_wrong_values_fail(self):
        headers = {name: "  " for name in GOOD}
        self.assertEqual(statuses(headers), ["fail"] * 4)
        headers = dict(GOOD, **{"X-Content-Type-Options": "sniff"})
        self.assertEqual(statuses(headers)[1], "fail")

    def test_letter_case_is_ignored(self):
        headers = {name.upper(): value for name, value in GOOD.items()}
        headers["X-CONTENT-TYPE-OPTIONS"] = " NoSniff "
        headers["STRICT-TRANSPORT-SECURITY"] = "Max-Age=60"
        self.assertEqual(statuses(headers), ["pass"] * 4)

    def test_hsts_max_age(self):
        cases = {
            "max-age=1": "pass",
            'includeSubDomains; max-age="60"': "pass",
            "max-age=" + "9" * 5000: "pass",
            "max-age=0": "fail",
            "max-age=000": "fail",
            "max-age=-1": "fail",
            "max-age=1.5": "fail",
            "max-age=": "fail",
            "max-age": "fail",
            "s-max-age=60": "fail",
            "includeSubDomains": "fail",
            "max-age=60; max-age=0": "fail",
        }
        for value, expected in cases.items():
            with self.subTest(value=value[:40]):
                headers = {"Strict-Transport-Security": value}
                self.assertEqual(statuses(headers)[0], expected)

    def test_rejected_inputs(self):
        cases = [
            None,
            [],
            "text",
            {1: "a"},
            {"a": 1},
            {"a": None},
            {"Referrer-Policy": "a", "referrer-policy": "b"},
        ]
        for headers in cases:
            with self.subTest(headers=headers):
                with self.assertRaises(ValueError):
                    http_headers.check(headers)


class MainTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "headers.json")

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def run_main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = http_headers.main(args)
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, args):
        self.assertEqual(
            self.run_main(args), (2, "", "header check refused\n"))

    def test_prints_one_line_and_exits_zero_even_on_fail(self):
        self.write("{}")
        expected = json.dumps(http_headers.check({}), sort_keys=True) + "\n"
        self.assertEqual(self.run_main([self.path]), (0, expected, ""))

    def test_unreadable_file_is_refused(self):
        self.assert_refused([self.path])

    def test_bad_input_is_refused(self):
        for text in ("not json secret", "[]", '{"a": 1}',
                     '{"a": "x", "a": "y"}', '{"a": "x", "A": "y"}'):
            with self.subTest(text=text):
                self.write(text)
                self.assert_refused([self.path])

    def test_module_runs_from_command_line(self):
        self.write(json.dumps(GOOD))
        root = os.path.dirname(os.path.dirname(
            os.path.abspath(http_headers.__file__)))
        done = subprocess.run(
            [sys.executable, "-B", "-m", "orchestrator.http_headers",
             self.path],
            cwd=root, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout), http_headers.check(GOOD))


if __name__ == "__main__":
    unittest.main()
