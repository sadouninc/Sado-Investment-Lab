#!/usr/bin/env python3
"""Read-only Morning Cockpit read model for upcoming events (Issue #1115).

Combine the already-computed outputs of two merged contracts into one
display-ready list, without recomputing either of them:

- ``scripts.event_proximity_context.compute_event_proximity`` (#1047): trading
  sessions between ``as_of`` and each event, on a supplied calendar.
- ``scripts.event_schedule_revision.compare_event_schedules`` (#1068): what
  changed in each event's schedule between two verified snapshots.

Contract:
- Inputs are the two result dicts exactly as those functions return them, plus
  ``event_ids``: one stable ``event_id`` per proximity event, aligned by the
  proximity ``index``. The proximity output carries no event identity, so the
  caller supplies it from the same source events it passed to #1047. Rows are
  matched by this ``event_id`` only; titles are never used to match.
- The observation base date must agree: the proximity ``as_of`` (a JST date)
  must equal the JST date of the schedule comparison's ``after_as_of``.
  Otherwise nothing is combined and the whole result is ``UNKNOWN``.
- An event that is missing from the later snapshot (``NOT_OBSERVED``) is never
  shown as cancelled. Only an explicit ``CANCELLED`` change is a cancellation.
- A schedule that is not confirmed is ``UNKNOWN``: not observed, postponed
  (``DELAYED``), discovered only, month/window/unknown precision, lifecycle or
  identity conflicts, unverified records, or a proximity ``confirmation`` of
  ``UNKNOWN``.
- Session counts are shown only for a row whose schedule is confirmed and whose
  schedule date (JST) equals the proximity ``event_date``. Every other row has
  its numbers withheld (``None``); the reason is reported.
- No calendar recomputation, no new threshold, label or trading signal.
- Pure function: no fetch, no file IO, inputs are not mutated, malformed input
  never raises.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping

JST = timezone(timedelta(hours=9))

SCHEMA = "cockpit_event_read_model_v1"

STATUS_OK = "OK"
STATUS_PARTIAL = "PARTIAL"
STATUS_UNKNOWN = "UNKNOWN"

# Row display states.
SCHEDULE_CONFIRMED = "SCHEDULE_CONFIRMED"
CANCELLED_EXPLICIT = "CANCELLED_EXPLICIT"
SCHEDULE_UNKNOWN = "SCHEDULE_UNKNOWN"

# Whole-result reasons.
PROXIMITY_INVALID = "PROXIMITY_INVALID"
PROXIMITY_UNKNOWN = "PROXIMITY_UNKNOWN"
SCHEDULE_INVALID = "SCHEDULE_INVALID"
SCHEDULE_COMPARISON_UNKNOWN = "SCHEDULE_COMPARISON_UNKNOWN"
EVENT_IDS_INVALID = "EVENT_IDS_INVALID"
EVENT_IDS_LENGTH_MISMATCH = "EVENT_IDS_LENGTH_MISMATCH"
AS_OF_MISMATCH = "AS_OF_MISMATCH"

# Row reasons.
IDENTITY_UNKNOWN = "IDENTITY_UNKNOWN"
IDENTITY_CONFLICT = "IDENTITY_CONFLICT"
PROXIMITY_ROW_INVALID = "PROXIMITY_ROW_INVALID"
PROXIMITY_ROW_UNKNOWN = "PROXIMITY_ROW_UNKNOWN"
SCHEDULE_NOT_MATCHED = "SCHEDULE_NOT_MATCHED"
PROXIMITY_NOT_MATCHED = "PROXIMITY_NOT_MATCHED"
SCHEDULE_ROW_INVALID = "SCHEDULE_ROW_INVALID"
NOT_OBSERVED = "NOT_OBSERVED"
SCHEDULE_UNCONFIRMED = "SCHEDULE_UNCONFIRMED"
SCHEDULE_CONFLICT = "SCHEDULE_CONFLICT"
DATE_MISMATCH = "DATE_MISMATCH"

# Change classes from #1068 that leave the current schedule usable.
_USABLE_CHANGES = frozenset({"UNCHANGED", "SCHEDULE_CHANGED", "STATUS_CHANGED", "ADDED"})
_CONFLICT_CHANGES = frozenset({"ID_CONFLICT", "UNVERIFIED_RECORD", "LIFECYCLE_CONFLICT"})
_KNOWN_CHANGES = _USABLE_CHANGES | _CONFLICT_CHANGES | frozenset({"POSTPONED", "CANCELLED", "NOT_OBSERVED"})
# Statuses whose schedule is a fixed, known date.
_CONFIRMED_STATUSES = frozenset({"SCHEDULED", "OCCURRED", "HANDLED"})
_EXACT_PRECISIONS = frozenset({"DATE", "DATETIME"})
_PROXIMITY_CONFIRMED = frozenset({"CONFIRMED", "SCHEDULED"})
_TIMINGS = frozenset({"PAST", "TODAY", "FUTURE"})

DISCLAIMER = "イベントの日程と残り営業日は表示用の文脈であり、売買判断の基準ではありません"
NOT_OBSERVED_NOTE = "後のスナップショットで観測されていないだけで、取消とは判断しない"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _jst_date(value: Any) -> date | None:
    """JST date of an offset-aware ISO datetime; ``None`` when it cannot be placed."""

    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(JST).date()
    except (OverflowError, ValueError):
        return None


def _count(value: Any, *, allow_negative: bool = False) -> int | None:
    """A plain int (never bool) within a sane range, or ``None``."""

    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if not allow_negative and value < 0:
        return None
    if abs(value) > 1_000_000:
        return None
    return value


def _event_id(value: Any) -> str | None:
    """Accept only a non-empty, already-stripped ``str`` ID.

    Non-string IDs (``1``, ``None`` ...) are rejected rather than ``str()``-coerced,
    so ``1`` and ``"1"`` can never be merged into one event; such rows become
    ``IDENTITY_UNKNOWN`` (fail-closed), not a guessed match or conflict.
    """

    if isinstance(value, str) and value.strip() and value == value.strip():
        return value
    return None


def _materialize_ids(raw: Any) -> list[Any] | None:
    if isinstance(raw, (str, bytes, bytearray, Mapping)) or raw is None:
        return None
    try:
        return list(raw)
    except TypeError:
        return None


def _proximity_rows(proximity: Mapping[str, Any]) -> list[Any] | None:
    events = proximity.get("events")
    if not isinstance(events, (list, tuple)):
        return None
    return list(events)


def _proximity_view(row: Any, position: int) -> tuple[dict[str, Any] | None, str | None]:
    """Validate one #1047 event entry. Returns (view, reason)."""

    if not isinstance(row, Mapping):
        return None, PROXIMITY_ROW_INVALID
    index = row.get("index")
    if isinstance(index, bool) or not isinstance(index, int) or index != position:
        return None, PROXIMITY_ROW_INVALID
    title = row.get("title") if isinstance(row.get("title"), str) else None
    if row.get("status") != STATUS_OK:
        return {"title": title}, PROXIMITY_ROW_UNKNOWN
    event_date = _strict_date(row.get("event_date"))
    timing = row.get("timing")
    days = _count(row.get("calendar_days"), allow_negative=True)
    until = row.get("sessions_until")
    since = row.get("sessions_since")
    if event_date is None or timing not in _TIMINGS or days is None:
        return {"title": title}, PROXIMITY_ROW_INVALID
    if timing == "FUTURE":
        ok = _count(until) is not None and since is None and days > 0
    elif timing == "PAST":
        ok = _count(since) is not None and until is None and days < 0
    else:
        ok = until == 0 and since == 0 and days == 0 and not isinstance(until, bool) and not isinstance(since, bool)
    if not ok:
        return {"title": title}, PROXIMITY_ROW_INVALID
    non_session = row.get("event_on_non_session_day")
    view = {
        "title": title,
        "event_date": event_date.isoformat(),
        "timing": timing,
        "sessions_until": until,
        "sessions_since": since,
        "calendar_days": days,
        "event_on_non_session_day": non_session if isinstance(non_session, bool) else None,
        "confirmation": row.get("confirmation") if isinstance(row.get("confirmation"), str) else "UNKNOWN",
    }
    return view, None


