import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import hidden_cases


def case(name, text, code=2, stdout=(), **more):
    return {"name": name, "input": text, "exit": code, "stdout": list(stdout), "args": [], **more}


GOOD = case("good", '{"n": 5}', 0, ["ok"])
BASE = ["f(data) takes a dict with a number n", "it exits 0; for refused input it exits 2"]


class ReviewTest(unittest.TestCase):
    def needs(self, refused, *criteria):
        found = hidden_cases.review([*BASE, *criteria], [GOOD, refused])
        return found[0]["needs"] if found else []

    def test_each_trait_is_reported_until_a_criterion_names_it(self):
        for trait, text, words, more in (
                ("size", '{"n": 5}', "a file of more than 4096 bytes is refused", {"pad": 5000}),
                ("not_json", "nope", "invalid JSON is refused", {}),
                ("repeated_key", '{"n": 5, "n": 4}', "repeated keys are refused", {}),
                ("not_finite", '{"n": NaN}', "n is finite", {}),
                ("bool", '{"n": true}', "bools are refused", {}),
                ("negative", '{"n": -1}', "n is not negative", {}),
                ("zero", '{"n": 0}', "n is above 0", {}),
                ("blank", '{"n": " "}', "n is not blank", {}),
                ("too_large", '{"n": 9}', "n is at most 5", {}),
                ("extra_key", '{"n": 5, "m": 1}', "it has exactly the keys n", {}),
                ("repeated_item", '[{"id": "a"}, {"id": "a"}]', "ids are unique", {})):
            with self.subTest(trait=trait):
                refused = case("bad", text, **more)
                self.assertIn(trait, self.needs(refused))
                self.assertNotIn(trait, self.needs(refused, words))

    def test_an_exit_code_that_is_never_named(self):
        self.assertEqual(["exit_code"], self.needs(case("other", '{"n": 5}', 3, ["x"])))
        # The 3 of python3 is not an exit code.
        self.assertEqual(["exit_code"], self.needs(case("other", '{"n": 5}', 3, ["x"]), "python3 -m x"))

    def test_what_an_accepted_input_also_has_is_not_the_reason(self):
        accepted = case("ok", '{"n": 5, "flag": true}', 0, ["ok"])
        refused = case("bad", '{"n": -1, "flag": true}')
        self.assertEqual([{"case": "bad", "needs": ["negative"]}], hidden_cases.review(BASE, [accepted, refused]))

    def test_the_shape_of_the_result_does_not_describe_the_input(self):
        refused = case("bad", '{"n": 5, "m": 1}')
        self.assertEqual(["extra_key"], self.needs(refused, "It returns a dict with exactly the keys a, b"))

    def test_no_cases(self):
        self.assertEqual([], hidden_cases.review(BASE, []))


class BatteryTest(unittest.TestCase):
    def test_the_measured_numbers(self):
        items = hidden_cases.load()
        for split, cases, right in (("tune", 15, 8), ("test", 19, 6)):
            found = hidden_cases.evaluate(items, split)
            self.assertEqual((cases, right, []), (found["cases"], len(found["right"]), found["harm"]))
        with self.assertRaises(ValueError):
            hidden_cases.evaluate(items, "other")

    def test_a_replacement_that_changes_nothing_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "b.json")
            item = {"id": "a", "split": "test", "task": "t", "replace": [["absent", ""]], "hidden": []}
            path.write_text(json.dumps({"inline": {"t": {"criteria": BASE, "cli": [GOOD]}}, "items": [item]}))
            with self.assertRaisesRegex(ValueError, "battery_replace"):
                hidden_cases.load(path)
            path.write_text(json.dumps({"inline": {"t": {"criteria": BASE, "cli": [GOOD]}},
                                        "items": [{**item, "replace": [], "hidden": ["absent"]}]}))
            with self.assertRaisesRegex(ValueError, "battery_hidden"):
                hidden_cases.load(path)


class MainTest(unittest.TestCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return hidden_cases.main(list(args)), out.getvalue(), err.getvalue()

    def test_a_real_task_and_the_battery(self):
        code, out, _ = self.run_main(str(hidden_cases.TASKS / "r-priority-1.json"))
        self.assertEqual((0, []), (code, json.loads(out)))
        code, out, _ = self.run_main("--battery", "test")
        self.assertEqual((0, {"before", "after"}), (code, set(json.loads(out))))

    def test_refused(self):
        for args in ((), ("absent.json",), ("x.json", "--battery", "test")):
            code, out, err = self.run_main(*args)
            self.assertEqual((2, ""), (code, out))
            self.assertIn("hidden cases refused", err)


if __name__ == "__main__":
    unittest.main()
