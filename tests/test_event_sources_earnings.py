"""#1176 E2 / #1194: contract checks for data/events/sources/earnings.json.

担当: 🌅アサヒ

Reads the earnings source with the real collector and checks that every event
is normalised (malformed 0) and carries security_code, date, status and a
primary https source URL. #1974: an optional ``scheduled_at`` must be written
as ``YYYY-MM-DDTHH:MM:SS+09:00`` (or ``Z``) on the row's ``date`` in JST.
Only CONFIRMED (company-published) dates are allowed;
estimates from prior-year patterns must not be stored. Nothing is fetched here.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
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


JST = timezone(timedelta(hours=9))
# #1974: the supplier writes scheduled_at to the second with an offset.
# Narrower than the index, which accepts ISO 8601 more broadly.
SCHEDULED_AT_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\+09:00|Z)")


def scheduled_at_problem(event: dict) -> str | None:
    """Return why the row's ``scheduled_at`` is not acceptable, or None.

    A row without the key is fine (no time stated). ``null`` and "" are not:
    when no time is known the key must be left out.
    """
    if "scheduled_at" not in event:
        return None
    value = event["scheduled_at"]
    if not isinstance(value, str) or not value:
        return f"scheduled_at must be a non-empty string: {value!r}"
    if not SCHEDULED_AT_PATTERN.fullmatch(value):
        return f"scheduled_at must be YYYY-MM-DDTHH:MM:SS+09:00 or ...Z: {value!r}"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return f"scheduled_at is not a valid datetime: {value!r}"
    if parsed.tzinfo is None:
        return f"scheduled_at has no time zone: {value!r}"
    if "date" in event and parsed.astimezone(JST).date().isoformat() != event["date"]:
        return f"scheduled_at {value!r} is not on date {event['date']!r} in JST"
    return None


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


def test_each_scheduled_at_is_well_formed():
    """#1974: rows with scheduled_at must use the supplier format on their date."""
    for event in _raw()["events"]:
        problem = scheduled_at_problem(event)
        assert problem is None, f"{event.get('security_code')} {event.get('date')}: {problem}"


def test_scheduled_at_check_accepts_good_values():
    day = "2027-01-29"
    assert scheduled_at_problem({"date": day}) is None
    assert scheduled_at_problem({"date": day, "scheduled_at": "2027-01-29T15:30:00+09:00"}) is None
    # 06:30Z is 15:30 JST on the same day.
    assert scheduled_at_problem({"date": day, "scheduled_at": "2027-01-29T06:30:00Z"}) is None


def test_scheduled_at_check_rejects_bad_values():
    day = "2027-01-29"
    bad = {
        "no time zone": "2027-01-29T15:30:00",
        "date only": "2027-01-29",
        "offset without colon": "2027-01-29T15:30:00+0900",
        "hour only": "2027-01-29T15+09:00",
        "no seconds": "2027-01-29T15:30+09:00",
        "other offset": "2027-01-29T15:30:00+00:00",
        "impossible time": "2027-01-29T25:30:00+09:00",
        "different day": "2027-01-30T15:30:00+09:00",
        "different day in JST": "2027-01-29T16:00:00Z",  # 01:00 JST on 01-30
        "null": None,
        "empty": "",
        "number": 1530,
    }
    for label, value in bad.items():
        assert scheduled_at_problem({"date": day, "scheduled_at": value}) is not None, label
