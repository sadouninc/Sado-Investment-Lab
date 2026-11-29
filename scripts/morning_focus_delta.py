#!/usr/bin/env python3
"""Read-only day-over-day delta of verified focus securities (Issue #1043).

Compares the previous and current Morning datasets and classifies each security
as ADDED / REMOVED / CONTINUED / EVIDENCE_CHANGED / UNKNOWN.

Contract:
- Per-day verification is delegated to ``candidate_focus_verification`` (#949);
  it is not reimplemented. Selector ranking rules are not touched and no new
  ranking is produced.
- Both days must be fresh (verified focus available, candidate source OK, valid
  ``as_of``, previous strictly before current). Otherwise the whole delta is
  ``UNKNOWN`` and no security is classified, so missing data never reads as
  removal.
- A security that still has a row today but is not verified (stale, not
  CURRENT, ambiguous identity...) is ``UNKNOWN``, not ``REMOVED``. ``REMOVED``
  requires that the current candidate list has no row for that code at all;
  ``ADDED`` symmetrically requires no row on the previous day.
- Every candidate entry on both days must be an object with a parseable
  security code; otherwise absence cannot be proven and the delta is UNKNOWN.
- Evidence is compared through ``last_researched_at`` and a non-empty list of
  candidate ``reasons``; each reason needs ``factor_type`` and ``factor_key``. Evidence refs are kept in the
  output. When evidence cannot be compared the result is ``UNKNOWN``.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from typing import Any, Mapping

from scripts.ai_morning_analyst import (
    _iso_date,
    _row_code,
    _row_name,
    _verified_row_code,
    candidate_focus_verification,
)

ADDED = "ADDED"
REMOVED = "REMOVED"
CONTINUED = "CONTINUED"
EVIDENCE_CHANGED = "EVIDENCE_CHANGED"
UNKNOWN = "UNKNOWN"

STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"

SNAPSHOT_NOT_VERIFIED = "SNAPSHOT_NOT_VERIFIED"
SNAPSHOT_DATE_UNKNOWN = "SNAPSHOT_DATE_UNKNOWN"
SNAPSHOT_ORDER_INVALID = "SNAPSHOT_ORDER_INVALID"
SNAPSHOT_INCOMPLETE = "SNAPSHOT_INCOMPLETE"

IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
IDENTITY_CONFLICT = "IDENTITY_CONFLICT"
NOT_VERIFIED_CURRENT = "NOT_VERIFIED_CURRENT"
NOT_VERIFIED_PREVIOUS = "NOT_VERIFIED_PREVIOUS"
EVIDENCE_UNAVAILABLE = "EVIDENCE_UNAVAILABLE"
EVIDENCE_AMBIGUOUS = "EVIDENCE_AMBIGUOUS"

REQUIRED_REASON_KEYS = ("factor_type", "factor_key")
REASON_KEYS = ("factor_type", "factor_key", "value_text", "value_numeric", "polarity", "source_reference")

DISCLAIMER = "注目銘柄の前日比較は観測の差分であり、売買判断や順位付けではありません"


def _rows(dataset: Any) -> list[dict[str, Any]]:
    if not isinstance(dataset, Mapping):
        return []
    rows = dataset.get("candidates")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _snapshot_complete(dataset: Any) -> bool:
    """Every candidate entry must be an object with a parseable security code.

    A malformed entry could be the row of a security that disappeared from the
    verified set, so a snapshot containing one cannot prove absence (REMOVED /
    ADDED) and the whole delta is UNKNOWN instead.
    """

    if not isinstance(dataset, Mapping):
        return False
    rows = dataset.get("candidates")
    if not isinstance(rows, list):
        return False
    return all(isinstance(row, dict) and _row_code(row) is not None for row in rows)


def _normalized_reason(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    item: dict[str, Any] = {}
    for key in REASON_KEYS:
        value = raw.get(key)
        if value is None:
            item[key] = None
        elif key == "value_numeric":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            try:
                number = float(value)
            except OverflowError:
                return None
            if not math.isfinite(number):
                return None
            item[key] = number
        elif isinstance(value, str):
            item[key] = " ".join(value.split()) or None
        else:
            return None
    if any(item[key] is None for key in REQUIRED_REASON_KEYS):
        return None  # an empty or anonymous reason is not comparable evidence
    return item


def _evidence(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Comparable evidence of one verified row, or None when it cannot be compared."""

    researched = _iso_date(row.get("last_researched_at"))
    raw_reasons = row.get("reasons")
    if researched is None or not isinstance(raw_reasons, list) or not raw_reasons:
        return None
    reasons: list[dict[str, Any]] = []
    for raw in raw_reasons:
        reason = _normalized_reason(raw)
        if reason is None:
            return None
        reasons.append(reason)
    reasons.sort(key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=False))
    refs = sorted({r["source_reference"] for r in reasons if r["source_reference"]})
    fingerprint_payload = {"last_researched_at": researched.isoformat(), "reasons": reasons}
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "last_researched_at": researched.isoformat(),
        "reasons": reasons,
        "evidence_refs": refs,
        "fingerprint": fingerprint,
    }


