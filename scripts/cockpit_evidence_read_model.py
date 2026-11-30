#!/usr/bin/env python3
"""Morning Cockpit: one pre-display read model for thesis evidence and its age (Issue #1116).

担当: 🪐ソラ（SORA_SCHEDULED）

Read-only, pure. It joins the public outputs of two merged contracts and
recomputes neither of them:

* ``scripts.thesis_evidence_delta.build_thesis_evidence_delta`` (#1048):
  per-hypothesis supporting / contradicting evidence classified by people or
  Research, evaluated at the ledger point in time ``as_of``.
* ``scripts.research_evidence_age.compute_evidence_age`` (#1069): per-source
  days since publication and since the last check, with the check state the
  source record carried at that check.

Join key: ``source_id`` (the canonical provenance identity). Publisher, title
or URL are never used to match.

Point in time
-------------
The classification (#1048) and the evidence age (#1069) are only combined when
both were computed for the same ``as_of`` instant (compared as instants, so
``+09:00`` and ``Z`` spellings of one instant match). If the classification has
no ``as_of`` it reflects the *current* ledger, not a past point in time, and is
never shown next to ages computed for a past ``as_of``: all age values are then
withheld (``AS_OF_MISSING`` / ``AS_OF_MISMATCH``). ``check_state`` is the state
recorded at the latest check at or before ``as_of``; it is labelled as such and
is not the current ledger status.

Fail-closed rules
-----------------
* Classification states (``SUPPORTING_ONLY`` / ``BOTH_PRESENT`` / ``CONFLICT``
  ...) are copied verbatim. Nothing is reclassified, scored or recommended.
* A source missing from the age result, an age entry that is ``UNKNOWN``, a
  duplicated ``source_id`` (both copies are hidden, never first-wins), malformed
  numbers (bool, negative, non-int) or numbers inconsistent with the dates they
  claim to describe hide that source's age values (``None``) with a reason.
* A source that #1048 counted as evidence (only ``CURRENT`` sources count there)
  but whose recorded check state is not ``CURRENT`` is a contradiction
  (``CHECK_STATE_CONFLICT``); both facts are kept, nothing is resolved.
* Datetimes that cannot be placed on the UTC/JST timeline (year 1 / 9999 edges)
  are treated as unreadable, never raised. Ordering uses ``repr`` so mixed key
  types never raise. Inputs are never mutated; only lists/tuples are accepted as
  arrays, so a generator is rejected instead of being half-consumed.

No fetch, no file IO, no threshold, no FRESH/STALE label, no investment
judgement (thesis verdict, BUY/SELL/HOLD).
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

SCHEMA = "cockpit_evidence_read_model_v1"
DELTA_SCHEMA = "thesis_evidence_delta_v1"
JST = timezone(timedelta(hours=9))

STATUS_OK = "OK"
STATUS_PARTIAL = "PARTIAL"
STATUS_UNKNOWN = "UNKNOWN"

# whole-model reasons
DELTA_INVALID = "DELTA_INVALID"
DELTA_UNKNOWN = "DELTA_UNKNOWN"
AGE_INVALID = "AGE_INVALID"
AGE_RESULT_UNKNOWN = "AGE_RESULT_UNKNOWN"
AGE_ROW_INVALID = "AGE_ROW_INVALID"
AGE_RESULT_PARTIAL = "AGE_RESULT_PARTIAL"
AS_OF_MISSING = "AS_OF_MISSING"
AS_OF_MISMATCH = "AS_OF_MISMATCH"
# hypothesis / evidence reasons
HYPOTHESIS_INVALID = "HYPOTHESIS_INVALID"
HYPOTHESIS_DUPLICATE = "HYPOTHESIS_DUPLICATE"
EVIDENCE_INVALID = "EVIDENCE_INVALID"
# per-source reasons
AGE_MISSING = "AGE_MISSING"
AGE_UNKNOWN = "AGE_UNKNOWN"
AGE_DUPLICATE = "AGE_DUPLICATE"
AGE_VALUE_INVALID = "AGE_VALUE_INVALID"
AGE_INCONSISTENT = "AGE_INCONSISTENT"
AGE_WITHHELD_POINT_IN_TIME = "AGE_WITHHELD_POINT_IN_TIME"
CHECK_STATE_CONFLICT = "CHECK_STATE_CONFLICT"

STANCES = ("supporting", "contradicting")
DELTA_STATES = {"SUPPORTING_ONLY", "CONTRADICTING_ONLY", "BOTH_PRESENT", "UNDETERMINED", "CONFLICT", "UNKNOWN"}

DISCLAIMER = ("表示用の整理です。根拠の分類（支持・反証）は人またはResearchが付けたもので、ここでは再分類しません。"
              "経過日数は有効期限や売買判断の基準ではなく、投資判断を示しません。")
SIDE_EFFECTS = "none (offline; no fetch, file IO, recalculation, threshold or recommendation)"
CHECK_STATE_BASIS = "state recorded at the latest check at or before as_of (not the current ledger status)"


def _instant(value: Any) -> datetime | None:
    """Offset-aware ISO datetime placed on the UTC/JST timeline, else None (never raises)."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        parsed.astimezone(timezone.utc)
        parsed.astimezone(JST)
    except (OverflowError, ValueError):
        return None
    return parsed


