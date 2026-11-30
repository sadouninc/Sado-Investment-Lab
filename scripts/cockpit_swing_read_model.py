#!/usr/bin/env python3
"""Pre-display read model joining relative returns and swing recovery (Issue #1088).

The Morning Cockpit (#826, design #1051 stage B) shows, per security, the
relative return against market / sector (#1040, ``swing_relative_returns_v1``)
and the rebound from the period low (#1041, ``swing_recovery_context_v1``).
This module combines the two merged results into one read model that keeps
their observation windows, base dates, security identity, sources and
UNKNOWN states, without recomputing any value.

Contract:
- Inputs are the unmodified outputs of
  ``scripts.swing_relative_returns.compute_relative_returns`` and
  ``scripts.swing_recovery_context.build_swing_recovery_context``, plus the
  symbol the recovery series belongs to (the recovery result carries none).
  Optional ``provenance`` is copied through as the source reference; without
  it the source is reported as ``None`` (never invented).
- Values are copied, never recomputed or rounded. A section that is not
  ``OK`` exposes no numbers (``None``), so UNKNOWN is never shown as zero.
- Structural problems in an input make that section ``UNKNOWN``
  (``INPUT_INVALID``). Internal contradictions (an UNKNOWN entry that still
  carries numbers, an OK entry with missing numbers, a window outside
  ``as_of``) make that section ``UNKNOWN`` (``INPUT_CONTRADICTION``).
- Cross-input contradictions -- different ``as_of`` base dates or a recovery
  symbol different from the relative-return security -- make the whole model
  ``CONFLICT`` and hide all numbers. A missing recovery symbol is ``UNKNOWN``
  identity, never assumed to match; the recovery numbers are then hidden
  (section ``UNKNOWN``) because they cannot be attributed to the security.
- Two entries for the same period contradict each other: both values are
  hidden and the period becomes ``UNKNOWN``.
- Numbers that cannot be represented as finite floats (NaN, inf, huge ints)
  are treated as invalid input, never raised as an exception.
- Base-date agreement is not freshness: ``freshness`` is always
  ``NOT_ASSESSED`` here. No trend judgement, threshold, label or trade signal.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import math
import re
from copy import deepcopy
from datetime import date
from typing import Any, Mapping

SCHEMA = "cockpit_swing_read_model_v1"
RELATIVE_SCHEMA = "swing_relative_returns_v1"
RECOVERY_SCHEMA = "swing_recovery_context_v1"

OK = "OK"
PARTIAL = "PARTIAL"
UNKNOWN = "UNKNOWN"
CONFLICT = "CONFLICT"

MATCH = "MATCH"
MISMATCH = "MISMATCH"

NOT_ASSESSED = "NOT_ASSESSED"

INPUT_INVALID = "INPUT_INVALID"
INPUT_CONTRADICTION = "INPUT_CONTRADICTION"
SECTION_UNKNOWN = "SECTION_UNKNOWN"
BASE_DATE_MISMATCH = "BASE_DATE_MISMATCH"
IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
IDENTITY_UNKNOWN = "IDENTITY_UNKNOWN"

ROLES = ("security", "market", "sector")
RECOVERY_FACTS = ("period_high", "period_low", "current", "low_after_high", "rebound_observed")
RECOVERY_RATIOS = ("rebound_from_low", "below_high", "upside_to_high")
RETURN_FIELDS = ("vs_market_pct", "vs_sector_pct")

DISCLAIMER = "相対騰落と戻り幅は観測事実の表示用モデルであり、トレンド回復の判定や売買推奨ではありません"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        # A huge int (e.g. 10**400) cannot become a float; that is malformed input, not a crash.
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _symbol(value: Any) -> str | None:
    return value if isinstance(value, str) and value and value == value.strip() else None


def _provenance(provenance: Any, key: str) -> Any:
    if isinstance(provenance, Mapping) and key in provenance:
        return deepcopy(provenance[key])
    return None


# --- relative returns --------------------------------------------------


def _relative_period(raw: Any, as_of: date) -> tuple[dict[str, Any] | None, str | None]:
    """Return (period view, contradiction detail)."""

    if not isinstance(raw, Mapping):
        return None, "period must be an object"
    period = raw.get("period_observations")
    if isinstance(period, bool) or not isinstance(period, int) or period < 1:
        return None, "period_observations must be a positive integer"
    status = raw.get("status")
    returns = raw.get("returns_pct")
    view: dict[str, Any] = {
        "period_observations": period,
        "status": status,
        "reason": raw.get("reason"),
        "base_date": raw.get("base_date"),
        "end_date": raw.get("end_date"),
        "returns_pct": None,
        "vs_market_pct": None,
        "vs_sector_pct": None,
    }
    if status == UNKNOWN:
        carries = returns is not None or any(raw.get(field) is not None for field in RETURN_FIELDS)
        if carries or raw.get("base_date") is not None or raw.get("end_date") is not None:
            return view, f"period {period}: UNKNOWN entry carries values"
        return view, None
    if status != OK:
        return view, f"period {period}: unsupported status {status!r}"
    base, end = _date(raw.get("base_date")), _date(raw.get("end_date"))
    if base is None or end is None or base > end or end != as_of:
        return view, f"period {period}: window must be base_date <= end_date == as_of"
    if not isinstance(returns, Mapping) or set(returns) != set(ROLES) or not all(_number(returns[r]) for r in ROLES):
        return view, f"period {period}: returns_pct must hold finite security/market/sector values"
    if not all(_number(raw.get(field)) for field in RETURN_FIELDS):
        return view, f"period {period}: relative differences must be finite numbers"
    view.update(
        {
            "returns_pct": {role: returns[role] for role in ROLES},
            "vs_market_pct": raw["vs_market_pct"],
            "vs_sector_pct": raw["vs_sector_pct"],
        }
    )
    return view, None


def _relative_section(raw: Any, provenance: Any) -> tuple[dict[str, Any], date | None, dict[str, str | None]]:
    section: dict[str, Any] = {
        "status": UNKNOWN,
        "source": {"schema": RELATIVE_SCHEMA, "provenance": _provenance(provenance, "relative_returns")},
        "as_of": None,
        "periods": [],
        "problems": [],
    }
    symbols: dict[str, str | None] = {role: None for role in ROLES}
    if not isinstance(raw, Mapping) or raw.get("schema") != RELATIVE_SCHEMA:
        section["problems"].append({"problem": INPUT_INVALID, "detail": f"expected schema {RELATIVE_SCHEMA}"})
        return section, None, symbols
    as_of = _date(raw.get("as_of"))
    raw_symbols = raw.get("symbols")
    periods = raw.get("periods")
    if as_of is None:
        section["problems"].append({"problem": INPUT_INVALID, "detail": "as_of must be YYYY-MM-DD"})
    if isinstance(raw_symbols, Mapping):
        symbols = {role: _symbol(raw_symbols.get(role)) for role in ROLES}
    if any(value is None for value in symbols.values()):
        section["problems"].append({"problem": INPUT_INVALID, "detail": "symbols must name security, market and sector"})
    if not isinstance(periods, (list, tuple)) or not periods:
        section["problems"].append({"problem": INPUT_INVALID, "detail": "periods must be a non-empty array"})
    if section["problems"] or as_of is None:
        return section, as_of, symbols

    section["as_of"] = as_of.isoformat()
    seen: dict[int, dict[str, Any]] = {}
    views: list[dict[str, Any]] = []
    for raw_period in periods:
        view, contradiction = _relative_period(raw_period, as_of)
        if view is None:
            section["problems"].append({"problem": INPUT_INVALID, "detail": contradiction})
            continue
        first = seen.get(view["period_observations"])
        if first is not None:
            # Two entries for one period contradict each other: neither value can be shown.
            section["problems"].append(
                {"problem": INPUT_CONTRADICTION, "detail": f"period {view['period_observations']} listed twice"}
            )
            first.update(
                {"status": UNKNOWN, "reason": INPUT_CONTRADICTION, "returns_pct": None, "vs_market_pct": None, "vs_sector_pct": None}
            )
            continue
        seen[view["period_observations"]] = view
        if contradiction:
            section["problems"].append({"problem": INPUT_CONTRADICTION, "detail": contradiction})
            view.update({"status": UNKNOWN, "returns_pct": None, "vs_market_pct": None, "vs_sector_pct": None})
        views.append(view)
    views.sort(key=lambda view: view["period_observations"])
    section["periods"] = views

    ok = [view for view in views if view["status"] == OK]
    if any(p["problem"] == INPUT_INVALID for p in section["problems"]) or not ok:
        section["status"] = UNKNOWN
    elif len(ok) == len(views) and not section["problems"]:
        section["status"] = OK
    else:
        section["status"] = PARTIAL
    if section["status"] == UNKNOWN:
        for view in views:
            view.update({"returns_pct": None, "vs_market_pct": None, "vs_sector_pct": None})
    return section, as_of, symbols


# --- recovery ----------------------------------------------------------


def _empty_recovery() -> dict[str, Any]:
    return {
        "facts": {key: None for key in RECOVERY_FACTS},
        "ratios": {key: None for key in RECOVERY_RATIOS},
    }


def _point(value: Any, as_of: date, start: date) -> bool:
    if not isinstance(value, Mapping):
        return False
    day = _date(value.get("date"))
    close = value.get("close")
    return day is not None and start <= day <= as_of and _number(close) and close > 0


def _recovery_section(raw: Any, provenance: Any) -> tuple[dict[str, Any], date | None]:
    section: dict[str, Any] = {
        "status": UNKNOWN,
        "source": {"schema": RECOVERY_SCHEMA, "provenance": _provenance(provenance, "recovery_context")},
        "window": None,
        "adjustment_basis": None,
        "trend_recovery": NOT_ASSESSED,
        "unknown_reasons": [],
        "problems": [],
        **_empty_recovery(),
    }
    if not isinstance(raw, Mapping) or raw.get("schema") != RECOVERY_SCHEMA:
        section["problems"].append({"problem": INPUT_INVALID, "detail": f"expected schema {RECOVERY_SCHEMA}"})
        return section, None
    window = raw.get("window")
    start = _date(window.get("start")) if isinstance(window, Mapping) else None
    as_of = _date(window.get("as_of")) if isinstance(window, Mapping) else None
    if start is None or as_of is None or start > as_of:
        section["problems"].append({"problem": INPUT_INVALID, "detail": "window must be start <= as_of (YYYY-MM-DD)"})
        return section, None
    reasons = raw.get("unknown_reasons")
    reasons = list(reasons) if isinstance(reasons, (list, tuple)) and all(isinstance(r, str) for r in reasons) else None
    if reasons is None:
        section["problems"].append({"problem": INPUT_INVALID, "detail": "unknown_reasons must be a list of strings"})
        return section, as_of
    section["window"] = {
        "start": start.isoformat(),
        "as_of": as_of.isoformat(),
        "observations_in_window": window.get("observations_in_window"),
    }
    section["unknown_reasons"] = reasons
    if raw.get("trend_recovery") != NOT_ASSESSED:
        section["problems"].append({"problem": INPUT_CONTRADICTION, "detail": "trend_recovery must stay NOT_ASSESSED"})
        return section, as_of

    status = raw.get("status")
    facts = raw.get("facts") if isinstance(raw.get("facts"), Mapping) else {}
    ratios = raw.get("ratios") if isinstance(raw.get("ratios"), Mapping) else {}
    if status == UNKNOWN:
        if not reasons or any(facts.get(k) is not None for k in RECOVERY_FACTS) or any(
            ratios.get(k) is not None for k in RECOVERY_RATIOS
        ):
            section["problems"].append(
                {"problem": INPUT_CONTRADICTION, "detail": "UNKNOWN result must carry reasons and no values"}
            )
        return section, as_of
    if status != OK:
        section["problems"].append({"problem": INPUT_INVALID, "detail": f"unsupported status {status!r}"})
        return section, as_of

    count = window.get("observations_in_window")
    basis = raw.get("adjustment_basis")
    valid = (
        not reasons
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count >= 1
        and isinstance(basis, str)
        and bool(basis)
        and all(_point(facts.get(k), as_of, start) for k in ("period_high", "period_low", "current"))
        and all(isinstance(facts.get(k), bool) for k in ("low_after_high", "rebound_observed"))
        and all(_number(ratios.get(k)) for k in RECOVERY_RATIOS)
    )
    if not valid:
        section["problems"].append(
            {"problem": INPUT_CONTRADICTION, "detail": "OK result must carry in-window facts, finite ratios and no reasons"}
        )
        return section, as_of
    section.update(
        {
            "status": OK,
            "adjustment_basis": basis,
            "facts": {k: deepcopy(facts[k]) for k in RECOVERY_FACTS},
            "ratios": {k: ratios[k] for k in RECOVERY_RATIOS},
        }
    )
    return section, as_of


# --- model -------------------------------------------------------------


def build_cockpit_swing_read_model(
    *,
    relative_returns: Any,
    recovery_context: Any,
    recovery_symbol: Any,
    provenance: Any = None,
) -> dict[str, Any]:
    """Join the #1040 and #1041 results into one pre-display read model."""

    relative, relative_as_of, symbols = _relative_section(relative_returns, provenance)
    recovery, recovery_as_of = _recovery_section(recovery_context, provenance)
    reasons: list[dict[str, Any]] = []

    recovery_sym = _symbol(recovery_symbol)
    if recovery_sym is None or symbols["security"] is None:
        identity_state = UNKNOWN
        reasons.append({"reason": IDENTITY_UNKNOWN})
    elif recovery_sym != symbols["security"]:
        identity_state = MISMATCH
        reasons.append({"reason": IDENTITY_MISMATCH, "security": symbols["security"], "recovery": recovery_sym})
    else:
        identity_state = MATCH

    if identity_state == UNKNOWN:
        # Without a confirmed recovery symbol the recovery numbers cannot be attributed to the
        # security, so they are quarantined rather than displayed next to its relative returns.
        recovery.update(_empty_recovery())
        if recovery["status"] == OK:
            recovery["status"] = UNKNOWN
            recovery["adjustment_basis"] = None
            recovery["problems"].append(
                {"problem": IDENTITY_UNKNOWN, "detail": "recovery values hidden until the recovery symbol is confirmed"}
            )

    if relative_as_of is not None and recovery_as_of is not None and relative_as_of != recovery_as_of:
        reasons.append(
            {
                "reason": BASE_DATE_MISMATCH,
                "relative_returns": relative_as_of.isoformat(),
                "recovery_context": recovery_as_of.isoformat(),
            }
        )

    for name, section in (("relative_strength", relative), ("recovery", recovery)):
        if section["status"] != OK:
            reasons.append({"reason": SECTION_UNKNOWN, "section": name, "status": section["status"]})

    conflict = any(r["reason"] in (IDENTITY_MISMATCH, BASE_DATE_MISMATCH) for r in reasons)
    if conflict:
        status = CONFLICT
        for view in relative["periods"]:
            view.update({"returns_pct": None, "vs_market_pct": None, "vs_sector_pct": None})
        recovery.update(_empty_recovery())
    elif relative["status"] == OK and recovery["status"] == OK and identity_state == MATCH:
        status = OK
    elif relative["status"] in (OK, PARTIAL) or recovery["status"] == OK:
        status = PARTIAL
    else:
        status = UNKNOWN

    as_of = relative_as_of or recovery_as_of
    return {
        "schema": SCHEMA,
        "display_only": True,
        "disclaimer": DISCLAIMER,
        "status": status,
        "reasons": reasons,
        "as_of": as_of.isoformat() if as_of and not conflict else None,
        "freshness": NOT_ASSESSED,
        "identity": {
            "state": identity_state,
            "security": symbols["security"],
            "market": symbols["market"],
            "sector": symbols["sector"],
            "recovery": recovery_sym,
        },
        "relative_strength": relative,
        "recovery": recovery,
    }


__all__ = ["build_cockpit_swing_read_model"]
