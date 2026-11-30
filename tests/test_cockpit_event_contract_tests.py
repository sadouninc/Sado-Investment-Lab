"""Cross-contract tests: event proximity (#1047) x schedule revision (#1068) — Issue #1119.

The two merged read-only functions are fed the *same* synthetic catalyst events
and checked to keep four situations apart when read together:

- a schedule change (the event moved; proximity follows the new date),
- an explicit cancellation (only ``compare_event_schedules`` can say so),
- a disappearance (``NOT_OBSERVED`` — never a cancellation, on either side),
- an unknown calendar / schedule (proximity UNKNOWN; revision is unaffected).

No new output contract is introduced: the tests only call the existing public
functions and assert on their existing fields. Synthetic data only.
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.event_proximity_context import (
    CALENDAR_INVALID,
    DATE_CONFLICT,
    DATE_MISSING,
    OUTSIDE_CALENDAR_COVERAGE,
    TIMING_FUTURE,
    compute_event_proximity,
)
from scripts.event_proximity_context import STATUS_OK as PROX_OK
from scripts.event_proximity_context import STATUS_UNKNOWN as PROX_UNKNOWN
from scripts.event_schedule_revision import (
    CANCELLED,
    EARLIER,
    ID_CONFLICT,
    LATER,
    LIFECYCLE_CONFLICT,
    NARROWED,
    NOT_OBSERVED,
    NOT_OBSERVED_NOTE,
    POSTPONED,
    SAME,
    SCHEDULE_CHANGED,
    SCHEDULE_WITHDRAWN,
    UNCHANGED,
    compare_event_schedules,
)
from scripts.event_schedule_revision import STATUS_OK as REV_OK
from scripts.event_schedule_revision import STATUS_PARTIAL as REV_PARTIAL
from scripts.event_schedule_revision import STATUS_UNKNOWN as REV_UNKNOWN

AS_OF = "2026-11-27"  # proximity base date (market-local)
BEFORE_AS_OF = "2026-11-26T18:00:00+09:00"
AFTER_AS_OF = "2026-11-27T08:00:00+09:00"  # same JST day as AS_OF
# Synthetic calendar: 2026-11-23 and 2026-12-03 are treated as closed.
SESSIONS = [
    "2026-11-24",
    "2026-11-25",
    "2026-11-26",
    "2026-11-27",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
    "2026-12-04",
]
CALENDAR = {"coverage_start": "2026-11-20", "coverage_end": "2026-12-04", "sessions": SESSIONS}


def record(key: str = "q3", *, status: str = "SCHEDULED", **schedule) -> dict:
    """Synthetic canonical EventRecord mapping (no real company data)."""

    if not schedule:
        schedule = {"date_precision": "DATE", "scheduled_date": "2026-12-01"}
    return {
        "event_key": key,
        "event_type": "EARNINGS",
        "entity_type": "COMPANY",
        "entity_id": "SYNTH-1119",
        "title": f"合成決算 {key}",
        "authority": "PRIMARY",
        "status": status,
        **schedule,
    }


def as_proximity_event(rec: dict) -> dict:
    """Map a record onto the proximity event shape without inventing a date.

    Only DATE / DATETIME schedules carry a single date; any other precision is
    passed with no date so proximity must say ``DATE_MISSING`` itself.
    """

    event = {"title": rec["title"], "confirmation": rec["status"]}
    if rec.get("date_precision") == "DATE":
        event["date"] = rec["scheduled_date"]
    elif rec.get("date_precision") == "DATETIME":
        event["scheduled_at"] = rec["scheduled_at"]
    return event


def snap(events: list, *, as_of: str) -> dict:
    return {"as_of": as_of, "verification": "VERIFIED", "events": events}


def both(before: list, after: list, *, calendar=CALENDAR, as_of=AS_OF):
    revision = compare_event_schedules(snap(before, as_of=BEFORE_AS_OF), snap(after, as_of=AFTER_AS_OF))
    proximity_before = compute_event_proximity(
        as_of=as_of, calendar=calendar, events=[as_proximity_event(r) for r in before]
    )
    proximity_after = compute_event_proximity(
        as_of=as_of, calendar=calendar, events=[as_proximity_event(r) for r in after]
    )
    return revision, proximity_before, proximity_after


def only(result: dict, key: str = "events") -> dict:
    assert len(result[key]) == 1, result
    return result[key][0]


def text(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


# --- normal: unchanged / schedule change ---------------------------------


def test_unchanged_event_has_same_proximity_on_both_sides():
    revision, before, after = both([record()], [record()])
    entry = only(revision)
    assert revision["comparison_status"] == REV_OK
    assert (entry["change"], entry["schedule_direction"]) == (UNCHANGED, SAME)
    assert only(before) == only(after)
    assert only(after)["sessions_until"] == 2  # 11-30, 12-01


def test_later_reschedule_is_schedule_change_and_proximity_follows_new_date():
    old = record()
    new = record(date_precision="DATE", scheduled_date="2026-12-04")
    revision, before, after = both([old], [new])
    entry = only(revision)
    assert (entry["change"], entry["schedule_direction"]) == (SCHEDULE_CHANGED, LATER)
    assert revision["counts"][CANCELLED] == 0
    b, a = only(before), only(after)
    assert (b["status"], a["status"]) == (PROX_OK, PROX_OK)
    # Counts only supplied sessions: 12-03 is closed in the synthetic calendar.
    assert (b["sessions_until"], a["sessions_until"]) == (2, 4)
    assert a["timing"] == TIMING_FUTURE


def test_earlier_reschedule_reduces_sessions_without_a_cancellation():
    old = record(date_precision="DATE", scheduled_date="2026-12-02")
    new = record(date_precision="DATE", scheduled_date="2026-11-30")
    revision, before, after = both([old], [new])
    entry = only(revision)
    assert (entry["change"], entry["schedule_direction"]) == (SCHEDULE_CHANGED, EARLIER)
    assert (only(before)["sessions_until"], only(after)["sessions_until"]) == (3, 1)


def test_reschedule_onto_closed_day_is_flagged_not_moved_by_proximity():
    new = record(date_precision="DATE", scheduled_date="2026-12-03")
    revision, _, after = both([record()], [new])
    assert only(revision)["schedule_direction"] == LATER
    a = only(after)
    assert a["event_date"] == "2026-12-03"
    assert a["event_on_non_session_day"] is True
    assert a["sessions_until"] == 3  # 11-30, 12-01, 12-02 — the date is not shifted


def test_utc_datetime_across_jst_midnight_is_read_as_the_same_jst_day_by_both():
    old = record(date_precision="DATE", scheduled_date="2026-12-01")
    new = record(date_precision="DATETIME", scheduled_at="2026-11-30T16:00:00Z")  # 12-01 01:00 JST
    revision, before, after = both([old], [new])
    entry = only(revision)
    assert entry["schedule_direction"] == NARROWED
    assert entry.get("datetime_converted_to_jst") is True
    a = only(after)
    assert a["event_date"] == "2026-12-01" == only(before)["event_date"]
    assert a["timezone_converted"] is True
    assert a["sessions_until"] == only(before)["sessions_until"]


def test_same_instant_with_different_offsets_is_unchanged_and_same_day():
    old = record(date_precision="DATETIME", scheduled_at="2026-12-01T09:00:00+09:00")
    new = record(date_precision="DATETIME", scheduled_at="2026-12-01T00:00:00+00:00")
    revision, before, after = both([old], [new])
    entry = only(revision)
    assert entry["schedule_direction"] == SAME
    # Same instant: not a schedule change, even though the raw string differs.
    assert entry["change"] == UNCHANGED
    assert only(before)["event_date"] == only(after)["event_date"] == "2026-12-01"


# --- cancellation vs disappearance ---------------------------------------


def test_explicit_cancellation_comes_only_from_revision():
    revision, _, after = both([record()], [record(status="CANCELLED")])
    entry = only(revision)
    assert entry["change"] == CANCELLED
    assert revision["counts"][CANCELLED] == 1
    # Proximity has no cancellation contract: it neither drops the event nor
    # labels it, and an unrecognised confirmation stays UNKNOWN.
    a = only(after)
    assert a["status"] == PROX_OK
    assert a["confirmation"] == "UNKNOWN"
    assert "CANCEL" not in text(after)


def test_disappearance_is_not_observed_and_never_cancelled():
    revision, before, after = both([record()], [])
    entry = only(revision)
    assert entry["change"] == NOT_OBSERVED
    assert entry["detail"] == NOT_OBSERVED_NOTE
    assert revision["counts"][CANCELLED] == 0
    assert revision["comparison_status"] == REV_OK
    # Proximity simply has nothing to measure: it does not report a cancellation.
    assert after["status"] == PROX_OK and after["events"] == []
    assert only(before)["status"] == PROX_OK
    assert "CANCEL" not in text(after)


def test_disappearance_and_cancellation_in_one_comparison_stay_separate():
    gone = record("gone")
    cancelled_before = record("cxl")
    revision, _, after = both([gone, cancelled_before], [record("cxl", status="CANCELLED")])
    assert all("event_id" in e for e in revision["events"]), revision["events"]
    changes = {e["event_id"]: e["change"] for e in revision["events"]}
    assert sorted(changes.values()) == sorted([NOT_OBSERVED, CANCELLED])
    assert revision["counts"][CANCELLED] == 1
    assert revision["counts"][NOT_OBSERVED] == 1
    assert len(after["events"]) == 1  # only the explicitly cancelled one is present


def test_reopened_cancellation_is_lifecycle_conflict_not_a_new_schedule():
    revision, _, after = both([record(status="CANCELLED")], [record(status="SCHEDULED")])
    assert only(revision)["change"] == LIFECYCLE_CONFLICT
    assert only(after)["status"] == PROX_OK  # proximity does not resolve lifecycle


# --- postponement / unknown schedule ---------------------------------------


def test_postponed_with_withdrawn_schedule_is_date_missing_in_proximity():
    new = record(status="DELAYED", date_precision="UNKNOWN")
    revision, _, after = both([record()], [new])
    entry = only(revision)
    assert (entry["change"], entry["schedule_direction"]) == (POSTPONED, SCHEDULE_WITHDRAWN)
    a = only(after)
    assert (a["status"], a["unknown_reason"]) == (PROX_UNKNOWN, DATE_MISSING)
    assert a["sessions_until"] is None


def test_month_precision_schedule_is_not_turned_into_a_session_count():
    new = record(date_precision="MONTH", scheduled_month="2026-12")
    revision, _, after = both([record()], [new])
    assert only(revision)["change"] == SCHEDULE_CHANGED
    a = only(after)
    assert a["unknown_reason"] == DATE_MISSING
    assert a["sessions_until"] is None


# --- calendar unknown -------------------------------------------------------


@pytest.mark.parametrize(
    "calendar",
    [
        None,
        {"coverage_start": "2026-11-20", "coverage_end": "2026-12-04"},
        {"coverage_start": "2026-12-04", "coverage_end": "2026-11-20", "sessions": []},
        {"coverage_start": "2026-11-20", "coverage_end": "2026-12-04", "sessions": ["2026-11-24", "2026-11-24"]},
    ],
)
def test_invalid_calendar_makes_proximity_unknown_while_revision_is_unaffected(calendar):
    new = record(date_precision="DATE", scheduled_date="2026-12-04")
    revision, before, after = both([record()], [new], calendar=calendar)
    assert revision["comparison_status"] == REV_OK
    assert only(revision)["schedule_direction"] == LATER
    for result in (before, after):
        assert result["status"] == PROX_UNKNOWN
        assert result["unknown_reason"] == CALENDAR_INVALID
        assert all(e["sessions_until"] is None for e in result["events"])


def test_reschedule_beyond_calendar_coverage_is_unknown_not_far_away():
    new = record(date_precision="DATE", scheduled_date="2026-12-05")  # one day past coverage_end
    revision, before, after = both([record()], [new])
    assert only(revision)["schedule_direction"] == LATER
    assert only(before)["status"] == PROX_OK
    a = only(after)
    assert (a["status"], a["unknown_reason"]) == (PROX_UNKNOWN, OUTSIDE_CALENDAR_COVERAGE)
    assert a["sessions_until"] is None


def test_reschedule_onto_coverage_end_boundary_is_counted():
    new = record(date_precision="DATE", scheduled_date="2026-12-04")
    _, _, after = both([record()], [new])
    a = only(after)
    assert a["status"] == PROX_OK
    assert a["sessions_until"] == 4


# --- contradiction ----------------------------------------------------------


def test_duplicate_identity_in_after_snapshot_is_conflict_not_change():
    a1 = record(date_precision="DATE", scheduled_date="2026-12-02")
    a2 = record(date_precision="DATE", scheduled_date="2026-12-04")
    revision, _, after = both([record()], [a1, a2])
    entry = only(revision)
    assert entry["change"] == ID_CONFLICT
    assert revision["comparison_status"] == REV_PARTIAL
    assert revision["counts"][SCHEDULE_CHANGED] == 0
    # Proximity has no identity: it reports both dates independently, which is
    # why identity resolution must come from the revision result.
    assert sorted(e["sessions_until"] for e in after["events"]) == [3, 4]


def test_disagreeing_date_fields_in_proximity_are_conflict():
    proximity = compute_event_proximity(
        as_of=AS_OF,
        calendar=CALENDAR,
        events=[{"title": "合成決算 q3", "date": "2026-12-01", "scheduled_at": "2026-12-02T09:00:00+09:00"}],
    )
    e = only(proximity)
    assert (e["status"], e["unknown_reason"]) == (PROX_UNKNOWN, DATE_CONFLICT)
    assert e["sessions_until"] is None


def test_unverified_after_snapshot_makes_revision_unknown_without_cancellation():
    revision = compare_event_schedules(
        snap([record()], as_of=BEFORE_AS_OF),
        {"as_of": AFTER_AS_OF, "verification": "UNVERIFIED", "events": []},
    )
    assert revision["comparison_status"] == REV_UNKNOWN
    assert revision["events"] == []
    assert revision["counts"][CANCELLED] == 0
    assert revision["counts"][NOT_OBSERVED] == 0


# --- purity -----------------------------------------------------------------


def test_inputs_are_not_mutated_and_outputs_are_display_only():
    before = [record()]
    after = [record(status="CANCELLED")]
    calendar = copy.deepcopy(CALENDAR)
    snapshot = (copy.deepcopy(before), copy.deepcopy(after), copy.deepcopy(calendar))
    revision, prox_before, prox_after = both(before, after, calendar=calendar)
    assert (before, after, calendar) == snapshot
    for result in (revision, prox_before, prox_after):
        assert result["display_only"] is True
        lowered = text(result).lower()
        for word in ("buy", "sell", "avoid", "signal", "threshold"):
            assert word not in lowered
