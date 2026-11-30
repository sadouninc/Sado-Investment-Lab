#!/usr/bin/env python3
"""Read-only Morning Cockpit source-quality read model (Issue #1117).

Combines two merged, read-only outputs into one pre-display contract per
source, matched by the caller-supplied source identity (the source ``name``):

- ``alignment``: the output of ``scripts.cockpit_source_alignment.
  explain_source_alignment`` (#1070) — per-source base date vs. the dataset
  date (``SAME_DAY`` / ``BEHIND`` / ``NOT_COMPARABLE``).
- ``coverage_by_source``: a mapping ``{source name: output of
  scripts.market_session_coverage.compute_session_coverage}`` (#1066) — per
  expected session ``OBSERVED`` / ``MISSING`` / ``DUPLICATE`` / ``CONFLICT`` /
  ``NOT_YET_DUE`` and observations outside the expected set.

Contract:
- Neither upstream is recomputed. Their outputs are validated for shape and
  internal consistency only; anything malformed is ``UNKNOWN`` with a reason,
  never guessed and never raised.
- Alignment is not freshness. ``ALIGNED`` / ``SAME_DAY`` only says that dates
  agree. ``freshness`` is always ``NOT_ASSESSED``: this module defines no
  freshness threshold and never reports a source as fresh.
- Market closures, unobserved sessions and contradictions are kept apart:
  a closure (a date outside the supplied expected sessions) is never counted
  as missing; ``MISSING`` sessions are listed as unobserved; ``CONFLICT``
  sessions, duplicate source rows and a base date that coverage says was
  unobserved are contradictions.
- Source identity is matched exactly. ``coverage_by_source`` keys must be
  non-empty strings (no ``str()`` conversion, so ``1`` and ``"1"`` never
  collide); a non-string key makes the whole result ``UNKNOWN``.
- A source present on one side only is ``UNKNOWN`` for the missing side; it
  is never filled from the other side.
- Display-only context. No trade threshold, label, signal or judgement.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Mapping

SCHEMA = "cockpit_source_quality_read_model_v1"

RESULT_OK = "OK"
RESULT_PARTIAL = "PARTIAL"
RESULT_UNKNOWN = "UNKNOWN"

# Per-source quality (never "FRESH").
CONSISTENT = "CONSISTENT"
INCOMPLETE = "INCOMPLETE"
CONTRADICTION = "CONTRADICTION"
UNKNOWN = "UNKNOWN"

FRESHNESS_NOT_ASSESSED = "NOT_ASSESSED"

# Side states.
NOT_SUPPLIED = "NOT_SUPPLIED"
INVALID = "INVALID"

# Reasons.
ALIGNMENT_INVALID = "ALIGNMENT_INVALID"
ALIGNMENT_UNKNOWN = "ALIGNMENT_UNKNOWN"
COVERAGE_MAP_INVALID = "COVERAGE_MAP_INVALID"
COVERAGE_KEY_INVALID = "COVERAGE_KEY_INVALID"
ALIGNMENT_ROW_INVALID = "ALIGNMENT_ROW_INVALID"
ALIGNMENT_DUPLICATE_SOURCE = "ALIGNMENT_DUPLICATE_SOURCE"
ALIGNMENT_MISSING = "ALIGNMENT_MISSING"
ALIGNMENT_NOT_COMPARABLE = "ALIGNMENT_NOT_COMPARABLE"
COVERAGE_MISSING = "COVERAGE_MISSING"
COVERAGE_INVALID = "COVERAGE_INVALID"
COVERAGE_UNKNOWN = "COVERAGE_UNKNOWN"
COVERAGE_AS_OF_MISMATCH = "COVERAGE_AS_OF_MISMATCH"
SESSION_UNOBSERVED = "SESSION_UNOBSERVED"
SESSION_DUPLICATE = "SESSION_DUPLICATE"
SESSION_CONFLICT = "SESSION_CONFLICT"
OBSERVATION_ANOMALY = "OBSERVATION_ANOMALY"
MARKET_CLOSED_OBSERVATION = "MARKET_CLOSED_OBSERVATION"
BASE_DATE_UNOBSERVED = "BASE_DATE_UNOBSERVED"
BASE_DATE_NOT_EXPECTED_SESSION = "BASE_DATE_NOT_EXPECTED_SESSION"

DISCLAIMER = "基準日の整合と取得の完全性は表示用の説明であり、鮮度の保証や売買判断の基準ではありません"

# Upstream vocabularies (#1070 / #1066), duplicated as literals so this module
# reads their published outputs without importing or changing them.
_ALIGNMENT_RESULTS = {"OK", "PARTIAL", "UNKNOWN"}
_SOURCE_ALIGNMENTS = {"SAME_DAY", "BEHIND", "NOT_COMPARABLE"}
_COVERAGE_SCHEMA = "market_session_coverage_v1"
_COVERAGE_STATUSES = {"COMPLETE", "INCOMPLETE", "UNKNOWN"}
_SESSION_STATES = {"OBSERVED", "MISSING", "DUPLICATE", "CONFLICT", "NOT_YET_DUE"}
_EXTRA_KINDS = {"NON_SESSION_OBSERVATION", "FUTURE_OBSERVATION", "OUT_OF_RANGE", "INVALID_OBSERVATION"}
# Upstream extra kinds that are observation anomalies, mapped to the count key
# in the coverage view. ``NON_SESSION_OBSERVATION`` (data dated on a supplied
# closure) is deliberately not here: it is listed separately as
# ``market_closed_observation_dates``. Both kinds still make upstream
# ``COMPLETE`` impossible (see ``_coverage_view``).
_ANOMALY_EXTRAS = {
    "FUTURE_OBSERVATION": "future_observation_count",
    "OUT_OF_RANGE": "out_of_range_observation_count",
    "INVALID_OBSERVATION": "invalid_observation_count",
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _alignment_entry(row: Any, dataset_day: date) -> dict[str, Any] | None:
    """Validate one #1070 source entry; return a normalized copy or None."""

    if not isinstance(row, Mapping):
        return None
    name = row.get("name")
    state = row.get("alignment")
    if not isinstance(name, str) or not name or not isinstance(state, str) or state not in _SOURCE_ALIGNMENTS:
        return None
    base_raw = row.get("base_date")
    lag = row.get("lag_days")
    reasons = row.get("not_comparable_reasons")
    if state == "NOT_COMPARABLE":
        if base_raw is not None and _strict_date(base_raw) is None:
            return None
        if lag is not None:
            return None
        if reasons is not None and not (isinstance(reasons, (list, tuple)) and all(isinstance(r, str) for r in reasons)):
            return None
        return {
            "name": name,
            "state": state,
            "base_date": base_raw,
            "lag_days": None,
            "not_comparable_reasons": list(reasons or []),
        }
    base = _strict_date(base_raw)
    if base is None or not _is_count(lag) or base > dataset_day:
        return None
    # Consistency with the published dataset date (date arithmetic, no overflow).
    if (dataset_day - base).days != lag:
        return None
    if (state == "SAME_DAY") != (lag == 0):
        return None
    return {"name": name, "state": state, "base_date": base.isoformat(), "lag_days": lag, "not_comparable_reasons": []}


