#!/usr/bin/env python3
"""Read-only identity / basis alignment of price series used together (Issue #1086).

A relative comparison such as #1040 (security vs market vs sector benchmark)
is only meaningful when every series is the instrument it claims to be and the
series are expressed on a comparable basis. This module explains, per series
role, whether its security id, symbol, exchange, currency, adjustment basis
and price type match the expected identity, and across roles whether the
series can be compared.

Contract:
- Input is caller-supplied metadata only (no prices, no fetch, no file IO,
  inputs are not mutated). Field names follow the canonical
  ``scripts.canonical_market_data.PriceIdentityExpectation`` (#633). The price
  gate itself (price value, ``price_as_of``, freshness, provider status) is NOT
  re-implemented here: use ``evaluate_price_identity_gate`` for that.
- Roles are ``security`` / ``market`` / ``sector`` (``swing_relative_returns``
  roles). Series in different roles are different instruments: they are never
  required to share an id, symbol or exchange. The same ``security_id`` in two
  roles is a contradiction (``SAME_INSTRUMENT_IN_DIFFERENT_ROLES``).
- Per role, every identity field is compared with the expected identity for
  that role. No expectation means ``NOT_CHECKED``, which is UNKNOWN, never a
  match. Values are compared exactly; nothing is normalized or guessed.
- Across roles, ``currency`` and ``price_type`` must be the same; a difference
  is ``NOT_COMPARABLE``. ``exchange`` and ``adjustment_basis`` are reported as
  SAME / DIFFERENT for information only, because an index benchmark may
  legitimately differ (the existing BOJ alignment check compares adjustment
  bases among securities only); each role's own value is still verified
  against its expected identity.
- Overall ``status``: ``NOT_COMPARABLE`` when any contradiction is known,
  otherwise ``UNKNOWN`` when anything is missing, invalid or not checked,
  otherwise ``COMPARABLE``.
- Display-only context: no trade threshold, label or signal.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping

SCHEMA = "market_identity_alignment_v1"

COMPARABLE = "COMPARABLE"
NOT_COMPARABLE = "NOT_COMPARABLE"
UNKNOWN = "UNKNOWN"

ROLES: tuple[str, ...] = ("security", "market", "sector")
FIELDS: tuple[str, ...] = ("security_id", "symbol", "exchange", "currency", "adjustment_basis", "price_type")
BLOCKING_CROSS_ROLE: tuple[str, ...] = ("currency", "price_type")
INFORMATIONAL_CROSS_ROLE: tuple[str, ...] = ("exchange", "adjustment_basis")

# Per-series identity state.
MATCH = "MATCH"
MISMATCH = "MISMATCH"
NOT_CHECKED = "NOT_CHECKED"

# Cross-role attribute state.
SAME = "SAME"
DIFFERENT = "DIFFERENT"

# Reasons.
SERIES_INVALID = "SERIES_INVALID"
ROW_INVALID = "ROW_INVALID"
ROLE_UNKNOWN = "ROLE_UNKNOWN"
ROLE_MISSING = "ROLE_MISSING"
ROLE_CONFLICT = "ROLE_CONFLICT"
FIELD_MISSING = "FIELD_MISSING"
EXPECTED_INVALID = "EXPECTED_INVALID"
IDENTITY_NOT_CHECKED = "IDENTITY_NOT_CHECKED"
IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
CROSS_ROLE_DIFFERENT = "CROSS_ROLE_DIFFERENT"
CROSS_ROLE_UNKNOWN = "CROSS_ROLE_UNKNOWN"
SAME_INSTRUMENT_IN_DIFFERENT_ROLES = "SAME_INSTRUMENT_IN_DIFFERENT_ROLES"

_CONTRADICTIONS = frozenset(
    {ROLE_CONFLICT, IDENTITY_MISMATCH, CROSS_ROLE_DIFFERENT, SAME_INSTRUMENT_IN_DIFFERENT_ROLES}
)

DISCLAIMER = "価格系列の銘柄・市場・基準の整合は表示用の確認であり、売買判断の基準ではありません"


def _text(value: Any) -> str | None:
    """A usable identity value: a non-empty string without surrounding spaces."""

    if isinstance(value, str) and value and value == value.strip():
        return value
    return None


def _row_view(row: Mapping[str, Any]) -> dict[str, str | None]:
    return {field: _text(row.get(field)) for field in FIELDS}


def _required_roles(raw: Iterable[Any]) -> tuple[str, ...]:
    roles = tuple(raw)
    if not roles or any(role not in ROLES for role in roles) or len(set(roles)) != len(roles):
        raise ValueError(f"required_roles must be unique values from {ROLES}")
    return roles


def check_market_identity_alignment(
    *,
    series: Any,
    expected: Any = None,
    required_roles: Iterable[str] = ROLES,
) -> dict[str, Any]:
    """Explain whether price series in different roles can be compared.

    ``series``: ``[{"role", "security_id", "symbol", "exchange", "currency",
    "adjustment_basis", "price_type"}]``. ``expected``: ``{role: {same fields}}``.
    """

    roles_needed = _required_roles(required_roles)
    result: dict[str, Any] = {"schema": SCHEMA, "display_only": True, "disclaimer": DISCLAIMER}
    reasons: list[dict[str, Any]] = []

    if not isinstance(series, (list, tuple)):
        result.update(
            {
                "status": UNKNOWN,
                "reasons": [{"reason": SERIES_INVALID, "detail": "series must be an array"}],
                "series": [],
                "cross_role": {},
            }
        )
        return result
    if expected is not None and not isinstance(expected, Mapping):
        reasons.append({"reason": EXPECTED_INVALID, "detail": "expected must be an object"})
        expected = None
    expected = dict(expected or {})
    # Unknown keys may mix types (e.g. "x" and 1); sort by repr so the order is
    # stable and never raises TypeError (the input is reported, not crashed on).
    for key in sorted((k for k in expected if k not in ROLES), key=repr):
        reasons.append({"reason": EXPECTED_INVALID, "role": repr(key), "detail": "unknown role in expected"})

    by_role: dict[str, list[dict[str, str | None]]] = {}
    for index, row in enumerate(series):
        if not isinstance(row, Mapping):
            reasons.append({"reason": ROW_INVALID, "index": index, "detail": "series row must be an object"})
            continue
        role = row.get("role")
        if not isinstance(role, str) or role not in ROLES:
            reasons.append({"reason": ROLE_UNKNOWN, "index": index, "role": repr(role)})
            continue
        by_role.setdefault(role, []).append(_row_view(row))

    entries: dict[str, dict[str, Any]] = {}
    for role in ROLES:
        rows = by_role.get(role)
        if not rows:
            if role in roles_needed:
                reasons.append({"reason": ROLE_MISSING, "role": role})
            continue
        distinct = {tuple(sorted(row.items(), key=lambda kv: kv[0])) for row in rows}
        if len(distinct) > 1:
            reasons.append({"reason": ROLE_CONFLICT, "role": role, "count": len(rows)})
            entries[role] = {"role": role, "identity": UNKNOWN, "conflict": True, **{f: None for f in FIELDS}}
            continue
        view = rows[0]
        entry: dict[str, Any] = {"role": role, **view}
        missing = [field for field in FIELDS if view[field] is None]
        if missing:
            reasons.append({"reason": FIELD_MISSING, "role": role, "fields": missing})
            entry["missing_fields"] = missing

        expectation = expected.get(role)
        if expectation is None:
            entry["identity"] = NOT_CHECKED
            reasons.append({"reason": IDENTITY_NOT_CHECKED, "role": role})
        elif not isinstance(expectation, Mapping):
            entry["identity"] = NOT_CHECKED
            reasons.append({"reason": EXPECTED_INVALID, "role": role, "detail": "expectation must be an object"})
        else:
            wanted = _row_view(expectation)
            unknown_fields = [f for f in FIELDS if wanted[f] is None or view[f] is None]
            mismatched = [f for f in FIELDS if f not in unknown_fields and wanted[f] != view[f]]
            if mismatched:
                entry["identity"] = MISMATCH
                entry["identity_mismatches"] = mismatched
                reasons.append({"reason": IDENTITY_MISMATCH, "role": role, "fields": mismatched})
            elif unknown_fields:
                entry["identity"] = UNKNOWN
                entry["identity_unchecked_fields"] = unknown_fields
                if any(wanted[f] is None for f in unknown_fields):
                    reasons.append(
                        {"reason": EXPECTED_INVALID, "role": role, "fields": [f for f in unknown_fields if wanted[f] is None]}
                    )
            else:
                entry["identity"] = MATCH
        entries[role] = entry

    clean = {role: entry for role, entry in entries.items() if not entry.get("conflict")}

    ids = Counter(entry["security_id"] for entry in clean.values() if entry["security_id"] is not None)
    for security_id, count in sorted(ids.items()):
        if count > 1:
            reasons.append(
                {
                    "reason": SAME_INSTRUMENT_IN_DIFFERENT_ROLES,
                    "security_id": security_id,
                    "roles": [role for role in ROLES if role in clean and clean[role]["security_id"] == security_id],
                }
            )

    cross_role: dict[str, dict[str, Any]] = {}
    for field in BLOCKING_CROSS_ROLE + INFORMATIONAL_CROSS_ROLE:
        values = {role: entries[role][field] for role in ROLES if role in entries}
        known = {value for value in values.values() if value is not None}
        if len(known) > 1:
            state = DIFFERENT
        elif (
            not values
            or any(value is None for value in values.values())
            or not set(roles_needed).issubset(values)
        ):
            state = UNKNOWN
        else:
            state = SAME
        blocking = field in BLOCKING_CROSS_ROLE
        cross_role[field] = {"state": state, "values": values, "blocking": blocking}
        if blocking and state == DIFFERENT:
            reasons.append({"reason": CROSS_ROLE_DIFFERENT, "field": field})
        elif blocking and state == UNKNOWN:
            reasons.append({"reason": CROSS_ROLE_UNKNOWN, "field": field})

    codes = {reason["reason"] for reason in reasons}
    if codes & _CONTRADICTIONS:
        status = NOT_COMPARABLE
    elif codes:
        status = UNKNOWN
    else:
        status = COMPARABLE

    result.update(
        {
            "status": status,
            "reasons": reasons,
            "series": [entries[role] for role in ROLES if role in entries],
            "cross_role": cross_role,
        }
    )
    return result


__all__ = ["check_market_identity_alignment"]
