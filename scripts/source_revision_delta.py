#!/usr/bin/env python3
"""Read-only detection of same-day correction history per source record (Issue #1067).

Records sharing one ``(source, id, as_of)`` key but carrying different content
are corrections (or conflicts) of the same observation date. This module keeps
every distinct version instead of rejecting or overwriting them.

Contract:
- Source revision order is established only by comparable ``revision``
  numbers (integers, not bools) when every distinct version has its own
  distinct revision. ``observed_at`` gives observation order only and is never
  used as source revision order.
- One content seen under several revision numbers is also
  ``REVISION_ORDER_UNKNOWN`` (no latest version is chosen).
- Missing or incomparable revision order is ``REVISION_ORDER_UNKNOWN``; the
  same revision with different content is ``CONFLICT``. In both cases all
  versions are retained and no latest version is chosen.
- A correction is never treated as a newer observation: the latest ``as_of``
  per ``(source, id)`` is decided by ``as_of`` alone, and corrections of an
  older ``as_of`` are flagged.
- The existing provenance ledger is not used or changed.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Any, Iterable

SINGLE = "SINGLE"
REVISED = "REVISED"
REVISION_ORDER_UNKNOWN = "REVISION_ORDER_UNKNOWN"
CONFLICT = "CONFLICT"

RECORD_INVALID = "RECORD_INVALID"
CONTENT_INVALID = "CONTENT_INVALID"
RECORDS_INVALID = "RECORDS_INVALID"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _observed_at(value: Any) -> tuple[str | None, bool]:
    """Return (UTC ISO timestamp, invalid_flag). Absent -> (None, False)."""

    if value is None:
        return None, False
    if not isinstance(value, str) or len(value) < 16 or value[10] not in "T ":
        return None, True
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None, True
    if parsed.tzinfo is None:
        return None, True  # observation order needs an explicit time zone
    try:
        return parsed.astimezone(timezone.utc).isoformat(), False
    except OverflowError:  # e.g. year-1 / year-9999 boundaries cannot be shifted to UTC
        return None, True


def _revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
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


def _fingerprint(content: Any) -> str | None:
    if not _within_depth(content):
        return None
    try:
        encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        # non-JSON values, NaN/Infinity, mixed-type keys, circular or overly deep
        # structures and lone surrogates are not comparable content
        return None


def _record_list(raw: Any) -> list[Any] | None:
    if raw is None:
        return []
    if isinstance(raw, (str, bytes, dict)):
        return None
    try:
        return list(raw)
    except TypeError:
        return None


def build_revision_delta(records: Iterable[Any]) -> dict[str, Any]:
    """Group records by (source, id, as_of) and classify their correction history."""

    record_list = _record_list(records)
    if record_list is None:
        # Not a list of records: fail closed instead of reporting an empty, clean history.
        return {
            "schema": "source_revision_delta_v1",
            "unknown_reason": RECORDS_INVALID,
            "entries": [],
            "latest_as_of": [],
            "invalid_records": [],
            "counts": None,
        }
    invalid: list[dict[str, Any]] = []
    groups: dict[tuple[str, str, date], dict[str, dict[str, Any]]] = {}

    for index, raw in enumerate(record_list):
        if not isinstance(raw, dict):
            invalid.append({"index": index, "reason": RECORD_INVALID})
            continue
        source, record_id, as_of = _text(raw.get("source")), _text(raw.get("id")), _strict_date(raw.get("as_of"))
        if source is None or record_id is None or as_of is None or "content" not in raw:
            invalid.append({"index": index, "reason": RECORD_INVALID})
            continue
        fingerprint = _fingerprint(raw["content"])
        if fingerprint is None:
            invalid.append({"index": index, "reason": CONTENT_INVALID})
            continue
        observed, observed_invalid = _observed_at(raw.get("observed_at"))
        revision = _revision(raw.get("revision"))
        versions = groups.setdefault((source, record_id, as_of), {})
        version = versions.setdefault(
            fingerprint,
            {
                "fingerprint": fingerprint,
                "content": json.loads(json.dumps(raw["content"], allow_nan=False)),
                "revisions": set(),
                "missing_or_incomparable_revision": False,
                "observed_at": [],
                "observed_at_invalid": 0,
                "record_indexes": [],
            },
        )
        if revision is None:
            version["missing_or_incomparable_revision"] = True
        else:
            version["revisions"].add(revision)
        if observed is not None:
            version["observed_at"].append(observed)
        if observed_invalid:
            version["observed_at_invalid"] += 1
        version["record_indexes"].append(index)

    latest_as_of: dict[tuple[str, str], date] = {}
    for source, record_id, as_of in groups:
        key = (source, record_id)
        if key not in latest_as_of or as_of > latest_as_of[key]:
            latest_as_of[key] = as_of

    entries: list[dict[str, Any]] = []
    for (source, record_id, as_of) in sorted(groups):
        versions = list(groups[(source, record_id, as_of)].values())
        status, latest = _classify(versions)
        if status == REVISED:
            versions.sort(key=lambda v: max(v["revisions"]))
        else:
            versions.sort(key=lambda v: v["fingerprint"])
        observed_all = sorted(t for v in versions for t in v["observed_at"])
        entries.append(
            {
                "source": source,
                "id": record_id,
                "as_of": as_of.isoformat(),
                "status": status,
                "version_count": len(versions),
                "latest_version_fingerprint": latest,
                "correction_of_older_as_of": status != SINGLE and as_of < latest_as_of[(source, record_id)],
                "observation_window": {
                    "first_observed_at": observed_all[0] if observed_all else None,
                    "last_observed_at": observed_all[-1] if observed_all else None,
                    "note": "observation order only; not source revision order",
                },
                "versions": [_public_version(v) for v in versions],
            }
        )

    counts = {key: 0 for key in (SINGLE, REVISED, REVISION_ORDER_UNKNOWN, CONFLICT)}
    for entry in entries:
        counts[entry["status"]] += 1
    return {
        "schema": "source_revision_delta_v1",
        "unknown_reason": None,
        "entries": entries,
        "latest_as_of": [
            {"source": s, "id": i, "as_of": d.isoformat()} for (s, i), d in sorted(latest_as_of.items())
        ],
        "invalid_records": invalid,
        "counts": counts,
    }


def _classify(versions: list[dict[str, Any]]) -> tuple[str, str | None]:
    if len(versions) == 1:
        if len(versions[0]["revisions"]) > 1:
            # One content under several revision numbers: the source revision order
            # is not established by content, so no latest version is chosen.
            return REVISION_ORDER_UNKNOWN, None
        return SINGLE, versions[0]["fingerprint"]
    revision_owner: dict[int, str] = {}
    for version in versions:
        for revision in version["revisions"]:
            if revision in revision_owner and revision_owner[revision] != version["fingerprint"]:
                return CONFLICT, None
            revision_owner[revision] = version["fingerprint"]
    if any(v["missing_or_incomparable_revision"] or len(v["revisions"]) != 1 for v in versions):
        return REVISION_ORDER_UNKNOWN, None
    latest = max(versions, key=lambda v: next(iter(v["revisions"])))
    return REVISED, latest["fingerprint"]


def _public_version(version: dict[str, Any]) -> dict[str, Any]:
    return {
        "fingerprint": version["fingerprint"],
        "content": version["content"],
        "revisions": sorted(version["revisions"]),
        "missing_or_incomparable_revision": version["missing_or_incomparable_revision"],
        "observed_at": sorted(version["observed_at"]),
        "observed_at_invalid_count": version["observed_at_invalid"],
        "record_indexes": version["record_indexes"],
    }
