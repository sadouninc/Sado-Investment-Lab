"""#1176 E2 / #1194: contract checks for data/events/sources/earnings.json.

担当: 🌅アサヒ

Reads the earnings source with the real collector and checks that every event
is normalised (malformed 0) and carries security_code, date, status and a
primary https source URL. Only CONFIRMED (company-published) dates are allowed;
estimates from prior-year patterns must not be stored. Nothing is fetched here.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

from scripts.event_calendar_collector import SourceSpec, collect, load_source

SOURCE = Path(__file__).resolve().parents[1] / "data" / "events" / "sources" / "earnings.json"
# Primary sources only: company IR sites and the exchange (TDnet / JPX).
# Blocked secondary hosts are matched with all subdomains (www., s., ...).
SECONDARY_HOSTS = {
    "kabuyoho.jp", "kabutan.jp", "minkabu.jp", "finance.yahoo.co.jp",
    "kabutore.biz", "scouter.monex.co.jp", "finance.matsui.co.jp",
}


def _is_secondary_host(hostname: str) -> bool:
    host = hostname.lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in SECONDARY_HOSTS)


def _raw() -> dict:
    return json.loads(SOURCE.read_text(encoding="utf-8"))


def _plain_date(value: str) -> date:
    parsed = date.fromisoformat(value)
    assert parsed.isoformat() == value, f"not YYYY-MM-DD: {value!r}"
    return parsed


def test_file_shape_and_conservative_coverage():
    raw = _raw()
    assert isinstance(raw["events"], list)
    _plain_date(raw["as_of"])
    assert raw["coverage_confirmed"] is False
    assert isinstance(raw.get("coverage_note"), str) and raw["coverage_note"].strip()


def test_collector_reads_every_event_with_no_malformed():
    raw = _raw()
    spec = SourceSpec("earnings", SOURCE, "repository-reviewed-earnings")
    events, complete, error = load_source(spec, as_of=raw["as_of"])
    assert error is None
    assert len(events) == len(raw["events"])
    assert complete is False


def test_each_event_has_required_primary_fields():
    raw = _raw()
    seen = set()
    for event in raw["events"]:
        assert isinstance(event.get("title"), str) and event["title"].strip()
        code = event.get("security_code")
        assert isinstance(code, str) and len(code) == 4 and code.isalnum()
        day = _plain_date(event["date"])
        assert day >= _plain_date(raw["as_of"]), "past events must not be listed as upcoming"
        assert event.get("status") == "CONFIRMED"
        url = urlparse(event["source_url"])
        assert url.scheme == "https" and url.hostname
        assert not _is_secondary_host(url.hostname), f"secondary host not allowed: {url.hostname}"
        checked = datetime.fromisoformat(event["source_checked_at"].replace("Z", "+00:00"))
        assert checked.tzinfo is not None
        key = (code, event["date"])
        assert key not in seen
        seen.add(key)


def test_secondary_host_guard_matches_subdomains():
    for host in ("kabutan.jp", "www.kabutan.jp", "s.kabutan.jp", "S.MINKABU.JP", "www.kabutore.biz"):
        assert _is_secondary_host(host), host
    for host in ("www.release.tdnet.info", "www.jpx.co.jp", "notkabutan.jp", "terra-drone.co.jp"):
        assert not _is_secondary_host(host), host


def test_collector_places_events_in_earnings_category():
    raw = _raw()
    result = collect([SourceSpec("earnings", SOURCE, "repository-reviewed-earnings")], as_of=raw["as_of"])
    assert len(result["events"]["earnings"]) == len(raw["events"])