def _jst_days(earlier: datetime, later: datetime) -> int | None:
    try:
        return (later.astimezone(JST).date() - earlier.astimezone(JST).date()).days
    except (OverflowError, ValueError):
        return None


def _count(value: Any) -> int | None:
    """Non-negative int that is not a bool, else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _array(value: Any) -> list | None:
    return list(value) if isinstance(value, (list, tuple)) else None


def _rkey(value: Any) -> str:
    return repr(value)


# --------------------------------------------------------------------------- age


def _index_age(age: Any) -> tuple[dict[str, Any], dict[str, list[str]], list[str], datetime | None]:
    """Return (entries by source_id, per-source reasons for broken entries, model reasons, as_of)."""
    reasons: list[str] = []
    if not isinstance(age, Mapping):
        return {}, {}, [AGE_INVALID], None
    as_of = _instant(age.get("as_of"))
    status = age.get("status")
    sources = _array(age.get("sources"))
    if sources is None or status not in (STATUS_OK, STATUS_PARTIAL, STATUS_UNKNOWN):
        return {}, {}, [AGE_INVALID], as_of
    if status == STATUS_UNKNOWN or as_of is None:
        return {}, {}, [AGE_RESULT_UNKNOWN], as_of
    if status == STATUS_PARTIAL:
        reasons.append(AGE_RESULT_PARTIAL)

    seen: dict[str, list[Any]] = {}
    for entry in sources:
        sid = _text(entry.get("source_id")) if isinstance(entry, Mapping) else None
        if sid is None:
            if AGE_ROW_INVALID not in reasons:
                reasons.append(AGE_ROW_INVALID)
            continue
        seen.setdefault(sid, []).append(entry)
    good: dict[str, Any] = {}
    broken: dict[str, list[str]] = {}
    for sid, entries in seen.items():
        if len(entries) > 1:
            broken[sid] = [AGE_DUPLICATE]  # hide both copies; never keep the first
        else:
            good[sid] = entries[0]
    return good, broken, reasons, as_of


_EMPTY_AGE = {"published_age_days": None, "last_checked_at": None, "checked_age_days": None,
              "check_state": None, "check_count": None}


def _age_view(entry: Mapping[str, Any], as_of: datetime) -> tuple[dict[str, Any], list[str]]:
    """Validated age values of one source, or all-None with reasons."""
    empty = dict(_EMPTY_AGE)
    if entry.get("status") != STATUS_OK:
        return empty, [AGE_UNKNOWN]
    published = _instant(entry.get("published_at"))
    checked = _instant(entry.get("last_checked_at"))
    p_days, c_days = _count(entry.get("published_age_days")), _count(entry.get("checked_age_days"))
    count = _count(entry.get("check_count"))
    state = _text(entry.get("check_state"))
    if published is None or checked is None or p_days is None or c_days is None or not count or state is None:
        return empty, [AGE_VALUE_INVALID]
    # The numbers must describe the dates they come with (JST calendar days).
    if (checked < published or checked > as_of or _jst_days(published, as_of) != p_days
            or _jst_days(checked, as_of) != c_days):
        return empty, [AGE_INCONSISTENT]
    return {"published_age_days": p_days, "last_checked_at": entry.get("last_checked_at"),
            "checked_age_days": c_days, "check_state": state, "check_count": count}, []


# ------------------------------------------------------------------------- delta


def _evidence(item: Any, stance: str, ages: dict[str, Any], broken: dict[str, list[str]],
              as_of: datetime | None, withhold: bool) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        return {"stance": stance, "status": STATUS_UNKNOWN, "reasons": [EVIDENCE_INVALID], "sources": []}
    sids = _array(item.get("source_ids"))
    if not sids or not all(_text(s) for s in sids) or len(set(sids)) != len(sids):
        return {"stance": stance, "status": STATUS_UNKNOWN, "reasons": [EVIDENCE_INVALID],
                "publisher": item.get("publisher"), "canonical_ref": item.get("canonical_ref"), "sources": []}
    rows = []
    for sid in sorted(sids):
        reasons: list[str]
        if withhold or as_of is None:
            view, reasons = dict(_EMPTY_AGE), [AGE_WITHHELD_POINT_IN_TIME]
        elif sid in broken:
            view, reasons = dict(_EMPTY_AGE), list(broken[sid])
        elif sid not in ages:
            view, reasons = dict(_EMPTY_AGE), [AGE_MISSING]
        else:
            view, reasons = _age_view(ages[sid], as_of)
            if not reasons and view["check_state"] != "CURRENT":
                # #1048 only counts CURRENT sources; a non-CURRENT recorded check is a contradiction.
                reasons = [CHECK_STATE_CONFLICT]
        rows.append({"source_id": sid, **view, "check_state_basis": CHECK_STATE_BASIS,
                     "status": STATUS_UNKNOWN if reasons else STATUS_OK, "reasons": reasons})
    reasons = sorted({r for row in rows for r in row["reasons"]})
    return {
        "stance": stance,
        "publisher": copy.deepcopy(item.get("publisher")),
        "canonical_ref": copy.deepcopy(item.get("canonical_ref")),
        "published_at": copy.deepcopy(item.get("published_at")),
        "relations": copy.deepcopy(_array(item.get("relations")) or []),
        "fact_ids": copy.deepcopy(_array(item.get("fact_ids")) or []),
        "status": STATUS_UNKNOWN if reasons else STATUS_OK,
        "reasons": reasons,
        "sources": rows,
    }


def _hypothesis(raw: Mapping[str, Any], ages, broken, as_of, withhold, class_as_of) -> dict[str, Any]:
    out: dict[str, Any] = {
        "hypothesis_id": raw.get("hypothesis_id"),
        "classification_state": raw.get("state"),
        "classification_as_of": class_as_of,
        "conflicting_articles": copy.deepcopy(_array(raw.get("conflicting_articles")) or []),
        "referenced_unclassified": _count(raw.get("referenced_unclassified")),
    }
    evidence: dict[str, list[dict[str, Any]]] = {}
    bad = False
    for stance in STANCES:
        items = _array(raw.get(stance))
        if items is None:
            bad = True
            items = []
        evidence[stance] = [_evidence(i, stance, ages, broken, as_of, withhold) for i in items]
    if raw.get("state") not in DELTA_STATES or out["referenced_unclassified"] is None or bad:
        out.update({"status": STATUS_UNKNOWN, "reasons": [HYPOTHESIS_INVALID], "supporting": [],
                    "contradicting": []})
        return out
    out.update(evidence)
    reasons = sorted({r for stance in STANCES for e in evidence[stance] for r in e["reasons"]})
    if raw.get("state") == "UNKNOWN":
        reasons = sorted(set(reasons) | {DELTA_UNKNOWN})
    out["status"] = STATUS_UNKNOWN if raw.get("state") == "UNKNOWN" else (STATUS_PARTIAL if reasons else STATUS_OK)
    out["reasons"] = reasons
    return out


def build_cockpit_evidence_read_model(*, thesis_delta: Any, evidence_age: Any) -> dict[str, Any]:
    """Join #1048 classification and #1069 evidence age by ``source_id`` for display."""
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "display_only": True,
        "disclaimer": DISCLAIMER,
        "side_effects": SIDE_EFFECTS,
    }
    model_reasons: list[str] = []

    hyps_raw = _array(thesis_delta.get("hypotheses")) if isinstance(thesis_delta, Mapping) else None
    if (not isinstance(thesis_delta, Mapping) or thesis_delta.get("schema") != DELTA_SCHEMA
            or thesis_delta.get("status") not in (STATUS_OK, STATUS_UNKNOWN) or hyps_raw is None):
        result.update({"status": STATUS_UNKNOWN, "reasons": [DELTA_INVALID], "as_of": None,
                       "hypotheses": [], "excluded_sources": [], "unreferenced_age_sources": []})
        return result
    if thesis_delta.get("status") == STATUS_UNKNOWN:
        model_reasons.append(DELTA_UNKNOWN)

    raw_class_as_of = thesis_delta.get("as_of")
    class_as_of = _instant(raw_class_as_of)
    ages, broken, age_reasons, age_as_of = _index_age(evidence_age)
    model_reasons.extend(age_reasons)

    withhold = False
    if raw_class_as_of is None or class_as_of is None:
        # Classification without a point in time reflects the current ledger.
        withhold = True
        model_reasons.append(AS_OF_MISSING)
    elif age_as_of is not None and class_as_of != age_as_of:
        withhold = True
        model_reasons.append(AS_OF_MISMATCH)
    if age_as_of is None or AGE_INVALID in age_reasons or AGE_RESULT_UNKNOWN in age_reasons:
        withhold = True

    # Hypotheses: duplicates hide every copy (never first-wins).
    by_id: dict[Any, list[Mapping[str, Any]]] = {}
    hypotheses: list[dict[str, Any]] = []
    for raw in hyps_raw:
        hid = _text(raw.get("hypothesis_id")) if isinstance(raw, Mapping) else None
        if hid is None:
            hypotheses.append({"hypothesis_id": raw.get("hypothesis_id") if isinstance(raw, Mapping) else None,
                               "classification_state": None, "status": STATUS_UNKNOWN,
                               "reasons": [HYPOTHESIS_INVALID], "supporting": [], "contradicting": []})
            continue
        by_id.setdefault(hid, []).append(raw)
    referenced: set[str] = set()
    for hid in sorted(by_id):
        copies = by_id[hid]
        if len(copies) > 1:
            hypotheses.append({"hypothesis_id": hid, "classification_state": None, "status": STATUS_UNKNOWN,
                               "reasons": [HYPOTHESIS_DUPLICATE], "supporting": [], "contradicting": []})
            continue
        hyp = _hypothesis(copies[0], ages, broken, age_as_of if not withhold else None, withhold,
                          class_as_of.astimezone(timezone.utc).isoformat() if class_as_of else None)
        for stance in STANCES:
            for e in hyp.get(stance, []):
                referenced.update(row["source_id"] for row in e.get("sources", []))
        hypotheses.append(hyp)
    hypotheses.sort(key=lambda h: (_rkey(h.get("hypothesis_id")), _rkey(h.get("reasons"))))

    excluded = []
    for item in _array(thesis_delta.get("excluded_sources")) or []:
        if isinstance(item, Mapping):
            excluded.append({"source_id": copy.deepcopy(item.get("source_id")),
                             "reason": copy.deepcopy(item.get("reason"))})
    excluded.sort(key=lambda e: (_rkey(e["source_id"]), _rkey(e["reason"])))

    statuses = {h["status"] for h in hypotheses}
    if DELTA_UNKNOWN in model_reasons or (hypotheses and statuses == {STATUS_UNKNOWN}):
        status = STATUS_UNKNOWN
    elif model_reasons or statuses - {STATUS_OK}:
        status = STATUS_PARTIAL
    else:
        status = STATUS_OK
    result.update({
        "status": status,
        "reasons": sorted(set(model_reasons)),
        "as_of": class_as_of.astimezone(timezone.utc).isoformat() if class_as_of else None,
        "age_as_of": age_as_of.astimezone(timezone.utc).isoformat() if age_as_of else None,
        "ages_combined": not withhold,
        "hypotheses": hypotheses,
        "excluded_sources": excluded,
        "unreferenced_age_sources": sorted(set(ages) - referenced) if not withhold else [],
    })
    return result


__all__ = ["build_cockpit_evidence_read_model"]
