from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
import json
import re
from typing import Any

from .providers.events import EVENT_KEYS, WHEN_KEYS, _parse_iso_date
from .providers.watchlist import REASON_HOLDING, REASON_LABELS

DEFAULT_MAX_CHARS = 40_000
DEFAULT_LIST_LIMIT = 10
DEFAULT_STRING_LIMIT = 1_500
# Holdings and watch items are lists of securities: dropping a row silently hides a position.
SECURITY_ROW_LIMIT = 40
# Past events are kept only to write about the previous trading day, also after a long weekend.
PAST_EVENT_DAYS = 7
PAST_EVENT_LIMIT = 3
_REASON_SEPARATOR = "・"
# candidate_selector.selection_reason joins its parts with this.
_SELECTION_SEPARATOR = "; "
# Source name and reason text that candidate_selector_sources writes for a holding.
_PORTFOLIO_SOURCE = "PORTFOLIO"
_PORTFOLIO_TEXT_RE = re.compile(r"Portfolio snapshot holding|(?:^|; )PORTFOLIO(?=:|;|$)")
# Investor DNA evidence reaches the AI only as ratios and counts, never as amounts of money.
_DNA_EVIDENCE_KEYS = (
    "win_rate",
    "profit_factor",
    "top1_loss_to_gross_profit",
    "share_of_trades_in_repeated_securities",
    "sample_count",
)


def _clip_string(value: str, limit: int = DEFAULT_STRING_LIMIT) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _compact(value: Any, *, list_limit: int = DEFAULT_LIST_LIMIT) -> Any:
    if isinstance(value, str):
        return _clip_string(value)
    if isinstance(value, list):
        return [_compact(item, list_limit=list_limit) for item in value[:list_limit]]
    if isinstance(value, dict):
        return {key: _compact(item, list_limit=list_limit) for key, item in value.items()}
    return value


def _pick(source: dict[str, Any] | None, keys: tuple[str, ...]) -> dict[str, Any] | None:
    if not isinstance(source, dict):
        return None
    result = {key: deepcopy(source[key]) for key in keys if key in source}
    return result or None


# market.coverage keys forwarded to the AI input (#1983). failure_details (#1976) stays in the
# Morning Dataset: it is a diagnostic payload and would eat the context budget.
MARKET_COVERAGE_KEYS = ("available", "requested", "missing", "continued_missing", "continued_missing_status")


def _market_with_coverage(market: dict[str, Any] | None, picked: dict[str, Any] | None) -> dict[str, Any] | None:
    """Add the forwarded market.coverage keys. No coverage (or not a dict) adds no key; nothing is filled in."""
    coverage = _pick(market.get("coverage") if isinstance(market, dict) else None, MARKET_COVERAGE_KEYS)
    if coverage is None:
        return picked
    result = dict(picked or {})
    result["coverage"] = coverage
    return result


def _holdings_are_current(dataset: dict[str, Any]) -> bool:
    """True only when every portfolio row of source_status says OK.

    PARTIAL also covers holdings whose date could not be checked, so it is not evidence of
    current holdings; neither is STALE, MISSING, no row at all, or an unreadable row.
    """
    statuses = dataset.get("source_status")
    rows = [
        row for row in (statuses if isinstance(statuses, list) else [])
        if isinstance(row, dict) and row.get("name") == "portfolio"
    ]
    return bool(rows) and all(row.get("status") == "OK" for row in rows)


def _withhold_portfolio(portfolio: dict[str, Any] | None) -> dict[str, Any] | None:
    """Replace old holdings with their count. None (not an empty list) never reads as zero holdings."""
    if portfolio is None:
        return None
    positions = portfolio.get("positions")
    return {
        "positions": None,
        "exposure": None,
        "pnl": None,
        "positions_withheld_count": len(positions) if isinstance(positions, list) else None,
    }


def _reasons(item: Any) -> list[Any]:
    reasons = item.get("reasons") if isinstance(item, dict) else None
    if isinstance(reasons, str):
        return [reasons]
    return reasons if isinstance(reasons, list) else []


def _is_holding_only(item: Any) -> bool:
    reasons = _reasons(item)
    return bool(reasons) and all(reason == REASON_HOLDING for reason in reasons)


