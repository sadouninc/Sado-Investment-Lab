"""#1045: keep cash vs redeploy, over hypothetical amounts (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.cash_buffer_scenarios import STATUS_OK, STATUS_UNKNOWN
from scripts.cash_buffer_scenarios import build_cash_buffer_scenarios as build
from scripts.portfolio_risk_preflight import calculate_trade_impact


def capital(*, cash=2_000_000, equity=5_000_000, margin=0, data_status="CURRENT", account_type="CASH", **extra):
    before = {"cash_available": cash, "gross_exposure": 4_000_000, "margin_exposure": margin,
              "position_notional": 500_000, "portfolio_equity": equity, **extra}
    return calculate_trade_impact({
        "captured_at": "2026-12-01T08:00:00+09:00", "portfolio_ref": "portfolio:synthetic:v1",
        "proposed_action": {"security_code": "9999", "action": "BUY", "quantity": 100, "price": 10000,
                            "account_type": account_type},
        "before": {k: v for k, v in before.items() if v is not None},
        "rules": {}, "data_status": data_status,
    })


def sc(label, amount, unit="JPY"):
    return {"label": label, "amount": amount, "unit": unit}


DEFAULT = [sc("keep cash", 0), sc("redeploy 500k", 500_000), sc("redeploy 1.5m", 1_500_000)]


_DEFAULT = object()


def run(result=_DEFAULT, scenarios=_DEFAULT, unit="JPY"):
    return build(capital() if result is _DEFAULT else result,
                 scenarios=DEFAULT if scenarios is _DEFAULT else scenarios, capital_unit=unit)


def test_before_and_after_cash_for_each_amount():
    r = run()
    assert r["status"] == STATUS_OK and r["reasons"] == []
    assert r["before"] == {"cash_available": 2_000_000.0, "portfolio_equity": 5_000_000.0, "cash_share": 0.4}
    keep, mid, big = r["scenarios"]
    assert (keep["cash_after"], keep["cash_change"], keep["cash_share_after"]) == (2_000_000.0, -0.0, 0.4)
    assert (mid["cash_after"], mid["cash_share_after"]) == (1_500_000.0, 0.3)
    assert big["cash_after"] == 500_000.0 and big["cash_share_after"] == pytest.approx(0.1)
    assert all(s["exceeds_available_cash"] is False for s in r["scenarios"])


def test_amount_above_cash_is_a_fact_not_a_rule_result():
    r = run(scenarios=[sc("all in", 2_000_000), sc("over", 2_500_000)])
    exact, over = r["scenarios"]
    assert exact["cash_after"] == 0 and exact["exceeds_available_cash"] is False
    assert over["cash_after"] == -500_000 and over["exceeds_available_cash"] is True
    assert over["status"] == STATUS_OK
    text = json.dumps(r)
    for word in ("PASS", "WARN", "BLOCK", "minimum_cash", "hard_limit", '"BUY"', "trade_action"):
        assert word not in text


def test_margin_is_reported_separately_and_never_added_to_cash():
    r = run(capital(margin=3_000_000, margin_deposit=800_000, account_type="MARGIN"))
    assert r["before"]["cash_available"] == 2_000_000.0
    assert r["margin_not_cash"]["values"] == {"margin_exposure": 3_000_000.0, "margin_deposit": 800_000.0}
    assert r["scenarios"][1]["cash_after"] == 1_500_000.0  # deposit not counted as spendable cash
    assert r["account_type"] == "MARGIN"


@pytest.mark.parametrize("status", ["STALE", "PARTIAL", "UNKNOWN"])
def test_non_current_capital_result_is_unknown(status):
    r = run(capital(data_status=status))
    assert r["status"] == STATUS_UNKNOWN
    assert any(status in x for x in r["reasons"])
    assert r["before"] == {"cash_available": None, "portfolio_equity": None, "cash_share": None}
    assert all(s["status"] == STATUS_UNKNOWN and s["cash_after"] is None for s in r["scenarios"])


@pytest.mark.parametrize("cash", [None, -1, float("nan"), float("inf"), True, "2000000", 10**400])
def test_missing_negative_or_invalid_cash_is_unknown(cash):
    result = capital()
    result["before"]["cash_available"] = cash
    r = run(result)
    assert r["status"] == STATUS_UNKNOWN
    assert any("cash_available" in x for x in r["reasons"])
    assert all(s["cash_after"] is None for s in r["scenarios"])
    assert r["before"]["portfolio_equity"] is None


@pytest.mark.parametrize("amount", [None, -1, float("nan"), float("inf"), True, "500000", 10**400])
def test_invalid_amount_makes_only_that_scenario_unknown(amount):
    r = run(scenarios=[sc("ok", 100_000), sc("bad", amount)])
    ok, bad = r["scenarios"]
    assert ok["status"] == STATUS_OK and ok["cash_after"] == 1_900_000.0
    assert bad["status"] == STATUS_UNKNOWN and bad["cash_after"] is None
    assert r["status"] == STATUS_UNKNOWN
    assert "one or more scenarios are UNKNOWN" in r["reasons"]


@pytest.mark.parametrize("unit", ["JPY_MN", "jpy", "USD", None, 1, ""])
def test_unit_mismatch_is_unknown_without_conversion(unit):
    r = run(scenarios=[sc("mismatch", 1, unit=unit)])
    row = r["scenarios"][0]
    assert row["status"] == STATUS_UNKNOWN and row["cash_after"] is None
    assert any("does not match capital_unit" in x for x in row["reasons"])


def test_missing_equity_leaves_share_unavailable_but_cash_compared():
    result = capital()
    del result["before"]["portfolio_equity"]
    r = run(result)
    assert r["status"] == STATUS_OK
    assert r["before"]["cash_share"] is None
    assert r["scenarios"][1]["cash_after"] == 1_500_000.0 and r["scenarios"][1]["cash_share_after"] is None


@pytest.mark.parametrize("bad", [None, 5, "x", [], {}, {"before": "x"}, {"before": None}])
def test_unsupported_capital_result_is_unknown_without_raising(bad):
    r = run(bad)
    assert r["status"] == STATUS_UNKNOWN
    assert any("expected portfolio_risk_preflight" in x for x in r["reasons"])
    json.dumps(r, allow_nan=False)


@pytest.mark.parametrize("kw", [
    {"capital_unit": ""}, {"capital_unit": None}, {"capital_unit": 5},
    {"scenarios": []}, {"scenarios": None}, {"scenarios": "keep"}, {"scenarios": {"label": "x"}},
    {"scenarios": [sc("a", 1), sc("a", 2)]}, {"scenarios": [{"amount": 1, "unit": "JPY"}]},
    {"scenarios": [sc(" ", 1)]}, {"scenarios": [None]}, {"scenarios": 5},
])
def test_invalid_arguments_raise(kw):
    args = {"scenarios": DEFAULT, "capital_unit": "JPY", **kw}
    with pytest.raises(ValueError):
        build(capital(), **args)


def test_deterministic_json_safe_and_inputs_not_mutated():
    result, scenarios = capital(), copy.deepcopy(DEFAULT)
    before_result, before_scenarios = copy.deepcopy(result), copy.deepcopy(scenarios)
    a, b = run(result, scenarios), run(result, scenarios)
    assert result == before_result and scenarios == before_scenarios
    assert json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


# --- Rei #1168 (f46f4ee) P1 / P2 -----------------------------------------------------------

@pytest.mark.parametrize("result", [{"before": {}, "data_status": "UNKNOWN"}, {"before": {}, "data_status": "CURRENT"}])
def test_empty_before_is_unknown_without_raising(result):
    r = run(result)
    assert r["status"] == STATUS_UNKNOWN
    assert any("cash_available is missing" in x for x in r["reasons"])
    assert all(s["status"] == STATUS_UNKNOWN and s["cash_after"] is None for s in r["scenarios"])
    json.dumps(r, allow_nan=False)


def test_real_capital_result_without_before_is_unknown():
    real = calculate_trade_impact({
        "data_status": "UNKNOWN", "captured_at": "2026-12-01T08:00:00+09:00", "portfolio_ref": "p1",
        "proposed_action": {"security_code": "9999", "action": "BUY", "account_type": "CASH",
                            "quantity": 1, "price": 100}})
    assert real["before"] == {}
    r = run(real)
    assert r["status"] == STATUS_UNKNOWN
    assert any("data_status" in x for x in r["reasons"]) and any("cash_available" in x for x in r["reasons"])


@pytest.mark.parametrize("field,value", [("portfolio_equity", -1), ("portfolio_equity", "5000000"),
                                         ("portfolio_equity", 0), ("margin_exposure", -5),
                                         ("margin_deposit", float("nan"))])
def test_invalid_informational_values_are_hidden_with_a_note(field, value):
    result = capital(margin_deposit=100)
    result["before"][field] = value
    r = run(result)
    assert r["status"] == STATUS_OK  # cash comparison does not depend on these
    assert any(field in note for note in r["notes"])
    if field == "portfolio_equity":
        assert r["before"]["portfolio_equity"] is None and r["before"]["cash_share"] is None
    else:
        assert r["margin_not_cash"]["values"][field] is None
    json.dumps(r, allow_nan=False)


def test_valid_inputs_have_no_notes():
    assert run()["notes"] == []
