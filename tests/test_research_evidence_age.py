from __future__ import annotations

import copy
import dataclasses
import unittest

from datetime import datetime

from scripts.evidence_provenance import SourceRecord, deterministic_source_id
from scripts.research_evidence_age import (
    TIMESTAMP_UNPARSEABLE,
    _summarize,
    AS_OF_INVALID,
    CHECK_CONFLICT,
    CHECKED_BEFORE_PUBLISHED,
    CHECKED_IN_FUTURE,
    PUBLISHED_IN_FUTURE,
    SOURCE_INVALID,
    SOURCES_INVALID,
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNKNOWN,
    compute_evidence_age,
)

AS_OF = "2026-11-29T09:00:00+09:00"


def source(
    ref: str = "synthetic://ir/2026-q2",
    *,
    published_at: str = "2026-11-01T15:00:00+09:00",
    observed_at: str = "2026-11-20T10:00:00+09:00",
    status: str = "CURRENT",
    authority: str = "PRIMARY",
) -> dict:
    """Synthetic canonical SourceRecord mapping (no real company data)."""

    return {
        "source_type": "IR",
        "publisher": "合成株式会社",
        "published_at": published_at,
        "observed_at": observed_at,
        "canonical_ref": ref,
        "authority": authority,
        "status": status,
    }


def sid(ref: str = "synthetic://ir/2026-q2", published_at: str = "2026-11-01T15:00:00+09:00") -> str:
    return deterministic_source_id(
        source_type="IR", publisher="合成株式会社", published_at=published_at, canonical_ref=ref
    )


