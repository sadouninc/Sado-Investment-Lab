"""Read-only investment-utility metrics U1-U5 (#1207 M3, #1211).

Implements layer 1A of ``docs/process/dev-metrics.md`` (dev-metrics-v1) for
the *public* part of the repository and prints a ``dev_metrics_v1`` JSON
document:

* **U1** - state of the eight Morning sources, re-classified per source
  contract as CURRENT / STALE / PARTIAL / MISSING / UNKNOWN.  A provider's
  ``OK`` is not taken as CURRENT: the observation date is re-checked against
  the source's freshness limit (calendar days, or the previous Japanese market
  business day for market data).  The dataset's ``generated_at`` is reported
  separately from each source's observation date.
* **U2** - coverage of the public holdings (credit positions in
  ``data/portfolio/margin-positions.json``) for earnings schedule, margin
  repayment deadline and earnings revision, item by item, with numerator,
  denominator, observation date and evidence file.  "Confirmed none" and
  "unconfirmed" are kept apart; values that need the private canonical data
  are UNKNOWN.  The combined rate is shown only when all three items were
  measured (``measured_items`` says how many were).  Earnings events count as
  scheduled only with status CONFIRMED / SCHEDULED.
* **U3** - pages that show stale data without showing its age, checked by
  static inspection of a generated site directory (``--site-dir``) against a
  fixed page list.  Archives are not in the list.
* **U4** - evidence state of the morning candidates (fresh-evidence rate,
  previous-day diff, confirmed-zero vs UNKNOWN).  Candidate count growth is
  never reported as an outcome.
* **U5** - advance detection of deadlines / events for the public holdings
  (when it became known vs the deadline) and known targets with no detection.
  ``lead_days`` is set only from a first-known time (``known_by_basis``); a
  margin deadline seen only in today's projection has ``lead_days: null`` and
  its days left in ``days_to_deadline``.

Contract points kept here:

* **Read-only.**  Files are only opened for reading; nothing is written except
  the JSON document to stdout or ``--output``.  No network access.
* **UNKNOWN is never 0 or normal.**  Missing, malformed, future-dated or
  undated inputs are reported as UNKNOWN with a reason.
* **Public range only.**  No individual trade, quantity, price, amount or P/L
  is copied into the output; holdings are identified by security code only.

Usage::

    python -m scripts.dev_metrics_utility --date 2026-12-01 [--output PATH]
        [--root REPO_ROOT] [--site-dir GENERATED_SITE_DIR]
        [--status provisional|final] [--now ISO8601]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from scripts.japan_market_calendar import is_japan_market_business_day

SCHEMA = "dev_metrics_v1"
SCHEMA_VERSION = 1
JST = ZoneInfo("Asia/Tokyo")
NEW_YORK = ZoneInfo("America/New_York")

MEASURED = "MEASURED"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"

CURRENT = "CURRENT"
STALE = "STALE"
PARTIAL = "PARTIAL"
MISSING = "MISSING"
SOURCE_STATES = (CURRENT, STALE, PARTIAL, MISSING, UNKNOWN)
REPORTED_STATES = frozenset({"OK", "PARTIAL", "STALE", "MISSING"})

MORNING_DATASET = Path("data/generated/public/morning-dataset.json")
MORNING_DATASET_PERSISTED = Path("data/generated/diagnostics/openai/optimized-morning-dataset.json")
MARGIN_POSITIONS = Path("data/portfolio/margin-positions.json")
EARNINGS_EVENTS = Path("data/events/sources/earnings.json")
EARNINGS_CHANGE = Path("data/candidates/earnings-change.json")
MORNING_REPORTS = Path("05_Daily_Reports/Morning")

# The eight Morning sources, in registry order (scripts/morning_dataset/providers).
SOURCE_ORDER = (
    "market",
    "portfolio",
    "capital",
    "candidates",
    "investor_dna",
    "events",
    "watchlist",
    "sector_rotation",
)

# Freshness contract per source, mirrored from each provider:
#   int  -> calendar-day limit (``max_age_days`` of the provider)
#   None -> the contract defines no freshness threshold (investor_dna)
#   "market_indices" / "previous_business_day" -> business-day rules below
SOURCE_FRESHNESS: dict[str, int | str | None] = {
    "market": "market_indices",
    "portfolio": 3,
    "capital": 3,
    "candidates": 3,
    "investor_dna": None,
    "events": 1,
    "watchlist": 3,
    "sector_rotation": "previous_business_day",
}

# Public margin projection: CURRENT for up to 7 days after observation (#795 card).
MARGIN_MAX_AGE_DAYS = 7
# A non-Japanese index older than the previous weekday may be a foreign holiday;
# beyond this many calendar days it is STALE regardless.
FOREIGN_INDEX_HARD_LIMIT_DAYS = 4
# Candidate evidence older than this is not "latest" (candidate provider limit
# is 3 days for the snapshot; research evidence uses the same horizon here).
CANDIDATE_EVIDENCE_MAX_AGE_DAYS = 3
CANDIDATE_STALE_STATES = frozenset({"STALE", "NOT_STARTED", "UNKNOWN", "MISSING"})
# Earnings events count as "scheduled" only with one of these statuses.  Any
# other value (TENTATIVE, CANCELLED, unknown strings, missing) is left on the
# unconfirmed side for both U2 and U5 (#1216).
EARNINGS_COUNTED_STATUSES = frozenset({"CONFIRMED", "SCHEDULED"})
# U2 combines this many coverage items; the combined rate is shown only when
# every item was measured (#1216).
U2_ITEM_KEYS = ("margin_deadline", "earnings_schedule", "earnings_revision")

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REPORT_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
_PAGE_DATE = re.compile(r"(20\d{2})\s*(?:-|/|年)\s*(\d{1,2})\s*(?:-|/|月)\s*(\d{1,2})")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant: {name}")


def load_json(path: Path) -> tuple[Any, str | None]:
    """Return ``(data, problem)``; strict JSON (NaN/Infinity rejected)."""
    if not path.is_file():
        return None, "file does not exist"
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant), None
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return None, f"unreadable JSON: {exc.__class__.__name__}"


def parse_day(value: Any, tz: ZoneInfo = JST) -> date | None:
    """Parse ``YYYY-MM-DD`` or a timezone-aware ISO timestamp into a date in ``tz``.

    A timestamp without a timezone is ambiguous and returns ``None``.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if _ISO_DATE.match(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(tz).date()


def previous_jp_business_day(day: date) -> date:
    candidate = day - timedelta(days=1)
    while not is_japan_market_business_day(candidate):
        candidate -= timedelta(days=1)
    return candidate


def previous_weekday(day: date) -> date:
    candidate = day - timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def unknown(reason: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"status": UNKNOWN, "reason": reason}
    out.update(extra)
    return out


@dataclass
class SourceRecord:
    id: str
    path: str
    as_of: str | None
    coverage: str
    note: str

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "path": self.path, "as_of": self.as_of, "coverage": self.coverage, "note": self.note}


