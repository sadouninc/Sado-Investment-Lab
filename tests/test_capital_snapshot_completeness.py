import unittest

from scripts.capital_snapshot_completeness import diagnose_capital_snapshot
from scripts.morning_dataset.providers.capital import NUMERIC_FACTS


class CapitalCompletenessTests(unittest.TestCase):
    def test_complete(self):
        self.assertEqual(dict.fromkeys(NUMERIC_FACTS, "PRESENT"),
                         diagnose_capital_snapshot(dict.fromkeys(NUMERIC_FACTS, 1)))

    def test_missing_null_invalid_and_zero_are_distinct(self):
        result = diagnose_capital_snapshot({
            "cash_buying_power": 0, "margin_buying_power": None,
            "cash_ratio": False, "margin_exposure": "0",
            "margin_ratio": -0.0, "total_exposure": 4,
            "cash_available": 5,
        })
        self.assertEqual({
            "cash_buying_power": "ZERO", "margin_buying_power": "NULL",
            "cash_ratio": "INVALID", "margin_exposure": "INVALID",
            "margin_ratio": "ZERO", "total_exposure": "PRESENT",
            "reserve_amount": "MISSING",
        }, result)

    def test_nonfinite_and_numeric_boundaries(self):
        for value in (float("nan"), float("inf"), float("-inf"), b"0"):
            with self.subTest(value=value):
                self.assertEqual("INVALID",
                                 diagnose_capital_snapshot({"cash_ratio": value})["cash_ratio"])
        for value in (-1, 10**300):
            self.assertEqual("PRESENT",
                             diagnose_capital_snapshot({"cash_ratio": value})["cash_ratio"])
