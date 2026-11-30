from __future__ import annotations

import copy
import unittest
from datetime import date, timedelta

from scripts.cockpit_swing_read_model import (
    BASE_DATE_MISMATCH,
    CONFLICT,
    IDENTITY_MISMATCH,
    IDENTITY_UNKNOWN,
    INPUT_CONTRADICTION,
    INPUT_INVALID,
    MATCH,
    MISMATCH,
    NOT_ASSESSED,
    OK,
    PARTIAL,
    SECTION_UNKNOWN,
    UNKNOWN,
    build_cockpit_swing_read_model,
)
from scripts.swing_recovery_context import build_swing_recovery_context
from scripts.swing_relative_returns import compute_relative_returns

AS_OF = "2026-11-27"


def closes(values: list[float], end: str = AS_OF) -> list[dict]:
    last = date.fromisoformat(end)
    start = last - timedelta(days=len(values) - 1)
    return [{"date": (start + timedelta(days=i)).isoformat(), "close": v} for i, v in enumerate(values)]


SEC = [100.0, 96.0, 90.0, 92.0, 95.0, 97.0]
MKT = [200.0, 199.0, 198.0, 200.0, 202.0, 204.0]
SECTOR = [50.0, 49.0, 48.0, 49.0, 50.0, 51.0]


def relative(as_of: str = AS_OF, periods=(1, 5)) -> dict:
    return compute_relative_returns(
        as_of=as_of,
        security={"symbol": "SYN1", "closes": closes(SEC, as_of)},
        market={"symbol": "SYNMKT", "closes": closes(MKT, as_of)},
        sector={"symbol": "SYNSEC", "closes": closes(SECTOR, as_of)},
        periods=periods,
    )


def recovery(as_of: str = AS_OF, values=SEC) -> dict:
    rows = [{**row, "adjustment_basis": "split_adjusted"} for row in closes(values, as_of)]
    start = rows[0]["date"]
    return build_swing_recovery_context(rows, as_of=as_of, window_start=start, expected_adjustment_basis="split_adjusted")


def model(**kwargs) -> dict:
    kwargs.setdefault("relative_returns", relative())
    kwargs.setdefault("recovery_context", recovery())
    kwargs.setdefault("recovery_symbol", "SYN1")
    return build_cockpit_swing_read_model(**kwargs)


def reason_codes(result: dict) -> list[str]:
    return [r["reason"] for r in result["reasons"]]


