"""#1000: review wait / revision turnaround intervals from synthetic timelines.

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import review_turnaround_metrics as rt  # noqa: E402

H1, H2, H3 = "a" * 40, "b" * 40, "c" * 40


def ev(type_, at, **kw):
    return {"type": type_, "at": at, **kw}


def full_cycle():
    return [
        ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=True),
        ev("ready_for_review", "2026-11-28T10:30:00Z"),
        ev("review", "2026-11-28T11:00:00Z", state="COMMENTED", commit_id=H1, verdict="CHANGES_REQUIRED"),
        ev("push", "2026-11-28T11:20:00Z", head_sha=H2),
        ev("review", "2026-11-28T11:50:00Z", state="COMMENTED", commit_id=H2),
        ev("merged", "2026-11-28T12:10:00Z", head_sha=H2),
    ]


def by_name(result, name):
    return [i for i in result["intervals"] if i["interval"] == name]


class IntervalTests(unittest.TestCase):
    def test_full_cycle_intervals(self):
        result = rt.compute_turnaround(full_cycle())
        self.assertEqual(by_name(result, "ready_to_review")[0]["seconds"], 1800)
        self.assertEqual(by_name(result, "changes_to_revision")[0]["seconds"], 1200)
        self.assertEqual(by_name(result, "revision_to_rereview")[0]["seconds"], 1800)
        self.assertEqual(by_name(result, "merge_wait")[0]["seconds"], 1200)
        self.assertTrue(all(i["status"] == "OK" for i in result["intervals"]))
        self.assertEqual(result["summary"]["ready_to_review"]["median_seconds"], 1800)

    def test_non_draft_open_counts_as_ready(self):
        timeline = [ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
                    ev("review", "2026-11-28T10:10:00Z", state="APPROVED", commit_id=H1)]
        self.assertEqual(by_name(rt.compute_turnaround(timeline), "ready_to_review")[0]["seconds"], 600)

    def test_github_changes_requested_state_also_counts(self):
        timeline = full_cycle()
        timeline[2] = ev("review", "2026-11-28T11:00:00Z", state="CHANGES_REQUESTED", commit_id=H1)
        self.assertEqual(by_name(rt.compute_turnaround(timeline), "changes_to_revision")[0]["status"], "OK")

    def test_multiple_revision_cycles(self):
        timeline = full_cycle()[:-1] + [
            ev("review", "2026-11-28T12:00:00Z", state="COMMENTED", commit_id=H2, verdict="CHANGES_REQUIRED"),
            ev("push", "2026-11-28T12:30:00Z", head_sha=H3),
            ev("review", "2026-11-28T12:40:00Z", state="COMMENTED", commit_id=H3),
            ev("merged", "2026-11-28T13:00:00Z", head_sha=H3),
        ]
        result = rt.compute_turnaround(timeline)
        self.assertEqual([i["seconds"] for i in by_name(result, "changes_to_revision")], [1200, 1800])
        self.assertEqual(result["summary"]["revision_to_rereview"]["total_seconds"], 1800 + 600)


class FailClosedTests(unittest.TestCase):
    def test_missing_events_are_unknown_not_zero(self):
        timeline = full_cycle()[:3]  # change requested, never revised
        result = rt.compute_turnaround(timeline)
        entry = by_name(result, "changes_to_revision")[0]
        self.assertEqual((entry["status"], entry["seconds"]), ("UNKNOWN", None))
        self.assertEqual(by_name(result, "merge_wait"), [])

    def test_review_on_wrong_head_is_unknown(self):
        timeline = full_cycle()
        timeline[4] = ev("review", "2026-11-28T11:50:00Z", state="COMMENTED", commit_id=H1)  # stale head
        result = rt.compute_turnaround(timeline)
        entry = by_name(result, "revision_to_rereview")[0]
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertIn("different head", entry["reason"])
        self.assertEqual(by_name(result, "merge_wait")[0]["status"], "UNKNOWN")

    def test_change_request_on_unobserved_head_is_unknown(self):
        timeline = [ev("ready_for_review", "2026-11-28T10:00:00Z"),
                    ev("review", "2026-11-28T10:10:00Z", state="CHANGES_REQUESTED", commit_id=H1)]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(by_name(result, "ready_to_review")[0]["status"], "UNKNOWN")
        self.assertEqual(by_name(result, "changes_to_revision")[0]["status"], "UNKNOWN")

    def test_malformed_timestamps_and_fields_are_counted_and_dropped(self):
        timeline = full_cycle() + [
            ev("review", "2026-02-30T00:00:00Z", state="APPROVED", commit_id=H2),
            ev("review", "2026-11-28T12:00:00+09:00", state="APPROVED", commit_id=H2),
            ev("review", "2026-11-28T12:00:00Z", state="LGTM", commit_id=H2),
            ev("push", "2026-11-28T12:00:00Z", head_sha="zz"),
            ev("deploy", "2026-11-28T12:00:00Z"), None,
        ]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["event_counts"]["malformed"], 6)
        # A dropped event may have been a head change: nothing stays OK.
        self.assertTrue(result["intervals"])
        self.assertTrue(all(i["status"] == "UNKNOWN" and i["seconds"] is None for i in result["intervals"]))

    def test_identical_events_are_deduplicated(self):
        timeline = full_cycle()
        timeline.insert(3, copy.deepcopy(timeline[2]))
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["event_counts"]["duplicates"], 1)
        self.assertEqual(len(by_name(result, "changes_to_revision")), 1)

    def test_merge_without_review_on_merged_head_is_unknown(self):
        timeline = full_cycle()[:4] + [ev("merged", "2026-11-28T11:30:00Z", head_sha=H2)]
        entry = by_name(rt.compute_turnaround(timeline), "merge_wait")[0]
        self.assertEqual(entry["status"], "UNKNOWN")

    def test_non_list_input_is_safe(self):
        for bad in (None, "x", {"events": []}):
            result = rt.compute_turnaround(bad)
            self.assertEqual(result["event_counts"]["malformed"], 0)
            self.assertEqual([(i["interval"], i["status"]) for i in result["intervals"]],
                             [("ready_to_review", "UNKNOWN")])
            self.assertFalse(result["lifecycle"]["ready_observed"])

    def test_output_json_and_input_not_mutated(self):
        timeline = full_cycle()
        snapshot = copy.deepcopy(timeline)
        json.dumps(rt.compute_turnaround(timeline))
        self.assertEqual(timeline, snapshot)


class ReiAndAmazonQDeltaTests(unittest.TestCase):
    """❤️レイ 6099071680 / Amazon Q 6099057797."""

    def test_unhashable_type_state_and_verdict_do_not_raise(self):
        for bad in ({"type": ["review"], "at": "2026-11-28T10:00:00Z"},
                    ev("review", "2026-11-28T11:00:00Z", state={"s": 1}, commit_id=H1),
                    ev("review", "2026-11-28T11:00:00Z", state="COMMENTED", commit_id=H1, verdict=["x"])):
            result = rt.compute_turnaround(full_cycle() + [bad])
            self.assertEqual(result["event_counts"]["malformed"], 1, bad)

    def test_missing_or_malformed_draft_is_not_ready(self):
        for draft in ("no", None, 0):
            timeline = [{"type": "opened", "at": "2026-11-28T10:00:00Z", "head_sha": H1, "draft": draft},
                        ev("review", "2026-11-28T10:10:00Z", state="APPROVED", commit_id=H1)]
            entry = by_name(rt.compute_turnaround(timeline), "ready_to_review")[0]
            self.assertEqual(entry["status"], "UNKNOWN", draft)

    def test_same_second_push_before_request_is_not_the_revision(self):
        timeline = [
            ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
            ev("push", "2026-11-28T11:00:00Z", head_sha=H2),
            ev("review", "2026-11-28T11:00:00Z", state="CHANGES_REQUESTED", commit_id=H2),
        ]
        entry = by_name(rt.compute_turnaround(timeline), "changes_to_revision")[0]
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertEqual(entry["reason"], "matching event not observed")

    def test_same_second_original_review_is_not_reused_as_rereview(self):
        timeline = [
            ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
            ev("review", "2026-11-28T11:00:00Z", state="CHANGES_REQUESTED", commit_id=H1),
            ev("push", "2026-11-28T11:00:00Z", head_sha=H2),
        ]
        entry = by_name(rt.compute_turnaround(timeline), "revision_to_rereview")[0]
        self.assertEqual((entry["status"], entry["reason"]), ("UNKNOWN", "matching event not observed"))

    def test_rereview_of_superseded_revision_is_unknown(self):
        # Luna/Rei #1014: push A -> push B -> review A must not measure A's re-review.
        timeline = [
            ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
            ev("review", "2026-11-28T10:30:00Z", state="CHANGES_REQUESTED", commit_id=H1),
            ev("push", "2026-11-28T11:00:00Z", head_sha=H2),
            ev("push", "2026-11-28T11:10:00Z", head_sha=H3),
            ev("review", "2026-11-28T11:30:00Z", state="COMMENTED", commit_id=H2),
        ]
        result = rt.compute_turnaround(timeline)
        entries = by_name(result, "revision_to_rereview")
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["head_sha"], H2)
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertIsNone(entry["seconds"])
        self.assertEqual(entry["reason"], "re-review names a head that was not current at that time")

    def test_merge_wait_requires_review_current_at_its_time_and_head_at_merge(self):
        stale = full_cycle()[:4] + [
            ev("review", "2026-11-28T11:10:00Z", state="COMMENTED", commit_id=H2),  # before H2 pushed
            ev("merged", "2026-11-28T12:10:00Z", head_sha=H2),
        ]
        self.assertEqual(by_name(rt.compute_turnaround(stale), "merge_wait")[0]["status"], "UNKNOWN")
        mismatch = full_cycle()[:-1] + [ev("merged", "2026-11-28T12:10:00Z", head_sha=H3)]
        entry = by_name(rt.compute_turnaround(mismatch), "merge_wait")[0]
        self.assertIn("differs from the head observed", entry["reason"])

    def test_multiple_change_requests_answered_by_one_push_count_once(self):
        timeline = full_cycle()
        timeline.insert(3, ev("review", "2026-11-28T11:05:00Z", state="CHANGES_REQUESTED", commit_id=H1))
        result = rt.compute_turnaround(timeline)
        cycles = by_name(result, "changes_to_revision")
        self.assertEqual([c["seconds"] for c in cycles], [1200])  # measured from the first request
        self.assertEqual(len(by_name(result, "revision_to_rereview")), 1)

    def test_lifecycle_terminal_reporting(self):
        self.assertEqual(rt.compute_turnaround(full_cycle())["lifecycle"]["terminal"], "merged")
        closed = full_cycle()[:-1] + [ev("closed", "2026-11-28T12:10:00Z")]
        result = rt.compute_turnaround(closed)
        self.assertEqual(result["lifecycle"]["terminal"], "closed_unmerged")
        self.assertEqual(by_name(result, "merge_wait"), [])
        self.assertEqual(rt.compute_turnaround(full_cycle()[:-1])["lifecycle"]["terminal"], "open")

    def test_unknown_entries_never_carry_seconds(self):
        timeline = full_cycle()[:2] + [ev("review", "2026-11-28T10:20:00Z", state="APPROVED", commit_id=H2)]
        for entry in rt.compute_turnaround(timeline)["intervals"]:
            if entry["status"] == "UNKNOWN":
                self.assertIsNone(entry["seconds"])



class CloseReopenLifecycleTests(unittest.TestCase):
    """#1019: explicit reopen lifecycle, chronological terminal, no duration across closed periods."""

    def base(self):
        return [
            ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
            ev("review", "2026-11-28T10:30:00Z", state="CHANGES_REQUESTED", commit_id=H1),
        ]

    def test_close_reopen_merge_terminal_is_merged_and_valid(self):
        timeline = self.base() + [
            ev("push", "2026-11-28T11:00:00Z", head_sha=H2),
            ev("review", "2026-11-28T11:30:00Z", state="APPROVED", commit_id=H2),
            ev("closed", "2026-11-28T12:00:00Z"),
            ev("reopened", "2026-11-28T13:00:00Z"),
            ev("review", "2026-11-28T13:10:00Z", state="APPROVED", commit_id=H2),
            ev("merged", "2026-11-28T13:20:00Z", head_sha=H2),
        ]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["lifecycle"]["terminal"], "merged")
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["lifecycle"]["close_reopen_events"], 2)
        # intervals entirely before the close stay measurable
        self.assertEqual(by_name(result, "changes_to_revision")[0]["seconds"], 1800)
        self.assertEqual(by_name(result, "revision_to_rereview")[0]["seconds"], 1800)
        # merge_wait uses the post-reopen review, so it does not span the closed period
        self.assertEqual(by_name(result, "merge_wait")[0]["seconds"], 600)

    def test_closed_then_reopened_is_open_not_closed(self):
        timeline = self.base() + [ev("closed", "2026-11-28T11:00:00Z"), ev("reopened", "2026-11-28T12:00:00Z")]
        self.assertEqual(rt.compute_turnaround(timeline)["lifecycle"]["terminal"], "open")

    def test_reopened_then_closed_again_is_closed_unmerged(self):
        timeline = self.base() + [
            ev("closed", "2026-11-28T11:00:00Z"), ev("reopened", "2026-11-28T12:00:00Z"),
            ev("closed", "2026-11-28T13:00:00Z"),
        ]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["lifecycle"]["terminal"], "closed_unmerged")
        self.assertTrue(result["lifecycle"]["valid"])

    def test_interval_spanning_closed_period_is_unknown(self):
        timeline = self.base() + [
            ev("closed", "2026-11-28T11:00:00Z"),
            ev("reopened", "2026-11-28T15:00:00Z"),
            ev("push", "2026-11-28T15:10:00Z", head_sha=H2),
        ]
        entry = by_name(rt.compute_turnaround(timeline), "changes_to_revision")[0]
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertIsNone(entry["seconds"])
        self.assertIn("close/reopen", entry["reason"])

    def test_merge_wait_across_closed_period_is_unknown(self):
        timeline = [
            ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
            ev("review", "2026-11-28T10:30:00Z", state="APPROVED", commit_id=H1),
            ev("closed", "2026-11-28T11:00:00Z"),
            ev("reopened", "2026-11-28T12:00:00Z"),
            ev("merged", "2026-11-28T12:05:00Z", head_sha=H1),
        ]
        entry = by_name(rt.compute_turnaround(timeline), "merge_wait")[0]
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertIn("close/reopen", entry["reason"])

    def test_interval_starting_while_closed_is_unknown(self):
        timeline = [
            ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False),
            ev("closed", "2026-11-28T10:10:00Z"),
            ev("review", "2026-11-28T10:20:00Z", state="CHANGES_REQUESTED", commit_id=H1),
            ev("reopened", "2026-11-28T10:30:00Z"),
            ev("push", "2026-11-28T10:40:00Z", head_sha=H2),
        ]
        entry = by_name(rt.compute_turnaround(timeline), "changes_to_revision")[0]
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertIn("closed", entry["reason"])

    def test_invalid_transitions_make_everything_unknown(self):
        cases = {
            "reopened without a preceding close": [ev("reopened", "2026-11-28T11:00:00Z")],
            "closed while already closed": [ev("closed", "2026-11-28T11:00:00Z"), ev("closed", "2026-11-28T11:05:00Z")],
            "merged while closed": [ev("closed", "2026-11-28T11:00:00Z"),
                                    ev("merged", "2026-11-28T11:05:00Z", head_sha=H1)],
            "after the pull request was merged": [ev("merged", "2026-11-28T11:00:00Z", head_sha=H1),
                                                  ev("reopened", "2026-11-28T11:05:00Z")],
            "opened observed more than once": [ev("opened", "2026-11-28T11:00:00Z", head_sha=H1, draft=False)],
        }
        for expected, tail in cases.items():
            with self.subTest(expected):
                result = rt.compute_turnaround(self.base() + tail)
                self.assertFalse(result["lifecycle"]["valid"])
                self.assertIn(expected, result["lifecycle"]["invalid_reason"])
                self.assertTrue(result["intervals"])
                for entry in result["intervals"]:
                    self.assertEqual(entry["status"], "UNKNOWN")
                    self.assertIsNone(entry["seconds"])
                    self.assertIn("invalid lifecycle transition", entry["reason"])

    def test_push_after_merge_is_invalid(self):
        timeline = full_cycle() + [ev("push", "2026-11-28T12:20:00Z", head_sha=H3)]
        result = rt.compute_turnaround(timeline)
        self.assertFalse(result["lifecycle"]["valid"])
        self.assertTrue(all(e["status"] == "UNKNOWN" for e in result["intervals"]))

    def test_review_after_merge_is_allowed(self):
        timeline = full_cycle() + [ev("review", "2026-11-28T12:30:00Z", state="COMMENTED", commit_id=H2)]
        result = rt.compute_turnaround(timeline)
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(by_name(result, "merge_wait")[0]["status"], "OK")

    def test_duplicate_close_reopen_events_are_counted_once(self):
        close, reopen = ev("closed", "2026-11-28T11:00:00Z"), ev("reopened", "2026-11-28T12:00:00Z")
        timeline = self.base() + [close, dict(close), reopen, dict(reopen)]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["event_counts"]["duplicates"], 2)
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["lifecycle"]["terminal"], "open")

    def test_missing_or_bad_reopen_timestamp_is_malformed(self):
        for bad in ({"type": "reopened"}, {"type": "reopened", "at": "2026-11-28 12:00:00"},
                    {"type": "reopened", "at": "2026-02-30T12:00:00Z"},
                    {"type": "reopened", "at": "2026-11-28T12:00:00Z", "head_sha": "nope"}):
            with self.subTest(bad):
                result = rt.compute_turnaround(self.base() + [ev("closed", "2026-11-28T11:00:00Z"), bad])
                self.assertEqual(result["event_counts"]["malformed"], 1)
                self.assertFalse(result["lifecycle"]["valid"])
                self.assertTrue(all(e["status"] == "UNKNOWN" for e in result["intervals"]))

    def test_reopen_with_head_updates_current_head(self):
        timeline = self.base() + [
            ev("closed", "2026-11-28T11:00:00Z"),
            ev("reopened", "2026-11-28T12:00:00Z", head_sha=H2),
            ev("review", "2026-11-28T12:30:00Z", state="APPROVED", commit_id=H2),
            ev("merged", "2026-11-28T12:40:00Z", head_sha=H2),
        ]
        result = rt.compute_turnaround(timeline)
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(by_name(result, "merge_wait")[0]["seconds"], 600)

    def test_same_second_close_and_reopen_keep_timeline_order(self):
        timeline = self.base() + [ev("reopened", "2026-11-28T11:00:00Z"), ev("closed", "2026-11-28T11:00:00Z")]
        result = rt.compute_turnaround(timeline)
        self.assertFalse(result["lifecycle"]["valid"])  # reopen listed before close in the same second


