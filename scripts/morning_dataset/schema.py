from __future__ import annotations

SCHEMA_VERSION = "1.0"
STATUS_VALUES = {"OK", "STALE", "MISSING", "PARTIAL"}

# Optional structured freshness fields on each source_status row (#1051 slice C).
# They carry the exact numbers a provider used when it judged a source STALE
# because "days since as_of > freshness limit". Every other row keeps all three
# as null: absent facts are never inferred, parsed back out of `reason`, or
# zero-filled.
FRESHNESS_FIELDS = ("age_days", "freshness_limit_days", "reason_code")
REASON_CODE_AGE_EXCEEDS_LIMIT = "age_exceeds_limit"
REASON_CODE_VALUES = {REASON_CODE_AGE_EXCEEDS_LIMIT}


def _is_day_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def freshness_field_errors(row: dict) -> list[str]:
    """Return type/consistency problems for the optional freshness fields.

    Valid shapes are (a) all three fields absent or null, or (b) a STALE row
    whose `reason_code` is a known code with non-negative integer day counts
    where `age_days > freshness_limit_days`. Anything else is fail-closed.
    """
    name = row.get("name", "?")
    values = {field: row.get(field) for field in FRESHNESS_FIELDS}
    if all(value is None for value in values.values()):
        return []

    errors: list[str] = []
    missing = [field for field, value in values.items() if value is None]
    if missing:
        errors.append(
            f"{name}: freshness fields must be all set or all null (missing {', '.join(missing)})"
        )
    code = values["reason_code"]
    if code is not None and not (isinstance(code, str) and code in REASON_CODE_VALUES):
        errors.append(f"{name}: unsupported reason_code {code!r}")
    for field in ("age_days", "freshness_limit_days"):
        value = values[field]
        if value is not None and not _is_day_count(value):
            errors.append(f"{name}: {field} must be a non-negative integer")
    if errors:
        return errors

    if row.get("status") != "STALE":
        errors.append(f"{name}: freshness fields are only allowed on STALE rows")
    if values["age_days"] <= values["freshness_limit_days"]:
        errors.append(f"{name}: age_days must exceed freshness_limit_days for {code}")
    return errors

TOP_LEVEL_FIELDS = (
    "schema_version",
    "generated_at",
    "as_of",
    "data_quality",
    "market",
    "portfolio",
    "capital",
    "candidates",
    "investor_dna",
    "events",
    "watchlist",
    "sector_rotation",
    "warnings",
    "source_status",
)

EMPTY_DATASET = {
    "market": {
        "phase": None,
        "indices": None,
        "breadth": None,
        "sentiment": None,
        "risk_state": None,
    },
    "portfolio": {
        "positions": None,
        "exposure": None,
        "pnl": None,
    },
    "capital": {
        "cash_available": None,
        "buying_power": None,
        "margin_usage": None,
        "target_reserve": None,
        "capital_state": None,
    },
    "candidates": None,
    "investor_dna": {
        "native_dna": None,
        "environment_fit": None,
        "style_drift": None,
        "risk_patterns": None,
    },
    "events": {
        "earnings": None,
        "economic": None,
        "company": None,
    },
    "watchlist": None,
    "sector_rotation": None,
    "warnings": [],
    "source_status": [],
}
