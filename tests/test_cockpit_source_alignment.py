from __future__ import annotations

import copy
import unittest

from scripts.cockpit_source_alignment import (
    ALIGNED,
    AS_OF_AFTER_DATASET,
    AS_OF_INVALID,
    AS_OF_MISSING,
    AS_OF_OUT_OF_RANGE,
    AS_OF_TIMEZONE_UNKNOWN,
    BEHIND,
    DATASET_AS_OF_INVALID,
    MIXED_DATES,
    NONE_COMPARABLE,
    NOT_COMPARABLE,
    RESULT_OK,
    RESULT_PARTIAL,
    RESULT_UNKNOWN,
    SAME_DAY,
    SOURCE_CONFLICT,
    SOURCE_ROW_INVALID,
    SOURCE_STATUS_INVALID,
    SOURCES_MISSING,
    STATUS_NOT_OK,
    explain_source_alignment,
)


def row(name: str, as_of: str | None = "2026-11-27", status: str = "OK", reason: str | None = None) -> dict:
    """Synthetic Morning Dataset source_status row."""

    return {"name": name, "source": f"synthetic/{name}", "source_reference": f"synthetic/{name}", "as_of": as_of, "status": status, "reason": reason}


def dataset(rows: list, as_of: str = "2026-11-27") -> dict:
    return {"as_of": as_of, "source_status": rows}


