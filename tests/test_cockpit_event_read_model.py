"""Regression tests for the Morning Cockpit event read model (Issue #1115).

Synthetic fixtures only. Inputs are produced by the merged #1047 / #1068
functions so the read model is exercised against their real output shapes.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

import pytest

from scripts.catalyst_calendar import deterministic_event_id
from scripts.cockpit_event_read_model import (
    AS_OF_MISMATCH,
    CANCELLED_EXPLICIT,
    DATE_MISMATCH,
    EVENT_IDS_INVALID,
    EVENT_IDS_LENGTH_MISMATCH,
    IDENTITY_CONFLICT,
    IDENTITY_UNKNOWN,
    NOT_OBSERVED,
    NOT_OBSERVED_NOTE,
    PROXIMITY_INVALID,
    PROXIMITY_NOT_MATCHED,
    PROXIMITY_ROW_INVALID,
    PROXIMITY_ROW_UNKNOWN,
    PROXIMITY_UNKNOWN,
    SCHEDULE_COMPARISON_UNKNOWN,
    SCHEDULE_CONFIRMED,
    SCHEDULE_CONFLICT,
    SCHEDULE_INVALID,
    SCHEDULE_NOT_MATCHED,
    SCHEDULE_ROW_INVALID,
    SCHEDULE_UNCONFIRMED,
    SCHEDULE_UNKNOWN,
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNKNOWN,
    build_cockpit_event_read_model,
)
from scripts.event_proximity_context import compute_event_proximity
from scripts.event_schedule_revision import compare_event_schedules

AS_OF = "2026-11-30"
START = date(2026, 11, 23)
SESSIONS = [
    (START + timedelta(days=n)).isoformat()
    for n in range(0, 30)
    if (START + timedelta(days=n)).weekday() < 5
]
CALENDAR = {"coverage_start": "2026-11-23", "coverage_end": "2026-12-22", "sessions": SESSIONS}
BEFORE_AS_OF = "2026-11-29T09:00:00+09:00"
AFTER_AS_OF = "2026-11-30T08:00:00+09:00"


def record(key: str, *, status: str = "SCHEDULED", **schedule) -> dict:
    if not schedule:
        schedule = {"date_precision": "DATE", "scheduled_date": "2026-12-10"}
    return {
        "event_key": key,
        "event_type": "EARNINGS",
        "entity_type": "COMPANY",
        "entity_id": "SYNTH-0001",
        "title": f"合成決算 {key}",
        "authority": "PRIMARY",
        "status": status,
        **schedule,
    }


def eid(key: str) -> str:
    return deterministic_event_id(
        entity_type="COMPANY", entity_id="SYNTH-0001", event_type="EARNINGS", event_key=key
    )


def snap(events, *, as_of=AFTER_AS_OF):
    return {"as_of": as_of, "verification": "VERIFIED", "events": events}


def schedule(before, after, *, after_as_of=AFTER_AS_OF):
    return compare_event_schedules(snap(before, as_of=BEFORE_AS_OF), snap(after, as_of=after_as_of))


def prox(events, *, as_of=AS_OF):
    return compute_event_proximity(as_of=as_of, calendar=CALENDAR, events=events)


def pevent(key: str, day: str = "2026-12-10", confirmation: str = "CONFIRMED") -> dict:
    return {"title": f"合成決算 {key}", "date": day, "confirmation": confirmation}


def build(proximity, revision, ids):
    return build_cockpit_event_read_model(proximity=proximity, schedule_revision=revision, event_ids=ids)


def only(result):
    assert len(result["rows"]) == 1, result
    return result["rows"][0]


# --- normal --------------------------------------------------------------


def test_unchanged_confirmed_event_shows_sessions():
    result = build(prox([pevent("a")]), schedule([record("a")], [record("a")]), [eid("a")])
    assert result["status"] == STATUS_OK
    assert result["as_of"] == AS_OF
    assert result["display_only"] is True and result["recomputed"] is False
    row = only(result)
    assert row["status"] == STATUS_OK
    assert row["display_state"] == SCHEDULE_CONFIRMED
    assert row["schedule_change"] == "UNCHANGED"
    assert row["event_date"] == row["schedule_date"] == "2026-12-10"
    assert row["timing"] == "FUTURE"
    assert row["sessions_until"] == 8  # 12/1-12/10 weekdays from the supplied calendar
    assert row["sessions_since"] is None
    assert row["reasons"] == []
    assert result["counts"][SCHEDULE_CONFIRMED] == 1


def test_rescheduled_event_keeps_identity_and_matches_new_date():
    before = [record("a")]
    after = [record("a", date_precision="DATE", scheduled_date="2026-12-15")]
    row = only(build(prox([pevent("a", "2026-12-15")]), schedule(before, after), [eid("a")]))
    assert row["status"] == STATUS_OK
    assert row["schedule_change"] == "SCHEDULE_CHANGED"
    assert row["schedule_direction"] == "LATER"
    assert row["sessions_until"] == 11


def test_datetime_schedule_is_compared_as_jst_date():
    after = [record("a", date_precision="DATETIME", scheduled_at="2026-12-09T16:00:00Z")]
    before = [record("a", date_precision="DATETIME", scheduled_at="2026-12-09T16:00:00Z")]
    row = only(build(prox([pevent("a", "2026-12-10")]), schedule(before, after), [eid("a")]))
    assert row["schedule_date"] == "2026-12-10"
    assert row["status"] == STATUS_OK


def test_today_and_past_events():
    before = [record("t", scheduled_date="2026-11-30", date_precision="DATE"),
              record("p", status="OCCURRED", scheduled_date="2026-11-25", date_precision="DATE")]
    result = build(
        prox([pevent("t", "2026-11-30"), pevent("p", "2026-11-25")]),
        schedule(before, copy.deepcopy(before)),
        [eid("t"), eid("p")],
    )
    today, past = result["rows"]
    assert today["timing"] == "TODAY" and today["sessions_until"] == 0 and today["sessions_since"] == 0
    assert past["timing"] == "PAST" and past["sessions_since"] == 3 and past["sessions_until"] is None
    assert result["status"] == STATUS_OK


# --- disappearance / cancellation / unconfirmed ----------------------------


def test_not_observed_is_never_cancelled_and_numbers_withheld():
    result = build(prox([pevent("a")]), schedule([record("a")], []), [eid("a")])
    row = only(result)
    assert row["schedule_change"] == "NOT_OBSERVED"
    assert row["display_state"] == SCHEDULE_UNKNOWN
    assert row["display_state"] != CANCELLED_EXPLICIT
    assert NOT_OBSERVED in row["reasons"]
    assert row["note"] == NOT_OBSERVED_NOTE
    assert row["sessions_until"] is None and row["event_date"] is None
    assert result["status"] == STATUS_PARTIAL


def test_explicit_cancellation_has_no_countdown():
    after = [record("a", status="CANCELLED")]
    result = build(prox([pevent("a")]), schedule([record("a")], after), [eid("a")])
    row = only(result)
    assert row["display_state"] == CANCELLED_EXPLICIT
    assert row["status"] == STATUS_OK
    assert row["sessions_until"] is None and row["calendar_days"] is None


@pytest.mark.parametrize(
    "after",
    [
        record("a", status="DELAYED"),
        record("a", status="DISCOVERED"),
        record("a", status="UNKNOWN"),
        record("a", date_precision="MONTH", scheduled_month="2026-12"),
        record("a", date_precision="WINDOW", window_start="2026-12-08", window_end="2026-12-12"),
        record("a", date_precision="UNKNOWN"),
    ],
)
def test_unconfirmed_schedule_is_unknown(after):
    row = only(build(prox([pevent("a")]), schedule([record("a")], [after]), [eid("a")]))
    assert row["status"] == STATUS_UNKNOWN
    assert row["display_state"] == SCHEDULE_UNKNOWN
    assert SCHEDULE_UNCONFIRMED in row["reasons"]
    assert row["sessions_until"] is None


def test_proximity_confirmation_unknown_withholds_numbers():
    row = only(build(prox([pevent("a", confirmation="rumor")]), schedule([record("a")], [record("a")]), [eid("a")]))
    assert SCHEDULE_UNCONFIRMED in row["reasons"]
    assert row["sessions_until"] is None


# --- contradictions --------------------------------------------------------


def test_date_mismatch_between_proximity_and_schedule_quarantines_numbers():
    after = [record("a", date_precision="DATE", scheduled_date="2026-12-15")]
    row = only(build(prox([pevent("a", "2026-12-10")]), schedule([record("a")], after), [eid("a")]))
    assert row["reasons"] == [DATE_MISMATCH]
    assert row["sessions_until"] is None and row["event_date"] is None
    assert row["schedule_date"] == "2026-12-15"


def test_lifecycle_conflict_is_unknown():
    before = [record("a", status="OCCURRED")]
    after = [record("a", status="SCHEDULED")]
    row = only(build(prox([pevent("a")]), schedule(before, after), [eid("a")]))
    assert row["schedule_change"] == "LIFECYCLE_CONFLICT"
    assert SCHEDULE_CONFLICT in row["reasons"]
    assert row["sessions_until"] is None


def test_duplicate_supplied_ids_hide_both_rows():
    result = build(
        prox([pevent("a"), pevent("a", "2026-12-11")]),
        schedule([record("a")], [record("a")]),
        [eid("a"), eid("a")],
    )
    assert [r["reasons"] for r in result["rows"]] == [[IDENTITY_CONFLICT], [IDENTITY_CONFLICT]]
    assert all(r["sessions_until"] is None for r in result["rows"])
    assert result["status"] == STATUS_PARTIAL


def test_duplicate_schedule_entries_are_conflict_not_first_wins():
    revision = schedule([record("a")], [record("a")])
    dup = copy.deepcopy(revision)
    dup["events"].append(copy.deepcopy(dup["events"][0]))
    row = only(build(prox([pevent("a")]), dup, [eid("a")]))
    assert IDENTITY_CONFLICT in row["reasons"]
    assert row["sessions_until"] is None


def test_as_of_mismatch_combines_nothing():
    revision = schedule([record("a")], [record("a")], after_as_of="2026-11-30T23:00:00+00:00")  # 12/01 JST
    result = build(prox([pevent("a")]), revision, [eid("a")])
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == AS_OF_MISMATCH
    assert result["rows"] == []


def test_utc_after_as_of_on_same_jst_date_aligns():
    revision = schedule([record("a")], [record("a")], after_as_of="2026-11-29T23:30:00Z")  # 11/30 08:30 JST
    assert build(prox([pevent("a")]), revision, [eid("a")])["status"] == STATUS_OK


# --- missing ---------------------------------------------------------------


def test_proximity_event_without_schedule_entry():
    row = only(build(prox([pevent("a")]), schedule([], []), [eid("a")]))
    assert row["reasons"] == [SCHEDULE_NOT_MATCHED]
    assert row["sessions_until"] is None


def test_schedule_entry_without_proximity_row_is_listed_without_numbers():
    result = build(prox([]), schedule([record("a")], [record("a", status="CANCELLED")]), [])
    row = only(result)
    assert row["proximity_index"] is None
    assert row["reasons"] == [PROXIMITY_NOT_MATCHED]
    assert row["display_state"] == CANCELLED_EXPLICIT
    result = build(prox([]), schedule([record("b")], [record("b")]), [])
    row = only(result)
    assert row["display_state"] == SCHEDULE_UNKNOWN and row["status"] == STATUS_UNKNOWN


@pytest.mark.parametrize("bad_id", [None, "", " x", 1, b"x", ["x"]])
def test_missing_or_invalid_event_id(bad_id):
    result = build(prox([pevent("a")]), schedule([record("a")], [record("a")]), [bad_id])
    row, unmatched = result["rows"]
    assert IDENTITY_UNKNOWN in row["reasons"]
    assert row["event_id"] is None
    assert row["sessions_until"] is None
    # The schedule entry is never attached by title; it stays unmatched without numbers.
    assert unmatched["event_id"] == eid("a") and unmatched["reasons"] == [PROXIMITY_NOT_MATCHED]
    assert unmatched["sessions_until"] is None
    assert result["status"] == STATUS_PARTIAL


def test_proximity_row_unknown_is_carried():
    proximity = prox([{"title": "合成決算 a", "date": "2026-12-10T09:00:00"}])  # naive → UNKNOWN
    row = only(build(proximity, schedule([record("a")], [record("a")]), [eid("a")]))
    assert PROXIMITY_ROW_UNKNOWN in row["reasons"]
    assert row["sessions_until"] is None


# --- invalid inputs / boundaries --------------------------------------------


@pytest.mark.parametrize("bad", [None, "x", [], {"events": "x"}, {"status": "OK"}])
def test_invalid_proximity_input(bad):
    result = build(bad, schedule([], []), [])
    assert result["status"] == STATUS_UNKNOWN and result["unknown_reason"] == PROXIMITY_INVALID


@pytest.mark.parametrize("bad", [None, 3, {"events": None}])
def test_invalid_schedule_input(bad):
    result = build(prox([]), bad, [])
    assert result["status"] == STATUS_UNKNOWN and result["unknown_reason"] == SCHEDULE_INVALID


def test_upstream_unknown_propagates():
    unknown_prox = compute_event_proximity(as_of="bad", calendar=CALENDAR, events=[])
    assert build(unknown_prox, schedule([], []), [])["unknown_reason"] == PROXIMITY_UNKNOWN
    unverified = compare_event_schedules(snap([], as_of=BEFORE_AS_OF), {"as_of": AFTER_AS_OF, "events": []})
    assert build(prox([]), unverified, [])["unknown_reason"] == SCHEDULE_COMPARISON_UNKNOWN


@pytest.mark.parametrize("after_as_of", ["9999-12-31T23:59:59-23:59", "2026-11-30", 10**400, None])
def test_unplaceable_after_as_of_is_unknown(after_as_of):
    revision = schedule([], [])
    assert "after_as_of" in revision  # #1068 の公開キーを上書きしていることを確認
    revision["after_as_of"] = after_as_of
    result = build(prox([]), revision, [])
    assert result["unknown_reason"] == SCHEDULE_COMPARISON_UNKNOWN


@pytest.mark.parametrize("ids", ["ab", b"ab", {"0": "x"}, None, 5])
def test_event_ids_must_be_a_sequence(ids):
    assert build(prox([]), schedule([], []), ids)["unknown_reason"] == EVENT_IDS_INVALID


def test_event_ids_generator_consumed_once_and_length_checked():
    result = build(prox([pevent("a")]), schedule([record("a")], [record("a")]), (x for x in [eid("a")]))
    assert result["status"] == STATUS_OK
    assert build(prox([pevent("a")]), schedule([], []), [])["unknown_reason"] == EVENT_IDS_LENGTH_MISMATCH


@pytest.mark.parametrize(
    "field,value",
    [
        ("sessions_until", 10**400),
        ("sessions_until", True),
        ("sessions_until", float("nan")),
        ("sessions_until", -1),
        ("calendar_days", float("inf")),
        ("calendar_days", 10**400),
        ("index", True),
        ("index", 7),
        ("event_date", "2026-02-30"),
        ("timing", "SOON"),
        ("sessions_since", 2),
    ],
)
def test_tampered_proximity_row_is_quarantined_not_crashing(field, value):
    proximity = prox([pevent("a")])
    proximity["events"][0][field] = value
    row = only(build(proximity, schedule([record("a")], [record("a")]), [eid("a")]))
    assert PROXIMITY_ROW_INVALID in row["reasons"]
    assert row["sessions_until"] is None and row["status"] == STATUS_UNKNOWN


def test_malformed_schedule_entries_make_result_partial():
    revision = schedule([record("a")], [record("a")])
    revision["events"].extend([None, {"event_id": 5, "change": "UNCHANGED"}, {"event_id": "x", "change": "WHAT"}])
    result = build(prox([pevent("a")]), revision, [eid("a")])
    assert result["status"] == STATUS_PARTIAL
    assert result["schedule_entries_invalid"] == 3
    # 不正な日程エントリは行にならない。残るのは正常なイベント "a" の1行だけ。
    row = only(result)
    assert row["event_id"] == eid("a")
    assert row["status"] == STATUS_OK


def test_usable_change_with_broken_after_view():
    revision = schedule([record("a")], [record("a")])
    revision["events"][0]["after"] = {"status": "SCHEDULED", "date_precision": "DATE", "scheduled_date": "bad"}
    row = only(build(prox([pevent("a")]), revision, [eid("a")]))
    assert SCHEDULE_ROW_INVALID in row["reasons"]


def test_rows_order_is_deterministic_and_inputs_not_mutated():
    proximity = prox([pevent("b", "2026-12-11"), pevent("a")])
    revision = schedule([record("a"), record("b", scheduled_date="2026-12-11", date_precision="DATE"),
                         record("c")], [record("a"), record("b", scheduled_date="2026-12-11", date_precision="DATE")])
    snapshot = copy.deepcopy((proximity, revision))
    first = build(proximity, revision, [eid("b"), eid("a")])
    second = build(proximity, revision, [eid("b"), eid("a")])
    assert first == second
    assert [r["proximity_index"] for r in first["rows"]] == [0, 1, None]
    assert first["rows"][2]["event_id"] == eid("c")
    assert (proximity, revision) == snapshot
