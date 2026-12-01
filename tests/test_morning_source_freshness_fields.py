"""#1051 Stage A slice C: structured freshness fields on Morning source_status.

`age_days` / `freshness_limit_days` / `reason_code` are set only when a provider
actually judged STALE because days since as_of exceeded its limit, and carry
the exact numbers used for that judgement. Every other row keeps all three
as null (no inference, no parsing of `reason`, no zero-fill).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.morning_dataset.generator import build_dataset, build_dataset_from_providers
from scripts.morning_dataset.providers.base import ProviderResult
from scripts.morning_dataset.providers.candidate_selector import CandidateSelectorProvider
from scripts.morning_dataset.providers.candidates import CandidatesProvider
from scripts.morning_dataset.providers.capital import CapitalProvider
from scripts.morning_dataset.providers.events import EventsProvider
from scripts.morning_dataset.providers.portfolio import PortfolioProvider
from scripts.morning_dataset.providers.watchlist import WatchlistProvider
from scripts.morning_dataset.schema import FRESHNESS_FIELDS, freshness_field_errors
from scripts.morning_dataset.validator import MorningDatasetValidationError

NULL_FRESHNESS = {"age_days": None, "freshness_limit_days": None, "reason_code": None}

CAPITAL_SCHEMA = """
CREATE TABLE capital_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_at TEXT NOT NULL,
    cash_buying_power REAL, margin_buying_power REAL, cash_ratio REAL,
    margin_exposure REAL, margin_ratio REAL, total_exposure REAL,
    reserve_amount REAL, source TEXT, source_version TEXT
);
"""

CANDIDATES_SCHEMA = """
CREATE TABLE candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    generated_at TEXT NOT NULL, security_code TEXT, horizon TEXT, universe_state TEXT,
    long_score REAL, today_score REAL, risk_score REAL, personal_fit REAL,
    capital_feasibility REAL, rotation_score REAL, rank INTEGER, status TEXT,
    confidence REAL, model_name TEXT, model_version TEXT
);
CREATE TABLE candidate_factors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL, factor_type TEXT, factor_key TEXT,
    value_numeric REAL, value_text TEXT, contribution REAL, polarity TEXT,
    source_reference TEXT
);
"""


def freshness(result: ProviderResult) -> dict:
    meta = result.metadata()
    return {field: meta[field] for field in FRESHNESS_FIELDS}


class FreshnessAssertions(unittest.TestCase):
    def assertAgeStale(self, result: ProviderResult, age_days: int, limit: int) -> None:
        self.assertEqual("STALE", result.status)
        self.assertEqual(
            {"age_days": age_days, "freshness_limit_days": limit, "reason_code": "age_exceeds_limit"},
            freshness(result),
        )
        # The human-readable reason is unchanged (backward compatibility).
        self.assertIn(f"{age_days} days old (freshness limit {limit})", result.reason)

    def assertNullFreshness(self, result: ProviderResult, status: str) -> None:
        self.assertEqual(status, result.status)
        self.assertEqual(NULL_FRESHNESS, freshness(result))


class PortfolioFreshnessTest(FreshnessAssertions):
    def collect_md(self, section_as_of: str | None, today: date):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Current_Status.md"
            header = f"> as_of: {section_as_of}\n" if section_as_of else ""
            path.write_text(f"# Current Status\n\n## Portfolio\n{header}- ダイヘン\n", encoding="utf-8")
            return PortfolioProvider(path, max_age_days=3, today=today).collect()

    def collect_json(self, as_of: str, today: date):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "current.json"
            path.write_text(json.dumps({
                "as_of": as_of,
                "verification_status": "VERIFIED",
                "positions": [{"security_code": "4063", "security_name": "信越化学", "position_type": "cash", "quantity": 100}],
            }, ensure_ascii=False), encoding="utf-8")
            return PortfolioProvider(path, max_age_days=3, today=today).collect()

    def test_markdown_age_stale_carries_exact_numbers(self):
        self.assertAgeStale(self.collect_md("2026-08-04", date(2026, 8, 8)), 4, 3)

    def test_canonical_json_age_stale_carries_exact_numbers(self):
        self.assertAgeStale(self.collect_json("2026-04-08", date(2026, 8, 1)), 115, 3)

    def test_ok_partial_missing_are_null(self):
        self.assertNullFreshness(self.collect_md("2026-08-08", date(2026, 8, 8)), "OK")
        self.assertNullFreshness(self.collect_md("2026-08-05", date(2026, 8, 8)), "OK")  # exactly at limit
        self.assertNullFreshness(self.collect_md(None, date(2026, 8, 8)), "PARTIAL")
        self.assertNullFreshness(self.collect_md("2026-08-10", date(2026, 8, 8)), "PARTIAL")  # future
        missing = PortfolioProvider(Path("/nonexistent/Current_Status.md"), today=date(2026, 8, 8)).collect()
        self.assertNullFreshness(missing, "MISSING")


class WatchlistFreshnessTest(FreshnessAssertions):
    def collect(self, section_as_of: str | None, today: date):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Current_Status.md"
            header = f"> as_of: {section_as_of}\n" if section_as_of else ""
            path.write_text(f"## Current Focus\n{header}- 送電網\n", encoding="utf-8")
            return WatchlistProvider(path, max_age_days=3, today=today).collect()

    def test_age_stale_carries_exact_numbers(self):
        self.assertAgeStale(self.collect("2026-08-01", date(2026, 8, 8)), 7, 3)

    def test_ok_partial_missing_are_null(self):
        self.assertNullFreshness(self.collect("2026-08-08", date(2026, 8, 8)), "OK")
        self.assertNullFreshness(self.collect(None, date(2026, 8, 8)), "PARTIAL")
        missing = WatchlistProvider(Path("/nonexistent/Current_Status.md"), today=date(2026, 8, 8)).collect()
        self.assertNullFreshness(missing, "MISSING")


class CapitalFreshnessTest(FreshnessAssertions):
    def collect(self, row: tuple | None, today: date = date(2026, 8, 8)):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.db"
            connection = sqlite3.connect(path)
            try:
                connection.executescript(CAPITAL_SCHEMA)
                if row is not None:
                    connection.execute(
                        "INSERT INTO capital_snapshots (snapshot_at, cash_buying_power, margin_buying_power, cash_ratio,"
                        " margin_exposure, margin_ratio, total_exposure, reserve_amount, source, source_version)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        row,
                    )
                connection.commit()
            finally:
                connection.close()
            return CapitalProvider(path, max_age_days=3, today=today).collect()

    def test_age_stale_carries_exact_numbers(self):
        result = self.collect(("2026-08-01", 100, 200, None, 300, None, None, None, "manual", "v1"))
        self.assertAgeStale(result, 7, 3)

    def test_ok_partial_missing_are_null(self):
        ok = self.collect(("2026-08-08", 100, 200, None, 300, None, None, None, "manual", "v1"))
        self.assertNullFreshness(ok, "OK")
        partial = self.collect(("2026-08-08", None, None, 0.3, 500, 0.2, 2_000, 200, "manual", "v1"))
        self.assertNullFreshness(partial, "PARTIAL")
        self.assertNullFreshness(self.collect(None), "MISSING")


class CandidatesFreshnessTest(FreshnessAssertions):
    def collect(self, generated_at: str | None, code: str | None = "1111"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.db"
            conn = sqlite3.connect(path)
            try:
                conn.executescript(CANDIDATES_SCHEMA)
                if generated_at is not None:
                    conn.execute(
                        "INSERT INTO candidates (generated_at, security_code, horizon, universe_state, long_score,"
                        " today_score, risk_score, personal_fit, capital_feasibility, rotation_score, rank, status,"
                        " confidence, model_name, model_version)"
                        " VALUES (?, ?, 'SHORT_SWING', 'ACTIVE', 70, 80, 20, 80, 90, 60, 1, 'WATCH', 0.8, 'candidate-v1', '1')",
                        (generated_at, code),
                    )
                conn.commit()
            finally:
                conn.close()
            return CandidatesProvider(path, max_age_days=3, today=date(2026, 8, 8)).collect()

    def test_age_stale_carries_exact_numbers(self):
        self.assertAgeStale(self.collect("2026-08-01"), 7, 3)

    def test_ok_partial_missing_are_null(self):
        self.assertNullFreshness(self.collect("2026-08-08"), "OK")
        self.assertNullFreshness(self.collect("2026-08-08", code=None), "PARTIAL")
        self.assertNullFreshness(self.collect(None), "MISSING")


class CandidateSelectorFreshnessTest(FreshnessAssertions):
    def collect(self, payload: dict):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "candidate-selector.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return CandidateSelectorProvider(path, max_age_days=3, today=date(2026, 8, 11)).collect()

    ROW = {"security_code": "6232", "company_name": "ACSL", "total_priority": 72.5}

    def test_age_stale_carries_exact_numbers(self):
        self.assertAgeStale(self.collect({"as_of": "2026-08-01", "ranked_candidates": [self.ROW]}), 10, 3)

    def test_ok_partial_missing_are_null(self):
        self.assertNullFreshness(self.collect({"as_of": "2026-08-11", "ranked_candidates": [self.ROW]}), "OK")
        self.assertNullFreshness(self.collect({"ranked_candidates": [self.ROW]}), "PARTIAL")
        self.assertNullFreshness(self.collect({"as_of": "2026-08-11", "ranked_candidates": []}), "MISSING")


class EventsFreshnessTest(FreshnessAssertions):
    def payload(self, as_of: str, *, complete: bool = True) -> dict:
        return {
            "as_of": as_of,
            "coverage": {k: complete for k in ("earnings", "economic", "policy", "market_calendar", "company")},
            "events": {
                "earnings": [{"title": "Example earnings", "date": as_of, "security_code": "9999", "source": "official"}],
                "economic": [], "policy": [], "market_calendar": [], "company": [],
            },
        }

    def collect(self, payload: dict | None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.json"
            if payload is not None:
                path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return EventsProvider(path, today=date(2026, 8, 8)).collect()

    def test_age_stale_carries_exact_numbers(self):
        # Default events limit is 1 day.
        result = self.collect(self.payload("2026-08-05"))
        self.assertEqual("STALE", result.status)
        self.assertEqual(
            {"age_days": 3, "freshness_limit_days": 1, "reason_code": "age_exceeds_limit"}, freshness(result)
        )
        self.assertIn("3 days old (freshness limit 1)", result.reason)

    def test_ok_partial_missing_are_null(self):
        self.assertNullFreshness(self.collect(self.payload("2026-08-08")), "OK")
        self.assertNullFreshness(self.collect(self.payload("2026-08-08", complete=False)), "PARTIAL")
        self.assertNullFreshness(self.collect(None), "MISSING")


@dataclass
class _StubProvider:
    name: str
    result: ProviderResult

    def collect(self) -> ProviderResult:
        return self.result


class GeneratorPassThroughTest(unittest.TestCase):
    NOW = datetime(2026, 8, 8, 8, 0, tzinfo=timezone.utc)

    def build(self):
        providers = [
            _StubProvider("portfolio", ProviderResult.stale_by_age(
                "portfolio", age_days=115, freshness_limit_days=3, as_of="2026-04-15",
                source_reference="Current_Status.md",
                reason="portfolio snapshot is 115 days old (freshness limit 3)", data={"positions": []},
            )),
            _StubProvider("capital", ProviderResult.ok("capital", {"cash_available": None}, as_of="2026-08-08")),
            _StubProvider("watchlist", ProviderResult.unavailable(
                "watchlist", status="PARTIAL", reason="watchlist parsed but section has no freshness date", data={"items": []},
            )),
            # STALE for a reason other than day count (e.g. sector_rotation contract) stays null.
            _StubProvider("sector_rotation", ProviderResult.unavailable(
                "sector_rotation", status="STALE", reason="Sector snapshot is older than the Morning freshness contract",
                data={"sectors": []},
            )),
        ]
        return build_dataset_from_providers(providers, generated_at=self.NOW, as_of=date(2026, 8, 8))

    def test_source_status_rows_carry_fields_from_providers(self):
        dataset = self.build()
        rows = {row["name"]: row for row in dataset["source_status"]}
        self.assertEqual(
            {"age_days": 115, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
            {field: rows["portfolio"][field] for field in FRESHNESS_FIELDS},
        )
        for name in ("capital", "watchlist", "sector_rotation", "market", "events"):
            self.assertEqual(NULL_FRESHNESS, {field: rows[name][field] for field in FRESHNESS_FIELDS}, name)
        # Unconfigured providers also expose explicit nulls.
        self.assertEqual("provider not configured", rows["market"]["reason"])

    def test_reason_status_quality_and_warnings_unchanged(self):
        dataset = self.build()
        rows = {row["name"]: row for row in dataset["source_status"]}
        self.assertEqual("STALE", rows["portfolio"]["status"])
        self.assertEqual("portfolio snapshot is 115 days old (freshness limit 3)", rows["portfolio"]["reason"])
        self.assertIn(
            "portfolio source is stale: portfolio snapshot is 115 days old (freshness limit 3)", dataset["warnings"]
        )
        self.assertEqual({"OK": 1, "PARTIAL": 1, "STALE": 2, "MISSING": 4}, dataset["data_quality"]["source_counts"])

    def test_legacy_metadata_without_fields_is_still_valid(self):
        dataset = build_dataset(
            generated_at=self.NOW,
            portfolio={"positions": []},
            source_metadata={"portfolio": {"status": "STALE", "reason": "old", "as_of": "2026-08-01"}},
        )
        row = next(row for row in dataset["source_status"] if row["name"] == "portfolio")
        self.assertEqual(NULL_FRESHNESS, {field: row[field] for field in FRESHNESS_FIELDS})

    def test_invalid_metadata_fails_closed_in_generator(self):
        bad_rows = [
            {"status": "STALE", "reason": "x", "age_days": 5},  # days without reason_code
            {"status": "STALE", "reason": "x", "age_days": "5", "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
            {"status": "OK", "age_days": 5, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        ]
        for meta in bad_rows:
            with self.subTest(meta=meta), self.assertRaises(MorningDatasetValidationError):
                build_dataset(generated_at=self.NOW, portfolio={"positions": []}, source_metadata={"portfolio": meta})


class SchemaValidationTest(unittest.TestCase):
    VALID = {"name": "portfolio", "status": "STALE", "age_days": 4, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"}

    def errors(self, **overrides):
        return freshness_field_errors({**self.VALID, **overrides})

    def test_valid_shapes(self):
        self.assertEqual([], self.errors())
        self.assertEqual([], freshness_field_errors({"name": "portfolio", "status": "OK"}))  # legacy row
        self.assertEqual([], freshness_field_errors({"name": "portfolio", "status": "MISSING", **NULL_FRESHNESS}))

    def test_invalid_shapes_are_rejected(self):
        cases = {
            "days without reason_code": {"reason_code": None},
            "reason_code without days": {"age_days": None, "freshness_limit_days": None},
            "negative age": {"age_days": -1},
            "negative limit": {"freshness_limit_days": -1, "age_days": 0},
            "string age": {"age_days": "4"},
            "float age": {"age_days": 4.0},
            "bool limit": {"freshness_limit_days": True},
            "unknown code": {"reason_code": "too_old"},
            "non-string code": {"reason_code": 1},
            "not stale": {"status": "PARTIAL"},
            "age within limit": {"age_days": 3},
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                self.assertTrue(self.errors(**overrides), label)

    def test_provider_result_rejects_inconsistent_fields(self):
        with self.assertRaises(ValueError):
            ProviderResult(name="x", status="STALE", reason="r", age_days=5)
        with self.assertRaises(ValueError):
            ProviderResult(name="x", status="OK", data={}, age_days=5, freshness_limit_days=3, reason_code="age_exceeds_limit")
        with self.assertRaises(ValueError):
            ProviderResult.stale_by_age("x", age_days=2, freshness_limit_days=3, reason="r")


if __name__ == "__main__":
    unittest.main()
