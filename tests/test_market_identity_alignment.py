from __future__ import annotations

import copy
import unittest

from scripts.market_identity_alignment import (
    COMPARABLE,
    CROSS_ROLE_DIFFERENT,
    CROSS_ROLE_UNKNOWN,
    DIFFERENT,
    EXPECTED_INVALID,
    FIELD_MISSING,
    IDENTITY_MISMATCH,
    IDENTITY_NOT_CHECKED,
    MATCH,
    MISMATCH,
    NOT_CHECKED,
    NOT_COMPARABLE,
    ROLE_CONFLICT,
    ROLE_MISSING,
    ROLE_UNKNOWN,
    ROW_INVALID,
    SAME,
    SAME_INSTRUMENT_IN_DIFFERENT_ROLES,
    SERIES_INVALID,
    UNKNOWN,
    check_market_identity_alignment,
)

# Synthetic identities only (no real company data).
IDENTITIES = {
    "security": {"security_id": "SYN-SEC-0001", "symbol": "9001", "exchange": "TSE", "currency": "JPY", "adjustment_basis": "split_adjusted", "price_type": "close"},
    "market": {"security_id": "SYN-IDX-MKT", "symbol": "SYNMKT", "exchange": "TSE", "currency": "JPY", "adjustment_basis": "index_level", "price_type": "close"},
    "sector": {"security_id": "SYN-IDX-SEC", "symbol": "SYNSEC", "exchange": "JPX", "currency": "JPY", "adjustment_basis": "index_level", "price_type": "close"},
}


def series(**overrides: dict) -> list[dict]:
    rows = []
    for role, identity in IDENTITIES.items():
        if overrides.get(role) == "DROP":
            continue
        rows.append({"role": role, **identity, **overrides.get(role, {})})
    return rows


def expected(**overrides: dict) -> dict:
    return {role: {**identity, **overrides.get(role, {})} for role, identity in IDENTITIES.items()}


def codes(result: dict) -> list[str]:
    return [reason["reason"] for reason in result["reasons"]]


