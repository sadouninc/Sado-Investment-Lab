from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping

from scripts.intraday_market_snapshot import SESSION_SLOTS

USABLE_SOURCE_STATUS = "OK"


def _valid_business_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _valid_observed_at(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def identity_blocked_reason(snapshot: Mapping[str, Any]) -> str | None:
    """Return why the canonical snapshot identity cannot be trusted, or None.

    Mirrors the upstream ``build_snapshot`` contract only: identity is
    ``"{business_date}:{session_slot}"``, the slot is one of ``SESSION_SLOTS``
    and ``observed_at`` is an offset-aware ISO 8601 timestamp. No new timezone
    or session rule is introduced here.
    """
    business_date = snapshot.get("business_date")
    session_slot = snapshot.get("session_slot")
    identity = snapshot.get("identity")
    if not isinstance(identity, str) or not identity.strip():
        return "IDENTITY_MISSING"
    if not _valid_business_date(business_date):
        return "BUSINESS_DATE_INVALID"
    if not isinstance(session_slot, str) or session_slot not in SESSION_SLOTS:
        return "SESSION_SLOT_INVALID"
    if identity != f"{business_date}:{session_slot}":
        return "IDENTITY_MISMATCH"
    if not _valid_observed_at(snapshot.get("observed_at")):
        return "OBSERVED_AT_INVALID"
    return None


def project_review_candidate(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Project a canonical intraday snapshot into a read-only review candidate.

    This projection never invents a market-move threshold. It only consumes an
    explicit upstream ``meaningful_delta`` decision and its ``review_reasons``.
    A review reason is valid only when it is a non-empty string after trimming;
    normalized output stores the trimmed string. Non-OK source data fails closed
    and cannot become REVIEW_REQUIRED. A missing, malformed or contradictory
    canonical identity/date/slot/observation also fails closed as
    DATA_QUALITY_BLOCKED with an explicit ``blocked_reason``.
    """
    source_status = snapshot.get("source_status")
    meaningful_delta = snapshot.get("meaningful_delta") is True
    reasons = snapshot.get("review_reasons")
    explicit_reasons = (
        [item.strip() for item in reasons if isinstance(item, str) and item.strip()]
        if isinstance(reasons, list)
        else []
    )

    blocked_reason = (
        "SOURCE_STATUS_NOT_OK"
        if source_status != USABLE_SOURCE_STATUS
        else identity_blocked_reason(snapshot)
    )

    if blocked_reason is not None:
        state = "DATA_QUALITY_BLOCKED"
        review_required = False
    elif meaningful_delta and explicit_reasons:
        state = "REVIEW_REQUIRED"
        review_required = True
    else:
        state = "NO_REVIEW_REQUIRED"
        review_required = False

    return {
        "schema_version": "1.0",
        "candidate_type": "INTRADAY_MARKET_REVIEW",
        "snapshot_ref": snapshot.get("identity"),
        "business_date": snapshot.get("business_date"),
        "session_slot": snapshot.get("session_slot"),
        "observed_at": snapshot.get("observed_at"),
        "source_status": source_status,
        "state": state,
        "blocked_reason": blocked_reason,
        "review_required": review_required,
        "review_reasons": explicit_reasons,
        "meaningful_delta": meaningful_delta,
        "delta_from_previous": snapshot.get("delta_from_previous"),
        "delta_from_morning": snapshot.get("delta_from_morning"),
        "mutation_performed": False,
    }
