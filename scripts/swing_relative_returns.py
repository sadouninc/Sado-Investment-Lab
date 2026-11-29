#!/usr/bin/env python3
"""Read-only relative return comparison for semiconductor swing observation (Issue #1040).

Given daily close series for one security, its market benchmark and its sector
benchmark, compute the return of each series over the same observation windows
(1 / 5 / 20 trading observations by default) and the differences
security - market and security - sector.

Contract:
- Pure function over caller-supplied (synthetic or canonical) series. No fetch,
  no file IO, no live wiring.
- A window is computed only when all three series share the exact same dated
  observations for that window. Missing, non-synchronous, future-dated,
  invalid or zero-denominator data yields ``UNKNOWN`` with a reason instead of
  silently dropping dates.
- Observation periods are for display only. This module emits no BUY/SELL/HOLD
  signal, no ranking and no threshold.
- Existing Money Flow output (e.g. ``metrics`` from
  ``money_flow_sector_adapter.derive_sector_scores``) is attached unchanged as a
  reference; it is not recomputed or reinterpreted here.
"""
from __future__ import annotations

import math
from copy import deepcopy
from datetime import date
from typing import Any, Iterable, Mapping

DEFAULT_PERIODS: tuple[int, ...] = (1, 5, 20)
SERIES_ROLES: tuple[str, ...] = ("security", "market", "sector")

STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"

REASON_FUTURE_OBSERVATION = "FUTURE_OBSERVATION"
REASON_DUPLICATE_DATE = "DUPLICATE_DATE"
REASON_INVALID_VALUE = "INVALID_VALUE"
REASON_END_DATE_MISSING = "END_DATE_MISSING"
REASON_INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
REASON_NOT_SYNCHRONIZED = "SERIES_NOT_SYNCHRONIZED"
REASON_DENOMINATOR_ZERO = "DENOMINATOR_ZERO"
REASON_NON_FINITE_RESULT = "NON_FINITE_RESULT"

DISPLAY_NOTE = "observation periods are display-only; not trade thresholds or signals"


class SwingRelativeReturnsError(ValueError):
    """Raised for structurally invalid requests (caller bugs), not data-quality issues."""


def _parse_date(value: Any, field: str) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    if parsed.isoformat() != value:
        return None
    return parsed


def _periods(raw: Iterable[Any]) -> tuple[int, ...]:
    periods = tuple(raw)
    if not periods:
        raise SwingRelativeReturnsError("periods must not be empty")
    for period in periods:
        if isinstance(period, bool) or not isinstance(period, int) or period < 1:
            raise SwingRelativeReturnsError(f"period must be a positive integer: {period!r}")
    if len(set(periods)) != len(periods):
        raise SwingRelativeReturnsError("periods must be unique")
    return periods


def _series_input(role: str, raw: Any) -> tuple[str, Any]:
    if not isinstance(raw, Mapping):
        raise SwingRelativeReturnsError(f"{role} must be an object")
    symbol = raw.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise SwingRelativeReturnsError(f"{role}.symbol must be a non-empty string")
    closes = raw.get("closes")
    if not isinstance(closes, list):
        raise SwingRelativeReturnsError(f"{role}.closes must be a list")
    return symbol.strip(), closes


def _normalize_closes(
    rows: list[Any], as_of: date
) -> tuple[list[tuple[date, float]], str | None]:
    """Return date-sorted (date, close) rows or a series-level UNKNOWN reason."""

    by_date: dict[date, float] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            return [], REASON_INVALID_VALUE
        day = _parse_date(row.get("date"), "date")
        if day is None:
            return [], REASON_INVALID_VALUE
        close = row.get("close")
        if isinstance(close, bool) or not isinstance(close, (int, float)):
            return [], REASON_INVALID_VALUE
        try:
            close = float(close)
        except (OverflowError, ValueError):
            return [], REASON_INVALID_VALUE
        if not math.isfinite(close) or close < 0:
            return [], REASON_INVALID_VALUE
        if day > as_of:
            return [], REASON_FUTURE_OBSERVATION
        if day in by_date:
            return [], REASON_DUPLICATE_DATE
        by_date[day] = close
    return sorted(by_date.items()), None


def _finite_round(value: float) -> float | None:
    """Round to 6 decimals, or None when the value (or its rounding) is not finite."""
    if not math.isfinite(value):
        return None
    try:
        rounded = round(value, 6)
    except OverflowError:
        return None
    return rounded if math.isfinite(rounded) else None