def _without_holding(item: Any) -> Any:
    """A watch item without the values that came from old holdings."""
    if not isinstance(item, dict):
        return item
    result = dict(item)
    reasons = _reasons(item)
    if REASON_HOLDING in reasons:
        result["reasons"] = [reason for reason in reasons if reason != REASON_HOLDING]
        text = item.get("reason")
        if isinstance(text, str):
            holding_label = REASON_LABELS[REASON_HOLDING]
            labels = [label for label in text.split(_REASON_SEPARATOR) if label != holding_label]
            result["reason"] = _REASON_SEPARATOR.join(labels)
    if isinstance(item.get("as_of"), dict):
        result["as_of"] = {key: value for key, value in item["as_of"].items() if key != REASON_HOLDING}
    if "holding_quantity" in item:
        result["holding_quantity"] = None
    return result


def _withhold_holding_items(watchlist: Any) -> Any:
    if not isinstance(watchlist, dict) or not isinstance(watchlist.get("items"), list):
        return watchlist
    kept = [_without_holding(item) for item in watchlist["items"] if not _is_holding_only(item)]
    result = {**watchlist, "items": kept}
    withheld = len(watchlist["items"]) - len(kept)
    if withheld:
        result["items_withheld_count"] = withheld
    return result


def _selection_reason_without_portfolio(reason: Any, sources: list[Any]) -> Any:
    """``selection_reason`` without its PORTFOLIO part, or None when the part cannot be told apart.

    The text is ``SOURCE: reason; SOURCE: reason`` in the order of ``candidate_sources``, but a
    reason may contain ``; `` itself. It is split only when every source name starts exactly one
    part, in that order.
    """
    if not isinstance(reason, str):
        return None
    if not _PORTFOLIO_TEXT_RE.search(reason):
        return reason
    names = [source for source in sources if isinstance(source, str)]
    starts: dict[int, str] = {}
    for name in names:
        for match in re.finditer(rf"(?:^|; )({re.escape(name)})(?=: |; |$)", reason):
            starts[match.start(1)] = name
    positions = sorted(starts)
    found = [starts[position] for position in positions]
    if not positions or positions[0] != 0 or found != names[: len(found)]:
        return None
    ends = [position - len(_SELECTION_SEPARATOR) for position in positions[1:]] + [len(reason)]
    kept = _SELECTION_SEPARATOR.join(
        reason[start:end] for start, end, name in zip(positions, ends, found) if name != _PORTFOLIO_SOURCE
    )
    return kept if kept and not _PORTFOLIO_TEXT_RE.search(kept) else None


def _candidate_without_portfolio(candidate: dict[str, Any]) -> dict[str, Any]:
    """A candidate without the parts that came from old holdings. Rank, score and status stay."""
    result = dict(candidate)
    sources = candidate.get("candidate_sources")
    sources = sources if isinstance(sources, list) else []
    if _PORTFOLIO_SOURCE in sources:
        result["candidate_sources"] = [source for source in sources if source != _PORTFOLIO_SOURCE]
    evidence = candidate.get("evidence_sources")
    if isinstance(evidence, list):
        result["evidence_sources"] = [
            row for row in evidence if not (isinstance(row, dict) and row.get("source") == _PORTFOLIO_SOURCE)
        ]
    if "selection_reason" in candidate:
        result["selection_reason"] = _selection_reason_without_portfolio(candidate["selection_reason"], sources)
    return result


def _withhold_portfolio_candidates(candidates: Any) -> tuple[Any, int]:
    """Candidates without old holdings, and how many were candidates only because they were held."""
    if not isinstance(candidates, list):
        return candidates, 0
    kept: list[Any] = []
    withheld = 0
    for candidate in candidates:
        if not isinstance(candidate, dict):
            kept.append(candidate)
            continue
        result = _candidate_without_portfolio(candidate)
        if candidate.get("candidate_sources") and result["candidate_sources"] == []:
            withheld += 1
        else:
            kept.append(result)
    return kept, withheld


def _dna_evidence(evidence: Any) -> dict[str, Any] | None:
    if not isinstance(evidence, dict):
        return None
    return {
        key: evidence[key]
        for key in _DNA_EVIDENCE_KEYS
        if key in evidence and (evidence[key] is None or isinstance(evidence[key], (int, float)))
    }


