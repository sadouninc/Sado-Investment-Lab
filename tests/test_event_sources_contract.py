"""#1176 E1: contract checks for the reviewed official event source files.

担当: ♦️ソラ

Reads data/events/sources/{market_calendar,economic,policy}.json with the real
collector (scripts/event_calendar_collector.py) and checks that every event is
normalised (malformed 0) and carries an official https source URL, a valid
date, timezone and check timestamp. Nothing is fetched here.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest

from scripts.event_calendar_collector import SourceSpec, collect, load_source

SOURCES = Path(__file__).resolve().parents[1] / "data" / "events" / "sources"
CATEGORIES = ("market_calendar", "economic", "policy")
# Primary sources only: central banks, statistics agencies and the exchange group.
# www.stat.go.jp: 総務省統計局（日本の CPI の公表予定）。#1506
OFFICIAL_HOSTS = {
    "www.boj.or.jp",
    "www.federalreserve.gov",
    "www.bls.gov",
    "www.jpx.co.jp",
    "www.stat.go.jp",
}
US_HOSTS = {"www.federalreserve.gov", "www.bls.gov"}
COUNTRIES = {"JP", "US"}
# E1 period of the reviewed source files. The upper bound was extended from
# 2027-03-31 so April-June 2027 dates (incl. the March fiscal-year results season)
# can be recorded (#1506). The lower bound is unchanged.
E1_PERIOD_START = date(2026, 12, 1)
E1_PERIOD_END = date(2027, 6, 30)
# #1773: market_calendar only carries the exchange closures through 2027-12-31,
# copied from data/reference/jpx-trading-sessions.json (range.end 2027-12-31).
# economic / policy keep E1_PERIOD_END.
MARKET_CALENDAR_PERIOD_END = date(2027, 12, 31)


def _period_upper_bound(category: str) -> date:
    return MARKET_CALENDAR_PERIOD_END if category == "market_calendar" else E1_PERIOD_END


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


# #1644: the reviewed files declare the period they were scoped to (#1176 E1,
# 2026-12 to 2027-03). This is not a coverage claim; coverage stays false above.
E1_SCOPED_PERIOD_END = "2027-03-31"
# #1773: market_calendar was extended to the end of the confirmed trading-session table.
SCOPED_PERIOD_END_BY_CATEGORY = {
    "market_calendar": MARKET_CALENDAR_PERIOD_END.isoformat(),
    "economic": E1_SCOPED_PERIOD_END,
    "policy": E1_SCOPED_PERIOD_END,
}


@pytest.mark.parametrize("category", CATEGORIES)
def test_period_end_is_a_plain_date_matching_the_scoped_period(category):
    raw = _raw(category)
    expected = SCOPED_PERIOD_END_BY_CATEGORY[category]
    assert raw["period_end"] == expected
    period_end = _plain_date(raw["period_end"])
    assert E1_PERIOD_START <= period_end <= _period_upper_bound(category)
    for event in raw["events"]:
        assert _plain_date(event["date"]) <= period_end, f"event after period_end: {event['date']}"
    spec = SourceSpec(category, SOURCES / f"{category}.json", f"repository-reviewed-{category}")
    payload = collect([spec], as_of=raw["as_of"])
    assert payload["period_end_by_category"][category] == expected
    assert payload["collector_diagnostics"][0]["period_end_error"] is None


@pytest.mark.parametrize("category", CATEGORIES)
def test_collector_reads_every_event_with_no_malformed(category):
    raw = _raw(category)
    spec = SourceSpec(category, SOURCES / f"{category}.json", f"repository-reviewed-{category}")
    events, complete, error = load_source(spec, as_of=raw["as_of"])
    assert error is None  # no "ignored N malformed event(s)"
    assert len(events) == len(raw["events"])
    assert complete is False  # coverage_confirmed stays false


def _check_event_fields(event: dict, *, period_end: date = E1_PERIOD_END) -> None:
    title = event.get("title")
    assert isinstance(title, str) and title.strip()
    when = _plain_date(event["date"])
    assert E1_PERIOD_START <= when <= period_end, (
        f"outside the E1 period {E1_PERIOD_START.isoformat()}..{period_end.isoformat()}: {event['date']}"
    )
    if "start_date" in event:
        assert _plain_date(event["start_date"]) <= when
    if "scheduled_at" in event:
        instant = datetime.fromisoformat(event["scheduled_at"])
        assert instant.utcoffset() is not None, "scheduled_at needs an explicit offset"
    ZoneInfo(event["timezone"])  # valid IANA zone
    assert event["country"] in COUNTRIES
    url = urlparse(event["source_url"])
    # Two separate checks (same condition as before) so a failure names its reason (#1508).
    assert url.scheme == "https", f"https required: {event['source_url']}"
    assert url.netloc in OFFICIAL_HOSTS, f"source host not allowed: {event['source_url']}"
    checked = datetime.fromisoformat(event["source_checked_at"].replace("Z", "+00:00"))
    assert checked.utcoffset() is not None
    assert event["status"] == "SCHEDULED"


def _check_country_matches_source(event: dict) -> None:
    host = urlparse(event["source_url"]).netloc
    mismatch = f"country/timezone must match source host: {host} {event['country']} {event['timezone']}"
    if host in US_HOSTS:
        assert event["country"] == "US" and event["timezone"] == "America/New_York", mismatch
    else:
        assert event["country"] == "JP" and event["timezone"] == "Asia/Tokyo", mismatch


@pytest.mark.parametrize("category", CATEGORIES)
def test_each_event_has_official_source_and_valid_fields(category):
    for event in _raw(category)["events"]:
        _check_event_fields(event, period_end=_period_upper_bound(category))


def test_country_matches_source_and_timezone():
    for category in CATEGORIES:
        for event in _raw(category)["events"]:
            _check_country_matches_source(event)


# --- Synthetic checks of the contract itself (no dependency on the data files) ---

def _synthetic_event(**overrides) -> dict:
    event = {
        "title": "消費者物価指数（全国）",
        "date": "2027-01-23",
        "timezone": "Asia/Tokyo",
        "country": "JP",
        "source_url": "https://www.stat.go.jp/data/cpi/",
        "source_checked_at": "2026-12-11T00:00:00Z",
        "status": "SCHEDULED",
    }
    event.update(overrides)
    return event


def test_stat_go_jp_is_an_official_jp_source():
    event = _synthetic_event()
    _check_event_fields(event)
    _check_country_matches_source(event)


@pytest.mark.parametrize(
    "overrides",
    [
        {"country": "US", "timezone": "America/New_York"},
        {"country": "JP", "timezone": "America/New_York"},
        {"country": "US", "timezone": "Asia/Tokyo"},
    ],
)
def test_stat_go_jp_must_be_jp_and_asia_tokyo(overrides):
    event = _synthetic_event(**overrides)
    # Only the country/timezone pair is wrong: the rest of the event still passes.
    _check_event_fields(event)
    with pytest.raises(AssertionError, match=re.escape("country/timezone must match source host: www.stat.go.jp")):
        _check_country_matches_source(event)


def test_stat_go_jp_still_requires_https():
    url = "http://www.stat.go.jp/data/cpi/"
    with pytest.raises(AssertionError, match=re.escape(f"https required: {url}")):
        _check_event_fields(_synthetic_event(source_url=url))


@pytest.mark.parametrize(
    "url", ["https://www.e-stat.go.jp/", "https://www.esri.cao.go.jp/", "https://stat.go.jp/data/cpi/"]
)
def test_unlisted_statistics_hosts_are_still_rejected(url):
    with pytest.raises(AssertionError, match=re.escape(f"source host not allowed: {url}")):
        _check_event_fields(_synthetic_event(source_url=url))


@pytest.mark.parametrize("value", ["2026-12-01", "2027-03-31", "2027-04-01", "2027-06-30"])
def test_e1_period_accepts_dates_within_bounds(value):
    _check_event_fields(_synthetic_event(date=value))


def test_only_market_calendar_has_the_extended_upper_bound():
    assert _period_upper_bound("market_calendar") == date(2027, 12, 31)
    for category in ("economic", "policy"):
        assert _period_upper_bound(category) == E1_PERIOD_END == date(2027, 6, 30)
    _check_event_fields(_synthetic_event(date="2027-12-31"), period_end=MARKET_CALENDAR_PERIOD_END)
    with pytest.raises(AssertionError, match=re.escape("outside the E1 period 2026-12-01..2027-12-31: 2028-01-01")):
        _check_event_fields(_synthetic_event(date="2028-01-01"), period_end=MARKET_CALENDAR_PERIOD_END)


@pytest.mark.parametrize("value", ["2026-11-30", "2027-07-01"])
def test_e1_period_rejects_dates_outside_bounds(value):
    period = f"outside the E1 period {E1_PERIOD_START.isoformat()}..{E1_PERIOD_END.isoformat()}: {value}"
    with pytest.raises(AssertionError, match=re.escape(period)):
        _check_event_fields(_synthetic_event(date=value))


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
    # #1773: the files may carry different as_of dates (market_calendar was updated
    # alone), so each source is checked for errors at its own declared as_of.
    for spec in specs:
        own = collect([spec], as_of=_raw(spec.category)["as_of"])
        assert own.get("empty_confirmed") is not True
        assert all(d["error"] is None for d in own["collector_diagnostics"]), spec.category
