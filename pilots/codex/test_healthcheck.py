import unittest

from healthcheck import add


class AddTests(unittest.TestCase):
    def test_two_positives(self):
        self.assertEqual(add(2, 3), 5)

    def test_negative_and_positive(self):
        self.assertEqual(add(-7, 4), -3)
