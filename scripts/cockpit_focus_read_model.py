#!/usr/bin/env python3
"""Pre-display read model joining the focus delta and persistence diagnostics (Issue #1114).

The Morning Cockpit (#826, design #1051) shows, per verified focus security,
how it changed since the previous day (#1043, ``morning_focus_delta_v1``) and
how long it has stayed and when its evidence date last moved (#1044,
``focus_persistence_diagnostics_v1``). This module combines the two merged
results into one display contract holding the security code, observation
date, evidence date, ADDED / REMOVED / CONTINUED classification and missing
items, without recomputing anything.

Contract:
- Inputs are the unmodified outputs of
  ``scripts.morning_focus_delta.build_focus_delta`` and
  ``scripts.focus_persistence_diagnostics.build_focus_persistence``. The
  Candidate Selector, the #949 verification and both upstream modules are not
  called or changed; values are copied, never recomputed.
- A structurally invalid input makes its section ``UNKNOWN``
  (``INPUT_INVALID``); counts that do not match the listed securities make it
  ``UNKNOWN`` (``INPUT_CONTRADICTION``). A duplicated security code hides both
  copies of that security (``UNKNOWN``, ``DUPLICATE_SECURITY``); because the
  displayed rows then no longer match the upstream counts, a duplicate in the
  delta also withholds ``delta.counts`` (``counts_withheld_reason`` =
  ``DUPLICATE_SECURITY``). An upstream ``UNKNOWN`` is passed through with its
  reason, never upgraded.
- Cross-input contradictions:
  * a different observation date (delta ``current.as_of`` vs persistence
    ``latest_session``) makes the whole model ``CONFLICT`` and hides every
    persistence number, the delta counts, and everything per security from
    which those counts could be recomputed or a date inferred
    (classification, upstream reason, observation and evidence dates); only
    the security code and company name remain, so the user can see *which*
    securities are affected but not a contested classification;
  * per security, a different evidence date, or presence on one side only
    (e.g. REMOVED in the delta but still verified in the persistence result),
    makes that security ``CONFLICT`` and hides its evidence date and numbers.
- A security whose delta classification is ``UNKNOWN`` (identity mismatch,
  not verified, evidence unavailable...) cannot be attributed safely: its
  persistence numbers and evidence date are quarantined (``None``).
- Missing data is listed in ``missing`` and never shown as zero or as
  "removed". An evidence date later than the observation date is a
  contradiction, not a value; likewise the previous-day evidence date may not
  be later than the delta's previous observation date.
- No ranking, quality judgement, threshold, label or trade signal:
  ``assessment`` is always ``NOT_ASSESSED``.
- Pure function: no fetch, no file IO, inputs are not mutated. Never raises on
  bad input content.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Mapping

SCHEMA = "cockpit_focus_read_model_v1"
DELTA_SCHEMA = "morning_focus_delta_v1"
PERSISTENCE_SCHEMA = "focus_persistence_diagnostics_v1"

OK = "OK"
PARTIAL = "PARTIAL"
UNKNOWN = "UNKNOWN"
CONFLICT = "CONFLICT"
NOT_ASSESSED = "NOT_ASSESSED"

ADDED = "ADDED"
REMOVED = "REMOVED"
CONTINUED = "CONTINUED"
EVIDENCE_CHANGED = "EVIDENCE_CHANGED"
CLASSIFICATIONS = (ADDED, REMOVED, CONTINUED, EVIDENCE_CHANGED, UNKNOWN)
CURRENT_SIDE = (ADDED, CONTINUED, EVIDENCE_CHANGED)

INPUT_INVALID = "INPUT_INVALID"
INPUT_CONTRADICTION = "INPUT_CONTRADICTION"
UPSTREAM_UNKNOWN = "UPSTREAM_UNKNOWN"
LATEST_SESSION_UNUSABLE = "LATEST_SESSION_UNUSABLE"
OBSERVATION_DATE_MISMATCH = "OBSERVATION_DATE_MISMATCH"
EVIDENCE_DATE_MISMATCH = "EVIDENCE_DATE_MISMATCH"
EVIDENCE_AFTER_OBSERVATION = "EVIDENCE_AFTER_OBSERVATION"
PRESENCE_MISMATCH = "PRESENCE_MISMATCH"
CLASSIFICATION_UNKNOWN = "CLASSIFICATION_UNKNOWN"
DUPLICATE_SECURITY = "DUPLICATE_SECURITY"

MISSING_DELTA = "DELTA_UNAVAILABLE"
MISSING_PERSISTENCE = "PERSISTENCE_UNAVAILABLE"
MISSING_PERSISTENCE_ENTRY = "PERSISTENCE_ENTRY_MISSING"
MISSING_EVIDENCE_DATE = "EVIDENCE_DATE_MISSING"

RUN_STATUSES = ("EXACT", "LOWER_BOUND_DATA_GAP", "UNKNOWN_NO_CALENDAR")

DISCLAIMER = "注目銘柄の前日差分と継続の表示用モデルであり、銘柄の評価・順位付け・売買推奨ではありません"

# ASCII digits only: ``\d`` would also match full-width / other Unicode digits
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class _Invalid(Exception):
    pass


def _date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _opt_date(value: Any) -> str | None:
    """``None`` or a valid ISO date string; anything else is invalid input."""

    if value is None:
        return None
    if _date(value) is None:
        raise _Invalid
    return value


def _code(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise _Invalid
    return value


def _count(value: Any, *, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _Invalid
    return value


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Invalid
    return value


def _evidence_date(evidence: Any) -> str | None:
    if evidence is None:
        return None
    if not isinstance(evidence, Mapping):
        raise _Invalid
    return _opt_date(evidence.get("last_researched_at"))


# --- delta section -----------------------------------------------------------


def _parse_delta(delta: Any) -> dict[str, Any]:
    section: dict[str, Any] = {
        "status": UNKNOWN,
        "reason": None,
        "upstream_reason": None,
        "observation_date": None,
        "previous_date": None,
        "counts": None,
        "entries": {},
        "duplicates": set(),
    }
    if not isinstance(delta, Mapping) or delta.get("schema") != DELTA_SCHEMA:
        section["reason"] = INPUT_INVALID
        return section
    try:
        current = delta.get("current")
        previous = delta.get("previous")
        if not isinstance(current, Mapping) or not isinstance(previous, Mapping):
            raise _Invalid
        status = delta.get("status")
        if status == UNKNOWN:
            section.update(reason=UPSTREAM_UNKNOWN, upstream_reason=_opt_str(delta.get("unknown_reason")))
            return section
        if status != OK:
            raise _Invalid
        observed = _date(current.get("as_of"))
        prev_day = _date(previous.get("as_of"))
        if observed is None or prev_day is None:
            raise _Invalid
        if prev_day >= observed:
            section["reason"] = INPUT_CONTRADICTION
            return section
        securities = delta.get("securities")
        raw_counts = delta.get("counts")
        if not isinstance(securities, list) or not isinstance(raw_counts, Mapping):
            raise _Invalid
        if set(raw_counts) != set(CLASSIFICATIONS):
            raise _Invalid
        counts = {key: _count(raw_counts.get(key)) for key in CLASSIFICATIONS}
        entries: dict[str, dict[str, Any]] = {}
        duplicates: set[str] = set()
        tally = {key: 0 for key in CLASSIFICATIONS}
        for raw in securities:
            if not isinstance(raw, Mapping):
                raise _Invalid
            code = _code(raw.get("security_code"))
            classification = raw.get("classification")
            if classification not in CLASSIFICATIONS:
                raise _Invalid
            tally[classification] += 1
            entry = {
                "classification": classification,
                "upstream_reason": _opt_str(raw.get("unknown_reason")),
                "company_name": _opt_str(raw.get("company_name")),
                "current_evidence_date": _evidence_date(raw.get("current_evidence")),
                "previous_evidence_date": _evidence_date(raw.get("previous_evidence")),
            }
            if classification == UNKNOWN and entry["upstream_reason"] is None:
                raise _Invalid
            if code in entries:
                duplicates.add(code)
            entries[code] = entry
    except _Invalid:
        section["reason"] = INPUT_INVALID
        section["entries"] = {}
        return section
    if tally != counts:
        section["reason"] = INPUT_CONTRADICTION
        return section
    section.update(
        status=OK,
        observation_date=observed.isoformat(),
        previous_date=prev_day.isoformat(),
        counts=dict(counts),
        entries=entries,
        duplicates=duplicates,
    )
    return section


# --- persistence section -----------------------------------------------------


def _parse_persistence(persistence: Any) -> dict[str, Any]:
    section: dict[str, Any] = {
        "status": UNKNOWN,
        "reason": None,
        "latest_session": None,
        "calendar_supplied": None,
        "data_gap_days": None,
        "entries": {},
        "duplicates": set(),
    }
    if not isinstance(persistence, Mapping) or persistence.get("schema") != PERSISTENCE_SCHEMA:
        section["reason"] = INPUT_INVALID
        return section
    try:
        usable = persistence.get("latest_session_usable")
        calendar = persistence.get("calendar_supplied")
        if not isinstance(usable, bool) or not isinstance(calendar, bool):
            raise _Invalid
        latest = _opt_date(persistence.get("latest_session"))
        gaps = persistence.get("data_gap_days")
        if not isinstance(gaps, list):
            raise _Invalid
        if any(_date(day) is None for day in gaps):
            raise _Invalid
        gap_days = sorted(gaps)
        if not usable or latest is None:
            section.update(reason=LATEST_SESSION_UNUSABLE, latest_session=latest,
                           calendar_supplied=calendar, data_gap_days=gap_days)
            return section
        focuses = persistence.get("focuses")
        days = persistence.get("days")
        if not isinstance(focuses, list) or not isinstance(days, list):
            raise _Invalid
        usable_days = _count(persistence.get("usable_days"))
        if usable_days > len(days):
            raise _Invalid
        entries: dict[str, dict[str, Any]] = {}
        duplicates: set[str] = set()
        for raw in focuses:
            if not isinstance(raw, Mapping):
                raise _Invalid
            code = _code(raw.get("security_code"))
            observed_days = _count(raw.get("observed_days"))
            run = _count(raw.get("consecutive_sessions"), optional=True)
            run_status = raw.get("consecutive_sessions_status")
            if run_status not in RUN_STATUSES:
                raise _Invalid
            if (run is None) != (run_status == "UNKNOWN_NO_CALENDAR"):
                raise _Invalid
            # a count larger than the observed history cannot be real (also bounds huge ints)
            if observed_days > usable_days or (run is not None and run > len(days)):
                raise _Invalid
            regressed = raw.get("evidence_date_regressed")
            if not isinstance(regressed, bool):
                raise _Invalid
            entry = {
                "observed_days": observed_days,
                "first_observed": _opt_date(raw.get("first_observed")),
                "consecutive_sessions": run,
                "consecutive_sessions_status": run_status,
                "evidence_date": _opt_date(raw.get("evidence_last_researched_at")),
                "evidence_unchanged_since_observation": _opt_date(
                    raw.get("evidence_unchanged_since_observation")),
                "evidence_last_changed_observed_on": _opt_date(raw.get("evidence_last_changed_observed_on")),
                "evidence_date_regressed": regressed,
            }
            if code in entries:
                duplicates.add(code)
            entries[code] = entry
    except _Invalid:
        section["reason"] = INPUT_INVALID
        section["entries"] = {}
        return section
    section.update(status=OK, latest_session=latest, calendar_supplied=calendar,
                   data_gap_days=gap_days, entries=entries, duplicates=duplicates)
    return section


# --- join --------------------------------------------------------------------


def _blank_item(code: str) -> dict[str, Any]:
    return {
        "security_code": code,
        "status": OK,
        "classification": None,
        "upstream_reason": None,
        "company_name": None,
        "observation_date": None,
        "evidence_date": None,
        "previous_evidence_date": None,
        "persistence": None,
        "reasons": [],
        "missing": [],
    }


def _join_item(code: str, delta: Mapping[str, Any], pers: Mapping[str, Any], *, date_conflict: bool) -> dict[str, Any]:
    item = _blank_item(code)
    reasons: list[str] = item["reasons"]
    missing: list[str] = item["missing"]
    d_ok = delta["status"] == OK
    p_ok = pers["status"] == OK
    d_entry = delta["entries"].get(code) if d_ok else None
    p_entry = pers["entries"].get(code) if p_ok else None

    if not d_ok:
        missing.append(MISSING_DELTA)
    if not p_ok:
        missing.append(MISSING_PERSISTENCE)
    if code in delta["duplicates"] or code in pers["duplicates"]:
        reasons.append(DUPLICATE_SECURITY)
        item["status"] = UNKNOWN
        return item

    if d_entry is not None:
        item.update(
            classification=d_entry["classification"],
            upstream_reason=d_entry["upstream_reason"],
            company_name=d_entry["company_name"],
            observation_date=delta["observation_date"],
        )
    elif p_entry is not None:
        item["observation_date"] = pers["latest_session"]

    if date_conflict:
        # Fail-closed and consistent with hiding delta.counts: the per-security
        # classification (and its upstream reason) would let the hidden counts be
        # recomputed, and the observation date itself is the contested value, so
        # all of them are withheld. Only code and company name stay visible.
        item.update(classification=None, upstream_reason=None, observation_date=None)
        reasons.append(OBSERVATION_DATE_MISMATCH)
        item["status"] = CONFLICT
        return item

    classification = item["classification"]
    if classification == UNKNOWN:
        # identity / verification not settled upstream: quarantine everything attributable
        reasons.append(CLASSIFICATION_UNKNOWN)
        item["status"] = UNKNOWN
        return item

    # presence must agree when both sections are usable
    if d_ok and p_ok:
        current_side = d_entry is not None and classification in CURRENT_SIDE
        if (d_entry is None) or (classification == REMOVED and p_entry is not None):
            reasons.append(PRESENCE_MISMATCH)
            item["status"] = CONFLICT
            return item
        if current_side and p_entry is None:
            missing.append(MISSING_PERSISTENCE_ENTRY)

    observed = _date(item["observation_date"]) if item["observation_date"] else None
    current_ev = d_entry["current_evidence_date"] if d_entry is not None else None
    previous_ev = d_entry["previous_evidence_date"] if d_entry is not None else None
    pers_ev = p_entry["evidence_date"] if p_entry is not None else None

    if current_ev is not None and pers_ev is not None and current_ev != pers_ev:
        reasons.append(EVIDENCE_DATE_MISMATCH)
        item["status"] = CONFLICT
        return item
    for value in (current_ev, previous_ev, pers_ev):
        if value is not None and observed is not None and _date(value) > observed:
            reasons.append(EVIDENCE_AFTER_OBSERVATION)
            item["status"] = UNKNOWN
            return item
    # the previous-day evidence was observed on the delta's previous date, so it
    # cannot be later than that date either
    prev_observed = _date(delta["previous_date"]) if d_ok and delta["previous_date"] else None
    if previous_ev is not None and prev_observed is not None and _date(previous_ev) > prev_observed:
        reasons.append(EVIDENCE_AFTER_OBSERVATION)
        item["status"] = UNKNOWN
        return item

    if classification == REMOVED:
        item["previous_evidence_date"] = previous_ev
        if previous_ev is None:
            missing.append(MISSING_EVIDENCE_DATE)
    else:
        evidence = current_ev if current_ev is not None else pers_ev
        item["evidence_date"] = evidence
        item["previous_evidence_date"] = previous_ev
        if evidence is None:
            missing.append(MISSING_EVIDENCE_DATE)

    if p_entry is not None and classification != REMOVED:
        item["persistence"] = {
            key: p_entry[key]
            for key in (
                "observed_days",
                "first_observed",
                "consecutive_sessions",
                "consecutive_sessions_status",
                "evidence_unchanged_since_observation",
                "evidence_last_changed_observed_on",
                "evidence_date_regressed",
            )
        }

    if missing:
        item["status"] = PARTIAL
    return item


def build_cockpit_focus_read_model(delta: Any, persistence: Any) -> dict[str, Any]:
    """Join #1043 and #1044 outputs into one pre-display contract. Never raises on bad content."""

    d = _parse_delta(delta)
    p = _parse_persistence(persistence)
    date_conflict = (
        d["status"] == OK
        and p["status"] == OK
        and d["observation_date"] != p["latest_session"]
    )

    codes = sorted(set(d["entries"]) | set(p["entries"]))
    items = [_join_item(code, d, p, date_conflict=date_conflict) for code in codes]

    if date_conflict:
        counts_withheld = OBSERVATION_DATE_MISMATCH
    elif d["status"] == OK and d["duplicates"]:
        # duplicated rows are hidden, so the upstream counts no longer match the list
        counts_withheld = DUPLICATE_SECURITY
    else:
        counts_withheld = None

    top_reasons: list[str] = []
    if date_conflict:
        top_reasons.append(OBSERVATION_DATE_MISMATCH)
    missing: list[str] = []
    if d["status"] != OK:
        missing.append(MISSING_DELTA)
    if p["status"] != OK:
        missing.append(MISSING_PERSISTENCE)

    if date_conflict or any(item["status"] == CONFLICT for item in items):
        status = CONFLICT
    elif d["status"] != OK and p["status"] != OK:
        status = UNKNOWN
    elif d["status"] != OK or p["status"] != OK or any(item["status"] != OK for item in items):
        status = PARTIAL
    else:
        status = OK

    return {
        "schema": SCHEMA,
        "status": status,
        "reasons": top_reasons,
        "missing": missing,
        # under an observation-date CONFLICT neither side's date is shown as "the" date;
        # both remain visible in the delta / persistence sections for diagnosis
        "observation_date": (None if date_conflict
                             else d["observation_date"] if d["status"] == OK else p["latest_session"]),
        "delta": {
            "status": d["status"],
            "reason": d["reason"],
            "upstream_reason": d["upstream_reason"],
            "observation_date": d["observation_date"],
            "previous_date": d["previous_date"],
            "counts": None if counts_withheld else d["counts"],
            "counts_withheld_reason": counts_withheld,
        },
        "persistence": {
            "status": p["status"],
            "reason": p["reason"],
            "latest_session": p["latest_session"],
            "calendar_supplied": p["calendar_supplied"],
            "data_gap_days": p["data_gap_days"],
        },
        "securities": items,
        "assessment": NOT_ASSESSED,
        "disclaimer": DISCLAIMER,
        "side_effects": "none (offline; no selector change, fetch, persistence or recommendation)",
    }
