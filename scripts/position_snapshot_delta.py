"""Read-only quantity delta between two confirmed position snapshots (#1060).

Compares the previous and the current VERIFIED portfolio snapshot of the same
verification (account) scope and reports, per position, how the quantity changed.
Rows are keyed and parsed with the canonical ``portfolio_state`` helpers
(security, position type, account type), so this module does not introduce a
parallel interpretation of a holding.

Principles:
- Only VERIFIED snapshots are compared, and the current one must be strictly newer.
- Snapshots with different explicit ``verification_scope`` values are not compared.
- Missing data is never read as a sale: a position that is absent from one snapshot
  is reported as ADDED / REMOVED only when both snapshots declare the same scope and
  every row in both could be identified. Otherwise it is UNKNOWN.
- REMOVED means "not in the current VERIFIED snapshot". The cause (sale, transfer,
  corporate action, ...) is not inferred.
- Invalid quantities, duplicated rows and name disagreements make the affected
  position UNKNOWN instead of a number.
- No thresholds, judgements, orders, writes or holdings updates.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

# _key / _quantity are the canonical row interpretation of portfolio_state (also used by
# build_state / reconcile). They are imported on purpose so that this module never drifts
# from it; tests/test_position_snapshot_delta.py pins this contract.
from scripts.portfolio_state import (
    PortfolioStateError,
    PositionKey,
    _key,
    _quantity,
)

SCHEMA = "position_snapshot_delta_v1"

STATUS_INCREASED = "INCREASED"
STATUS_DECREASED = "DECREASED"
STATUS_UNCHANGED = "UNCHANGED"
STATUS_ADDED = "ADDED"
STATUS_REMOVED = "REMOVED"
STATUS_UNKNOWN = "UNKNOWN"
STATUSES = (
    STATUS_INCREASED,
    STATUS_DECREASED,
    STATUS_UNCHANGED,
    STATUS_ADDED,
    STATUS_REMOVED,
    STATUS_UNKNOWN,
)

REASON_DUPLICATE_ROWS = "duplicate_rows"
REASON_INVALID_QUANTITY = "invalid_quantity"
REASON_NAME_DIFFERS = "security_name_differs"
REASON_SCOPE_UNKNOWN = "verification_scope_unknown"
REASON_UNIDENTIFIED_ROWS = "unidentified_rows"


class PositionSnapshotDeltaError(PortfolioStateError):
    pass


def _iso_date(value: Any, label: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise PositionSnapshotDeltaError(f"{label} snapshot as_of must be YYYY-MM-DD: {value!r}")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise PositionSnapshotDeltaError(f"{label} snapshot as_of must be YYYY-MM-DD: {value!r}") from exc
    if parsed.isoformat() != value:  # rejects ISO week dates such as 2026-W01-1
        raise PositionSnapshotDeltaError(f"{label} snapshot as_of must be YYYY-MM-DD: {value!r}")
    return parsed


def _row_quantity(value: Any) -> Decimal | None:
    """Canonical quantity, or None when it is invalid or not finite (NaN / Infinity)."""

    try:
        quantity = _quantity(value)
    except (PortfolioStateError, InvalidOperation):
        return None
    return quantity if quantity.is_finite() else None


def _parse_snapshot(snapshot: Any, label: str) -> dict[str, Any]:
    if not isinstance(snapshot, Mapping):
        raise PositionSnapshotDeltaError(f"{label} snapshot must be an object")
    if snapshot.get("verification_status") != "VERIFIED":
        raise PositionSnapshotDeltaError(
            f"{label} snapshot is not VERIFIED: {snapshot.get('verification_status')!r}"
        )
    snapshot_id = snapshot.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not snapshot_id.strip():
        raise PositionSnapshotDeltaError(f"{label} snapshot requires snapshot_id")
    as_of = _iso_date(snapshot.get("as_of"), label)
    positions = snapshot.get("positions")
    if not isinstance(positions, list):
        # A missing list is missing data, never an empty portfolio.
        raise PositionSnapshotDeltaError(f"{label} snapshot requires a positions list")
    scope = snapshot.get("verification_scope")
    scope = scope.strip() if isinstance(scope, str) and scope.strip() else None

    quantities: dict[PositionKey, Decimal | None] = {}
    duplicates: set[PositionKey] = set()
    unidentified: list[dict[str, Any]] = []
    for index, row in enumerate(positions):
        if not isinstance(row, Mapping):
            unidentified.append({"snapshot": label, "index": index, "reason": "row is not an object"})
            continue
        try:
            key = _key(dict(row))
        except PortfolioStateError as exc:
            unidentified.append({"snapshot": label, "index": index, "reason": str(exc)})
            continue
        if key in quantities:
            duplicates.add(key)
        quantities[key] = _row_quantity(row.get("quantity"))
    return {
        "snapshot_id": snapshot_id.strip(),
        "as_of": as_of,
        "verification_scope": scope,
        "quantities": quantities,
        "duplicates": duplicates,
        "unidentified": unidentified,
    }


def _number(value: Decimal | None) -> int | str | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return format(value.normalize(), "f")


def _sort_key(key: PositionKey) -> tuple[str, str, str, str]:
    return (key.security_code or "", key.security_name, key.position_type, key.account_type or "")


def _name_disagreements(previous: set[PositionKey], current: set[PositionKey]) -> set[PositionKey]:
    """Keys that exist on one side only but share code/type/account with a differently named key."""

    def identity(key: PositionKey) -> tuple[str, str, str | None] | None:
        if key.security_code is None:
            return None
        return (key.security_code, key.position_type, key.account_type)

    only_previous = previous - current
    only_current = current - previous
    previous_ids = {identity(k) for k in only_previous} - {None}
    current_ids = {identity(k) for k in only_current} - {None}
    shared = previous_ids & current_ids
    return {k for k in only_previous | only_current if identity(k) in shared}


def compute_position_snapshot_delta(previous: Any, current: Any) -> dict[str, Any]:
    """Return the per-position quantity delta from ``previous`` to ``current``.

    Inputs are not modified. Raises ``PositionSnapshotDeltaError`` when the pair is
    not comparable (not VERIFIED, wrong order, different explicit scope, missing
    positions list).
    """

    prev = _parse_snapshot(previous, "previous")
    curr = _parse_snapshot(current, "current")
    if curr["as_of"] <= prev["as_of"]:
        raise PositionSnapshotDeltaError(
            f"current snapshot as_of {curr['as_of'].isoformat()} must be after previous "
            f"{prev['as_of'].isoformat()}"
        )
    if curr["snapshot_id"] == prev["snapshot_id"]:
        raise PositionSnapshotDeltaError("previous and current snapshot_id must differ")

    prev_scope, curr_scope = prev["verification_scope"], curr["verification_scope"]
    if prev_scope is not None and curr_scope is not None and prev_scope != curr_scope:
        raise PositionSnapshotDeltaError(
            f"verification_scope differs: {prev_scope!r} vs {curr_scope!r}"
        )
    scope_status = "MATCHED" if prev_scope is not None and curr_scope is not None else "UNKNOWN"
    unidentified = prev["unidentified"] + curr["unidentified"]
    presence_blockers = []
    if scope_status != "MATCHED":
        presence_blockers.append(REASON_SCOPE_UNKNOWN)
    if unidentified:
        presence_blockers.append(REASON_UNIDENTIFIED_ROWS)

    prev_q: dict[PositionKey, Decimal | None] = prev["quantities"]
    curr_q: dict[PositionKey, Decimal | None] = curr["quantities"]
    duplicates = prev["duplicates"] | curr["duplicates"]
    name_differs = _name_disagreements(set(prev_q), set(curr_q))

    changes: list[dict[str, Any]] = []
    for key in sorted(set(prev_q) | set(curr_q), key=_sort_key):
        in_prev, in_curr = key in prev_q, key in curr_q
        before = prev_q.get(key)
        after = curr_q.get(key)
        status: str
        reasons: list[str] = []
        delta: Decimal | None = None
        if key in duplicates:
            status, reasons = STATUS_UNKNOWN, [REASON_DUPLICATE_ROWS]
            before = after = None
        elif (in_prev and before is None) or (in_curr and after is None):
            status, reasons = STATUS_UNKNOWN, [REASON_INVALID_QUANTITY]
        elif in_prev and in_curr:
            if before is None or after is None:  # guarded above; explicit so `python -O` stays safe
                raise PositionSnapshotDeltaError(f"unexpected missing quantity for {key!r}")
            delta = after - before
            status = (
                STATUS_INCREASED if delta > 0 else STATUS_DECREASED if delta < 0 else STATUS_UNCHANGED
            )
        elif key in name_differs:
            status, reasons = STATUS_UNKNOWN, [REASON_NAME_DIFFERS]
        elif presence_blockers:
            status, reasons = STATUS_UNKNOWN, list(presence_blockers)
        else:
            status = STATUS_REMOVED if in_prev else STATUS_ADDED
        changes.append(
            {
                "security_code": key.security_code,
                "security_name": key.security_name,
                "position_type": key.position_type,
                "account_type": key.account_type,
                "status": status,
                "previous_quantity": _number(before),
                "current_quantity": _number(after),
                "quantity_delta": _number(delta),
                "unknown_reasons": reasons,
            }
        )

    counts = {name: 0 for name in STATUSES}
    for row in changes:
        counts[row["status"]] += 1

    def describe(parsed: dict[str, Any]) -> dict[str, Any]:
        return {
            "snapshot_id": parsed["snapshot_id"],
            "as_of": parsed["as_of"].isoformat(),
            "verification_scope": parsed["verification_scope"],
            "unidentified_row_count": len(parsed["unidentified"]),
        }

    return {
        "schema": SCHEMA,
        "read_only": True,
        "previous": describe(prev),
        "current": describe(curr),
        "scope_status": scope_status,
        "presence_verifiable": not presence_blockers,
        "status": "COMPLETE" if counts[STATUS_UNKNOWN] == 0 and not presence_blockers else "PARTIAL",
        "counts": counts,
        "changes": changes,
        "unidentified_rows": unidentified,
        "notes": [
            "REMOVED means absent from the current VERIFIED snapshot; the cause is not inferred.",
            "ADDED / REMOVED require the same explicit verification_scope and fully identified rows; otherwise UNKNOWN.",
        ],
    }


def _read_snapshot(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PositionSnapshotDeltaError(f"cannot read snapshot JSON {path}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--previous", type=Path, required=True, help="previous VERIFIED snapshot JSON")
    parser.add_argument("--current", type=Path, required=True, help="current VERIFIED snapshot JSON")
    args = parser.parse_args(argv)
    try:
        result = compute_position_snapshot_delta(
            _read_snapshot(args.previous), _read_snapshot(args.current)
        )
    except PortfolioStateError as exc:
        print(f"position_snapshot_delta: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
