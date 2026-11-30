"""Read-only swing context: gap from the previous session close to today's open (#1061).

担当: ♦️ソラ

Pure helper over the existing canonical ``scripts.boj_market_data.MarketDataRecord``
contract. For one security it reports, for the latest session on or before
``as_of``:

* ``gap``      = today's open / previous session close - 1
* the two values and their session dates

Facts only: no threshold, ranking, BUY/SELL/HOLD or order. Nothing is fetched,
persisted or scheduled.

Fail closed (``status: UNKNOWN`` with reasons and no gap) unless all hold:

* the previous session is the immediately preceding entry of the caller's
  trading-session calendar (sessions are never inferred from weekdays), and the
  record's own ``previous_market_date`` / ``previous_close``, when present,
  agree with it;
* both records are for the requested security, use the same adjustment basis
  (and the expected one, when given), and carry finite, positive, non-bool
  ``open`` / ``close``;
* nothing is in the future: market dates and ``source_timestamp`` are on or
  before ``as_of`` (a timezone-aware instant), and source timestamps are valid
  timezone-aware ISO-8601 (confirmed values only);
* supply contract for "confirmed": a record's ``source_timestamp``, converted
  to JST, falls on or after its own session date. A value observed before its
  session (e.g. a stale copy relabelled as today's open) is rejected;
* neither session is a caller-supplied corporate-action (e.g. split) date;
* exactly one record per session (identical duplicates count once).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Any, Iterable

from scripts.boj_market_data import MarketDataRecord

SCHEMA = "swing_gap_context_v1"
STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
_JST = timezone(timedelta(hours=9))
DISCLAIMER = "Observed price facts only; not a threshold, signal, recommendation or order."


def _plain_date(value: Any) -> date | None:
    return value if isinstance(value, date) and not isinstance(value, datetime) else None


def _instant(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def _price(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) and number > 0 else None


def _identity(record: MarketDataRecord) -> tuple:
    return (record.instrument_code, record.market_date, record.source_timestamp, record.open, record.close,
            record.adjustment_basis, record.previous_close, record.previous_market_date)


def build_swing_gap_context(
    records: Any,
    *,
    security_code: str,
    sessions: Iterable[date],
    as_of: Any,
    expected_adjustment_basis: str | None = None,
    corporate_action_dates: Iterable[date] = (),
) -> dict[str, Any]:
    """Deterministic gap context. Raises ValueError only for invalid arguments."""
    if not isinstance(security_code, str) or not security_code.strip():
        raise ValueError("security_code must be a non-empty string")
    cutoff = _instant(as_of)
    if cutoff is None:
        raise ValueError("as_of must be a timezone-aware datetime or ISO-8601 instant")
    try:
        as_of_day = cutoff.astimezone(_JST).date()
    except OverflowError as exc:
        raise ValueError("as_of is outside the representable JST date range") from exc

    def _dates(value: Any, name: str) -> list[date]:
        if isinstance(value, (str, bytes)) or value is None:
            raise ValueError(f"{name} must be an iterable of dates")
        try:
            items = list(value)
        except TypeError as exc:
            raise ValueError(f"{name} must be an iterable of dates") from exc
        parsed = [_plain_date(d) for d in items]
        if any(d is None for d in parsed):
            raise ValueError(f"{name} must contain only dates")
        return parsed

    calendar = _dates(sessions, "sessions")
    if not calendar or len(set(calendar)) != len(calendar):
        raise ValueError("sessions must be a non-empty list of unique dates")
    calendar = sorted(calendar)
    actions = set(_dates(corporate_action_dates, "corporate_action_dates"))

    reasons: list[str] = []

    def unknown(extra: str | None = None, **facts: Any) -> dict[str, Any]:
        if extra is not None:
            reasons.append(extra)
        return {
            "schema": SCHEMA, "status": STATUS_UNKNOWN, "security_code": security_code,
            "unknown_reasons": list(reasons),
            "current_session": facts.get("current"), "previous_session": facts.get("previous"),
            "current_open": None, "previous_close": None, "gap": None,
            "adjustment_basis": None, "disclaimer": DISCLAIMER,
            "side_effects": "none (offline; no fetch, persistence, signal or order)",
        }

    if not isinstance(records, list) or not all(isinstance(r, MarketDataRecord) for r in records):
        return unknown("records must be a list of MarketDataRecord")

    eligible = [d for d in calendar if d <= as_of_day]
    if len(eligible) < 2:
        return unknown("calendar has no previous session on or before as_of")
    current_day, previous_day = eligible[-1], eligible[-2]
    facts = {"current": current_day.isoformat(), "previous": previous_day.isoformat()}

    mine = [r for r in records if r.instrument_code == security_code]
    future = [r for r in mine if _plain_date(r.market_date) is None or r.market_date > as_of_day]
    if future:
        reasons.append("record(s) dated after as_of or with an invalid market_date (future data not allowed)")

    by_day: dict[date, list[MarketDataRecord]] = {}
    for record in mine:
        day = _plain_date(record.market_date)
        if day in (current_day, previous_day):
            by_day.setdefault(day, []).append(record)
    chosen: dict[date, MarketDataRecord] = {}
    for day in (previous_day, current_day):
        copies = {repr(_identity(r)) for r in by_day.get(day, [])}  # repr: fields may be unhashable
        if not copies:
            reasons.append(f"no record for session {day.isoformat()}")
        elif len(copies) > 1:
            reasons.append(f"conflicting records for session {day.isoformat()}")
        else:
            chosen[day] = by_day[day][0]
    if reasons:
        return unknown(**facts)

    prev, cur = chosen[previous_day], chosen[current_day]
    for label, record in (("previous", prev), ("current", cur)):
        observed = _instant(record.source_timestamp)
        if observed is None:
            reasons.append(f"{label} source_timestamp is not a valid timezone-aware instant")
        elif observed > cutoff:
            reasons.append(f"{label} source_timestamp is after as_of (not yet confirmed at that point)")
        else:
            try:
                observed_day = observed.astimezone(_JST).date()
            except OverflowError:
                observed_day = None
            if observed_day is None or observed_day < record.market_date:
                reasons.append(f"{label} source_timestamp is before its session (not a confirmed value for it)")
    bases = (prev.adjustment_basis, cur.adjustment_basis)
    if not all(isinstance(b, str) and b.strip() for b in bases):
        reasons.append("adjustment basis is missing or not a non-empty string")
    elif bases[0] != bases[1]:
        reasons.append("adjustment basis differs between the two sessions")
    elif expected_adjustment_basis is not None and cur.adjustment_basis != expected_adjustment_basis:
        reasons.append(f"adjustment basis {cur.adjustment_basis!r} differs from expected {expected_adjustment_basis!r}")
    if actions & {previous_day, current_day}:
        reasons.append("corporate action (e.g. split) on one of the sessions")
    open_today, close_prev = _price(cur.open), _price(prev.close)
    if open_today is None:
        reasons.append("current open is missing, zero, negative, non-finite or not a number")
    if close_prev is None:
        reasons.append("previous close is missing, zero, negative, non-finite or not a number")
    if cur.previous_market_date is not None and cur.previous_market_date != previous_day:
        reasons.append("record previous_market_date disagrees with the session calendar")
    if cur.previous_close is not None and close_prev is not None and _price(cur.previous_close) != close_prev:
        reasons.append("record previous_close disagrees with the previous session close")
    if reasons:
        return unknown(**facts)

    gap = open_today / close_prev - 1
    if not isfinite(gap):
        return unknown("gap is not finite", **facts)
    return {
        "schema": SCHEMA, "status": STATUS_OK, "security_code": security_code, "unknown_reasons": [],
        "current_session": current_day.isoformat(), "previous_session": previous_day.isoformat(),
        "current_open": open_today, "previous_close": close_prev, "gap": gap,
        "adjustment_basis": cur.adjustment_basis, "disclaimer": DISCLAIMER,
        "side_effects": "none (offline; no fetch, persistence, signal or order)",
    }
