"""#1125 P-S1: attractiveness / coverage / freshness / research_priority are added
next to total_priority without changing the order or existing values."""

from __future__ import annotations

from copy import deepcopy
from datetime import date
import unittest

from scripts.candidate_selector import SIGNAL_KEYS, build_selector


CONFIG = {
    "freshness_days": 90,
    "major_change_threshold": 80,
    "weights": {
        "investment_relevance": 0.30,
        "change_signal": 0.25,
        "research_gap": 0.20,
        "theme_relevance": 0.15,
        "valuation_interest": 0.10,
    },
}
AS_OF = date(2026, 12, 9)


def row(code, signals, *, name=None, dates=None, owner=False):
    item = {
        "security_code": code,
        "company_name": name or f"銘柄{code}",
        "candidate_sources": ["NEWS_THEME"],
        "source_reasons": {"NEWS_THEME": ["テーマ"]},
        "owner_pick": owner,
        "signals": signals,
        "signal_reasons": {},
        "research_status": "NOT_STARTED",
    }
    if dates is not None:
        item["evidence_sources"] = [
            {"source": "NEWS_THEME", "reference": f"ref-{code}-{i}", "dates": {"as_of": value}}
            for i, value in enumerate(dates)
        ]
    return item


def only(result, code):
    return next(item for item in result["candidates"] if item["security_code"] == code)


