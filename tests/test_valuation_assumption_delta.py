"""#1065: differences between valuation assumption snapshots (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.valuation_assumption_delta import (
    STATUS_NOT_COMPARABLE,
    STATUS_OK,
    STATUS_UNAVAILABLE,
    STATUS_UNKNOWN,
)
from scripts.valuation_assumption_delta import build_valuation_assumption_delta as build

JPY = {"net_income_unit_output": "jpy", "net_income_unit_source": "synthetic"}


def snap(*, as_of="2026-08-09", fy="FY2029", code="9999", price=10000, shares=100_000_000,
         basis="CURRENT_DILUTED_SHARES", bear=None, base=None, bull=None):
    return {
        "security_code": code, "company_name": "SYNTHETIC", "research_as_of": as_of, "target_fiscal_year": fy,
        "price": {"value": price, "as_of": as_of, "source": "SYNTHETIC"},
        "share_basis": {"diluted_shares": shares, "as_of": as_of, "assumption": basis},
        "scenarios": {
            "bear": bear if bear is not None else {"eps": 300, "confidence": "LOW"},
            "base": base if base is not None else {"eps": 400, "net_income": 40_000_000_000, "provenance": JPY},
            "bull": bull if bull is not None else {"eps": 500},
        },
    }


def after(**kw):
    kw.setdefault("as_of", "2026-11-30")
    return snap(**kw)


def test_eps_per_and_net_income_deltas_per_scenario():
    r = build(snap(), after(base={"eps": 440, "net_income": 44_000_000_000, "provenance": JPY}))
    assert r["status"] == STATUS_OK and r["reasons"] == []
    base = r["scenarios"]["base"]
    assert base["eps"]["before"] == 400 and base["eps"]["after"] == 440
    assert base["eps"]["delta"] == 40 and base["eps"]["delta_pct"] == pytest.approx(0.1)
    assert base["forward_per"]["before"] == 25 and base["forward_per"]["after"] == pytest.approx(22.73)
    assert base["forward_per"]["delta"] == pytest.approx(-2.27)
    assert base["net_income"]["delta"] == 4_000_000_000 and base["net_income"]["status"] == STATUS_OK
    assert r["scenarios"]["bull"]["eps"]["delta"] == 0
    assert r["snapshots"]["after"]["research_as_of"] == "2026-11-30"


def test_price_change_alone_moves_per_and_is_reported():
    r = build(snap(), after(price=11000))
    assert r["price"]["delta"] == 1000 and r["price"]["as_of"] == {"before": "2026-08-09", "after": "2026-11-30"}
    assert r["scenarios"]["base"]["eps"]["delta"] == 0
    assert r["scenarios"]["base"]["forward_per"]["delta"] == pytest.approx(2.5)


def test_no_target_price_or_recommendation_in_output():
    text = json.dumps(build(snap(), after()))
    for word in ("implied_prices", "per_15", "target_price", '"BUY"', '"SELL"', '"HOLD"', "threshold_"):
        assert word not in text


def test_different_fiscal_year_is_not_comparable():
    r = build(snap(), after(fy="FY2030"))
    assert r["status"] == STATUS_NOT_COMPARABLE
    assert "snapshots target different fiscal years" in r["reasons"]
    for name in ("bear", "base", "bull"):
        for field in ("eps", "forward_per", "net_income"):
            assert r["scenarios"][name][field]["status"] == STATUS_NOT_COMPARABLE
            assert r["scenarios"][name][field]["delta"] is None
    assert r["price"]["delta"] is None


def test_different_security_is_not_comparable():
    r = build(snap(), after(code="8888"))
    assert r["status"] == STATUS_NOT_COMPARABLE and r["security_code"] is None
    assert "snapshots are for different securities" in r["reasons"]


def test_share_basis_change_blocks_per_share_values_only():
    r = build(snap(), after(basis="POST_SPLIT_2_FOR_1", shares=200_000_000,
                            base={"eps": 200, "net_income": 40_000_000_000, "provenance": JPY}))
    assert r["status"] == STATUS_OK
    assert any("share basis changed" in x for x in r["reasons"])
    base = r["scenarios"]["base"]
    assert base["eps"]["status"] == STATUS_NOT_COMPARABLE and base["eps"]["delta"] is None
    assert base["forward_per"]["status"] == STATUS_NOT_COMPARABLE
    assert base["net_income"]["status"] == STATUS_OK and base["net_income"]["delta"] == 0
    assert r["share_basis"]["diluted_shares"]["delta"] == 100_000_000


@pytest.mark.parametrize("before_unit,after_unit", [
    (JPY, {"net_income_unit_output": "million_jpy"}), (JPY, {}), ({}, {}),
])
def test_net_income_unit_mismatch_or_undeclared_is_not_comparable(before_unit, after_unit):
    r = build(snap(base={"eps": 400, "net_income": 40_000_000_000, "provenance": before_unit}),
              after(base={"eps": 400, "net_income": 40_000, "provenance": after_unit}))
    ni = r["scenarios"]["base"]["net_income"]
    assert ni["status"] == STATUS_NOT_COMPARABLE and ni["delta"] is None
    assert "unit" in ni["reason"]
    assert r["scenarios"]["base"]["eps"]["status"] == STATUS_OK  # explicit EPS unaffected


def test_eps_derived_from_net_income_requires_declared_jpy():
    ok = build(snap(bear={"net_income": 30_000_000_000, "provenance": JPY}),
               after(bear={"net_income": 33_000_000_000, "provenance": JPY}))
    bear = ok["scenarios"]["bear"]
    assert bear["eps"]["source"] == {"before": "NET_INCOME_DIV_SHARES", "after": "NET_INCOME_DIV_SHARES"}
    assert bear["eps"]["delta"] == 30 and bear["forward_per"]["status"] == STATUS_OK

    undeclared = build(snap(bear={"net_income": 30_000_000_000}), after(bear={"net_income": 33_000_000_000}))
    bear = undeclared["scenarios"]["bear"]
    assert bear["eps"]["status"] == STATUS_NOT_COMPARABLE and bear["forward_per"]["status"] == STATUS_NOT_COMPARABLE
    assert "jpy" in bear["eps"]["reason"]


def test_missing_values_are_unavailable_not_estimated():
    r = build(snap(bull={}), after(bull={"eps": 500}))
    bull = r["scenarios"]["bull"]
    assert bull["eps"]["status"] == STATUS_UNAVAILABLE and bull["eps"]["before"] is None
    assert "before" in bull["eps"]["reason"]
    assert bull["forward_per"]["status"] == STATUS_UNAVAILABLE
    assert bull["net_income"]["status"] == STATUS_UNAVAILABLE
    assert r["status"] == STATUS_OK


def test_net_income_on_one_side_only_is_unavailable():
    r = build(snap(), after(base={"eps": 400}))
    ni = r["scenarios"]["base"]["net_income"]
    assert ni["status"] == STATUS_UNAVAILABLE and "after" in ni["reason"]


@pytest.mark.parametrize("eps", [0, -10])
def test_non_positive_eps_makes_per_not_comparable(eps):
    r = build(snap(), after(bull={"eps": eps}))
    bull = r["scenarios"]["bull"]
    assert bull["eps"]["status"] == STATUS_OK and bull["eps"]["after"] == eps
    assert bull["forward_per"]["status"] == STATUS_NOT_COMPARABLE
    assert "not meaningful" in bull["forward_per"]["reason"]


def test_delta_pct_is_none_when_before_is_zero():
    r = build(snap(bull={"eps": 0}), after(bull={"eps": 10}))
    assert r["scenarios"]["bull"]["eps"]["delta"] == 10 and r["scenarios"]["bull"]["eps"]["delta_pct"] is None


@pytest.mark.parametrize("field,value", [
    ("security_code", None), ("security_code", " "), ("target_fiscal_year", None),
    ("research_as_of", None), ("research_as_of", "2026/08/09"), ("research_as_of", "2026-08-09T00:00:00+09:00x"),
])
def test_missing_metadata_is_unknown(field, value):
    bad = snap()
    bad[field] = value
    r = build(bad, after())
    assert r["status"] == STATUS_UNKNOWN and r["scenarios"] is None
    assert any(x.startswith("before:") for x in r["reasons"])


def test_missing_price_as_of_is_unknown():
    bad = after()
    bad["price"]["as_of"] = None
    assert any("price.as_of" in x for x in build(snap(), bad)["reasons"])


def test_after_older_than_before_is_unknown():
    r = build(snap(as_of="2026-11-30"), snap(as_of="2026-08-09"))
    assert r["status"] == STATUS_UNKNOWN
    assert "after.research_as_of is earlier than before.research_as_of" in r["reasons"]


@pytest.mark.parametrize("mutate", [
    lambda s: s.update(price={"value": None, "as_of": "2026-11-30"}),
    lambda s: s.update(price={"value": -1, "as_of": "2026-11-30"}),
    lambda s: s["scenarios"].update(base={"eps": "400"}),
    lambda s: s["scenarios"].update(base={"eps": True}),
    lambda s: s["scenarios"].update(base={"eps": float("nan")}),
    lambda s: s["scenarios"].update(base={"eps": 10**400}),
    lambda s: s.update(share_basis={"diluted_shares": "many", "assumption": "CURRENT_DILUTED_SHARES"}),
])
def test_snapshot_rejected_by_simulator_is_unknown(mutate):
    bad = after()
    mutate(bad)
    r = build(snap(), bad)
    assert r["status"] == STATUS_UNKNOWN
    assert any(x.startswith("after: rejected by forward_per_simulator") for x in r["reasons"])


@pytest.mark.parametrize("bad", [
    None, [], "x", {"price": "10000"}, {"scenarios": []}, {"share_basis": 5},
    {"scenarios": {"base": "x"}}, {"scenarios": {"base": {"eps": 1, "provenance": "jpy"}}},
])
def test_malformed_shapes_are_unknown_without_raising(bad):
    payload = bad if not isinstance(bad, dict) else {**after(), **bad}
    r = build(snap(), payload)
    assert r["status"] == STATUS_UNKNOWN
    assert any(x.startswith("after:") for x in r["reasons"])


def test_deterministic_and_inputs_not_mutated():
    b, a = snap(), after(base={"eps": 440, "net_income": 44_000_000_000, "provenance": JPY})
    before_copy, after_copy = copy.deepcopy(b), copy.deepcopy(a)
    first, second = build(b, a), build(b, a)
    assert b == before_copy and a == after_copy
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    json.dumps(first, allow_nan=False)


# --- Rei #1154 (3215fc8) P2/P3 ---------------------------------------------------

UPPER_JPY = {"net_income_unit_input": "JPY_MN", "net_income_unit_output": "JPY"}  # earnings_driver adapter


def test_unit_is_compared_case_insensitively_across_producers():
    r = build(snap(bear={"eps": None, "net_income": 30_000_000_000, "provenance": UPPER_JPY}),
              after(bear={"eps": None, "net_income": 33_000_000_000, "provenance": UPPER_JPY}))
    bear = r["scenarios"]["bear"]
    assert bear["eps"]["status"] == STATUS_OK and bear["eps"]["delta"] == 30
    assert bear["forward_per"]["status"] == STATUS_OK
    mixed = build(snap(), after(base={"eps": 400, "net_income": 44_000_000_000, "provenance": UPPER_JPY}))
    assert mixed["scenarios"]["base"]["net_income"]["status"] == STATUS_OK
    assert mixed["scenarios"]["base"]["net_income"]["unit"] == {"before": "jpy", "after": "jpy"}


@pytest.mark.parametrize("confidence", [float("nan"), float("inf"), 5, True, ["LOW"]])
def test_non_label_confidence_is_dropped_and_output_stays_json_safe(confidence):
    r = build(snap(bull={"eps": 500, "confidence": confidence}), after())
    assert r["scenarios"]["bull"]["confidence"]["before"] is None
    json.dumps(r, allow_nan=False)
