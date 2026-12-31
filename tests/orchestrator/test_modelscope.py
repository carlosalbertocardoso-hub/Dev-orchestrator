import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import modelscope

REGISTER = {"schema": 1, "reviewed_at": "2026-12-31", "known": ["a/one", "a/two"],
            "tasks": {"review": {"model": "a/one", "thinking": True, "proof": "Probado."}}}


class Reply(io.BytesIO):
    pass


def models(*names):
    return lambda request, timeout: Reply(json.dumps({"data": [{"id": n} for n in names]}).encode())


def stream(*chunks, sent=None):
    def opener(request, timeout):
        if sent is not None:
            sent.append(json.loads(request.data))
        return Reply(b"".join(b"data: " + (c if type(c) is bytes else json.dumps(c).encode()) + b"\n\n"
                              for c in chunks))
    return opener


def piece(text=None, reason=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": reason}]}


class ModelScopeTest(unittest.TestCase):
    def register(self):
        return modelscope.check(copy.deepcopy(REGISTER))

    def test_the_real_register_is_valid(self):
        self.assertIn("second-review", modelscope.load()["tasks"])

    def test_what_appeared_and_what_left_is_told(self):
        self.assertEqual({"new": ["a/three"], "gone": ["a/two"], "orphaned": []},
                         modelscope.news(self.register(), ["a/one", "a/three"]))
        self.assertEqual(["review"], modelscope.news(self.register(), ["a/two"])["orphaned"])
        with self.assertRaisesRegex(ValueError, "no_models"):
            modelscope.served(models())

    def test_seen_models_are_saved_only_while_every_task_keeps_its_model(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "modelscope.json")
            path.write_text(json.dumps(REGISTER), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(2, modelscope.main(["--register", str(path), "news", "--save"], models("a/two")))
                self.assertEqual(REGISTER, json.loads(path.read_text(encoding="utf-8")))
                self.assertEqual(0, modelscope.main(["--register", str(path), "news", "--save"],
                                                    models("a/one", "a/three")))
            self.assertEqual(["a/one", "a/three"], modelscope.load(path)["known"])

    def test_the_question_goes_to_the_model_of_the_task_and_the_pieces_are_joined(self):
        sent = []
        answer = modelscope.ask(self.register(), "review", "Revisa.",
                                stream(piece("Bien"), piece(" visto", "stop"), b"[DONE]", sent=sent))
        self.assertEqual("Bien visto", answer)
        self.assertEqual(("a/one", True, True), (sent[0]["model"], sent[0]["enable_thinking"], sent[0]["stream"]))

    def test_an_empty_or_cut_answer_is_not_an_answer(self):
        for chunks, code in (([piece(None, "length")], "no_answer"), ([piece("Medio", "length")], "answer_cut"),
                             ([piece("Medio")], "answer_cut")):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                modelscope.ask(self.register(), "review", "Revisa.", stream(*chunks))

    def test_secrets_and_personal_data_never_leave(self):
        def never(request, timeout):
            raise AssertionError("sent")
        for text, code in (("token=abcdef123456", "secret"), ("Escribe a persona@example.org", "personal"),
                           ("", "size")):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                modelscope.ask(self.register(), "review", text, never)
        with self.assertRaisesRegex(ValueError, "no_such_task"):
            modelscope.ask(self.register(), "other", "Revisa.", never)


if __name__ == "__main__":
    unittest.main()
