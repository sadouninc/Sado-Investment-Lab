#!/usr/bin/env python3
"""Read-only check of source identifiers and evidence references (Issue #1091).

Evidence shown in research and Morning outputs cites a source by its canonical
``source_id`` (``scripts.evidence_provenance.deterministic_source_id``, #414).
This module explains, for caller-supplied source records and evidence
references, whether each identifier and each reference MATCHes, is MISSING or
is in CONFLICT.

Contract:
- Input is caller-supplied data only (no fetch, no file IO, inputs are not
  mutated). The output is deterministic.
- Sources: ``[{"source_id", "source_type", "publisher", "published_at",
  "canonical_ref", "content_hash"?}]``. When every identity field is present
  and valid, the deterministic id is recomputed with the existing canonical
  function and compared with the supplied ``source_id``. Nothing is filled in:
  a missing ``source_id`` stays missing even when it could be recomputed.
- References: ``[{"ref_id", "source_id", "source_ref"?, "entity_type",
  "entity_id"}]``. A reference is checked against the registered source it
  names. A reference without ``source_id`` is MISSING; it is never matched to
  a source through ``source_ref``, a title or any other text.
- ``entity_id`` (for example a security code) is used only when it is
  supplied explicitly as a string. It is never extracted from a title, a
  ``canonical_ref`` or a publication date, so the year in an article
  (``2026年3月期``) can never become a security code. Other keys of a
  reference (title, summary, ...) are ignored.
- Rows sharing a ``source_id`` are compared by canonical identity (the
  recomputed deterministic id), so the same instant written with different
  UTC offsets is not a collision. Rows whose identity cannot be computed are
  compared by their exact supplied values.
- A ``published_at`` that cannot be converted to UTC (overflow) or text that
  cannot be encoded is a row-level ``SOURCE_FIELD_INVALID``; processing
  continues.
- Text values are used exactly: empty strings, strings with surrounding spaces
  and non-strings are missing. Nothing is normalized or guessed.
- Per item state: ``MATCH`` / ``MISSING`` / ``CONFLICT``. Overall ``status``:
  ``CONFLICT`` when any contradiction is known, otherwise ``INCOMPLETE`` when
  anything is missing or invalid (including no references at all), otherwise
  ``CONSISTENT``.
- Display-only context: no trade threshold, label or signal.
"""
from __future__ import annotations

from typing import Any, Mapping

from scripts.evidence_provenance import ProvenanceValidationError, deterministic_source_id

SCHEMA = "source_identity_provenance_v1"

# Overall status.
CONSISTENT = "CONSISTENT"
INCOMPLETE = "INCOMPLETE"
CONFLICT = "CONFLICT"

# Per item state.
MATCH = "MATCH"
MISSING = "MISSING"

SOURCE_IDENTITY_FIELDS: tuple[str, ...] = ("source_type", "publisher", "published_at", "canonical_ref")
REFERENCE_FIELDS: tuple[str, ...] = ("ref_id", "source_id", "source_ref", "entity_type", "entity_id")
REFERENCE_REQUIRED: tuple[str, ...] = ("ref_id", "source_id", "entity_type", "entity_id")

# Reasons: missing / invalid (INCOMPLETE).
INPUT_INVALID = "INPUT_INVALID"
ROW_INVALID = "ROW_INVALID"
SOURCE_ID_MISSING = "SOURCE_ID_MISSING"
SOURCE_FIELD_MISSING = "SOURCE_FIELD_MISSING"
SOURCE_FIELD_INVALID = "SOURCE_FIELD_INVALID"
NO_REFERENCES = "NO_REFERENCES"
REFERENCE_FIELD_MISSING = "REFERENCE_FIELD_MISSING"
SOURCE_NOT_REGISTERED = "SOURCE_NOT_REGISTERED"
SOURCE_UNVERIFIED = "SOURCE_UNVERIFIED"

# Reasons: contradictions (CONFLICT).
SOURCE_ID_MISMATCH = "SOURCE_ID_MISMATCH"
SOURCE_ID_COLLISION = "SOURCE_ID_COLLISION"
SOURCE_CONFLICT = "SOURCE_CONFLICT"
SOURCE_REF_MISMATCH = "SOURCE_REF_MISMATCH"
REFERENCE_CONFLICT = "REFERENCE_CONFLICT"