# --------------------------------------------------------------------------
# U1 - Morning sources
# --------------------------------------------------------------------------


def resolve_morning_dataset(root: Path) -> Path | None:
    """Same precedence as ``.github/pages/build_morning_dataset.py``."""
    for candidate in (MORNING_DATASET, MORNING_DATASET_PERSISTED):
        if (root / candidate).is_file():
            return candidate
    return None


def _index_region(entry: Mapping[str, Any]) -> str:
    symbol = str(entry.get("symbol") or "")
    if symbol.endswith(".T") or symbol in {"^N225", "^TOPX"}:
        return "JP"
    return "FOREIGN"


def classify_market(section: Any, target: date) -> tuple[str, str, str | None, list[dict[str, Any]]]:
    """Per-index business-day freshness.  Returns (state, reason, oldest, rows)."""
    indices = section.get("indices") if isinstance(section, Mapping) else None
    if not isinstance(indices, Mapping) or not indices:
        return UNKNOWN, "market indices are absent; observation dates cannot be checked", None, []
    jp_expected = previous_jp_business_day(target)
    foreign_expected = previous_weekday(target)
    rows: list[dict[str, Any]] = []
    for key in sorted(indices):
        entry = indices[key]
        if not isinstance(entry, Mapping):
            rows.append({"index": key, "state": UNKNOWN, "observed": None, "reason": "index entry is not an object"})
            continue
        region = _index_region(entry)
        observed = parse_day(entry.get("as_of"), JST if region == "JP" else NEW_YORK)
        if observed is None:
            rows.append({"index": key, "state": UNKNOWN, "observed": None, "reason": "observation time missing or has no timezone"})
            continue
        row = {"index": key, "observed": observed.isoformat(), "region": region}
        if observed > target:
            row.update(state=UNKNOWN, reason="observation date is after the target date")
        elif region == "JP":
            if observed < jp_expected:
                row.update(state=STALE, reason=f"expected close of {jp_expected.isoformat()} (previous JP business day)")
            else:
                row.update(state=CURRENT)
        else:
            if observed >= foreign_expected:
                row.update(state=CURRENT)
            elif (target - observed).days > FOREIGN_INDEX_HARD_LIMIT_DAYS:
                row.update(state=STALE, reason=f"older than {FOREIGN_INDEX_HARD_LIMIT_DAYS} calendar days")
            else:
                row.update(state=UNKNOWN, reason="older than the previous weekday; foreign holiday calendar not available")
        rows.append(row)
    states = [row["state"] for row in rows]
    observed_days = [row["observed"] for row in rows if row.get("observed")]
    oldest = min(observed_days) if observed_days else None
    stale = [row["index"] for row in rows if row["state"] == STALE]
    unknown_rows = [row["index"] for row in rows if row["state"] == UNKNOWN]
    if stale and len(stale) == len(rows):
        return STALE, "all indices are older than the business-day contract", oldest, rows
    if stale:
        return PARTIAL, "stale indices: " + ", ".join(stale), oldest, rows
    if unknown_rows:
        return UNKNOWN, "freshness not verifiable for: " + ", ".join(unknown_rows), oldest, rows
    if all(state == CURRENT for state in states):
        return CURRENT, "", oldest, rows
    return UNKNOWN, "unclassified index state", oldest, rows


