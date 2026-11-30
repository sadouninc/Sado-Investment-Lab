"""Read-only model of why each swing comparison benchmark was chosen and when it applies (#1094).

担当: ♦️ソラ

Companion to ``scripts.swing_relative_returns`` (#1040), whose comparison roles
are ``market`` and ``sector``. Given benchmark-selection evidence that a person
or Research already recorded, this module shows, for one security and an
explicit observation window, which benchmark applies to each role, why it was
chosen (rationale), where that is documented (source reference) and over which
period the choice is effective.

It does not choose benchmarks, re-rank them, recompute returns or judge
whether the benchmark series matches the security's market/adjustment basis:
identity alignment is delegated to ``scripts.market_identity_alignment``
(#1086). No fetch, persistence, threshold or recommendation.

Per role the result is ``OK`` only when exactly one well-formed evidence record
covers the whole window. It is ``UNKNOWN`` (with reasons, and no benchmark
shown as applicable) when:

* no record covers the window, or the covering period starts after the window
  start / ends before the window end (partial coverage);
* records for the role overlap inside the window, or the benchmark changes
  within it;
* a record lacks a rationale or source reference, has an invalid benchmark
  code or effective period (``effective_to`` before ``effective_from``), or is
  otherwise malformed;
* two records with the same identity carry different content.

Identical duplicates count once. Records for other securities or roles are
ignored.
"""
from __future__ import annotations

from datetime import date, datetime
import json
from typing import Any, Iterable

SCHEMA = "swing_benchmark_evidence_v1"
STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
DEFAULT_ROLES: tuple[str, ...] = ("market", "sector")  # comparison roles of swing_relative_returns (#1040)
DISCLAIMER = ("Shows recorded benchmark-selection evidence only; it does not choose benchmarks, check series "
              "identity (see market_identity_alignment) or recompute returns, and is not a recommendation.")


def _date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError, RecursionError):
        return repr(value)


def _parse(record: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(record, dict):
        return None, "evidence record is not an object"
    benchmark = _text(record.get("benchmark_code"))
    rationale = _text(record.get("rationale"))
    source = _text(record.get("source_ref"))
    start = _date(record.get("effective_from"))
    end_raw = record.get("effective_to")
    end = None if end_raw is None else _date(end_raw)
    if benchmark is None:
        return None, "benchmark_code missing or empty"
    if rationale is None:
        return None, "selection rationale missing or empty"
    if source is None:
        return None, "source_ref missing or empty"
    if start is None:
        return None, "effective_from missing or not a YYYY-MM-DD date"
    if end_raw is not None and end is None:
        return None, "effective_to is not a YYYY-MM-DD date"
    if end is not None and end < start:
        return None, "effective_to is before effective_from"
    return {"benchmark_code": benchmark, "rationale": rationale, "source_ref": source,
            "effective_from": start, "effective_to": end,
            "selected_by": _text(record.get("selected_by"))}, None


def build_swing_benchmark_evidence(
    evidence: Any,
    *,
    security_code: str,
    window_start: Any,
    window_end: Any,
    roles: Iterable[str] = DEFAULT_ROLES,
) -> dict[str, Any]:
    """Deterministic benchmark evidence view. Raises ValueError only for invalid arguments."""
    if not isinstance(security_code, str) or not security_code.strip():
        raise ValueError("security_code must be a non-empty string")
    start, end = _date(window_start), _date(window_end)
    if start is None or end is None or start > end:
        raise ValueError("window_start and window_end must be YYYY-MM-DD dates with start <= end")
    if isinstance(roles, (str, bytes)):
        raise ValueError("roles must be an iterable of role names")
    try:
        role_list = list(roles)
    except TypeError as exc:
        raise ValueError("roles must be an iterable of role names") from exc
    if not role_list or not all(_text(r) for r in role_list) or len(set(role_list)) != len(role_list):
        raise ValueError("roles must be unique non-empty strings")

    base = {"schema": SCHEMA, "security_code": security_code,
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "identity_alignment": "DELEGATED (scripts.market_identity_alignment, #1086); not checked here",
            "disclaimer": DISCLAIMER,
            "side_effects": "none (offline; no benchmark choice, return recomputation, fetch or persistence)"}

    if not isinstance(evidence, list):
        return {**base, "status": STATUS_UNKNOWN,
                "roles": {r: {"status": STATUS_UNKNOWN, "reasons": ["evidence is not a list"],
                              "applicable": None, "records_considered": 0} for r in role_list}}

    by_role: dict[str, list[tuple[int, Any]]] = {r: [] for r in role_list}
    for index, record in enumerate(evidence):
        if not isinstance(record, dict) or record.get("security_code") != security_code:
            continue
        role = record.get("role")
        if isinstance(role, str) and role in by_role:
            by_role[role].append((index, record))

    out_roles: dict[str, Any] = {}
    for role in role_list:
        reasons: list[str] = []
        identities: dict[str, set[str]] = {}
        parsed: list[dict[str, Any]] = []
        for index, raw in by_role[role]:
            record, problem = _parse(raw)
            if problem is not None:
                reasons.append(f"record[{index}]: {problem}")
                continue
            # Compare normalised content (fields this model uses), not raw dicts, so an
            # unrelated extra field is not mistaken for conflicting evidence.
            key = _canonical({"benchmark_code": record["benchmark_code"],
                              "effective_from": record["effective_from"].isoformat()})
            identities.setdefault(key, set()).add(_canonical(record))
            if record not in parsed:  # identical duplicates count once
                parsed.append(record)
        for key, contents in identities.items():
            if len(contents) > 1:
                reasons.append("records with the same benchmark and effective_from carry different content")

        in_window = [r for r in parsed
                     if r["effective_from"] <= end and (r["effective_to"] is None or r["effective_to"] >= start)]
        covering = [r for r in in_window
                    if r["effective_from"] <= start and (r["effective_to"] is None or r["effective_to"] >= end)]
        if len(in_window) > 1:
            codes = sorted({r["benchmark_code"] for r in in_window})
            reasons.append("more than one selection is effective within the window"
                           + (f" (benchmark changes: {', '.join(codes)})" if len(codes) > 1 else " (overlapping periods)"))
        elif not in_window:
            reasons.append("no selection evidence is effective within the window")
        elif not covering:
            only = in_window[0]
            reasons.append(
                f"selection is effective only from {only['effective_from'].isoformat()} to "
                f"{only['effective_to'].isoformat() if only['effective_to'] else 'open'}; it does not cover the whole window")

        applicable = None
        if not reasons and len(covering) == 1:
            r = covering[0]
            applicable = {"benchmark_code": r["benchmark_code"], "rationale": r["rationale"],
                          "source_ref": r["source_ref"], "selected_by": r["selected_by"],
                          "effective_from": r["effective_from"].isoformat(),
                          "effective_to": r["effective_to"].isoformat() if r["effective_to"] else None}
        out_roles[role] = {"status": STATUS_OK if applicable else STATUS_UNKNOWN,
                           "reasons": reasons, "applicable": applicable,
                           "records_considered": len(by_role[role])}

    overall = STATUS_OK if all(v["status"] == STATUS_OK for v in out_roles.values()) else STATUS_UNKNOWN
    return {**base, "status": overall, "roles": out_roles}