_CONTRADICTIONS = frozenset(
    {SOURCE_ID_MISMATCH, SOURCE_ID_COLLISION, SOURCE_CONFLICT, SOURCE_REF_MISMATCH, REFERENCE_CONFLICT}
)

DISCLAIMER = "出典IDと証跡参照の整合は表示用の確認であり、売買判断の基準ではありません"


def _text(value: Any) -> str | None:
    """A usable value: a non-empty string without surrounding spaces."""

    if isinstance(value, str) and value and value == value.strip():
        return value
    return None


def _key(view: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(sorted(view.items()))


def _source_entry(row: Mapping[str, Any]) -> dict[str, Any]:
    view = {field: _text(row.get(field)) for field in ("source_id", *SOURCE_IDENTITY_FIELDS)}
    content_hash = row.get("content_hash")
    view["content_hash"] = None if content_hash is None else _text(content_hash)
    entry: dict[str, Any] = dict(view)
    reasons: list[dict[str, Any]] = []
    invalid_hash = content_hash is not None and view["content_hash"] is None
    missing = [field for field in SOURCE_IDENTITY_FIELDS if view[field] is None]
    if view["source_id"] is None:
        reasons.append({"reason": SOURCE_ID_MISSING})
    if missing:
        reasons.append({"reason": SOURCE_FIELD_MISSING, "fields": missing})
    if invalid_hash:
        reasons.append({"reason": SOURCE_FIELD_INVALID, "fields": ["content_hash"], "detail": "content_hash must be text"})
    expected = None
    if not missing and not invalid_hash:
        try:
            expected = deterministic_source_id(
                source_type=view["source_type"],
                publisher=view["publisher"],
                published_at=view["published_at"],
                canonical_ref=view["canonical_ref"],
                content_hash=view["content_hash"],
            )
        except ProvenanceValidationError as exc:
            reasons.append({"reason": SOURCE_FIELD_INVALID, "detail": str(exc)})
        except OverflowError:
            # e.g. 0001-01-01T00:00:00+09:00 cannot be converted to UTC.
            reasons.append(
                {"reason": SOURCE_FIELD_INVALID, "fields": ["published_at"], "detail": "published_at is out of range in UTC"}
            )
        except UnicodeEncodeError:
            # e.g. a lone surrogate cannot be encoded for the canonical hash.
            reasons.append({"reason": SOURCE_FIELD_INVALID, "detail": "text is not encodable as UTF-8"})
    entry["_canonical_source_id"] = expected
    if expected is not None and view["source_id"] is not None and expected != view["source_id"]:
        reasons.append({"reason": SOURCE_ID_MISMATCH, "expected_source_id": expected})
    entry["reasons"] = reasons
    return entry


def _state(reasons: list[dict[str, Any]]) -> str:
    codes = {reason["reason"] for reason in reasons}
    if codes & _CONTRADICTIONS:
        return CONFLICT
    if codes:
        return MISSING
    return MATCH


def check_source_identity_provenance(*, sources: Any, references: Any) -> dict[str, Any]:
    """Classify source identifiers and evidence references as MATCH / MISSING / CONFLICT."""

    result: dict[str, Any] = {"schema": SCHEMA, "display_only": True, "disclaimer": DISCLAIMER}
    reasons: list[dict[str, Any]] = []

    if not isinstance(sources, (list, tuple)):
        reasons.append({"reason": INPUT_INVALID, "detail": "sources must be an array"})
        sources = []
    if not isinstance(references, (list, tuple)):
        reasons.append({"reason": INPUT_INVALID, "detail": "references must be an array"})
        references = []
        reference_input_invalid = True
    else:
        reference_input_invalid = False

    # --- sources ---------------------------------------------------------
    source_entries: list[dict[str, Any]] = []
    by_id: dict[str, list[dict[str, Any]]] = {}
    canonical_ids: dict[int, str | None] = {}

    def _identity(entry: Mapping[str, Any]) -> tuple[str, Any]:
        # Compare by canonical identity: the same instant written with a
        # different offset is the same source. Rows whose canonical id cannot
        # be computed fall back to the exact supplied values.
        canonical = canonical_ids.get(entry["index"])
        if canonical is not None:
            return ("canonical", canonical)
        return ("raw", _key({f: entry[f] for f in (*SOURCE_IDENTITY_FIELDS, "content_hash")}))

    for index, row in enumerate(sources):
        if not isinstance(row, Mapping):
            reasons.append({"reason": ROW_INVALID, "kind": "source", "index": index})
            continue
        entry = _source_entry(row)
        canonical_ids[index] = entry.pop("_canonical_source_id")
        entry["index"] = index
        source_entries.append(entry)
        if entry["source_id"] is not None:
            by_id.setdefault(entry["source_id"], []).append(entry)

    for source_id, group in sorted(by_id.items()):
        identities = {_identity(e) for e in group}
        if len(identities) > 1:
            for entry in group:
                entry["reasons"].append(
                    {"reason": SOURCE_ID_COLLISION, "source_id": source_id, "indexes": [e["index"] for e in group]}
                )

    for entry in source_entries:
        entry["state"] = _state(entry["reasons"])
        for reason in entry["reasons"]:
            reasons.append({**reason, "kind": "source", "index": entry["index"]})

    registry: dict[str, dict[str, Any]] = {}
    for source_id, group in by_id.items():
        states = {entry["state"] for entry in group}
        if CONFLICT in states:
            registry[source_id] = {"state": CONFLICT, "canonical_ref": None}
        elif MISSING in states:
            registry[source_id] = {"state": MISSING, "canonical_ref": None}
        else:
            registry[source_id] = {"state": MATCH, "canonical_ref": group[0]["canonical_ref"]}

    # --- references --------------------------------------------------------
    reference_entries: list[dict[str, Any]] = []
    by_ref: dict[str, list[dict[str, Any]]] = {}
    for index, row in enumerate(references):
        if not isinstance(row, Mapping):
            reasons.append({"reason": ROW_INVALID, "kind": "reference", "index": index})
            continue
        view = {field: _text(row.get(field)) for field in REFERENCE_FIELDS}
        entry: dict[str, Any] = {"index": index, **view, "reasons": []}
        missing = [field for field in REFERENCE_REQUIRED if view[field] is None]
        if "source_ref" in row and row.get("source_ref") is not None and view["source_ref"] is None:
            missing.append("source_ref")
        if missing:
            entry["reasons"].append({"reason": REFERENCE_FIELD_MISSING, "fields": missing})
        source_id = view["source_id"]
        if source_id is not None:
            registered = registry.get(source_id)
            if registered is None:
                entry["reasons"].append({"reason": SOURCE_NOT_REGISTERED, "source_id": source_id})
            elif registered["state"] == CONFLICT:
                entry["reasons"].append({"reason": SOURCE_CONFLICT, "source_id": source_id})
            elif registered["state"] == MISSING:
                entry["reasons"].append({"reason": SOURCE_UNVERIFIED, "source_id": source_id})
            elif view["source_ref"] is not None and view["source_ref"] != registered["canonical_ref"]:
                entry["reasons"].append(
                    {"reason": SOURCE_REF_MISMATCH, "source_ref": view["source_ref"], "canonical_ref": registered["canonical_ref"]}
                )
        reference_entries.append(entry)
        if view["ref_id"] is not None:
            by_ref.setdefault(view["ref_id"], []).append(entry)

    for ref_id, group in sorted(by_ref.items()):
        contents = {_key({f: e[f] for f in REFERENCE_FIELDS}) for e in group}
        if len(contents) > 1:
            for entry in group:
                entry["reasons"].append(
                    {"reason": REFERENCE_CONFLICT, "ref_id": ref_id, "indexes": [e["index"] for e in group]}
                )

    for entry in reference_entries:
        entry["state"] = _state(entry["reasons"])
        for reason in entry["reasons"]:
            reasons.append({**reason, "kind": "reference", "index": entry["index"]})

    if isinstance(references, (list, tuple)) and len(references) == 0 and not reference_input_invalid:
        reasons.append({"reason": NO_REFERENCES})

    codes = {reason["reason"] for reason in reasons}
    if codes & _CONTRADICTIONS:
        status = CONFLICT
    elif codes:
        status = INCOMPLETE
    else:
        status = CONSISTENT

    counts = {
        kind: {state: sum(1 for e in entries if e["state"] == state) for state in (MATCH, MISSING, CONFLICT)}
        for kind, entries in (("sources", source_entries), ("references", reference_entries))
    }
    result.update(
        {
            "status": status,
            "reasons": reasons,
            "counts": counts,
            "sources": source_entries,
            "references": reference_entries,
        }
    )
    return result


__all__ = ["check_source_identity_provenance"]
