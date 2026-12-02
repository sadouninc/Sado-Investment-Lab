"""#1233: morning source "OK" only when the data is current (synthetic fixtures only).

担当: ♦️ソラ

- market: every series' session date (in its own market's time zone) must be at least the
  market's expected latest session (latest business day strictly before the JST dataset
  date; JP calendar / NYSE holidays / FX weekdays). Otherwise PARTIAL with names and dates.
- investor_dna: OK within 7 days of the dataset date, STALE (age_days, limit) beyond.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import generate_morning_dataset as gmd
from scripts.morning_dataset.providers.market import (
    MARKET_SYMBOLS,
    SERIES_MARKET,
    MarketProvider,
    expected_latest_session,
    us_market_holidays,
)

# Bar times as Yahoo reports them for a session day: Tokyo open (00:00 UTC), New York open
# (14:30 UTC) and FX at 00:00 UTC.
BAR_UTC_TIME = {"JP": (0, 0), "US": (14, 30), "FX": (0, 0)}


def bar(market: str, session: date) -> int:
    hour, minute = BAR_UTC_TIME[market]
    return int(datetime(session.year, session.month, session.day, hour, minute, tzinfo=timezone.utc).timestamp())


def fetcher_for(latest: dict[str, date], default: dict[str, date] | None = None, *, fail: set[str] = frozenset()):
    """Fetcher whose last bar for each series is ``latest[key]`` (or the market default)."""
    by_symbol = {spec["symbol"]: key for key, spec in MARKET_SYMBOLS.items()}

    def fetch(symbol: str) -> dict:
        key = by_symbol[symbol]
        if key in fail:
            raise TimeoutError("simulated")
        market = SERIES_MARKET[key]
        last = latest.get(key) or (default or {})[market]
        stamps = [bar(market, last) - 86400 * 3, bar(market, last)]
        return {"chart": {"result": [{"timestamp": stamps, "indicators": {"quote": [{"close": [100.0, 101.0]}]}}],
                          "error": None}}

    return fetch


def collect(today: date, latest: dict[str, date] | None = None, *, fail: set[str] = frozenset()):
    default = {market: expected_latest_session(market, today) for market in ("JP", "US", "FX")}
    return MarketProvider(fetcher=fetcher_for(latest or {}, default, fail=fail), today=today).collect()


# --- expected latest session ------------------------------------------------------------------

@pytest.mark.parametrize("today,jp,us,fx", [
    (date(2026, 12, 2), "2026-12-01", "2026-12-01", "2026-12-01"),   # Wednesday
    (date(2026, 11, 30), "2026-11-27", "2026-11-27", "2026-11-27"),  # Monday: previous Friday
    (date(2026, 11, 27), "2026-11-26", "2026-11-25", "2026-11-26"),  # US Thanksgiving 11/26
    (date(2026, 11, 24), "2026-11-20", "2026-11-23", "2026-11-23"),  # JP 勤労感謝の日 11/23
    (date(2027, 1, 4), "2026-12-30", "2026-12-31", "2026-12-31"),    # JP year-end, FX/US New Year 1/1
    (date(2026, 12, 28), "2026-12-25", "2026-12-24", "2026-12-24"),  # US/FX Christmas 12/25
])
def test_expected_latest_session_respects_each_market_calendar(today, jp, us, fx):
    got = {market: expected_latest_session(market, today).isoformat() for market in ("JP", "US", "FX")}
    assert got == {"JP": jp, "US": us, "FX": fx}


def test_nyse_holidays_2026_match_the_published_calendar():
    assert sorted(us_market_holidays(2026)) == [
        date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
        date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25)]


@pytest.mark.parametrize("year,observed", [
    (2022, date(2021, 12, 31)),  # New Year on Saturday: NYSE does not close the Friday before
    (2023, date(2023, 1, 2)),    # New Year on Sunday: observed Monday
])
def test_nyse_new_year_observance(year, observed):
    holidays = us_market_holidays(year) | us_market_holidays(year - 1)
    assert (observed in holidays) is (year == 2023)


def test_every_series_has_a_market():
    assert set(SERIES_MARKET) == set(MARKET_SYMBOLS)


# --- market status ---------------------------------------------------------------------------------

def test_all_series_current_is_ok():
    result = collect(date(2026, 12, 2))
    assert result.status == "OK" and result.reason is None


def test_issue_case_nikkei_stuck_on_previous_session_is_partial():
    # 12/2 morning: Nikkei 225 still on 11/30 while everything else is current (#1233).
    result = collect(date(2026, 12, 2), {"nikkei_225": date(2026, 11, 30)})
    assert result.status == "PARTIAL"
    assert "nikkei_225 (2026-11-30 < expected 2026-12-01)" in result.reason
    assert "topix" not in result.reason
    assert result.data["indices"]["nikkei_225"]["value"] == 101.0  # data kept, not dropped


def test_newer_than_expected_is_still_ok():
    result = collect(date(2026, 12, 2), {"nikkei_225": date(2026, 12, 2), "sp500": date(2026, 12, 2)})
    assert result.status == "OK"


@pytest.mark.parametrize("today,latest", [
    (date(2026, 11, 30), {}),                                    # Monday after a normal weekend
    (date(2026, 11, 27), {}),                                    # day after US Thanksgiving
    (date(2026, 11, 24), {}),                                    # day after a JP holiday
    (date(2027, 1, 4), {}),                                      # first JP session of the year
])
def test_holidays_and_week_starts_do_not_raise_false_partial(today, latest):
    assert collect(today, latest).status == "OK"


def test_us_series_one_session_behind_is_partial_with_market_dates():
    result = collect(date(2026, 11, 30), {"sp500": date(2026, 11, 25), "sox": date(2026, 11, 25)})
    assert result.status == "PARTIAL"
    assert "sp500 (2026-11-25 < expected 2026-11-27)" in result.reason
    assert "sox (2026-11-25 < expected 2026-11-27)" in result.reason


def test_us_bar_session_date_uses_new_york_time():
    # A 14:30 UTC bar on 12/1 is the 12/1 New York session (not 12/1 in Tokyo terms only).
    assert collect(date(2026, 12, 2), {"dow": date(2026, 12, 1)}).status == "OK"


def test_missing_series_and_stale_series_are_both_reported():
    result = collect(date(2026, 12, 2), {"wti": date(2026, 11, 27)}, fail={"vix"})
    assert result.status == "PARTIAL"
    assert "1 of" in result.reason and "unavailable" in result.reason
    assert "wti (2026-11-27 < expected 2026-12-01)" in result.reason


def test_dataset_date_defaults_to_today_in_jst(monkeypatch):
    provider = MarketProvider(fetcher=fetcher_for({}, {m: date(2000, 1, 3) for m in ("JP", "US", "FX")}))
    assert provider.today is None
    assert provider.collect().status == "PARTIAL"  # data from 2000 is never current today


# --- investor_dna ---------------------------------------------------------------------------------

TARGET = date(2026, 12, 2)


def dna(source_date: str) -> dict:
    return {"schema_version": 1, "generated_at": "2026-12-02T07:00:00+09:00", "source_updated_date": source_date}


@pytest.mark.parametrize("source,status,age", [
    ("2026-12-02", "OK", None),
    ("2026-11-25", "OK", None),     # 7 days: still within the limit
    ("2026-11-24", "STALE", 8),     # 8 days: beyond the limit
    ("2026-08-06", "STALE", 118),   # the 12/2 case in #1233
])
def test_investor_dna_freshness_limit_boundary(source, status, age):
    meta = gmd.investor_dna_metadata(dna(source), target_date=TARGET, source_reference="fixture")
    assert meta["status"] == status
    assert meta["as_of"] == source
    if status == "STALE":
        assert (meta["age_days"], meta["freshness_limit_days"], meta["reason_code"]) == (age, 7, "age_exceeds_limit")
        assert f"{age} days old (freshness limit 7)" in meta["reason"]


def test_investor_dna_provider_reports_stale_with_structured_fields(tmp_path):
    path = tmp_path / "investor-dna.json"
    path.write_text(json.dumps(dna("2026-08-06")), encoding="utf-8")
    result = gmd.InvestorDnaFileProvider(path, target_date=TARGET).collect()
    assert result.status == "STALE"
    assert (result.age_days, result.freshness_limit_days, result.as_of) == (118, 7, "2026-08-06")
    assert result.data["source_updated_date"] == "2026-08-06"  # payload kept


@pytest.mark.parametrize("mixed", [True, False], ids=["mixed-provider-branch", "pure-file-branch"])
def test_generated_dataset_marks_old_investor_dna_stale(tmp_path, monkeypatch, mixed):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "investor-dna.json"
    path.write_text(json.dumps(dna("2026-08-06")), encoding="utf-8")
    output = tmp_path / "out" / "morning-dataset.json"
    argv = ["generate_morning_dataset.py", "--as-of", TARGET.isoformat(), "--investor-dna", str(path),
            "--output", str(output)] + (["--repo-events"] if mixed else [])
    monkeypatch.setattr(sys, "argv", argv)
    gmd.main()
    row = next(r for r in json.loads(output.read_text(encoding="utf-8"))["source_status"] if r["name"] == "investor_dna")
    assert row["status"] == "STALE"
    assert (row["age_days"], row["freshness_limit_days"], row["reason_code"]) == (118, 7, "age_exceeds_limit")
