import math
import unittest

from orchestrator import knowledge
from orchestrator import knowledge_semantic as ks

BATTERIES = ks.load_batteries()
TEXTS = ks.texts(BATTERIES)


def unit(row):
    size = math.sqrt(sum(x * x for x in row))
    return [x / size for x in row]


def oracle():
    """Vectors of a perfect model: a question points exactly to its passages, and to nothing if it has none."""
    passages = [ks.passage_text(p) for b in BATTERIES for p in knowledge.passages(b["documents"])]
    axis = {text: i for i, text in enumerate(passages)}
    rows = {text: [float(i == j) for j in range(len(axis) + 1)] for text, i in axis.items()}
    for battery in BATTERIES:
        for item in battery["questions"]:
            row = [0.0] * len(axis) + [0.0 if item["expected"] else 1.0]
            for source, quote in item["expected"]:
                for p in knowledge.passages(battery["documents"]):
                    if p["source"] == source and quote in p["text"]:
                        row[axis[ks.passage_text(p)]] = 1.0
            rows[ks.query_text(item["question"])] = unit(row)
    return [rows[text] for text in TEXTS]


class Texts(unittest.TestCase):
    def test_every_text_once_and_nothing_superseded(self):
        self.assertEqual(len(TEXTS), len(set(TEXTS)))
        self.assertEqual(sum(t.startswith("query: ") for t in TEXTS), 80)
        self.assertFalse(any("78 euros al mes" in t for t in TEXTS))


class Vectors(unittest.TestCase):
    def test_unusable_vectors_are_refused(self):
        good = [unit([1.0, i + 1.0]) for i in range(3)]
        self.assertEqual(list(ks.read_vectors(["a", "b", "c"], good)), ["a", "b", "c"])
        for rows, code in ((good[:2], "count"), (None, "count"), ([*good[:2], [1.0]], "size"),
                           ([*good[:2], ["x", 1.0]], "size"), ([*good[:2], [float("nan"), 1.0]], "size"),
                           ([*good[:2], [1.0, 1.0]], "not_normalized"), ([good[0]] * 3, "all_equal")):
            with self.assertRaisesRegex(ValueError, "^vectors_" + code):
                ks.read_vectors(["a", "b", "c"], rows)


class Compare(unittest.TestCase):
    def test_a_perfect_model_is_adopted(self):
        report = ks.compare(BATTERIES, ks.read_vectors(TEXTS, oracle()))
        self.assertEqual((report["meaning"]["confirmation"]["right"], report["adopt"]), (30, "meaning"))
        self.assertEqual(report["meaning"]["confirmation"]["false_answers"], 0)

    def test_a_useless_model_is_not(self):
        rows = [unit([math.sin(i * 7.3 + k * 1.7) for k in range(8)]) for i in range(len(TEXTS))]
        report = ks.compare(BATTERIES, ks.read_vectors(TEXTS, rows))
        self.assertIsNone(report["adopt"])

    def test_the_threshold_only_looks_at_the_first_battery(self):
        vectors = ks.read_vectors(TEXTS, oracle())
        ranks = ks.rank(BATTERIES[:1], vectors)
        self.assertEqual(ks.calibrate(ks.by_meaning, BATTERIES[0], ranks),
                         ks.compare(BATTERIES, vectors)["meaning"]["threshold"])

    def test_words_go_first_and_meaning_only_fills_the_silence(self):
        ranks = {"a": (["words"], [{"score": 0.9}]), "b": ([], [{"score": 0.9}, {"score": 0.5}])}
        search = ks.words_then_meaning(ranks, 0.8)
        self.assertEqual((search("a", {}), search("b", {})), (["words"], [{"score": 0.9}]))


if __name__ == "__main__":
    unittest.main()
