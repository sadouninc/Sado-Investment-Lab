"""#1095: boundary regressions for the merged swing recovery contract (#1041 / #1072).

担当: ♦️ソラ

Only cases not already covered by ``tests/test_swing_recovery_context.py``:
observation start/end boundaries, missing data around the window, and the
separation of an observed short-term rebound from any trend judgement.
Synthetic fixtures only; the public contract is used as merged.
"""
from __future__ import annotations

import pytest

from scripts.swing_recovery_context import STATUS_OK, STATUS_UNKNOWN
from scripts.swing_recovery_context import build_swing_recovery_context as build

BASIS = "split_adjusted"


def obs(day, close, basis=BASIS):
    return {"date": day, "close": close, "adjustment_basis": basis}


# --- observation start / end boundaries ---------------------------------------

def test_observation_on_window_start_is_included_and_day_before_is_not():
    rows = [obs("2026-10-30", 2000), obs("2026-11-02", 1000), obs("2026-11-04", 900)]
    r = build(rows, as_of="2026-11-04", window_start="2026-11-02")
    assert r["status"] == STATUS_OK
    assert r["facts"]["period_high"] == {"date": "2026-11-02", "close": 1000.0}
    assert r["counts"]["before_window_ignored"] == 1
    assert r["window"]["observations_in_window"] == 2


def test_observation_on_as_of_is_current_and_day_after_is_future():
    rows = [obs("2026-11-02", 1000), obs("2026-11-04", 900)]
    on_end = build(rows, as_of="2026-11-04", window_start="2026-11-02")
    assert on_end["status"] == STATUS_OK and on_end["facts"]["current"]["date"] == "2026-11-04"
    after_end = build(rows, as_of="2026-11-03", window_start="2026-11-02")
    assert after_end["status"] == STATUS_UNKNOWN
    assert after_end["counts"]["after_as_of"] == 1


def test_single_day_window_has_zero_ratios_and_no_rebound():
    r = build([obs("2026-11-04", 900)], as_of="2026-11-04", window_start="2026-11-04")
    assert r["status"] == STATUS_OK
    assert r["facts"]["period_high"] == r["facts"]["period_low"] == r["facts"]["current"]
    assert r["facts"]["low_after_high"] is False and r["facts"]["rebound_observed"] is False
    assert r["ratios"] == {"rebound_from_low": 0.0, "below_high": 0.0, "upside_to_high": 0.0}


# --- missing data -------------------------------------------------------------

def test_only_observations_before_window_is_unknown_not_carried_forward():
    rows = [obs("2026-10-28", 1000), obs("2026-10-30", 950)]
    r = build(rows, as_of="2026-11-06", window_start="2026-11-02")
    assert r["status"] == STATUS_UNKNOWN
    assert "no observation in the window" in r["unknown_reasons"]
    assert r["counts"]["before_window_ignored"] == 2
    assert r["facts"]["current"] is None


def test_stale_current_is_reported_with_its_own_date_not_as_of():
    rows = [obs("2026-11-02", 1000), obs("2026-11-03", 800)]
    r = build(rows, as_of="2026-11-20", window_start="2026-11-01")
    assert r["status"] == STATUS_OK
    assert r["facts"]["current"]["date"] == "2026-11-03"
    assert r["window"]["as_of"] == "2026-11-20"


def test_gaps_inside_window_are_not_filled():
    rows = [obs("2026-11-02", 1000), obs("2026-11-09", 900)]  # 11-03..11-06 missing
    r = build(rows, as_of="2026-11-09", window_start="2026-11-02")
    assert r["window"]["observations_in_window"] == 2
    assert r["facts"]["period_low"] == {"date": "2026-11-09", "close": 900.0}
    assert r["facts"]["rebound_observed"] is False


def test_conflict_before_window_is_ignored_but_malformed_row_anywhere_fails_closed():
    base = [obs("2026-11-02", 1000), obs("2026-11-04", 900)]
    conflict_outside = base + [obs("2026-10-30", 500), obs("2026-10-30", 600)]
    assert build(conflict_outside, as_of="2026-11-04", window_start="2026-11-02")["status"] == STATUS_OK
    malformed_outside = base + [obs("2026-10-30", -1)]
    r = build(malformed_outside, as_of="2026-11-04", window_start="2026-11-02")
    assert r["status"] == STATUS_UNKNOWN
    assert any(a["code"] == "MALFORMED_OBSERVATION" for a in r["anomalies"])


# --- short-term rebound vs trend ----------------------------------------------

def test_retest_of_low_on_later_day_is_not_a_rebound():
    rows = [obs("2026-11-02", 1000), obs("2026-11-03", 700), obs("2026-11-04", 760), obs("2026-11-05", 700)]
    r = build(rows, as_of="2026-11-05", window_start="2026-11-02")
    assert r["facts"]["period_low"]["date"] == "2026-11-03"  # earliest of the tied lows
    assert r["facts"]["current"]["date"] == "2026-11-05"
    assert r["facts"]["rebound_observed"] is False
    assert r["ratios"]["rebound_from_low"] == 0.0


def test_bounce_after_new_low_in_downtrend_is_a_rebound_fact_not_a_trend_recovery():
    # lower highs and lower lows; a last bounce off the newest low
    rows = [obs("2026-11-02", 1000), obs("2026-11-03", 850), obs("2026-11-04", 920),
            obs("2026-11-05", 780), obs("2026-11-06", 830)]
    r = build(rows, as_of="2026-11-06", window_start="2026-11-02")
    assert r["facts"]["rebound_observed"] is True and r["facts"]["low_after_high"] is True
    assert r["ratios"]["rebound_from_low"] == pytest.approx(830 / 780 - 1)
    assert r["ratios"]["below_high"] == pytest.approx(0.17)
    assert r["trend_recovery"] == "NOT_ASSESSED"


def test_rebound_to_new_high_still_does_not_assess_trend():
    rows = [obs("2026-11-02", 1000), obs("2026-11-04", 700), obs("2026-11-06", 1050)]
    r = build(rows, as_of="2026-11-06", window_start="2026-11-02")
    assert r["facts"]["period_high"] == {"date": "2026-11-06", "close": 1050.0}
    assert r["facts"]["low_after_high"] is False  # the low precedes the (new) period high
    assert r["facts"]["rebound_observed"] is True
    assert r["ratios"]["below_high"] == 0.0 and r["ratios"]["upside_to_high"] == 0.0
    assert r["trend_recovery"] == "NOT_ASSESSED"


def test_window_choice_changes_facts_but_never_the_trend_field():
    rows = [obs("2026-11-02", 1000), obs("2026-11-04", 700), obs("2026-11-06", 800), obs("2026-11-09", 760)]
    wide = build(rows, as_of="2026-11-09", window_start="2026-11-02")
    short = build(rows, as_of="2026-11-09", window_start="2026-11-06")
    assert wide["facts"]["rebound_observed"] is True  # 760 above the 700 low
    assert short["facts"]["period_low"]["date"] == "2026-11-09"
    assert short["facts"]["rebound_observed"] is False  # within the short window it is the low
    assert wide["trend_recovery"] == short["trend_recovery"] == "NOT_ASSESSED"