def _schedule_date(view: Any) -> date | None:
    """JST date of a #1068 ``after`` schedule view with exact precision."""

    if not isinstance(view, Mapping):
        return None
    precision = view.get("date_precision")
    if precision == "DATE":
        return _strict_date(view.get("scheduled_date"))
    if precision == "DATETIME":
        return _jst_date(view.get("scheduled_at"))
    return None


def _schedule_rows(schedule: Mapping[str, Any]) -> list[Any] | None:
    events = schedule.get("events")
    if not isinstance(events, (list, tuple)):
        return None
    return list(events)


def _empty_row(event_id: str | None) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "proximity_index": None,
        "title": None,
        "status": STATUS_UNKNOWN,
        "display_state": SCHEDULE_UNKNOWN,
        "reasons": [],
        "schedule_change": None,
        "schedule_direction": None,
        "schedule_status": None,
        "schedule_date": None,
        "event_date": None,
        "timing": None,
        "sessions_until": None,
        "sessions_since": None,
        "calendar_days": None,
        "event_on_non_session_day": None,
        "note": None,
    }


def _sort_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    index = row.get("proximity_index")
    event_id = row.get("event_id")
    return (
        0 if index is not None else 1,
        index if index is not None else 0,
        repr(event_id),
    )


def _base_result() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "status": STATUS_UNKNOWN,
        "unknown_reason": None,
        "as_of": None,
        "schedule_after_as_of": None,
        "rows": [],
        "counts": {SCHEDULE_CONFIRMED: 0, CANCELLED_EXPLICIT: 0, SCHEDULE_UNKNOWN: 0},
        "display_only": True,
        "recomputed": False,
        "disclaimer": DISCLAIMER,
    }


