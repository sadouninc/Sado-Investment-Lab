#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.morning_dataset.generator import (
    build_dataset,
    build_dataset_from_providers,
    load_json_source,
    write_dataset,
)
from scripts.morning_dataset.providers import (
    CapitalProvider,
    CandidateSelectorProvider,
    CandidatesProvider,
    EventsProvider,
    JsonFileProvider,
    MarketProvider,
    PortfolioProvider,
    SectorRotationProvider,
)
from scripts.morning_dataset.providers.base import ProviderResult
from scripts.morning_dataset.providers.market import MARKET_SYMBOLS
from scripts.morning_dataset.providers.watchlist import DerivedWatchlistProvider
from scripts.morning_dataset.schema import REASON_CODE_AGE_EXCEEDS_LIMIT
from scripts.morning_dataset.session_coverage_inputs import (
    build_coverage_by_source,
    build_theme_coverage_by_id,
)

_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# #1233: Investor DNA is rebuilt from trade data imported once a week, so data more
# than 7 days older than the dataset date is STALE (age_days / limit kept, #1219).
INVESTOR_DNA_FRESHNESS_LIMIT_DAYS = 7


def investor_dna_observation(data: Any, *, target_date: date) -> tuple[str | None, str | None]:
    """Return ``(observation_date, failure_reason)`` for an Investor DNA payload.

    The observation date is the payload's ``source_updated_date`` (the trade
    data date), never its ``generated_at``. Re-generating DNA from old trades
    must not make it look like today's data. Missing, malformed or future
    values fail closed: no observation date is reported and a reason is
    returned. No freshness threshold is applied here.
    """
    if not isinstance(data, dict):
        return None, "investor_dna source_updated_date unavailable: payload is not an object"
    value = data.get("source_updated_date")
    if value is None or value == "":
        return None, "investor_dna source_updated_date missing"
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return None, "investor_dna source_updated_date invalid: expected YYYY-MM-DD"
    try:
        observed = date.fromisoformat(value)
    except ValueError:
        return None, "investor_dna source_updated_date invalid: expected YYYY-MM-DD"
    if observed > target_date:
        return None, "investor_dna source_updated_date is after dataset as_of"
    return observed.isoformat(), None


def investor_dna_metadata(
    data: Any,
    *,
    target_date: date,
    source_reference: str | None,
) -> dict[str, Any]:
    """Source-status metadata for Investor DNA based on its observation date.

    OK only while the trade-data date is within ``INVESTOR_DNA_FRESHNESS_LIMIT_DAYS``
    of the dataset date (#1233); older data is STALE with the exact age and limit.
    """
    observed, reason = investor_dna_observation(data, target_date=target_date)
    if reason is not None:
        return {
            "status": "PARTIAL",
            "as_of": None,
            "source_reference": source_reference,
            "reason": reason,
        }
    age_days = (target_date - date.fromisoformat(observed)).days
    if age_days > INVESTOR_DNA_FRESHNESS_LIMIT_DAYS:
        return {
            "status": "STALE",
            "as_of": observed,
            "source_reference": source_reference,
            "reason": (f"investor_dna source is {age_days} days old "
                       f"(freshness limit {INVESTOR_DNA_FRESHNESS_LIMIT_DAYS})"),
            "age_days": age_days,
            "freshness_limit_days": INVESTOR_DNA_FRESHNESS_LIMIT_DAYS,
            "reason_code": REASON_CODE_AGE_EXCEEDS_LIMIT,
        }
    return {
        "status": "OK",
        "as_of": observed,
        "source_reference": source_reference,
        "reason": None,
    }


class InvestorDnaFileProvider:
    """Read Investor DNA JSON and report its trade-data date as ``as_of``.

    Wraps the generic ``JsonFileProvider`` (unchanged) so read failures keep
    their existing meaning; only a successfully read payload is re-dated from
    ``source_updated_date`` instead of ``generated_at``.
    """

    name = "investor_dna"

    def __init__(self, path: Path, *, target_date: date) -> None:
        self._inner = JsonFileProvider(self.name, path)
        self.target_date = target_date

    def collect(self) -> ProviderResult:
        result = self._inner.collect()
        if result.status != "OK":
            return result
        meta = investor_dna_metadata(
            result.data,
            target_date=self.target_date,
            source_reference=result.source_reference,
        )
        if meta["status"] == "OK":
            return ProviderResult.ok(
                self.name,
                result.data,
                as_of=meta["as_of"],
                source_reference=result.source_reference,
            )
        if meta["status"] == "STALE":
            return ProviderResult.stale_by_age(
                self.name,
                age_days=meta["age_days"],
                freshness_limit_days=meta["freshness_limit_days"],
                as_of=meta["as_of"],
                source_reference=result.source_reference,
                reason=meta["reason"],
                data=result.data,
            )
        return ProviderResult.unavailable(
            self.name,
            status=meta["status"],
            source_reference=result.source_reference,
            reason=meta["reason"],
            data=result.data,
        )


