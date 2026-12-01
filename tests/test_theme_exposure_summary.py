from __future__ import annotations

import copy
import math
import unittest

from scripts.portfolio_risk_membership_exposure import MembershipExposureError
from scripts.theme_exposure_summary import (
    ThemeExposureSummaryError,
    summarize_theme_exposure,
)


def _theme(result: dict, name: str) -> dict:
    for row in result["themes"]:
        if row["theme"] == name:
            return row
    raise AssertionError(f"theme {name} not found")


class ThemeExposureSummaryTest(unittest.TestCase):
    """Synthetic fixtures only (no real holdings)."""

    def setUp(self) -> None:
        self.portfolio = {
            "positions": [
                {"security_code": "9001", "position_type": "cash", "quantity": 100},
                {"security_code": "9002", "position_type": "margin_long", "quantity": 200},
                {"security_code": "9003", "position_type": "cash", "quantity": 100},
                {"security_code": "9004", "position_type": "margin_short", "quantity": 100},
            ]
        }
        # notionals: 9001=1,000,000 / 9002=1,000,000 / 9003=500,000 / 9004=500,000
        self.prices = {"9001": 10000, "9002": 5000, "9003": 5000, "9004": 5000}
        self.catalog = {
            "authority": "CANONICAL",
            "source_ref": "membership:synthetic-v1",
            "memberships": {
                "9001": {"themes": ["SEMICONDUCTOR", "AI_INFRA"], "sector": "ELECTRONICS"},
                "9002": {
                    "themes": ["SEMICONDUCTOR"],
                    "sector": "MACHINERY",
                    "source_ref": "membership:synthetic-9002-annual-report",
                },
                "9004": {"themes": ["AI_INFRA"], "sector": None},
            },
        }

    def summarize(self, **overrides):
        kwargs = {
            "market_prices": self.prices,
            "membership_catalog": self.catalog,
        }
        kwargs.update(overrides)
        portfolio = kwargs.pop("portfolio", self.portfolio)
        return summarize_theme_exposure(portfolio, **kwargs)

    def test_complete_prices_give_gross_weights_and_component_split(self) -> None:
        result = self.summarize()
        self.assertEqual(result["status"], "CURRENT")
        self.assertEqual(result["gross_market_value"], 3_000_000)
        semi = _theme(result, "SEMICONDUCTOR")
        self.assertEqual(semi["known_gross_notional"], 2_000_000)
        self.assertEqual(
            semi["known_components"],
            {"cash": 1_000_000, "margin_long": 1_000_000, "margin_short": 0.0},
        )
        self.assertAlmostEqual(semi["gross_weight"], 2 / 3)
        self.assertEqual(semi["security_codes"], ["9001", "9002"])
        self.assertEqual(semi["status"], "CURRENT")

    def test_margin_short_is_kept_separate_not_netted(self) -> None:
        ai = _theme(self.summarize(), "AI_INFRA")
        self.assertEqual(ai["known_components"]["cash"], 1_000_000)
        self.assertEqual(ai["known_components"]["margin_short"], 500_000)
        self.assertEqual(ai["known_gross_notional"], 1_500_000)
        self.assertAlmostEqual(ai["gross_weight"], 0.5)

    def test_themes_are_non_exclusive_and_may_exceed_one(self) -> None:
        result = self.summarize()
        self.assertFalse(result["themes_are_exclusive"])
        self.assertTrue(result["weights_may_exceed_one_in_total"])
        total = sum(row["gross_weight"] for row in result["themes"])
        self.assertGreater(total, 1.0)

    def test_unclassified_ratio_is_reported(self) -> None:
        result = self.summarize()
        self.assertEqual(result["unclassified"]["security_codes"], ["9003"])
        self.assertEqual(result["unclassified"]["known_gross_notional"], 500_000)
        self.assertAlmostEqual(result["unclassified"]["gross_weight"], 1 / 6)
        self.assertEqual(result["coverage"]["unclassified_security_codes"], ["9003"])

    def test_classification_sources_are_listed_per_theme(self) -> None:
        result = self.summarize()
        self.assertEqual(
            _theme(result, "SEMICONDUCTOR")["classification_source_refs"],
            ["membership:synthetic-9002-annual-report", "membership:synthetic-v1"],
        )
        self.assertEqual(
            _theme(result, "AI_INFRA")["classification_source_refs"],
            ["membership:synthetic-v1"],
        )
        self.assertEqual(result["membership_source_ref"], "membership:synthetic-v1")

    def test_missing_price_is_unknown_not_zero(self) -> None:
        prices = dict(self.prices)
        del prices["9002"]
        result = self.summarize(market_prices=prices)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["gross_market_value"])
        self.assertEqual(result["coverage"]["missing_price_security_codes"], ["9002"])
        semi = _theme(result, "SEMICONDUCTOR")
        self.assertIsNone(semi["gross_weight"])
        self.assertEqual(semi["status"], "UNKNOWN")
        self.assertEqual(semi["missing_price_security_codes"], ["9002"])
        self.assertIn("9002", semi["security_codes"])
        self.assertEqual(semi["known_gross_notional"], 1_000_000)
        ai = _theme(result, "AI_INFRA")
        self.assertIsNone(ai["gross_weight"])
        self.assertEqual(ai["status"], "UNKNOWN")
        self.assertIsNone(result["unclassified"]["gross_weight"])

    def test_multiple_missing_prices_are_sorted(self) -> None:
        prices = {"9001": 10000, "9003": 5000}
        result = self.summarize(market_prices=prices)
        self.assertEqual(result["coverage"]["missing_price_security_codes"], ["9002", "9004"])
        self.assertEqual(result["status"], "UNKNOWN")

    def test_missing_price_theme_appears_even_without_known_notional(self) -> None:
        prices = dict(self.prices)
        del prices["9004"]
        catalog = copy.deepcopy(self.catalog)
        catalog["memberships"]["9004"]["themes"] = ["DEFENSE"]
        result = self.summarize(market_prices=prices, membership_catalog=catalog)
        defense = _theme(result, "DEFENSE")
        self.assertEqual(defense["known_gross_notional"], 0.0)
        self.assertIsNone(defense["gross_weight"])
        self.assertEqual(defense["status"], "UNKNOWN")

    def test_classified_without_theme_is_separate_from_unclassified(self) -> None:
        catalog = copy.deepcopy(self.catalog)
        catalog["memberships"]["9003"] = {"themes": [], "sector": "RETAIL"}
        result = self.summarize(membership_catalog=catalog)
        self.assertEqual(result["unclassified"]["security_codes"], [])
        self.assertEqual(result["unclassified"]["gross_weight"], 0.0)
        self.assertEqual(result["classified_without_theme"]["security_codes"], ["9003"])
        self.assertAlmostEqual(result["classified_without_theme"]["gross_weight"], 1 / 6)

    def test_no_positions_has_no_weights(self) -> None:
        result = self.summarize(portfolio={"positions": []})
        self.assertEqual(result["status"], "NO_POSITIONS")
        self.assertIsNone(result["gross_market_value"])
        self.assertEqual(result["themes"], [])
        self.assertIsNone(result["unclassified"]["gross_weight"])

    def test_unknown_position_type_fails_closed(self) -> None:
        portfolio = copy.deepcopy(self.portfolio)
        portfolio["positions"][0]["position_type"] = "option"
        with self.assertRaises(MembershipExposureError):
            self.summarize(portfolio=portfolio)

    def test_missing_quantity_fails_closed(self) -> None:
        portfolio = copy.deepcopy(self.portfolio)
        del portfolio["positions"][1]["quantity"]
        with self.assertRaises(MembershipExposureError):
            self.summarize(portfolio=portfolio)

    def test_non_finite_price_fails_closed(self) -> None:
        prices = dict(self.prices)
        prices["9001"] = math.nan
        with self.assertRaises(MembershipExposureError):
            self.summarize(market_prices=prices)

    def test_non_canonical_catalog_fails_closed(self) -> None:
        catalog = copy.deepcopy(self.catalog)
        catalog["authority"] = "DRAFT"
        with self.assertRaises(MembershipExposureError):
            self.summarize(membership_catalog=catalog)

    def test_invalid_entry_source_ref_fails_closed(self) -> None:
        for bad in ("", "  ", 123, ["x"]):
            catalog = copy.deepcopy(self.catalog)
            catalog["memberships"]["9001"]["source_ref"] = bad
            with self.subTest(bad=bad), self.assertRaises(ThemeExposureSummaryError):
                self.summarize(membership_catalog=catalog)

    def test_market_prices_must_be_object(self) -> None:
        with self.assertRaises(ThemeExposureSummaryError):
            self.summarize(market_prices=[("9001", 10000)])

    def test_inputs_are_not_mutated_and_no_judgement(self) -> None:
        portfolio = copy.deepcopy(self.portfolio)
        catalog = copy.deepcopy(self.catalog)
        prices = dict(self.prices)
        result = summarize_theme_exposure(
            portfolio, market_prices=prices, membership_catalog=catalog
        )
        self.assertEqual(portfolio, self.portfolio)
        self.assertEqual(catalog, self.catalog)
        self.assertEqual(prices, self.prices)
        self.assertIsNone(result["trade_action"])
        self.assertIsNone(result["risk_rule_evaluation"])

    def test_themes_sorted_by_notional_then_name(self) -> None:
        result = self.summarize()
        self.assertEqual(
            [row["theme"] for row in result["themes"]], ["SEMICONDUCTOR", "AI_INFRA"]
        )


if __name__ == "__main__":
    unittest.main()
