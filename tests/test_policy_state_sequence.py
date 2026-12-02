from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from scripts.policy_state_sequence import (
    PolicyStateSequenceError,
    history_gap_limitation,
    load_trading_sessions,
    summarize_policy_state_sequence,
)

ROOT = Path(__file__).resolve().parents[1]
B0 = ROOT / "data/reference/jpx-trading-sessions.json"
# Minimal B0-shaped fixture: 2026-11-23 (Mon) is a JPX holiday, so it is not a session.
SESSIONS = {
    "range": {"start": "2026-11-16", "end": "2026-11-30"},
    "sessions": [
        "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20",
        "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30",
    ],
}


def row(as_of: str, state: str, *, complete: str = "OK", missing_axis: bool = False) -> dict:
    scores = {
        "relative_strength": 60.0,
        "activity": 60.0,
        "breadth": 60.0,
        "heat": 60.0,
        "acceleration": 60.0,
    }
    if missing_axis:
        scores["acceleration"] = None
    return {
        "kind": "THEME",
        "id": "theme:test",
        "as_of": as_of,
        "state": state,
        "data_completeness": complete,
        "scores": scores,
    }


class PolicyStateSequenceTests(unittest.TestCase):
    def test_policy_leads_sequence(self):
        history = [row("2024-10-01", "COLD"), row("2024-10-04", "COLD"), row("2024-10-10", "WARMING"), row("2024-10-18", "INFLOW")]
        result = summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test")
        self.assertEqual(result["pre_policy_state"]["state"], "COLD")
        self.assertEqual(result["state_at_or_before_policy"]["as_of"], "2024-10-04")
        self.assertEqual(result["first_post_policy_warming"], "2024-10-10")
        self.assertEqual(result["first_post_policy_inflow"], "2024-10-18")
        self.assertFalse(result["post_policy_persistence"])
        self.assertFalse(result["post_policy_reacceleration"])

    def test_market_lead_persistence(self):
        history = [row("2024-09-20", "WARMING"), row("2024-10-03", "INFLOW"), row("2024-10-08", "INFLOW")]
        result = summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test")
        self.assertTrue(result["post_policy_persistence"])
        self.assertFalse(result["post_policy_reacceleration"])
        self.assertEqual(result["reliable_strongest_pre_policy_state"], "INFLOW")

    def test_reacceleration_requires_cooling_between_pre_signal_and_policy(self):
        history = [row("2024-09-20", "INFLOW"), row("2024-09-30", "COLD"), row("2024-10-03", "COLD"), row("2024-10-10", "WARMING"), row("2024-10-18", "INFLOW")]
        result = summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test")
        self.assertTrue(result["post_policy_persistence"])
        self.assertTrue(result["post_policy_reacceleration"])

    def test_partial_pre_policy_signal_is_not_reliable_persistence(self):
        history = [row("2024-09-26", "INFLOW", complete="PARTIAL", missing_axis=True), row("2024-10-03", "COLD", complete="PARTIAL", missing_axis=True), row("2024-11-06", "WARMING"), row("2024-11-08", "INFLOW")]
        result = summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test")
        self.assertEqual(result["strongest_pre_policy_state"], "INFLOW")
        self.assertIsNone(result["reliable_strongest_pre_policy_state"])
        self.assertFalse(result["post_policy_persistence"])
        self.assertFalse(result["post_policy_reacceleration"])
        self.assertEqual(result["reliable_first_post_policy_warming"], "2024-11-06")

    def test_ok_without_all_required_axes_is_not_reliable(self):
        history = [row("2024-10-10", "WARMING", missing_axis=True)]
        result = summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test")
        self.assertEqual(result["first_post_policy_warming"], "2024-10-10")
        self.assertIsNone(result["reliable_first_post_policy_warming"])

    def test_other_theme_is_ignored(self):
        history = [row("2024-10-10", "WARMING")]
        other = copy.deepcopy(history[0])
        other["id"] = "theme:other"
        other["as_of"] = "2024-10-05"
        result = summarize_policy_state_sequence([other, *history], policy_t0="2024-10-04", theme_id="theme:test")
        self.assertEqual(len(result["sequence"]), 1)

    def test_omitted_theme_id_accepts_single_canonical_identity(self):
        result = summarize_policy_state_sequence([row("2024-10-10", "WARMING")], policy_t0="2024-10-04")
        self.assertEqual(result["theme_id"], "theme:test")
        self.assertEqual(result["first_post_policy_warming"], "2024-10-10")

    def test_omitted_theme_id_rejects_cross_theme_persistence(self):
        pre = row("2024-10-01", "WARMING")
        post = row("2024-10-10", "INFLOW")
        post["id"] = "theme:other"
        with self.assertRaises(PolicyStateSequenceError):
            summarize_policy_state_sequence([pre, post], policy_t0="2024-10-04")

    def test_omitted_theme_id_rejects_cross_theme_same_state_different_dates(self):
        first = row("2024-10-01", "COLD")
        second = row("2024-10-10", "COLD")
        second["id"] = "theme:other"
        with self.assertRaises(PolicyStateSequenceError):
            summarize_policy_state_sequence([first, second], policy_t0="2024-10-04")

    def test_missing_or_blank_theme_identity_fails_closed(self):
        for invalid in (None, "", "   "):
            bad = row("2024-10-10", "WARMING")
            bad["id"] = invalid
            with self.subTest(invalid=invalid):
                with self.assertRaises(PolicyStateSequenceError):
                    summarize_policy_state_sequence([bad], policy_t0="2024-10-04")

    def test_same_day_same_state_but_different_theme_fails_closed_when_omitted(self):
        first = row("2024-10-10", "WARMING")
        second = copy.deepcopy(first)
        second["id"] = "theme:other"
        with self.assertRaises(PolicyStateSequenceError):
            summarize_policy_state_sequence([first, second], policy_t0="2024-10-04")

    def test_conflicting_same_day_fails_closed(self):
        with self.assertRaises(PolicyStateSequenceError):
            summarize_policy_state_sequence([row("2024-10-10", "WARMING"), row("2024-10-10", "INFLOW")], policy_t0="2024-10-04", theme_id="theme:test")

    def test_deterministic_and_non_mutating(self):
        history = [row("2024-10-10", "WARMING"), row("2024-10-18", "INFLOW")]
        original = copy.deepcopy(history)
        self.assertEqual(summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test"), summarize_policy_state_sequence(history, policy_t0="2024-10-04", theme_id="theme:test"))
        self.assertEqual(history, original)


    # --- #1143 slice B2-C: observation gaps against the B0 scheduled-session list ---

    def test_gap_fields_are_unknown_when_sessions_omitted(self):
        history = [row("2026-11-16", "WARMING"), row("2026-11-30", "INFLOW")]
        result = summarize_policy_state_sequence(history, policy_t0="2026-11-16", theme_id="theme:test")
        self.assertEqual(result["history_gaps"], "UNKNOWN")
        self.assertEqual(result["post_policy_history_gap"], "UNKNOWN")
        self.assertEqual(result["last_observed_as_of"], "2026-11-30")

    def test_gap_check_does_not_change_existing_keys(self):
        history = [row("2026-11-16", "WARMING"), row("2026-11-17", "COLD"), row("2026-11-27", "INFLOW")]
        legacy = summarize_policy_state_sequence(history, policy_t0="2026-11-18", theme_id="theme:test")
        checked = summarize_policy_state_sequence(
            history, policy_t0="2026-11-18", theme_id="theme:test", trading_sessions=SESSIONS
        )
        for key, value in legacy.items():
            if key in {"history_gaps", "post_policy_history_gap"}:
                continue
            self.assertEqual(checked[key], value, key)

    def test_in_range_missing_session_is_history_gap(self):
        # (a) 11/18-11/20 are scheduled sessions with no observation row.
        history = [row("2026-11-16", "WARMING"), row("2026-11-17", "WARMING"), row("2026-11-24", "INFLOW")]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-11-16", theme_id="theme:test", trading_sessions=SESSIONS
        )
        self.assertIs(result["post_policy_history_gap"], True)
        self.assertEqual(
            result["history_gaps"],
            [
                {"from": "2026-11-16", "to": "2026-11-17", "missing_sessions_in_range": 0, "range_complete": True},
                {"from": "2026-11-17", "to": "2026-11-24", "missing_sessions_in_range": 3, "range_complete": True},
            ],
        )
        self.assertEqual(history_gap_limitation(result["post_policy_history_gap"]), "HISTORY_GAP")

    def test_no_missing_session_and_holiday_is_not_a_gap(self):
        # (b) + (e): weekend and the 2026-11-23 holiday are not counted as missing.
        dates = ["2026-11-19", "2026-11-20", "2026-11-24", "2026-11-25"]
        history = [row(day, "WARMING") for day in dates]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-11-19", theme_id="theme:test", trading_sessions=SESSIONS
        )
        self.assertIs(result["post_policy_history_gap"], False)
        self.assertEqual(result["history_gaps"][1]["missing_sessions_in_range"], 0)
        self.assertIsNone(history_gap_limitation(result["post_policy_history_gap"]))

    def test_holiday_is_not_a_gap_in_real_b0(self):
        # (e) against the committed B0 list: 2026-11-23 is a JPX holiday.
        sessions = load_trading_sessions(B0)
        self.assertIsNotNone(sessions)
        history = [row("2026-11-20", "WARMING"), row("2026-11-24", "WARMING")]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-11-20", theme_id="theme:test", trading_sessions=sessions
        )
        self.assertIs(result["post_policy_history_gap"], False)

    def test_window_outside_b0_range_is_unverified(self):
        # (c) the whole window lies before B0 range.start: never assumed complete or missing.
        history = [row("2026-08-03", "WARMING"), row("2026-08-10", "INFLOW")]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-08-03", theme_id="theme:test", trading_sessions=SESSIONS
        )
        self.assertEqual(result["post_policy_history_gap"], "UNKNOWN")
        self.assertFalse(result["history_gaps"][0]["range_complete"])
        self.assertEqual(result["history_gaps"][0]["missing_sessions_in_range"], 0)
        self.assertEqual(history_gap_limitation(result["post_policy_history_gap"]), "HISTORY_GAP_UNVERIFIED")

    def test_window_partly_outside_range_without_in_range_gap_is_unverified(self):
        history = [row("2026-11-10", "WARMING"), row("2026-11-16", "WARMING"), row("2026-11-17", "WARMING")]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-11-10", theme_id="theme:test", trading_sessions=SESSIONS
        )
        self.assertEqual(result["post_policy_history_gap"], "UNKNOWN")

    def test_window_partly_outside_range_with_in_range_gap_is_gap(self):
        # The August-to-December shape: out-of-range part unverified, in-range part missing.
        history = [row("2026-08-10", "WARMING"), row("2026-11-30", "INFLOW")]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-08-01", theme_id="theme:test", trading_sessions=SESSIONS
        )
        self.assertIs(result["post_policy_history_gap"], True)
        self.assertFalse(result["history_gaps"][0]["range_complete"])
        self.assertEqual(result["history_gaps"][0]["missing_sessions_in_range"], 9)

    def test_no_post_policy_observation_is_unverified(self):
        history = [row("2026-11-16", "WARMING")]
        result = summarize_policy_state_sequence(
            history, policy_t0="2026-11-20", theme_id="theme:test", trading_sessions=SESSIONS
        )
        self.assertEqual(result["post_policy_history_gap"], "UNKNOWN")

    def test_invalid_trading_sessions_fail_closed(self):
        bad_inputs = (
            {"range": {"start": "2026-11-16"}, "sessions": []},
            {"range": {"start": "2026-11-30", "end": "2026-11-16"}, "sessions": []},
            {"range": {"start": "2026-11-16", "end": "2026-11-30"}, "sessions": "2026-11-16"},
            {"range": {"start": "2026-11-16", "end": "2026-11-30"}, "sessions": ["2026-12-01"]},
        )
        for bad in bad_inputs:
            with self.subTest(bad=bad), self.assertRaises(PolicyStateSequenceError):
                summarize_policy_state_sequence(
                    [row("2026-11-16", "WARMING")], policy_t0="2026-11-16", theme_id="theme:test", trading_sessions=bad
                )

    def test_load_trading_sessions_returns_none_when_unreadable(self):
        # (d) a missing or invalid B0 file yields None (gap UNKNOWN), never a crash.
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            self.assertIsNone(load_trading_sessions(missing))
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            self.assertIsNone(load_trading_sessions(broken))
            invalid = Path(tmp) / "invalid.json"
            invalid.write_text(json.dumps({"range": {}, "sessions": []}), encoding="utf-8")
            self.assertIsNone(load_trading_sessions(invalid))
        self.assertIsNone(history_gap_limitation(False))
        self.assertEqual(history_gap_limitation("UNKNOWN"), "HISTORY_GAP_UNVERIFIED")

    def test_load_trading_sessions_requires_confirmed_coverage(self):
        # #1251 (P2-1 of review 6149964930): an unconfirmed B0 is not used -> HISTORY_GAP_UNVERIFIED.
        base = {**SESSIONS, "coverage_confirmed": True}
        with tempfile.TemporaryDirectory() as tmp:
            for flag, usable in ((True, True), (False, False), ("true", False), (None, False), ("absent", False)):
                payload = dict(base)
                if flag == "absent":
                    payload.pop("coverage_confirmed")
                else:
                    payload["coverage_confirmed"] = flag
                path = Path(tmp) / "b0.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(flag=flag):
                    loaded = load_trading_sessions(path)
                    if usable:
                        self.assertEqual(loaded, payload)
                    else:
                        self.assertIsNone(loaded)
        self.assertIsNotNone(load_trading_sessions(B0))  # the committed B0 is confirmed


if __name__ == "__main__":
    unittest.main()
