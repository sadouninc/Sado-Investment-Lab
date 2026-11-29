"""#999: refresh plan after CI / review events (pure, no side effects).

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

from scripts import review_evidence_refresh_plan as rp  # noqa: E402

H1 = "a" * 40
H2 = "b" * 40


def pr(action, head=H1, at="2026-11-28T12:00:00Z", merged=False):
    return {"kind": "pull_request", "action": action, "head_sha": head, "at": at, "merged": merged}


def run(name, run_id, *, head=H1, at="2026-11-28T12:05:00Z", status="completed", conclusion="success", attempt=1):
    return {"kind": "workflow_run", "name": name, "run_id": run_id, "run_attempt": attempt,
            "head_sha": head, "at": at, "status": status, "conclusion": conclusion}


def review(at="2026-11-28T12:10:00Z", head=H1):
    return {"kind": "review", "head_sha": head, "at": at, "action": "submitted"}


def prev(head=H1, at="2026-11-28T12:01:00Z", status="PENDING", key=None, count=1):
    return {"head_sha": head, "collected_at": at, "status": status, "refresh_key": key, "refresh_count": count}


class DecisionTests(unittest.TestCase):
    def test_first_evidence_for_head_is_refresh(self):
        plan = rp.plan_refresh([pr("opened")])
        self.assertEqual(plan["decision"], "REFRESH")
        self.assertEqual(plan["latest_head"], H1)
        self.assertIn("side_effects", plan)

    def test_ci_completion_after_pending_evidence_triggers_refresh(self):
        events = [pr("opened"), run("PR Preflight", 1, status="in_progress", conclusion=None, at="2026-11-28T12:00:30Z"),
                  run("PR Preflight", 1, at="2026-11-28T12:05:00Z")]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["decision"], "REFRESH")
        self.assertEqual(plan["latest_runs"][0]["status"], "completed")

    def test_still_running_ci_waits(self):
        events = [pr("opened"), run("PR Preflight", 1, status="in_progress", conclusion=None, at="2026-11-28T12:02:00Z")]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["decision"], "WAIT")
        self.assertIn("still in progress", plan["reasons"][-1])

    def test_review_event_triggers_refresh_even_while_ci_runs(self):
        events = [pr("opened"), run("PR Preflight", 1, status="in_progress", conclusion=None), review()]
        self.assertEqual(rp.plan_refresh(events, prev())["decision"], "REFRESH")

    def test_nothing_new_waits(self):
        plan = rp.plan_refresh([pr("opened")], prev(status="EVIDENCE_COLLECTED"))
        self.assertEqual(plan["decision"], "WAIT")

    def test_new_head_refreshes_and_old_head_events_are_ignored(self):
        events = [pr("opened"), pr("synchronize", head=H2, at="2026-11-28T12:20:00Z"),
                  run("PR Preflight", 9, head=H1, at="2026-11-28T12:30:00Z")]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["decision"], "REFRESH")
        self.assertEqual(plan["latest_head"], H2)
        self.assertEqual(plan["latest_runs"], [])
        self.assertTrue(any("older heads ignored" in r for r in plan["reasons"]))


class TerminationAndDedupTests(unittest.TestCase):
    def test_closed_or_merged_is_terminal_done(self):
        plan = rp.plan_refresh([pr("opened"), pr("closed", at="2026-11-28T13:00:00Z", merged=True)], prev())
        self.assertEqual((plan["decision"], plan["terminal"]), ("DONE", True))
        self.assertIn("merged", plan["reasons"][-1])

    def test_reopen_after_close_resumes(self):
        events = [pr("opened"), pr("closed", at="2026-11-28T13:00:00Z"), pr("reopened", at="2026-11-28T13:05:00Z")]
        self.assertEqual(rp.plan_refresh(events)["decision"], "REFRESH")

    def test_refresh_bound_is_terminal(self):
        events = [pr("opened"), review()]
        plan = rp.plan_refresh(events, prev(count=6), max_refreshes_per_head=6)
        self.assertEqual((plan["decision"], plan["terminal"]), ("DONE", True))

    def test_same_trigger_is_not_refreshed_twice(self):
        events = [pr("opened"), review()]
        first = rp.plan_refresh(events, prev())
        self.assertEqual(first["decision"], "REFRESH")
        again = rp.plan_refresh(events, prev(at="2026-11-28T12:11:00Z", key=first["refresh_key"], count=2))
        self.assertEqual(again["decision"], "WAIT")
        self.assertIn("duplicate suppressed", again["reasons"][-1])

    def test_identical_events_are_deduplicated(self):
        events = [pr("opened"), review(), review()]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["event_counts"]["duplicates"], 1)


class MalformedInputTests(unittest.TestCase):
    def test_unknown_head_is_unknown(self):
        self.assertEqual(rp.plan_refresh([])["decision"], "UNKNOWN")
        self.assertEqual(rp.plan_refresh("events")["decision"], "UNKNOWN")
        self.assertEqual(rp.plan_refresh([review()])["decision"], "UNKNOWN")  # no head event, no previous

    def test_malformed_observation_events_are_counted_and_ignored(self):
        bad = [{"kind": "review", "head_sha": "zz", "at": "2026-11-28T12:00:00Z"},
               {"kind": "review", "head_sha": H1, "at": "2026-02-30T00:00:00Z"},
               {"kind": "workflow_run", "head_sha": H1, "at": "2026-11-28T12:00:00Z", "run_id": True, "name": "x"}]
        plan = rp.plan_refresh([pr("opened"), *bad], prev(status="EVIDENCE_COLLECTED"))
        self.assertEqual(plan["event_counts"]["malformed"], 3)
        self.assertEqual(plan["decision"], "WAIT")

    def test_malformed_or_unreadable_lifecycle_events_fail_closed(self):
        for bad in (None, {"kind": "push"}, {"kind": ["pull_request"]}, {"kind": {"x": 1}},
                    {"kind": "pull_request", "action": "synchronize", "head_sha": "zz", "at": "2026-11-28T12:30:00Z"},
                    {"kind": "pull_request", "action": "closed", "head_sha": H1, "at": "bad"}):
            plan = rp.plan_refresh([pr("opened"), review(), bad], prev())
            self.assertEqual(plan["decision"], "UNKNOWN", bad)

    def test_malformed_previous_record_requires_reconciliation(self):
        for broken in (prev(at="yesterday"), prev(status="PASS"), prev(status=["PENDING"]), prev(status={"s": 1}),
                       prev(count=-1), prev(count=True), prev(key=["k"])):
            plan = rp.plan_refresh([pr("opened"), review()], broken)
            self.assertEqual(plan["decision"], "UNKNOWN", broken)

    def test_previous_head_used_when_no_head_event_observed(self):
        plan = rp.plan_refresh([review()], prev())
        self.assertEqual((plan["decision"], plan["latest_head"]), ("REFRESH", H1))


class ReiAndAmazonQDeltaTests(unittest.TestCase):
    """❤️レイ 6099071870 / Amazon Q 6099051151."""

    def test_same_second_conflicting_heads_are_ambiguous(self):
        events = [pr("opened"), pr("synchronize", head=H2, at="2026-11-28T12:20:00Z"),
                  pr("synchronize", head="c" * 40, at="2026-11-28T12:20:00Z")]
        self.assertEqual(rp.plan_refresh(events)["decision"], "UNKNOWN")

    def test_distinct_same_second_observations_are_not_suppressed(self):
        base = [pr("opened"), run("PR Preflight", 1, at="2026-11-28T12:05:00Z")]
        first = rp.plan_refresh(base, prev())
        more = base + [review(at="2026-11-28T12:05:00Z")]  # same second, new evidence
        second = rp.plan_refresh(more, prev(at="2026-11-28T12:04:59Z", key=first["refresh_key"], count=2))
        self.assertNotEqual(first["refresh_key"], second["refresh_key"])
        self.assertEqual(second["decision"], "REFRESH")

    def test_max_refreshes_must_be_positive_integer(self):
        for bad in (0, -1, True, 1.5, "6", None):
            self.assertEqual(rp.plan_refresh([pr("opened")], max_refreshes_per_head=bad)["decision"], "UNKNOWN", bad)

    def test_same_second_close_and_reopen_use_event_order(self):
        reopened_last = [pr("opened"), pr("closed", at="2026-11-28T13:00:00Z"), pr("reopened", at="2026-11-28T13:00:00Z")]
        self.assertEqual(rp.plan_refresh(reopened_last)["decision"], "REFRESH")
        closed_last = [pr("opened"), pr("reopened", at="2026-11-28T13:00:00Z"), pr("closed", at="2026-11-28T13:00:00Z")]
        self.assertEqual(rp.plan_refresh(closed_last)["decision"], "DONE")

    def test_non_list_input_reports_zero_malformed(self):
        plan = rp.plan_refresh("events")
        self.assertEqual(plan["decision"], "UNKNOWN")
        self.assertEqual(plan["event_counts"], {"accepted": 0, "malformed": 0, "duplicates": 0})
        self.assertIn("events input is not a list", plan["reasons"])

    def test_key_none_steady_state_waits(self):
        # Head only from previous evidence, no events on it: key is None and the
        # planner keeps waiting instead of suppressing or refreshing.
        plan = rp.plan_refresh([], prev(status="EVIDENCE_COLLECTED", key=None))
        self.assertIsNone(plan["refresh_key"])
        self.assertEqual(plan["decision"], "WAIT")
        again = rp.plan_refresh([], prev(status="EVIDENCE_COLLECTED", key=plan["refresh_key"]))
        self.assertEqual(again["decision"], "WAIT")

    def test_returned_reasons_are_a_snapshot(self):
        plan = rp.plan_refresh([pr("opened")])
        before = list(plan["reasons"])
        rp.plan_refresh([pr("opened"), review()], prev())
        self.assertEqual(plan["reasons"], before)


class ReiSecondDeltaTests(unittest.TestCase):
    """❤️レイ 6100387176."""

    def test_distinct_trigger_in_same_second_as_last_collection_refreshes_once(self):
        events = [pr("opened"), review(at="2026-11-28T12:01:00Z")]  # same second as collected_at
        first = rp.plan_refresh(events, prev(at="2026-11-28T12:01:00Z", key="old-key"))
        self.assertEqual(first["decision"], "REFRESH")
        again = rp.plan_refresh(events, prev(at="2026-11-28T12:01:00Z", key=first["refresh_key"], count=2))
        self.assertEqual(again["decision"], "WAIT")

    def test_unrecognised_or_missing_pull_request_action_fails_closed(self):
        for action in (None, ["synchronize"], "sync", 7):
            bad = {"kind": "pull_request", "action": action, "head_sha": H2, "at": "2026-11-28T12:30:00Z"}
            self.assertEqual(rp.plan_refresh([pr("opened"), bad], prev())["decision"], "UNKNOWN", action)
        labeled = {"kind": "pull_request", "action": "labeled", "head_sha": H1, "at": "2026-11-28T12:30:00Z"}
        self.assertNotEqual(rp.plan_refresh([pr("opened"), labeled], prev())["decision"], "UNKNOWN")

    def test_present_but_invalid_previous_is_not_treated_as_absent(self):
        for broken in ("prev", ["x"], 5, prev(head="zz"), {**prev(), "head_sha": None}):
            plan = rp.plan_refresh([pr("opened"), review()], broken)
            self.assertEqual(plan["decision"], "UNKNOWN", broken)
        self.assertEqual(rp.plan_refresh([pr("opened")], None)["decision"], "REFRESH")


def with_id(event, event_id):
    return {**event, "event_id": event_id}


class StableEventIdTests(unittest.TestCase):
    """#1018: optional stable source event identity."""

    def test_distinct_ids_same_second_identical_content_are_both_kept(self):
        events = [pr("opened"), with_id(review(), "r-1"), with_id(review(), "r-2")]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["event_counts"]["duplicates"], 0)
        self.assertEqual(plan["event_counts"]["accepted"], 3)
        self.assertEqual(plan["event_identity"]["with_event_id"], 2)

    def test_distinct_ids_change_refresh_key_where_legacy_collapses(self):
        one = [pr("opened"), with_id(review(), "r-1")]
        two = one + [with_id(review(), "r-2")]
        first = rp.plan_refresh(one, prev())
        second = rp.plan_refresh(two, prev(at="2026-11-28T12:10:00Z", key=first["refresh_key"], count=2))
        self.assertNotEqual(first["refresh_key"], second["refresh_key"])
        self.assertEqual(second["decision"], "REFRESH")
        # Legacy (no id): the second identical review is collapsed and suppressed.
        legacy_first = rp.plan_refresh([pr("opened"), review()], prev())
        legacy_second = rp.plan_refresh([pr("opened"), review(), review()],
                                        prev(at="2026-11-28T12:10:00Z", key=legacy_first["refresh_key"], count=2))
        self.assertEqual(legacy_first["refresh_key"], legacy_second["refresh_key"])
        self.assertEqual(legacy_second["decision"], "WAIT")

    def test_same_id_identical_content_is_deduplicated(self):
        events = [pr("opened"), with_id(review(), "r-1"), with_id(review(), "r-1")]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["event_counts"]["duplicates"], 1)
        self.assertEqual(plan["event_identity"]["id_conflicts"], 0)
        self.assertEqual(plan["decision"], "REFRESH")
        self.assertEqual(plan["refresh_key"], rp.plan_refresh(events[:2], prev())["refresh_key"])

    def test_same_id_conflicting_content_is_unknown(self):
        for other in (with_id(review(at="2026-11-28T12:11:00Z"), "r-1"),
                      with_id(review(head=H2), "r-1"),
                      with_id({**review(), "action": "dismissed"}, "r-1")):
            events = [pr("opened"), with_id(review(), "r-1"), other]
            plan = rp.plan_refresh(events, prev())
            self.assertEqual(plan["decision"], "UNKNOWN", other)
            self.assertEqual(plan["event_identity"]["id_conflicts"], 1)
            self.assertIn("conflicting content", plan["reasons"][-1])

    def test_conflict_is_order_independent(self):
        a, b = with_id(review(), "r-1"), with_id(review(at="2026-11-28T12:11:00Z"), "r-1")
        for events in ([pr("opened"), a, b], [pr("opened"), b, a], [b, pr("opened"), a, a]):
            self.assertEqual(rp.plan_refresh(events, prev())["decision"], "UNKNOWN")

    def test_conflicting_lifecycle_id_is_unknown(self):
        events = [with_id(pr("opened"), "d-1"), with_id(pr("closed", at="2026-11-28T13:00:00Z"), "d-1")]
        self.assertEqual(rp.plan_refresh(events)["decision"], "UNKNOWN")

    def test_id_is_scoped_by_kind(self):
        events = [pr("opened"), with_id(review(), "5"), with_id({**review(), "kind": "review_comment"}, "5")]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["event_identity"]["id_conflicts"], 0)
        self.assertEqual(plan["decision"], "REFRESH")

    def test_positive_int_id_accepted(self):
        plan = rp.plan_refresh([pr("opened"), with_id(review(), 6100526679)], prev())
        self.assertEqual(plan["event_identity"]["with_event_id"], 1)

    def test_invalid_present_id_is_malformed(self):
        for bad in ("", " ", "a b", "x" * 129, 0, -3, True, 1.5, ["r"], {"id": 1}, "r\n1"):
            obs = rp.plan_refresh([pr("opened"), with_id(review(), bad)], prev(status="EVIDENCE_COLLECTED"))
            self.assertEqual(obs["event_counts"]["malformed"], 1, bad)
            self.assertEqual(obs["decision"], "WAIT", bad)  # bad observation ignored, not trusted
            life = rp.plan_refresh([pr("opened"), with_id(pr("synchronize", head=H2, at="2026-11-28T12:30:00Z"), bad)],
                                   prev())
            self.assertEqual(life["decision"], "UNKNOWN", bad)  # could hide the current head

    def test_null_id_is_legacy(self):
        plan = rp.plan_refresh([pr("opened"), with_id(review(), None)], prev())
        self.assertEqual(plan["event_identity"]["without_event_id"], 2)
        self.assertEqual(plan["refresh_key"], rp.plan_refresh([pr("opened"), review()], prev())["refresh_key"])

    def test_legacy_limitation_is_explicit(self):
        plan = rp.plan_refresh([pr("opened"), review(), review()], prev())
        self.assertIsNotNone(plan["event_identity"]["limitation"])
        self.assertEqual(plan["event_identity"]["legacy_content_duplicates"], 1)
        self.assertTrue(any("evidence limitation" in r for r in plan["reasons"]))
        all_ids = rp.plan_refresh([with_id(pr("opened"), "d-1"), with_id(review(), "r-1")], prev())
        self.assertIsNone(all_ids["event_identity"]["limitation"])
        self.assertFalse(any("evidence limitation" in r for r in all_ids["reasons"]))

    def test_legacy_refresh_key_unchanged_by_feature(self):
        # Keys for id-less inputs must not depend on the new identity code path.
        events = [pr("opened"), run("PR Preflight", 1), review()]
        plan = rp.plan_refresh(events, prev())
        self.assertEqual(plan["refresh_key"], rp.plan_refresh(copy.deepcopy(events), prev())["refresh_key"])
        self.assertTrue(all(e["event_id"] is None for e in rp.normalize_events(events)[0]))

    def test_normalize_events_signature_is_preserved(self):
        out = rp.normalize_events([pr("opened"), with_id(review(), "r-1"), with_id(review(), "r-1")])
        self.assertEqual(len(out), 4)
        self.assertEqual(out[2], 1)

    def test_id_events_stay_pure(self):
        events = [pr("opened"), with_id(review(), "r-1"), with_id(review(at="2026-11-28T12:11:00Z"), "r-1")]
        snapshot = copy.deepcopy(events)
        plan = rp.plan_refresh(events, prev())
        json.dumps(plan)
        self.assertEqual(events, snapshot)
        self.assertIn("no scheduling", plan["side_effects"])


class RunSelectionTests(unittest.TestCase):
    def test_latest_run_by_time_not_attempt_number(self):
        events = [pr("opened"),
                  run("PR Preflight", 5, attempt=2, at="2026-11-28T12:30:00Z", conclusion="failure"),
                  run("PR Preflight", 10, attempt=1, at="2026-11-28T12:10:00Z")]
        runs = rp.plan_refresh(events)["latest_runs"]
        self.assertEqual((runs[0]["run_id"], runs[0]["run_attempt"]), (5, 2))

    def test_output_is_json_and_input_not_mutated(self):
        events = [pr("opened"), review()]
        snapshot = copy.deepcopy(events)
        json.dumps(rp.plan_refresh(events, prev()))
        self.assertEqual(events, snapshot)


if __name__ == "__main__":
    unittest.main()
