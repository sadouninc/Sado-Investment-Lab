"""Read-only swing context: rebound from a period low and distance to the period high (#1041).

担当: ♦️ソラ

Pure helper for the Morning Cockpit (#826 / #568). From a supplied daily close
series it reports, over an explicit observation window ``[window_start, as_of]``:

* the period high and period low (value and date), and whether the low came
  after the high (a drop within the window);
* the current close (latest observation on or before ``as_of``);
* ``rebound_from_low``  = current / low - 1
* ``below_high``        = 1 - current / high
* ``upside_to_high``    = high / current - 1

It states facts only. Whether a rebound means the trend has recovered is not
decided here (``trend_recovery: NOT_ASSESSED``), and it never produces BUY /
SELL / HOLD or any order. It never fetches, persists or schedules anything.

Fail closed (``status: UNKNOWN`` with reasons, all ratios ``None``):

* any observation dated after ``as_of`` (future data is not allowed);
* mixed adjustment bases in the window, or a basis different from the
  expected one;
* malformed rows (bad date, non-finite / non-positive / bool / non-numeric
  close, missing basis) or conflicting closes for one date (identical
  duplicates count once);
* no observation in the window, or a derived ratio that is not finite.
"""
from __future__ import annotations

from datetime import date
from math import isfinite
import re
from typing import Any

SCHEMA = "swing_recovery_context_v1"
STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DISCLAIMER = ("Observed price facts only; not a trend-recovery judgement, "
              "investment recommendation, BUY/SELL/HOLD signal or order.")


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return None if type(value) is not date else value  # reject datetime subclasses
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _close(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) and number > 0 else None


def _ratio(value: float) -> float | None:
    return value if isfinite(value) else None


def build_swing_recovery_context(
    observations: Any,
    *,
    as_of: Any,
    window_start: Any,
    expected_adjustment_basis: str | None = None,
) -> dict[str, Any]:
    """Deterministic swing context. Raises ValueError only for an invalid window argument."""
    end, start = _date(as_of), _date(window_start)
    if end is None or start is None or start > end:
        raise ValueError("as_of and window_start must be YYYY-MM-DD dates with window_start <= as_of")

    reasons: list[str] = []
    anomalies: list[dict[str, Any]] = []
    if not isinstance(observations, list):
        reasons.append("observations is not a list")
        observations = []

    by_date: dict[date, tuple[float, str]] = {}
    before_window = future = 0
    for index, row in enumerate(observations):
        day = _date(row.get("date")) if isinstance(row, dict) else None
        close = _close(row.get("close")) if isinstance(row, dict) else None
        basis = row.get("adjustment_basis") if isinstance(row, dict) else None
        if day is None or close is None or not isinstance(basis, str) or not basis:
            anomalies.append({"code": "MALFORMED_OBSERVATION", "index": index})
            continue
        if day > end:
            future += 1
            continue
        if day < start:
            before_window += 1
            continue
        if day in by_date and by_date[day] != (close, basis):
            anomalies.append({"code": "CONFLICTING_OBSERVATION", "date": day.isoformat()})
            continue
        by_date[day] = (close, basis)

    conflicting = {a["date"] for a in anomalies if a["code"] == "CONFLICTING_OBSERVATION"}
    for day in [d for d in by_date if d.isoformat() in conflicting]:
        del by_date[day]  # a conflicted date is unusable, whichever copy came first

    if future:
        reasons.append(f"{future} observation(s) dated after as_of (future data not allowed)")
    if any(a["code"] == "MALFORMED_OBSERVATION" for a in anomalies):
        reasons.append("malformed observation(s) in input")
    if conflicting:
        reasons.append("conflicting closes for the same date: " + ", ".join(sorted(conflicting)))
    bases = sorted({basis for _, basis in by_date.values()})
    if len(bases) > 1:
        reasons.append("mixed adjustment bases in the window: " + ", ".join(bases))
    elif bases and expected_adjustment_basis is not None and bases[0] != expected_adjustment_basis:
        reasons.append(f"adjustment basis {bases[0]!r} differs from expected {expected_adjustment_basis!r}")
    if not by_date:
        reasons.append("no observation in the window")

    facts: dict[str, Any] = {"period_high": None, "period_low": None, "current": None,
                             "low_after_high": None, "rebound_observed": None}
    ratios: dict[str, Any] = {"rebound_from_low": None, "below_high": None, "upside_to_high": None}
    if not reasons:
        days = sorted(by_date)
        # earliest date wins ties so the result does not depend on input order
        high_day = min(days, key=lambda d: (-by_date[d][0], d))
        low_day = min(days, key=lambda d: (by_date[d][0], d))
        current_day = days[-1]
        high, low, current = by_date[high_day][0], by_date[low_day][0], by_date[current_day][0]
        facts = {
            "period_high": {"date": high_day.isoformat(), "close": high},
            "period_low": {"date": low_day.isoformat(), "close": low},
            "current": {"date": current_day.isoformat(), "close": current},
            "low_after_high": low_day > high_day,
            "rebound_observed": current_day > low_day and current > low,
        }
        ratios = {
            "rebound_from_low": _ratio(current / low - 1),
            "below_high": _ratio(1 - current / high),
            "upside_to_high": _ratio(high / current - 1),
        }
        if any(v is None for v in ratios.values()):
            reasons.append("derived ratio is not finite")
            ratios = {k: None for k in ratios}

    return {
        "schema": SCHEMA,
        "status": STATUS_OK if not reasons else STATUS_UNKNOWN,
        "unknown_reasons": reasons,
        "window": {"start": start.isoformat(), "as_of": end.isoformat(),
                   "observations_in_window": len(by_date) if not reasons else None},
        "adjustment_basis": bases[0] if len(bases) == 1 else None,
        "facts": facts if not reasons else {k: None for k in facts},
        "ratios": ratios if not reasons else {k: None for k in ratios},
        "trend_recovery": "NOT_ASSESSED",
        "counts": {"before_window_ignored": before_window, "after_as_of": future,
                   "anomalies": len(anomalies)},
        "anomalies": sorted(anomalies, key=lambda a: (a["code"], str(a.get("date", a.get("index", ""))))),
        "disclaimer": DISCLAIMER,
        "side_effects": "none (offline; no fetch, persistence, order or recommendation)",
    }
