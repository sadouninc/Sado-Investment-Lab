#!/usr/bin/env python3
"""Read-only per-session observation coverage for market data (Issue #1066).

Given an explicit set of expected trading sessions (authoritative, including
special closures) and dated observations, show which sessions are observed,
missing, duplicated or conflicting, and which observations fall outside the
expected set.

Contract:
- ``expected_sessions`` is required and authoritative. Sessions are never
  inferred from weekdays or holiday rules here; a caller may build them from an
  existing calendar. The calendar is not edited.
- Holidays (dates outside the expected set) are never counted as missing. An
  observation on such a date is reported separately.
- Sessions after ``as_of`` are ``NOT_YET_DUE`` and observations after
  ``as_of`` are ``FUTURE_OBSERVATION``; neither counts as missing or observed.
  A future-dated observation is still an integrity anomaly (the data claims a
  date later than the snapshot), so it makes the status ``INCOMPLETE``.
- Several identical observations for one session are ``DUPLICATE``; several
  observations with different content are ``CONFLICT``.
- Display-only counts. No quality threshold or verdict.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any, Iterable

STATUS_COMPLETE = "COMPLETE"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_UNKNOWN = "UNKNOWN"

OBSERVED = "OBSERVED"
MISSING = "MISSING"
DUPLICATE = "DUPLICATE"
CONFLICT = "CONFLICT"
NOT_YET_DUE = "NOT_YET_DUE"

NON_SESSION_OBSERVATION = "NON_SESSION_OBSERVATION"
FUTURE_OBSERVATION = "FUTURE_OBSERVATION"
OUT_OF_RANGE = "OUT_OF_RANGE"
INVALID_OBSERVATION = "INVALID_OBSERVATION"

AS_OF_INVALID = "AS_OF_INVALID"
EXPECTED_SESSIONS_INVALID = "EXPECTED_SESSIONS_INVALID"
OBSERVATIONS_INVALID = "OBSERVATIONS_INVALID"

SESSION_STATES = (OBSERVED, MISSING, DUPLICATE, CONFLICT, NOT_YET_DUE)
EXTRA_KINDS = (NON_SESSION_OBSERVATION, FUTURE_OBSERVATION, OUT_OF_RANGE, INVALID_OBSERVATION)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


MAX_NESTING_DEPTH = 64


def _within_depth(value: Any, limit: int = MAX_NESTING_DEPTH) -> bool:
    """Iteratively check container nesting so rejection never depends on the
    interpreter's recursion limit (circular structures exceed any limit)."""
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (dict, list, tuple)):
            if depth >= limit:
                return False
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, depth + 1) for child in children)
    return True


def _fingerprint(observation: dict[str, Any]) -> str | None:
    """Strict JSON identity of an observation, or None when it is not valid JSON content.

    NaN/Infinity, non-JSON values, mixed-type keys, circular or excessively deep
    structures and unencodable strings are rejected instead of being stringified.
    """
    if not _within_depth(observation):
        return None
    try:
        encoded = json.dumps(observation, sort_keys=True, ensure_ascii=False, allow_nan=False)
        encoded.encode("utf-8")
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        return None
    return encoded


def _expected(raw: Any) -> list[date] | None:
    if isinstance(raw, (str, bytes)) or raw is None:
        return None
    try:
        values = list(raw)
    except TypeError:
        return None
    sessions = [_strict_date(value) for value in values]
    if not sessions or any(day is None for day in sessions):
        return None
    if len(set(sessions)) != len(sessions):
        return None
    return sorted(sessions)  # type: ignore[arg-type]


def _observation_list(raw: Any) -> list[Any] | None:
    if raw is None:
        return []
    if isinstance(raw, (str, bytes, dict)):
        return None
    try:
        return list(raw)
    except TypeError:
        return None


def compute_session_coverage(
    *, as_of: Any, expected_sessions: Any, observations: Iterable[Any]
) -> dict[str, Any]:
    """Classify each expected session and every observation outside the expected set."""

    obs_list = _observation_list(observations)
    result: dict[str, Any] = {
        "schema": "market_session_coverage_v1",
        "as_of": None,
        "status": STATUS_UNKNOWN,
        "unknown_reason": None,
        "range": None,
        "sessions": [],
        "extra_observations": [],
        "counts": None,
        "display_only": True,
    }
    as_of_date = _strict_date(as_of)
    expected = _expected(expected_sessions)
    if as_of_date is None:
        result["unknown_reason"] = AS_OF_INVALID
        return result
    result["as_of"] = as_of_date.isoformat()
    if expected is None:
        result["unknown_reason"] = EXPECTED_SESSIONS_INVALID
        return result
    if obs_list is None:
        # Not a list of observations at all: fail closed rather than report every session MISSING.
        result["unknown_reason"] = OBSERVATIONS_INVALID
        return result

    first, last = expected[0], expected[-1]
    result["range"] = {"start": first.isoformat(), "end": last.isoformat()}
    expected_set = set(expected)

    by_session: dict[date, list[str]] = {day: [] for day in expected}
    extras: list[dict[str, Any]] = []
    for index, raw in enumerate(obs_list):
        day = _strict_date(raw.get("date")) if isinstance(raw, dict) else None
        if day is None:
            extras.append({"index": index, "date": None, "kind": INVALID_OBSERVATION})
            continue
        if day > as_of_date:
            kind = FUTURE_OBSERVATION
        elif day < first or day > last:
            kind = OUT_OF_RANGE
        elif day not in expected_set:
            kind = NON_SESSION_OBSERVATION
        else:
            fingerprint = _fingerprint(raw)
            if fingerprint is None:
                extras.append({"index": index, "date": day.isoformat(), "kind": INVALID_OBSERVATION})
                continue
            by_session[day].append(fingerprint)
            continue
        extras.append({"index": index, "date": day.isoformat(), "kind": kind})

    sessions: list[dict[str, Any]] = []
    for day in expected:
        prints = by_session[day]
        if day > as_of_date:
            state = NOT_YET_DUE
        elif not prints:
            state = MISSING
        elif len(prints) == 1:
            state = OBSERVED
        elif len(set(prints)) == 1:
            state = DUPLICATE
        else:
            state = CONFLICT
        sessions.append({"session": day.isoformat(), "state": state, "observation_count": len(prints)})

    counts: dict[str, int] = {key: 0 for key in SESSION_STATES + EXTRA_KINDS}
    for item in sessions:
        counts[item["state"]] += 1
    for item in extras:
        counts[item["kind"]] += 1
    counts["due_sessions"] = sum(1 for day in expected if day <= as_of_date)

    anomalies = sum(counts[key] for key in (MISSING, DUPLICATE, CONFLICT) + EXTRA_KINDS)
    result.update(
        status=STATUS_COMPLETE if anomalies == 0 else STATUS_INCOMPLETE,
        sessions=sessions,
        extra_observations=extras,
        counts=counts,
    )
    return result