def _evidence_by_code(dataset: Any, verification: Mapping[str, Any]) -> dict[str, dict[str, Any] | None]:
    """Evidence for each verified code; None when missing or ambiguous across duplicate rows."""

    as_of = _iso_date(verification.get("as_of"))
    verified = set(verification.get("verified_security_codes") or [])
    seen: dict[str, list[dict[str, Any] | None]] = {}
    for row in _rows(dataset):
        code = _verified_row_code(row, as_of)
        if code is None or code not in verified:
            continue
        seen.setdefault(code, []).append(_evidence(row))
    result: dict[str, dict[str, Any] | None] = {}
    for code, items in seen.items():
        if any(item is None for item in items):
            result[code] = None
            continue
        fingerprints = {item["fingerprint"] for item in items}  # type: ignore[index]
        result[code] = items[0] if len(fingerprints) == 1 else {"ambiguous": True}
    return result


def _codes_with_rows(dataset: Any) -> set[str]:
    return {code for code in (_row_code(row) for row in _rows(dataset)) if code is not None}


def _names(verification: Mapping[str, Any]) -> dict[str, str]:
    return {
        item["security_code"]: item["company_name"]
        for item in verification.get("verified_candidates") or []
        if isinstance(item, dict)
    }


def _row_names(dataset: Any, code: str) -> set[str]:
    return {name for row in _rows(dataset) if _row_code(row) == code and (name := _row_name(row))}


def _snapshot_summary(verification: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "as_of": verification.get("as_of"),
        "verified_focus_available": verification.get("verified_focus_available"),
        "candidate_source_status": verification.get("candidate_source_status"),
        "verified_count": verification.get("verified_count"),
        "reason": verification.get("reason"),
    }


def _entry(code: str, classification: str, **fields: Any) -> dict[str, Any]:
    entry = {
        "security_code": code,
        "classification": classification,
        "unknown_reason": None,
        "company_name": None,
        "previous_evidence": None,
        "current_evidence": None,
        "evidence_changes": None,
    }
    entry.update(fields)
    return entry


def _evidence_changes(prev: Mapping[str, Any], cur: Mapping[str, Any]) -> dict[str, Any]:
    prev_keys = {json.dumps(r, sort_keys=True, ensure_ascii=False) for r in prev["reasons"]}
    cur_keys = {json.dumps(r, sort_keys=True, ensure_ascii=False) for r in cur["reasons"]}
    return {
        "last_researched_at_changed": prev["last_researched_at"] != cur["last_researched_at"],
        "reasons_added": [json.loads(k) for k in sorted(cur_keys - prev_keys)],
        "reasons_removed": [json.loads(k) for k in sorted(prev_keys - cur_keys)],
    }