class MarketIdentityAlignmentTest(unittest.TestCase):
    def by_role(self, result: dict) -> dict:
        return {entry["role"]: entry for entry in result["series"]}

    # --- normal ------------------------------------------------------

    def test_all_roles_match_and_are_comparable(self):
        result = check_market_identity_alignment(series=series(), expected=expected())
        self.assertEqual(COMPARABLE, result["status"], result["reasons"])
        self.assertEqual([], result["reasons"])
        self.assertTrue(all(entry["identity"] == MATCH for entry in result["series"]))
        self.assertEqual(SAME, result["cross_role"]["currency"]["state"])
        self.assertEqual(SAME, result["cross_role"]["price_type"]["state"])

    def test_different_roles_are_not_required_to_be_the_same_instrument(self):
        result = check_market_identity_alignment(series=series(), expected=expected())
        ids = {entry["security_id"] for entry in result["series"]}
        self.assertEqual(3, len(ids))
        # Exchange and adjustment basis legitimately differ between a stock and index benchmarks.
        self.assertEqual(DIFFERENT, result["cross_role"]["exchange"]["state"])
        self.assertEqual(DIFFERENT, result["cross_role"]["adjustment_basis"]["state"])
        self.assertFalse(result["cross_role"]["exchange"]["blocking"])
        self.assertEqual(COMPARABLE, result["status"])

    def test_required_roles_subset(self):
        result = check_market_identity_alignment(
            series=series(sector="DROP"), expected=expected(), required_roles=("security", "market")
        )
        self.assertEqual(COMPARABLE, result["status"], result["reasons"])
        with self.assertRaises(ValueError):
            check_market_identity_alignment(series=series(), required_roles=("security", "security"))
        with self.assertRaises(ValueError):
            check_market_identity_alignment(series=series(), required_roles=("benchmark",))

    # --- unknown / missing -------------------------------------------

    def test_no_expectation_is_unknown_not_match(self):
        result = check_market_identity_alignment(series=series())
        self.assertEqual(UNKNOWN, result["status"])
        self.assertEqual([IDENTITY_NOT_CHECKED] * 3, codes(result))
        self.assertTrue(all(entry["identity"] == NOT_CHECKED for entry in result["series"]))

    def test_missing_role_is_unknown(self):
        result = check_market_identity_alignment(series=series(sector="DROP"), expected=expected())
        self.assertEqual(UNKNOWN, result["status"])
        self.assertEqual([ROLE_MISSING, CROSS_ROLE_UNKNOWN, CROSS_ROLE_UNKNOWN], codes(result))
        self.assertEqual(UNKNOWN, result["cross_role"]["currency"]["state"])

    def test_missing_or_blank_fields_are_unknown(self):
        for bad in (None, "", " JPY", 1):
            result = check_market_identity_alignment(series=series(market={"currency": bad}), expected=expected())
            self.assertEqual(UNKNOWN, result["status"], bad)
            entry = self.by_role(result)["market"]
            self.assertEqual(["currency"], entry["missing_fields"])
            self.assertEqual(UNKNOWN, entry["identity"])
            self.assertIn(FIELD_MISSING, codes(result))
            self.assertIn(CROSS_ROLE_UNKNOWN, codes(result))

    def test_incomplete_expectation_is_unknown(self):
        partial = expected()
        del partial["security"]["adjustment_basis"]
        result = check_market_identity_alignment(series=series(), expected=partial)
        self.assertEqual(UNKNOWN, result["status"])
        self.assertEqual(UNKNOWN, self.by_role(result)["security"]["identity"])
        self.assertEqual([EXPECTED_INVALID], codes(result))

    def test_invalid_inputs(self):
        self.assertEqual([SERIES_INVALID], codes(check_market_identity_alignment(series={"security": {}})))
        result = check_market_identity_alignment(series=series() + ["x", {"role": "benchmark"}], expected=expected())
        self.assertEqual(UNKNOWN, result["status"])
        self.assertEqual([ROW_INVALID, ROLE_UNKNOWN], codes(result))
        result = check_market_identity_alignment(series=series(), expected=["security"])
        self.assertIn(EXPECTED_INVALID, codes(result))
        self.assertEqual(UNKNOWN, result["status"])
        result = check_market_identity_alignment(series=series(), expected={**expected(), "benchmark": {}})
        self.assertEqual([EXPECTED_INVALID], codes(result))
        result = check_market_identity_alignment(series=series(), expected={**expected(), "market": "SYNMKT"})
        self.assertEqual(NOT_CHECKED, self.by_role(result)["market"]["identity"])

    # --- contradictions ----------------------------------------------

    def test_identity_mismatch_lists_fields(self):
        result = check_market_identity_alignment(
            series=series(security={"symbol": "9002", "adjustment_basis": "raw"}), expected=expected()
        )
        self.assertEqual(NOT_COMPARABLE, result["status"])
        entry = self.by_role(result)["security"]
        self.assertEqual(MISMATCH, entry["identity"])
        self.assertEqual(["symbol", "adjustment_basis"], entry["identity_mismatches"])
        self.assertEqual([IDENTITY_MISMATCH], codes(result))

    def test_values_are_compared_exactly(self):
        result = check_market_identity_alignment(series=series(security={"exchange": "tse"}), expected=expected())
        self.assertEqual(["exchange"], self.by_role(result)["security"]["identity_mismatches"])

    def test_currency_or_price_type_difference_is_not_comparable(self):
        for field, value in (("currency", "USD"), ("price_type", "intraday")):
            result = check_market_identity_alignment(
                series=series(sector={field: value}), expected=expected(sector={field: value})
            )
            self.assertEqual(NOT_COMPARABLE, result["status"], field)
            self.assertEqual([CROSS_ROLE_DIFFERENT], codes(result))
            self.assertEqual(DIFFERENT, result["cross_role"][field]["state"])
            self.assertEqual(MATCH, self.by_role(result)["sector"]["identity"])

    def test_same_instrument_in_two_roles_is_contradiction(self):
        same = {"security_id": IDENTITIES["security"]["security_id"]}
        result = check_market_identity_alignment(series=series(market=same), expected=expected(market=same))
        self.assertEqual(NOT_COMPARABLE, result["status"])
        self.assertEqual([SAME_INSTRUMENT_IN_DIFFERENT_ROLES], codes(result))
        self.assertEqual(["security", "market"], result["reasons"][0]["roles"])

    def test_conflicting_rows_for_one_role(self):
        rows = series() + [{"role": "market", **IDENTITIES["market"], "currency": "USD"}]
        result = check_market_identity_alignment(series=rows, expected=expected())
        self.assertEqual(NOT_COMPARABLE, result["status"])
        self.assertIn(ROLE_CONFLICT, codes(result))
        self.assertEqual(UNKNOWN, self.by_role(result)["market"]["identity"])
        identical = series() + [{"role": "market", **IDENTITIES["market"]}]
        self.assertEqual(COMPARABLE, check_market_identity_alignment(series=identical, expected=expected())["status"])

    # --- contract properties -----------------------------------------

    def test_inputs_not_mutated_and_deterministic(self):
        rows, wanted = series(), expected()
        frozen = (copy.deepcopy(rows), copy.deepcopy(wanted))
        first = check_market_identity_alignment(series=rows, expected=wanted)
        self.assertEqual(frozen, (rows, wanted))
        self.assertEqual(first, check_market_identity_alignment(series=rows, expected=wanted))

    def test_no_price_gate_or_signal_fields(self):
        result = check_market_identity_alignment(series=series(), expected=expected())
        flat = repr(result).lower()
        for forbidden in ("buy", "sell", "signal", "threshold", "usable_for_current_valuation", "freshness"):
            self.assertNotIn(forbidden, flat)


