from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

from .providers.watchlist import REASON_HOLDING, REASON_LABELS

DEFAULT_MAX_CHARS = 40_000
DEFAULT_LIST_LIMIT = 10
DEFAULT_STRING_LIMIT = 1_500
# Holdings and watch items are lists of securities: dropping a row silently hides a position.
SECURITY_ROW_LIMIT = 40
_REASON_SEPARATOR = "・"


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


def _holdings_are_current(dataset: dict[str, Any]) -> bool:
    """True only when every portfolio row of source_status says OK or PARTIAL.

    STALE, MISSING, no row at all, or an unreadable row is not evidence of current holdings.
    """
    statuses = dataset.get("source_status")
    rows = [
        row for row in (statuses if isinstance(statuses, list) else [])
        if isinstance(row, dict) and row.get("name") == "portfolio"
    ]
    return bool(rows) and all(row.get("status") in ("OK", "PARTIAL") for row in rows)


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


def _compact_section(section: Any, rows_key: str) -> Any:
    """Compact a section, keeping up to SECURITY_ROW_LIMIT rows and the count of the rest."""
    result = _compact(section)
    if isinstance(section, dict) and isinstance(section.get(rows_key), list):
        rows = section[rows_key]
        result[rows_key] = [_compact(row) for row in rows[:SECURITY_ROW_LIMIT]]
        if len(rows) > SECURITY_ROW_LIMIT:
            result[f"{rows_key}_omitted_count"] = len(rows) - SECURITY_ROW_LIMIT
    return result


def optimize_dataset(dataset: dict[str, Any], *, max_chars: int = DEFAULT_MAX_CHARS) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create a compact, deterministic AI input from Morning Dataset.

    The optimizer removes bulky raw/history payloads and keeps only current-day
    facts/features useful for morning reasoning. It never invents or summarizes
    missing facts; omitted data is reported in optimizer diagnostics.

    Holdings that are not current (#1465) are not forwarded: only their count is.
    """
    raw_text = json.dumps(dataset, ensure_ascii=False, separators=(",", ":"))

    portfolio = _pick(dataset.get("portfolio"), ("positions", "exposure", "pnl"))
    watchlist = dataset.get("watchlist")
    if not _holdings_are_current(dataset):
        portfolio = _withhold_portfolio(portfolio)
        watchlist = _withhold_holding_items(watchlist)

    optimized: dict[str, Any] = {
        "schema_version": dataset.get("schema_version"),
        "generated_at": dataset.get("generated_at"),
        "as_of": dataset.get("as_of"),
        "data_quality": deepcopy(dataset.get("data_quality")),
        "warnings": _compact(dataset.get("warnings") or [], list_limit=10),
        "source_status": _compact(dataset.get("source_status") or [], list_limit=20),
        "market": _pick(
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
        ),
        "portfolio": portfolio,
        "capital": _pick(
            dataset.get("capital"),
            ("cash_available", "buying_power", "margin_usage", "target_reserve", "capital_state"),
        ),
        "candidates": _compact(dataset.get("candidates"), list_limit=10),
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
        "events": _compact(dataset.get("events"), list_limit=10),
        "watchlist": watchlist,
    }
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
                optimized[key] = {
                    "status": "TRUNCATED_BY_CONTEXT_OPTIMIZER",
                    "preview": _clip_string(section, 5_000),
                }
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
