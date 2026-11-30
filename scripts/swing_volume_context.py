"""Read-only swing context: today's confirmed volume vs the median volume of an explicit past window (#1063).

担当: ♦️ソラ

Pure helper over the existing canonical ``scripts.boj_market_data.MarketDataRecord``
contract. For one security and the latest session on or before ``as_of`` it
reports:

* ``current_volume`` = the current session's full-day volume (confirmed only)
* ``past_median_volume`` = median volume over the ``window_sessions`` calendar
  sessions immediately before the current session
* ``volume_vs_median`` = current_volume / past_median_volume

Facts only: no threshold, ranking, BUY/SELL/HOLD or order. Nothing is fetched,
persisted or scheduled.

Intraday and full-day values are never mixed: the caller supplies the session
calendar and close time (``session_close_jst``), and a volume counts only when
its ``source_timestamp`` (JST) is at or after that close on its own market
date and not after ``as_of``. Trading hours are not invented. Confirmation,
calendar and argument checks reuse ``scripts.swing_range_context`` (#1062).

Fail closed (``status: UNKNOWN`` with reasons and no ratio) when:

* the current session's record is missing or not a confirmed full-day value;
* fewer than ``min_observations`` confirmed past volumes exist in the window
  (missing past sessions are listed; they are never bridged with older days);
* a used volume is missing, negative, zero (ambiguous: no trades vs missing
  data), non-finite, bool or not a number;
* adjustment bases differ (or differ from the expected one): split adjustment
  changes volume;
* a caller-supplied corporate-action date falls in the window or the current
  session; a record of this security is dated after ``as_of``;
* a session has conflicting records (identical duplicates count once);
* a derived value is not finite.
"""
from __future__ import annotations

from datetime import date, datetime, time
from math import isfinite
from statistics import median
from typing import Any, Iterable

from scripts.boj_market_data import MarketDataRecord
from scripts.swing_range_context import _JST, _dates, _instant, _plain_date, _positive_int

SCHEMA = "swing_volume_context_v1"
STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
DISCLAIMER = "Observed volume facts only; not a threshold, signal, recommendation or order."


def _volume(value: Any) -> tuple[float | None, str | None]:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "volume is missing, bool or not a number"
    try:
        number = float(value)
    except OverflowError:
        return None, "volume is too large to represent"
    if not isfinite(number):
        return None, "volume is not finite"
    if number < 0:
        return None, "volume is negative"
    if number == 0:
        return None, "volume is zero (ambiguous: no trades vs missing data)"
    return number, None


def _identity(record: MarketDataRecord) -> str:
    return repr((record.instrument_code, record.market_date, record.source_timestamp,
                 record.volume, record.adjustment_basis))