def classify_source(name: str, row: Mapping[str, Any] | None, dataset: Mapping[str, Any], target: date) -> dict[str, Any]:
    """Re-classify one Morning source.  The result is never better than reported."""
    if row is None:
        return {"source": name, "state": MISSING, "reported": None, "observed": None,
                "reason": "source row absent from the Morning dataset"}
    reported = row.get("status")
    reported_reason = row.get("reason")
    out: dict[str, Any] = {"source": name, "reported": reported, "observed": None}
    if reported not in REPORTED_STATES:
        out.update(state=UNKNOWN, reason=f"reported status {reported!r} is not part of the provider contract")
        return out
    if reported == "MISSING":
        out.update(state=MISSING, reason=reported_reason or "reported MISSING")
        return out

    policy = SOURCE_FRESHNESS[name]
    if policy == "market_indices":
        state, reason, oldest, rows = classify_market(dataset.get("market"), target)
        out["observed"] = oldest
        out["indices"] = rows
        if reported == "STALE" and state in (CURRENT, PARTIAL, UNKNOWN):
            state, reason = STALE, reported_reason or "reported STALE"
        elif reported == "PARTIAL" and state == CURRENT:
            state, reason = PARTIAL, reported_reason or "reported PARTIAL"
        out.update(state=state, reason=reason or None)
        return out

    observed = parse_day(row.get("as_of"))
    out["observed"] = observed.isoformat() if observed else None
    if observed is None:
        if reported == "STALE":
            out.update(state=STALE, reason=reported_reason or "reported STALE")
        else:
            out.update(state=UNKNOWN, reason="observation date missing, malformed or without timezone")
        return out
    if observed > target:
        out.update(state=UNKNOWN, reason="observation date is after the target date")
        return out

    if policy == "previous_business_day":
        expected = previous_jp_business_day(target)
        if observed < expected:
            out.update(state=STALE, reason=f"expected {expected.isoformat()} (previous JP business day)")
            return out
    elif policy is None:
        if reported == "STALE":
            out.update(state=STALE, reason=reported_reason or "reported STALE")
        else:
            age = (target - observed).days
            out.update(state=UNKNOWN, reason=f"source contract defines no freshness limit; reported {reported}, observation {age} days old")
        return out
    else:
        age = (target - observed).days
        if age > int(policy):
            note = f"{age} days old (limit {policy})"
            if reported != "STALE":
                note += f"; reported {reported}"
            out.update(state=STALE, reason=note)
            return out

    if reported == "OK":
        out.update(state=CURRENT, reason=None)
    else:
        out.update(state=reported, reason=reported_reason or f"reported {reported}")
    return out


def metric_u1(root: Path, target: date) -> tuple[dict[str, Any], list[SourceRecord]]:
    rel = resolve_morning_dataset(root)
    if rel is None:
        return unknown("Morning dataset not found"), [SourceRecord("morning_dataset", str(MORNING_DATASET), None, "unknown", "missing")]
    data, problem = load_json(root / rel)
    if problem or not isinstance(data, Mapping):
        return unknown(f"Morning dataset unreadable: {problem or 'not an object'}"), [
            SourceRecord("morning_dataset", str(rel), None, "unknown", problem or "not an object")]
    dataset_as_of = data.get("as_of")
    record = SourceRecord("morning_dataset", str(rel), dataset_as_of if isinstance(dataset_as_of, str) else None,
                          "complete", f"generated_at={data.get('generated_at')}")
    if parse_day(dataset_as_of) != target:
        record.coverage = "unknown"
        return unknown(f"Morning dataset as_of {dataset_as_of!r} is not the target date; that morning's run is not observable here",
                       evidence=[str(rel)]), [record]
    rows = data.get("source_status")
    if not isinstance(rows, list):
        record.coverage = "unknown"
        return unknown("source_status is absent", evidence=[str(rel)]), [record]
    by_name: dict[str, Mapping[str, Any]] = {}
    extra: list[str] = []
    for row in rows:
        if isinstance(row, Mapping) and isinstance(row.get("name"), str):
            if row["name"] in SOURCE_FRESHNESS:
                by_name.setdefault(row["name"], row)
            else:
                extra.append(row["name"])
    results = [classify_source(name, by_name.get(name), data, target) for name in SOURCE_ORDER]
    breakdown = {state: sum(1 for item in results if item["state"] == state) for state in SOURCE_STATES}
    reported_ok_not_current = [item["source"] for item in results if item.get("reported") == "OK" and item["state"] != CURRENT]
    metric = {
        "status": MEASURED,
        "value": breakdown[CURRENT],
        "numerator": breakdown[CURRENT],
        "denominator": len(SOURCE_ORDER),
        "breakdown": breakdown,
        "dataset": {"as_of": dataset_as_of, "generated_at": data.get("generated_at")},
        "sources": results,
        "reported_ok_but_not_current": reported_ok_not_current,
        "evidence": [str(rel)],
    }
    if extra:
        metric["ignored_sources"] = sorted(extra)
    return metric, [record]


# --------------------------------------------------------------------------
# Holdings (denominator for U2 / U5)
# --------------------------------------------------------------------------


@dataclass
class Holdings:
    codes: list[str]
    deadlines: dict[str, list[date | None]]
    observed: date | None
    problem: str | None


def load_holdings(root: Path, target: date) -> Holdings:
    data, problem = load_json(root / MARGIN_POSITIONS)
    if problem:
        return Holdings([], {}, None, f"{MARGIN_POSITIONS}: {problem}")
    if not isinstance(data, Mapping) or not isinstance(data.get("positions"), list):
        return Holdings([], {}, None, f"{MARGIN_POSITIONS}: positions list absent")
    observed = parse_day(data.get("observed_at"))
    if observed is None:
        return Holdings([], {}, None, f"{MARGIN_POSITIONS}: observed_at missing or without timezone")
    if observed > target:
        return Holdings([], {}, None, f"{MARGIN_POSITIONS}: observed_at is after the target date")
    deadlines: dict[str, list[date | None]] = {}
    for position in data["positions"]:
        if not isinstance(position, Mapping):
            continue
        code = position.get("security_code")
        if not isinstance(code, str) or not code.strip():
            continue
        raw = position.get("repayment_deadline")
        deadlines.setdefault(code.strip(), []).append(
            date.fromisoformat(raw) if isinstance(raw, str) and _ISO_DATE.match(raw) and _valid_iso(raw) else None)
    if not deadlines:
        return Holdings([], {}, observed, f"{MARGIN_POSITIONS}: no position carries a security code")
    return Holdings(sorted(deadlines), deadlines, observed, None)


def _valid_iso(text: str) -> bool:
    try:
        date.fromisoformat(text)
        return True
    except ValueError:
        return False


