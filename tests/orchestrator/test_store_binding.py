import inspect
import os
import re
import tempfile
import unittest

from orchestrator.store import Store


class RecordUsageBindingTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(os.path.join(directory.name, "state.db"), lambda: 1.0)
        with self.store.tx() as db:
            db.execute("INSERT INTO tasks VALUES ('t','{}','running',1,NULL,NULL,1.0,1.0)")
            db.execute("INSERT INTO attempts (key, task_id, role, number, agent, status, started_at) "
                       "VALUES ('k','t','execute',1,'agent','sent',1.0)")

    def record(self, actual_cents=None, subscription_units=None, turns=None):
        self.store.record_usage("k", actual_cents=actual_cents,
                                subscription_units=subscription_units, turns=turns)

    def usage(self):
        row = self.store.attempts("t")[0]
        return row["actual_cents"], row["subscription_units"], row["turns"]

    def test_source_has_no_numbered_placeholders(self):
        self.assertIsNone(re.search(r"\?\d", inspect.getsource(Store.record_usage)))

    def test_none_is_ignored(self):
        self.record()
        self.assertEqual(self.usage(), (None, None, None))
        self.record(actual_cents=5, subscription_units=2, turns=3)
        self.record()
        self.assertEqual(self.usage(), (5, 2, 3))

    def test_cost_and_turns_never_decrease(self):
        self.record(actual_cents=5, subscription_units=4, turns=3)
        self.record(actual_cents=2, subscription_units=1, turns=1)
        self.assertEqual(self.usage(), (5, 1, 3))
        self.record(actual_cents=8, turns=6)
        self.assertEqual(self.usage(), (8, 1, 6))

    def test_positive_cost_raises_an_incident(self):
        self.record(actual_cents=0)
        self.assertEqual(self.store.open_incidents(), [])
        self.record(actual_cents=7)
        incidents = self.store.open_incidents()
        self.assertEqual([(i["attempt_key"], i["actual_cents"]) for i in incidents], [("k", 7)])


if __name__ == "__main__":
    unittest.main()
