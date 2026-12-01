"""#1176 E1: contract checks for the reviewed official event source files.

担当: ♦️ソラ

Reads data/events/sources/{market_calendar,economic,policy}.json with the real
collector (scripts/event_calendar_collector.py) and checks that every event is
normalised (malformed 0) and carries an official https source URL, a valid
date, timezone and check timestamp. Nothing is fetched here.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest

from scripts.event_calendar_collector import SourceSpec, collect, load_source

SOURCES = Path(__file__).resolve().parents[1] / "data" / "events" / "sources"
CATEGORIES = ("market_calendar", "economic", "policy")
# Primary sources only: central banks, statistics agencies and the exchange group.
OFFICIAL_HOSTS = {"www.boj.or.jp", "www.federalreserve.gov", "www.bls.gov", "www.jpx.co.jp"}
COUNTRIES = {"JP", "US"}


def _raw(category: str) -> dict:
    return json.loads((SOURCES / f"{category}.json").read_text(encoding="utf-8"))


def _plain_date(value: str) -> date:
    parsed = date.fromisoformat(value)
    assert parsed.isoformat() == value, f"not YYYY-MM-DD: {value!r}"
    return parsed


@pytest.mark.parametrize("category", CATEGORIES)
def test_file_shape_and_conservative_coverage(category):
    raw = _raw(category)
    assert isinstance(raw["events"], list)
    _plain_date(raw["as_of"])
    # Coverage of the whole period is not guaranteed by the primary sources used.
    assert raw["coverage_confirmed"] is False
    assert isinstance(raw.get("coverage_note"), str) and raw["coverage_note"].strip()


@pytest.mark.parametrize("category", CATEGORIES)
def test_collector_reads_every_event_with_no_malformed(category):
    raw = _raw(category)
    spec = SourceSpec(category, SOURCES / f"{category}.json", f"repository-reviewed-{category}")
    events, complete, error = load_source(spec, as_of=raw["as_of"])
    assert error is None  # no "ignored N malformed event(s)"
    assert len(events) == len(raw["events"])
    assert complete is False  # coverage_confirmed stays false


@pytest.mark.parametrize("category", CATEGORIES)
def test_each_event_has_official_source_and_valid_fields(category):
    for event in _raw(category)["events"]:
        title = event.get("title")
        assert isinstance(title, str) and title.strip()
        when = _plain_date(event["date"])
        assert date(2026, 12, 1) <= when <= date(2027, 3, 31), "outside the E1 period"
        if "start_date" in event:
            assert _plain_date(event["start_date"]) <= when
        if "scheduled_at" in event:
            instant = datetime.fromisoformat(event["scheduled_at"])
            assert instant.utcoffset() is not None, "scheduled_at needs an explicit offset"
        ZoneInfo(event["timezone"])  # valid IANA zone
        assert event["country"] in COUNTRIES
        url = urlparse(event["source_url"])
        assert url.scheme == "https" and url.netloc in OFFICIAL_HOSTS, event["source_url"]
        checked = datetime.fromisoformat(event["source_checked_at"].replace("Z", "+00:00"))
        assert checked.utcoffset() is not None
        assert event["status"] == "SCHEDULED"


def test_country_matches_source_and_timezone():
    for category in CATEGORIES:
        for event in _raw(category)["events"]:
            host = urlparse(event["source_url"]).netloc
            if host in {"www.federalreserve.gov", "www.bls.gov"}:
                assert event["country"] == "US" and event["timezone"] == "America/New_York"
            else:
                assert event["country"] == "JP" and event["timezone"] == "Asia/Tokyo"


def test_no_inferred_sq_dates_and_tentative_fomc_is_marked():
    titles = [e["title"] for c in CATEGORIES for e in _raw(c)["events"]]
    assert not any("SQ" in t for t in titles), "SQ dates are not published in the list used; do not infer"
    for event in _raw("policy")["events"]:
        if "FOMC" in event["title"] and event["date"] >= "2027-01-01":
            assert "tentative" in event.get("source_note", "")


def test_no_duplicate_events_within_a_category():
    for category in CATEGORIES:
        keys = [(e["date"], e["title"]) for e in _raw(category)["events"]]
        assert len(keys) == len(set(keys)), category


def test_collector_turns_missing_into_partial_events():
    specs = [SourceSpec(c, SOURCES / f"{c}.json", f"repository-reviewed-{c}") for c in CATEGORIES]
    payload = collect(specs, as_of="2026-12-01")
    total = sum(len(v) for v in payload["events"].values())
    assert total == sum(len(_raw(c)["events"]) for c in CATEGORIES) > 0
    assert payload.get("empty_confirmed") is not True
    assert all(d["error"] is None for d in payload["collector_diagnostics"])