# #1143 slice A: previous-day snapshot embedded in the new dataset.
# Only fields the focus delta (#1043) and persistence diagnostics (#1044) read
# are copied, and all of them are already public in the previous dataset.
PREVIOUS_SNAPSHOT_OK = "OK"
PREVIOUS_SNAPSHOT_SAME_DAY = "SAME_DAY"
PREVIOUS_SNAPSHOT_INVALID = "INVALID"
PREVIOUS_SNAPSHOT_MISSING = "MISSING"
PREVIOUS_SNAPSHOT_CANDIDATE_KEYS = (
    "security_code",
    "company_name",
    "status",
    "rank",
    "total_priority",
    "last_researched_at",
    "reasons",
)
PREVIOUS_SNAPSHOT_SOURCE_KEYS = ("name", "status", "as_of", "reason")


def load_previous_dataset(path: Path) -> tuple[Any, str | None]:
    """Read the dataset about to be overwritten: ``(payload, failure_status)``."""
    if not path.is_file():
        return None, PREVIOUS_SNAPSHOT_MISSING
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None, PREVIOUS_SNAPSHOT_INVALID


def build_previous_snapshot(existing: Any, *, target_date: date) -> tuple[dict[str, Any] | None, str]:
    """Return ``(snapshot, status)`` from the previous Morning dataset.

    The snapshot is embedded only when the existing dataset's ``as_of`` is a
    strict ``YYYY-MM-DD`` date before ``target_date``. A same-day file
    (recovery re-generation) is ``SAME_DAY``; a future, unreadable or
    structurally broken file is ``INVALID``. Freshness beyond "earlier date" is
    left to the existing read model and is not corrected here. Candidate rows
    are copied verbatim (status included), so a STALE / non-CURRENT row is
    never upgraded; a malformed row is kept as-is so absence is never proven
    from a dropped row.
    """
    if not isinstance(existing, dict):
        return None, PREVIOUS_SNAPSHOT_INVALID
    raw_as_of = existing.get("as_of")
    if not isinstance(raw_as_of, str) or not _ISO_DATE.fullmatch(raw_as_of):
        return None, PREVIOUS_SNAPSHOT_INVALID
    try:
        previous_date = date.fromisoformat(raw_as_of)
    except ValueError:
        return None, PREVIOUS_SNAPSHOT_INVALID
    if previous_date == target_date:
        return None, PREVIOUS_SNAPSHOT_SAME_DAY
    if previous_date > target_date:
        return None, PREVIOUS_SNAPSHOT_INVALID
    candidates = existing.get("candidates")
    statuses = existing.get("source_status")
    if not isinstance(candidates, list) or not isinstance(statuses, list):
        return None, PREVIOUS_SNAPSHOT_INVALID
    candidate_sources = [
        {key: row[key] for key in PREVIOUS_SNAPSHOT_SOURCE_KEYS if key in row}
        for row in statuses
        if isinstance(row, dict) and row.get("name") == "candidates"
    ]
    rows = [
        {key: row[key] for key in PREVIOUS_SNAPSHOT_CANDIDATE_KEYS if key in row}
        if isinstance(row, dict)
        else row
        for row in candidates
    ]
    generated_at = existing.get("generated_at")
    snapshot = {
        "as_of": previous_date.isoformat(),
        "generated_at": generated_at if isinstance(generated_at, str) else None,
        "source_status": candidate_sources,
        "candidates": rows,
    }
    try:
        json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None, PREVIOUS_SNAPSHOT_INVALID
    return snapshot, PREVIOUS_SNAPSHOT_OK


def attach_previous_snapshot(dataset: dict[str, Any], output: Path, *, target_date: date) -> dict[str, Any]:
    """Embed the to-be-overwritten dataset's summary before writing ``output``."""
    existing, failure = load_previous_dataset(output)
    if failure is not None:
        snapshot, status = None, failure
    else:
        snapshot, status = build_previous_snapshot(existing, target_date=target_date)
    dataset["previous_snapshot"] = snapshot
    dataset["previous_snapshot_status"] = status
    return dataset