def _classify(
    code: str,
    *,
    previous: Any,
    current: Any,
    prev_ev: Mapping[str, dict[str, Any] | None],
    cur_ev: Mapping[str, dict[str, Any] | None],
    prev_names: Mapping[str, str],
    cur_names: Mapping[str, str],
    prev_row_codes: set[str],
    cur_row_codes: set[str],
    conflicting: set[str],
) -> dict[str, Any]:
    in_prev, in_cur = code in prev_names, code in cur_names

    if code in conflicting:
        return _entry(code, UNKNOWN, unknown_reason=IDENTITY_CONFLICT)

    names = _row_names(previous, code) | _row_names(current, code)
    if len(names) > 1:
        return _entry(code, UNKNOWN, unknown_reason=IDENTITY_MISMATCH)
    name = next(iter(names), None)

    if in_prev and in_cur:
        p, c = prev_ev.get(code), cur_ev.get(code)
        if p is None or c is None:
            return _entry(code, UNKNOWN, unknown_reason=EVIDENCE_UNAVAILABLE, company_name=name)
        if p.get("ambiguous") or c.get("ambiguous"):
            return _entry(code, UNKNOWN, unknown_reason=EVIDENCE_AMBIGUOUS, company_name=name)
        if p["fingerprint"] == c["fingerprint"]:
            return _entry(code, CONTINUED, company_name=name, previous_evidence=p, current_evidence=c)
        return _entry(
            code,
            EVIDENCE_CHANGED,
            company_name=name,
            previous_evidence=p,
            current_evidence=c,
            evidence_changes=_evidence_changes(p, c),
        )

    if in_cur:
        if code in prev_row_codes:
            return _entry(code, UNKNOWN, unknown_reason=NOT_VERIFIED_PREVIOUS, company_name=name)
        c = cur_ev.get(code)
        current_evidence = c if c is not None and not c.get("ambiguous") else None
        return _entry(code, ADDED, company_name=name, current_evidence=current_evidence)

    # verified previously only
    if code in cur_row_codes:
        return _entry(code, UNKNOWN, unknown_reason=NOT_VERIFIED_CURRENT, company_name=name)
    p = prev_ev.get(code)
    previous_evidence = p if p is not None and not p.get("ambiguous") else None
    return _entry(code, REMOVED, company_name=name, previous_evidence=previous_evidence)


def build_focus_delta(previous: Any, current: Any) -> dict[str, Any]:
    """Classify the change in verified focus securities between two Morning datasets."""

    prev_v = candidate_focus_verification(previous)
    cur_v = candidate_focus_verification(current)
    result: dict[str, Any] = {
        "schema": "morning_focus_delta_v1",
        "status": STATUS_OK,
        "unknown_reason": None,
        "previous": _snapshot_summary(prev_v),
        "current": _snapshot_summary(cur_v),
        "securities": [],
        "counts": None,
        "assessment": "NOT_ASSESSED",
        "disclaimer": DISCLAIMER,
    }

    prev_date: date | None = _iso_date(prev_v.get("as_of"))
    cur_date: date | None = _iso_date(cur_v.get("as_of"))
    if prev_date is None or cur_date is None:
        result.update(status=STATUS_UNKNOWN, unknown_reason=SNAPSHOT_DATE_UNKNOWN)
        return result
    if prev_date >= cur_date:
        result.update(status=STATUS_UNKNOWN, unknown_reason=SNAPSHOT_ORDER_INVALID)
        return result
    if not (prev_v.get("verified_focus_available") and cur_v.get("verified_focus_available")):
        result.update(status=STATUS_UNKNOWN, unknown_reason=SNAPSHOT_NOT_VERIFIED)
        return result
    if not (_snapshot_complete(previous) and _snapshot_complete(current)):
        result.update(status=STATUS_UNKNOWN, unknown_reason=SNAPSHOT_INCOMPLETE)
        return result

    prev_ev = _evidence_by_code(previous, prev_v)
    cur_ev = _evidence_by_code(current, cur_v)
    prev_names, cur_names = _names(prev_v), _names(cur_v)
    prev_row_codes, cur_row_codes = _codes_with_rows(previous), _codes_with_rows(current)
    conflicting = set(prev_v.get("conflicting_security_codes") or []) | set(
        cur_v.get("conflicting_security_codes") or []
    )
    codes = sorted(set(prev_names) | set(cur_names))
    securities = [
        _classify(
            code,
            previous=previous,
            current=current,
            prev_ev=prev_ev,
            cur_ev=cur_ev,
            prev_names=prev_names,
            cur_names=cur_names,
            prev_row_codes=prev_row_codes,
            cur_row_codes=cur_row_codes,
            conflicting=conflicting,
        )
        for code in codes
    ]
    counts = {key: 0 for key in (ADDED, REMOVED, CONTINUED, EVIDENCE_CHANGED, UNKNOWN)}
    for item in securities:
        counts[item["classification"]] += 1
    result.update(securities=securities, counts=counts)
    return result
