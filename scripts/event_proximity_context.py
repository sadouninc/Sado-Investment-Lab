#!/usr/bin/env python3
"""Read-only trading-session distance to verified events (Issue #1047).

For each event (earnings, policy, economic...) compute how many sessions of an
explicitly supplied market calendar remain until it, or have passed since it.

Contract:
- The calendar is required input: ``{"coverage_start", "coverage_end",
  "sessions": [...]}``. Sessions are never inferred from weekdays or holiday
  rules, and the calendar is not edited. Any interval outside the declared
  coverage is ``UNKNOWN``.
- Event shape follows the Morning events provider: ``title``/``name`` plus
  ``date``/``scheduled_at``/``timestamp``. Date-only values are market-local
  dates. Offset-aware datetimes are converted to JST (UTC+9, no DST) and the
  conversion is reported. Naive datetimes have an unknown time zone and are
  ``UNKNOWN``. Disagreeing date fields are ``DATE_CONFLICT``.
- ``confirmation`` distinguishes CONFIRMED / SCHEDULED; anything else is
  UNKNOWN. ``rescheduled_from`` is surfaced when supplied.
- ``events`` must be a list-like container of event objects (not a string,
  bytes or a single mapping); otherwise the result is ``EVENTS_INVALID``.
- Calendar completeness (that ``sessions`` lists every trading session inside
  the declared coverage) is guaranteed by the caller; this module only checks
  that the calendar is well-formed and does not fill gaps.
- Display-only context: no avoid/trade threshold, label or signal.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

JST = timezone(timedelta(hours=9))
WHEN_KEYS = ("date", "scheduled_at", "timestamp")

STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"

TIMING_PAST = "PAST"
TIMING_TODAY = "TODAY"
TIMING_FUTURE = "FUTURE"

CONFIRMED = "CONFIRMED"
SCHEDULED = "SCHEDULED"
CONFIRMATION_UNKNOWN = "UNKNOWN"

CALENDAR_INVALID = "CALENDAR_INVALID"
AS_OF_INVALID = "AS_OF_INVALID"
AS_OF_OUTSIDE_COVERAGE = "AS_OF_OUTSIDE_COVERAGE"
EVENT_INVALID = "EVENT_INVALID"
DATE_MISSING = "DATE_MISSING"
DATE_INVALID = "DATE_INVALID"
DATE_CONFLICT = "DATE_CONFLICT"
TIMEZONE_UNKNOWN = "TIMEZONE_UNKNOWN"
OUTSIDE_CALENDAR_COVERAGE = "OUTSIDE_CALENDAR_COVERAGE"
EVENTS_INVALID = "EVENTS_INVALID"

DISCLAIMER = "イベントまでの営業日数は表示用の文脈であり、売買回避の基準ではありません"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})?$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _when(value: Any) -> tuple[date | None, str | None, bool]:
    """Return (market-local date, unknown reason, converted_from_offset)."""

    if not isinstance(value, str):
        return None, DATE_INVALID, False
    parsed_date = _strict_date(value)
    if parsed_date is not None:
        return parsed_date, None, False
    if not _DATETIME_RE.fullmatch(value):
        return None, DATE_INVALID, False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None, DATE_INVALID, False
    if parsed.tzinfo is None:
        return None, TIMEZONE_UNKNOWN, False
    try:
        local = parsed.astimezone(JST)
    except OverflowError:  # e.g. 9999-12-31T23:59:59Z cannot be shifted to JST
        return None, DATE_INVALID, False
    return local.date(), None, local.utcoffset() != parsed.utcoffset()


def _calendar(raw: Any) -> tuple[date, date, list[date]] | None:
    if not isinstance(raw, Mapping):
        return None
    start = _strict_date(raw.get("coverage_start"))
    end = _strict_date(raw.get("coverage_end"))
    sessions_raw = raw.get("sessions")
    if start is None or end is None or start > end or not isinstance(sessions_raw, list):
        return None
    sessions: list[date] = []
    for value in sessions_raw:
        day = _strict_date(value)
        if day is None or not (start <= day <= end):
            return None
        sessions.append(day)
    if len(set(sessions)) != len(sessions):
        return None
    return start, end, sorted(sessions)


def _confirmation(value: Any) -> str:
    if isinstance(value, str) and value.strip().upper() in (CONFIRMED, SCHEDULED):
        return value.strip().upper()
    return CONFIRMATION_UNKNOWN


def _title(event: Mapping[str, Any]) -> str | None:
    title = event.get("title") or event.get("name")
    if isinstance(title, str) and title.strip():
        return " ".join(title.split())
    return None


def _unknown(index: int, reason: str, **fields: Any) -> dict[str, Any]:
    item = {
        "index": index,
        "title": None,
        "category": None,
        "status": STATUS_UNKNOWN,
        "unknown_reason": reason,
        "event_date": None,
        "timing": None,
        "confirmation": CONFIRMATION_UNKNOWN,
        "sessions_until": None,
        "sessions_since": None,
        "calendar_days": None,
        "event_on_non_session_day": None,
        "timezone_converted": False,
        "rescheduled_from": None,
    }
    item.update(fields)
    return item


def _event(
    index: int,
    raw: Any,
    as_of: date,
    coverage: tuple[date, date],
    sessions: list[date],
) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return _unknown(index, EVENT_INVALID)
    title = _title(raw)
    category = raw.get("category") if isinstance(raw.get("category"), str) else None
    confirmation = _confirmation(raw.get("confirmation"))
    rescheduled_raw = raw.get("rescheduled_from")
    rescheduled_from = None
    if rescheduled_raw is not None:
        day, _, _ = _when(rescheduled_raw)
        rescheduled_from = day.isoformat() if day else "INVALID"
    base = {
        "title": title,
        "category": category,
        "confirmation": confirmation,
        "rescheduled_from": rescheduled_from,
    }
    if title is None:
        return _unknown(index, EVENT_INVALID, **base)

    values = [raw[key] for key in WHEN_KEYS if raw.get(key) is not None]
    if not values:
        return _unknown(index, DATE_MISSING, **base)
    dates: set[date] = set()
    converted = False
    for value in values:
        day, reason, was_converted = _when(value)
        if reason is not None:
            return _unknown(index, reason, **base)
        dates.add(day)  # type: ignore[arg-type]
        converted = converted or was_converted
    base["timezone_converted"] = converted
    if len(dates) > 1:
        return _unknown(index, DATE_CONFLICT, **base)
    event_date = next(iter(dates))
    base["event_date"] = event_date.isoformat()

    low, high = min(as_of, event_date), max(as_of, event_date)
    if low < coverage[0] or high > coverage[1]:
        return _unknown(index, OUTSIDE_CALENDAR_COVERAGE, **base)

    session_set = set(sessions)
    if event_date > as_of:
        timing = TIMING_FUTURE
        until = sum(1 for s in sessions if as_of < s <= event_date)
        since = None
    elif event_date == as_of:
        timing, until, since = TIMING_TODAY, 0, 0
    else:
        timing = TIMING_PAST
        until = None
        since = sum(1 for s in sessions if event_date < s <= as_of)
    return {
        "index": index,
        **base,
        "status": STATUS_OK,
        "unknown_reason": None,
        "timing": timing,
        "sessions_until": until,
        "sessions_since": since,
        "calendar_days": (event_date - as_of).days,
        "event_on_non_session_day": event_date not in session_set,
    }


def _event_list(raw: Any) -> list[Any] | None:
    if raw is None:
        return []
    if isinstance(raw, (str, bytes, Mapping)):
        return None
    try:
        return list(raw)
    except TypeError:
        return None


def compute_event_proximity(
    *, as_of: Any, calendar: Any, events: Iterable[Any]
) -> dict[str, Any]:
    """Count supplied-calendar sessions between ``as_of`` and each event."""

    event_list = _event_list(events)
    result: dict[str, Any] = {
        "schema": "event_proximity_context_v1",
        "as_of": None,
        "status": STATUS_OK,
        "unknown_reason": None,
        "calendar_coverage": None,
        "events": [],
        "display_only": True,
        "disclaimer": DISCLAIMER,
    }
    as_of_date = _strict_date(as_of)
    parsed_calendar = _calendar(calendar)
    reason = None
    if event_list is None:
        result.update(status=STATUS_UNKNOWN, unknown_reason=EVENTS_INVALID)
        if as_of_date is not None:
            result["as_of"] = as_of_date.isoformat()
        return result
    if as_of_date is None:
        reason = AS_OF_INVALID
    elif parsed_calendar is None:
        reason = CALENDAR_INVALID
    elif not (parsed_calendar[0] <= as_of_date <= parsed_calendar[1]):
        reason = AS_OF_OUTSIDE_COVERAGE
    if as_of_date is not None:
        result["as_of"] = as_of_date.isoformat()
    if parsed_calendar is not None:
        result["calendar_coverage"] = {
            "start": parsed_calendar[0].isoformat(),
            "end": parsed_calendar[1].isoformat(),
            "session_count": len(parsed_calendar[2]),
        }
    if reason is not None:
        result.update(status=STATUS_UNKNOWN, unknown_reason=reason)
        result["events"] = [_unknown(i, reason) for i in range(len(event_list))]
        return result

    start, end, sessions = parsed_calendar  # type: ignore[misc]
    result["events"] = [
        _event(i, raw, as_of_date, (start, end), sessions)  # type: ignore[arg-type]
        for i, raw in enumerate(event_list)
    ]
    return result
