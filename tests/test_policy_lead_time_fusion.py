from __future__ import annotations

import json
import unittest
from pathlib import Path

from scripts.policy_lead_time_fusion import (
    DEFAULT_THEME_ID,
    POLICY_CHECKPOINTS,
    build_fusion_policy_lead_time_v2,
)

ROOT = Path(__file__).resolve().parents[1]
THEME_CONFIG = ROOT / "data/config/money-flow-themes-v1.json"


def row(as_of: str, state: str, *, reliable: bool = True) -> dict:
    scores = {
        "relative_strength": 1,
        "activity": 1,
        "breadth": 1,
        "heat": 1,
        "acceleration": 1,
    }
    return {
        "kind": "THEME",
        "id": DEFAULT_THEME_ID,
        "as_of": as_of,
        "state": state,
        "data_completeness": "OK" if reliable else "PARTIAL",
        "scores": scores if reliable else {"relative_strength": 1},
    }


class FusionPolicyLeadTimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.theme_config = json.loads(THEME_CONFIG.read_text(encoding="utf-8"))

    def test_uses_pr1_canonical_membership_and_limitations(self):
        payload = build_fusion_policy_lead_time_v2(history=[], theme_config=self.theme_config)
        self.assertEqual(
            {member["security_code"] for member in payload["members"]},
            {"7011", "5803", "5801", "5802", "7013"},
        )
        for limitation in (
            "RETROSPECTIVE_MEMBERSHIP",
            "THEME_SCOPE_PROXY",
            "CONGLOMERATE_EXPOSURE",
            "NARROW_MEMBERSHIP",
        ):
            self.assertIn(limitation, payload["limitations"])

    def test_policy_checkpoints_are_deterministic_and_sourced(self):
        payload = build_fusion_policy_lead_time_v2(history=[], theme_config=self.theme_config)
        self.assertEqual(
            [checkpoint[0] for checkpoint in POLICY_CHECKPOINTS],
            [checkpoint["date"] for checkpoint in payload["policy_checkpoints"]],
        )
        self.assertEqual(len(payload["policy_checkpoints"]), 5)
        for checkpoint in payload["policy_checkpoints"]:
            self.assertTrue(checkpoint["source_ref"].startswith("https://"))

    def test_reacceleration_after_policy_is_detected_without_causality_claim(self):
        history = [
            row("2026-03-02", "WARMING"),
            row("2026-03-20", "COLD"),
            row("2026-04-20", "WARMING"),
            row("2026-05-01", "INFLOW"),
        ]
        payload = build_fusion_policy_lead_time_v2(history=history, theme_config=self.theme_config)
        checkpoint = next(item for item in payload["policy_checkpoints"] if item["date"] == "2026-04-08")
        evaluation = checkpoint["evaluation"]
        self.assertEqual(evaluation["classification"], "REACCELERATION_AFTER_POLICY")
        self.assertEqual(evaluation["data_quality"], "OK")
        self.assertFalse(evaluation["policy_evidence_in_market_score"])

    def test_no_reliable_signal_fails_closed(self):
        payload = build_fusion_policy_lead_time_v2(
            history=[row("2026-04-20", "WARMING", reliable=False)],
            theme_config=self.theme_config,
        )
        evaluation = payload["policy_checkpoints"][0]["evaluation"]
        self.assertEqual(evaluation["classification"], "DATA_LIMITED")
        self.assertIn("RELIABLE_MARKET_SIGNAL_NOT_OBSERVED", evaluation["limitations"])

    def test_policy_evidence_never_enters_market_score(self):
        payload = build_fusion_policy_lead_time_v2(history=[], theme_config=self.theme_config)
        self.assertFalse(payload["policy_evidence_in_market_score"])
        for checkpoint in payload["policy_checkpoints"]:
            self.assertFalse(checkpoint["evaluation"]["policy_evidence_in_market_score"])


class FusionHistoryGapTests(unittest.TestCase):
    """#1143 slice B2-C: observation gaps after each checkpoint become a limitation note."""

    DATES = ("2026-11-24", "2026-11-25", "2026-11-26")

    @classmethod
    def setUpClass(cls) -> None:
        cls.theme_config = json.loads(THEME_CONFIG.read_text(encoding="utf-8"))
        cls.history = [row(day, "WARMING") for day in cls.DATES]

    def sessions(self, *extra: str, start: str = "2022-12-01", end: str = "2026-11-30") -> dict:
        return {"range": {"start": start, "end": end}, "sessions": sorted({*self.DATES, *extra})}

    def build(self, **kwargs) -> dict:
        return build_fusion_policy_lead_time_v2(history=self.history, theme_config=self.theme_config, **kwargs)

    def gap_labels(self, payload: dict) -> set[str]:
        return {
            label
            for checkpoint in payload["policy_checkpoints"]
            for label in checkpoint["evaluation"]["limitations"]
            if label.startswith("HISTORY_GAP")
        }

    def test_in_range_missing_session_adds_history_gap(self):
        payload = self.build(trading_sessions=self.sessions("2026-11-20"))
        for checkpoint in payload["policy_checkpoints"]:
            self.assertIn("HISTORY_GAP", checkpoint["evaluation"]["limitations"])

    def test_no_missing_session_adds_no_note(self):
        self.assertEqual(self.gap_labels(self.build(trading_sessions=self.sessions())), set())

    def test_window_outside_b0_range_is_unverified(self):
        payload = self.build(trading_sessions=self.sessions(start="2026-12-01", end="2027-03-31") | {"sessions": []})
        self.assertEqual(self.gap_labels(payload), {"HISTORY_GAP_UNVERIFIED"})

    def test_unreadable_b0_is_unverified(self):
        self.assertEqual(self.gap_labels(self.build(trading_sessions=None)), {"HISTORY_GAP_UNVERIFIED"})

    def test_gap_note_does_not_change_classification(self):
        clean = self.build(trading_sessions=self.sessions())
        gapped = self.build(trading_sessions=self.sessions("2026-11-20"))
        legacy = self.build()
        self.assertEqual(self.gap_labels(legacy), set())
        for before, after, plain in zip(
            clean["policy_checkpoints"], gapped["policy_checkpoints"], legacy["policy_checkpoints"]
        ):
            self.assertEqual(before["evaluation"]["classification"], after["evaluation"]["classification"])
            self.assertEqual(plain["evaluation"], before["evaluation"])


if __name__ == "__main__":
    unittest.main()
