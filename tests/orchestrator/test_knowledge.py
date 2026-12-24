import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from orchestrator import knowledge

DOCS = {
    "horarios.md": "El horario de atención es de lunes a viernes de 9 a 18.\n\n"
                   "Los sábados abrimos solo con cita previa.",
    "precios.md": "La primera consulta es gratuita.\n\n"
                  "Las cancelaciones deben avisarse con 24 horas de antelación.",
}


class KnowledgeTests(unittest.TestCase):
    def top(self, question):
        found = knowledge.search(question, DOCS)
        return found and (found[0]["source"], found[0]["passage"])

    def test_questions_are_answered_with_a_citable_passage(self):
        self.assertEqual(self.top("¿Cuál es el horario de atención?"), ("horarios.md", 1))
        self.assertEqual(self.top("¿Abren los sabados con cita?"), ("horarios.md", 2))
        self.assertEqual(self.top("¿La primera consulta es gratuita?"), ("precios.md", 1))
        self.assertEqual(self.top("cancelación: ¿con cuántas horas hay que avisar?"), ("precios.md", 2))

    def test_it_abstains_instead_of_guessing(self):
        for question in ("¿Tienen aparcamiento para bicicletas?", "¿Cuánto cuesta un implante dental?",
                         "¿de la?", ""):
            with self.subTest(question=question):
                self.assertEqual(knowledge.search(question, DOCS), [])
        self.assertEqual(knowledge.search("horario", {}), [])
        self.assertEqual(knowledge.search("horario", {"a": "  \n\n "}), [])

    def test_invalid_arguments_are_refused(self):
        for arguments in ((1, DOCS), ("horario", []), ("horario", DOCS, 0)):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                knowledge.search(*arguments)

    def test_command_line_exit_codes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "a.md")
            path.write_text(DOCS["horarios.md"], encoding="utf-8")
            for arguments, code in ((["horario de atención", str(path)], 0), (["bicicletas", str(path)], 3),
                                    (["horario", str(path) + ".none"], 2), (["horario"], 2)):
                out = io.StringIO()
                with self.subTest(arguments=arguments), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    self.assertEqual(knowledge.main(arguments), code)


if __name__ == "__main__":
    unittest.main()