def _pct(start: float, end: float) -> float | None:
    try:
        raw = (end / start - 1.0) * 100.0
    except (OverflowError, ZeroDivisionError):
        return None
    return _finite_round(raw)


def _unknown(period: int, reason: str, detail: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "period_observations": period,
        "status": STATUS_UNKNOWN,
        "reason": reason,
        "base_date": None,
        "end_date": None,
        "returns_pct": None,
        "vs_market_pct": None,
        "vs_sector_pct": None,
    }
    if detail is not None:
        item["detail"] = detail
    return item


def _window(
    period: int, as_of: date, normalized: Mapping[str, list[tuple[date, float]]]
) -> dict[str, Any]:
    windows: dict[str, list[tuple[date, float]]] = {}
    for role in SERIES_ROLES:
        rows = normalized[role]
        if not rows or rows[-1][0] != as_of:
            return _unknown(period, REASON_END_DATE_MISSING, role)
        if len(rows) < period + 1:
            return _unknown(period, REASON_INSUFFICIENT_HISTORY, role)
        windows[role] = rows[-(period + 1):]

    reference_dates = [day for day, _ in windows["security"]]
    for role in ("market", "sector"):
        if [day for day, _ in windows[role]] != reference_dates:
            return _unknown(period, REASON_NOT_SYNCHRONIZED, role)

    returns: dict[str, float] = {}
    for role in SERIES_ROLES:
        start = windows[role][0][1]
        end = windows[role][-1][1]
        if start == 0:
            return _unknown(period, REASON_DENOMINATOR_ZERO, role)
        value = _pct(start, end)
        if value is None:
            return _unknown(period, REASON_NON_FINITE_RESULT, role)
        returns[role] = value

    vs_market = _finite_round(returns["security"] - returns["market"])
    if vs_market is None:
        return _unknown(period, REASON_NON_FINITE_RESULT, "vs_market")
    vs_sector = _finite_round(returns["security"] - returns["sector"])
    if vs_sector is None:
        return _unknown(period, REASON_NON_FINITE_RESULT, "vs_sector")

    return {
        "period_observations": period,
        "status": STATUS_OK,
        "reason": None,
        "base_date": reference_dates[0].isoformat(),
        "end_date": reference_dates[-1].isoformat(),
        "returns_pct": dict(returns),
        "vs_market_pct": vs_market,
        "vs_sector_pct": vs_sector,
    }


def compute_relative_returns(
    *,
    as_of: str,
    security: Mapping[str, Any],
    market: Mapping[str, Any],
    sector: Mapping[str, Any],
    periods: Iterable[int] = DEFAULT_PERIODS,
    money_flow_reference: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare security returns with market and sector returns over aligned windows.

    Each series is ``{"symbol": str, "closes": [{"date": "YYYY-MM-DD", "close": number}]}``.
    ``as_of`` is the common end date every series must contain.
    """

    as_of_date = _parse_date(as_of, "as_of")
    if as_of_date is None:
        raise SwingRelativeReturnsError("as_of must be an ISO date (YYYY-MM-DD)")
    period_list = _periods(periods)
    if money_flow_reference is not None and not isinstance(money_flow_reference, Mapping):
        raise SwingRelativeReturnsError("money_flow_reference must be an object when provided")

    raw_inputs = {"security": security, "market": market, "sector": sector}
    symbols: dict[str, str] = {}
    normalized: dict[str, list[tuple[date, float]]] = {}
    series_issue: tuple[str, str] | None = None
    for role in SERIES_ROLES:
        symbol, rows = _series_input(role, raw_inputs[role])
        symbols[role] = symbol
        clean, reason = _normalize_closes(rows, as_of_date)
        normalized[role] = clean
        if reason is not None and series_issue is None:
            series_issue = (reason, role)

    if series_issue is not None:
        reason, role = series_issue
        results = [_unknown(period, reason, role) for period in period_list]
    else:
        results = [_window(period, as_of_date, normalized) for period in period_list]

    return {
        "schema": "swing_relative_returns_v1",
        "as_of": as_of_date.isoformat(),
        "symbols": symbols,
        "display_only": True,
        "note": DISPLAY_NOTE,
        "periods": results,
        "money_flow_reference": deepcopy(dict(money_flow_reference)) if money_flow_reference is not None else None,
    }