class CockpitSwingReadModelTest(unittest.TestCase):
    # --- normal ------------------------------------------------------

    def test_joins_both_results_without_recomputing(self):
        rel, rec = relative(), recovery()
        result = model(relative_returns=rel, recovery_context=rec, provenance={"relative_returns": {"ref": "synthetic://a"}})
        self.assertEqual(OK, result["status"], result["reasons"])
        self.assertEqual([], result["reasons"])
        self.assertEqual(AS_OF, result["as_of"])
        self.assertEqual(NOT_ASSESSED, result["freshness"])
        self.assertEqual(MATCH, result["identity"]["state"])
        self.assertEqual({"state": MATCH, "security": "SYN1", "market": "SYNMKT", "sector": "SYNSEC", "recovery": "SYN1"}, result["identity"])
        for view, raw in zip(result["relative_strength"]["periods"], rel["periods"]):
            for key in ("period_observations", "base_date", "end_date", "returns_pct", "vs_market_pct", "vs_sector_pct"):
                self.assertEqual(raw[key], view[key], key)
        self.assertEqual(rec["ratios"], result["recovery"]["ratios"])
        self.assertEqual(rec["facts"], result["recovery"]["facts"])
        self.assertEqual(rec["window"], result["recovery"]["window"])
        self.assertEqual("split_adjusted", result["recovery"]["adjustment_basis"])
        self.assertEqual(NOT_ASSESSED, result["recovery"]["trend_recovery"])
        self.assertEqual({"ref": "synthetic://a"}, result["relative_strength"]["source"]["provenance"])
        self.assertIsNone(result["recovery"]["source"]["provenance"])
        self.assertEqual("swing_recovery_context_v1", result["recovery"]["source"]["schema"])

    def test_some_periods_unknown_is_partial_and_keeps_reason(self):
        result = model(relative_returns=relative(periods=(1, 5, 20)))
        self.assertEqual(PARTIAL, result["status"])
        section = result["relative_strength"]
        self.assertEqual(PARTIAL, section["status"])
        unknown = [v for v in section["periods"] if v["status"] == UNKNOWN]
        self.assertEqual([20], [v["period_observations"] for v in unknown])
        self.assertEqual("INSUFFICIENT_HISTORY", unknown[0]["reason"])
        self.assertIsNone(unknown[0]["vs_market_pct"])

    # --- missing / unknown -------------------------------------------

    def test_recovery_unknown_shows_no_numbers(self):
        bad = recovery()
        unknown = build_swing_recovery_context([], as_of=AS_OF, window_start="2026-11-20")
        result = model(recovery_context=unknown)
        self.assertEqual(PARTIAL, result["status"])
        self.assertEqual(UNKNOWN, result["recovery"]["status"])
        self.assertEqual(["no observation in the window"], result["recovery"]["unknown_reasons"])
        self.assertTrue(all(v is None for v in result["recovery"]["ratios"].values()))
        self.assertIn(SECTION_UNKNOWN, reason_codes(result))
        self.assertIsNotNone(bad["ratios"]["rebound_from_low"])

    def test_both_unknown_is_unknown(self):
        rel = compute_relative_returns(
            as_of=AS_OF,
            security={"symbol": "SYN1", "closes": []},
            market={"symbol": "SYNMKT", "closes": []},
            sector={"symbol": "SYNSEC", "closes": []},
            periods=(1,),
        )
        rec = build_swing_recovery_context([], as_of=AS_OF, window_start="2026-11-20")
        result = model(relative_returns=rel, recovery_context=rec)
        self.assertEqual(UNKNOWN, result["status"])
        self.assertIsNone(result["relative_strength"]["periods"][0]["returns_pct"])

    def test_missing_recovery_symbol_is_identity_unknown(self):
        for symbol in (None, "", " SYN1", 1):
            result = model(recovery_symbol=symbol)
            self.assertEqual(PARTIAL, result["status"], symbol)
            self.assertEqual(UNKNOWN, result["identity"]["state"])
            self.assertEqual([IDENTITY_UNKNOWN, SECTION_UNKNOWN], reason_codes(result))
            # Unresolved identity is not a conflict: the shared base date stays visible.
            self.assertEqual(AS_OF, result["as_of"])
            # ...but recovery numbers of an unidentified series are quarantined.
            rec = result["recovery"]
            self.assertEqual(UNKNOWN, rec["status"])
            self.assertTrue(all(v is None for v in rec["ratios"].values()), symbol)
            self.assertTrue(all(v is None for v in rec["facts"].values()), symbol)
            self.assertIsNone(rec["adjustment_basis"])
            self.assertEqual(IDENTITY_UNKNOWN, rec["problems"][-1]["problem"])
            # Relative returns of the named security stay visible.
            self.assertTrue(all(v["vs_market_pct"] is not None for v in result["relative_strength"]["periods"]))

    def test_unknown_security_symbol_also_quarantines_recovery(self):
        rel = {**relative(), "symbols": {"security": None, "market": "SYNMKT", "sector": "SYNSEC"}}
        result = model(relative_returns=rel)
        self.assertEqual(UNKNOWN, result["status"])
        self.assertEqual(UNKNOWN, result["identity"]["state"])
        self.assertTrue(all(v is None for v in result["recovery"]["ratios"].values()))

    def test_invalid_inputs_are_section_unknown(self):
        for bad in (None, {}, {"schema": "other"}, {**relative(), "as_of": "2026/11/27"}, {**relative(), "periods": []},
                    {**relative(), "symbols": {"security": "SYN1"}}):
            result = model(relative_returns=bad)
            self.assertEqual(UNKNOWN, result["relative_strength"]["status"], bad)
            self.assertEqual(INPUT_INVALID, result["relative_strength"]["problems"][0]["problem"])
            self.assertNotEqual(OK, result["status"])
        for bad in (None, {"schema": "swing_recovery_context_v1"}, {**recovery(), "window": {"start": "2026-11-28", "as_of": AS_OF}},
                    {**recovery(), "status": "MAYBE"}, {**recovery(), "unknown_reasons": None}):
            result = model(recovery_context=bad)
            self.assertEqual(UNKNOWN, result["recovery"]["status"], bad)
            self.assertEqual(INPUT_INVALID, result["recovery"]["problems"][0]["problem"])

    # --- contradictions ----------------------------------------------

    def test_identity_mismatch_is_conflict_and_hides_numbers(self):
        result = model(recovery_symbol="SYN2")
        self.assertEqual(CONFLICT, result["status"])
        self.assertEqual(MISMATCH, result["identity"]["state"])
        self.assertEqual([IDENTITY_MISMATCH], reason_codes(result))
        self.assertIsNone(result["as_of"])
        self.assertTrue(all(v["vs_market_pct"] is None for v in result["relative_strength"]["periods"]))
        self.assertTrue(all(v is None for v in result["recovery"]["ratios"].values()))

    def test_base_date_mismatch_is_conflict(self):
        result = model(recovery_context=recovery(as_of="2026-11-26"))
        self.assertEqual(CONFLICT, result["status"])
        self.assertEqual([BASE_DATE_MISMATCH], reason_codes(result))
        self.assertEqual({"reason": BASE_DATE_MISMATCH, "relative_returns": AS_OF, "recovery_context": "2026-11-26"}, result["reasons"][0])

    def test_unknown_period_carrying_numbers_is_contradiction(self):
        rel = relative()
        rel["periods"][0] = {**rel["periods"][1], "period_observations": 1, "status": UNKNOWN, "reason": "X"}
        section = model(relative_returns=rel)["relative_strength"]
        self.assertEqual(INPUT_CONTRADICTION, section["problems"][0]["problem"])
        self.assertIsNone(section["periods"][0]["vs_market_pct"])
        self.assertEqual(PARTIAL, section["status"])

    def test_ok_period_with_missing_or_inconsistent_values_is_contradiction(self):
        mutations = (
            {"vs_market_pct": None},
            {"vs_sector_pct": float("nan")},
            {"returns_pct": {"security": 1.0, "market": 1.0}},
            {"end_date": "2026-11-26"},
            {"base_date": "2026-11-28"},
            {"vs_market_pct": True},
        )
        for change in mutations:
            rel = relative(periods=(1,))
            rel["periods"][0] = {**rel["periods"][0], **change}
            section = model(relative_returns=rel)["relative_strength"]
            self.assertEqual(UNKNOWN, section["status"], change)
            self.assertEqual(INPUT_CONTRADICTION, section["problems"][0]["problem"], change)

    def test_duplicate_period_hides_both_values(self):
        rel = relative(periods=(1, 5))
        conflicting = {**rel["periods"][0], "vs_market_pct": rel["periods"][0]["vs_market_pct"] + 1.0}
        rel["periods"] = [rel["periods"][0], conflicting, rel["periods"][1]]
        section = model(relative_returns=rel)["relative_strength"]
        self.assertEqual(PARTIAL, section["status"])
        self.assertEqual([1, 5], [v["period_observations"] for v in section["periods"]])
        dup = section["periods"][0]
        self.assertEqual(UNKNOWN, dup["status"])
        self.assertEqual(INPUT_CONTRADICTION, dup["reason"])
        for key in ("returns_pct", "vs_market_pct", "vs_sector_pct"):
            self.assertIsNone(dup[key], key)
        self.assertEqual(OK, section["periods"][1]["status"])
        self.assertIn(INPUT_CONTRADICTION, [p["problem"] for p in section["problems"]])

    def test_duplicate_only_period_is_unknown(self):
        rel = relative(periods=(1,))
        rel["periods"] = rel["periods"] * 2
        result = model(relative_returns=rel)
        self.assertEqual(UNKNOWN, result["relative_strength"]["status"])
        self.assertIsNone(result["relative_strength"]["periods"][0]["vs_market_pct"])

    def test_huge_integers_are_unknown_not_crash(self):
        rel = relative(periods=(1,))
        rel["periods"][0] = {**rel["periods"][0], "vs_market_pct": 10**400}
        section = model(relative_returns=rel)["relative_strength"]
        self.assertEqual(UNKNOWN, section["status"])
        self.assertEqual(INPUT_CONTRADICTION, section["problems"][0]["problem"])
        rel = relative(periods=(1,))
        rel["periods"][0]["returns_pct"] = {**rel["periods"][0]["returns_pct"], "market": -(10**400)}
        self.assertEqual(UNKNOWN, model(relative_returns=rel)["relative_strength"]["status"])
        rec = recovery()
        rec["ratios"] = {**rec["ratios"], "below_high": 10**400}
        self.assertEqual(UNKNOWN, model(recovery_context=rec)["recovery"]["status"])
        rec = recovery()
        rec["facts"] = {**rec["facts"], "current": {"date": AS_OF, "close": 10**400}}
        self.assertEqual(UNKNOWN, model(recovery_context=rec)["recovery"]["status"])

    def test_recovery_contradictions(self):
        unknown_with_values = {**recovery(), "status": UNKNOWN, "unknown_reasons": ["x"]}
        ok_with_reason = {**recovery(), "unknown_reasons": ["x"]}
        out_of_window = recovery()
        out_of_window["facts"] = {**out_of_window["facts"], "current": {"date": "2026-11-28", "close": 97.0}}
        trend = {**recovery(), "trend_recovery": "RECOVERED"}
        no_ratio = recovery()
        no_ratio["ratios"] = {**no_ratio["ratios"], "below_high": None}
        for bad in (unknown_with_values, ok_with_reason, out_of_window, trend, no_ratio):
            section = model(recovery_context=bad)["recovery"]
            self.assertEqual(UNKNOWN, section["status"])
            self.assertEqual(INPUT_CONTRADICTION, section["problems"][0]["problem"])
            self.assertTrue(all(v is None for v in section["ratios"].values()))

    # --- contract properties -----------------------------------------

    def test_inputs_not_mutated_and_deterministic(self):
        rel, rec = relative(), recovery()
        provenance = {"relative_returns": {"ref": "synthetic://a"}}
        frozen = copy.deepcopy((rel, rec, provenance))
        first = model(relative_returns=rel, recovery_context=rec, provenance=provenance)
        first["relative_strength"]["source"]["provenance"]["ref"] = "changed"
        first["recovery"]["facts"]["current"]["close"] = 0
        self.assertEqual(frozen, (rel, rec, provenance))
        second = model(relative_returns=rel, recovery_context=rec, provenance=provenance)
        self.assertEqual(second, model(relative_returns=rel, recovery_context=rec, provenance=provenance))

    def test_no_signal_threshold_or_freshness_claim(self):
        for result in (model(), model(recovery_symbol=None), model(recovery_symbol="SYN2")):
            # Base-date agreement never becomes a freshness verdict.
            self.assertEqual(NOT_ASSESSED, result["freshness"])
            flat = repr(result).lower()
            for forbidden in ("buy", "sell", "signal", "threshold", "'fresh'", "'stale'", "recovered"):
                self.assertNotIn(forbidden, flat)


if __name__ == "__main__":
    unittest.main()