def _coverage_view(raw: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Validate one #1066 coverage output; return (view, problem)."""

    if not isinstance(raw, Mapping) or raw.get("schema") != _COVERAGE_SCHEMA:
        return None, COVERAGE_INVALID
    status = raw.get("status")
    if not isinstance(status, str) or status not in _COVERAGE_STATUSES:
        return None, COVERAGE_INVALID
    if status == "UNKNOWN":
        reason = raw.get("unknown_reason")
        return {"status": status, "unknown_reason": reason if isinstance(reason, str) else None}, COVERAGE_UNKNOWN
    as_of = _strict_date(raw.get("as_of"))
    sessions = raw.get("sessions")
    extras = raw.get("extra_observations")
    if as_of is None or not isinstance(sessions, (list, tuple)) or not isinstance(extras, (list, tuple)):
        return None, COVERAGE_INVALID

    by_state: dict[str, list[str]] = {state: [] for state in _SESSION_STATES}
    seen: set[str] = set()
    for item in sessions:
        if not isinstance(item, Mapping):
            return None, COVERAGE_INVALID
        day = _strict_date(item.get("session"))
        state = item.get("state")
        if day is None or not isinstance(state, str) or state not in _SESSION_STATES:
            return None, COVERAGE_INVALID
        key = day.isoformat()
        if key in seen:
            return None, COVERAGE_INVALID
        seen.add(key)
        if (state == "NOT_YET_DUE") != (day > as_of):
            return None, COVERAGE_INVALID
        by_state[state].append(key)
    if not seen:
        return None, COVERAGE_INVALID

    extra_by_kind: dict[str, list[str | None]] = {kind: [] for kind in _EXTRA_KINDS}
    for item in extras:
        if not isinstance(item, Mapping):
            return None, COVERAGE_INVALID
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in _EXTRA_KINDS:
            return None, COVERAGE_INVALID
        day_raw = item.get("date")
        if day_raw is not None and _strict_date(day_raw) is None:
            return None, COVERAGE_INVALID
        extra_by_kind[kind].append(day_raw)

    # Every extra kind, including NON_SESSION_OBSERVATION, means upstream cannot
    # be COMPLETE (#1066 marks closure-dated data INCOMPLETE). Only the subset in
    # _ANOMALY_EXTRAS is reported as OBSERVATION_ANOMALY further down.
    anomalies = (
        by_state["MISSING"]
        or by_state["DUPLICATE"]
        or by_state["CONFLICT"]
        or any(extra_by_kind[kind] for kind in _EXTRA_KINDS)
    )
    # The published status must agree with the published rows.
    if (status == "COMPLETE") == bool(anomalies):
        return None, COVERAGE_INVALID

    view = {
        "status": status,
        "as_of": as_of.isoformat(),
        "expected_sessions": sorted(seen),
        "unobserved_sessions": sorted(by_state["MISSING"]),
        "duplicate_sessions": sorted(by_state["DUPLICATE"]),
        "conflict_sessions": sorted(by_state["CONFLICT"]),
        "observed_sessions": sorted(by_state["OBSERVED"]),
        "not_yet_due_sessions": sorted(by_state["NOT_YET_DUE"]),
        # A date outside the supplied expected sessions is a market closure:
        # observations there are listed, never counted as missing.
        "market_closed_observation_dates": sorted(d for d in extra_by_kind["NON_SESSION_OBSERVATION"] if d),
        **{count_key: len(extra_by_kind[kind]) for kind, count_key in _ANOMALY_EXTRAS.items()},
    }
    return view, None


def _unknown_result(dataset_as_of: str | None, problems: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "display_only": True,
        "disclaimer": DISCLAIMER,
        "result_status": RESULT_UNKNOWN,
        "dataset_as_of": dataset_as_of,
        "alignment": None,
        "freshness": FRESHNESS_NOT_ASSESSED,
        "problems": problems,
        "sources": [],
        "counts": None,
    }


def build_source_quality_read_model(*, alignment: Any, coverage_by_source: Any) -> dict[str, Any]:
    """Combine #1070 alignment and #1066 session coverage per supplied source identity."""

    problems: list[dict[str, Any]] = []
    if not isinstance(alignment, Mapping):
        return _unknown_result(None, [{"problem": ALIGNMENT_INVALID, "detail": "alignment must be an object"}])
    dataset_day = _strict_date(alignment.get("dataset_as_of"))
    result_status = alignment.get("result_status")
    rows = alignment.get("sources")
    dataset_as_of = dataset_day.isoformat() if dataset_day else None
    if not isinstance(result_status, str) or result_status not in _ALIGNMENT_RESULTS:
        return _unknown_result(dataset_as_of, [{"problem": ALIGNMENT_INVALID, "detail": "unsupported result_status"}])
    if result_status == "UNKNOWN":
        return _unknown_result(dataset_as_of, [{"problem": ALIGNMENT_UNKNOWN, "detail": "upstream alignment is UNKNOWN"}])
    if dataset_day is None or not isinstance(rows, (list, tuple)):
        return _unknown_result(dataset_as_of, [{"problem": ALIGNMENT_INVALID, "detail": "dataset_as_of/sources invalid"}])

    if not isinstance(coverage_by_source, Mapping):
        return _unknown_result(dataset_as_of, [{"problem": COVERAGE_MAP_INVALID, "detail": "coverage_by_source must be a mapping"}])
    bad_keys = [key for key in coverage_by_source if not isinstance(key, str) or not key]
    if bad_keys:
        return _unknown_result(
            dataset_as_of,
            [
                {"problem": COVERAGE_KEY_INVALID, "detail": repr(key)}
                for key in sorted(bad_keys, key=repr)
            ],
        )

    # Alignment rows by identity; duplicates hide every copy.
    aligned: dict[str, list[dict[str, Any] | None]] = {}
    for index, row in enumerate(rows):
        entry = _alignment_entry(row, dataset_day)
        name = row.get("name") if isinstance(row, Mapping) else None
        if not isinstance(name, str) or not name:
            problems.append({"index": index, "problem": ALIGNMENT_ROW_INVALID, "detail": "name is required"})
            continue
        if entry is None:
            problems.append({"index": index, "problem": ALIGNMENT_ROW_INVALID, "name": name})
        aligned.setdefault(name, []).append(entry)

    names = sorted(set(aligned) | set(coverage_by_source))
    sources: list[dict[str, Any]] = []
    for name in names:
        reasons: list[str] = []
        contradiction = False
        incomplete = False
        unknown = False

        # --- alignment side ---------------------------------------------
        group = aligned.get(name)
        align_entry: dict[str, Any] | None = None
        if group is None:
            align_side: dict[str, Any] = {"state": NOT_SUPPLIED, "base_date": None, "lag_days": None}
            reasons.append(ALIGNMENT_MISSING)
            unknown = True
        elif len(group) > 1:
            align_side = {"state": INVALID, "base_date": None, "lag_days": None}
            reasons.append(ALIGNMENT_DUPLICATE_SOURCE)
            contradiction = True
        elif group[0] is None:
            align_side = {"state": INVALID, "base_date": None, "lag_days": None}
            reasons.append(ALIGNMENT_ROW_INVALID)
            unknown = True
        else:
            align_entry = group[0]
            align_side = {
                "state": align_entry["state"],
                "base_date": align_entry["base_date"],
                "lag_days": align_entry["lag_days"],
            }
            if align_entry["state"] == "NOT_COMPARABLE":
                align_side["not_comparable_reasons"] = align_entry["not_comparable_reasons"]
                reasons.append(ALIGNMENT_NOT_COMPARABLE)
                unknown = True
                if "SOURCE_CONFLICT" in align_entry["not_comparable_reasons"]:
                    contradiction = True

        # --- coverage side ----------------------------------------------
        cov_view: dict[str, Any] | None = None
        if name not in coverage_by_source:
            cov_side: dict[str, Any] = {"state": NOT_SUPPLIED}
            reasons.append(COVERAGE_MISSING)
            unknown = True
        else:
            view, problem = _coverage_view(coverage_by_source[name])
            if problem == COVERAGE_UNKNOWN:
                cov_side = {"state": UNKNOWN, "unknown_reason": view["unknown_reason"] if view else None}
                reasons.append(COVERAGE_UNKNOWN)
                unknown = True
            elif problem is not None or view is None:
                cov_side = {"state": INVALID}
                reasons.append(COVERAGE_INVALID)
                unknown = True
            elif view["as_of"] != dataset_as_of:
                # Different snapshot dates cannot be combined.
                cov_side = {"state": UNKNOWN, "as_of": view["as_of"]}
                reasons.append(COVERAGE_AS_OF_MISMATCH)
                unknown = True
            else:
                cov_view = view
                cov_side = {"state": view["status"], **{k: v for k, v in view.items() if k != "status"}}
                if view["unobserved_sessions"]:
                    reasons.append(SESSION_UNOBSERVED)
                    incomplete = True
                if view["duplicate_sessions"]:
                    reasons.append(SESSION_DUPLICATE)
                    incomplete = True
                if view["conflict_sessions"]:
                    reasons.append(SESSION_CONFLICT)
                    contradiction = True
                if any(view[count_key] for count_key in _ANOMALY_EXTRAS.values()):
                    reasons.append(OBSERVATION_ANOMALY)
                    incomplete = True
                if view["market_closed_observation_dates"]:
                    # Data dated on a supplied closure: listed, not missing,
                    # and never upgraded past upstream INCOMPLETE.
                    reasons.append(MARKET_CLOSED_OBSERVATION)
                    incomplete = True
                if view["status"] != "COMPLETE":
                    incomplete = True

        # --- cross-check (only when both sides are usable) ---------------
        if align_entry is not None and align_entry["state"] != "NOT_COMPARABLE" and cov_view is not None:
            base = align_entry["base_date"]
            if base in cov_view["unobserved_sessions"]:
                reasons.append(BASE_DATE_UNOBSERVED)
                contradiction = True
            elif base not in cov_view["expected_sessions"]:
                # Informational: a base date on a supplied closure / outside range.
                reasons.append(BASE_DATE_NOT_EXPECTED_SESSION)
                incomplete = True

        if contradiction:
            quality = CONTRADICTION
        elif unknown:
            quality = UNKNOWN
        elif incomplete:
            quality = INCOMPLETE
        else:
            quality = CONSISTENT
        sources.append(
            {
                "source": name,
                "quality": quality,
                "freshness": FRESHNESS_NOT_ASSESSED,
                "alignment": align_side,
                "coverage": cov_side,
                "reasons": reasons,
            }
        )

    if not sources:
        problems.append({"problem": ALIGNMENT_MISSING, "detail": "no sources on either side"})
        return _unknown_result(dataset_as_of, problems)

    counts = {state: 0 for state in (CONSISTENT, INCOMPLETE, CONTRADICTION, UNKNOWN)}
    for entry in sources:
        counts[entry["quality"]] += 1
    all_consistent = counts[CONSISTENT] == len(sources) and not problems
    upstream_alignment = alignment.get("alignment")
    return {
        "schema": SCHEMA,
        "display_only": True,
        "disclaimer": DISCLAIMER,
        "result_status": RESULT_OK if all_consistent else RESULT_PARTIAL,
        "dataset_as_of": dataset_as_of,
        "alignment": upstream_alignment if isinstance(upstream_alignment, str) else None,
        "freshness": FRESHNESS_NOT_ASSESSED,
        "problems": problems,
        "sources": sources,
        "counts": counts,
    }


__all__ = ["build_source_quality_read_model"]