class ExplainSourceAlignmentTest(unittest.TestCase):
    def by_name(self, result: dict) -> dict:
        return {entry["name"]: entry for entry in result["sources"]}

    # --- normal ------------------------------------------------------

    def test_all_sources_same_day(self):
        result = explain_source_alignment(dataset([row("market"), row("events")]))
        self.assertEqual(RESULT_OK, result["result_status"])
        self.assertEqual(ALIGNED, result["alignment"])
        self.assertEqual([{"base_date": "2026-11-27", "lag_days": 0, "sources": ["events", "market"]}], result["date_groups"])
        for entry in result["sources"]:
            self.assertEqual(SAME_DAY, entry["alignment"])
            self.assertEqual(0, entry["lag_days"])
        self.assertTrue(result["display_only"])
        self.assertIn("売買判断の基準ではありません", result["disclaimer"])

    def test_mixed_dates_are_explained_not_rejected(self):
        rows = [row("market"), row("portfolio", "2026-11-26"), row("sector_rotation", "2026-11-20")]
        result = explain_source_alignment(dataset(rows))
        self.assertEqual(RESULT_OK, result["result_status"])
        self.assertEqual(MIXED_DATES, result["alignment"])
        entries = self.by_name(result)
        self.assertEqual(BEHIND, entries["portfolio"]["alignment"])
        self.assertEqual(1, entries["portfolio"]["lag_days"])
        self.assertEqual(7, entries["sector_rotation"]["lag_days"])
        self.assertEqual(["2026-11-27", "2026-11-26", "2026-11-20"], [g["base_date"] for g in result["date_groups"]])

    def test_lag_is_calendar_days_without_trading_day_inference(self):
        # Friday data on a Monday dataset is 3 calendar days; no weekend inference.
        result = explain_source_alignment(dataset([row("market", "2026-11-27")], as_of="2026-11-30"))
        entry = self.by_name(result)["market"]
        self.assertEqual(BEHIND, entry["alignment"])
        self.assertEqual(3, entry["lag_days"])

    def test_all_sources_sharing_older_date_are_aligned_with_lag(self):
        result = explain_source_alignment(dataset([row("a", "2026-11-26"), row("b", "2026-11-26")]))
        self.assertEqual(ALIGNED, result["alignment"])
        self.assertEqual(1, result["date_groups"][0]["lag_days"])

    def test_offset_datetime_converted_to_jst_date(self):
        # 2026-11-26T15:30Z is 2026-11-27 00:30 JST.
        result = explain_source_alignment(dataset([row("market", "2026-11-26T15:30:00Z")]))
        entry = self.by_name(result)["market"]
        self.assertEqual("2026-11-27", entry["base_date"])
        self.assertEqual(SAME_DAY, entry["alignment"])
        self.assertTrue(entry["datetime_converted_to_jst"])

    def test_jst_midnight_boundary(self):
        result = explain_source_alignment(dataset([row("a", "2026-11-26T14:59:59Z"), row("b", "2026-11-26T15:00:00Z")]))
        entries = self.by_name(result)
        self.assertEqual(1, entries["a"]["lag_days"])
        self.assertEqual(0, entries["b"]["lag_days"])

    # --- unverified is never OK --------------------------------------

    def test_non_ok_status_is_not_comparable_even_with_same_date(self):
        rows = [row("market"), row("events", status="STALE", reason="1 day old"), row("capital", None, "MISSING", "absent")]
        result = explain_source_alignment(dataset(rows))
        self.assertEqual(RESULT_PARTIAL, result["result_status"])
        self.assertEqual(ALIGNED, result["alignment"])
        entries = self.by_name(result)
        self.assertEqual(NOT_COMPARABLE, entries["events"]["alignment"])
        self.assertEqual([STATUS_NOT_OK], entries["events"]["not_comparable_reasons"])
        self.assertEqual("1 day old", entries["events"]["reason"])
        self.assertEqual([STATUS_NOT_OK, AS_OF_MISSING], entries["capital"]["not_comparable_reasons"])
        self.assertEqual(["market"], result["comparable_sources"])
        self.assertEqual(["capital", "events"], result["not_comparable_sources"])

    def test_partial_status_is_not_comparable(self):
        entry = self.by_name(explain_source_alignment(dataset([row("watchlist", status="PARTIAL", reason="x")])))["watchlist"]
        self.assertEqual(NOT_COMPARABLE, entry["alignment"])

    def test_ok_status_without_as_of_is_not_comparable(self):
        for missing in (None, "", "   "):
            entry = self.by_name(explain_source_alignment(dataset([row("market", missing)])))["market"]
            self.assertEqual([AS_OF_MISSING], entry["not_comparable_reasons"], missing)
            self.assertIsNone(entry["lag_days"])

    def test_invalid_and_naive_as_of(self):
        rows = [row("a", "2026-13-01"), row("b", "2026/11/27"), row("c", "2026-11-27T09:00:00"), row("d", 20261127)]
        entries = self.by_name(explain_source_alignment(dataset(rows)))
        self.assertEqual([AS_OF_INVALID], entries["a"]["not_comparable_reasons"])
        self.assertEqual([AS_OF_INVALID], entries["b"]["not_comparable_reasons"])
        self.assertEqual([AS_OF_TIMEZONE_UNKNOWN], entries["c"]["not_comparable_reasons"])
        self.assertEqual([AS_OF_INVALID], entries["d"]["not_comparable_reasons"])

    def test_no_comparable_sources(self):
        result = explain_source_alignment(dataset([row("a", status="MISSING", reason="x")]))
        self.assertEqual(NONE_COMPARABLE, result["alignment"])
        self.assertEqual([], result["date_groups"])

    def test_empty_source_set_is_unknown_missing(self):
        for rows in ([], ["x", {"status": "OK"}]):
            empty = explain_source_alignment(dataset(rows))
            self.assertEqual(RESULT_UNKNOWN, empty["result_status"], rows)
            self.assertEqual(NONE_COMPARABLE, empty["alignment"])
            self.assertEqual(SOURCES_MISSING, empty["problems"][-1]["problem"])
            self.assertEqual([], empty["sources"])
            self.assertEqual(set(explain_source_alignment(dataset([row("a")])).keys()), set(empty.keys()))

    # --- contradictions ----------------------------------------------

    def test_source_dated_after_dataset_is_contradiction(self):
        entry = self.by_name(explain_source_alignment(dataset([row("market", "2026-11-28")])))["market"]
        self.assertEqual(NOT_COMPARABLE, entry["alignment"])
        self.assertEqual([AS_OF_AFTER_DATASET], entry["not_comparable_reasons"])

    def test_duplicate_names_with_different_rows_conflict(self):
        result = explain_source_alignment(dataset([row("market"), row("market", "2026-11-26")]))
        entry = self.by_name(result)["market"]
        self.assertEqual([SOURCE_CONFLICT], entry["not_comparable_reasons"])
        self.assertEqual(NONE_COMPARABLE, result["alignment"])

    def test_identical_duplicate_rows_are_one_source(self):
        result = explain_source_alignment(dataset([row("market"), row("market")]))
        self.assertEqual(1, len(result["sources"]))
        self.assertEqual(SAME_DAY, result["sources"][0]["alignment"])

    def test_invalid_rows_reported(self):
        rows = ["x", None, {"as_of": "2026-11-27", "status": "OK"}, row("m", status="GOOD"), row("ok")]
        result = explain_source_alignment(dataset(rows))
        self.assertEqual(RESULT_PARTIAL, result["result_status"])
        self.assertEqual([0, 1, 2, 3], [p["index"] for p in result["problems"]])
        self.assertTrue(all(p["problem"] == SOURCE_ROW_INVALID for p in result["problems"]))
        entries = self.by_name(result)
        self.assertEqual(["m", "ok"], sorted(entries))
        self.assertEqual([SOURCE_ROW_INVALID], entries["m"]["not_comparable_reasons"])
        self.assertEqual(SAME_DAY, entries["ok"]["alignment"])

    def test_valid_and_invalid_rows_with_same_name_conflict(self):
        for bad_status in ("GOOD", None, ["OK"], {"v": "OK"}, 1):
            result = explain_source_alignment(dataset([row("market"), row("market", status=bad_status), row("ok")]))
            entries = self.by_name(result)
            self.assertEqual(NOT_COMPARABLE, entries["market"]["alignment"], bad_status)
            self.assertEqual([SOURCE_CONFLICT], entries["market"]["not_comparable_reasons"])
            self.assertEqual(["ok"], result["comparable_sources"])
            self.assertEqual(RESULT_PARTIAL, result["result_status"])
            self.assertEqual([1], [p["index"] for p in result["problems"]])

    def test_unconvertible_datetime_is_out_of_range(self):
        for edge in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00+09:00"):
            entry = self.by_name(explain_source_alignment(dataset([row("market", edge)])))["market"]
            self.assertEqual(NOT_COMPARABLE, entry["alignment"], edge)
            self.assertEqual([AS_OF_OUT_OF_RANGE], entry["not_comparable_reasons"])
            self.assertIsNone(entry["base_date"])

    # --- dataset-level fail-closed -----------------------------------

    def test_invalid_dataset_is_unknown(self):
        for bad in (None, "x", {"source_status": []}, {"as_of": "2026-11-27T00:00:00+09:00", "source_status": []}, {"as_of": "2026-02-30", "source_status": []}):
            result = explain_source_alignment(bad)
            self.assertEqual(RESULT_UNKNOWN, result["result_status"], bad)
            self.assertIn(DATASET_AS_OF_INVALID, [p["problem"] for p in result["problems"]])
            self.assertIsNone(result["alignment"])
            # Same keys as the successful path, so callers never hit KeyError.
            self.assertEqual([], result["comparable_sources"])
            self.assertEqual([], result["not_comparable_sources"])
            self.assertEqual(set(explain_source_alignment(dataset([])).keys()), set(result.keys()))
        result = explain_source_alignment({"as_of": "2026-11-27", "source_status": {"market": {}}})
        self.assertEqual([SOURCE_STATUS_INVALID], [p["problem"] for p in result["problems"]])

    # --- contract properties -----------------------------------------

    def test_inputs_not_mutated_and_deterministic(self):
        payload = dataset([row("b", "2026-11-26"), row("a"), row("c", status="STALE", reason="r")])
        frozen = copy.deepcopy(payload)
        first = explain_source_alignment(payload)
        self.assertEqual(frozen, payload)
        reordered = dataset(list(reversed(payload["source_status"])))
        self.assertEqual(first, explain_source_alignment(reordered))
        self.assertEqual(["a", "b", "c"], [e["name"] for e in first["sources"]])

    def test_no_threshold_or_signal_fields(self):
        result = explain_source_alignment(dataset([row("a", "2026-01-01")]))
        flat = repr(result).lower()
        for forbidden in ("threshold", "signal", "buy", "sell", "too_old", "fresh"):
            self.assertNotIn(forbidden, flat)


if __name__ == "__main__":
    unittest.main()
