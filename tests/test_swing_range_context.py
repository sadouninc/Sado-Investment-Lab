"""#1062: today's intraday range vs median past range (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
import json

import pytest

from scripts.boj_market_data import MarketDataRecord
from scripts.swing_range_context import STATUS_OK, STATUS_UNKNOWN, build_swing_range_context as build

JST = timezone(timedelta(hours=9))
CLOSE = time(15, 30)
SESSIONS = [date(2026, 11, 20), date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 26),
            date(2026, 11, 27), date(2026, 11, 30)]  # 11-23 holiday, weekend skipped
AS_OF = datetime(2026, 11, 30, 18, 0, tzinfo=JST)


def bar(day, *, low=100.0, high=110.0, open_=None, close=None, code="8035", basis="split_adjusted", ts=None):
    return MarketDataRecord(
        instrument_code=code, instrument_kind="security", market_date=day, source="SYNTHETIC",
        source_timestamp=ts or f"{day.isoformat()}T15:45:00+09:00",
        open=open_ if open_ is not None else low + 1, high=high, low=low,
        close=close if close is not None else high - 1, volume=1e6, adjustment_basis=basis)


def history():
    # past ranges 10, 12, 8, 14 (median 11); current range 22
    return [bar(date(2026, 11, 24), high=110.0), bar(date(2026, 11, 25), high=112.0),
            bar(date(2026, 11, 26), high=108.0), bar(date(2026, 11, 27), high=114.0),
            bar(date(2026, 11, 30), high=122.0)]


def run(records=None, **kw):
    kw.setdefault("security_code", "8035")
    kw.setdefault("sessions", SESSIONS)
    kw.setdefault("as_of", AS_OF)
    kw.setdefault("session_close_jst", CLOSE)
    kw.setdefault("window_sessions", 4)
    kw.setdefault("min_observations", 3)
    return build(history() if records is None else records, **kw)


def test_current_range_vs_median_of_explicit_window():
    r = run(expected_adjustment_basis="split_adjusted")
    assert r["status"] == STATUS_OK, r["unknown_reasons"]
    assert r["current_session"] == "2026-11-30"
    assert r["window"] == ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
    assert r["current_range"] == 22.0
    assert r["past_median_range"] == 11.0
    assert r["range_vs_median"] == pytest.approx(2.0)
    assert r["observations"] == 4 and r["missing_sessions"] == []


def test_window_follows_calendar_not_weekdays():
    r = run(window_sessions=5, min_observations=4, records=history() + [bar(date(2026, 11, 20), high=106.0)])
    assert r["window"][0] == "2026-11-20"  # 11-23 holiday is not part of the calendar
    assert r["observations"] == 5


def test_missing_past_session_is_listed_and_counted_not_bridged():
    records = [b for b in history() if b.market_date != date(2026, 11, 25)]
    r = run(records)
    assert r["status"] == STATUS_OK
    assert r["missing_sessions"] == ["2026-11-25"]
    assert r["observations"] == 3
    assert r["past_median_range"] == 10.0  # median of 10, 8, 14


def test_insufficient_observations_is_unknown_and_explicit():
    records = [b for b in history() if b.market_date not in (date(2026, 11, 25), date(2026, 11, 26))]
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN and r["range_vs_median"] is None
    assert any("insufficient confirmed past observations: 2 < 3" in x for x in r["unknown_reasons"])
    assert r["observations"] == 2


def test_calendar_shorter_than_window_is_unknown():
    r = run(window_sessions=6, min_observations=3)
    assert any("calendar has only 5 past session" in x for x in r["unknown_reasons"])


def test_unconfirmed_current_bar_is_not_mixed_in():
    records = history()
    records[-1] = replace(records[-1], source_timestamp="2026-11-30T11:00:00+09:00")
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN
    assert any("before the session close" in x for x in r["unknown_reasons"])


def test_bar_observed_next_day_is_confirmed():
    records = history()
    records[0] = replace(records[0], source_timestamp="2026-11-25T08:00:00+09:00")
    assert run(records)["status"] == STATUS_OK


def test_unconfirmed_past_bar_is_unknown_not_silently_dropped():
    records = history()
    records[1] = replace(records[1], source_timestamp="2026-11-25T10:00:00+09:00")
    r = run(records)
    assert any("past 2026-11-25: source_timestamp is before the session close" in x for x in r["unknown_reasons"])


def test_bar_observed_after_as_of_is_unknown():
    records = history()
    records[-1] = replace(records[-1], source_timestamp="2026-11-30T19:00:00+09:00")
    assert any("after as_of" in x for x in run(records)["unknown_reasons"])


@pytest.mark.parametrize("ts", ["2026-11-30T15:45:00", "bad", "2026-02-30T15:45:00+09:00"])
def test_invalid_source_timestamp_is_unknown(ts):
    records = history()
    records[-1] = replace(records[-1], source_timestamp=ts)
    assert any("not a valid timezone-aware" in x for x in run(records)["unknown_reasons"])


def test_missing_current_bar_is_unknown():
    r = run(history()[:-1])
    assert "no record for the current session 2026-11-30" in r["unknown_reasons"]


@pytest.mark.parametrize("change", [
    dict(high=0.0), dict(low=-1.0), dict(high=float("nan")), dict(low=float("inf")), dict(high=True),
    dict(low="100"), dict(open=None), dict(close=10**400),
])
def test_invalid_ohlc_values_are_unknown(change):
    records = history()
    records[-1] = replace(records[-1], **change)
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN and r["current_range"] is None


@pytest.mark.parametrize("change", [
    dict(high=101.0, close=105.0),   # high below close
    dict(low=103.0, open=102.0),     # low above open
    dict(high=99.0, low=100.0),      # high below low
])
def test_inconsistent_ohlc_is_unknown(change):
    records = history()
    records[-1] = replace(records[-1], **change)
    assert any("inconsistent" in x for x in run(records)["unknown_reasons"])


def test_adjustment_basis_mismatch_is_unknown():
    records = history()
    records[2] = replace(records[2], adjustment_basis="unadjusted")
    assert any("adjustment bases differ" in x for x in run(records)["unknown_reasons"])


def test_unexpected_or_empty_basis_is_unknown():
    assert any("differs from expected" in x for x in run(expected_adjustment_basis="unadjusted")["unknown_reasons"])
    records = [replace(b, adjustment_basis="") for b in history()]
    assert any("basis is missing" in x for x in run(records)["unknown_reasons"])


@pytest.mark.parametrize("day", [date(2026, 11, 25), date(2026, 11, 30)])
def test_corporate_action_in_window_or_today_is_unknown(day):
    assert any("corporate action" in x for x in run(corporate_action_dates=[day])["unknown_reasons"])


def test_corporate_action_outside_window_is_ignored():
    assert run(corporate_action_dates=[date(2026, 11, 20)])["status"] == STATUS_OK


def test_future_record_of_this_security_is_unknown_but_other_securities_ignored():
    assert any("future data" in x for x in run(history() + [bar(date(2026, 12, 1))])["unknown_reasons"])
    assert run(history() + [bar(date(2026, 12, 1), code="6857")])["status"] == STATUS_OK


def test_identical_duplicate_counts_once_and_conflict_is_unknown():
    assert run(history() + [bar(date(2026, 11, 26), high=108.0)])["status"] == STATUS_OK
    r = run(history() + [bar(date(2026, 11, 26), high=109.0)])
    assert "conflicting records for session 2026-11-26" in r["unknown_reasons"]


def test_zero_past_median_is_unknown():
    flat = [bar(d, low=100.0, high=100.0, open_=100.0, close=100.0) for d in SESSIONS[1:5]] + [history()[-1]]
    assert "past median range is zero" in run(flat)["unknown_reasons"]


def test_unhashable_values_and_non_record_input_do_not_raise():
    records = history()
    records[-1] = replace(records[-1], high=[1.0])
    assert run(records)["status"] == STATUS_UNKNOWN
    assert run([{"high": 1}])["status"] == STATUS_UNKNOWN
    assert run("x")["status"] == STATUS_UNKNOWN
    assert build(None, security_code="8035", sessions=SESSIONS, as_of=AS_OF, session_close_jst=CLOSE,
                 window_sessions=4, min_observations=3)["status"] == STATUS_UNKNOWN


@pytest.mark.parametrize("kw", [
    dict(as_of=datetime(2026, 11, 30, 18, 0)), dict(as_of="9999-12-31T23:59:59Z"), dict(as_of=None),
    dict(sessions=None), dict(sessions=[]), dict(sessions=["2026-11-30"]), dict(sessions=[date(2026, 11, 30)] * 2),
    dict(session_close_jst="15:30"), dict(session_close_jst=time(15, 30, tzinfo=JST)),
    dict(window_sessions=0), dict(window_sessions=True), dict(min_observations=0), dict(min_observations=5),
    dict(security_code=""), dict(corporate_action_dates=None), dict(corporate_action_dates=["2026-11-25"]),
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
