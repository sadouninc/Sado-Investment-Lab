from __future__ import annotations

import json

import pytest

from scripts.event_proximity_context import (
    AS_OF_INVALID,
    AS_OF_OUTSIDE_COVERAGE,
    CALENDAR_INVALID,
    CONFIRMATION_UNKNOWN,
    CONFIRMED,
    DATE_CONFLICT,
    DATE_INVALID,
    DATE_MISSING,
    EVENT_INVALID,
    EVENTS_INVALID,
    OUTSIDE_CALENDAR_COVERAGE,
    SCHEDULED,
    STATUS_OK,
    STATUS_UNKNOWN,
    TIMEZONE_UNKNOWN,
    TIMING_FUTURE,
    TIMING_PAST,
    TIMING_TODAY,
    compute_event_proximity,
)

AS_OF = "2026-11-27"  # Friday
# Synthetic calendar: 2026-11-23 (Mon) treated as closed to prove no weekday inference.
SESSIONS = [
    "2026-11-20",
    "2026-11-24",
    "2026-11-25",
    "2026-11-26",
    "2026-11-27",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
]
CALENDAR = {"coverage_start": "2026-11-20", "coverage_end": "2026-12-02", "sessions": SESSIONS}


def _run(events, *, as_of=AS_OF, calendar=CALENDAR):
    return compute_event_proximity(as_of=as_of, calendar=calendar, events=events)


def _one(event, **kwargs):
    return _run([event], **kwargs)["events"][0]


def test_future_event_counts_supplied_sessions_only():
    item = _one({"title": "決算発表", "date": "2026-12-01", "confirmation": "confirmed", "category": "earnings"})
    assert item["status"] == STATUS_OK
    assert item["timing"] == TIMING_FUTURE
    assert item["sessions_until"] == 2  # 11/30, 12/01 — weekend not counted
    assert item["calendar_days"] == 4
    assert item["confirmation"] == CONFIRMED
    assert item["category"] == "earnings"
    assert item["event_on_non_session_day"] is False


def test_past_event_counts_sessions_since_and_uses_supplied_holiday():
    item = _one({"title": "政策会合", "date": "2026-11-20", "confirmation": "SCHEDULED"})
    assert item["timing"] == TIMING_PAST
    # 11/23 is absent from the supplied calendar, so it is not counted even though it is a weekday
    assert item["sessions_since"] == 4
    assert item["sessions_until"] is None
    assert item["confirmation"] == SCHEDULED


def test_today_event():
    item = _one({"name": "指標発表", "scheduled_at": "2026-11-27T08:50:00+09:00"})
    assert item["timing"] == TIMING_TODAY
    assert item["sessions_until"] == 0 and item["sessions_since"] == 0
    assert item["timezone_converted"] is False


def test_event_on_non_session_day_is_flagged_not_moved():
    item = _one({"title": "週末イベント", "date": "2026-11-29"})
    assert item["status"] == STATUS_OK
    assert item["event_on_non_session_day"] is True
    assert item["sessions_until"] == 0  # no session between Friday and Sunday


@pytest.mark.parametrize("value", [None, "tentative", 1, ""])
def test_missing_or_unknown_confirmation_is_unknown(value):
    event = {"title": "x", "date": "2026-11-30"}
    if value is not None:
        event["confirmation"] = value
    item = _one(event)
    assert item["status"] == STATUS_OK
    assert item["confirmation"] == CONFIRMATION_UNKNOWN


def test_utc_timestamp_is_converted_to_jst_date():
    # 2026-11-29T16:00Z == 2026-11-30T01:00 JST
    item = _one({"title": "海外指標", "timestamp": "2026-11-29T16:00:00Z"})
    assert item["event_date"] == "2026-11-30"
    assert item["timezone_converted"] is True
    assert item["sessions_until"] == 1


def test_naive_datetime_is_timezone_unknown():
    item = _one({"title": "時刻だけ", "scheduled_at": "2026-11-30T09:00:00"})
    assert item["status"] == STATUS_UNKNOWN
    assert item["unknown_reason"] == TIMEZONE_UNKNOWN
    assert item["sessions_until"] is None


@pytest.mark.parametrize("value", ["2026-11-31", "2026/11/30", "2026-11-30garbage", 20261130, "2026-11-30T25:00:00Z"])
def test_invalid_dates_are_unknown(value):
    item = _one({"title": "x", "date": value})
    assert item["unknown_reason"] == DATE_INVALID


def test_missing_date_is_unknown():
    assert _one({"title": "x"})["unknown_reason"] == DATE_MISSING