class ReviewRegressionTest(unittest.TestCase):
    """Regression tests for ❤️レイ review 6113008521."""

    def test_mixed_type_unknown_expected_keys_do_not_crash(self) -> None:
        exp = expected()
        exp["zzz"] = {}
        exp[1] = {}
        exp[None] = {}
        result = check_market_identity_alignment(series=series(), expected=exp)
        self.assertEqual(result["status"], UNKNOWN)
        unknown_roles = [r["role"] for r in result["reasons"] if r["reason"] == EXPECTED_INVALID and "role" in r]
        self.assertEqual(sorted(unknown_roles), sorted([repr("zzz"), repr(1), repr(None)]))
        # Deterministic order regardless of insertion order.
        exp2 = expected()
        exp2[None] = {}
        exp2[1] = {}
        exp2["zzz"] = {}
        again = check_market_identity_alignment(series=series(), expected=exp2)
        self.assertEqual(result["reasons"], again["reasons"])

    def test_required_role_missing_is_not_filled_by_optional_role(self) -> None:
        # market is required but absent; optional sector is present, so the
        # count of present roles equals the count of required roles.
        result = check_market_identity_alignment(
            series=series(market="DROP"),
            expected=expected(),
            required_roles=("security", "market"),
        )
        self.assertIn(ROLE_MISSING, codes(result))
        self.assertEqual(result["status"], UNKNOWN)
        for field, cell in result["cross_role"].items():
            self.assertNotEqual(cell["state"], SAME, field)
            self.assertNotIn("market", cell["values"])
        self.assertEqual(result["cross_role"]["currency"]["state"], UNKNOWN)

    def test_required_roles_present_with_optional_extra_stays_same(self) -> None:
        result = check_market_identity_alignment(
            series=series(), expected=expected(), required_roles=("security", "market")
        )
        self.assertEqual(result["cross_role"]["currency"]["state"], SAME)


if __name__ == "__main__":
    unittest.main()
