"""#1061: swing gap from previous session close to today's open (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from scripts.boj_market_data import MarketDataRecord
from scripts.swing_gap_context import STATUS_OK, STATUS_UNKNOWN, build_swing_gap_context as build

JST = timezone(timedelta(hours=9))
SESSIONS = [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30)]  # Fri -> Mon
AS_OF = datetime(2026, 11, 30, 16, 0, tzinfo=JST)


def rec(day, *, code="8035", open_=None, close=None, basis="split_adjusted", ts=None,
        prev_close=None, prev_date=None):
    return MarketDataRecord(
        instrument_code=code, instrument_kind="security", market_date=day, source="SYNTHETIC",
        source_timestamp=ts or f"{day.isoformat()}T15:45:00+09:00",
        open=open_ if open_ is not None else 1000.0, high=1100.0, low=900.0,
        close=close if close is not None else 1000.0, volume=1e6, adjustment_basis=basis,
        previous_close=prev_close, previous_market_date=prev_date)


def pair(**cur):
    return [rec(date(2026, 11, 27), close=1000.0), rec(date(2026, 11, 30), open_=1050.0, **cur)]


def run(records=None, **kw):
    kw.setdefault("security_code", "8035")
    kw.setdefault("sessions", SESSIONS)
    kw.setdefault("as_of", AS_OF)
    return build(pair() if records is None else records, **kw)


def test_gap_across_weekend_uses_calendar_previous_session():
    r = run(expected_adjustment_basis="split_adjusted")
    assert r["status"] == STATUS_OK, r["unknown_reasons"]
    assert r["previous_session"] == "2026-11-27" and r["current_session"] == "2026-11-30"
    assert r["previous_close"] == 1000.0 and r["current_open"] == 1050.0
    assert r["gap"] == pytest.approx(0.05)
    assert r["adjustment_basis"] == "split_adjusted"


def test_negative_gap():
    r = run([rec(date(2026, 11, 27), close=1000.0), rec(date(2026, 11, 30), open_=960.0)])
    assert r["gap"] == pytest.approx(-0.04)


def test_provider_previous_fields_that_agree_are_accepted():
    r = run(pair(prev_close=1000.0, prev_date=date(2026, 11, 27)))
    assert r["status"] == STATUS_OK


@pytest.mark.parametrize("cur,needle", [
    (dict(prev_date=date(2026, 11, 26)), "previous_market_date disagrees"),
    (dict(prev_close=990.0), "previous_close disagrees"),
])
def test_provider_previous_fields_that_disagree_are_unknown(cur, needle):
    r = run(pair(**cur))
    assert r["status"] == STATUS_UNKNOWN and r["gap"] is None
    assert any(needle in x for x in r["unknown_reasons"])


def test_missing_previous_session_is_unknown_not_bridged_to_earlier_day():
    r = run([rec(date(2026, 11, 26), close=1000.0), rec(date(2026, 11, 30), open_=1050.0)])
    assert r["status"] == STATUS_UNKNOWN
    assert "no record for session 2026-11-27" in r["unknown_reasons"]


def test_missing_current_session_is_unknown():
    r = run([rec(date(2026, 11, 27))])
    assert "no record for session 2026-11-30" in r["unknown_reasons"]


@pytest.mark.parametrize("field,value", [
    ("open", 0.0), ("open", -1.0), ("open", float("nan")), ("open", float("inf")), ("open", True),
    ("open", "1050"), ("open", None), ("open", 10**400),
])
def test_invalid_current_open_is_unknown(field, value):
    records = pair()
    records[1] = replace(records[1], **{field: value})
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN and r["gap"] is None


@pytest.mark.parametrize("value", [0.0, -5.0, float("nan"), None, False, [1000.0]])
def test_invalid_previous_close_is_unknown(value):
    records = pair()
    records[0] = replace(records[0], close=value)
    assert run(records)["status"] == STATUS_UNKNOWN


def test_adjustment_basis_mismatch_between_sessions_is_unknown():
    records = [rec(date(2026, 11, 27), basis="unadjusted"), rec(date(2026, 11, 30), open_=1050.0)]
    r = run(records)
    assert any("adjustment basis differs" in x for x in r["unknown_reasons"])


def test_unexpected_adjustment_basis_is_unknown():
    r = run(expected_adjustment_basis="unadjusted")
    assert any("differs from expected" in x for x in r["unknown_reasons"])


@pytest.mark.parametrize("day", [date(2026, 11, 27), date(2026, 11, 30)])
def test_corporate_action_on_either_session_is_unknown(day):
    r = run(corporate_action_dates=[day])
    assert any("corporate action" in x for x in r["unknown_reasons"])


def test_future_dated_record_is_unknown():
    records = pair() + [rec(date(2026, 12, 1))]
    r = run(records)
    assert any("future data" in x for x in r["unknown_reasons"])


def test_future_records_of_other_securities_are_ignored():
    r = run(pair() + [rec(date(2026, 12, 1), code="6857")])
    assert r["status"] == STATUS_OK


def test_source_timestamp_after_as_of_is_not_confirmed():
    r = run(pair(ts="2026-11-30T17:00:00+09:00"))
    assert any("after as_of" in x for x in r["unknown_reasons"])


@pytest.mark.parametrize("ts", ["2026-11-30T15:45:00", "not-a-time", "2026-02-30T15:45:00+09:00"])
def test_invalid_or_naive_source_timestamp_is_unknown(ts):
    r = run(pair(ts=ts))
    assert any("source_timestamp is not a valid" in x for x in r["unknown_reasons"])


def test_as_of_before_current_session_uses_earlier_pair():
    as_of = datetime(2026, 11, 27, 16, 0, tzinfo=JST)
    records = [rec(date(2026, 11, 26), close=1000.0), rec(date(2026, 11, 27), open_=1010.0)]
    r = run(records, as_of=as_of)
    assert r["current_session"] == "2026-11-27" and r["gap"] == pytest.approx(0.01)


def test_identical_duplicate_counts_once_and_conflict_is_unknown():
    assert run(pair() + [rec(date(2026, 11, 30), open_=1050.0)])["status"] == STATUS_OK
    r = run(pair() + [rec(date(2026, 11, 30), open_=1060.0)])
    assert "conflicting records for session 2026-11-30" in r["unknown_reasons"]


def test_unhashable_field_values_do_not_raise():
    records = pair()
    records[1] = replace(records[1], open=[1050.0])
    assert run(records)["status"] == STATUS_UNKNOWN


def test_non_record_input_is_unknown():
    assert run([{"open": 1}])["status"] == STATUS_UNKNOWN
    assert run("x")["status"] == STATUS_UNKNOWN


def test_calendar_with_no_previous_session_is_unknown():
    r = run(sessions=[date(2026, 11, 30)])
    assert "calendar has no previous session" in r["unknown_reasons"][0]


@pytest.mark.parametrize("kw", [
    dict(as_of=datetime(2026, 11, 30, 16, 0)), dict(as_of="2026-11-30"), dict(as_of=None),
    dict(sessions=[]), dict(sessions=["2026-11-27"]), dict(sessions=[date(2026, 11, 27)] * 2),
    dict(sessions="2026-11-27"), dict(security_code=""), dict(security_code=None),
    dict(corporate_action_dates=["2026-11-27"]),
    dict(sessions=None), dict(sessions=5), dict(corporate_action_dates=None), dict(corporate_action_dates=3),
    dict(as_of="9999-12-31T23:59:59Z"),
])
def test_invalid_arguments_raise(kw):
    with pytest.raises(ValueError):
        run(**kw)


def test_no_signal_output_and_json_serialisable():
    r = run()
    text = json.dumps(r)
    for word in ('"BUY"', '"SELL"', '"HOLD"', "threshold_"):
        assert word not in text
    assert "not a threshold" in r["disclaimer"]


@pytest.mark.parametrize("basis", [None, "", "  ", 1])
def test_missing_or_non_string_basis_on_both_sessions_is_unknown(basis):
    records = [replace(r, adjustment_basis=basis) for r in pair()]
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN
    assert any("adjustment basis is missing" in x for x in r["unknown_reasons"])



# --- Rei #1106 (daf9c08): observed-before-session and argument contract -------

@pytest.mark.parametrize("ts", ["2026-11-29T10:00:00+09:00", "2026-11-29T23:59:59+09:00",
                                "2026-11-29T14:59:59+00:00"])
def test_current_value_observed_before_its_session_is_rejected(ts):
    r = run([rec(date(2026, 11, 27)), rec(date(2026, 11, 30), open_=1050.0, ts=ts)])
    assert r["status"] == STATUS_UNKNOWN
    assert any("before its session" in x for x in r["unknown_reasons"])


def test_previous_value_observed_before_its_session_is_rejected():
    r = run([rec(date(2026, 11, 27), ts="2026-11-26T15:45:00+09:00"), rec(date(2026, 11, 30), open_=1050.0)])
    assert any("previous source_timestamp is before its session" in x for x in r["unknown_reasons"])


def test_utc_timestamp_on_session_day_in_jst_is_accepted():
    # 2026-11-30T00:30Z is 09:30 JST on the session day
    r = run(pair(ts="2026-11-30T00:30:00Z"))
    assert r["status"] == STATUS_OK
