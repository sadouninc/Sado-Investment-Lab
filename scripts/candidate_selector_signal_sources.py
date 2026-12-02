from __future__ import annotations

import argparse
import json
import math
from datetime import date
from pathlib import Path
from typing import Any

from scripts.candidate_selector import build_selector, load_config, parse_as_of
from scripts.candidate_selector_sources import build_source_candidates, candidate_record, render_shortlist

SOURCE_FILES = {
    "NEWS_THEME": Path("data/candidates/news-theme.json"),
    "EARNINGS_CHANGE": Path("data/candidates/earnings-change.json"),
    "QUANT_VALUATION": Path("data/candidates/quant-valuation.json"),
}

ALLOWED_SIGNALS = {
    "NEWS_THEME": {"investment_relevance", "change_signal", "theme_relevance"},
    "EARNINGS_CHANGE": {"investment_relevance", "change_signal", "valuation_interest"},
    "QUANT_VALUATION": {"investment_relevance", "valuation_interest"},
}


MAX_REJECTED_DETAILS = 50
# Fields of a structured signal row that date its evidence (#1234): the
# publication date of the primary material and the row's own update date.
EVIDENCE_DATE_FIELDS = ("disclosed_at", "updated_at")


class InvalidRow(ValueError):
    """A single structured candidate row is invalid and must be dropped."""


def _score(value: Any, *, field: str) -> float | None:
    if value is None:
        return None
    # bool is a subclass of int; a true/false flag is not a 0..100 score.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRow(f"{field} must be null or a number within 0..100")
    if isinstance(value, float) and not math.isfinite(value):
        raise InvalidRow(f"{field} must be finite")
    if not 0 <= value <= 100:
        raise InvalidRow(f"{field} must be null or within 0..100")
    return float(value)