# #1979 (#1962 B): market series missing in this dataset AND in the one about to be
# overwritten. Compared with the previous dataset only (no counter kept anywhere), so a
# one-off gap and a continuing one can be told apart. Unknown is ``null`` with a status,
# never an empty list.
CONTINUED_MISSING_OK = "OK"
CONTINUED_MISSING_PREVIOUS_MISSING = "PREVIOUS_MISSING"
CONTINUED_MISSING_PREVIOUS_INVALID = "PREVIOUS_INVALID"
CONTINUED_MISSING_PREVIOUS_SAME_DAY = "PREVIOUS_SAME_DAY"
CONTINUED_MISSING_PREVIOUS_MARKET_UNAVAILABLE = "PREVIOUS_MARKET_UNAVAILABLE"
# ``key(symbol):`` at the start of a ``coverage.missing`` line (market.failure_reason).
_MISSING_HEAD = re.compile(r"([A-Za-z0-9_]+)\(([^()\s]+)\):")


def missing_series(lines: list[Any]) -> list[tuple[str, str]]:
    """``(key, symbol)`` pairs read from ``coverage.missing``, in order, known series only.

    A line whose head is not ``key(symbol):``, whose key is not in ``MARKET_SYMBOLS``,
    or whose symbol is not that key's symbol is not counted.
    """
    pairs: list[tuple[str, str]] = []
    for line in lines:
        if not isinstance(line, str):
            continue
        match = _MISSING_HEAD.match(line)
        if not match:
            continue
        key, symbol = match.group(1), match.group(2)
        spec = MARKET_SYMBOLS.get(key)
        if spec is None or str(spec["symbol"]) != symbol or (key, symbol) in pairs:
            continue
        pairs.append((key, symbol))
    return pairs


def _previous_market_missing(existing: Any, *, target_date: date) -> tuple[list[Any] | None, str | None, str]:
    """``(previous coverage.missing, previous as_of, status)`` from the previous dataset."""
    if not isinstance(existing, dict):
        return None, None, CONTINUED_MISSING_PREVIOUS_INVALID
    raw_as_of = existing.get("as_of")
    if not isinstance(raw_as_of, str) or not _ISO_DATE.fullmatch(raw_as_of):
        return None, None, CONTINUED_MISSING_PREVIOUS_INVALID
    try:
        previous_date = date.fromisoformat(raw_as_of)
    except ValueError:
        return None, None, CONTINUED_MISSING_PREVIOUS_INVALID
    if previous_date == target_date:
        return None, None, CONTINUED_MISSING_PREVIOUS_SAME_DAY
    if previous_date > target_date:
        return None, None, CONTINUED_MISSING_PREVIOUS_INVALID
    market = existing.get("market")
    coverage = market.get("coverage") if isinstance(market, dict) else None
    missing = coverage.get("missing") if isinstance(coverage, dict) else None
    if not isinstance(missing, list):
        return None, None, CONTINUED_MISSING_PREVIOUS_MARKET_UNAVAILABLE
    return missing, previous_date.isoformat(), CONTINUED_MISSING_OK


def attach_continued_missing(dataset: dict[str, Any], output: Path, *, target_date: date) -> dict[str, Any]:
    """Add ``market.coverage.continued_missing`` / ``continued_missing_status``.

    Nothing is added when this dataset has no market coverage (all series failed).
    """
    market = dataset.get("market")
    coverage = market.get("coverage") if isinstance(market, dict) else None
    if not isinstance(coverage, dict) or not isinstance(coverage.get("missing"), list):
        return dataset
    existing, failure = load_previous_dataset(output)
    if failure is not None:
        status = (
            CONTINUED_MISSING_PREVIOUS_MISSING
            if failure == PREVIOUS_SNAPSHOT_MISSING
            else CONTINUED_MISSING_PREVIOUS_INVALID
        )
        previous, previous_as_of = None, None
    else:
        previous, previous_as_of, status = _previous_market_missing(existing, target_date=target_date)
    if previous is None:
        coverage["continued_missing"] = None
    else:
        before = set(missing_series(previous))
        coverage["continued_missing"] = [
            {"key": key, "symbol": symbol, "previous_as_of": previous_as_of}
            for key, symbol in missing_series(coverage["missing"])
            if (key, symbol) in before
        ]
    coverage["continued_missing_status"] = status
    append_continued_missing_to_warning(dataset)
    return dataset


# #1987 (#1962 B): the Home shows ``warnings[:5]`` only, so no line is added. The one
# ``market source is …`` line gets the continuing series written after it instead.
_MARKET_WARNING_PREFIX = "market source is "