class ReiLifecycleBoundaryTests(unittest.TestCase):
    """Rei #1039: non-list input and same-second repeated lifecycle observations."""

    OPENED = ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False)

    def test_non_list_input_is_not_a_valid_lifecycle(self):
        for bad in (None, {}, "x", 3, {"events": []}):
            with self.subTest(bad=bad):
                result = rt.compute_turnaround(bad)
                self.assertFalse(result["lifecycle"]["valid"])
                self.assertEqual(result["lifecycle"]["invalid_reason"], "timeline input is not a list")
                self.assertTrue(all(i["status"] == "UNKNOWN" for i in result["intervals"]))

    def test_empty_list_is_still_valid_open(self):
        result = rt.compute_turnaround([])
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["lifecycle"]["terminal"], "open")

    def test_same_second_close_reopen_close_without_ids_is_ambiguous_not_open(self):
        timeline = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z"),
                    ev("reopened", "2026-11-28T11:00:00Z"), ev("closed", "2026-11-28T11:00:00Z")]
        result = rt.compute_turnaround(timeline)
        self.assertFalse(result["lifecycle"]["valid"])
        self.assertIn("cannot be told from duplicates", result["lifecycle"]["invalid_reason"])
        self.assertEqual(result["event_counts"]["ambiguous_lifecycle"], 1)
        self.assertTrue(all(i["status"] == "UNKNOWN" for i in result["intervals"]))

    def test_same_second_close_reopen_close_with_stable_ids_is_closed_unmerged(self):
        timeline = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=101),
                    ev("reopened", "2026-11-28T11:00:00Z", id=102), ev("closed", "2026-11-28T11:00:00Z", id=103)]
        result = rt.compute_turnaround(timeline)
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["lifecycle"]["terminal"], "closed_unmerged")
        self.assertEqual(result["event_counts"]["duplicates"], 0)

    def test_identical_close_listed_after_reopen_sorts_adjacent_and_is_a_duplicate(self):
        close = ev("closed", "2026-11-28T11:00:00Z")
        timeline = [self.OPENED, close, ev("reopened", "2026-11-28T12:00:00Z"), dict(close)]
        result = rt.compute_turnaround(timeline)
        # the repeated close sorts next to its copy, so it is an adjacent duplicate
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["event_counts"]["duplicates"], 1)
        self.assertEqual(result["lifecycle"]["terminal"], "open")

    def test_adjacent_identical_duplicates_are_still_counted_once(self):
        close, reopen = ev("closed", "2026-11-28T11:00:00Z"), ev("reopened", "2026-11-28T12:00:00Z")
        timeline = [self.OPENED, close, dict(close), reopen, dict(reopen), dict(reopen)]
        result = rt.compute_turnaround(timeline)
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["event_counts"]["duplicates"], 3)
        self.assertEqual(result["event_counts"]["ambiguous_lifecycle"], 0)

    def test_same_id_identical_events_are_duplicates(self):
        timeline = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id="c1"),
                    ev("closed", "2026-11-28T11:00:00Z", id="c1")]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["event_counts"]["duplicates"], 1)
        self.assertTrue(result["lifecycle"]["valid"])

    def test_invalid_event_id_is_malformed(self):
        for bad_id in (0, -1, True, "", "  ", 1.5, [], {}):
            with self.subTest(bad_id=bad_id):
                result = rt.compute_turnaround([self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=bad_id)])
                self.assertEqual(result["event_counts"]["malformed"], 1)
                self.assertFalse(result["lifecycle"]["valid"])


