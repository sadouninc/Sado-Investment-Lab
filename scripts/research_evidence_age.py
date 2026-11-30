#!/usr/bin/env python3
"""Read-only age and re-check state of research evidence sources (Issue #1069).

For each evidence source, show how many days have passed since it was
published and, separately, since it was last checked, together with the
check state the source record carries.

Contract:
- Source records follow the canonical ``scripts.evidence_provenance.SourceRecord``
  contract and are validated with ``SourceRecord.from_mapping``. That contract
  already separates ``published_at`` (when the source was published) from
  ``observed_at`` (when the team checked it), and its stable ``source_id``
  excludes ``observed_at``, so repeated checks of one source share one id.
- ``as_of`` must be an offset-aware ISO datetime; otherwise the whole result is
  ``UNKNOWN``. Ages are whole days between JST (UTC+9, no DST) calendar dates.
  A datetime that cannot be converted to UTC/JST (e.g. ``9999-12-31T23:59:59Z``)
  is never guessed: as ``as_of`` it makes the result ``UNKNOWN``; inside a
  source it makes that source ``UNKNOWN`` or invalid.
- Repeated checks of the same source are folded into ``check_count`` and the
  latest check. Two checks at the same instant that disagree (status or
  authority) are ``CHECK_CONFLICT``.
- A publication or check after ``as_of``, or a check before publication, makes
  that source ``UNKNOWN`` with the reason. Invalid records are reported and make
  the result ``PARTIAL``.
- No deadline or freshness threshold is defined here: no general evidence
  deadline exists in the current contracts, so only elapsed days are shown and
  no STALE/FRESH judgement is made.
- Display-only context: no trade threshold, label or signal.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from scripts.evidence_provenance import ProvenanceValidationError, SourceRecord

JST = timezone(timedelta(hours=9))

STATUS_OK = "OK"
STATUS_PARTIAL = "PARTIAL"
STATUS_UNKNOWN = "UNKNOWN"

AS_OF_INVALID = "AS_OF_INVALID"
SOURCES_INVALID = "SOURCES_INVALID"
SOURCE_INVALID = "SOURCE_INVALID"
PUBLISHED_IN_FUTURE = "PUBLISHED_IN_FUTURE"
CHECKED_IN_FUTURE = "CHECKED_IN_FUTURE"
CHECKED_BEFORE_PUBLISHED = "CHECKED_BEFORE_PUBLISHED"
CHECK_CONFLICT = "CHECK_CONFLICT"
TIMESTAMP_UNPARSEABLE = "TIMESTAMP_UNPARSEABLE"

DISCLAIMER = "根拠の経過日数は表示用の文脈であり、根拠の有効期限や売買判断の基準ではありません"


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        # Reject values that cannot be placed on the UTC/JST timeline (e.g. the
        # year-9999 / year-1 edges) instead of crashing later.
        parsed.astimezone(timezone.utc)
        parsed.astimezone(JST)
    except (OverflowError, ValueError):
        return None
    return parsed


def _jst_days(earlier: datetime, later: datetime) -> int:
    return (later.astimezone(JST).date() - earlier.astimezone(JST).date()).days


def _base(record: SourceRecord) -> dict[str, Any]:
    return {
        "source_id": record.source_id,
        "source_type": record.source_type,
        "publisher": record.publisher,
        "canonical_ref": record.canonical_ref,
        "published_at": record.published_at,
    }


def _utc_key(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _unknown(entry: dict[str, Any], reasons: list[str]) -> dict[str, Any]:
    entry.update(
        {
            "status": STATUS_UNKNOWN,
            "reasons": reasons,
            "published_age_days": None,
            "last_checked_at": None,
            "checked_age_days": None,
            "check_state": None,
        }
    )
    return entry


def _summarize(records: list[SourceRecord], as_of: datetime) -> dict[str, Any]:
    first = records[0]
    entry = _base(first)
    published = _aware(first.published_at)
    # Normalize instants here as well, so equal instants written with different
    # offsets fold into one check even if the upstream canonical form changes.
    parsed = [(_aware(r.observed_at), r.status, r.authority) for r in records]
    if published is None or any(moment is None for moment, _, _ in parsed):
        entry["check_count"] = None
        return _unknown(entry, [TIMESTAMP_UNPARSEABLE])

    moments = {_utc_key(moment): moment for moment, _, _ in parsed if moment is not None}
    checks = sorted({(_utc_key(moment), status, authority) for moment, status, authority in parsed if moment is not None})
    entry["check_count"] = len(moments)

    reasons: list[str] = []
    if published > as_of:
        reasons.append(PUBLISHED_IN_FUTURE)
    if any(moment > as_of for moment in moments.values()):
        reasons.append(CHECKED_IN_FUTURE)
    if any(moment < published for moment in moments.values()):
        reasons.append(CHECKED_BEFORE_PUBLISHED)
    per_instant = Counter(at for at, _, _ in checks)
    conflicted = sorted(at for at, count in per_instant.items() if count > 1)
    if conflicted:
        reasons.append(CHECK_CONFLICT)
        entry["conflicting_checks"] = conflicted
    if reasons:
        return _unknown(entry, reasons)

    last_at, last_status, last_authority = max(checks, key=lambda c: moments[c[0]])
    entry.update(
        {
            "status": STATUS_OK,
            "published_age_days": _jst_days(published, as_of),
            "last_checked_at": last_at,
            "checked_age_days": _jst_days(moments[last_at], as_of),
            "check_state": last_status,
            "authority": last_authority,
        }
    )
    return entry


def compute_evidence_age(*, as_of: Any, sources: Any) -> dict[str, Any]:
    """Elapsed days since publication and since last check, per evidence source."""

    as_of_dt = _aware(as_of)
    result: dict[str, Any] = {
        "display_only": True,
        "disclaimer": DISCLAIMER,
        "as_of": as_of_dt.isoformat() if as_of_dt else None,
    }
    problems: list[dict[str, Any]] = []
    if as_of_dt is None:
        problems.append({"problem": AS_OF_INVALID, "detail": "as_of must be an offset-aware ISO datetime"})
    if not isinstance(sources, (list, tuple)):
        problems.append({"problem": SOURCES_INVALID, "detail": "sources must be an array"})
    if problems or as_of_dt is None:
        result.update({"status": STATUS_UNKNOWN, "problems": problems, "sources": [], "counts": {STATUS_OK: 0, STATUS_UNKNOWN: 0}})
        return result

    grouped: dict[str, list[SourceRecord]] = {}
    for index, item in enumerate(sources):
        if not isinstance(item, Mapping):
            problems.append({"index": index, "problem": SOURCE_INVALID, "detail": "source must be an object"})
            continue
        try:
            record = SourceRecord.from_mapping(item)
        except (ProvenanceValidationError, TypeError, AttributeError, ValueError, OverflowError) as exc:
            problems.append({"index": index, "problem": SOURCE_INVALID, "detail": str(exc)})
            continue
        grouped.setdefault(record.source_id, []).append(record)

    entries = [_summarize(grouped[source_id], as_of_dt) for source_id in sorted(grouped)]
    counts = Counter(entry["status"] for entry in entries)
    result.update(
        {
            "status": STATUS_PARTIAL if (problems or counts.get(STATUS_UNKNOWN)) else STATUS_OK,
            "problems": problems,
            "sources": entries,
            "counts": {STATUS_OK: counts.get(STATUS_OK, 0), STATUS_UNKNOWN: counts.get(STATUS_UNKNOWN, 0)},
        }
    )
    return result


__all__ = ["compute_evidence_age"]
