from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from typing import Any

from .schema import EMPTY_DATASET, FRESHNESS_FIELDS, SCHEMA_VERSION, freshness_field_errors
from .validator import MorningDatasetValidationError, validate_dataset


def load_json_source(path: Path | None) -> dict[str, Any] | list[Any] | None:
    if path is None or not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _source_record(
    name: str,
    value: Any,
    *,
    source_reference: str | None = None,
    as_of: str | None = None,
    status: str | None = None,
    reason: str | None = None,
    freshness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    supplied = freshness or {}
    record = {
        "name": name,
        "source": source_reference,
        "source_reference": source_reference,
        "as_of": as_of,
        "status": status or ("OK" if value is not None else "MISSING"),
        "reason": reason,
        # #1051 slice C: passed through as given (null when absent), never
        # re-derived from `reason`.
        **{field: supplied.get(field) for field in FRESHNESS_FIELDS},
    }
    errors = freshness_field_errors(record)
    if errors:
        raise MorningDatasetValidationError("; ".join(errors))
    return record


def _quality(source_status: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(source_status)
    counts = {name: 0 for name in ("OK", "PARTIAL", "STALE", "MISSING")}
    for row in source_status:
        status = row["status"]
        counts[status] = counts.get(status, 0) + 1

    ok_sources = counts["OK"]
    usable_sources = counts["OK"] + counts["PARTIAL"] + counts["STALE"]
    completeness = 1.0 if total == 0 else ok_sources / total

    if total == 0 or ok_sources == total:
        status = "OK"
    elif usable_sources == 0:
        status = "MISSING"
    else:
        status = "PARTIAL"

    return {
        "status": status,
        "completeness": round(completeness, 4),
        "available_sources": ok_sources,
        "ok_sources": ok_sources,
        "usable_sources": usable_sources,
        "total_sources": total,
        "completeness_label": f"{ok_sources} / {total}",
        "source_counts": counts,
    }


def build_dataset(
    *,
    generated_at: datetime | None = None,
    as_of: date | None = None,
    market: dict[str, Any] | None = None,
    portfolio: dict[str, Any] | None = None,
    capital: dict[str, Any] | None = None,
    candidates: list[dict[str, Any]] | dict[str, Any] | None = None,
    investor_dna: dict[str, Any] | None = None,
    events: dict[str, Any] | None = None,
    watchlist: list[Any] | None = None,
    sector_rotation: dict[str, Any] | None = None,
    source_metadata: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the deterministic AI-input contract.

    Missing values remain None. This layer does not infer, rank, recommend, or
    fill absent facts. AI reasoning belongs downstream of this contract.
    """
    now = generated_at or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    target_date = as_of or now.date()

    payload = deepcopy(EMPTY_DATASET)
    payload.update(
        {
            "schema_version": SCHEMA_VERSION,
            "generated_at": now.isoformat(timespec="seconds"),
            "as_of": target_date.isoformat(),
        }
    )

    supplied = {
        "market": market,
        "portfolio": portfolio,
        "capital": capital,
        "candidates": candidates,
        "investor_dna": investor_dna,
        "events": events,
        "watchlist": watchlist,
        "sector_rotation": sector_rotation,
    }
    for key, value in supplied.items():
        if value is not None:
            payload[key] = deepcopy(value)

    metadata = source_metadata or {}
    payload["source_status"] = []
    for key, value in supplied.items():
        row = metadata.get(key, {})
        payload["source_status"].append(
            _source_record(
                key,
                value,
                source_reference=row.get("source_reference") or row.get("source"),
                as_of=row.get("as_of"),
                status=row.get("status"),
                reason=row.get("reason"),
                freshness=row,
            )
        )

    payload["data_quality"] = _quality(payload["source_status"])
    payload["warnings"] = [
        f"{row['name']} source is {row['status'].lower()}"
        + (f": {row['reason']}" if row.get("reason") else "")
        for row in payload["source_status"]
        if row["status"] != "OK"
    ]
    return validate_dataset(payload)


def build_dataset_from_providers(
    providers: list[Any],
    *,
    generated_at: datetime | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Collect deterministic providers and build a Morning Dataset.

    Import is local to keep the existing direct JSON path lightweight and to
    avoid making generator.py depend on concrete provider implementations.
    """
    from .providers import collect_providers, dataset_inputs

    results = collect_providers(providers)
    values, metadata = dataset_inputs(results)
    return build_dataset(
        generated_at=generated_at,
        as_of=as_of,
        source_metadata=metadata,
        **values,
    )


def write_dataset(payload: dict[str, Any], output: Path) -> Path:
    validate_dataset(payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output
