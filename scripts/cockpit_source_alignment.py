#!/usr/bin/env python3
"""Read-only explanation of base-date alignment across Morning sources (Issue #1070).

The Morning Dataset carries one ``source_status`` row per source (market,
portfolio, events ...), each with its own ``as_of`` and freshness ``status``.
This module explains, for the morning decision view, which sources share the
dataset's base date, which lag behind it and by how many calendar days, and
which cannot be compared at all.

Contract:
- Input is the existing Morning Dataset contract: ``{"as_of": "YYYY-MM-DD",
  "source_status": [{"name", "as_of", "status", "reason", ...}]}`` with
  ``status`` in ``scripts.morning_dataset.schema.STATUS_VALUES``. An invalid
  dataset ``as_of`` or a non-array ``source_status`` makes the whole result
  ``UNKNOWN``.
- A source is comparable only when its status is ``OK`` and its own ``as_of``
  is a valid date (``YYYY-MM-DD``) or offset-aware datetime (converted to the
  JST date, UTC+9, no DST) that is not after the dataset date. Anything else is
  not comparable and carries the reason: an unverified source is never OK.
- Sources are not required to share one date. Different dates are explained as
  date groups with the calendar-day lag behind the dataset date. Trading days
  are not inferred, and no lag threshold or judgement is defined.
- A datetime that cannot be converted to the JST date (e.g.
  ``9999-12-31T23:59:59Z``) is ``AS_OF_OUT_OF_RANGE`` and not comparable.
- Duplicate source names are checked before anything else: differing rows
  under one name, including a valid row next to an invalid one, are
  ``SOURCE_CONFLICT``. A named row whose ``status`` is not a supported string
  is reported and its source is ``NOT_COMPARABLE`` (``SOURCE_ROW_INVALID``); it
  is never dropped in a way that lets a same-name row look clean.
- An empty source set (no named source rows at all) is ``UNKNOWN`` with
  ``SOURCES_MISSING``: missing sources are never reported as OK.
- Display-only context: no trade threshold, label or signal.
- Pure function: no fetch, no file IO, inputs are not mutated.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping

from scripts.morning_dataset.schema import STATUS_VALUES

JST = timezone(timedelta(hours=9))

RESULT_OK = "OK"
RESULT_PARTIAL = "PARTIAL"
RESULT_UNKNOWN = "UNKNOWN"

# Overall alignment.
ALIGNED = "ALIGNED"
MIXED_DATES = "MIXED_DATES"
NONE_COMPARABLE = "NONE_COMPARABLE"

# Per-source alignment.
SAME_DAY = "SAME_DAY"
BEHIND = "BEHIND"
NOT_COMPARABLE = "NOT_COMPARABLE"

# Reasons.
DATASET_AS_OF_INVALID = "DATASET_AS_OF_INVALID"
SOURCE_STATUS_INVALID = "SOURCE_STATUS_INVALID"
SOURCE_ROW_INVALID = "SOURCE_ROW_INVALID"
SOURCE_CONFLICT = "SOURCE_CONFLICT"
STATUS_NOT_OK = "STATUS_NOT_OK"
AS_OF_MISSING = "AS_OF_MISSING"
AS_OF_INVALID = "AS_OF_INVALID"
AS_OF_TIMEZONE_UNKNOWN = "AS_OF_TIMEZONE_UNKNOWN"
AS_OF_AFTER_DATASET = "AS_OF_AFTER_DATASET"
AS_OF_OUT_OF_RANGE = "AS_OF_OUT_OF_RANGE"
SOURCES_MISSING = "SOURCES_MISSING"

DISCLAIMER = "ソースごとの基準日の違いは表示用の説明であり、売買判断の基準ではありません"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _source_date(value: Any) -> tuple[date | None, str | None, bool]:
    """Return (jst_date, problem, converted_from_datetime)."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return None, AS_OF_MISSING, False
    if not isinstance(value, str):
        return None, AS_OF_INVALID, False
    text = value.strip()
    day = _strict_date(text)
    if day is not None:
        return day, None, False
    if "T" not in text and " " not in text:
        return None, AS_OF_INVALID, False
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, AS_OF_INVALID, False
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None, AS_OF_TIMEZONE_UNKNOWN, False
    try:
        return parsed.astimezone(JST).date(), None, True
    except (OverflowError, ValueError):
        # Cannot be placed on the JST calendar (year-9999 / year-1 edges).
        return None, AS_OF_OUT_OF_RANGE, False


def _row_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(repr(row.get(field)) for field in ("as_of", "status", "reason", "source_reference", "source"))


