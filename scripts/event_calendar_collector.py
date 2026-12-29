#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any

EVENT_KEYS = ("earnings", "economic", "policy", "market_calendar", "company")
WHEN_KEYS = ("date", "scheduled_at", "timestamp")

# #1644: optional top-level `period_end` (YYYY-MM-DD) of a source file = "this
# file was scoped to hold events up to this date". It is NOT a coverage claim and
# never changes `coverage` / `empty_confirmed` -- except for market_calendar,
# where it bounds the period a confirmed file covers (#1882, see load_source).
PERIOD_END_KEY = "period_end"
PERIOD_END_SOON_DAYS = 30
PERIOD_ENDED = "PERIOD_ENDED"
PERIOD_ENDING_SOON = "PERIOD_ENDING_SOON"
# #1882: the only category whose `coverage_confirmed` means "the whole period
# as_of..period_end is covered" instead of "as_of (that one day) is covered".
PERIOD_COVERAGE_CATEGORY = "market_calendar"


@dataclass(frozen=True)
class SourceSpec:
    category: str
    path: Path
    source: str


def _when(item: dict[str, Any]) -> str | None:
    for key in WHEN_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _title(item: dict[str, Any]) -> str | None:
    value = item.get("title") or item.get("name")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _event_key(category: str, item: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        category,
        (_when(item) or "")[:16],
        (_title(item) or "").casefold(),
        str(item.get("security_code") or item.get("company") or "").casefold(),
    )


