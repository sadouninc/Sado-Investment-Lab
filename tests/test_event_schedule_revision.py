from __future__ import annotations

import copy
import dataclasses
import unittest

from scripts.catalyst_calendar import EventRecord, deterministic_event_id
from scripts.event_schedule_revision import (
    ADDED,
    ADDED_WITH_INVALID_NOTE,
    INCOMPARABLE,
    _direction,
    CANCELLED,
    CHANGES,
    EARLIER,
    EVENT_INVALID,
    ID_CONFLICT,
    LATER,
    LIFECYCLE_CONFLICT,
    NARROWED,
    NOT_OBSERVED,
    NOT_OBSERVED_NOTE,
    NOT_OBSERVED_WITH_INVALID_NOTE,
    OVERLAPPING,
    POSTPONED,
    SAME,
    SCHEDULE_CHANGED,
    SCHEDULE_SPECIFIED,
    SCHEDULE_WITHDRAWN,
    SNAPSHOT_INVALID,
    SNAPSHOT_ORDER_INVALID,
    SNAPSHOT_UNVERIFIED,
    STATUS_CHANGED,
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNKNOWN,
    UNCHANGED,
    UNVERIFIED_NOTE,
    UNVERIFIED_RECORD,
    WIDENED,
    compare_event_schedules,
)


def event(key: str = "fy2026q3", *, status: str = "SCHEDULED", **schedule) -> dict:
    """Synthetic canonical EventRecord mapping (no real company data)."""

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


def snapshot(events: list, *, as_of: str = "2026-11-28T09:00:00+09:00", verification: str = "VERIFIED") -> dict:
    return {"as_of": as_of, "verification": verification, "events": events}


def later(events: list, **kwargs) -> dict:
    kwargs.setdefault("as_of", "2026-11-29T09:00:00+09:00")
    return snapshot(events, **kwargs)


def eid(key: str = "fy2026q3") -> str:
    return deterministic_event_id(entity_type="COMPANY", entity_id="SYNTH-0001", event_type="EARNINGS", event_key=key)