def _without_amounts(value: Any) -> Any:
    """Reduce every ``evidence`` below ``value`` to ratios and counts."""
    if isinstance(value, list):
        return [_without_amounts(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _dna_evidence(item) if key == "evidence" else _without_amounts(item) for key, item in value.items()
        }
    return value


def _compact_section(section: Any, rows_key: str) -> Any:
    """Compact a section, keeping up to SECURITY_ROW_LIMIT rows and the count of the rest."""
    result = _compact(section)
    if isinstance(section, dict) and isinstance(section.get(rows_key), list):
        rows = section[rows_key]
        result[rows_key] = [_compact(row) for row in rows[:SECURITY_ROW_LIMIT]]
        if len(rows) > SECURITY_ROW_LIMIT:
            result[f"{rows_key}_omitted_count"] = len(rows) - SECURITY_ROW_LIMIT
    return result


def _event_date(event: Any) -> date | None:
    """The date EventsProvider reads: every supplied date must be valid, and the first one counts."""
    if not isinstance(event, dict):
        return None
    values = [_parse_iso_date(event[key]) for key in WHEN_KEYS if event.get(key) is not None]
    return date.fromisoformat(values[0]) if values and all(values) else None


def _select_events(rows: list[Any], as_of: date, limit: int) -> tuple[list[Any], int]:
    """Up to ``limit`` events in date order, and how many events on or after ``as_of`` are left out.

    Upcoming events come first, nearest first; up to PAST_EVENT_LIMIT events of the last
    PAST_EVENT_DAYS days are added. A row without a readable date is never dropped for this
    reason: as before, it is kept when it is one of the first ``limit`` rows.
    """
    dated: list[tuple[date, Any]] = []
    undated: list[Any] = []
    for index, row in enumerate(rows):
        when = _event_date(row)
        if when is not None:
            dated.append((when, row))
        elif index < limit:
            undated.append(row)
    dated.sort(key=lambda pair: pair[0])
    oldest = as_of - timedelta(days=PAST_EVENT_DAYS)
    upcoming = [row for when, row in dated if when >= as_of]
    recent = [row for when, row in dated if oldest <= when < as_of]
    # Rows without a date take their places from the past events first.
    past_room = max(0, min(PAST_EVENT_LIMIT, limit - len(undated) - min(len(upcoming), limit - PAST_EVENT_LIMIT)))
    past = recent[-past_room:] if past_room else []
    kept = upcoming[: limit - len(undated) - len(past)]
    return past + kept + undated, len(upcoming) - len(kept)


def _events_for_report(events: Any, as_of: Any) -> Any:
    """Events the report can use, so that finished ones do not push out the ones to come (#1473)."""
    day = _parse_iso_date(as_of)
    if day is None or not isinstance(events, dict):
        return events
    result = dict(events)
    omitted: dict[str, int] = {}
    for key in EVENT_KEYS:
        if isinstance(events.get(key), list):
            result[key], count = _select_events(events[key], date.fromisoformat(day), DEFAULT_LIST_LIMIT)
            if count:
                omitted[key] = count
    if omitted:
        result["upcoming_omitted_count"] = omitted
    return result


def optimize_dataset(dataset: dict[str, Any], *, max_chars: int = DEFAULT_MAX_CHARS) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create a compact, deterministic AI input from Morning Dataset.

    The optimizer removes bulky raw/history payloads and keeps only current-day
    facts/features useful for morning reasoning. It never invents or summarizes
    missing facts; omitted data is reported in optimizer diagnostics.

    Holdings that are not current (#1465, #1469) are not forwarded, neither as holdings nor
    through the candidates: only their count is. Trading amounts in the Investor DNA evidence
    are never forwarded.

    Events are selected around ``as_of`` (#1473); upcoming ones that do not fit are counted.
    """
    raw_text = json.dumps(dataset, ensure_ascii=False, separators=(",", ":"))

    portfolio = _pick(dataset.get("portfolio"), ("positions", "exposure", "pnl"))
    watchlist = dataset.get("watchlist")
    candidates = dataset.get("candidates")
    candidates_withheld = 0
    if not _holdings_are_current(dataset):
        portfolio = _withhold_portfolio(portfolio)
        watchlist = _withhold_holding_items(watchlist)
        candidates, candidates_withheld = _withhold_portfolio_candidates(candidates)

    optimized: dict[str, Any] = {
        "schema_version": dataset.get("schema_version"),
        "generated_at": dataset.get("generated_at"),
        "as_of": dataset.get("as_of"),
        "data_quality": deepcopy(dataset.get("data_quality")),
        "warnings": _compact(dataset.get("warnings") or [], list_limit=10),
        "source_status": _compact(dataset.get("source_status") or [], list_limit=20),
        "market": _market_with_coverage(dataset.get("market"), _pick(
            dataset.get("market"),
            (
                "generated_at",
                "phase",
                "regime",
                "summary",
                "indices",
                "breadth",
                "sentiment",
                "risk_state",
                "leaders",
                "laggards",
                "data_quality",
                "universe",
            ),
        )),
        "portfolio": portfolio,
        "capital": _pick(
            dataset.get("capital"),
            ("cash_available", "buying_power", "margin_usage", "target_reserve", "capital_state"),
        ),
        "candidates": _compact(candidates, list_limit=10),
        "investor_dna": _pick(
            dataset.get("investor_dna"),
            (
                "native_dna",
                "environment_fit",
                "style_drift",
                "risk_patterns",
                "summary",
                "security_compatibility",
            ),
        ),
        "events": _compact(_events_for_report(dataset.get("events"), dataset.get("as_of")), list_limit=10),
        "watchlist": watchlist,
    }
    if isinstance(optimized["investor_dna"], dict):
        for key in ("native_dna", "risk_patterns"):
            if key in optimized["investor_dna"]:
                optimized["investor_dna"][key] = _without_amounts(optimized["investor_dna"][key])
    if candidates_withheld:
        optimized["candidates_withheld_count"] = candidates_withheld
    optimized = _compact(optimized, list_limit=10)
    optimized["portfolio"] = _compact_section(portfolio, "positions")
    optimized["watchlist"] = _compact_section(watchlist, "items")

    optimized_text = json.dumps(optimized, ensure_ascii=False, separators=(",", ":"))
    if len(optimized_text) > max_chars:
        # Second pass for unusually large nested objects. Keep a strict hard cap
        # by progressively clipping serialized section payloads, never by adding
        # model-generated summaries.
        for key in ("market", "investor_dna", "portfolio", "events", "candidates", "watchlist"):
            value = optimized.get(key)
            if value is None:
                continue
            section = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            if len(section) > 5_000:
                truncated = {
                    "status": "TRUNCATED_BY_CONTEXT_OPTIMIZER",
                    "preview": _clip_string(section, 5_000),
                }
                # market.coverage is the last key of market and would be cut off in the preview (#1991):
                # which series are missing must reach the AI even on a truncated day. Nothing is filled in.
                if key == "market" and isinstance(value, dict) and "coverage" in value:
                    truncated["coverage"] = value["coverage"]
                optimized[key] = truncated
            optimized_text = json.dumps(optimized, ensure_ascii=False, separators=(",", ":"))
            if len(optimized_text) <= max_chars:
                break

    if len(optimized_text) > max_chars:
        optimized["optimizer_warning"] = "optimized payload exceeded hard cap; low-priority sections removed"
        for key in ("watchlist", "candidates", "events"):
            optimized[key] = None
            optimized_text = json.dumps(optimized, ensure_ascii=False, separators=(",", ":"))
            if len(optimized_text) <= max_chars:
                break

    raw_chars = len(raw_text)
    optimized_chars = len(optimized_text)
    diagnostics = {
        "raw_dataset_chars": raw_chars,
        "optimized_prompt_chars": optimized_chars,
        "reduction_ratio": round(1 - (optimized_chars / raw_chars), 4) if raw_chars else 0.0,
        "estimated_input_tokens": max(1, round(optimized_chars / 4)),
        "hard_cap_chars": max_chars,
        "status": "OK" if optimized_chars <= max_chars else "OVER_LIMIT",
    }
    return optimized, diagnostics
