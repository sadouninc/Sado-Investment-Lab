#!/usr/bin/env python3
"""Read-only comparison of event schedules between two verified snapshots (Issue #1068).

Given a "before" and an "after" snapshot of the canonical catalyst calendar,
match events by their stable identity and explain what changed: the schedule
moved (earlier / later / narrowed / widened ...), the source explicitly marked
the event as delayed or cancelled, another lifecycle change happened, or the
event was added or is no longer observed.

Contract:
- Event records follow the canonical ``scripts.catalyst_calendar.EventRecord``
  contract and are validated with ``EventRecord.from_mapping``. The stable
  ``event_id`` (``deterministic_event_id``) intentionally excludes schedule
  fields, so a rescheduled event keeps its identity.
- Each snapshot must be ``{"as_of": <offset-aware ISO datetime>,
  "verification": "VERIFIED", "events": [...]}``. An unverified or malformed
  snapshot, or an "after" snapshot that is not strictly later than "before",
  makes the whole comparison ``UNKNOWN``.
- An event missing from the "after" snapshot is ``NOT_OBSERVED``. It is never
  inferred to be cancelled: only an explicit ``CANCELLED`` status is a
  cancellation, and only an explicit ``DELAYED`` status is a postponement.
- Duplicate identities inside one snapshot are ``ID_CONFLICT`` and are not
  compared. Invalid records are reported and make the comparison ``PARTIAL``.
- A finished event (``OCCURRED`` / ``HANDLED`` / ``CANCELLED``) that is
  reopened, or whose schedule changes, is ``LIFECYCLE_CONFLICT``.
- Offset-aware datetimes compared against date-only schedules are converted to
  JST dates (UTC+9, no DST) and the conversion is reported.
- Display-only context: no trade/avoid threshold, label or signal.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import calendar
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping

from scripts.catalyst_calendar import CalendarValidationError, EventRecord

JST = timezone(timedelta(hours=9))

STATUS_OK = "OK"
STATUS_PARTIAL = "PARTIAL"
STATUS_UNKNOWN = "UNKNOWN"

VERIFIED = "VERIFIED"

# Event-level change classification.
UNCHANGED = "UNCHANGED"
SCHEDULE_CHANGED = "SCHEDULE_CHANGED"
POSTPONED = "POSTPONED"
CANCELLED = "CANCELLED"
STATUS_CHANGED = "STATUS_CHANGED"
LIFECYCLE_CONFLICT = "LIFECYCLE_CONFLICT"
ADDED = "ADDED"
NOT_OBSERVED = "NOT_OBSERVED"
ID_CONFLICT = "ID_CONFLICT"

CHANGES = (
    UNCHANGED,
    SCHEDULE_CHANGED,
    POSTPONED,
    CANCELLED,
    STATUS_CHANGED,
    LIFECYCLE_CONFLICT,
    ADDED,
    NOT_OBSERVED,
    ID_CONFLICT,
)

# Schedule direction (after relative to before).
SAME = "SAME"
EARLIER = "EARLIER"
LATER = "LATER"
NARROWED = "NARROWED"
WIDENED = "WIDENED"
OVERLAPPING = "OVERLAPPING"
INCOMPARABLE = "INCOMPARABLE"
SCHEDULE_SPECIFIED = "SCHEDULE_SPECIFIED"
SCHEDULE_WITHDRAWN = "SCHEDULE_WITHDRAWN"

# Snapshot / record problems.
SNAPSHOT_INVALID = "SNAPSHOT_INVALID"
SNAPSHOT_UNVERIFIED = "SNAPSHOT_UNVERIFIED"
SNAPSHOT_ORDER_INVALID = "SNAPSHOT_ORDER_INVALID"
EVENT_INVALID = "EVENT_INVALID"

TERMINAL_STATUSES = frozenset({"OCCURRED", "HANDLED", "CANCELLED"})
_ALLOWED_TERMINAL_TRANSITIONS = frozenset({("OCCURRED", "HANDLED")})

_SCHEDULE_FIELDS = (
    "date_precision",
    "scheduled_at",
    "scheduled_date",
    "scheduled_month",
    "window_start",
    "window_end",
)

DISCLAIMER = "イベント日程の変更は表示用の文脈であり、売買判断の基準ではありません"
NOT_OBSERVED_NOTE = "後のスナップショットで観測されていないだけで、取消とは判断しない"
NOT_OBSERVED_WITH_INVALID_NOTE = (
    "後のスナップショットに検証できない記録があるため、未観測の理由は特定できない"
)


def _aware_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _snapshot(raw: Any, label: str) -> tuple[datetime | None, list[Any], list[dict[str, Any]]]:
    """Validate snapshot envelope. Returns (as_of, raw_events, problems)."""

    if not isinstance(raw, Mapping):
        return None, [], [{"snapshot": label, "problem": SNAPSHOT_INVALID, "detail": "snapshot must be an object"}]
    problems: list[dict[str, Any]] = []
    as_of = _aware_datetime(raw.get("as_of"))
    if as_of is None:
        problems.append(
            {"snapshot": label, "problem": SNAPSHOT_INVALID, "detail": "as_of must be an offset-aware ISO datetime"}
        )
    if raw.get("verification") != VERIFIED:
        problems.append(
            {"snapshot": label, "problem": SNAPSHOT_UNVERIFIED, "detail": "verification must be VERIFIED"}
        )
    events = raw.get("events")
    if not isinstance(events, (list, tuple)):
        problems.append({"snapshot": label, "problem": SNAPSHOT_INVALID, "detail": "events must be an array"})
        events = []
    return as_of, list(events), problems


def _records(
    raw_events: list[Any], label: str
) -> tuple[dict[str, EventRecord], set[str], list[dict[str, Any]]]:
    """Validate records. Returns (unique records by id, duplicate ids, problems)."""

    seen: dict[str, EventRecord] = {}
    duplicates: set[str] = set()
    problems: list[dict[str, Any]] = []
    for index, item in enumerate(raw_events):
        if not isinstance(item, Mapping):
            problems.append(
                {"snapshot": label, "index": index, "problem": EVENT_INVALID, "detail": "event must be an object"}
            )
            continue
        try:
            record = EventRecord.from_mapping(item)
        except (CalendarValidationError, TypeError, AttributeError, ValueError) as exc:
            problems.append({"snapshot": label, "index": index, "problem": EVENT_INVALID, "detail": str(exc)})
            continue
        if record.event_id in seen or record.event_id in duplicates:
            duplicates.add(record.event_id)
            seen.pop(record.event_id, None)
            continue
        seen[record.event_id] = record
    return seen, duplicates, problems


def _schedule_key(record: Any) -> tuple[Any, ...]:
    return tuple(getattr(record, field) for field in _SCHEDULE_FIELDS)


def _schedule_view(record: EventRecord) -> dict[str, Any]:
    view: dict[str, Any] = {"status": record.status}
    for field in _SCHEDULE_FIELDS:
        value = getattr(record, field)
        if value is not None:
            view[field] = value
    return view


def _month_bounds(text: str) -> tuple[date, date]:
    year, month = (int(part) for part in text.split("-"))
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _interval(record: EventRecord) -> tuple[date, date] | None:
    precision = record.date_precision
    if precision == "DATE" and record.scheduled_date:
        day = date.fromisoformat(record.scheduled_date)
        return day, day
    if precision == "MONTH" and record.scheduled_month:
        return _month_bounds(record.scheduled_month)
    if precision == "WINDOW" and record.window_start and record.window_end:
        return date.fromisoformat(record.window_start), date.fromisoformat(record.window_end)
    if precision == "DATETIME" and record.scheduled_at:
        moment = _aware_datetime(record.scheduled_at)
        if moment is not None:
            day = moment.astimezone(JST).date()
            return day, day
    return None


def _direction(before: EventRecord, after: EventRecord) -> tuple[str, bool]:
    """Return (direction, converted_datetime_to_jst)."""

    if _schedule_key(before) == _schedule_key(after):
        return SAME, False
    before_unknown = before.date_precision == "UNKNOWN"
    after_unknown = after.date_precision == "UNKNOWN"
    if before_unknown and after_unknown:
        return SAME, False
    if before_unknown:
        return SCHEDULE_SPECIFIED, False
    if after_unknown:
        return SCHEDULE_WITHDRAWN, False

    if before.date_precision == "DATETIME" and after.date_precision == "DATETIME":
        old = _aware_datetime(before.scheduled_at)
        new = _aware_datetime(after.scheduled_at)
        if old is not None and new is not None:
            if new < old:
                return EARLIER, False
            if new > old:
                return LATER, False
            # Same instant written with a different offset.
            return SAME, False
        return INCOMPARABLE, False

    old_range = _interval(before)
    new_range = _interval(after)
    converted = "DATETIME" in (before.date_precision, after.date_precision)
    if old_range is None or new_range is None:
        # EventRecord validation normally prevents this; never guess a direction.
        return INCOMPARABLE, False
    (old_start, old_end), (new_start, new_end) = old_range, new_range
    if new_end < old_start:
        return EARLIER, converted
    if new_start > old_end:
        return LATER, converted
    if (new_start, new_end) == (old_start, old_end):
        # Same JST day: a date refined to an exact time narrows the schedule,
        # an exact time relaxed to a date widens it.
        if after.date_precision == "DATETIME" and before.date_precision != "DATETIME":
            return NARROWED, converted
        if before.date_precision == "DATETIME" and after.date_precision != "DATETIME":
            return WIDENED, converted
        return SAME, converted
    if old_start <= new_start and new_end <= old_end:
        return NARROWED, converted
    if new_start <= old_start and old_end <= new_end:
        return WIDENED, converted
    return OVERLAPPING, converted


def _recorded_in_history(before: EventRecord, after: EventRecord) -> bool:
    key = _schedule_key(before)
    return any(_schedule_key(revision) == key for revision in after.schedule_history)


def _classify(before: EventRecord, after: EventRecord) -> dict[str, Any]:
    direction, converted = _direction(before, after)
    schedule_moved = direction != SAME
    old_status, new_status = before.status, after.status

    if old_status in TERMINAL_STATUSES and (
        (old_status != new_status and (old_status, new_status) not in _ALLOWED_TERMINAL_TRANSITIONS)
        or schedule_moved
    ):
        change = LIFECYCLE_CONFLICT
    elif new_status == "CANCELLED" and old_status != "CANCELLED":
        change = CANCELLED
    elif new_status == "DELAYED" and old_status != "DELAYED":
        change = POSTPONED
    elif old_status != new_status:
        change = STATUS_CHANGED
    elif schedule_moved:
        change = SCHEDULE_CHANGED
    else:
        change = UNCHANGED

    entry: dict[str, Any] = {
        "event_id": after.event_id,
        "title": after.title or before.title,
        "change": change,
        "schedule_direction": direction,
        "before": _schedule_view(before),
        "after": _schedule_view(after),
    }
    if schedule_moved:
        entry["recorded_in_history"] = _recorded_in_history(before, after)
    if converted and schedule_moved:
        entry["datetime_converted_to_jst"] = True
    return entry


def compare_event_schedules(before: Any, after: Any) -> dict[str, Any]:
    """Compare two verified catalyst-calendar snapshots by stable event identity."""

    before_as_of, before_raw, problems = _snapshot(before, "before")
    after_as_of, after_raw, after_problems = _snapshot(after, "after")
    problems.extend(after_problems)

    result: dict[str, Any] = {
        "display_only": True,
        "disclaimer": DISCLAIMER,
        "before_as_of": before_as_of.isoformat() if before_as_of else None,
        "after_as_of": after_as_of.isoformat() if after_as_of else None,
    }

    if before_as_of is not None and after_as_of is not None and after_as_of <= before_as_of:
        problems.append(
            {
                "snapshot": "after",
                "problem": SNAPSHOT_ORDER_INVALID,
                "detail": "after.as_of must be strictly later than before.as_of",
            }
        )

    if problems:
        result.update(
            {
                "comparison_status": STATUS_UNKNOWN,
                "problems": problems,
                "events": [],
                "counts": {change: 0 for change in CHANGES},
            }
        )
        return result

    old_records, old_dupes, old_problems = _records(before_raw, "before")
    new_records, new_dupes, new_problems = _records(after_raw, "after")
    problems = old_problems + new_problems
    after_has_invalid = bool(new_problems)

    conflicted = old_dupes | new_dupes
    entries: list[dict[str, Any]] = []
    for event_id in sorted(conflicted):
        entries.append(
            {
                "event_id": event_id,
                "change": ID_CONFLICT,
                "duplicated_in": [label for label, dupes in (("before", old_dupes), ("after", new_dupes)) if event_id in dupes],
            }
        )

    for event_id in sorted((set(old_records) | set(new_records)) - conflicted):
        old = old_records.get(event_id)
        new = new_records.get(event_id)
        if old is not None and new is not None:
            entries.append(_classify(old, new))
        elif old is not None:
            entries.append(
                {
                    "event_id": event_id,
                    "title": old.title,
                    "change": NOT_OBSERVED,
                    "before": _schedule_view(old),
                    "after": None,
                    "detail": NOT_OBSERVED_WITH_INVALID_NOTE if after_has_invalid else NOT_OBSERVED_NOTE,
                }
            )
        elif new is not None:
            entries.append(
                {
                    "event_id": event_id,
                    "title": new.title,
                    "change": ADDED,
                    "before": None,
                    "after": _schedule_view(new),
                }
            )

    entries.sort(key=lambda entry: entry["event_id"])
    counts = Counter(entry["change"] for entry in entries)
    result.update(
        {
            "comparison_status": STATUS_PARTIAL if (problems or conflicted) else STATUS_OK,
            "problems": problems,
            "events": entries,
            "counts": {change: counts.get(change, 0) for change in CHANGES},
        }
    )
    return result


__all__ = ["compare_event_schedules"]
