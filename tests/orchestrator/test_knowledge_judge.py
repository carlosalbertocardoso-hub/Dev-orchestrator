import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import knowledge_judge, local_models
from orchestrator.knowledge_eval import BATTERY, evaluate, load

SIX = BATTERY.with_name("knowledge_battery_6.json")


class KnowledgeJudgeTest(unittest.TestCase):
    def test_a_judge_that_reads_well_gets_every_question(self):
        battery = load(SIX)
        wanted = {q["question"]: [quote for _, quote in q["expected"]] for q in battery["questions"]}
        current = []

        def score(question, texts):
            current[:] = wanted[question]
            return [1.0 if any(quote in text for quote in current) else 0.0 for text in texts]

        judge = lambda question, passages: [n for n, p in enumerate(passages, 1)
                                            if any(quote in p["text"] for quote in wanted[question])]
        report, _ = evaluate(battery, search=knowledge_judge.searcher(score, judge))
        self.assertEqual((report["right"], report["false_answers"]), (30, 0))

    def test_a_large_folder_is_narrowed_by_words_and_passages_come_back_whole(self):
        long = "La fianza se devuelve en un mes. " + "Más detalle. " * 200
        documents = {"a.md": "\n\n".join([f"Pasaje número {n} sobre el horario." for n in range(40)] + [long])}
        read = []

        def score(question, texts):
            read[:] = texts
            return [1.0 if "fianza" in text else 0.0 for text in texts]

        found = knowledge_judge.searcher(score, lambda question, passages: [1])(
            "¿Cuándo devuelven la fianza del horario?", documents)
        self.assertEqual(len(read), knowledge_judge.PRESELECT)
        self.assertLessEqual(max(map(len, read)), knowledge_judge.LONGEST)
        self.assertEqual(found[0]["text"], long.strip())
        self.assertEqual(knowledge_judge.searcher(score, None)("¿Hipoteca?", documents), [])

    def test_an_answer_of_the_wrong_shape_is_refused(self):
        self.assertEqual(knowledge_judge.read_choice('{"responden": [2, 2, 1]}', 3), [2, 1])
        for text in ('{"responden": [4]}', '{"responden": [true]}', '{"otra": []}', "no"):
            with self.assertRaises(ValueError):
                knowledge_judge.read_choice(text, 3)
        with self.assertRaises(ValueError):
            knowledge_judge.local_judge("http://example.com")

    def test_without_the_models_it_searches_by_words_and_says_so(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a.md").write_text("# Tienda\n\n## Horario\n\nEl horario es de 9 a 14.\n", encoding="utf-8")
            out = io.StringIO()
            nowhere = "http://127.0.0.1:1"
            with contextlib.redirect_stdout(out):
                code = knowledge_judge.main(["--rerank", nowhere, "--judge", nowhere, "horario", folder])
        self.assertEqual(code, 0)
        self.assertIn('"method": "words"', out.getvalue())

    def test_a_download_that_is_not_the_pinned_one_is_not_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "model.gguf")
            with mock.patch.object(local_models, "fetch", lambda url, headers: io.BytesIO(b"other")):
                with self.assertRaises(ValueError):
                    local_models.download("u", {}, "sha256:" + "0" * 64, path)
                self.assertFalse(path.exists())
                local_models.download("u", {}, "sha256:" + hashlib.sha256(b"other").hexdigest(), path)
            self.assertEqual(path.read_bytes(), b"other")


if __name__ == "__main__":
    unittest.main()