def continued_missing_note(rows: Any) -> str | None:
    """``（前回の朝データ D から続けて欠け: key(symbol)、…）`` or ``None`` when nothing continues.

    Series are grouped by ``previous_as_of`` in first-seen order; groups (only when the
    dates differ) are joined with ``；``. Rows without a readable key/symbol are skipped.
    """
    if not isinstance(rows, list):
        return None
    groups: dict[str, list[str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key, symbol = row.get("key"), row.get("symbol")
        if not isinstance(key, str) or not isinstance(symbol, str) or not key or not symbol:
            continue
        previous_as_of = row.get("previous_as_of")
        label = previous_as_of if isinstance(previous_as_of, str) and previous_as_of else "?"
        names = groups.setdefault(label, [])
        name = f"{key}({symbol})"
        if name not in names:
            names.append(name)
    if not groups:
        return None
    parts = [f"前回の朝データ {label} から続けて欠け: {'、'.join(names)}" for label, names in groups.items()]
    return f"（{'；'.join(parts)}）"


def append_continued_missing_to_warning(dataset: dict[str, Any]) -> dict[str, Any]:
    """Write ``market.coverage.continued_missing`` after the single market warning line.

    ``warnings`` is left as is (no line added, count and order kept) when nothing
    continues, or when there is not exactly one ``market source is `` line.
    """
    market = dataset.get("market")
    coverage = market.get("coverage") if isinstance(market, dict) else None
    if not isinstance(coverage, dict):
        return dataset
    note = continued_missing_note(coverage.get("continued_missing"))
    warnings = dataset.get("warnings")
    if note is None or not isinstance(warnings, list):
        return dataset
    indexes = [
        index
        for index, line in enumerate(warnings)
        if isinstance(line, str) and line.startswith(_MARKET_WARNING_PREFIX)
    ]
    if len(indexes) != 1:
        return dataset
    index = indexes[0]
    warnings[index] = f"{warnings[index]}{note}"
    return dataset


def attach_coverage_by_source(
    dataset: dict[str, Any],
    *,
    target_date: date,
    include_sector: bool,
    **paths: Path,
) -> dict[str, Any]:
    """#1143 slice B1: per-session coverage for sources with a daily history.

    Only the canonical sector history qualifies, and only when the dataset
    reads it (``--repo-sector-rotation``). Otherwise the mapping is empty and
    Home keeps showing "未確認" for coverage.
    """
    dataset["coverage_by_source"] = (
        build_coverage_by_source(as_of=target_date, **paths) if include_sector else {}
    )
    return dataset


def attach_theme_coverage_by_id(
    dataset: dict[str, Any],
    *,
    target_date: date,
    include_sector: bool,
    **paths: Path,
) -> dict[str, Any]:
    """#1143 slice A-1: per-theme coverage of the Money Flow theme history.

    Same condition as ``attach_coverage_by_source`` (``--repo-sector-rotation``,
    i.e. the dataset reads the repository Money Flow outputs). Kept out of
    ``coverage_by_source`` on purpose: themes have no ``source_status`` row, so
    Home must not read them there (display is slice A-2).
    """
    dataset["theme_coverage_by_id"] = (
        build_theme_coverage_by_id(as_of=target_date, **paths) if include_sector else {}
    )
    return dataset


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Morning Dataset v1")
    parser.add_argument("--as-of", help="explicit dataset date YYYY-MM-DD; scheduled jobs should pass JST date")
    parser.add_argument("--market")
    parser.add_argument("--live-market", action="store_true", help="collect the public market snapshot via MarketProvider")
    parser.add_argument("--portfolio")
    parser.add_argument("--repo-portfolio", action="store_true", help="collect portfolio from data/portfolio/current.json")
    parser.add_argument("--capital")
    parser.add_argument("--repo-capital", action="store_true", help="collect latest capital snapshot from repository history.db")
    parser.add_argument("--candidates")
    parser.add_argument("--repo-candidates", action="store_true", help="collect latest legacy candidate snapshot from repository history.db")
    parser.add_argument(
        "--selector-candidates",
        action="store_true",
        help="collect the existing #108 Candidate Selector snapshot from data/generated/public/candidate-selector.json",
    )
    parser.add_argument("--investor-dna")
    parser.add_argument("--events")
    parser.add_argument("--repo-events", action="store_true", help="collect events from repository data/events/calendar.json")
    parser.add_argument("--watchlist")
    parser.add_argument("--repo-watchlist", action="store_true", help="derive the watchlist from holdings, margin positions and the Candidate Selector snapshot (#1244)")
    parser.add_argument(
        "--repo-sector-rotation",
        action="store_true",
        help="collect the latest canonical TOPIX-17 Sector rotation from sector-history.jsonl",
    )
    parser.add_argument("--output", default="data/generated/public/morning-dataset.json")
    args = parser.parse_args()

    try:
        target_date = date.fromisoformat(args.as_of) if args.as_of else date.today()
    except ValueError:
        parser.error("--as-of must be YYYY-MM-DD")

    if args.live_market and args.market:
        parser.error("--live-market and --market are mutually exclusive")
    if args.repo_portfolio and args.portfolio:
        parser.error("--repo-portfolio and --portfolio are mutually exclusive")
    if args.repo_capital and args.capital:
        parser.error("--repo-capital and --capital are mutually exclusive")
    if sum(bool(value) for value in (args.repo_candidates, args.selector_candidates, args.candidates)) > 1:
        parser.error("--repo-candidates, --selector-candidates and --candidates are mutually exclusive")
    if args.repo_events and args.events:
        parser.error("--repo-events and --events are mutually exclusive")
    if args.repo_watchlist and args.watchlist:
        parser.error("--repo-watchlist and --watchlist are mutually exclusive")

    source_paths = {
        "market": args.market,
        "portfolio": args.portfolio,
        "capital": args.capital,
        "candidates": args.candidates,
        "investor_dna": args.investor_dna,
        "events": args.events,
        "watchlist": args.watchlist,
    }

    if (
        args.live_market
        or args.repo_portfolio
        or args.repo_capital
        or args.repo_candidates
        or args.selector_candidates
        or args.repo_events
        or args.repo_watchlist
        or args.repo_sector_rotation
    ):
        providers = []
        if args.live_market:
            providers.append(MarketProvider(today=target_date))
        if args.repo_portfolio:
            providers.append(PortfolioProvider(Path("data/portfolio/current.json"), today=target_date))
        if args.repo_capital:
            providers.append(CapitalProvider(Path("data/database/history.db"), today=target_date))
        if args.repo_candidates:
            providers.append(CandidatesProvider(Path("data/database/history.db"), today=target_date))
        if args.selector_candidates:
            providers.append(
                CandidateSelectorProvider(
                    Path("data/generated/public/candidate-selector.json"),
                    today=target_date,
                )
            )
        if args.repo_events:
            providers.append(EventsProvider(Path("data/events/calendar.json"), today=target_date))
        if args.repo_watchlist:
            providers.append(DerivedWatchlistProvider(today=target_date))
        if args.repo_sector_rotation:
            providers.append(SectorRotationProvider(report_date=target_date))
        if args.investor_dna:
            providers.append(InvestorDnaFileProvider(Path(args.investor_dna), target_date=target_date))
        providers.extend(
            JsonFileProvider(name, Path(path))
            for name, path in source_paths.items()
            if path
            and name != "investor_dna"
            and not (name == "market" and args.live_market)
            and not (name == "portfolio" and args.repo_portfolio)
            and not (name == "capital" and args.repo_capital)
            and not (name == "candidates" and (args.repo_candidates or args.selector_candidates))
            and not (name == "events" and args.repo_events)
            and not (name == "watchlist" and args.repo_watchlist)
        )
        dataset = build_dataset_from_providers(providers, as_of=target_date)
    else:
        def read(value: str | None):
            return load_json_source(Path(value)) if value else None

        investor_dna = read(args.investor_dna)
        source_metadata = {}
        if investor_dna is not None:
            source_metadata["investor_dna"] = investor_dna_metadata(
                investor_dna,
                target_date=target_date,
                source_reference=args.investor_dna,
            )

        dataset = build_dataset(
            as_of=target_date,
            market=read(args.market),
            portfolio=read(args.portfolio),
            capital=read(args.capital),
            candidates=read(args.candidates),
            investor_dna=investor_dna,
            events=read(args.events),
            watchlist=read(args.watchlist),
            source_metadata=source_metadata,
        )

    attach_coverage_by_source(dataset, target_date=target_date, include_sector=args.repo_sector_rotation)
    attach_theme_coverage_by_id(dataset, target_date=target_date, include_sector=args.repo_sector_rotation)
    attach_previous_snapshot(dataset, Path(args.output), target_date=target_date)
    attach_continued_missing(dataset, Path(args.output), target_date=target_date)
    path = write_dataset(dataset, Path(args.output))
    print(f"Morning Dataset: {path}")
    quality = dataset.get("data_quality") or {}
    print(f"Completeness: {quality.get('completeness_count', quality.get('completeness_label', 'unknown'))} / status={quality.get('status', 'unknown')}")


if __name__ == "__main__":
    main()

