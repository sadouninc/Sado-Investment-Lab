"""#1041: swing context (rebound from period low / distance to period high), synthetic only.

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json
from datetime import date, datetime

import pytest

from scripts.swing_recovery_context import (
    STATUS_OK,
    STATUS_UNKNOWN,
    build_swing_recovery_context as build,
)

BASIS = "split_adjusted"


def obs(day, close, basis=BASIS):
    return {"date": day, "close": close, "adjustment_basis": basis}


def drop_and_rebound():
    # high 1000 on 11-02, sharp drop to 700 on 11-05, rebound to 840 on 11-09
    return [obs("2026-11-01", 950), obs("2026-11-02", 1000), obs("2026-11-04", 800),
            obs("2026-11-05", 700), obs("2026-11-06", 760), obs("2026-11-09", 840)]


def run(rows=None, **kw):
    kw.setdefault("as_of", "2026-11-09")
    kw.setdefault("window_start", "2026-11-01")
    return build(drop_and_rebound() if rows is None else rows, **kw)


def test_drop_and_rebound_facts_and_ratios():
    r = run(expected_adjustment_basis=BASIS)
    assert r["status"] == STATUS_OK, r["unknown_reasons"]
    assert r["facts"]["period_high"] == {"date": "2026-11-02", "close": 1000.0}
    assert r["facts"]["period_low"] == {"date": "2026-11-05", "close": 700.0}
    assert r["facts"]["current"] == {"date": "2026-11-09", "close": 840.0}
    assert r["facts"]["low_after_high"] is True
    assert r["facts"]["rebound_observed"] is True
    assert r["ratios"]["rebound_from_low"] == pytest.approx(0.2)
    assert r["ratios"]["below_high"] == pytest.approx(0.16)
    assert r["ratios"]["upside_to_high"] == pytest.approx(1000 / 840 - 1)
    assert r["window"] == {"start": "2026-11-01", "as_of": "2026-11-09", "observations_in_window": 6}
    assert r["adjustment_basis"] == BASIS


def test_rebound_fact_is_separate_from_trend_judgement_and_no_trading_signal():
    r = run()
    assert r["trend_recovery"] == "NOT_ASSESSED"
    text = json.dumps(r)
    for word in ('"BUY"', '"SELL"', '"HOLD"', "order_"):
        assert word not in text
    assert "not a trend-recovery judgement" in r["disclaimer"]
    assert r["side_effects"].startswith("none")


def test_current_at_low_is_no_rebound():
    r = run(drop_and_rebound()[:4], as_of="2026-11-05")
    assert r["facts"]["current"]["date"] == "2026-11-05"
    assert r["facts"]["rebound_observed"] is False
    assert r["ratios"]["rebound_from_low"] == 0.0


def test_current_is_latest_on_or_before_as_of_and_is_reported():
    r = run(drop_and_rebound()[:-1], as_of="2026-11-08")  # weekend: latest observation is 11-06
    assert r["status"] == STATUS_OK
    assert r["facts"]["current"]["date"] == "2026-11-06"
    assert r["window"]["as_of"] == "2026-11-08"


def test_low_before_high_is_reported_not_called_a_drop():
    rows = [obs("2026-11-01", 700), obs("2026-11-03", 1000), obs("2026-11-05", 900)]
    r = run(rows, as_of="2026-11-05")
    assert r["facts"]["low_after_high"] is False


def test_window_start_excludes_older_observations():
    r = run(window_start="2026-11-04")
    assert r["facts"]["period_high"] == {"date": "2026-11-09", "close": 840.0}
    assert r["counts"]["before_window_ignored"] == 2


def test_future_observation_makes_result_unknown():
    rows = drop_and_rebound() + [obs("2026-11-10", 1200)]
    r = run(rows)
    assert r["status"] == STATUS_UNKNOWN
    assert r["counts"]["after_as_of"] == 1
    assert all(v is None for v in r["ratios"].values())
    assert all(v is None for v in r["facts"].values())
    assert any("future data" in reason for reason in r["unknown_reasons"])


def test_mixed_adjustment_basis_is_unknown():
    rows = drop_and_rebound()
    rows[3] = obs("2026-11-05", 700, basis="unadjusted")
    r = run(rows)
    assert r["status"] == STATUS_UNKNOWN
    assert any("mixed adjustment bases" in reason for reason in r["unknown_reasons"])


def test_expected_basis_mismatch_is_unknown():
    r = run(expected_adjustment_basis="unadjusted")
    assert r["status"] == STATUS_UNKNOWN
    assert any("differs from expected" in reason for reason in r["unknown_reasons"])


@pytest.mark.parametrize("bad", [
    obs("2026-11-03", 0), obs("2026-11-03", -5), obs("2026-11-03", float("nan")),
    obs("2026-11-03", float("inf")), obs("2026-11-03", True), obs("2026-11-03", "900"),
    obs("2026-11-03", None), obs("2026-11-03", 10**400), obs("2026-02-30", 900),
    obs("2026/11/03", 900), obs(20261103, 900), obs("2026-11-03", 900, basis=""),
    obs("2026-11-03", 900, basis=None), {"date": "2026-11-03"}, None, "row", [],
])
def test_malformed_observation_is_unknown(bad):
    r = run(drop_and_rebound() + [bad])
    assert r["status"] == STATUS_UNKNOWN
    assert any(a["code"] == "MALFORMED_OBSERVATION" for a in r["anomalies"])
    assert all(v is None for v in r["ratios"].values())


def test_identical_duplicate_counts_once():
    rows = drop_and_rebound() + [obs("2026-11-05", 700)]
    r = run(rows)
    assert r["status"] == STATUS_OK
    assert r["window"]["observations_in_window"] == 6


def test_conflicting_duplicate_is_unknown_regardless_of_order():
    for rows in (drop_and_rebound() + [obs("2026-11-05", 650)],
                 [obs("2026-11-05", 650)] + drop_and_rebound()):
        r = run(rows)
        assert r["status"] == STATUS_UNKNOWN
        assert any("conflicting closes" in reason for reason in r["unknown_reasons"])


def test_empty_window_and_non_list_input_are_unknown():
    assert run([])["status"] == STATUS_UNKNOWN
    r = run({"rows": []})
    assert r["status"] == STATUS_UNKNOWN
    assert "observations is not a list" in r["unknown_reasons"]


def test_non_finite_derived_ratio_is_unknown():
    rows = [obs("2026-11-01", 1.7e308), obs("2026-11-02", 1e-300)]
    r = run(rows, as_of="2026-11-02")
    assert r["status"] == STATUS_UNKNOWN
    assert "derived ratio is not finite" in r["unknown_reasons"]
    assert all(v is None for v in r["ratios"].values())


def test_ties_pick_earliest_date_deterministically():
    rows = [obs("2026-11-03", 900), obs("2026-11-01", 900), obs("2026-11-02", 800), obs("2026-11-04", 800)]
    r = run(rows, as_of="2026-11-04")
    assert r["facts"]["period_high"]["date"] == "2026-11-01"
    assert r["facts"]["period_low"]["date"] == "2026-11-02"


def test_deterministic_and_input_not_mutated():
    rows = drop_and_rebound()
    before = copy.deepcopy(rows)
    a, b = run(rows), run(list(reversed(rows)))
    assert rows == before
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


@pytest.mark.parametrize("as_of,start", [
    ("2026-11-09", "2026-11-10"), ("2026-13-01", "2026-11-01"), (None, "2026-11-01"),
    ("2026-11-09", None), (datetime(2026, 11, 9), "2026-11-01"), ("20261109", "2026-11-01"),
])
def test_invalid_window_arguments_raise(as_of, start):
    with pytest.raises(ValueError):
        build(drop_and_rebound(), as_of=as_of, window_start=start)


def test_date_objects_are_accepted_for_window_and_rows():
    rows = [{"date": date(2026, 11, 2), "close": 1000, "adjustment_basis": BASIS},
            {"date": date(2026, 11, 5), "close": 800, "adjustment_basis": BASIS}]
    r = build(rows, as_of=date(2026, 11, 5), window_start=date(2026, 11, 1))
    assert r["status"] == STATUS_OK
    assert r["ratios"]["below_high"] == pytest.approx(0.2)