class PrioritySplitTest(unittest.TestCase):
    def test_null_signal_is_unknown_not_neutral(self):
        signals = {key: None for key in SIGNAL_KEYS}
        signals["investment_relevance"] = 80
        item = only(build_selector([row("1001", signals)], config=CONFIG, as_of=AS_OF), "1001")
        # A neutral 50 for the four nulls would give 80*0.3 + 50*0.7 = 59.
        self.assertEqual(80.0, item["attractiveness"])
        self.assertEqual(item["total_priority"], item["attractiveness"])
        self.assertEqual(0.3, item["coverage"])
        self.assertEqual({"confirmed": 0.3, "applicable": 1.0}, item["coverage_weights"])
        self.assertEqual(["investment_relevance"], item["signals_confirmed"])
        self.assertEqual(
            ["change_signal", "research_gap", "theme_relevance", "valuation_interest"],
            item["signals_unknown"],
        )
        self.assertEqual([], item["signals_weight_zero"])

    def test_confirming_a_signal_raises_coverage_even_if_attractiveness_falls(self):
        # 4204 type: one signal goes null -> 35. Attractiveness may go down;
        # coverage must go up.
        before = {key: None for key in SIGNAL_KEYS}
        before["investment_relevance"] = 60
        after = dict(before, change_signal=35)
        first = only(build_selector([row("4204", before)], config=CONFIG, as_of=AS_OF), "4204")
        second = only(build_selector([row("4204", after)], config=CONFIG, as_of=AS_OF), "4204")
        self.assertLess(second["attractiveness"], first["attractiveness"])
        self.assertGreater(second["coverage"], first["coverage"])
        self.assertEqual(0.55, second["coverage"])
        self.assertLess(
            second["research_priority_basis"]["information_gap"],
            first["research_priority_basis"]["information_gap"],
        )

    def test_all_null_has_no_attractiveness_and_zero_coverage(self):
        item = only(
            build_selector([row("2002", {key: None for key in SIGNAL_KEYS})], config=CONFIG, as_of=AS_OF), "2002"
        )
        self.assertIsNone(item["attractiveness"])
        self.assertIsNone(item["total_priority"])
        self.assertEqual(0.0, item["coverage"])
        self.assertEqual([], item["signals_confirmed"])
        self.assertEqual(list(SIGNAL_KEYS), item["signals_unknown"])
        basis = item["research_priority_basis"]
        self.assertFalse(basis["attractiveness_known"])
        self.assertEqual(0.0, basis["attractiveness_term"])
        # gap 1 and no dated evidence (staleness 1): 100 * (0.45 + 0.35).
        self.assertEqual(80.0, item["research_priority"])

    def test_zero_weight_signal_is_outside_coverage(self):
        config = deepcopy(CONFIG)
        config["weights"]["valuation_interest"] = 0
        signals = {key: None for key in SIGNAL_KEYS}
        signals["investment_relevance"] = 70
        signals["valuation_interest"] = 99  # weight 0: neither counted nor unknown
        item = only(build_selector([row("3003", signals)], config=config, as_of=AS_OF), "3003")
        self.assertEqual(["valuation_interest"], item["signals_weight_zero"])
        self.assertNotIn("valuation_interest", item["signals_confirmed"])
        self.assertNotIn("valuation_interest", item["signals_unknown"])
        self.assertEqual({"confirmed": 0.3, "applicable": 0.9}, item["coverage_weights"])
        self.assertEqual(round(0.3 / 0.9, 4), item["coverage"])
        self.assertEqual(70.0, item["attractiveness"])

    def test_order_and_existing_values_are_unchanged(self):
        rows = [
            row("1111", {"investment_relevance": 90, "change_signal": None, "research_gap": None,
                         "theme_relevance": None, "valuation_interest": None}),
            row("2222", {key: 70 for key in SIGNAL_KEYS}, dates=["2026-12-08"]),
            row("3333", {key: None for key in SIGNAL_KEYS}),
            row("4444", {key: 40 for key in SIGNAL_KEYS}, dates=["2026-06-01"], owner=True),
        ]
        result = build_selector(deepcopy(rows), config=CONFIG, as_of=AS_OF)
        self.assertEqual(
            ["1111", "2222", "4444", "3333"], [item["security_code"] for item in result["ranked_candidates"]]
        )
        self.assertEqual(["4444"], [item["security_code"] for item in result["owner_picks"]])
        for item in result["ranked_candidates"]:
            self.assertEqual(item["total_priority"], item["attractiveness"])
        # research_priority is a separate value and does not drive the ranking:
        # the all-unknown candidate (3333) is last in the ranking but above the
        # fully confirmed ones by research priority.
        research = {item["security_code"]: item["research_priority"] for item in result["candidates"]}
        self.assertGreater(research["3333"], research["2222"])
        self.assertGreater(research["3333"], research["4444"])
        by_research = sorted(result["candidates"], key=lambda item: -item["research_priority"])
        self.assertIn("投資判断・買い候補の順位ではない", result["priority_field_notes"]["research_priority"])
        self.assertIn("投資判断・買い候補の順位ではない", by_research[0]["research_priority_basis"]["note"])

    def test_freshness_reports_oldest_and_newest_dated_evidence(self):
        item = only(
            build_selector(
                [row("5005", {key: 50 for key in SIGNAL_KEYS}, dates=["2026-11-01", "2026-12-07", "not-a-date"])],
                config=CONFIG,
                as_of=AS_OF,
            ),
            "5005",
        )
        self.assertEqual(
            {
                "oldest_observed_at": "2026-11-01",
                "newest_observed_at": "2026-12-07",
                "newest_age_days": 2,
                "dated_count": 2,
                "undated_count": 1,
            },
            item["freshness"],
        )
        self.assertEqual(round(2 / 90, 4), item["research_priority_basis"]["staleness"])
        self.assertEqual(1.0, item["coverage"])

    def test_older_evidence_raises_research_priority(self):
        signals = {key: 50 for key in SIGNAL_KEYS}
        result = build_selector(
            [row("6001", signals, dates=["2026-12-09"]), row("6002", signals, dates=["2026-07-01"])],
            config=CONFIG,
            as_of=AS_OF,
        )
        fresh, old = only(result, "6001"), only(result, "6002")
        self.assertEqual(fresh["attractiveness"], old["attractiveness"])
        self.assertEqual(1.0, old["research_priority_basis"]["staleness"])  # capped at freshness_days
        self.assertGreater(old["research_priority"], fresh["research_priority"])
        self.assertEqual(10.0, fresh["research_priority"])  # 100 * 0.20 * 0.5


if __name__ == "__main__":
    unittest.main()
