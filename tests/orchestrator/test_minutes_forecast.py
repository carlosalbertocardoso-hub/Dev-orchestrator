import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import minutes_forecast


def use(**changes):
    data = {"used": 1000, "per_day": 100, "notice": 1500, "limit": 2000,
            "today": "2026-12-10", "resets": "2027-01-01"}
    data.update(changes)
    return data


class ForecastTest(unittest.TestCase):
    def check(self, changes, **expected):
        result = minutes_forecast.forecast(use(**changes))
        for name, value in expected.items():
            self.assertEqual(result[name], value, name)

    def test_whole_result(self):
        self.assertEqual(minutes_forecast.forecast(use()), {
            "days_to_reset": 22,
            "notice_on": "2026-12-15",
            "limit_on": "2026-12-20",
            "affordable_per_day": 45.5,
            "pace_known": True,
        })

    def test_part_of_a_day_counts_as_a_day(self):
        self.check({"per_day": 99}, notice_on="2026-12-16", limit_on="2026-12-21")

    def test_unknown_pace(self):
        self.check({"per_day": None}, notice_on=None, limit_on=None,
                   pace_known=False, affordable_per_day=45.5)

    def test_zero_pace_is_known(self):
        self.check({"per_day": 0}, notice_on=None, limit_on=None, pace_known=True)
        self.check({"per_day": 0.0}, notice_on=None, limit_on=None, pace_known=True)

    def test_already_reached_is_today_at_any_pace(self):
        for pace in (None, 0, 1):
            with self.subTest(pace=pace):
                self.check({"used": 1500, "per_day": pace}, notice_on="2026-12-10", limit_on=None)
                self.check({"used": 2000, "per_day": pace}, notice_on="2026-12-10",
                           limit_on="2026-12-10", affordable_per_day=0.0)

    def test_over_the_limit_affords_nothing(self):
        self.check({"used": 2500}, affordable_per_day=0.0)
        self.assertIsInstance(minutes_forecast.forecast(use(used=2500))["affordable_per_day"], float)

    def test_day_of_the_reset_is_too_late(self):
        self.check({"used": 0, "per_day": 10, "notice": 210, "limit": 220},
                   notice_on="2026-12-31", limit_on=None, affordable_per_day=10.0)

    def test_decimals_are_exact(self):
        self.check({"used": 0, "per_day": 0.3, "notice": 0.9, "limit": 3},
                   notice_on="2026-12-13", limit_on="2026-12-20", affordable_per_day=0.1)

    def test_tiny_pace_never_arrives(self):
        self.check({"per_day": 1e-300}, notice_on=None, limit_on=None)

    def test_notice_may_equal_limit(self):
        self.check({"notice": 2000}, notice_on="2026-12-20", limit_on="2026-12-20")

    def test_leap_day(self):
        self.check({"today": "2028-02-28", "resets": "2028-03-01", "per_day": 500},
                   days_to_reset=2, notice_on="2028-02-29", limit_on=None)


class RefusedTest(unittest.TestCase):
    def refuse(self, data):
        with self.assertRaises(ValueError):
            minutes_forecast.forecast(data)

    def test_shape(self):
        for data in (None, [], "used", 1, {}, use(extra=1)):
            with self.subTest(data=data):
                self.refuse(data)
        for name in use():
            with self.subTest(missing=name):
                data = use()
                del data[name]
                self.refuse(data)

    def test_numbers(self):
        for name in ("used", "per_day", "notice", "limit"):
            for value in (True, False, "1", [], float("nan"), float("inf"), float("-inf"), -1, -0.5):
                with self.subTest(name=name, value=value):
                    self.refuse(use(**{name: value}))
        for name in ("used", "notice", "limit"):
            with self.subTest(name=name):
                self.refuse(use(**{name: None}))

    def test_notice_range(self):
        self.refuse(use(notice=0))
        self.refuse(use(notice=2001))

    def test_too_large(self):
        self.refuse(use(limit=10 ** 400))

    def test_dates(self):
        for name in ("today", "resets"):
            for value in (None, 20261210, "", "2026-02-30", "2026-13-01", "20261210", "2026-12-1",
                          "2026-W50-4", "2026-12-10\n", " 2026-12-10", "2026-12-10T00:00:00"):
                with self.subTest(name=name, value=value):
                    self.refuse(use(**{name: value}))

    def test_reset_must_be_later(self):
        self.refuse(use(resets="2026-12-10"))
        self.refuse(use(resets="2026-12-09"))


class CommandTest(unittest.TestCase):
    def call(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = minutes_forecast.main(args)
        return code, out.getvalue(), err.getvalue()

    def call_with(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "use.json")
            with open(path, "wb") as handle:
                handle.write(content)
            return self.call([path])

    def check_failed(self, answer):
        code, out, err = answer
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err.count("\n"), 1)
        self.assertTrue(err.endswith("\n"))
        self.assertNotIn("zebra", err)

    def test_result(self):
        code, out, err = self.call_with(json.dumps(use()).encode())
        self.assertEqual((code, err), (0, ""))
        expected = json.dumps(minutes_forecast.forecast(use()), sort_keys=True)
        self.assertEqual(out, expected + "\n")

    def test_refused_input(self):
        for data in (use(zebra=1), use(used="zebra"), use(today="zebra"), ["zebra"]):
            with self.subTest(data=data):
                self.check_failed(self.call_with(json.dumps(data).encode()))

    def test_invalid_file(self):
        for content in (b"", b"{zebra", b"zebra \xff"):
            with self.subTest(content=content):
                self.check_failed(self.call_with(content))

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.check_failed(self.call([os.path.join(folder, "zebra.json")]))
            self.check_failed(self.call([folder]))
        self.check_failed(self.call(["zebra\0"]))

    def test_usage(self):
        self.check_failed(self.call([]))
        self.check_failed(self.call(["zebra", "zebra"]))


if __name__ == "__main__":
    unittest.main()
