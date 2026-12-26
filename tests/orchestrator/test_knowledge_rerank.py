import unittest

from orchestrator import knowledge_rerank
from orchestrator.knowledge_semantic import decide


class KnowledgeRerankTest(unittest.TestCase):
    def setUp(self):
        self.batteries = knowledge_rerank.load_batteries(knowledge_rerank.CONFIRMATION)

    def perfect(self):
        wanted = {q["question"]: [quote for _, quote in q["expected"]] for b in self.batteries for q in b["questions"]}
        return lambda question, texts: [0.9 if any(quote in t for quote in wanted[question]) else 0.1 for t in texts]

    def test_a_model_that_finds_the_passage_is_adopted(self):
        report = decide(self.batteries, knowledge_rerank.rank(self.batteries, self.perfect()))
        self.assertIsNotNone(report["adopt"])
        self.assertEqual(report["meaning"]["confirmation"]["false_answers"], 0)

    def test_a_model_that_cannot_tell_passages_apart_is_not(self):
        flat = lambda question, texts: [0.5] * len(texts)
        self.assertIsNone(decide(self.batteries, knowledge_rerank.rank(self.batteries, flat))["adopt"])

    def test_refuses_a_server_elsewhere_and_missing_scores(self):
        with self.assertRaises(ValueError):
            knowledge_rerank.local_scorer("https://example.com")
        with self.assertRaises(ValueError):
            knowledge_rerank.rank(self.batteries, lambda question, texts: [0.5])

    def test_the_new_rule_lets_one_false_answer_pay_for_several_right_ones(self):
        tuning = [knowledge_rerank.load(path) for path in knowledge_rerank.TUNING]
        confirmation = knowledge_rerank.load(knowledge_rerank.NEW_CONFIRMATION)
        self.batteries = tuning + [confirmation]
        ranks = knowledge_rerank.rank(self.batteries, self.perfect())
        report = knowledge_rerank.decide_many(tuning, confirmation, ranks)
        self.assertEqual(report["meaning"]["confirmation"]["false_answers"], 0)
        self.assertIsNotNone(report["adopt"])


if __name__ == "__main__":
    unittest.main()
