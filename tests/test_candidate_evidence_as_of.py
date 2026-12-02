"""#1234: candidate rows carry the date of their selection evidence.

``evidence_as_of`` is the newest usable observation date among a candidate's
selection evidence (signal row publication / update date, research date).
Undated, malformed and future dates are never counted, and U4 reads the new
field first while older datasets keep the research-date behaviour.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts import dev_metrics_utility as du
from scripts.candidate_selector import build_selector, date_evidence
from scripts.candidate_selector_signal_sources import load_structured_candidates

AS_OF = date(2026, 12, 2)
CONFIG = {
    "schema_version": 1,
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


def _research_row(code, researched, *, source="RESEARCH_INDEX", status="CURRENT"):
    return {
        "security_code": code,
        "company_name": f"Company {code}",
        "candidate_sources": [source],
        "source_reasons": {source: [f"Company Research exists: 03_Companies/{code}.md"]},
        "research_status": status,
        "last_researched_at": researched,
    }


class SignalRowEvidenceTests(unittest.TestCase):
    def _load(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "earnings-change.json"
            path.write_text(json.dumps({"candidates": rows}), encoding="utf-8")
            loaded, status = load_structured_candidates(path, source="EARNINGS_CHANGE")
            return loaded, status, path

    def test_signal_row_keeps_reference_and_raw_dates(self):
        rows, status, path = self._load([
            {"security_code": "7011", "company_name": "A", "reason": "r",
             "signals": {"change_signal": 70}, "disclosed_at": "2026-11-06", "updated_at": "2026-12-01"},
        ])
        self.assertEqual("OK", status["status"])
        self.assertEqual(
            [{"source": "EARNINGS_CHANGE", "reference": f"{path.as_posix()}#candidates[0]",
              "dates": {"disclosed_at": "2026-11-06", "updated_at": "2026-12-01"}}],
            rows[0]["evidence_sources"],
        )

    def test_malformed_date_does_not_reject_the_row(self):
        rows, status, _ = self._load([
            {"security_code": "7011", "company_name": "A", "reason": "r", "disclosed_at": 20261106},
        ])
        self.assertEqual("OK", status["status"])
        result = build_selector(rows, config=CONFIG, as_of=AS_OF)
        row = result["candidates"][0]
        self.assertIsNone(row["evidence_as_of"])
        self.assertTrue(row["evidence_has_undated"])
        self.assertEqual("UNDATED", row["evidence_sources"][0]["date_state"])


class EvidenceDatingTests(unittest.TestCase):
    def test_newest_date_across_sources_after_merge(self):
        signal = {
            "security_code": "6622", "company_name": "B", "candidate_sources": ["EARNINGS_CHANGE"],
            "source_reasons": {"EARNINGS_CHANGE": ["r"]},
            "evidence_sources": [{"source": "EARNINGS_CHANGE", "reference": "e.json#candidates[2]",
                                  "dates": {"disclosed_at": "2026-11-05", "updated_at": "2026-12-01T14:00:00Z"}}],
        }
        result = build_selector([_research_row("6622", "2026-08-06", status="STALE"), signal],
                                config=CONFIG, as_of=AS_OF)
        row = result["candidates"][0]
        self.assertEqual("2026-12-01", row["evidence_as_of"])
        self.assertFalse(row["evidence_has_undated"])
        by_source = {item["source"]: item for item in row["evidence_sources"]}
        self.assertEqual("2026-08-06", by_source["RESEARCH_INDEX"]["observed_at"])
        self.assertEqual("2026-12-01", by_source["EARNINGS_CHANGE"]["observed_at"])
        # last_researched_at keeps its meaning (research note only).
        self.assertEqual("2026-08-06", row["last_researched_at"])

    def test_missing_dates_are_kept_as_undated_evidence(self):
        owner = {"security_code": "6232", "company_name": "C", "candidate_sources": ["OWNER_PICK"],
                 "source_reasons": {"OWNER_PICK": ["owner"]}, "owner_pick": True}
        result = build_selector([owner, _research_row("6232", "2026-11-30")], config=CONFIG, as_of=AS_OF)
        row = result["candidates"][0]
        self.assertEqual("2026-11-30", row["evidence_as_of"])
        self.assertTrue(row["evidence_has_undated"])
        states = {item["source"]: item["date_state"] for item in row["evidence_sources"]}
        self.assertEqual({"OWNER_PICK": "UNDATED", "RESEARCH_INDEX": "DATED"}, states)

    def test_no_dated_evidence_gives_null(self):
        result = build_selector([_research_row("6758", None, status="STALE")], config=CONFIG, as_of=AS_OF)
        row = result["candidates"][0]
        self.assertIsNone(row["evidence_as_of"])
        self.assertTrue(row["evidence_has_undated"])

    def test_future_dates_are_not_counted(self):
        items = [
            {"source": "NEWS_THEME", "reference": "n", "dates": {"updated_at": "2026-12-05"}},
            {"source": "EARNINGS_CHANGE", "reference": "e",
             "dates": {"disclosed_at": "2026-11-13", "updated_at": "2026-12-03"}},
        ]
        newest, dated, has_undated = date_evidence(items, as_of=AS_OF)
        self.assertEqual("2026-11-13", newest)
        self.assertTrue(has_undated)
        self.assertEqual("FUTURE_ONLY", dated[0]["date_state"])
        self.assertEqual(["updated_at"], dated[0]["ignored_future_dates"])
        self.assertEqual(("DATED", ["updated_at"]), (dated[1]["date_state"], dated[1]["ignored_future_dates"]))

    def test_malformed_date_forms_are_not_dates(self):
        for value in ("20261201", "2026-13-01", "2026-12-01x", "2026-12-01GARBAGE", "x2026-12-01", "", None, 3,
                      # #1234 review P3: free text or an invalid time after the date.
                      "2026-12-01 garbage", "2026-12-01Tgarbage", "2026-12-01T25:00", "2026-12-01 12:60",
                      "2026-12-01T12:00+9"):
            with self.subTest(value=value):
                newest, _, has_undated = date_evidence(
                    [{"source": "S", "reference": None, "dates": {"updated_at": value}}], as_of=AS_OF)
                self.assertIsNone(newest)
                self.assertTrue(has_undated)

    def test_valid_timestamp_forms_keep_declared_date(self):
        for value in ("2026-12-01T14:00:00Z", "2026-12-01 23:30", "2026-12-01T23:30:00.5+09:00",
                      "2026-12-01T00:10:00-05:00"):
            with self.subTest(value=value):
                newest, _, has_undated = date_evidence(
                    [{"source": "S", "reference": None, "dates": {"updated_at": value}}], as_of=AS_OF)
                self.assertEqual("2026-12-01", newest)
                self.assertFalse(has_undated)

    def test_empty_evidence_list_is_undated(self):
        # #1234 review P3: no evidence is not "no undated evidence".
        newest, dated, has_undated = date_evidence([], as_of=AS_OF)
        self.assertEqual((None, [], True), (newest, dated, has_undated))
        explicit = {"security_code": "7011", "company_name": "A", "candidate_sources": ["EARNINGS_CHANGE"],
                    "source_reasons": {"EARNINGS_CHANGE": ["r"]}, "evidence_sources": []}
        row = build_selector([explicit], config=CONFIG, as_of=AS_OF)["candidates"][0]
        self.assertIsNone(row["evidence_as_of"])
        self.assertTrue(row["evidence_has_undated"])

    def test_duplicate_rows_for_same_security_do_not_duplicate_evidence(self):
        row = _research_row("3110", "2026-08-06", status="STALE")
        result = build_selector([row, dict(row)], config=CONFIG, as_of=AS_OF)
        self.assertEqual(1, len(result["candidates"]))
        self.assertEqual(1, len(result["candidates"][0]["evidence_sources"]))

    def test_rerun_on_own_output_is_stable(self):
        signal = {"security_code": "7011", "company_name": "A", "candidate_sources": ["EARNINGS_CHANGE"],
                  "source_reasons": {"EARNINGS_CHANGE": ["r"]},
                  "evidence_sources": [{"source": "EARNINGS_CHANGE", "reference": "e",
                                        "dates": {"updated_at": "2026-12-01"}}]}
        first = build_selector([signal], config=CONFIG, as_of=AS_OF)["candidates"]
        second = build_selector(first, config=CONFIG, as_of=AS_OF)["candidates"]
        self.assertEqual(first[0]["evidence_sources"], second[0]["evidence_sources"])
        self.assertEqual(first[0]["evidence_as_of"], second[0]["evidence_as_of"])
        self.assertEqual(first[0]["evidence_has_undated"], second[0]["evidence_has_undated"])
        # The computed observed_at never becomes a raw date of the next run.
        self.assertEqual({"updated_at": "2026-12-01"}, second[0]["evidence_sources"][0]["dates"])


class U4EvidenceTests(unittest.TestCase):
    def _u4(self, candidates):
        dataset = {
            "as_of": AS_OF.isoformat(),
            "source_status": [{"name": "candidates", "status": "OK"}],
            "candidates": candidates,
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / du.MORNING_DATASET
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dataset), encoding="utf-8")
            return du.metric_u4(Path(tmp), AS_OF)

    def test_evidence_as_of_is_preferred_over_research_date(self):
        u4 = self._u4([
            # Fresh signal evidence; research status NOT_STARTED does not demote it.
            {"security_code": "7011", "status": "NOT_STARTED", "last_researched_at": None,
             "evidence_as_of": "2026-12-01", "evidence_has_undated": False},
            # Older than the 3-day limit in dev-metrics.md.
            {"security_code": "3110", "status": "STALE", "last_researched_at": "2026-08-06",
             "evidence_as_of": "2026-08-06", "evidence_has_undated": False},
            # Key present but null: undated, no fallback to another field.
            {"security_code": "6758", "status": "CURRENT", "last_researched_at": "2026-12-01",
             "evidence_as_of": None, "evidence_has_undated": True},
            # Future evidence date cannot count.
            {"security_code": "9999", "status": "CURRENT", "evidence_as_of": "2026-12-03"},
        ])
        self.assertEqual((1, 4), (u4["numerator"], u4["denominator"]))
        self.assertEqual({"latest_evidence": 1, "stale_evidence": 1, "no_evidence_date": 2}, u4["breakdown"])
        self.assertEqual({"evidence_as_of": 4, "last_researched_at": 0}, u4["date_basis"])
        # A missing evidence_has_undated flag counts as undated (fail-closed).
        self.assertEqual(2, u4["with_undated_evidence"])

    def test_old_rows_keep_research_date_rules(self):
        u4 = self._u4([
            {"security_code": "1111", "status": "CURRENT", "last_researched_at": "2026-12-01"},
            {"security_code": "2222", "status": "NOT_STARTED", "last_researched_at": "2026-12-01"},
        ])
        self.assertEqual({"latest_evidence": 1, "stale_evidence": 1, "no_evidence_date": 0}, u4["breakdown"])
        self.assertEqual({"evidence_as_of": 0, "last_researched_at": 2}, u4["date_basis"])
        self.assertIsNone(u4["with_undated_evidence"])

    def test_boundary_of_age_limit(self):
        limit = du.CANDIDATE_EVIDENCE_MAX_AGE_DAYS
        edge = date.fromordinal(AS_OF.toordinal() - limit).isoformat()
        over = date.fromordinal(AS_OF.toordinal() - limit - 1).isoformat()
        u4 = self._u4([
            {"security_code": "1", "evidence_as_of": edge, "evidence_has_undated": False},
            {"security_code": "2", "evidence_as_of": over, "evidence_has_undated": False},
        ])
        self.assertEqual({"latest_evidence": 1, "stale_evidence": 1, "no_evidence_date": 0}, u4["breakdown"])

    def test_research_note_only_evidence_keeps_research_status_rule(self):
        # #1234 review P3: when the research note is the only dated evidence,
        # a STALE / NOT_STARTED note is not "latest" (same as the legacy rule).
        research_only = [{"source": "RESEARCH_INDEX", "reference": "r", "date_state": "DATED",
                          "observed_at": "2026-12-01", "dates": {"last_researched_at": "2026-12-01"}}]
        with_signal = research_only + [{"source": "EARNINGS_CHANGE", "reference": "e", "date_state": "DATED",
                                        "observed_at": "2026-11-30", "dates": {"updated_at": "2026-11-30"}}]
        u4 = self._u4([
            {"security_code": "1", "status": "STALE", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False, "evidence_sources": research_only},
            {"security_code": "2", "status": "CURRENT", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False, "evidence_sources": research_only},
            # Signal evidence present: the research status does not demote it.
            {"security_code": "3", "status": "NOT_STARTED", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False, "evidence_sources": with_signal},
        ])
        self.assertEqual({"latest_evidence": 2, "stale_evidence": 1, "no_evidence_date": 0}, u4["breakdown"])

    def test_disclosed_at_basis_is_reported_next_to_primary_value(self):
        def source(**dates):
            return [{"source": "EARNINGS_CHANGE", "reference": "e", "date_state": "DATED",
                     "observed_at": max(dates.values()), "dates": dates}]

        u4 = self._u4([
            # Re-checked recently but published long ago: latest by the primary
            # value, stale by publication date.
            {"security_code": "1", "status": "CURRENT", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False,
             "evidence_sources": source(disclosed_at="2026-11-13", updated_at="2026-12-01")},
            {"security_code": "2", "status": "CURRENT", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False,
             "evidence_sources": source(disclosed_at="2026-11-30", updated_at="2026-12-01")},
            # Future publication date cannot count.
            {"security_code": "3", "status": "CURRENT", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False,
             "evidence_sources": source(disclosed_at="2026-12-05", updated_at="2026-12-01")},
            # No publication date at all.
            {"security_code": "4", "status": "CURRENT", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False, "evidence_sources": source(updated_at="2026-12-01")},
        ])
        # The primary value is unchanged by the new basis.
        self.assertEqual((4, 4), (u4["numerator"], u4["denominator"]))
        disclosed = u4["disclosed_at_basis"]
        self.assertEqual("MEASURED", disclosed["status"])
        self.assertEqual((1, 4), (disclosed["numerator"], disclosed["denominator"]))
        self.assertEqual({"latest_disclosure": 1, "stale_disclosure": 1, "no_disclosure_date": 2},
                         disclosed["breakdown"])
        self.assertEqual(0, disclosed["rows_without_evidence_sources"])

    def test_disclosed_at_basis_is_unknown_without_evidence_sources(self):
        u4 = self._u4([
            {"security_code": "1", "status": "CURRENT", "evidence_as_of": "2026-12-01",
             "evidence_has_undated": False},
        ])
        self.assertEqual("UNKNOWN", u4["disclosed_at_basis"]["status"])


if __name__ == "__main__":
    unittest.main()