def build_cockpit_event_read_model(
    *, proximity: Any, schedule_revision: Any, event_ids: Any
) -> dict[str, Any]:
    """Join #1047 proximity and #1068 schedule-change results by stable event ID."""

    result = _base_result()

    if not isinstance(proximity, Mapping) or _proximity_rows(proximity) is None:
        result["unknown_reason"] = PROXIMITY_INVALID
        return result
    if not isinstance(schedule_revision, Mapping) or _schedule_rows(schedule_revision) is None:
        result["unknown_reason"] = SCHEDULE_INVALID
        return result

    prox_as_of = _strict_date(proximity.get("as_of"))
    after_raw = schedule_revision.get("after_as_of")
    after_date = _jst_date(after_raw)
    result["as_of"] = prox_as_of.isoformat() if prox_as_of else None
    result["schedule_after_as_of"] = after_raw if after_date is not None else None

    if proximity.get("status") != STATUS_OK or prox_as_of is None:
        result["unknown_reason"] = PROXIMITY_UNKNOWN
        return result
    if schedule_revision.get("comparison_status") not in (STATUS_OK, STATUS_PARTIAL) or after_date is None:
        result["unknown_reason"] = SCHEDULE_COMPARISON_UNKNOWN
        return result
    if after_date != prox_as_of:
        result["unknown_reason"] = AS_OF_MISMATCH
        return result

    prox_rows = _proximity_rows(proximity) or []
    ids = _materialize_ids(event_ids)
    if ids is None:
        result["unknown_reason"] = EVENT_IDS_INVALID
        return result
    if len(ids) != len(prox_rows):
        result["unknown_reason"] = EVENT_IDS_LENGTH_MISMATCH
        return result

    # Schedule entries by event_id; a duplicated identity is a conflict.
    sched_by_id: dict[str, Mapping[str, Any]] = {}
    sched_dupes: set[str] = set()
    sched_invalid = 0
    for entry in _schedule_rows(schedule_revision) or []:
        entry_id = _event_id(entry.get("event_id")) if isinstance(entry, Mapping) else None
        if entry_id is None or entry.get("change") not in _KNOWN_CHANGES:
            sched_invalid += 1
            continue
        if entry_id in sched_by_id or entry_id in sched_dupes:
            sched_dupes.add(entry_id)
            sched_by_id.pop(entry_id, None)
            continue
        sched_by_id[entry_id] = entry

    # Proximity rows by supplied event_id; a duplicated identity is a conflict.
    id_counts: dict[str, int] = {}
    for raw_id in ids:
        valid = _event_id(raw_id)
        if valid is not None:
            id_counts[valid] = id_counts.get(valid, 0) + 1

    rows: list[dict[str, Any]] = []
    matched: set[str] = set()
    for position, (prox_row, raw_id) in enumerate(zip(prox_rows, ids)):
        event_id = _event_id(raw_id)
        row = _empty_row(event_id)
        row["proximity_index"] = position
        view, prox_reason = _proximity_view(prox_row, position)
        if view is not None:
            row["title"] = view.get("title")
        reasons: list[str] = []
        if event_id is None:
            reasons.append(IDENTITY_UNKNOWN)
        elif id_counts.get(event_id, 0) > 1 or event_id in sched_dupes:
            reasons.append(IDENTITY_CONFLICT)
        if prox_reason is not None:
            reasons.append(prox_reason)

        entry = sched_by_id.get(event_id) if event_id is not None and IDENTITY_CONFLICT not in reasons else None
        if event_id is not None:
            # Referenced (even when conflicted): the proximity rows carry it.
            matched.add(event_id)
        if entry is not None:
            _apply_schedule(row, entry, reasons)
        elif event_id is not None and IDENTITY_CONFLICT not in reasons:
            reasons.append(SCHEDULE_NOT_MATCHED)

        confirmed = (
            not reasons
            and view is not None
            and entry is not None
            and row["display_state"] == SCHEDULE_CONFIRMED
        )
        if confirmed and view["confirmation"] not in _PROXIMITY_CONFIRMED:
            reasons.append(SCHEDULE_UNCONFIRMED)
            confirmed = False
        if confirmed and row["schedule_date"] != view["event_date"]:
            reasons.append(DATE_MISMATCH)
            confirmed = False

        if confirmed:
            row.update(
                status=STATUS_OK,
                event_date=view["event_date"],
                timing=view["timing"],
                sessions_until=view["sessions_until"],
                sessions_since=view["sessions_since"],
                calendar_days=view["calendar_days"],
                event_on_non_session_day=view["event_on_non_session_day"],
            )
        elif row["display_state"] == CANCELLED_EXPLICIT and not (
            set(reasons) & {IDENTITY_UNKNOWN, IDENTITY_CONFLICT}
        ):
            # An explicit cancellation is a known fact; no countdown is shown.
            row["status"] = STATUS_OK
        else:
            row["display_state"] = SCHEDULE_UNKNOWN
            row["status"] = STATUS_UNKNOWN
        row["reasons"] = sorted(set(reasons))
        rows.append(row)

    # Schedule entries that no proximity row refers to: change shown, no numbers.
    for event_id in sorted(set(sched_by_id) - matched, key=repr):
        if event_id in sched_dupes:
            continue
        row = _empty_row(event_id)
        reasons = [PROXIMITY_NOT_MATCHED]
        _apply_schedule(row, sched_by_id[event_id], reasons)
        if row["display_state"] == CANCELLED_EXPLICIT:
            row["status"] = STATUS_OK
        else:
            row["display_state"] = SCHEDULE_UNKNOWN
        row["reasons"] = sorted(set(reasons))
        rows.append(row)
    for event_id in sorted(sched_dupes - set(id_counts), key=repr):
        row = _empty_row(event_id)
        row["reasons"] = [IDENTITY_CONFLICT]
        rows.append(row)

    rows.sort(key=_sort_key)
    counts = {SCHEDULE_CONFIRMED: 0, CANCELLED_EXPLICIT: 0, SCHEDULE_UNKNOWN: 0}
    for row in rows:
        counts[row["display_state"]] += 1
    all_ok = all(row["status"] == STATUS_OK for row in rows)
    partial_input = schedule_revision.get("comparison_status") == STATUS_PARTIAL or sched_invalid > 0
    result.update(
        status=STATUS_OK if all_ok and not partial_input else STATUS_PARTIAL,
        rows=rows,
        counts=counts,
    )
    if sched_invalid:
        result["schedule_entries_invalid"] = sched_invalid
    return result