def test_disagreeing_date_fields_are_conflict():
    item = _one({"title": "x", "date": "2026-11-30", "scheduled_at": "2026-12-01T09:00:00+09:00"})
    assert item["unknown_reason"] == DATE_CONFLICT


def test_agreeing_date_fields_are_ok():
    item = _one({"title": "x", "date": "2026-11-30", "timestamp": "2026-11-29T16:00:00Z"})
    assert item["status"] == STATUS_OK and item["event_date"] == "2026-11-30"


def test_rescheduled_from_is_surfaced():
    item = _one({"title": "延期決算", "date": "2026-12-02", "rescheduled_from": "2026-11-30"})
    assert item["rescheduled_from"] == "2026-11-30"
    assert item["sessions_until"] == 3
    bad = _one({"title": "延期決算", "date": "2026-12-02", "rescheduled_from": "soon"})
    assert bad["rescheduled_from"] == "INVALID"


@pytest.mark.parametrize("event", [None, "text", {"date": "2026-11-30"}, {"title": "  ", "date": "2026-11-30"}])
def test_invalid_event_shapes_are_unknown(event):
    assert _one(event)["unknown_reason"] == EVENT_INVALID


@pytest.mark.parametrize("event_date", ["2026-12-03", "2026-11-19"])
def test_event_outside_calendar_coverage_is_unknown(event_date):
    item = _one({"title": "x", "date": event_date})
    assert item["status"] == STATUS_UNKNOWN
    assert item["unknown_reason"] == OUTSIDE_CALENDAR_COVERAGE
    assert item["event_date"] == event_date


@pytest.mark.parametrize(
    "calendar",
    [
        None,
        {},
        {"coverage_start": "2026-11-20", "coverage_end": "2026-12-02"},
        {"coverage_start": "2026-12-02", "coverage_end": "2026-11-20", "sessions": []},
        {**CALENDAR, "sessions": SESSIONS + ["2026-12-05"]},
        {**CALENDAR, "sessions": SESSIONS + ["2026-11-27"]},
        {**CALENDAR, "sessions": ["bad"]},
    ],
)
def test_invalid_calendar_makes_everything_unknown(calendar):
    result = _run([{"title": "x", "date": "2026-11-30"}], calendar=calendar)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == CALENDAR_INVALID
    assert [e["unknown_reason"] for e in result["events"]] == [CALENDAR_INVALID]


def test_as_of_invalid_or_outside_coverage():
    assert _run([{"title": "x", "date": "2026-11-30"}], as_of="2026-11-27T00:00:00")["unknown_reason"] == AS_OF_INVALID
    assert _run([], as_of="2026-12-10")["unknown_reason"] == AS_OF_OUTSIDE_COVERAGE


def test_no_signal_or_threshold_and_inputs_not_mutated():
    events = [{"title": "決算", "date": "2026-12-01", "confirmation": "CONFIRMED"}]
    snapshot = json.dumps([events, CALENDAR], sort_keys=True)
    result = _run(events)
    assert json.dumps([events, CALENDAR], sort_keys=True) == snapshot
    serialized = json.dumps(result, ensure_ascii=False)
    for forbidden in ("BUY", "SELL", "HOLD", "avoid", "threshold"):
        assert forbidden not in serialized
    assert result["display_only"] is True
    assert result["calendar_coverage"] == {"start": "2026-11-20", "end": "2026-12-02", "session_count": 8}


def test_datetime_overflow_on_jst_shift_is_date_invalid():
    item = _one({"title": "x", "timestamp": "9999-12-31T23:59:59Z"})
    assert item["status"] == STATUS_UNKNOWN
    assert item["unknown_reason"] == DATE_INVALID


@pytest.mark.parametrize(
    "value", ["0001-01-01T00:00:00+09:00", "0001-01-01T00:00:00+10:00", "0001-01-01T00:00:00-05:00", "9999-12-31T23:59:59-12:00"]
)
def test_extreme_datetimes_never_crash_and_stay_unknown(value):
    item = _one({"title": "x", "timestamp": value})
    assert item["status"] == STATUS_UNKNOWN
    assert item["unknown_reason"] in {DATE_INVALID, OUTSIDE_CALENDAR_COVERAGE}


@pytest.mark.parametrize("events", [123, "event", b"x", {"title": "x", "date": "2026-11-30"}])
def test_non_list_events_container_is_unknown(events):
    result = _run(events)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == EVENTS_INVALID
    assert result["events"] == []


def test_none_and_tuple_events_are_accepted():
    assert _run(None)["events"] == []
    result = _run(({"title": "x", "date": "2026-11-30"},))
    assert result["events"][0]["status"] == STATUS_OK
