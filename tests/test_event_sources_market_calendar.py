"""#1773: market_calendar closures stay in step with the confirmed JPX trading-session table.

担当: 🪐ソラ

data/events/sources/market_calendar.json (morning event input) and
data/reference/jpx-trading-sessions.json (confirmed business-day table) must list
the same weekday exchange closures over the period they share. Dates are read
from the table, not repeated here. Nothing is fetched.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from scripts.event_calendar_collector import SourceSpec, collect, load_source

ROOT = Path(__file__).resolve().parents[1]
MARKET_CALENDAR = ROOT / "data" / "events" / "sources" / "market_calendar.json"
SESSIONS = ROOT / "data" / "reference" / "jpx-trading-sessions.json"
CLOSURE_PREFIX = "東証 休業日（"
# market_calendar starts at the #1176 E1 period start; the table also covers 2026-09..11.
CALENDAR_PERIOD_START = "2026-12-01"
# The rows added in #1773 come from the table for this span.
EXTENDED_START = "2027-04-01"
EXISTING_EVENTS = 11  # rows before #1773 (unchanged)


@pytest.fixture(scope="module")
def calendar() -> dict:
    return json.loads(MARKET_CALENDAR.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def table() -> dict:
    return json.loads(SESSIONS.read_text(encoding="utf-8"))


def _shared_period(table: dict) -> tuple[str, str]:
    start = max(CALENDAR_PERIOD_START, table["range"]["start"])
    # Up to the end of the confirmed table, so market_calendar has to follow when the
    # table is extended (period_end itself must not pass the table, checked above).
    return start, table["range"]["end"]


def _closure_rows(calendar: dict) -> list[dict]:
    return [e for e in calendar["events"] if e["title"].startswith(CLOSURE_PREFIX)]


def _is_weekday(value: str) -> bool:
    return date.fromisoformat(value).weekday() < 5


def test_period_end_does_not_pass_the_confirmed_table(calendar, table):
    assert table["coverage_confirmed"] is True
    assert calendar["period_end"] <= table["range"]["end"]
    assert calendar["coverage_confirmed"] is False


def test_weekday_closures_match_the_table_both_ways(calendar, table):
    start, end = _shared_period(table)
    in_calendar = {
        e["date"] for e in _closure_rows(calendar) if start <= e["date"] <= end and _is_weekday(e["date"])
    }
    # Weekday filter on both sides (the table lists weekdays only today; see
    # tests/test_jpx_trading_sessions_reference.py), so the comparison stays symmetric.
    in_table = {c["date"] for c in table["closures"] if start <= c["date"] <= end and _is_weekday(c["date"])}
    assert in_table, "expected table closures in the shared period"
    assert sorted(in_table - in_calendar) == [], "table closures missing from market_calendar"
    assert sorted(in_calendar - in_table) == [], "market_calendar closures not in the table"


def test_extended_rows_copy_the_table_source_and_names(calendar, table):
    start, end = EXTENDED_START, _shared_period(table)[1]
    names = {c["date"]: c["name"] for c in table["closures"] if start <= c["date"] <= end}
    rows = [e for e in calendar["events"] if e["date"] >= start]
    assert rows and len(rows) == len(names)
    for row in rows:
        assert row["date"] in names, row["date"]
        assert row["title"] == f"{CLOSURE_PREFIX}{names[row['date']]}）"
        assert row["source_url"] == table["source_url"]
        assert row["source_checked_at"] == table["source_checked_at"]
        assert row["timezone"] == "Asia/Tokyo" and row["country"] == "JP"
        assert row["status"] == "SCHEDULED"
        assert _is_weekday(row["date"]), "weekend holidays are not added"


def test_collector_reads_all_rows_with_no_malformed(calendar, table):
    spec = SourceSpec("market_calendar", MARKET_CALENDAR, "repository-reviewed-market_calendar")
    events, complete, error = load_source(spec, as_of=calendar["as_of"])
    start, end = EXTENDED_START, _shared_period(table)[1]
    added = [c for c in table["closures"] if start <= c["date"] <= end]
    assert error is None
    assert complete is False
    assert len(events) == len(calendar["events"]) == EXISTING_EVENTS + len(added) == 23
    payload = collect([spec], as_of=calendar["as_of"])
    assert len(payload["events"]["market_calendar"]) == 23
    assert payload["period_end_by_category"]["market_calendar"] == calendar["period_end"]
    assert payload["collector_diagnostics"][0]["period_end_error"] is None