def _earnings_events(root: Path, target: date) -> tuple[dict[str, list[dict[str, Any]]], date | None, bool, str | None]:
    """Return (events by code, source as_of, coverage confirmed for target, problem)."""
    data, problem = load_json(root / EARNINGS_EVENTS)
    if problem:
        return {}, None, False, problem
    if not isinstance(data, Mapping) or not isinstance(data.get("events"), list):
        return {}, None, False, "events list absent"
    as_of = parse_day(data.get("as_of"))
    confirmed = data.get("coverage_confirmed") is True and as_of == target
    by_code: dict[str, list[dict[str, Any]]] = {}
    for event in data["events"]:
        if not isinstance(event, Mapping):
            continue
        code = event.get("security_code")
        when = parse_day(event.get("date")) or parse_day(event.get("scheduled_at"))
        if not isinstance(code, str) or when is None:
            continue
        by_code.setdefault(code, []).append({
            "date": when,
            "known_at": event.get("source_checked_at") if isinstance(event.get("source_checked_at"), str) else None,
            "status": event.get("status"),
            "counted": isinstance(event.get("status"), str) and event["status"] in EARNINGS_COUNTED_STATUSES,
        })
    return by_code, as_of, confirmed, None


def _status_label(value: Any) -> str:
    return value if isinstance(value, str) else repr(value)


def _earnings_revisions(root: Path) -> tuple[set[str], date | None, str | None]:
    data, problem = load_json(root / EARNINGS_CHANGE)
    if problem:
        return set(), None, problem
    if not isinstance(data, Mapping) or not isinstance(data.get("candidates"), list):
        return set(), None, "candidates list absent"
    updated = parse_day(data.get("updated_at"))
    codes = {item["security_code"] for item in data["candidates"]
             if isinstance(item, Mapping) and isinstance(item.get("security_code"), str)}
    return codes, updated, None


# --------------------------------------------------------------------------
# U2 - holdings information coverage
# --------------------------------------------------------------------------


def metric_u2(root: Path, target: date, holdings: Holdings) -> tuple[dict[str, Any], list[SourceRecord]]:
    records = [SourceRecord("margin_positions", str(MARGIN_POSITIONS),
                            holdings.observed.isoformat() if holdings.observed else None,
                            "unknown" if holdings.problem else "complete", holdings.problem or "public projection")]
    if holdings.problem:
        return unknown(f"public holdings denominator unavailable: {holdings.problem}"), records
    codes = holdings.codes
    denominator = len(codes)
    margin_age = (target - holdings.observed).days if holdings.observed else None
    margin_fresh = margin_age is not None and margin_age <= MARGIN_MAX_AGE_DAYS
    items: dict[str, dict[str, Any]] = {}

    # Margin repayment deadline: only credit positions are the denominator.
    if not margin_fresh:
        items["margin_deadline"] = unknown(
            f"margin projection observed {margin_age} days ago (limit {MARGIN_MAX_AGE_DAYS})",
            denominator=denominator, observed=holdings.observed.isoformat() if holdings.observed else None,
            evidence=[str(MARGIN_POSITIONS)])
    else:
        covered = [code for code in codes if all(day is not None for day in holdings.deadlines[code])]
        missing = [code for code in codes if code not in covered]
        items["margin_deadline"] = {
            "status": MEASURED, "numerator": len(covered), "denominator": denominator,
            "value": ratio(len(covered), denominator), "confirmed_present": len(covered),
            "confirmed_none": 0, "unconfirmed": len(missing), "unconfirmed_codes": missing,
            "observed": holdings.observed.isoformat(), "evidence": [str(MARGIN_POSITIONS)],
        }

    # Earnings schedule.
    events, events_as_of, events_confirmed, events_problem = _earnings_events(root, target)
    records.append(SourceRecord("earnings_events", str(EARNINGS_EVENTS),
                                events_as_of.isoformat() if events_as_of else None,
                                "complete" if events_confirmed else ("unknown" if events_problem else "partial"),
                                events_problem or ("coverage_confirmed for target" if events_confirmed else "coverage not confirmed")))
    if events_problem or events_as_of is None:
        items["earnings_schedule"] = unknown(f"earnings source unavailable: {events_problem or 'as_of missing'}",
                                             denominator=denominator, evidence=[str(EARNINGS_EVENTS)])
    elif events_as_of > target:
        items["earnings_schedule"] = unknown("earnings source as_of is after the target date",
                                             denominator=denominator, evidence=[str(EARNINGS_EVENTS)])
    else:
        upcoming = {code: [ev for ev in events.get(code, []) if ev["date"] >= target] for code in codes}
        present = [code for code in codes if any(ev["counted"] for ev in upcoming[code])]
        # An upcoming event whose status is not CONFIRMED/SCHEDULED is neither
        # "scheduled" nor a confirmed "no event": it stays unconfirmed even when
        # the source claims full coverage.
        status_unconfirmed = [code for code in codes if code not in present and upcoming[code]]
        rest = [code for code in codes if code not in present and code not in status_unconfirmed]
        confirmed_none = rest if events_confirmed else []
        unconfirmed = status_unconfirmed + ([] if events_confirmed else rest)
        unconfirmed = [code for code in codes if code in unconfirmed]
        items["earnings_schedule"] = {
            "status": MEASURED, "numerator": len(present) + len(confirmed_none), "denominator": denominator,
            "value": ratio(len(present) + len(confirmed_none), denominator),
            "confirmed_present": len(present), "confirmed_none": len(confirmed_none),
            "unconfirmed": len(unconfirmed), "unconfirmed_codes": unconfirmed,
            "unconfirmed_status": [
                {"security_code": code, "date": ev["date"].isoformat(), "status": _status_label(ev["status"])}
                for code in status_unconfirmed for ev in upcoming[code]],
            "counted_statuses": sorted(EARNINGS_COUNTED_STATUSES),
            "observed": events_as_of.isoformat(), "evidence": [str(EARNINGS_EVENTS)],
        }

    # Earnings revision: no per-code "checked, none" field exists in the public
    # file, so codes without a revision entry stay unconfirmed.
    revised, revised_as_of, revision_problem = _earnings_revisions(root)
    records.append(SourceRecord("earnings_change", str(EARNINGS_CHANGE),
                                revised_as_of.isoformat() if revised_as_of else None,
                                "unknown" if (revision_problem or revised_as_of is None) else "partial",
                                revision_problem or ("updated_at missing" if revised_as_of is None else "no per-code negative confirmation")))
    if revision_problem or revised_as_of is None:
        items["earnings_revision"] = unknown(
            f"earnings revision source has no observation date: {revision_problem or 'updated_at missing'}",
            denominator=denominator, evidence=[str(EARNINGS_CHANGE)])
    elif revised_as_of > target:
        items["earnings_revision"] = unknown("earnings revision updated_at is after the target date",
                                             denominator=denominator, evidence=[str(EARNINGS_CHANGE)])
    else:
        present = [code for code in codes if code in revised]
        rest = [code for code in codes if code not in revised]
        items["earnings_revision"] = {
            "status": MEASURED, "numerator": len(present), "denominator": denominator,
            "value": ratio(len(present), denominator), "confirmed_present": len(present),
            "confirmed_none": 0, "unconfirmed": len(rest), "unconfirmed_codes": rest,
            "observed": revised_as_of.isoformat(), "evidence": [str(EARNINGS_CHANGE)],
        }

    measured = {key: item for key, item in items.items() if item["status"] == MEASURED}
    unknown_items = sorted(key for key, item in items.items() if item["status"] != MEASURED)
    # The combined rate is only shown when every item was measured.  Dropping an
    # UNKNOWN item from the denominator would make a 2-of-3 rate read like the
    # whole coverage (#1216); per-item numerators/denominators stay in `items`.
    complete = not unknown_items and len(measured) == len(U2_ITEM_KEYS)
    numerator = sum(item["numerator"] for item in measured.values())
    total = sum(item["denominator"] for item in measured.values())
    metric: dict[str, Any] = {
        "status": MEASURED if complete else UNKNOWN,
        "value": ratio(numerator, total) if complete else None,
        "numerator": numerator if complete else None,
        "denominator": total if complete else None,
        "measured_items": f"{len(measured)}/{len(U2_ITEM_KEYS)}",
        "holdings_scope": "credit positions in the public margin projection; cash holdings are excluded "
                          "because their public snapshot is not current (private canonical data required)",
        "holdings_count": denominator,
        "items": items,
        "unknown_items": unknown_items,
        "evidence": sorted({path for item in items.values() for path in item.get("evidence", [])}),
    }
    if not measured:
        metric["reason"] = "no coverage item could be measured"
    elif not complete:
        metric["reason"] = (f"combined rate withheld: {len(unknown_items)} of {len(U2_ITEM_KEYS)} coverage items "
                            f"are UNKNOWN ({', '.join(unknown_items)}); see items for per-item rates")
    return metric, records