def _normalize_item(category: str, item: Any, source_name: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    title = _title(item)
    when = _when(item)
    if not title or not when:
        return None
    result = dict(item)
    result.setdefault("category", category)
    result.setdefault("source", source_name)
    return result


def load_source(spec: SourceSpec, *, as_of: str) -> tuple[list[dict[str, Any]], bool, str | None]:
    """Return events, coverage-confirmed flag and error.

    A source is complete only when it explicitly confirms coverage for the
    requested as_of date, with no malformed events. market_calendar alone
    confirms the period as_of..period_end instead (#1882). Missing, unverified or
    mismatched inputs never become an empty confirmed calendar.
    """
    if not spec.path.is_file():
        return [], False, "source file missing"
    try:
        raw = json.loads(spec.path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [], False, f"source read failed: {exc}"
    if not isinstance(raw, dict):
        return [], False, "source payload must be an object"
    values = raw.get("events")
    if not isinstance(values, list):
        return [], False, "source events must be an array"
    events = [event for value in values if (event := _normalize_item(spec.category, value, spec.source))]
    malformed = len(values) - len(events)
    errors = []
    if malformed:
        errors.append(f"ignored {malformed} malformed event(s)")
    source_as_of = raw.get("as_of")
    confirmed = raw.get("coverage_confirmed") is True and malformed == 0
    if spec.category == PERIOD_COVERAGE_CATEGORY:
        # #1882 (#1247 D6 option C): market_calendar is fixed a year ahead, so a
        # confirmed file declares coverage of the whole period as_of..period_end
        # ("what has been announced"), not of one day. Same-day is not required,
        # but period_end is: missing/unparseable period_end, missing/invalid
        # as_of, a future as_of or a passed period_end never become complete.
        complete = confirmed and _covers_period(source_as_of, raw.get(PERIOD_END_KEY), as_of)
        if confirmed and _parse_period_end(raw.get(PERIOD_END_KEY)) is None:
            # #1884 (Rei PR #1883 P3-1): say why a confirmed file stays incomplete.
            errors.append("market_calendar coverage needs a valid period_end")
    else:
        complete = confirmed and source_as_of == as_of
    if source_as_of != as_of and not complete:
        errors.append("source as_of does not match requested calendar date")
    error = "; ".join(errors) if errors else None
    return events, complete, error


def _covers_period(source_as_of: Any, period_end: Any, requested: str) -> bool:
    """True only when source as_of <= requested date <= period_end (all YYYY-MM-DD)."""
    start = _parse_period_end(source_as_of)
    end = _parse_period_end(period_end)
    today = _parse_period_end(requested)
    if start is None or end is None or today is None:
        return False
    return start <= today <= end


def _parse_period_end(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    # Only the plain YYYY-MM-DD form (e.g. not "2027-3-31" or "20270331").
    return parsed if parsed.isoformat() == value else None


def read_period_end(spec: SourceSpec) -> tuple[str | None, str | None]:
    """Return the source file's declared period_end and, when unusable, why.

    A missing key is simply unknown (``None`` with no problem). A present but
    malformed value is also ``None`` and the reason is reported; it never raises.
    """
    try:
        raw = json.loads(spec.path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None
    if not isinstance(raw, dict) or PERIOD_END_KEY not in raw:
        return None, None
    value = raw[PERIOD_END_KEY]
    parsed = _parse_period_end(value)
    if parsed is None:
        return None, f"period_end must be a YYYY-MM-DD date string (got {value!r})"
    return parsed.isoformat(), None


def period_end_by_category(diagnostics: list[dict[str, Any]]) -> dict[str, str | None]:
    """Earliest period_end per category; unknown (None) if any source lacks one."""
    result: dict[str, str | None] = {}
    for key in EVENT_KEYS:
        values = [item.get("period_end") for item in diagnostics if item.get("category") == key]
        if not values or any(value is None for value in values):
            result[key] = None
        else:
            result[key] = min(values)
    return result


def period_end_warnings(by_category: dict[str, str | None], *, as_of: str) -> list[dict[str, Any]]:
    today = _parse_period_end(as_of)
    if today is None:
        return []
    warnings: list[dict[str, Any]] = []
    for key in EVENT_KEYS:
        value = by_category.get(key)
        if value is None:
            continue
        days_left = (date.fromisoformat(value) - today).days
        if days_left < 0:
            warnings.append({"category": key, "kind": PERIOD_ENDED, "period_end": value})
        elif days_left <= PERIOD_END_SOON_DAYS:
            warnings.append({
                "category": key,
                "kind": PERIOD_ENDING_SOON,
                "period_end": value,
                "days_left": days_left,
            })
    return warnings


def collect(specs: list[SourceSpec], *, as_of: str) -> dict[str, Any]:
    events: dict[str, list[dict[str, Any]]] = {key: [] for key in EVENT_KEYS}
    coverage = {key: False for key in EVENT_KEYS}
    diagnostics: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    malformed_categories: set[str] = set()

    for spec in specs:
        if spec.category not in EVENT_KEYS:
            raise ValueError(f"unknown event category: {spec.category}")
        source_events, complete, error = load_source(spec, as_of=as_of)
        if error:
            malformed_categories.add(spec.category)
        coverage[spec.category] = coverage[spec.category] or complete
        accepted = 0
        for item in source_events:
            key = _event_key(spec.category, item)
            if key in seen:
                continue
            seen.add(key)
            events[spec.category].append(item)
            accepted += 1
        period_end, period_end_error = read_period_end(spec)
        diagnostics.append({
            "category": spec.category,
            "source": spec.source,
            "path": str(spec.path),
            "coverage_confirmed": complete,
            "accepted": accepted,
            "error": error,
            "period_end": period_end,
            "period_end_error": period_end_error,
        })

    for category in malformed_categories:
        coverage[category] = False

    for key in EVENT_KEYS:
        events[key].sort(key=lambda item: (_when(item) or "", _title(item) or ""))

    total = sum(len(values) for values in events.values())
    all_covered = all(coverage.values())
    payload: dict[str, Any] = {
        "as_of": as_of,
        "source": "deterministic repository event aggregation",
        "coverage": coverage,
        "events": events,
        "collector_diagnostics": diagnostics,
    }
    by_category = period_end_by_category(diagnostics)
    payload["period_end_by_category"] = by_category
    payload["period_end_warnings"] = period_end_warnings(by_category, as_of=as_of)
    if total == 0 and all_covered:
        payload["empty_confirmed"] = True
    return payload


def parse_source(value: str) -> SourceSpec:
    # CATEGORY=PATH[|SOURCE_NAME]
    if "=" not in value:
        raise argparse.ArgumentTypeError("source must be CATEGORY=PATH[|SOURCE_NAME]")
    category, rest = value.split("=", 1)
    if "|" in rest:
        path, source = rest.split("|", 1)
    else:
        path, source = rest, Path(rest).stem
    category = category.strip()
    if category not in EVENT_KEYS:
        raise argparse.ArgumentTypeError(f"category must be one of: {', '.join(EVENT_KEYS)}")
    return SourceSpec(category, Path(path.strip()), source.strip())


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate reviewed/official event inputs into canonical calendar.json")
    parser.add_argument("--source", action="append", type=parse_source, default=[], help="CATEGORY=PATH[|SOURCE_NAME]")
    parser.add_argument("--as-of", default=date.today().isoformat())
    parser.add_argument("--output", type=Path, default=Path("data/events/calendar.json"))
    args = parser.parse_args()

    datetime.strptime(args.as_of, "%Y-%m-%d")
    payload = collect(args.source, as_of=args.as_of)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Event calendar: {args.output}")
    print("Coverage:", payload["coverage"])
    print("Events:", sum(len(v) for v in payload["events"].values()))


if __name__ == "__main__":
    main()
