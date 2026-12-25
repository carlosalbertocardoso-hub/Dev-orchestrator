import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import priority


def item(item_id, rule=None, number=3, **extra):
    result = {"id": item_id, "impact": number, "confidence": number,
              "effort": number, "rule": rule}
    result.update(extra)
    return result


class BlockedRankingTest(unittest.TestCase):
    def test_keys_are_unchanged(self):
        self.assertEqual(priority.KEYS,
                         {"id", "impact", "confidence", "effort", "rule"})

    def test_without_the_key_the_result_is_as_before(self):
        result = priority.rank([item("b"), item("a", rule="owner"),
                                item("c", number=None)])
        self.assertEqual(result, {
            "ranked": [{"id": "a", "score": 3.0, "rule": "owner"},
                       {"id": "b", "score": 3.0, "rule": None}],
            "incomplete": ["c"],
        })

    def test_blocked_items_are_only_listed_as_blocked(self):
        result = priority.rank([
            item("z", rule="incident", blocked_by=["b", "a"]),
            item("y", number=None, blocked_by=["a"]),
            item("b"),
            item("a", blocked_by=[]),
        ])
        self.assertEqual([entry["id"] for entry in result["ranked"]],
                         ["a", "b"])
        self.assertEqual(result["incomplete"], [])
        self.assertEqual(result["blocked"], [
            {"id": "y", "blocked_by": ["a"]},
            {"id": "z", "blocked_by": ["a", "b"]},
        ])

    def test_empty_blocked_by_adds_an_empty_list(self):
        result = priority.rank([item("a", blocked_by=[])])
        self.assertEqual(result["blocked"], [])
        self.assertEqual(len(result["ranked"]), 1)

    def test_input_is_not_changed(self):
        items = [item("a"), item("b"), item("c", blocked_by=["b", "a"])]
        priority.rank(items)
        self.assertEqual(items[2]["blocked_by"], ["b", "a"])

    def test_rejected_inputs(self):
        cases = {
            "none": [item("a", blocked_by=None), item("b")],
            "string": [item("a", blocked_by="b"), item("b")],
            "tuple": [item("a", blocked_by=("b",)), item("b")],
            "non-string entry": [item("a", blocked_by=[1]), item("b")],
            "unhashable entry": [item("a", blocked_by=[["b"]]), item("b")],
            "repeated": [item("a", blocked_by=["b", "b"]), item("b")],
            "unknown": [item("a", blocked_by=["x"])],
            "self": [item("a", blocked_by=["a"])],
            "two-cycle": [item("a", blocked_by=["b"]),
                          item("b", blocked_by=["a"])],
            "three-cycle": [item("a", blocked_by=["b"]),
                            item("b", blocked_by=["c"]),
                            item("c", blocked_by=["a"])],
            "other key": [item("a", blocked_by=[], extra=1)],
            "missing key": [{"id": "a", "blocked_by": []}],
        }
        for name, items in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    priority.rank(items)

    def test_long_chain_and_long_cycle(self):
        items = [item("0")]
        items += [item(str(n), blocked_by=[str(n - 1)])
                  for n in range(1, 5000)]
        result = priority.rank(items)
        self.assertEqual([entry["id"] for entry in result["ranked"]], ["0"])
        self.assertEqual(len(result["blocked"]), 4999)
        items[0]["blocked_by"] = ["4999"]
        with self.assertRaises(ValueError):
            priority.rank(items)


class BlockedCommandLineTest(unittest.TestCase):
    def run_main(self, path):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = priority.main([path])
        return code, out.getvalue(), err.getvalue()

    def run_text(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "items.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            return self.run_main(path)

    def test_success(self):
        items = [item("a"), item("b", blocked_by=["a"])]
        code, out, _ = self.run_text(json.dumps(items))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["blocked"],
                         [{"id": "b", "blocked_by": ["a"]}])

    def test_refusals(self):
        refused = json.dumps([item("a", blocked_by=["a"])])
        for text in ("not json", refused):
            with self.subTest(text):
                code, out, err = self.run_text(text)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("priority refused", err)

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _, err = self.run_main(os.path.join(directory, "missing"))
        self.assertEqual(code, 2)
        self.assertIn("priority refused", err)


if __name__ == "__main__":
    unittest.main()