# --------------------------------------------------------------------------
# U3 - pages showing stale data without showing its age
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class PageSource:
    id: str
    path: str
    field: str | None  # JSON key holding the observation date; None = latest dated report file
    max_age_days: int | None


@dataclass(frozen=True)
class Page:
    route: str
    sources: tuple[PageSource, ...]


_MORNING_DATASET_SRC = PageSource("morning_dataset", str(MORNING_DATASET), "as_of", 1)
_PORTFOLIO_SRC = PageSource("portfolio_snapshot", "data/portfolio/current.json", "as_of", 3)

# Fixed inspection list (decision-facing pages; archives excluded on purpose).
PAGES: tuple[Page, ...] = (
    Page("index", (_MORNING_DATASET_SRC, _PORTFOLIO_SRC)),
    Page("research/morning-dataset", (_MORNING_DATASET_SRC,)),
    Page("reports/morning", (PageSource("morning_report", str(MORNING_REPORTS), None, 1),)),
    Page("risk-preflight", (_MORNING_DATASET_SRC,)),
    Page("research/market-compass", (
        _PORTFOLIO_SRC,
        PageSource("reentry_watch", "06_Research/market_compass/w33_reentry_watch_v0_1.json", "as_of", None),
    )),
    Page("trade-analysis", (
        PageSource("trade_analysis_summary", "data/generated/public/trade-analysis-summary.json", "updated_date", None),)),
)


def _source_observation(root: Path, source: PageSource, target: date) -> tuple[date | None, str | None]:
    path = root / source.path
    if source.field is None:
        if not path.is_dir():
            return None, "report directory missing"
        try:
            entries = list(path.iterdir())
        except OSError as exc:
            return None, f"report directory unreadable: {exc.__class__.__name__}"
        days = sorted(m.group(1) for m in (_REPORT_FILE.match(p.name) for p in entries) if m)
        days = [d for d in days if _valid_iso(d) and date.fromisoformat(d) <= target]
        return (date.fromisoformat(days[-1]), None) if days else (None, "no dated report on or before the target date")
    data, problem = load_json(path)
    if problem:
        return None, problem
    observed = parse_day(data.get(source.field)) if isinstance(data, Mapping) else None
    if observed is None:
        return None, f"{source.field} missing or malformed"
    if observed > target:
        return None, f"{source.field} is after the target date"
    return observed, None


def _page_file(site_dir: Path, route: str) -> tuple[Path | None, str | None]:
    base = site_dir if route == "index" else site_dir / route
    for name, method in (("index.html", "generated_html_static"), ("index.md", "generated_source_static")):
        candidate = base / name
        if candidate.is_file():
            return candidate, method
    return None, None


