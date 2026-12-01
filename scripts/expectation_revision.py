from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

EXPECTATION_TYPES = {"CONSENSUS", "COMPANY_GUIDANCE", "MARKET_IMPLIED_PROXY", "SADO_SCENARIO"}
METRICS = {"REVENUE", "OPERATING_PROFIT", "NET_INCOME", "EPS", "MARGIN", "KPI"}
UNITS = {"JPY", "JPY_MN", "%", "COUNT", "OTHER"}
AUTHORITIES = {"PRIMARY", "SECONDARY", "INTERNAL"}
COVERAGE_STATES = {"OK", "PARTIAL", "STALE", "UNAVAILABLE"}
DIRECTIONS = {"UP", "DOWN", "FLAT", "MIXED", "UNKNOWN"}


class ExpectationContractError(ValueError):
    pass


def deterministic_expectation_id(record: dict[str, Any]) -> str:
    key = "|".join(
        str(record.get(field) or "").strip()
        for field in ("security_code", "target_fiscal_period", "expectation_type", "metric", "unit", "as_of")
    )
    if "||" in key or key.startswith("|") or key.endswith("|"):
        raise ExpectationContractError("expectation identity fields are required")
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"expectation:{record['security_code']}:{record['target_fiscal_period']}:{digest}"


def _validate_finite_number(value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExpectationContractError("value must be a finite int/float")
    try:
        finite = math.isfinite(value)
    except OverflowError as exc:  # int too large to convert to float
        raise ExpectationContractError("value must be convertible to a finite float") from exc
    if not finite:
        raise ExpectationContractError("value must be finite")


def _validate_observed_at(value: Any) -> None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ExpectationContractError("observed_at must be ISO-8601 datetime") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ExpectationContractError("observed_at must be timezone-aware")


def validate_snapshot(record: dict[str, Any], *, today: date | None = None) -> dict[str, Any]:
    result = dict(record)
    required = [
        "security_code", "target_fiscal_period", "as_of", "expectation_type", "metric", "unit",
        "source_ref", "source_authority", "observed_at", "coverage",
    ]
    missing = [field for field in required if result.get(field) in (None, "")]
    if missing:
        raise ExpectationContractError(f"missing required fields: {', '.join(missing)}")
    if result["expectation_type"] not in EXPECTATION_TYPES:
        raise ExpectationContractError("invalid expectation_type")
    if result["metric"] not in METRICS:
        raise ExpectationContractError("invalid metric")
    if result["unit"] not in UNITS:
        raise ExpectationContractError("invalid unit")
    if result["source_authority"] not in AUTHORITIES:
        raise ExpectationContractError("invalid source_authority")
    coverage = dict(result.get("coverage") or {})
    status = str(coverage.get("status") or "")
    if status not in COVERAGE_STATES:
        raise ExpectationContractError("invalid coverage.status")
    value = result.get("value")
    if status == "UNAVAILABLE":
        if value is not None:
            raise ExpectationContractError("UNAVAILABLE expectation must not carry a value")
    else:
        if value is None:
            raise ExpectationContractError("available expectation requires value")
        _validate_finite_number(value)
    try:
        date.fromisoformat(str(result["as_of"]))
    except (TypeError, ValueError) as exc:
        raise ExpectationContractError("as_of must be ISO-8601 date") from exc
    _validate_observed_at(result["observed_at"])
    result["expectation_id"] = deterministic_expectation_id(result)
    result["coverage"] = coverage
    result.setdefault("provenance", {})
    return result


def _canonical_json(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def append_snapshot(path: Path, record: dict[str, Any]) -> str:
    candidate = validate_snapshot(record)
    existing = load_history(path)
    same = [row for row in existing if row.get("expectation_id") == candidate["expectation_id"]]
    if same:
        if any(_canonical_json(row) == _canonical_json(candidate) for row in same):
            return "UNCHANGED"
        raise ExpectationContractError("conflicting payload for same expectation identity")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(candidate, ensure_ascii=False, sort_keys=True) + "\n")
    return "INSERTED"


def load_history(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def same_series_key(record: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        str(record["security_code"]), str(record["target_fiscal_period"]), str(record["expectation_type"]),
        str(record["metric"]), str(record["unit"]),
    )


def _series_order_key(row: dict[str, Any]) -> tuple[date, datetime]:
    """Order by calendar date of ``as_of`` and actual instant of ``observed_at``.

    String order breaks when date forms (``2026-12-01`` vs ``20261101``) or
    timezone notations (``+09:00`` vs ``Z``) are mixed, so both are parsed with
    the same interpretation as ``validate_snapshot``. Unparseable values fail
    closed instead of being ordered silently.
    """
    try:
        as_of = date.fromisoformat(str(row["as_of"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ExpectationContractError("as_of must be ISO-8601 date") from exc
    if "observed_at" not in row:
        raise ExpectationContractError("observed_at must be ISO-8601 datetime")
    _validate_observed_at(row["observed_at"])
    observed_at = datetime.fromisoformat(str(row["observed_at"]).replace("Z", "+00:00"))
    return as_of, observed_at


def revision_series(history: list[dict[str, Any]], *, template: dict[str, Any]) -> list[dict[str, Any]]:
    key = same_series_key(template)
    rows = [row for row in history if same_series_key(row) == key]
    return sorted(rows, key=_series_order_key)


def revision_delta(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    if same_series_key(previous) != same_series_key(current):
        raise ExpectationContractError("revision comparison requires same fiscal/metric/type/unit basis")
    if previous.get("value") is None or current.get("value") is None:
        return {"absolute": None, "pct": None, "direction": "UNKNOWN"}
    try:
        old = float(previous["value"])
        new = float(current["value"])
    except (TypeError, ValueError, OverflowError) as exc:  # e.g. int too large to convert to float
        raise ExpectationContractError("revision values must be convertible to float") from exc
    absolute = new - old
    if not math.isfinite(absolute):
        # A difference that cannot be represented as a finite number is unknown, not a revision.
        return {"absolute": None, "pct": None, "direction": "UNKNOWN"}
    pct = None if old == 0 else absolute / abs(old) * 100.0
    if pct is not None and not math.isfinite(pct):
        pct = None
    epsilon = 1e-12
    direction = "FLAT" if abs(absolute) <= epsilon else ("UP" if absolute > 0 else "DOWN")
    return {"absolute": round(absolute, 10), "pct": None if pct is None else round(pct, 6), "direction": direction}


def summarize_revision_direction(series: list[dict[str, Any]]) -> str:
    available = [row for row in series if row.get("value") is not None]
    if len(available) < 2:
        return "UNKNOWN"
    directions = [revision_delta(a, b)["direction"] for a, b in zip(available, available[1:])]
    if "UNKNOWN" in directions:
        return "UNKNOWN"
    directional = {value for value in directions if value != "FLAT"}
    if not directional:
        return "FLAT"
    if directional == {"UP"}:
        return "UP"
    if directional == {"DOWN"}:
        return "DOWN"
    return "MIXED"


def latest_revision_view(history: list[dict[str, Any]], *, template: dict[str, Any]) -> dict[str, Any]:
    series = revision_series(history, template=template)
    latest = series[-1] if series else None
    previous = series[-2] if len(series) >= 2 else None
    return {
        "latest": latest,
        "previous": previous,
        "revision_since_previous": None if not (latest and previous) else revision_delta(previous, latest),
        "direction": summarize_revision_direction(series),
        "observation_count": len(series),
        "acceleration": None,
        "acceleration_status": "INSUFFICIENT_OBSERVATIONS" if len([r for r in series if r.get("value") is not None]) < 3 else "NOT_IMPLEMENTED_V1",
    }


PRIMARY_VIEW_SCHEMA = "primary_revision_view_v1"


def _source_fields(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "as_of": date.fromisoformat(str(record["as_of"])).isoformat(),
        "as_of_input": record["as_of"],
        "value": record.get("value"),
        "coverage_status": record["coverage"].get("status"),
        "source_ref": record["source_ref"],
        "source_authority": record["source_authority"],
        "observed_at": record["observed_at"],
        "provenance": record.get("provenance"),
        "expectation_id": record["expectation_id"],
    }


def primary_revision_view(history: list[dict[str, Any]], *, template: dict[str, Any]) -> dict[str, Any]:
    """Compare the latest two PRIMARY-source snapshots of one series (#1064).

    Additive companion to ``latest_revision_view`` (whose behaviour is unchanged):

    * every record is checked with ``validate_snapshot``; invalid records are
      excluded with a reason instead of raising;
    * only ``source_authority == "PRIMARY"`` records of the template's series are
      compared; SECONDARY / INTERNAL ones are counted as excluded;
    * duplicates collapse to one (records with the same ``as_of`` and value but
      different metadata keep the earliest ``observed_at``); two PRIMARY records
      of the series with the same ``as_of`` but a different value or coverage
      status make the view ``UNKNOWN`` with no comparison;
    * fewer than two PRIMARY records, or a missing value (coverage
      ``UNAVAILABLE``) on either side, is ``UNAVAILABLE`` (not confirmed) and
      distinct from a confirmed ``FLAT`` revision;
    * the source of the previous and latest records is kept.

    Raises ``ExpectationContractError`` only for invalid arguments.
    """
    if not isinstance(history, list):
        raise ExpectationContractError("history must be a list of snapshot records")
    if not isinstance(template, dict):
        raise ExpectationContractError("template must be a snapshot-like object")
    try:
        key = same_series_key(template)
    except KeyError as exc:
        raise ExpectationContractError(f"template is missing series field: {exc.args[0]}") from exc

    invalid: list[dict[str, Any]] = []
    non_primary = 0
    duplicates = 0
    by_as_of: dict[str, dict[str, dict[str, Any]]] = {}
    for index, raw in enumerate(history):
        if not isinstance(raw, dict):
            invalid.append({"index": index, "reason": "record is not an object"})
            continue
        try:
            record = validate_snapshot(raw)
            content = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        except (ExpectationContractError, TypeError, ValueError, OverflowError) as exc:
            invalid.append({"index": index, "reason": str(exc) or type(exc).__name__})
            continue
        if same_series_key(record) != key:
            continue
        if record["source_authority"] != "PRIMARY":
            non_primary += 1
            continue
        # validate_snapshot accepts any date.fromisoformat form (incl. basic "20261101" on 3.11+);
        # group and order on the normalised YYYY-MM-DD so mixed forms cannot reverse the order
        as_of = date.fromisoformat(str(record["as_of"])).isoformat()
        copies = by_as_of.setdefault(as_of, {})
        if content in copies:
            duplicates += 1
        else:
            copies[content] = record

    reasons: list[str] = []
    conflicts: list[str] = []
    series: list[dict[str, Any]] = []
    for as_of in sorted(by_as_of):
        copies = list(by_as_of[as_of].items())
        values = {(None if r.get("value") is None else float(r["value"]), r["coverage"].get("status")) for _, r in copies}
        if len(values) > 1:  # numeric comparison: 100 and 100.0 are the same value
            conflicts.append(as_of)
            continue
        # same value, different metadata (e.g. re-observed): keep the earliest observation, deterministically
        duplicates += len(copies) - 1
        series.append(min(copies, key=lambda item: (str(item[1]["observed_at"]), item[0]))[1])

    previous = latest = revision = None
    if conflicts:
        status = "UNKNOWN"
        reasons.append("conflicting PRIMARY values for the same as_of: " + ", ".join(conflicts))
    elif len(series) < 2:
        status = "UNAVAILABLE"
        latest = series[-1] if series else None
        reasons.append(f"{len(series)} PRIMARY record(s) in the series; at least 2 are needed to compare")
    else:
        previous, latest = series[-2], series[-1]
        if previous.get("value") is None or latest.get("value") is None:
            status = "UNAVAILABLE"
            reasons.append("previous or latest PRIMARY record has no value (coverage UNAVAILABLE)")
        else:
            revision = revision_delta(previous, latest)
            if revision["direction"] == "UNKNOWN":
                # both values exist but their difference is not a finite number (#1164):
                # "compared, result unknown" must not be reported as a confirmed comparison
                status = "UNKNOWN"
                reasons.append("the difference between previous and latest PRIMARY values cannot be computed as a finite number")
            else:
                status = "OK"

    return {
        "schema": PRIMARY_VIEW_SCHEMA,
        "status": status,
        "reasons": reasons,
        "series_key": list(key),
        "previous": None if previous is None else _source_fields(previous),
        "latest": None if latest is None else _source_fields(latest),
        "revision_since_previous": revision,
        "direction": revision["direction"] if revision else "UNKNOWN",
        "primary_observation_count": len(series),
        "excluded": {"non_primary": non_primary, "invalid": invalid, "duplicates_collapsed": duplicates},
    }