class ComputeEvidenceAgeTest(unittest.TestCase):
    def only(self, result: dict) -> dict:
        self.assertEqual(1, len(result["sources"]), result)
        return result["sources"][0]

    # --- normal ------------------------------------------------------

    def test_published_and_checked_ages_are_separate(self):
        result = compute_evidence_age(as_of=AS_OF, sources=[source()])
        self.assertEqual(STATUS_OK, result["status"])
        entry = self.only(result)
        self.assertEqual(sid(), entry["source_id"])
        self.assertEqual(STATUS_OK, entry["status"])
        self.assertEqual(28, entry["published_age_days"])
        self.assertEqual(9, entry["checked_age_days"])
        self.assertEqual("CURRENT", entry["check_state"])
        self.assertEqual(1, entry["check_count"])
        self.assertTrue(result["display_only"])
        self.assertIn("有効期限", result["disclaimer"])

    def test_no_threshold_label_is_added(self):
        old = source(published_at="2020-01-01T00:00:00+09:00", observed_at="2020-01-02T00:00:00+09:00")
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[old]))
        self.assertEqual(STATUS_OK, entry["status"])
        flat = repr(entry).upper()
        for forbidden in ("STALE", "FRESH", "EXPIRED", "BUY", "SELL", "SIGNAL"):
            self.assertNotIn(forbidden, flat)

    def test_repeated_checks_fold_into_latest(self):
        checks = [
            source(observed_at="2026-11-05T10:00:00+09:00"),
            source(observed_at="2026-11-25T10:00:00+09:00", status="SUPERSEDED"),
            source(observed_at="2026-11-15T10:00:00+09:00"),
        ]
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=checks))
        self.assertEqual(3, entry["check_count"])
        self.assertEqual(4, entry["checked_age_days"])
        self.assertEqual("SUPERSEDED", entry["check_state"])
        self.assertEqual("2026-11-25T01:00:00+00:00", entry["last_checked_at"])

    def test_identical_duplicate_check_counts_once(self):
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[source(), source()]))
        self.assertEqual(STATUS_OK, entry["status"])
        self.assertEqual(1, entry["check_count"])

    def test_same_instant_with_different_offset_is_one_check(self):
        utc = source(observed_at="2026-11-20T01:00:00Z")
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[source(), utc]))
        self.assertEqual(1, entry["check_count"])

    def test_unavailable_state_is_reported_not_judged(self):
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[source(status="UNAVAILABLE")]))
        self.assertEqual(STATUS_OK, entry["status"])
        self.assertEqual("UNAVAILABLE", entry["check_state"])

    def test_distinct_sources_sorted_by_id(self):
        result = compute_evidence_age(as_of=AS_OF, sources=[source("synthetic://b"), source("synthetic://a")])
        ids = [entry["source_id"] for entry in result["sources"]]
        self.assertEqual(sorted(ids), ids)
        self.assertEqual({STATUS_OK: 2, STATUS_UNKNOWN: 0}, result["counts"])

    # --- boundaries --------------------------------------------------

    def test_same_jst_day_is_zero(self):
        same_day = source(published_at="2026-11-29T00:30:00+09:00", observed_at="2026-11-29T08:00:00+09:00")
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[same_day]))
        self.assertEqual(0, entry["published_age_days"])
        self.assertEqual(0, entry["checked_age_days"])

    def test_jst_date_boundary_from_utc_timestamps(self):
        # 2026-11-28T14:59Z is 23:59 JST on 11-28; 15:00Z is 00:00 JST on 11-29.
        before_midnight = source(published_at="2026-11-28T14:59:00Z", observed_at="2026-11-28T14:59:00Z")
        at_midnight = source("synthetic://other", published_at="2026-11-28T15:00:00Z", observed_at="2026-11-28T15:00:00Z")
        result = compute_evidence_age(as_of=AS_OF, sources=[before_midnight, at_midnight])
        ages = {entry["canonical_ref"]: entry["published_age_days"] for entry in result["sources"]}
        self.assertEqual({"synthetic://ir/2026-q2": 1, "synthetic://other": 0}, ages)

    def test_check_exactly_at_publication_is_valid(self):
        at_pub = source(observed_at="2026-11-01T15:00:00+09:00")
        self.assertEqual(STATUS_OK, self.only(compute_evidence_age(as_of=AS_OF, sources=[at_pub]))["status"])

    def test_check_exactly_at_as_of_is_valid(self):
        at_as_of = source(observed_at=AS_OF)
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[at_as_of]))
        self.assertEqual(0, entry["checked_age_days"])

    # --- future / contradictions --------------------------------------

    def test_future_publication_is_unknown(self):
        future = source(published_at="2026-12-01T09:00:00+09:00", observed_at="2026-12-01T10:00:00+09:00")
        result = compute_evidence_age(as_of=AS_OF, sources=[future])
        self.assertEqual(STATUS_PARTIAL, result["status"])
        entry = self.only(result)
        self.assertEqual(STATUS_UNKNOWN, entry["status"])
        self.assertIn(PUBLISHED_IN_FUTURE, entry["reasons"])
        self.assertIsNone(entry["published_age_days"])
        self.assertIsNone(entry["checked_age_days"])

    def test_future_check_is_unknown(self):
        checks = [source(), source(observed_at="2026-11-30T09:00:00+09:00")]
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=checks))
        self.assertEqual(STATUS_UNKNOWN, entry["status"])
        self.assertEqual([CHECKED_IN_FUTURE], entry["reasons"])

    def test_check_before_publication_is_unknown(self):
        early = source(observed_at="2026-10-31T09:00:00+09:00")
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[early]))
        self.assertEqual([CHECKED_BEFORE_PUBLISHED], entry["reasons"])

    def test_disagreeing_checks_at_same_instant_conflict(self):
        checks = [source(), source(status="CORRECTED")]
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=checks))
        self.assertEqual(STATUS_UNKNOWN, entry["status"])
        self.assertEqual([CHECK_CONFLICT], entry["reasons"])
        self.assertEqual(["2026-11-20T01:00:00+00:00"], entry["conflicting_checks"])
        authority = [source(), source(authority="SECONDARY")]
        self.assertEqual([CHECK_CONFLICT], self.only(compute_evidence_age(as_of=AS_OF, sources=authority))["reasons"])

    # --- missing / invalid --------------------------------------------

    def test_missing_dates_are_invalid_records(self):
        no_pub = source()
        del no_pub["published_at"]
        no_check = source()
        del no_check["observed_at"]
        naive = source(observed_at="2026-11-20T10:00:00")
        result = compute_evidence_age(as_of=AS_OF, sources=[no_pub, no_check, naive, "x", None])
        self.assertEqual(STATUS_PARTIAL, result["status"])
        self.assertEqual([0, 1, 2, 3, 4], [p["index"] for p in result["problems"]])
        self.assertTrue(all(p["problem"] == SOURCE_INVALID for p in result["problems"]))
        self.assertEqual([], result["sources"])

    def test_forged_source_id_is_invalid(self):
        forged = source()
        forged["source_id"] = "source:000000000000000000000000"
        result = compute_evidence_age(as_of=AS_OF, sources=[forged, source("synthetic://ok")])
        self.assertEqual(STATUS_PARTIAL, result["status"])
        self.assertEqual(1, len(result["sources"]))

    def test_invalid_as_of_or_sources_is_unknown(self):
        for bad in (None, "2026-11-29", "2026-11-29T09:00:00", "not-a-date", 20261129):
            result = compute_evidence_age(as_of=bad, sources=[source()])
            self.assertEqual(STATUS_UNKNOWN, result["status"], bad)
            self.assertEqual(AS_OF_INVALID, result["problems"][0]["problem"])
            self.assertEqual([], result["sources"])
        result = compute_evidence_age(as_of=AS_OF, sources={"a": source()})
        self.assertEqual(STATUS_UNKNOWN, result["status"])
        self.assertEqual(SOURCES_INVALID, result["problems"][0]["problem"])

    def test_empty_sources_is_ok_and_empty(self):
        result = compute_evidence_age(as_of=AS_OF, sources=[])
        self.assertEqual(STATUS_OK, result["status"])
        self.assertEqual([], result["sources"])

    def test_folding_does_not_rely_on_upstream_canonical_form(self):
        # Bypass SourceRecord canonicalization to guard the local normalization.
        record = SourceRecord.from_mapping(source())
        jst = dataclasses.replace(record, observed_at="2026-11-20T10:00:00+09:00")
        utc = dataclasses.replace(record, observed_at="2026-11-20T01:00:00Z")
        entry = _summarize([jst, utc], datetime.fromisoformat(AS_OF))
        self.assertEqual(STATUS_OK, entry["status"])
        self.assertEqual(1, entry["check_count"])
        self.assertEqual("2026-11-20T01:00:00+00:00", entry["last_checked_at"])

    def test_unparseable_timestamp_is_unknown_not_crash(self):
        record = SourceRecord.from_mapping(source())
        broken = dataclasses.replace(record, observed_at="not-a-time")
        entry = _summarize([record, broken], datetime.fromisoformat(AS_OF))
        self.assertEqual(STATUS_UNKNOWN, entry["status"])
        self.assertEqual([TIMESTAMP_UNPARSEABLE], entry["reasons"])
        bad_pub = dataclasses.replace(record, published_at="2026-11-01T15:00:00")
        self.assertEqual([TIMESTAMP_UNPARSEABLE], _summarize([bad_pub], datetime.fromisoformat(AS_OF))["reasons"])

    def test_unconvertible_as_of_is_unknown(self):
        for edge in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00+09:00"):
            result = compute_evidence_age(as_of=edge, sources=[source()])
            self.assertEqual(STATUS_UNKNOWN, result["status"], edge)
            self.assertEqual(AS_OF_INVALID, result["problems"][0]["problem"])
            self.assertEqual([], result["sources"])

    def test_unconvertible_source_timestamps_are_unknown_or_invalid(self):
        # Accepted by SourceRecord, but cannot be placed in JST: UNKNOWN, no crash.
        entry = self.only(compute_evidence_age(as_of=AS_OF, sources=[source(observed_at="9999-12-31T23:59:59Z")]))
        self.assertEqual(STATUS_UNKNOWN, entry["status"])
        self.assertEqual([TIMESTAMP_UNPARSEABLE], entry["reasons"])
        # Rejected while normalizing: reported as an invalid source, no crash.
        result = compute_evidence_age(
            as_of=AS_OF, sources=[source(published_at="0001-01-01T00:00:00+09:00"), source("synthetic://ok")]
        )
        self.assertEqual(STATUS_PARTIAL, result["status"])
        self.assertEqual(SOURCE_INVALID, result["problems"][0]["problem"])
        self.assertEqual(1, len(result["sources"]))
        self.assertEqual(STATUS_OK, result["sources"][0]["status"])

    # --- contract properties -----------------------------------------

    def test_inputs_not_mutated_and_deterministic(self):
        sources = [source("synthetic://b"), source(), source(observed_at="2026-11-22T10:00:00+09:00")]
        frozen = copy.deepcopy(sources)
        first = compute_evidence_age(as_of=AS_OF, sources=sources)
        self.assertEqual(frozen, sources)
        self.assertEqual(first, compute_evidence_age(as_of=AS_OF, sources=list(reversed(sources))))


if __name__ == "__main__":
    unittest.main()