def _assess(row: Mapping[str, Any], dataset_day: date) -> dict[str, Any]:
    name = row["name"]
    status = row.get("status")
    entry: dict[str, Any] = {
        "name": name,
        "status": status,
        "as_of": row.get("as_of"),
        "reason": row.get("reason"),
    }
    reasons: list[str] = []
    if status != "OK":
        reasons.append(STATUS_NOT_OK)
    day, problem, converted = _source_date(row.get("as_of"))
    if problem:
        reasons.append(problem)
    elif day is not None and day > dataset_day:
        reasons.append(AS_OF_AFTER_DATASET)
    if converted:
        entry["datetime_converted_to_jst"] = True
    entry["base_date"] = day.isoformat() if day is not None else None

    if reasons or day is None:
        entry.update({"alignment": NOT_COMPARABLE, "lag_days": None, "not_comparable_reasons": reasons or [AS_OF_INVALID]})
        return entry
    lag = (dataset_day - day).days
    entry.update({"alignment": SAME_DAY if lag == 0 else BEHIND, "lag_days": lag})
    return entry


def explain_source_alignment(dataset: Any) -> dict[str, Any]:
    """Explain how each Morning source's base date relates to the dataset date."""

    result: dict[str, Any] = {"display_only": True, "disclaimer": DISCLAIMER}
    problems: list[dict[str, Any]] = []
    dataset_day = _strict_date(dataset.get("as_of")) if isinstance(dataset, Mapping) else None
    rows = dataset.get("source_status") if isinstance(dataset, Mapping) else None
    result["dataset_as_of"] = dataset_day.isoformat() if dataset_day else None
    if dataset_day is None:
        problems.append({"problem": DATASET_AS_OF_INVALID, "detail": "dataset as_of must be YYYY-MM-DD"})
    if not isinstance(rows, (list, tuple)):
        problems.append({"problem": SOURCE_STATUS_INVALID, "detail": "source_status must be an array"})
    if problems or dataset_day is None or not isinstance(rows, (list, tuple)):
        result.update(
            {
                "result_status": RESULT_UNKNOWN,
                "alignment": None,
                "problems": problems,
                "sources": [],
                "date_groups": [],
                "comparable_sources": [],
                "not_comparable_sources": [],
            }
        )
        return result

    by_name: dict[str, list[Mapping[str, Any]]] = {}
    invalid_names: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            problems.append({"index": index, "problem": SOURCE_ROW_INVALID, "detail": "row must be an object"})
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            problems.append({"index": index, "problem": SOURCE_ROW_INVALID, "detail": "name is required"})
            continue
        status = row.get("status")
        if not isinstance(status, str) or status not in STATUS_VALUES:
            problems.append(
                {
                    "index": index,
                    "problem": SOURCE_ROW_INVALID,
                    "name": name,
                    "detail": f"unsupported status: {status!r}; allowed={sorted(STATUS_VALUES)}",
                }
            )
            # Keep the row under its name so a same-name valid row is a conflict.
            invalid_names.add(name)
        by_name.setdefault(name, []).append(row)

    entries: list[dict[str, Any]] = []
    for name in sorted(by_name):
        group = by_name[name]
        conflict = len({_row_key(row) for row in group}) > 1
        if conflict or name in invalid_names:
            entries.append(
                {
                    "name": name,
                    "status": None,
                    "as_of": None,
                    "reason": None,
                    "base_date": None,
                    "alignment": NOT_COMPARABLE,
                    "lag_days": None,
                    "not_comparable_reasons": [SOURCE_CONFLICT if conflict else SOURCE_ROW_INVALID],
                }
            )
            continue
        entries.append(_assess(group[0], dataset_day))

    if not entries:
        problems.append({"problem": SOURCES_MISSING, "detail": "no named source rows"})
        result.update(
            {
                "result_status": RESULT_UNKNOWN,
                "alignment": NONE_COMPARABLE,
                "problems": problems,
                "sources": [],
                "date_groups": [],
                "comparable_sources": [],
                "not_comparable_sources": [],
            }
        )
        return result

    comparable = [entry for entry in entries if entry["alignment"] != NOT_COMPARABLE]
    groups: dict[str, list[str]] = {}
    for entry in comparable:
        groups.setdefault(entry["base_date"], []).append(entry["name"])
    date_groups = [
        {
            "base_date": day,
            "lag_days": (dataset_day - date.fromisoformat(day)).days,
            "sources": sorted(names),
        }
        for day, names in sorted(groups.items(), reverse=True)
    ]
    if not comparable:
        alignment = NONE_COMPARABLE
    elif len(groups) == 1:
        alignment = ALIGNED
    else:
        alignment = MIXED_DATES

    not_comparable = [entry["name"] for entry in entries if entry["alignment"] == NOT_COMPARABLE]
    result.update(
        {
            "result_status": RESULT_PARTIAL if (problems or not_comparable) else RESULT_OK,
            "alignment": alignment,
            "problems": problems,
            "sources": entries,
            "date_groups": date_groups,
            "comparable_sources": sorted(entry["name"] for entry in comparable),
            "not_comparable_sources": sorted(not_comparable),
        }
    )
    return result


__all__ = ["explain_source_alignment"]