class ReiStableIdTests(unittest.TestCase):
    """Rei #1039 (3bce7a6): bounded ids and contradictory same-id evidence."""

    OPENED = ev("opened", "2026-11-28T10:00:00Z", head_sha=H1, draft=False)

    def test_huge_integer_id_is_malformed_not_raised(self):
        for big in (10**5000, 2**63):
            with self.subTest(digits=len(str(big)) if big < 10**100 else "5001"):
                result = rt.compute_turnaround([self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=big)])
                self.assertEqual(result["event_counts"]["malformed"], 1)
                self.assertFalse(result["lifecycle"]["valid"])

    def test_id_at_bounds_is_accepted(self):
        for ident in (2**63 - 1, "x" * 256):
            with self.subTest(ident=str(ident)[:10]):
                result = rt.compute_turnaround([self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=ident)])
                self.assertEqual(result["event_counts"]["malformed"], 0)
                self.assertTrue(result["lifecycle"]["valid"])

    def test_overlong_string_id_is_malformed(self):
        result = rt.compute_turnaround([self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id="x" * 257)])
        self.assertEqual(result["event_counts"]["malformed"], 1)

    def test_same_id_on_different_events_fails_closed(self):
        timeline = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=7),
                    ev("reopened", "2026-11-28T12:00:00Z", id=7)]
        result = rt.compute_turnaround(timeline)
        self.assertFalse(result["lifecycle"]["valid"])
        self.assertIn("contradictory identity", result["lifecycle"]["invalid_reason"])
        self.assertEqual(result["event_counts"]["conflicting_ids"], 1)
        self.assertTrue(all(i["status"] == "UNKNOWN" for i in result["intervals"]))

    def test_same_id_with_different_time_fails_closed(self):
        timeline = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id="c"),
                    ev("closed", "2026-11-28T11:05:00Z", id="c")]
        self.assertEqual(rt.compute_turnaround(timeline)["event_counts"]["conflicting_ids"], 1)

    def test_int_and_string_ids_are_different_identities(self):
        timeline = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=7),
                    ev("reopened", "2026-11-28T12:00:00Z", id="7")]
        result = rt.compute_turnaround(timeline)
        self.assertEqual(result["event_counts"]["conflicting_ids"], 0)
        self.assertTrue(result["lifecycle"]["valid"])

    def test_exact_duplicate_and_distinct_ids_still_behave(self):
        dup = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=7), ev("closed", "2026-11-28T11:00:00Z", id=7)]
        result = rt.compute_turnaround(dup)
        self.assertEqual((result["event_counts"]["duplicates"], result["event_counts"]["conflicting_ids"]), (1, 0))
        self.assertTrue(result["lifecycle"]["valid"])
        distinct = [self.OPENED, ev("closed", "2026-11-28T11:00:00Z", id=1),
                    ev("reopened", "2026-11-28T11:00:00Z", id=2), ev("closed", "2026-11-28T11:00:00Z", id=3)]
        result = rt.compute_turnaround(distinct)
        self.assertTrue(result["lifecycle"]["valid"])
        self.assertEqual(result["lifecycle"]["terminal"], "closed_unmerged")


if __name__ == "__main__":
    unittest.main()
