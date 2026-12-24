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

    def test_a_passage_carries_its_heading_and_a_title_alone_is_not_one(self):
        text = "# Tienda\n\n## Pagos\n\nAceptamos tarjeta.\n\nNo hay cheques.\n\n## Vacío\n\n## Envíos\nTres días."
        found = list(knowledge.passages({"a": text}))
        self.assertEqual([p["text"] for p in found], ["## Pagos\n\nAceptamos tarjeta.", "## Pagos\n\nNo hay cheques.",
                                                      "## Envíos\n\nTres días."])
        self.assertEqual([p["passage"] for p in found], [1, 2, 3])
        self.assertNotIn("title", knowledge.search("tarjeta", {"a": text})[0])

    def test_superseded_documents_are_never_offered(self):
        old = "---\nstatus: superseded\ndate: 2025-01-01\n---\nLa cuota es de 20 euros."
        new = "---\nstatus: current\ndate: 2026-01-01\n---\nLa cuota es de 25 euros."
        found = knowledge.search("¿Cuál es la cuota?", {"old": old, "new": new})
        self.assertEqual([(p["source"], p["date"]) for p in found], [("new", "2026-01-01")])
        self.assertEqual(knowledge.search("cuota", {"old": old}), [])

    def test_word_roots(self):
        self.assertEqual(len({knowledge.root(w) for w in ("repara", "reparaciones", "reparadas", "reparamos")}), 1)
        self.assertNotEqual(knowledge.root("hipoteca"), knowledge.root("hipotesis"))
        self.assertEqual(knowledge.root("2026"), "2026")

    def test_an_unknown_subject_weighs_against_answering(self):
        docs = {"a": "El precio de la bicicleta es de 90 euros.", "b": "El taller abre los lunes.", "c": "Hay cursos."}
        self.assertTrue(knowledge.search("precio de la bicicleta", docs))
        self.assertEqual(knowledge.search("precio de la hipoteca", docs), [])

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
