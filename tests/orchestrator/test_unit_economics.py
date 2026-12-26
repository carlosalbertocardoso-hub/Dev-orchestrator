import contextlib
import io
import json
import os
import tempfile
import unittest

from orchestrator import unit_economics

COMPLETE = {
    "revenue_per_customer_month": 100,
    "gross_margin": 0.5,
    "monthly_churn": 0.1,
    "acquisition_cost": 200,
}

RESULTS = (
    "monthly_contribution",
    "lifetime_value",
    "ltv_to_cac",
    "payback_months",
)


def offer(**changes):
    return dict(COMPLETE, **changes)


class ComputeTest(unittest.TestCase):
    def test_complete_data(self):
        result = unit_economics.compute(COMPLETE)
        self.assertEqual(
            result,
            {
                "monthly_contribution": 50.0,
                "lifetime_value": 500.0,
                "ltv_to_cac": 2.5,
                "payback_months": 4.0,
            },
        )
        for value in result.values():
            self.assertIsInstance(value, float)

    def test_intermediate_values_are_not_rounded(self):
        result = unit_economics.compute(
            offer(
                revenue_per_customer_month=1,
                gross_margin=0.004,
                monthly_churn=0.001,
                acquisition_cost=1,
            )
        )
        self.assertEqual(result["monthly_contribution"], 0.0)
        self.assertEqual(result["lifetime_value"], 4.0)
        self.assertEqual(result["ltv_to_cac"], 4.0)
        self.assertEqual(result["payback_months"], 250.0)

    def test_unknown_values(self):
        cases = {
            "revenue_per_customer_month": set(RESULTS),
            "gross_margin": set(RESULTS),
            "monthly_churn": {"lifetime_value", "ltv_to_cac"},
            "acquisition_cost": {"ltv_to_cac", "payback_months"},
        }
        for name, unknown in cases.items():
            with self.subTest(name=name):
                result = unit_economics.compute(offer(**{name: None}))
                self.assertEqual(set(result), set(RESULTS))
                self.assertEqual(
                    {key for key, value in result.items() if value is None},
                    unknown,
                )

    def test_zero_acquisition_cost(self):
        result = unit_economics.compute(offer(acquisition_cost=0))
        self.assertIsNone(result["ltv_to_cac"])
        self.assertEqual(result["payback_months"], 0.0)

    def test_zero_contribution(self):
        result = unit_economics.compute(offer(gross_margin=0))
        self.assertEqual(result["monthly_contribution"], 0.0)
        self.assertEqual(result["lifetime_value"], 0.0)
        self.assertEqual(result["ltv_to_cac"], 0.0)
        self.assertIsNone(result["payback_months"])

    def test_a_whole_margin_and_a_negative_zero(self):
        self.assertEqual(unit_economics.compute(offer(gross_margin=1))["monthly_contribution"], 100)
        self.assertEqual(str(unit_economics.compute(offer(gross_margin=-0.0))["monthly_contribution"]), "0.0")

    def test_rejected_inputs(self):
        missing = offer()
        del missing["gross_margin"]
        cases = [None, [], missing, offer(extra=1)]
        for name in COMPLETE:
            for value in (-1, True, "1", float("nan"), float("inf"), 10**400):
                cases.append(offer(**{name: value}))
        cases.append(offer(gross_margin=1.01))
        cases.append(offer(monthly_churn=0))
        cases.append(offer(monthly_churn=1.01))
        cases.append(
            offer(revenue_per_customer_month=1e308, monthly_churn=1e-10)
        )
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    unit_economics.compute(data)


class MainTest(unittest.TestCase):
    def run_main(self, content):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "offer.json")
            if content is not None:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out):
                with contextlib.redirect_stderr(err):
                    code = unit_economics.main([path])
        return code, out.getvalue(), err.getvalue()

    def test_prints_one_sorted_line(self):
        code, out, err = self.run_main(json.dumps(COMPLETE))
        expected = json.dumps(
            unit_economics.compute(COMPLETE), sort_keys=True
        )
        self.assertEqual((code, out, err), (0, expected + "\n", ""))

    def test_refusals(self):
        cases = (
            None,
            "not json",
            json.dumps(offer(monthly_churn=0)),
            '{"gross_margin": 1, "gross_margin": 1}',
        )
        for content in cases:
            with self.subTest(content=content):
                self.assertEqual(
                    self.run_main(content),
                    (2, "", "unit economics refused\n"),
                )


if __name__ == "__main__":
    unittest.main()