def _dates_on_page(text: str) -> set[date]:
    found: set[date] = set()
    for year, month, day in _PAGE_DATE.findall(text):
        try:
            found.add(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return found


def metric_u3(root: Path, target: date, site_dir: Path | None) -> tuple[dict[str, Any], list[SourceRecord]]:
    # Stale data itself is counted independently of the pages (deduplicated by source id).
    observations: dict[str, dict[str, Any]] = {}
    for page in PAGES:
        for source in page.sources:
            if source.id in observations:
                continue
            observed, problem = _source_observation(root, source, target)
            if problem or observed is None:
                state, reason = UNKNOWN, problem
            elif source.max_age_days is None:
                state, reason = UNKNOWN, "no freshness limit defined for this source"
            elif (target - observed).days > source.max_age_days:
                state, reason = STALE, f"{(target - observed).days} days old (limit {source.max_age_days})"
            else:
                state, reason = CURRENT, None
            observations[source.id] = {"source": source.id, "path": source.path,
                                       "observed": observed.isoformat() if observed else None,
                                       "state": state, "reason": reason}
    stale_sources = sorted(sid for sid, row in observations.items() if row["state"] == STALE)
    data_summary = {
        "stale_data_count": len(stale_sources),
        "stale_sources": stale_sources,
        "unknown_freshness_sources": sorted(sid for sid, row in observations.items() if row["state"] == UNKNOWN),
        "data_sources": [observations[sid] for sid in sorted(observations)],
    }
    if site_dir is None:
        return unknown("no generated site directory given (--site-dir); pages were not inspected", **data_summary), []
    if not site_dir.is_dir():
        return unknown(f"site directory not found: {site_dir}", **data_summary), []

    pages_out: list[dict[str, Any]] = []
    for page in PAGES:
        file, method = _page_file(site_dir, page.route)
        if file is None:
            pages_out.append({"route": page.route, "state": "NOT_FOUND", "method": None})
            continue
        try:
            shown = _dates_on_page(file.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            pages_out.append({"route": page.route, "state": "NOT_FOUND", "method": method,
                              "reason": f"page unreadable: {exc.__class__.__name__}"})
            continue
        undisclosed, disclosed, unknown_ids = [], [], []
        for source in page.sources:
            row = observations[source.id]
            if row["state"] == STALE:
                (disclosed if date.fromisoformat(row["observed"]) in shown else undisclosed).append(source.id)
            elif row["state"] == UNKNOWN:
                unknown_ids.append(source.id)
        if undisclosed:
            state = "STALE_UNDISCLOSED"
        elif unknown_ids:
            state = UNKNOWN
        elif disclosed:
            state = "STALE_DISCLOSED"
        else:
            state = CURRENT
        pages_out.append({"route": page.route, "state": state, "method": method,
                          "stale_undisclosed": undisclosed, "stale_disclosed": disclosed,
                          "freshness_unknown": unknown_ids})
    inspected = [row for row in pages_out if row["state"] != "NOT_FOUND"]
    numerator = sum(1 for row in inspected if row["state"] == "STALE_UNDISCLOSED")
    if not inspected:
        return unknown("none of the fixed pages exist in the site directory", pages=pages_out, **data_summary), []
    metric = {
        "status": MEASURED,
        "value": numerator,
        "numerator": numerator,
        "denominator": len(inspected),
        "breakdown": {state: sum(1 for row in pages_out if row["state"] == state)
                      for state in ("STALE_UNDISCLOSED", "STALE_DISCLOSED", UNKNOWN, CURRENT, "NOT_FOUND")},
        "disclosure_rule": "a stale source counts as disclosed when its observation date appears on the page",
        "pages": pages_out,
        **data_summary,
        "evidence": [str(site_dir)],
    }
    return metric, [SourceRecord("site", str(site_dir), None, "complete" if len(inspected) == len(PAGES) else "partial",
                                 "static inspection of generated pages")]


# --------------------------------------------------------------------------
# U4 - morning candidate evidence
# --------------------------------------------------------------------------


def _candidate_rows(dataset: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
    section = dataset.get("candidates")
    if isinstance(section, list):
        return [row for row in section if isinstance(row, Mapping)]
    if isinstance(section, Mapping) and isinstance(section.get("items"), list):
        return [row for row in section["items"] if isinstance(row, Mapping)]
    return None


def _previous_codes(dataset: Mapping[str, Any], target: date) -> tuple[set[str] | None, str | None, str | None]:
    """Return (codes, previous as_of, problem).  Embedded by generate_morning_dataset (#1143 A)."""
    previous = dataset.get("previous_snapshot")
    if not isinstance(previous, Mapping):
        status = dataset.get("previous_snapshot_status")
        return None, None, f"previous-day snapshot not embedded (previous_snapshot_status={status!r})"
    previous_as_of = parse_day(previous.get("as_of"))
    if previous_as_of is None or previous_as_of >= target:
        return None, None, "previous snapshot as_of is missing or not before the target date"
    rows = previous.get("candidates")
    if not isinstance(rows, list):
        return None, previous_as_of.isoformat(), "previous snapshot has no candidate list"
    codes: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping) or not isinstance(row.get("security_code"), str):
            # A malformed row is kept upstream so absence is never proven from it.
            return None, previous_as_of.isoformat(), "previous snapshot contains a malformed candidate row"
        codes.add(row["security_code"])
    return codes, previous_as_of.isoformat(), None


# Evidence date keys that come from the research note, not from a signal.
_RESEARCH_DATE_KEYS = frozenset({"last_researched_at"})


def _dated_only_by_research(items: Any) -> bool:
    """True when every usable evidence date is a research-note date.

    Unknown shapes return False here; they are handled by ``evidence_as_of``
    itself (a malformed provider row carries ``None`` and is counted undated).
    """
    if not isinstance(items, list):
        return False
    dated = [item for item in items
             if isinstance(item, Mapping) and item.get("date_state") == "DATED"
             and isinstance(item.get("dates"), Mapping)]
    if not dated:
        return False
    return all(set(item["dates"]) <= _RESEARCH_DATE_KEYS for item in dated)


def _u4_disclosed_at_basis(rows: list[Mapping[str, Any]], target: date) -> dict[str, Any]:
    """Count latest evidence by publication date (``disclosed_at``) only.

    Shown next to the primary U4 value so a bulk re-check (``updated_at``) of
    the signal files cannot raise the "latest evidence" count on its own
    (#1234 gate 7338762212).  The primary U4 definition is unchanged.
    """
    with_sources = [row for row in rows if isinstance(row.get("evidence_sources"), list)]
    if not with_sources:
        return unknown("evidence_sources are not in the public candidate rows")
    fresh, stale, undated = [], [], []
    for row in rows:
        code = row.get("security_code") if isinstance(row.get("security_code"), str) else "?"
        items = row.get("evidence_sources")
        days = []
        if isinstance(items, list):
            for item in items:
                dates = item.get("dates") if isinstance(item, Mapping) else None
                day = parse_day(dates.get("disclosed_at")) if isinstance(dates, Mapping) else None
                if day is not None and day <= target:
                    days.append(day)
        if not days:
            undated.append(code)
        elif (target - max(days)).days > CANDIDATE_EVIDENCE_MAX_AGE_DAYS:
            stale.append(code)
        else:
            fresh.append(code)
    return {
        "status": MEASURED,
        "value": ratio(len(fresh), len(rows)),
        "numerator": len(fresh),
        "denominator": len(rows),
        "breakdown": {"latest_disclosure": len(fresh), "stale_disclosure": len(stale),
                      "no_disclosure_date": len(undated)},
        "rows_without_evidence_sources": len(rows) - len(with_sources),
        "note": "publication date only; context next to the primary U4 value, not a replacement",
    }


def metric_u4(root: Path, target: date) -> dict[str, Any]:
    rel = resolve_morning_dataset(root)
    if rel is None:
        return unknown("Morning dataset not found")
    data, problem = load_json(root / rel)
    if problem or not isinstance(data, Mapping):
        return unknown(f"Morning dataset unreadable: {problem or 'not an object'}")
    if parse_day(data.get("as_of")) != target:
        return unknown("Morning dataset is not for the target date", evidence=[str(rel)])
    status_row = next((row for row in data.get("source_status") or []
                       if isinstance(row, Mapping) and row.get("name") == "candidates"), None)
    reported = status_row.get("status") if status_row else None
    rows = _candidate_rows(data)
    if rows is None or reported in (None, "MISSING"):
        return unknown(f"candidate source not delivered (reported {reported!r})", evidence=[str(rel)])
    if not rows:
        if reported == "OK":
            return {"status": MEASURED, "value": None, "numerator": 0, "denominator": 0,
                    "zero_state": "CONFIRMED_ZERO", "evidence": [str(rel)]}
        return unknown(f"no candidates and source reported {reported}; not a confirmed zero",
                       zero_state=UNKNOWN, evidence=[str(rel)])

    fresh, stale, undated = [], [], []
    basis = {"evidence_as_of": 0, "last_researched_at": 0}
    with_undated_evidence = 0
    for row in rows:
        code = row.get("security_code") if isinstance(row.get("security_code"), str) else "?"
        if "evidence_as_of" in row:
            # #1234: the newest dated selection evidence (signal publication /
            # update date or research date).  The research status describes the
            # research note, not signal evidence, so it does not demote a row
            # that has signal evidence.  When the research note is the only
            # dated evidence, the note's status applies as in the legacy rule
            # (#1234 review P3).
            basis["evidence_as_of"] += 1
            observed = parse_day(row.get("evidence_as_of"))
            research_stale = (_dated_only_by_research(row.get("evidence_sources"))
                              and row.get("status") in CANDIDATE_STALE_STATES)
            if row.get("evidence_has_undated") is not False:
                with_undated_evidence += 1
        else:
            # Older datasets: only the research-note date is available.
            basis["last_researched_at"] += 1
            observed = parse_day(row.get("last_researched_at"))
            research_stale = row.get("status") in CANDIDATE_STALE_STATES
        if observed is None or observed > target:
            undated.append(code)
        elif research_stale or (target - observed).days > CANDIDATE_EVIDENCE_MAX_AGE_DAYS:
            stale.append(code)
        else:
            fresh.append(code)
    codes = {row.get("security_code") for row in rows if isinstance(row.get("security_code"), str)}
    previous, previous_as_of, previous_problem = _previous_codes(data, target)
    diff: dict[str, Any]
    if previous is None:
        diff = unknown(previous_problem or "previous-day snapshot unavailable", previous_as_of=previous_as_of)
    else:
        diff = {"status": MEASURED, "previous_as_of": previous_as_of, "added": sorted(codes - previous),
                "removed": sorted(previous - codes), "unchanged": len(codes & previous)}
    return {
        "status": MEASURED,
        "value": ratio(len(fresh), len(rows)),
        "numerator": len(fresh),
        "denominator": len(rows),
        "breakdown": {"latest_evidence": len(fresh), "stale_evidence": len(stale), "no_evidence_date": len(undated)},
        "date_basis": basis,
        "with_undated_evidence": with_undated_evidence if basis["evidence_as_of"] else None,
        "disclosed_at_basis": _u4_disclosed_at_basis(rows, target),
        "zero_state": "NOT_ZERO",
        "source_reported": reported,
        "previous_day_diff": diff,
        "persistence": unknown("candidate persistence history is not in the public dataset"),
        "counter_conditions": unknown("falsification conditions are not part of the public candidate rows"),
        "note": "candidate count is context only and is not an outcome",
        "evidence": [str(rel)],
    }


# --------------------------------------------------------------------------
# U5 - advance detection of deadlines / events
# --------------------------------------------------------------------------


def metric_u5(root: Path, target: date, holdings: Holdings) -> dict[str, Any]:
    if holdings.problem:
        return unknown(f"public holdings unavailable: {holdings.problem}")
    events: list[dict[str, Any]] = []
    known_at_margin = holdings.observed.isoformat() if holdings.observed else None
    for code in holdings.codes:
        for deadline in holdings.deadlines[code]:
            if deadline is None or deadline < target:
                continue
            # The public projection only says the deadline was known by today's
            # observation, not when it first became known.  Using that time as
            # `known_by` would turn lead time into "days left" (it shrinks by one
            # every day), so the lead stays UNKNOWN and days left is a separate
            # field (#1216).
            events.append({"kind": "margin_deadline", "security_code": code, "deadline": deadline.isoformat(),
                           "known_by": known_at_margin, "known_by_basis": "current_observation",
                           "lead_days": None, "days_to_deadline": (deadline - target).days,
                           "available_at": None})
    by_code, events_as_of, _confirmed, problem = _earnings_events(root, target)
    undetected: list[str] = []
    status_unconfirmed: list[dict[str, Any]] = []
    if problem is None:
        for code in holdings.codes:
            upcoming = [ev for ev in by_code.get(code, []) if ev["date"] >= target]
            counted = [ev for ev in upcoming if ev["counted"]]
            if not counted:
                undetected.append(code)
            status_unconfirmed.extend(
                {"security_code": code, "date": ev["date"].isoformat(), "status": _status_label(ev["status"])}
                for ev in upcoming if not ev["counted"])
            for ev in counted:
                known = parse_day(ev["known_at"]) if ev["known_at"] else None
                events.append({"kind": "earnings", "security_code": code, "deadline": ev["date"].isoformat(),
                               "known_by": ev["known_at"],
                               "known_by_basis": "source_checked_at" if ev["known_at"] else None,
                               "lead_days": (ev["date"] - known).days if known else None,
                               "days_to_deadline": (ev["date"] - target).days,
                               "available_at": None})
    events = _dedupe_events(events)
    lead = [ev["lead_days"] for ev in events if isinstance(ev["lead_days"], int)]
    days_left = [ev["days_to_deadline"] for ev in events]
    metric: dict[str, Any] = {
        "status": MEASURED,
        "value": len(events),
        "numerator": None,
        "denominator": None,
        "events": events,
        "min_lead_days": min(lead) if lead else None,
        "min_lead_days_basis": "events with a first-known time only; days left is never mixed in",
        "min_days_to_deadline": min(days_left) if days_left else None,
        "undated_known_at": sum(1 for ev in events if ev["lead_days"] is None),
        "undetected_known_targets": {
            "earnings": unknown(f"earnings source unavailable: {problem}") if problem else
            {"status": MEASURED, "count": len(undetected), "codes": undetected,
             "unconfirmed_status": status_unconfirmed,
             "counted_statuses": sorted(EARNINGS_COUNTED_STATUSES),
             "note": "holdings with no upcoming CONFIRMED/SCHEDULED earnings date; not a confirmed 'no event'"},
        },
        "available_at_note": "time the item reached the public data is not recorded offline; left null",
        "dedupe_key": "(kind, security_code, deadline)",
        "evidence": [str(MARGIN_POSITIONS), str(EARNINGS_EVENTS)],
    }
    return metric


def _dedupe_events(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ev in events:
        key = (ev["kind"], ev["security_code"], ev["deadline"])
        seen.setdefault(key, ev)
    return sorted(seen.values(), key=lambda ev: (ev["deadline"], ev["kind"], ev["security_code"]))


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------


def build_report(root: Path, target: date, *, now: datetime, status: str = "provisional",
                 site_dir: Path | None = None) -> dict[str, Any]:
    start = datetime.combine(target, time(0, 0), JST)
    holdings = load_holdings(root, target)
    u1, s1 = metric_u1(root, target)
    u2, s2 = metric_u2(root, target, holdings)
    u3, s3 = metric_u3(root, target, site_dir)
    sources: dict[str, SourceRecord] = {}
    for record in [*s1, *s2, *s3]:
        sources.setdefault(record.id, record)
    report = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "date": target.isoformat(),
        "window": {"start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat()},
        "status": status,
        "generated_at": now.astimezone(JST).isoformat(timespec="seconds"),
        "layer": "1A",
        "sources": [record.as_dict() for record in sources.values()],
        "metrics": {
            "U1": u1,
            "U2": u2,
            "U3": u3,
            "U4": metric_u4(root, target),
            "U5": metric_u5(root, target, holdings),
        },
    }
    _assert_finite(report)
    return report


def _assert_finite(value: Any, path: str = "$") -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"non-finite value at {path}")
    if isinstance(value, Mapping):
        for key, child in value.items():
            _assert_finite(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _assert_finite(child, f"{path}[{index}]")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="JST day (YYYY-MM-DD)")
    parser.add_argument("--output", help="write JSON here instead of stdout")
    parser.add_argument("--root", default=".", help="repository root to read (default: current directory)")
    parser.add_argument("--site-dir", help="generated site directory (site-src after generators, or _site) for U3")
    parser.add_argument("--status", choices=("provisional", "final"), default="provisional")
    parser.add_argument("--now", help="override generation time (ISO 8601 with timezone)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.now:
        try:
            now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        except ValueError:
            now = None
        if now is None or now.tzinfo is None:
            print("--now must be an ISO 8601 timestamp with timezone", file=sys.stderr)
            return 2
    else:
        now = datetime.now(timezone.utc)
    report = build_report(Path(args.root), args.date, now=now, status=args.status,
                          site_dir=Path(args.site_dir) if args.site_dir else None)
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
