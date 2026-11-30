"""#1063: today's confirmed volume vs median past volume (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
import json

import pytest

from scripts.boj_market_data import MarketDataRecord
from scripts.swing_volume_context import STATUS_OK, STATUS_UNKNOWN, build_swing_volume_context as build

JST = timezone(timedelta(hours=9))
CLOSE = time(15, 30)
SESSIONS = [date(2026, 11, 20), date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 26),
            date(2026, 11, 27), date(2026, 11, 30)]
AS_OF = datetime(2026, 11, 30, 18, 0, tzinfo=JST)


def rec(day, volume, *, code="8035", basis="split_adjusted", ts=None):
    return MarketDataRecord(
        instrument_code=code, instrument_kind="security", market_date=day, source="SYNTHETIC",
        source_timestamp=ts or f"{day.isoformat()}T15:45:00+09:00",
        open=100.0, high=110.0, low=95.0, close=105.0, volume=volume, adjustment_basis=basis)


def history():
    # past volumes 1.0M, 1.2M, 0.8M, 1.4M (median 1.1M); current 3.3M
    return [rec(date(2026, 11, 24), 1_000_000), rec(date(2026, 11, 25), 1_200_000),
            rec(date(2026, 11, 26), 800_000), rec(date(2026, 11, 27), 1_400_000),
            rec(date(2026, 11, 30), 3_300_000)]


def run(records="__default__", **kw):
    kw.setdefault("security_code", "8035")
    kw.setdefault("sessions", SESSIONS)
    kw.setdefault("as_of", AS_OF)
    kw.setdefault("session_close_jst", CLOSE)
    kw.setdefault("window_sessions", 4)
    kw.setdefault("min_observations", 3)
    return build(history() if records == "__default__" else records, **kw)


def test_current_volume_vs_median_of_explicit_window():
    r = run(expected_adjustment_basis="split_adjusted")
    assert r["status"] == STATUS_OK, r["unknown_reasons"]
    assert r["window"] == ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
    assert r["current_volume"] == 3_300_000
    assert r["past_median_volume"] == 1_100_000
    assert r["volume_vs_median"] == pytest.approx(3.0)
    assert r["observations"] == 4 and r["missing_sessions"] == []


def test_window_follows_calendar_including_holidays():
    r = run(history() + [rec(date(2026, 11, 20), 900_000)], window_sessions=5, min_observations=4)
    assert r["window"][0] == "2026-11-20" and r["observations"] == 5


def test_missing_past_session_is_listed_not_bridged():
    records = [x for x in history() if x.market_date != date(2026, 11, 25)]
    r = run(records)
    assert r["status"] == STATUS_OK
    assert r["missing_sessions"] == ["2026-11-25"]
    assert r["past_median_volume"] == 1_000_000  # median of 1.0M, 0.8M, 1.4M


def test_insufficient_observations_is_unknown_with_count():
    records = [x for x in history() if x.market_date not in (date(2026, 11, 25), date(2026, 11, 26))]
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN and r["volume_vs_median"] is None
    assert "insufficient confirmed past observations: 2 < 3" in r["unknown_reasons"]


def test_calendar_shorter_than_window_is_unknown():
    assert any("calendar has only 5 past session" in x for x in run(window_sessions=6)["unknown_reasons"])


@pytest.mark.parametrize("ts", ["2026-11-30T11:00:00+09:00", "2026-11-30T15:29:59+09:00"])
def test_intraday_current_volume_is_not_mixed_with_full_day(ts):
    records = history()
    records[-1] = replace(records[-1], source_timestamp=ts)
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN
    assert any("intraday value, not full-day" in x for x in r["unknown_reasons"])


def test_intraday_past_volume_is_unknown_not_silently_dropped():
    records = history()
    records[1] = replace(records[1], source_timestamp="2026-11-25T10:00:00+09:00")
    assert any("past 2026-11-25: source_timestamp is before the session close" in x
               for x in run(records)["unknown_reasons"])


def test_volume_observed_at_close_or_next_day_is_confirmed():
    records = history()
    records[-1] = replace(records[-1], source_timestamp="2026-11-30T15:30:00+09:00")
    records[0] = replace(records[0], source_timestamp="2026-11-25T08:00:00+09:00")
    assert run(records)["status"] == STATUS_OK


def test_volume_observed_after_as_of_is_unknown():
    records = history()
    records[-1] = replace(records[-1], source_timestamp="2026-11-30T19:00:00+09:00")
    assert any("after as_of" in x for x in run(records)["unknown_reasons"])


@pytest.mark.parametrize("ts", ["2026-11-30T15:45:00", "bad", "2026-02-30T15:45:00+09:00"])
def test_invalid_source_timestamp_is_unknown(ts):
    records = history()
    records[-1] = replace(records[-1], source_timestamp=ts)
    assert any("not a valid timezone-aware" in x for x in run(records)["unknown_reasons"])


def test_missing_current_record_is_unknown():
    assert "no record for the current session 2026-11-30" in run(history()[:-1])["unknown_reasons"]


@pytest.mark.parametrize("volume,needle", [
    (None, "missing"), (True, "bool"), ("1000", "not a number"), (float("nan"), "not finite"),
    (float("inf"), "not finite"), (-1.0, "negative"), (0, "zero"), (10**400, "too large"),
])
def test_invalid_volume_is_unknown(volume, needle):
    records = history()
    records[-1] = replace(records[-1], volume=volume)
    r = run(records)
    assert r["status"] == STATUS_UNKNOWN and r["current_volume"] is None
    assert any(needle in x for x in r["unknown_reasons"])


def test_adjustment_basis_mismatch_is_unknown():
    records = history()
    records[2] = replace(records[2], adjustment_basis="unadjusted")
    assert any("adjustment bases differ" in x for x in run(records)["unknown_reasons"])


@pytest.mark.parametrize("basis", [None, "", "  ", 1])
def test_missing_or_non_string_basis_is_unknown(basis):
    records = [replace(x, adjustment_basis=basis) for x in history()]
    assert any("basis is missing" in x for x in run(records)["unknown_reasons"])


def test_unexpected_basis_is_unknown():
    assert any("differs from expected" in x for x in run(expected_adjustment_basis="unadjusted")["unknown_reasons"])


@pytest.mark.parametrize("day", [date(2026, 11, 26), date(2026, 11, 30)])
def test_corporate_action_in_window_or_today_is_unknown(day):
    assert any("corporate action" in x for x in run(corporate_action_dates=[day])["unknown_reasons"])


def test_corporate_action_outside_window_is_ignored():
    assert run(corporate_action_dates=[date(2026, 11, 20)])["status"] == STATUS_OK


def test_future_record_of_this_security_is_unknown_but_others_ignored():
    assert any("future data" in x for x in run(history() + [rec(date(2026, 12, 1), 1)])["unknown_reasons"])
    assert run(history() + [rec(date(2026, 12, 1), 1, code="6857")])["status"] == STATUS_OK


def test_identical_duplicate_counts_once_and_conflict_is_unknown():
    assert run(history() + [rec(date(2026, 11, 26), 800_000)])["status"] == STATUS_OK
    r = run(history() + [rec(date(2026, 11, 26), 810_000)])
    assert "conflicting records for session 2026-11-26" in r["unknown_reasons"]


def test_extreme_values_stay_finite_or_unknown():
    records = history()
    records[-1] = replace(records[-1], volume=1.7e308)
    records[0] = replace(records[0], volume=1e-300)
    r = run(records)
    assert r["status"] in (STATUS_OK, STATUS_UNKNOWN)
    if r["status"] == STATUS_OK:
        assert r["volume_vs_median"] < float("inf")


def test_non_record_input_and_unhashable_values_do_not_raise():
    assert run(None)["status"] == STATUS_UNKNOWN
    assert run("x")["status"] == STATUS_UNKNOWN
    assert run([{"volume": 1}])["status"] == STATUS_UNKNOWN
    records = history()
    records[-1] = replace(records[-1], volume=[1])
    assert run(records)["status"] == STATUS_UNKNOWN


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
