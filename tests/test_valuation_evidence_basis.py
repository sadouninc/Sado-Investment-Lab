"""#1096: price evidence vs assumption basis of an existing valuation result (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json
from dataclasses import replace
from datetime import date

import pytest

from scripts.boj_market_data import PROVIDER_OK, PROVIDER_UNAVAILABLE, MarketDataRecord
from scripts.canonical_market_data import canonical_from_daily_record
from scripts.forward_per_simulator import simulate
from scripts.sony_canonical_valuation import (
    SonyValuationConsumers,
    SonyValuationScenario,
    build_sony_canonical_valuation,
)
from scripts.valuation_evidence_basis import (
    EVIDENCE_INVALID,
    EVIDENCE_MIXED,
    EVIDENCE_NOT_MARKET,
    EVIDENCE_OK,
    EVIDENCE_UNAVAILABLE,
    RELATION_NOT_COMPARABLE,
    RELATION_PRICE_AFTER,
    RELATION_PRICE_BEFORE,
    RELATION_SAME_DAY,
    STATUS_OK,
    STATUS_UNKNOWN,
)
from scripts.valuation_evidence_basis import build_valuation_evidence_basis as build

MARKET_DATE = date(2026, 8, 14)


# --- fixtures: Sony canonical valuation (#1032) -----------------------------------

def sony(*, scenario_as_of="2026-08-10", provider_status=PROVIDER_OK):
    daily = MarketDataRecord(
        instrument_code="6758", instrument_kind="security", market_date=MARKET_DATE, source="SYNTHETIC",
        source_timestamp="2026-08-14T15:45:00+09:00", open=3990.0, high=4050.0, low=3980.0, close=4030.0,
        volume=1e7, adjustment_basis="split_adjusted")
    record = canonical_from_daily_record(daily, security_id="JP:6758", provider_status=provider_status,
                                         not_market_truth=False)
    scenario = SonyValuationScenario(scenario_eps=200.0, fair_per_low=18.0, fair_per_high=20.0,
                                     scenario_as_of=scenario_as_of)
    return build_sony_canonical_valuation(record, expected_trading_date=MARKET_DATE,
                                          expected_adjustment_basis="split_adjusted", scenario=scenario)


# --- fixtures: forward PER simulation (#117) ---------------------------------------

def sim_input(*, research_as_of="2026-08-09", price_as_of="2026-08-14", provenance_as_of=None):
    prov = {"source_type": "COMPANY_GUIDANCE", "source_refs": ["fixture://ir/2026q1"]}
    if provenance_as_of is not None:
        prov["as_of"] = provenance_as_of
    return {
        "security_code": "9999", "research_as_of": research_as_of, "target_fiscal_year": "FY2027",
        "price": {"value": 10000, "as_of": price_as_of, "source": "SYNTHETIC_CLOSE"},
        "share_basis": {"diluted_shares": 1e8, "as_of": "2026-06-30", "assumption": "CURRENT_DILUTED_SHARES"},
        "scenarios": {name: {"eps": eps, "provenance": dict(prov)}
                      for name, eps in (("bear", 300), ("base", 400), ("bull", 500))},
    }


def sim(**kw):
    price = kw.pop("custom_price", None)
    return simulate(sim_input(**kw), price=price)


# --- Sony canonical valuation --------------------------------------------------------

def test_sony_keeps_price_identity_and_scenario_basis_apart():
    r = build(sony())
    assert r["status"] == STATUS_OK and r["kind"] == "sony_canonical_valuation"
    p, a = r["price_evidence"], r["assumption_basis"]
    assert p["status"] == EVIDENCE_OK and p["as_of_date_jst"] == "2026-08-14"
    assert p["trading_date"] == "2026-08-14" and p["source"] == "SYNTHETIC"
    assert p["security_id"] == "JP:6758" and p["adjustment_basis"] == "split_adjusted"
    assert a["status"] == EVIDENCE_OK and a["as_of"] == "2026-08-10"
    assert a["source_refs"] is None and "not recorded" in a["source_refs_note"]
    assert r["timing"] == {"relation": RELATION_PRICE_AFTER, "days_price_after_assumption": 4}


def test_sony_consumers_pair_is_accepted():
    assert build(sony())["status"] == STATUS_OK
    assert build(sony().decision_board)["timing"]["days_price_after_assumption"] == 4


def test_sony_consumers_that_differ_are_unknown():
    pair = sony()
    other = SonyValuationConsumers(pair.decision_board, replace(pair.fair_per_consumer, scenario_as_of="2026-01-01"))
    r = build(other)
    assert r["status"] == STATUS_UNKNOWN
    assert any("differ" in x for x in r["reasons"])


def test_sony_gate_failure_makes_price_unavailable_and_keeps_reasons():
    r = build(sony(provider_status=PROVIDER_UNAVAILABLE))
    p = r["price_evidence"]
    assert p["status"] == EVIDENCE_UNAVAILABLE and p["as_of"] is None
    assert p["validation_reasons"]  # gate reasons carried through, not re-derived
    assert p["trading_date"] == "2026-08-14"  # identity evidence is still shown
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE and r["status"] == STATUS_UNKNOWN
    assert any("Price Identity Gate" in x for x in r["reasons"])


@pytest.mark.parametrize("scenario_as_of,status", [(None, EVIDENCE_UNAVAILABLE), ("", EVIDENCE_UNAVAILABLE),
                                                   ("16/08/2026", EVIDENCE_INVALID)])
def test_sony_missing_or_invalid_scenario_basis(scenario_as_of, status):
    r = build(sony(scenario_as_of=scenario_as_of))
    assert r["assumption_basis"]["status"] == status
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE


# --- forward PER simulation ------------------------------------------------------------

def test_simulation_keeps_price_source_research_date_and_scenario_provenance():
    r = build(sim(provenance_as_of="2026-08-09"))
    assert r["status"] == STATUS_OK and r["kind"] == "forward_per_simulation"
    assert r["price_evidence"]["source"] == "SYNTHETIC_CLOSE" and r["price_evidence"]["mode"] == "CURRENT"
    a = r["assumption_basis"]
    assert a["status"] == EVIDENCE_OK and a["as_of"] == "2026-08-09"
    assert a["scenarios"]["base"] == {"source_type": "COMPANY_GUIDANCE", "source_refs": ["fixture://ir/2026q1"],
                                      "as_of": "2026-08-09", "as_of_date_jst": "2026-08-09", "status": EVIDENCE_OK}
    assert a["share_basis_as_of"] == "2026-06-30" and a["target_fiscal_year"] == "FY2027"
    assert r["timing"] == {"relation": RELATION_PRICE_AFTER, "days_price_after_assumption": 5}


@pytest.mark.parametrize("price_as_of,relation,days", [
    ("2026-08-09", RELATION_SAME_DAY, 0), ("2026-08-08", RELATION_PRICE_BEFORE, -1),
    ("2026-08-08T15:00:00Z", RELATION_SAME_DAY, 0),  # 00:00 JST on 08-09
    ("2026-08-09T14:59:59Z", RELATION_SAME_DAY, 0), ("2026-08-09T15:00:00Z", RELATION_PRICE_AFTER, 1),
])
def test_relation_boundaries_compare_jst_dates(price_as_of, relation, days):
    r = build(sim(price_as_of=price_as_of))
    assert r["timing"] == {"relation": relation, "days_price_after_assumption": days}


def test_custom_price_is_not_market_evidence():
    r = build(sim(custom_price=9000))
    assert r["price_evidence"]["status"] == EVIDENCE_NOT_MARKET
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE and r["status"] == STATUS_UNKNOWN
    assert any("CUSTOM" in x for x in r["reasons"])


@pytest.mark.parametrize("field,value,which,status", [
    ("price_as_of", None, "price_evidence", EVIDENCE_UNAVAILABLE),
    ("price_as_of", "2026-08-14T15:00:00", "price_evidence", EVIDENCE_INVALID),  # naive instant
    ("price_as_of", "yesterday", "price_evidence", EVIDENCE_INVALID),
    ("research_as_of", None, "assumption_basis", EVIDENCE_UNAVAILABLE),
    ("research_as_of", "2026-02-30", "assumption_basis", EVIDENCE_INVALID),
])
def test_missing_or_invalid_timestamps_are_explicit(field, value, which, status):
    r = build(sim(**{field: value}))
    assert r[which]["status"] == status
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE and r["status"] == STATUS_UNKNOWN
    assert r["reasons"]


def test_scenario_date_different_from_research_date_is_mixed():
    r = build(sim(provenance_as_of="2026-07-01"))
    assert r["assumption_basis"]["status"] == EVIDENCE_MIXED
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE
    assert any("2026-07-01" in x and "2026-08-09" in x for x in r["reasons"])


def test_scenario_dates_disagreeing_with_each_other_are_mixed_even_without_research_date():
    payload = sim_input(research_as_of=None, provenance_as_of="2026-08-09")
    payload["scenarios"]["bull"]["provenance"]["as_of"] = "2026-08-01"
    r = build(simulate(payload))
    assert r["assumption_basis"]["status"] == EVIDENCE_MIXED


def test_scenario_without_provenance_date_is_unavailable_but_not_mixed():
    r = build(sim())
    assert r["assumption_basis"]["status"] == EVIDENCE_OK
    assert r["assumption_basis"]["scenarios"]["bear"]["status"] == EVIDENCE_UNAVAILABLE


def test_invalid_scenario_provenance_date_is_reported():
    payload = sim_input(provenance_as_of="2026-08-09")
    payload["scenarios"]["bear"]["provenance"]["as_of"] = "not-a-date"
    r = build(simulate(payload))
    assert r["assumption_basis"]["scenarios"]["bear"]["status"] == EVIDENCE_INVALID
    assert any("scenario bear" in x for x in r["reasons"])
    assert r["assumption_basis"]["status"] == EVIDENCE_INVALID
    assert r["status"] == STATUS_UNKNOWN and r["timing"]["relation"] == RELATION_NOT_COMPARABLE


# --- contract -----------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [None, 5, "x", [], {}, {"price": {}}, {"scenario_results": {}}])
def test_unsupported_input_is_unknown_without_raising(bad):
    r = build(bad)
    assert r["status"] == STATUS_UNKNOWN and r["kind"] is None
    assert r["price_evidence"] is None


def test_no_values_are_recomputed_or_copied_and_input_not_mutated():
    result = sim(provenance_as_of="2026-08-09")
    before = copy.deepcopy(result)
    r = build(result)
    assert result == before
    text = json.dumps(r, allow_nan=False)
    for word in ('"forward_per"', '"implied_prices"', '"eps"', '"value"', '"fair_value_low"', '"current_per"',
                 '"gap_to_fair_low"', '"current_price"', '"BUY"', '"SELL"'):
        assert word not in text
    assert json.dumps(build(result), sort_keys=True) == json.dumps(r, sort_keys=True)
    sony_text = json.dumps(build(sony()), allow_nan=False)
    for word in ('"current_price"', '"current_per"', '"fair_value_low"', '"gap_to_fair_low"', '"price"'):
        assert word not in sony_text


@pytest.mark.parametrize("value", [20260809, 2026.0, True, ["2026-08-09"], {"d": 1}, float("nan")])
def test_non_string_timestamps_are_invalid_and_output_stays_json_safe(value):
    payload = sim_input(provenance_as_of="2026-08-09")
    result = simulate(payload)
    result["research_as_of"] = value
    result["price"]["as_of"] = value
    result["scenario_results"]["base"]["provenance"]["as_of"] = value
    result["share_basis"]["as_of"] = value
    r = build(result)
    assert r["price_evidence"]["status"] == EVIDENCE_INVALID
    assert r["assumption_basis"]["status"] == EVIDENCE_INVALID
    assert r["status"] == STATUS_UNKNOWN
    json.dumps(r, allow_nan=False)


def test_date_objects_are_accepted():
    result = sim(provenance_as_of="2026-08-09")
    result["research_as_of"] = date(2026, 8, 9)
    result["price"]["as_of"] = date(2026, 8, 14)
    r = build(result)
    assert r["timing"]["days_price_after_assumption"] == 5 and r["assumption_basis"]["as_of"] == "2026-08-09"


# --- Amazon Q #1159 (eb6b389) ----------------------------------------------------------

def test_invalid_research_date_still_reports_disagreeing_scenario_dates():
    payload = sim_input(research_as_of="2026/08/09", provenance_as_of="2026-08-09")
    payload["scenarios"]["bull"]["provenance"]["as_of"] = "2026-08-01"
    r = build(simulate(payload))
    assert r["assumption_basis"]["status"] == EVIDENCE_INVALID
    assert any("scenario provenance dates differ" in x for x in r["reasons"])


@pytest.mark.parametrize("field,value", [("research_as_of", True), ("research_as_of", 20260809),
                                         ("price_as_of", True), ("price_as_of", 20260814)])
def test_non_string_timestamps_through_simulate_input_are_invalid(field, value):
    r = build(sim(**{field: value}))
    which = "assumption_basis" if field == "research_as_of" else "price_evidence"
    assert r[which]["status"] == EVIDENCE_INVALID
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE
    json.dumps(r, allow_nan=False)


# --- Rei #1159 (a91b09b) P1 / P3 ---------------------------------------------------------

@pytest.mark.parametrize("bad", ["2025/11/20", "2025-11-20T00:00:00"])  # slash form, naive instant
def test_invalid_scenario_date_fails_closed_for_the_whole_result(bad):
    payload = sim_input(research_as_of="2026-11-20", price_as_of="2026-11-30")
    payload["scenarios"]["bull"]["provenance"]["as_of"] = bad
    r = build(simulate(payload))
    assert r["assumption_basis"]["scenarios"]["bull"]["status"] == EVIDENCE_INVALID
    assert r["assumption_basis"]["status"] == EVIDENCE_INVALID
    assert r["status"] == STATUS_UNKNOWN
    assert r["timing"] == {"relation": RELATION_NOT_COMPARABLE, "days_price_after_assumption": None}


def test_mixed_takes_precedence_over_invalid_scenario_date():
    payload = sim_input(research_as_of="2026-08-09", provenance_as_of="2026-07-01")
    payload["scenarios"]["bull"]["provenance"]["as_of"] = "bad"
    r = build(simulate(payload))
    assert r["assumption_basis"]["status"] == EVIDENCE_MIXED
    assert r["timing"]["relation"] == RELATION_NOT_COMPARABLE


@pytest.mark.parametrize("empty", ["", "   "])
def test_empty_scenario_date_is_unavailable_like_other_fields(empty):
    payload = sim_input(provenance_as_of="2026-08-09")
    payload["scenarios"]["bear"]["provenance"]["as_of"] = empty
    r = build(simulate(payload))
    bear = r["assumption_basis"]["scenarios"]["bear"]
    assert bear["status"] == EVIDENCE_UNAVAILABLE and bear["as_of"] is None
    assert r["assumption_basis"]["status"] == EVIDENCE_OK and r["status"] == STATUS_OK