class CompareEventSchedulesTest(unittest.TestCase):
    def only(self, result: dict) -> dict:
        self.assertEqual(1, len(result["events"]), result)
        return result["events"][0]

    # --- normal cases -------------------------------------------------

    def test_unchanged_event(self):
        result = compare_event_schedules(snapshot([event()]), later([event()]))
        self.assertEqual(STATUS_OK, result["comparison_status"])
        entry = self.only(result)
        self.assertEqual(UNCHANGED, entry["change"])
        self.assertEqual(SAME, entry["schedule_direction"])
        self.assertEqual(eid(), entry["event_id"])
        self.assertNotIn("recorded_in_history", entry)
        self.assertTrue(result["display_only"])
        self.assertIn("売買判断の基準ではありません", result["disclaimer"])

    def test_date_moved_later_keeps_identity(self):
        after = event(date_precision="DATE", scheduled_date="2026-12-15")
        entry = self.only(compare_event_schedules(snapshot([event()]), later([after])))
        self.assertEqual(SCHEDULE_CHANGED, entry["change"])
        self.assertEqual(LATER, entry["schedule_direction"])
        self.assertEqual("2026-12-10", entry["before"]["scheduled_date"])
        self.assertEqual("2026-12-15", entry["after"]["scheduled_date"])
        self.assertFalse(entry["recorded_in_history"])

    def test_date_moved_earlier(self):
        after = event(date_precision="DATE", scheduled_date="2026-12-01")
        entry = self.only(compare_event_schedules(snapshot([event()]), later([after])))
        self.assertEqual(EARLIER, entry["schedule_direction"])

    def test_change_recorded_in_source_history(self):
        after = event(date_precision="DATE", scheduled_date="2026-12-15")
        after["schedule_history"] = [
            {
                "date_precision": "DATE",
                "scheduled_date": "2026-12-10",
                "status": "DELAYED",
                "changed_at": "2026-11-28T18:00:00+09:00",
                "reason": "合成: 会社発表",
            }
        ]
        entry = self.only(compare_event_schedules(snapshot([event()]), later([after])))
        # Canonical reschedule_event returns to SCHEDULED; the change is a schedule move.
        self.assertEqual(SCHEDULE_CHANGED, entry["change"])
        self.assertTrue(entry["recorded_in_history"])

    def test_datetime_instants_compared_across_offsets(self):
        before = event(date_precision="DATETIME", scheduled_at="2026-12-10T15:00:00+09:00")
        same = event(date_precision="DATETIME", scheduled_at="2026-12-10T06:00:00Z")
        earlier = event(date_precision="DATETIME", scheduled_at="2026-12-10T05:00:00Z")
        self.assertEqual(UNCHANGED, self.only(compare_event_schedules(snapshot([before]), later([same])))["change"])
        entry = self.only(compare_event_schedules(snapshot([before]), later([earlier])))
        self.assertEqual(EARLIER, entry["schedule_direction"])
        self.assertNotIn("datetime_converted_to_jst", entry)

    def test_month_narrowed_to_date(self):
        before = event(date_precision="MONTH", scheduled_month="2026-12")
        after = event(date_precision="DATE", scheduled_date="2026-12-10")
        entry = self.only(compare_event_schedules(snapshot([before]), later([after])))
        self.assertEqual(SCHEDULE_CHANGED, entry["change"])
        self.assertEqual(NARROWED, entry["schedule_direction"])

    def test_date_widened_to_window(self):
        before = event(date_precision="DATE", scheduled_date="2026-12-10")
        after = event(date_precision="WINDOW", window_start="2026-12-08", window_end="2026-12-12")
        self.assertEqual(WIDENED, self.only(compare_event_schedules(snapshot([before]), later([after])))["schedule_direction"])

    def test_windows_partially_overlapping(self):
        before = event(date_precision="WINDOW", window_start="2026-12-01", window_end="2026-12-10")
        after = event(date_precision="WINDOW", window_start="2026-12-05", window_end="2026-12-15")
        self.assertEqual(OVERLAPPING, self.only(compare_event_schedules(snapshot([before]), later([after])))["schedule_direction"])

    def test_window_boundary_touching_is_overlap_not_move(self):
        before = event(date_precision="WINDOW", window_start="2026-12-01", window_end="2026-12-10")
        after = event(date_precision="WINDOW", window_start="2026-12-10", window_end="2026-12-20")
        self.assertEqual(OVERLAPPING, self.only(compare_event_schedules(snapshot([before]), later([after])))["schedule_direction"])
        next_day = event(date_precision="WINDOW", window_start="2026-12-11", window_end="2026-12-20")
        self.assertEqual(LATER, self.only(compare_event_schedules(snapshot([before]), later([next_day])))["schedule_direction"])

    def test_datetime_against_date_uses_jst_date(self):
        before = event(date_precision="DATE", scheduled_date="2026-12-10")
        # 2026-12-09T16:00Z is 2026-12-10 01:00 JST: same JST date, refined to a time.
        after = event(date_precision="DATETIME", scheduled_at="2026-12-09T16:00:00Z")
        entry = self.only(compare_event_schedules(snapshot([before]), later([after])))
        self.assertEqual(SCHEDULE_CHANGED, entry["change"])
        self.assertEqual(NARROWED, entry["schedule_direction"])
        self.assertTrue(entry["datetime_converted_to_jst"])
        # The reverse relaxes an exact time back to a date.
        relaxed = self.only(compare_event_schedules(snapshot([after]), later([before])))
        self.assertEqual(WIDENED, relaxed["schedule_direction"])

    def test_datetime_crossing_jst_midnight_is_later(self):
        before = event(date_precision="DATE", scheduled_date="2026-12-10")
        # 2026-12-10T16:00Z is 2026-12-11 01:00 JST.
        after = event(date_precision="DATETIME", scheduled_at="2026-12-10T16:00:00Z")
        entry = self.only(compare_event_schedules(snapshot([before]), later([after])))
        self.assertEqual(LATER, entry["schedule_direction"])
        self.assertTrue(entry["datetime_converted_to_jst"])

    def test_jst_conversion_across_year_boundary(self):
        new_year = event(date_precision="DATE", scheduled_date="2027-01-01")
        # 2026-12-31T15:00Z is 2027-01-01 00:00 JST; 14:59Z is still 2026-12-31 JST.
        midnight = event(date_precision="DATETIME", scheduled_at="2026-12-31T15:00:00Z")
        before_midnight = event(date_precision="DATETIME", scheduled_at="2026-12-31T14:59:00Z")
        self.assertEqual(NARROWED, self.only(compare_event_schedules(snapshot([new_year]), later([midnight])))["schedule_direction"])
        self.assertEqual(EARLIER, self.only(compare_event_schedules(snapshot([new_year]), later([before_midnight])))["schedule_direction"])
        december = event(date_precision="MONTH", scheduled_month="2026-12")
        self.assertEqual(LATER, self.only(compare_event_schedules(snapshot([december]), later([midnight])))["schedule_direction"])
        self.assertEqual(NARROWED, self.only(compare_event_schedules(snapshot([december]), later([before_midnight])))["schedule_direction"])
        window = event(date_precision="WINDOW", window_start="2026-12-29", window_end="2027-01-04")
        self.assertEqual(NARROWED, self.only(compare_event_schedules(snapshot([window]), later([midnight])))["schedule_direction"])

    def test_one_day_window_equals_date_is_representation_only(self):
        before = event(date_precision="DATE", scheduled_date="2026-12-10")
        after = event(date_precision="WINDOW", window_start="2026-12-10", window_end="2026-12-10")
        entry = self.only(compare_event_schedules(snapshot([before]), later([after])))
        self.assertEqual(SAME, entry["schedule_direction"])
        self.assertEqual(UNCHANGED, entry["change"])

    def test_unknown_schedule_specified_and_withdrawn(self):
        unknown = event(date_precision="UNKNOWN")
        known = event(date_precision="DATE", scheduled_date="2026-12-10")
        specified = self.only(compare_event_schedules(snapshot([unknown]), later([known])))
        self.assertEqual(SCHEDULE_CHANGED, specified["change"])
        self.assertEqual(SCHEDULE_SPECIFIED, specified["schedule_direction"])
        withdrawn = self.only(compare_event_schedules(snapshot([known]), later([unknown])))
        self.assertEqual(SCHEDULE_CHANGED, withdrawn["change"])
        self.assertEqual(SCHEDULE_WITHDRAWN, withdrawn["schedule_direction"])

    def test_explicit_delayed_is_postponed(self):
        after = event(status="DELAYED")
        self.assertEqual(POSTPONED, self.only(compare_event_schedules(snapshot([event()]), later([after])))["change"])

    def test_explicit_cancelled_is_cancelled(self):
        after = event(status="CANCELLED")
        entry = self.only(compare_event_schedules(snapshot([event()]), later([after])))
        self.assertEqual(CANCELLED, entry["change"])
        self.assertEqual("CANCELLED", entry["after"]["status"])

    def test_cancellation_with_date_change_is_still_cancellation(self):
        after = event(status="CANCELLED", date_precision="UNKNOWN")
        entry = self.only(compare_event_schedules(snapshot([event()]), later([after])))
        self.assertEqual(CANCELLED, entry["change"])
        self.assertEqual(SCHEDULE_WITHDRAWN, entry["schedule_direction"])

    def test_other_status_change(self):
        entry = self.only(compare_event_schedules(snapshot([event()]), later([event(status="OCCURRED")])))
        self.assertEqual(STATUS_CHANGED, entry["change"])
        handled = self.only(
            compare_event_schedules(snapshot([event(status="OCCURRED")]), later([event(status="HANDLED")]))
        )
        self.assertEqual(STATUS_CHANGED, handled["change"])

    def test_added_event(self):
        result = compare_event_schedules(snapshot([]), later([event()]))
        self.assertEqual(STATUS_OK, result["comparison_status"])
        entry = self.only(result)
        self.assertEqual(ADDED, entry["change"])
        self.assertIsNone(entry["before"])

    # --- missing / absence -------------------------------------------

    def test_missing_event_is_not_inferred_cancelled(self):
        result = compare_event_schedules(snapshot([event()]), later([]))
        entry = self.only(result)
        self.assertEqual(NOT_OBSERVED, entry["change"])
        self.assertIsNone(entry["after"])
        self.assertEqual(NOT_OBSERVED_NOTE, entry["detail"])
        self.assertEqual(0, result["counts"][CANCELLED])
        self.assertEqual(STATUS_OK, result["comparison_status"])

    def test_missing_event_with_invalid_after_records_is_explained(self):
        broken = event()
        broken["event_type"] = "NOT_A_TYPE"
        result = compare_event_schedules(snapshot([event()]), later([broken]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        entry = self.only(result)
        self.assertEqual(NOT_OBSERVED, entry["change"])
        self.assertEqual(NOT_OBSERVED_WITH_INVALID_NOTE, entry["detail"])
        self.assertEqual([("after", 0, EVENT_INVALID)], [(p["snapshot"], p["index"], p["problem"]) for p in result["problems"]])

    # --- contradictions ----------------------------------------------

    def test_reopened_cancelled_event_is_conflict(self):
        entry = self.only(
            compare_event_schedules(snapshot([event(status="CANCELLED")]), later([event(status="SCHEDULED")]))
        )
        self.assertEqual(LIFECYCLE_CONFLICT, entry["change"])

    def test_handled_back_to_occurred_is_conflict(self):
        entry = self.only(
            compare_event_schedules(snapshot([event(status="HANDLED")]), later([event(status="OCCURRED")]))
        )
        self.assertEqual(LIFECYCLE_CONFLICT, entry["change"])

    def test_occurred_event_with_moved_date_is_conflict(self):
        after = event(status="OCCURRED", date_precision="DATE", scheduled_date="2026-12-11")
        entry = self.only(compare_event_schedules(snapshot([event(status="OCCURRED")]), later([after])))
        self.assertEqual(LIFECYCLE_CONFLICT, entry["change"])
        self.assertEqual(LATER, entry["schedule_direction"])

    def test_duplicate_identity_is_conflict_and_not_compared(self):
        moved = event(date_precision="DATE", scheduled_date="2026-12-11")
        result = compare_event_schedules(snapshot([event()]), later([event(), moved]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        entry = self.only(result)
        self.assertEqual(ID_CONFLICT, entry["change"])
        self.assertEqual(["after"], entry["duplicated_in"])

    def test_triplicate_identity_reported_once(self):
        result = compare_event_schedules(snapshot([event(), event(), event()]), later([event()]))
        entry = self.only(result)
        self.assertEqual(ID_CONFLICT, entry["change"])
        self.assertEqual(["before"], entry["duplicated_in"])

    def test_supplied_event_id_must_match_identity(self):
        forged = event()
        forged["event_id"] = "event:000000000000000000000000"
        result = compare_event_schedules(snapshot([event()]), later([forged]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        self.assertEqual(EVENT_INVALID, result["problems"][0]["problem"])
        # The invalid record is still identifiable as the same event, so the
        # event is unconfirmed rather than NOT_OBSERVED.
        self.assertEqual(eid(), result["problems"][0]["event_id"])
        entry = self.only(result)
        self.assertEqual(UNVERIFIED_RECORD, entry["change"])
        self.assertEqual(["after"], entry["invalid_in"])

    # --- identifiable invalid records (review 6102821632) --------------

    def test_valid_and_invalid_record_with_same_id_is_conflict(self):
        broken = event(date_precision="DATE", scheduled_date="2026-12-11")
        broken["authority"] = "NOT_AN_AUTHORITY"
        result = compare_event_schedules(snapshot([event()]), later([event(), broken]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        entry = self.only(result)
        self.assertEqual(ID_CONFLICT, entry["change"])
        self.assertEqual(["after"], entry["duplicated_in"])
        self.assertEqual(["after"], entry["invalid_in"])
        self.assertEqual(0, result["counts"][UNCHANGED])

    def test_conflict_in_before_snapshot_too(self):
        broken = event()
        broken["status"] = "NOT_A_STATUS"
        entry = self.only(compare_event_schedules(snapshot([broken, event()]), later([event()])))
        self.assertEqual(ID_CONFLICT, entry["change"])
        self.assertEqual(["before"], entry["duplicated_in"])

    def test_invalid_before_then_valid_after_is_not_confirmed_added(self):
        broken = event()
        broken["title"] = None
        result = compare_event_schedules(snapshot([broken]), later([event()]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        entry = self.only(result)
        self.assertEqual(UNVERIFIED_RECORD, entry["change"])
        self.assertEqual(["before"], entry["invalid_in"])
        self.assertIsNone(entry["before"])
        self.assertEqual("2026-12-10", entry["after"]["scheduled_date"])
        self.assertEqual(UNVERIFIED_NOTE, entry["detail"])
        self.assertEqual(0, result["counts"][ADDED])

    def test_valid_before_then_invalid_after_is_not_observed_or_cancelled(self):
        broken = event(status="CANCELLED")
        broken["expected_review"] = "not-an-array"
        result = compare_event_schedules(snapshot([event()]), later([broken]))
        entry = self.only(result)
        self.assertEqual(UNVERIFIED_RECORD, entry["change"])
        self.assertEqual(0, result["counts"][NOT_OBSERVED])
        self.assertEqual(0, result["counts"][CANCELLED])

    def test_identity_falls_back_to_supplied_event_id(self):
        broken = {"event_id": eid(), "event_type": "NOT_A_TYPE"}
        entry = self.only(compare_event_schedules(snapshot([event()]), later([broken])))
        self.assertEqual(UNVERIFIED_RECORD, entry["change"])
        self.assertEqual(eid(), entry["event_id"])

    def test_unidentifiable_invalid_record_does_not_create_entries(self):
        result = compare_event_schedules(snapshot([]), later([{"title": "x"}]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        self.assertEqual([], result["events"])
        self.assertNotIn("event_id", result["problems"][0])

    def test_malformed_records_reported_without_crash(self):
        bad_history = event()
        bad_history["schedule_history"] = ["not-a-mapping"]
        bad_refs = event("other")
        bad_refs["related_refs"] = None
        result = compare_event_schedules(snapshot([]), later(["text", 7, None, bad_history, bad_refs]))
        self.assertEqual(STATUS_PARTIAL, result["comparison_status"])
        self.assertEqual([0, 1, 2, 3, 4], [p["index"] for p in result["problems"]])
        # Identifiable invalid records are unconfirmed, never ADDED.
        self.assertEqual([UNVERIFIED_RECORD, UNVERIFIED_RECORD], [e["change"] for e in result["events"]])
        self.assertEqual(0, result["counts"][ADDED])

    # --- snapshot-level fail-closed ----------------------------------

    def test_unverified_snapshot_is_unknown(self):
        result = compare_event_schedules(snapshot([event()]), later([event()], verification="DRAFT"))
        self.assertEqual(STATUS_UNKNOWN, result["comparison_status"])
        self.assertEqual([SNAPSHOT_UNVERIFIED], [p["problem"] for p in result["problems"]])
        self.assertEqual([], result["events"])
        self.assertEqual({change: 0 for change in CHANGES}, result["counts"])

    def test_naive_or_missing_as_of_is_unknown(self):
        naive = compare_event_schedules(snapshot([], as_of="2026-11-28T09:00:00"), later([]))
        self.assertEqual(STATUS_UNKNOWN, naive["comparison_status"])
        self.assertEqual(SNAPSHOT_INVALID, naive["problems"][0]["problem"])
        missing = snapshot([])
        del missing["as_of"]
        self.assertEqual(STATUS_UNKNOWN, compare_event_schedules(missing, later([]))["comparison_status"])

    def test_after_not_later_than_before_is_unknown(self):
        same_time = compare_event_schedules(snapshot([]), snapshot([]))
        self.assertEqual(STATUS_UNKNOWN, same_time["comparison_status"])
        self.assertEqual(SNAPSHOT_ORDER_INVALID, same_time["problems"][0]["problem"])
        reversed_ = compare_event_schedules(later([]), snapshot([]))
        self.assertEqual(SNAPSHOT_ORDER_INVALID, reversed_["problems"][0]["problem"])

    def test_non_mapping_snapshot_and_events_type(self):
        self.assertEqual(STATUS_UNKNOWN, compare_event_schedules(None, later([]))["comparison_status"])
        bad_events = later([])
        bad_events["events"] = {"a": 1}
        result = compare_event_schedules(snapshot([]), bad_events)
        self.assertEqual(STATUS_UNKNOWN, result["comparison_status"])
        self.assertEqual(SNAPSHOT_INVALID, result["problems"][0]["problem"])

    def test_unparseable_schedule_never_guesses_direction(self):
        # EventRecord validation normally prevents this; guard the invariant directly.
        good = EventRecord.from_mapping(event(date_precision="DATETIME", scheduled_at="2026-12-10T15:00:00+09:00"))
        broken = dataclasses.replace(good, scheduled_at="not-a-datetime")
        self.assertEqual((INCOMPARABLE, False), _direction(good, broken))
        self.assertEqual((INCOMPARABLE, False), _direction(broken, good))
        dated = EventRecord.from_mapping(event())
        self.assertEqual((INCOMPARABLE, False), _direction(dated, broken))

    # --- unconvertible datetimes (year edges) ------------------------

    def test_unconvertible_datetime_vs_date_is_incomparable(self):
        edge = event(date_precision="DATETIME", scheduled_at="9999-12-31T23:59:59Z")
        dated = event(date_precision="DATE", scheduled_date="9999-12-31")
        for before_event, after_event in ((dated, edge), (edge, dated)):
            result = compare_event_schedules(snapshot([before_event]), later([after_event]))
            entry = self.only(result)
            self.assertEqual(INCOMPARABLE, entry["schedule_direction"])
            self.assertEqual(SCHEDULE_CHANGED, entry["change"])
            self.assertNotIn("datetime_converted_to_jst", entry)

    def test_unconvertible_datetime_pair_is_incomparable(self):
        low = event(date_precision="DATETIME", scheduled_at="0001-01-01T00:00:00+09:00")
        high = event(date_precision="DATETIME", scheduled_at="9999-12-31T23:59:59Z")
        entry = self.only(compare_event_schedules(snapshot([low]), later([high])))
        self.assertEqual(INCOMPARABLE, entry["schedule_direction"])

    def test_unconvertible_as_of_is_unknown(self):
        result = compare_event_schedules(
            snapshot([event()]), later([event()], as_of="9999-12-31T23:59:59Z")
        )
        self.assertEqual(STATUS_UNKNOWN, result["comparison_status"])
        self.assertEqual(SNAPSHOT_INVALID, result["problems"][0]["problem"])

    def test_added_after_unidentifiable_before_invalid_is_observed_only(self):
        before = snapshot([{"title": "識別できない不正行"}])
        after = later([event()])
        entry = self.only(compare_event_schedules(before, after))
        self.assertEqual(ADDED, entry["change"])
        self.assertEqual(ADDED_WITH_INVALID_NOTE, entry["detail"])
        clean = self.only(compare_event_schedules(snapshot([]), after))
        self.assertNotIn("detail", clean)

    # --- contract properties -----------------------------------------

    def test_inputs_not_mutated_and_output_deterministic(self):
        before = snapshot([event("b"), event("a")])
        after = later([event("a", status="DELAYED"), event("c")])
        frozen = (copy.deepcopy(before), copy.deepcopy(after))
        first = compare_event_schedules(before, after)
        second = compare_event_schedules(before, after)
        self.assertEqual((before, after), frozen)
        self.assertEqual(first, second)
        self.assertEqual(sorted(e["event_id"] for e in first["events"]), [e["event_id"] for e in first["events"]])
        self.assertEqual(1, first["counts"][POSTPONED])
        self.assertEqual(1, first["counts"][NOT_OBSERVED])
        self.assertEqual(1, first["counts"][ADDED])

    def test_no_trade_signal_fields(self):
        result = compare_event_schedules(snapshot([event()]), later([event(status="CANCELLED")]))
        flat = repr(result).lower()
        for forbidden in ("buy", "sell", "signal", "threshold", "avoid"):
            self.assertNotIn(forbidden, flat)


if __name__ == "__main__":
    unittest.main()
