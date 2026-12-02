from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from scripts.money_flow_history import load_history
from scripts.policy_lead_time_ai_dc import DEFAULT_THEME_ID, build_ai_dc_policy_lead_time_v2


ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "data/generated/public/money-flow/history.jsonl"
V1 = ROOT / "data/generated/public/money-flow/policy-lead-time-ai-dc.json"
THEME_CONFIG = ROOT / "data/config/money-flow-themes-v1.json"
EXPECTED = ROOT / "tests/fixtures/policy-lead-time-ai-dc-v2-expected.json"


class PolicyLeadTimeAIDCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.history = load_history(HISTORY)
        cls.v1 = json.loads(V1.read_text(encoding="utf-8"))
        cls.theme_config = json.loads(THEME_CONFIG.read_text(encoding="utf-8"))
        cls.expected = json.loads(EXPECTED.read_text(encoding="utf-8"))

    def build(self):
        return build_ai_dc_policy_lead_time_v2(
            history=self.history,
            v1_lead_time=self.v1,
            theme_config=self.theme_config,
        )

    def test_canonical_ai_dc_raw_and_reliable_dates_are_separated(self):
        result = self.build()
        evaluation = result["evaluation"]
        self.assertEqual(evaluation["raw_first"]["inflow_date"], self.expected["raw_first_inflow_date"])
        self.assertEqual(evaluation["raw_first"]["warming_date"], self.expected["raw_first_warming_date"])
        self.assertEqual(evaluation["reliable_first"]["warming_date"], self.expected["reliable_first_warming_date"])
        self.assertEqual(evaluation["reliable_first"]["inflow_date"], self.expected["reliable_first_inflow_date"])

    def test_retrospective_membership_keeps_classification_data_limited(self):
        result = self.build()
        evaluation = result["evaluation"]
        self.assertEqual(evaluation["classification"], self.expected["classification"])
        self.assertEqual(evaluation["data_quality"], "LIMITED")
        self.assertEqual(evaluation["limitations"], self.expected["limitations"])

    def test_policy_deltas_preserve_v1_and_add_reliable_dates(self):
        result = self.build()
        evaluation = result["evaluation"]
        self.assertEqual(evaluation["raw_first"]["policy_to_inflow_days"], self.expected["raw_policy_to_inflow_days"])
        self.assertEqual(evaluation["raw_first"]["policy_to_warming_days"], self.expected["raw_policy_to_warming_days"])
        self.assertEqual(evaluation["reliable_first"]["policy_to_warming_days"], self.expected["reliable_policy_to_warming_days"])
        self.assertEqual(evaluation["reliable_first"]["policy_to_inflow_days"], self.expected["reliable_policy_to_inflow_days"])

    def test_sequence_summary_preserves_partial_pre_policy_signal_without_promoting_it(self):
        result = self.build()
        summary = result["sequence_summary"]
        self.assertEqual(summary["strongest_pre_policy_state"], "INFLOW")
        self.assertIsNone(summary["reliable_strongest_pre_policy_state"])
        self.assertFalse(result["evaluation"]["post_policy_persistence"])
        self.assertFalse(result["evaluation"]["post_policy_reacceleration"])

    def test_v1_is_not_mutated(self):
        original = copy.deepcopy(self.v1)
        self.build()
        self.assertEqual(self.v1, original)

    def test_deterministic_rerun(self):
        first = self.build()
        second = self.build()
        self.assertEqual(first, second)

    def test_policy_evidence_is_not_in_market_score(self):
        result = self.build()
        self.assertFalse(result["policy_evidence_in_market_score"])
        self.assertFalse(result["evaluation"]["policy_evidence_in_market_score"])

    def test_without_explicit_theme_config_does_not_infer_retrospective_membership(self):
        result = build_ai_dc_policy_lead_time_v2(history=self.history, v1_lead_time=self.v1)
        self.assertNotIn("RETROSPECTIVE_MEMBERSHIP", result["evaluation"]["limitations"])


def gap_row(as_of: str, state: str) -> dict:
    return {
        "kind": "THEME",
        "id": DEFAULT_THEME_ID,
        "as_of": as_of,
        "state": state,
        "data_completeness": "OK",
        "scores": {"relative_strength": 1, "activity": 1, "breadth": 1, "heat": 1, "acceleration": 1},
    }


class PolicyLeadTimeAIDCHistoryGapTests(unittest.TestCase):
    """#1143 slice B2-C: observation gaps after policy_t0 become a limitation note."""

    POLICY_T0 = "2026-11-16"
    DATES = ("2026-11-16", "2026-11-17", "2026-11-24")

    def build(self, **kwargs) -> dict:
        history = [gap_row(self.DATES[0], "COLD"), gap_row(self.DATES[1], "WARMING"), gap_row(self.DATES[2], "INFLOW")]
        v1 = {"theme_id": DEFAULT_THEME_ID, "policy_t0": self.POLICY_T0, "limitations": []}
        return build_ai_dc_policy_lead_time_v2(
            history=history, v1_lead_time=v1, policy_t0=self.POLICY_T0, **kwargs
        )

    def sessions(self, *extra: str, start: str = "2026-11-16", end: str = "2026-11-30") -> dict:
        return {"range": {"start": start, "end": end}, "sessions": sorted({*self.DATES, *extra})}

    def test_in_range_missing_session_adds_history_gap(self):
        limitations = self.build(trading_sessions=self.sessions("2026-11-18"))["evaluation"]["limitations"]
        self.assertIn("HISTORY_GAP", limitations)

    def test_no_missing_session_adds_no_note(self):
        result = self.build(trading_sessions=self.sessions())
        self.assertEqual(result["evaluation"]["limitations"], [])
        self.assertEqual(result, self.build())

    def test_window_outside_b0_range_is_unverified(self):
        result = self.build(trading_sessions={"range": {"start": "2026-12-01", "end": "2027-03-31"}, "sessions": []})
        self.assertEqual(result["evaluation"]["limitations"], ["HISTORY_GAP_UNVERIFIED"])

    def test_unreadable_b0_is_unverified(self):
        self.assertEqual(self.build(trading_sessions=None)["evaluation"]["limitations"], ["HISTORY_GAP_UNVERIFIED"])

    def test_gap_follows_existing_ai_dc_data_quality_rule(self):
        # Existing AI/DC rule: any limitation makes data_quality LIMITED (accepted per handoff).
        clean = self.build(trading_sessions=self.sessions())["evaluation"]
        gapped = self.build(trading_sessions=self.sessions("2026-11-18"))["evaluation"]
        self.assertEqual(clean["data_quality"], "OK")
        self.assertEqual(gapped["data_quality"], "LIMITED")
        self.assertEqual(gapped["classification"], "DATA_LIMITED")


if __name__ == "__main__":
    unittest.main()
