"""#1143 slice B0: contract checks for the JPX scheduled trading-session list.

担当: 🌅アサヒ（ASAHI_SCHEDULED）

data/reference/jpx-trading-sessions.json is the expected-session list that
scripts/market_session_coverage.py asks callers to pass in. These checks keep
it a pure, primary-source-derived list: ISO dates, ascending, unique, inside
the declared range, weekdays only, no listed closure, and consistent with the
exchange closures already recorded in data/events/sources/market_calendar.json.
Nothing is fetched here.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "data" / "reference" / "jpx-trading-sessions.json"
MARKET_CALENDAR = ROOT / "data" / "events" / "sources" / "market_calendar.json"


def _iso(value: str) -> date:
    parsed = date.fromisoformat(value)
    assert parsed.isoformat() == value, f"not YYYY-MM-DD: {value!r}"
    return parsed


@pytest.fixture(scope="module")
def ref() -> dict:
    return json.loads(REFERENCE.read_text(encoding="utf-8"))


def test_shape(ref):
    assert ref["schema"] == "jpx_trading_sessions_v1"
    _iso(ref["as_of"])
    assert set(ref["range"]) == {"start", "end"}
    assert _iso(ref["range"]["start"]) <= _iso(ref["range"]["end"])
    assert isinstance(ref["coverage_confirmed"], bool)
    assert isinstance(ref["coverage_note"], str) and ref["coverage_note"].strip()
    assert "臨時休場" in ref["coverage_note"]
    assert isinstance(ref["derivation"], str) and "休業日" in ref["derivation"]
    url = urlparse(ref["source_url"])
    assert url.scheme == "https" and url.hostname == "www.jpx.co.jp"
    datetime.fromisoformat(ref["source_checked_at"].replace("Z", "+00:00"))
    assert isinstance(ref["sessions"], list) and ref["sessions"]
    assert isinstance(ref["closures"], list)
    for item in ref["closures"]:
        assert set(item) == {"date", "name"}
        assert isinstance(item["name"], str) and item["name"].strip()


def test_sessions_sorted_unique_in_range_weekdays(ref):
    start, end = _iso(ref["range"]["start"]), _iso(ref["range"]["end"])
    days = [_iso(v) for v in ref["sessions"]]
    assert days == sorted(days)
    assert len(days) == len(set(days))
    for d in days:
        assert start <= d <= end, d
        assert d.weekday() < 5, f"weekend in sessions: {d}"


def test_closures_sorted_unique_in_range_weekdays(ref):
    start, end = _iso(ref["range"]["start"]), _iso(ref["range"]["end"])
    days = [_iso(item["date"]) for item in ref["closures"]]
    assert days == sorted(days)
    assert len(days) == len(set(days))
    for d in days:
        assert start <= d <= end, d
        assert d.weekday() < 5, f"closures lists weekday closures only: {d}"


def test_sessions_are_exactly_weekdays_minus_closures(ref):
    start, end = _iso(ref["range"]["start"]), _iso(ref["range"]["end"])
    closed = {item["date"] for item in ref["closures"]}
    sessions = set(ref["sessions"])
    assert not sessions & closed
    expected = set()
    d = start
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in closed:
            expected.add(d.isoformat())
        d += timedelta(days=1)
    assert sessions == expected


def test_consistent_with_market_calendar_closures(ref):
    start, end = _iso(ref["range"]["start"]), _iso(ref["range"]["end"])
    calendar = json.loads(MARKET_CALENDAR.read_text(encoding="utf-8"))
    holidays = {
        e["date"]
        for e in calendar["events"]
        if e["title"].startswith("東証 休業日") and start <= _iso(e["date"]) <= end
    }
    assert holidays, "expected overlapping market_calendar closures"
    sessions = set(ref["sessions"])
    closed = {item["date"] for item in ref["closures"]}
    for day in holidays:
        assert day not in sessions, f"market_calendar closure listed as session: {day}"
        if _iso(day).weekday() < 5:
            assert day in closed, f"weekday closure missing from closures: {day}"


# --- #1143 slice B0-2: range extended to the last day JPX lists (2027-12-31) ---

B0_CLOSURES = [
    "2026-09-21", "2026-09-22", "2026-09-23", "2026-10-12", "2026-11-03",
    "2026-11-23", "2026-12-31", "2027-01-01", "2027-01-11", "2027-02-11",
    "2027-02-23", "2027-03-22",
]
B0_2_CLOSURES = [
    "2027-04-29", "2027-05-03", "2027-05-04", "2027-05-05", "2027-07-19",
    "2027-08-11", "2027-09-20", "2027-09-23", "2027-10-11", "2027-11-03",
    "2027-11-23", "2027-12-31",
]


def test_b0_2_range_and_counts(ref):
    assert ref["range"] == {"start": "2026-09-01", "end": "2027-12-31"}
    assert len(ref["sessions"]) == 325
    assert [c["date"] for c in ref["closures"]] == B0_CLOSURES + B0_2_CLOSURES


def test_b0_part_unchanged(ref):
    """The 2026-09〜2027-03 part from B0 (PR #1240) is append-only, not rewritten."""
    head = [d for d in ref["sessions"] if d <= "2027-03-31"]
    assert len(head) == 140
    assert head[0] == "2026-09-01" and head[-1] == "2027-03-31"
    assert ref["sessions"][:140] == head
    assert [c["date"] for c in ref["closures"][:12]] == B0_CLOSURES


def test_year_end_and_year_start_sessions(ref):
    sessions = set(ref["sessions"])
    # 大納会: last session of each year; 12/31 is a JPX 休業日 (weekday in 2026 and 2027).
    assert max(d for d in sessions if d.startswith("2026-")) == "2026-12-30"
    assert max(d for d in sessions if d.startswith("2027-")) == "2027-12-30"
    assert "2027-12-31" not in sessions
    # 大発会: first session of 2027 (1/1 元日, 1/2-1/3 are weekend 休業日).
    assert min(d for d in sessions if d.startswith("2027-")) == "2027-01-04"
    # Golden Week 2027: 4/29 and 5/3-5/5 closed, 4/30 and 5/6 open.
    for day in ("2027-04-29", "2027-05-03", "2027-05-04", "2027-05-05"):
        assert day not in sessions
    for day in ("2027-04-30", "2027-05-06"):
        assert day in sessions
