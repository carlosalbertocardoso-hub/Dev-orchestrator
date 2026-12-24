"""Tests for orchestrator.funnel. All figures are invented."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from orchestrator import funnel

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def make_counts(**changes):
    counts = {
        "contactos": 30,
        "respuestas": 10,
        "reuniones": 4,
        "propuestas": 3,
        "clientes": 1,
    }
    counts.update(changes)
    return counts


class RatesTest(unittest.TestCase):
    def test_rates_are_rounded(self):
        self.assertEqual(
            funnel.rates(make_counts()),
            {
                "respuestas_por_contacto": 0.3333,
                "reuniones_por_respuesta": 0.4,
                "propuestas_por_reunion": 0.75,
                "clientes_por_propuesta": 0.3333,
            },
        )

    def test_key_order_does_not_matter(self):
        counts = make_counts()
        reordered = dict(reversed(list(counts.items())))
        self.assertEqual(funnel.rates(reordered), funnel.rates(counts))

    def test_unknown_is_not_zero(self):
        result = funnel.rates(make_counts(respuestas=None))
        self.assertIsNone(result["respuestas_por_contacto"])
        self.assertIsNone(result["reuniones_por_respuesta"])
        self.assertEqual(result["propuestas_por_reunion"], 0.75)

    def test_zero_earlier_count_gives_none(self):
        result = funnel.rates(make_counts(reuniones=0))
        self.assertEqual(result["reuniones_por_respuesta"], 0.0)
        self.assertIsNone(result["propuestas_por_reunion"])

    def test_rate_above_one_is_kept(self):
        result = funnel.rates(make_counts(clientes=6))
        self.assertEqual(result["clientes_por_propuesta"], 2.0)

    def test_rejects_non_dict(self):
        for value in (None, [], "contactos", 5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    funnel.rates(value)

    def test_rejects_missing_or_extra_key(self):
        missing = make_counts()
        del missing["clientes"]
        for counts in (missing, make_counts(otros=1), {}):
            with self.subTest(counts=counts):
                with self.assertRaises(ValueError):
                    funnel.rates(counts)

    def test_rejects_invalid_values(self):
        for value in (True, False, 1.0, "3", -1, []):
            for stage in funnel.STAGES:
                with self.subTest(stage=stage, value=value):
                    with self.assertRaises(ValueError):
                        funnel.rates(make_counts(**{stage: value}))


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "counts.json")

    def run_module(self):
        return subprocess.run(
            [sys.executable, "-m", "orchestrator.funnel", self.path],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def assert_refused(self):
        done = self.run_module()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")
        self.assertEqual(done.stderr, "funnel refused\n")

    def test_prints_sorted_json(self):
        counts = make_counts(clientes=None)
        self.write(json.dumps(counts))
        done = self.run_module()
        self.assertEqual(done.returncode, 0)
        expected = json.dumps(funnel.rates(counts), sort_keys=True)
        self.assertEqual(done.stdout, expected + "\n")
        self.assertEqual(done.stderr, "")

    def test_missing_file_is_refused(self):
        self.assert_refused()

    def test_invalid_input_is_refused(self):
        repeated = json.dumps(make_counts())[:-1] + ', "clientes": 2}'
        for text in ("", "{", "[]", json.dumps(make_counts(clientes=-1)), repeated):
            with self.subTest(text=text):
                self.write(text)
                self.assert_refused()


if __name__ == "__main__":
    unittest.main()