def _optional_text(value: Any, *, field: str) -> str | None:
    """Return stripped text, or None when the field is missing/null/blank.

    A non-string value (list, object, number, bool) is rejected instead of being
    turned into a plausible-looking string such as "['x']" (#1169).
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidRow(f"{field} must be a string")
    return value.strip() or None


def _required_text(value: Any, *, field: str) -> str:
    text = _optional_text(value, field=field)
    if text is None:
        raise InvalidRow(f"{field} is required")
    return text


def _security_code(value: Any) -> str | None:
    # A bare JSON integer such as 6758 is a common way to write a code; keep
    # accepting it as its decimal text. bool is a subclass of int and is not a code.
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            raise InvalidRow("security_code must be a string or a non-negative integer")
        return str(value)
    if value is not None and not isinstance(value, str):
        raise InvalidRow("security_code must be a string or a non-negative integer")
    return _optional_text(value, field="security_code")


def _reject_json_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant is not allowed: {name}")


def _status(
    *,
    status: str,
    path: Path | None,
    reason: str | None,
    reason_code: str | None,
    count: int,
    rejected: list[dict[str, Any]] | None = None,
    rejected_count: int = 0,
) -> dict[str, Any]:
    return {
        "status": status,
        "source_reference": str(path) if path else None,
        "reason": reason,
        "reason_code": reason_code,
        "count": count,
        "rejected": list(rejected or []),
        "rejected_count": rejected_count,
    }


def _evidence_dates(item: dict[str, Any]) -> dict[str, Any]:
    """Raw date fields of the row, copied as given (validated by the selector).

    A malformed date never rejects the row: it only leaves that piece of
    evidence undated, so the candidate is kept but not counted as fresh.
    """
    return {field: item.get(field) for field in EVIDENCE_DATE_FIELDS if item.get(field) is not None}


def _build_row(item: Any, *, source: str, reference: str | None = None) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise InvalidRow("candidate must be an object")
    name = _required_text(item.get("company_name"), field="company_name")
    reason = _required_text(item.get("reason"), field="reason")
    scores = item.get("signals")
    if scores is None:
        scores = {}
    if not isinstance(scores, dict):
        raise InvalidRow("signals must be an object")
    signal_reasons = item.get("signal_reasons")
    if signal_reasons is None:
        signal_reasons = {}
    if not isinstance(signal_reasons, dict):
        raise InvalidRow("signal_reasons must be an object")
    unexpected = set(scores) - ALLOWED_SIGNALS[source]
    if unexpected:
        raise InvalidRow(f"unsupported signals: {sorted(str(key) for key in unexpected)}")
    # Validate every signal before building the row, so an invalid value never
    # leaves a partially-filled (null/0) row behind.
    values = {key: _score(scores.get(key), field=f"{source}.{key}") for key in ALLOWED_SIGNALS[source]}
    # A reason is only shown for a scored signal, so only those values are
    # type-checked; a reason attached to a null signal stays ignored as before.
    details: dict[str, str] = {}
    for key in ALLOWED_SIGNALS[source]:
        if values[key] is None:
            continue
        raw = signal_reasons.get(key)
        if raw is not None and not isinstance(raw, str):
            raise InvalidRow(f"signal_reasons.{key} must be a string")
        details[key] = str(raw or reason).strip()

    code = _security_code(item.get("security_code"))
    updated_at = _optional_text(item.get("updated_at"), field="updated_at")
    row = candidate_record(
        company_name=name,
        security_code=code,
        source=source,
        reason=reason,
    )
    for key in ALLOWED_SIGNALS[source]:
        value = values[key]
        row["signals"][key] = value
        if value is not None:
            row["signal_reasons"][key] = [details[key]]
    row["updated_at"] = updated_at
    row["evidence_sources"] = [
        {"source": source, "reference": reference, "dates": _evidence_dates(item)}
    ]
    return row


def load_structured_candidates(path: Path | None, *, source: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if source not in ALLOWED_SIGNALS:
        raise ValueError(f"unsupported source: {source}")
    if path is None or not path.is_file():
        return [], _status(
            status="MISSING",
            path=path,
            reason="structured candidate source not found",
            reason_code="NOT_FOUND",
            count=0,
        )

    try:
        text = path.read_text(encoding="utf-8")
        payload = json.loads(text, parse_constant=_reject_json_constant)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        return [], _status(
            status="MISSING",
            path=path,
            reason=f"{source} source is unreadable or not valid JSON: {type(exc).__name__}",
            reason_code="INVALID_SOURCE",
            count=0,
        )
    items = payload.get("candidates") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return [], _status(
            status="MISSING",
            path=path,
            reason=f"{source} source must be a list or object with candidates list",
            reason_code="INVALID_SOURCE",
            count=0,
        )

    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    rejected_count = 0
    for index, item in enumerate(items):
        try:
            rows.append(_build_row(item, source=source, reference=f"{path.as_posix()}#candidates[{index}]"))
        except InvalidRow as exc:
            rejected_count += 1
            if len(rejected) < MAX_REJECTED_DETAILS:
                rejected.append({"index": index, "reason": str(exc)})

    if rejected_count and not rows:
        return [], _status(
            status="MISSING",
            path=path,
            reason=f"{source} source has no valid candidates: all {rejected_count} rows rejected",
            reason_code="INVALID_SOURCE",
            count=0,
            rejected=rejected,
            rejected_count=rejected_count,
        )
    if rejected_count:
        return rows, _status(
            status="PARTIAL",
            path=path,
            reason=f"{source} source rejected {rejected_count} of {len(items)} rows",
            reason_code="ROWS_REJECTED",
            count=len(rows),
            rejected=rejected,
            rejected_count=rejected_count,
        )
    return rows, _status(status="OK", path=path, reason=None, reason_code=None, count=len(rows))


def build_all_candidate_sources(
    *,
    current_status: Path,
    research_root: Path,
    owner_picks: Path | None,
    news_theme: Path | None,
    earnings_change: Path | None,
    quant_valuation: Path | None,
    as_of: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows, status = build_source_candidates(
        current_status=current_status,
        research_root=research_root,
        owner_picks=owner_picks,
        as_of=as_of,
    )
    signal_paths = {
        "NEWS_THEME": news_theme,
        "EARNINGS_CHANGE": earnings_change,
        "QUANT_VALUATION": quant_valuation,
    }
    for source, path in signal_paths.items():
        source_rows, source_status = load_structured_candidates(path, source=source)
        rows.extend(source_rows)
        status[source] = source_status
    return rows, status


def main() -> int:
    parser = argparse.ArgumentParser(description="Build #108 candidate selector from all v1 source adapters")
    parser.add_argument("--current-status", type=Path, default=Path("Current_Status.md"))
    parser.add_argument("--research-root", type=Path, default=Path("03_Companies"))
    parser.add_argument("--owner-picks", type=Path, default=Path("data/candidates/owner-picks.json"))
    parser.add_argument("--news-theme", type=Path, default=SOURCE_FILES["NEWS_THEME"])
    parser.add_argument("--earnings-change", type=Path, default=SOURCE_FILES["EARNINGS_CHANGE"])
    parser.add_argument("--quant-valuation", type=Path, default=SOURCE_FILES["QUANT_VALUATION"])
    parser.add_argument("--config", type=Path, default=Path("data/config/candidate-selector-v1.json"))
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", type=Path, default=Path("data/generated/public/candidate-selector.json"))
    parser.add_argument("--shortlist", type=Path, default=Path("data/generated/public/candidate-selector-shortlist.md"))
    parser.add_argument("--top-n", type=int, default=10)
    args = parser.parse_args()

    as_of = parse_as_of(args.as_of)
    rows, source_status = build_all_candidate_sources(
        current_status=args.current_status,
        research_root=args.research_root,
        owner_picks=args.owner_picks,
        news_theme=args.news_theme,
        earnings_change=args.earnings_change,
        quant_valuation=args.quant_valuation,
        as_of=as_of,
    )
    result = build_selector(rows, config=load_config(args.config), as_of=as_of)
    result["source_status"] = source_status
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.shortlist.parent.mkdir(parents=True, exist_ok=True)
    args.shortlist.write_text(render_shortlist(result, top_n=max(1, args.top_n)), encoding="utf-8")
    print(f"Candidate sources: {len(rows)} records -> {len(result['candidates'])} canonical candidates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