def _apply_schedule(row: dict[str, Any], entry: Mapping[str, Any], reasons: list[str]) -> None:
    """Copy the #1068 classification into ``row`` and decide its display state."""

    change = entry.get("change")
    row["schedule_change"] = change
    direction = entry.get("schedule_direction")
    row["schedule_direction"] = direction if isinstance(direction, str) else None
    if row.get("title") is None and isinstance(entry.get("title"), str):
        row["title"] = entry.get("title")
    after = entry.get("after")
    status = after.get("status") if isinstance(after, Mapping) else None
    row["schedule_status"] = status if isinstance(status, str) else None

    if change == "CANCELLED":
        row["display_state"] = CANCELLED_EXPLICIT
        return
    if change == "NOT_OBSERVED":
        reasons.append(NOT_OBSERVED)
        row["note"] = NOT_OBSERVED_NOTE
        return
    if change in _CONFLICT_CHANGES:
        reasons.append(SCHEDULE_CONFLICT)
        return
    if change == "POSTPONED":
        reasons.append(SCHEDULE_UNCONFIRMED)
        return
    if change not in _USABLE_CHANGES or not isinstance(after, Mapping):
        reasons.append(SCHEDULE_ROW_INVALID)
        return
    if status not in _CONFIRMED_STATUSES or after.get("date_precision") not in _EXACT_PRECISIONS:
        reasons.append(SCHEDULE_UNCONFIRMED)
        return
    day = _schedule_date(after)
    if day is None:
        reasons.append(SCHEDULE_ROW_INVALID)
        return
    row["schedule_date"] = day.isoformat()
    row["display_state"] = SCHEDULE_CONFIRMED


__all__ = ["build_cockpit_event_read_model"]