def build_swing_volume_context(
    records: Any,
    *,
    security_code: str,
    sessions: Iterable[date],
    as_of: Any,
    session_close_jst: time,
    window_sessions: int,
    min_observations: int,
    expected_adjustment_basis: str | None = None,
    corporate_action_dates: Iterable[date] = (),
) -> dict[str, Any]:
    """Deterministic volume context. Raises ValueError only for invalid arguments."""
    if not isinstance(security_code, str) or not security_code.strip():
        raise ValueError("security_code must be a non-empty string")
    cutoff = _instant(as_of)
    if cutoff is None:
        raise ValueError("as_of must be a timezone-aware datetime or ISO-8601 instant")
    try:
        as_of_day = cutoff.astimezone(_JST).date()
    except OverflowError as exc:
        raise ValueError("as_of is outside the representable JST date range") from exc
    if not isinstance(session_close_jst, time) or session_close_jst.tzinfo is not None:
        raise ValueError("session_close_jst must be a naive datetime.time interpreted in JST")
    if not _positive_int(window_sessions) or not _positive_int(min_observations):
        raise ValueError("window_sessions and min_observations must be positive integers")
    if min_observations > window_sessions:
        raise ValueError("min_observations cannot exceed window_sessions")
    calendar = _dates(sessions, "sessions")
    if not calendar or len(set(calendar)) != len(calendar):
        raise ValueError("sessions must be a non-empty list of unique dates")
    calendar = sorted(calendar)
    actions = set(_dates(corporate_action_dates, "corporate_action_dates"))

    reasons: list[str] = []
    base = {"schema": SCHEMA, "security_code": security_code, "disclaimer": DISCLAIMER,
            "side_effects": "none (offline; no fetch, persistence, signal or order)"}

    def unknown(**facts: Any) -> dict[str, Any]:
        return {**base, "status": STATUS_UNKNOWN, "unknown_reasons": list(reasons),
                "current_session": facts.get("current"), "window": facts.get("window"),
                "missing_sessions": facts.get("missing", []), "observations": facts.get("observations"),
                "min_observations": min_observations, "current_volume": None, "past_median_volume": None,
                "volume_vs_median": None, "adjustment_basis": None}

    if not isinstance(records, list) or not all(isinstance(r, MarketDataRecord) for r in records):
        reasons.append("records must be a list of MarketDataRecord")
        return unknown()

    eligible = [d for d in calendar if d <= as_of_day]
    if not eligible:
        reasons.append("calendar has no session on or before as_of")
        return unknown()
    current_day = eligible[-1]
    window = eligible[-1 - window_sessions:-1]
    facts: dict[str, Any] = {"current": current_day.isoformat(), "window": [d.isoformat() for d in window]}
    if len(window) < window_sessions:
        reasons.append(f"calendar has only {len(window)} past session(s) before the current session "
                       f"(window_sessions={window_sessions})")

    mine = [r for r in records if r.instrument_code == security_code]
    if any(_plain_date(r.market_date) is None or r.market_date > as_of_day for r in mine):
        reasons.append("record(s) dated after as_of or with an invalid market_date (future data not allowed)")
    if actions & ({current_day} | set(window)):
        reasons.append("corporate action (e.g. split) on the current session or within the window")

    by_day: dict[date, list[MarketDataRecord]] = {}
    for record in mine:
        day = _plain_date(record.market_date)
        if day is not None and (day == current_day or day in window):
            by_day.setdefault(day, []).append(record)

    def confirmed(record: MarketDataRecord) -> str | None:
        observed = _instant(record.source_timestamp)
        if observed is None:
            return "source_timestamp is not a valid timezone-aware instant"
        if observed > cutoff:
            return "source_timestamp is after as_of (not yet confirmed at that point)"
        try:
            close_at = datetime.combine(record.market_date, session_close_jst, tzinfo=_JST)
        except (OverflowError, TypeError):
            return "session close time cannot be represented"
        if observed < close_at:
            return "source_timestamp is before the session close (intraday value, not full-day)"
        return None

    used: dict[date, tuple[float, Any]] = {}
    missing: list[str] = []
    for day in [current_day] + list(window):
        copies = {_identity(r) for r in by_day.get(day, [])}
        label = "current" if day == current_day else f"past {day.isoformat()}"
        if not copies:
            if day == current_day:
                reasons.append(f"no record for the current session {day.isoformat()}")
            else:
                missing.append(day.isoformat())
            continue
        if len(copies) > 1:
            reasons.append(f"conflicting records for session {day.isoformat()}")
            continue
        record = by_day[day][0]
        problem = confirmed(record)
        volume = None
        if problem is None:
            volume, problem = _volume(record.volume)
        if problem is not None:
            reasons.append(f"{label}: {problem}")
            continue
        used[day] = (volume, record.adjustment_basis)

    bases = {repr(b) for _, b in used.values()}
    raw_bases = [b for _, b in used.values()]
    if any(not isinstance(b, str) or not b.strip() for b in raw_bases):
        reasons.append("adjustment basis is missing or not a non-empty string")
    elif len(bases) > 1:
        reasons.append("adjustment bases differ across the used sessions")
    elif raw_bases and expected_adjustment_basis is not None and raw_bases[0] != expected_adjustment_basis:
        reasons.append(f"adjustment basis differs from expected {expected_adjustment_basis!r}")

    past = [used[d][0] for d in window if d in used]
    facts.update(missing=sorted(missing), observations=len(past))
    if len(past) < min_observations:
        reasons.append(f"insufficient confirmed past observations: {len(past)} < {min_observations}")
    if reasons:
        return unknown(**facts)

    current_volume = used[current_day][0]
    past_median = median(past)  # every past volume is > 0, so the median is > 0
    ratio = current_volume / past_median
    if not isfinite(ratio) or not isfinite(past_median):
        reasons.append("volume ratio is not finite")
        return unknown(**facts)
    return {**base, "status": STATUS_OK, "unknown_reasons": [],
            "current_session": facts["current"], "window": facts["window"],
            "missing_sessions": facts["missing"], "observations": len(past),
            "min_observations": min_observations, "current_volume": current_volume,
            "past_median_volume": past_median, "volume_vs_median": ratio,
            "adjustment_basis": used[current_day][1]}
