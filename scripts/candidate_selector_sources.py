from __future__ import annotations

import argparse
import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from scripts.candidate_selector import build_selector, load_config, parse_as_of
from scripts.morning_dataset.providers import PortfolioProvider, WatchlistProvider

# Research date contract (#1122 slice C): only explicitly declared dates count.
# (1) front matter ``as_of`` -> (2) a labelled date in the body -> (3) None.
# Unlabelled ISO dates in prose (source dates, share-count base dates,
# generation dates) are never used as the research date.
# The label must not be the tail of a longer word: ``(?<!\w)`` rejects a
# letter, digit, ``_``, kanji or kana right before it, so ``dataset_as_of:``,
# ``price_as_of:``, ``次回更新日：`` and ``再評価日：`` are not research dates,
# while a label after line start, whitespace, ``*``, ``-`` or ``|`` still is.
# ``最終更新日`` is listed whole because its ``更新日`` follows ``終``.
LABELED_DATE_RE = re.compile(
    r"(?<!\w)(?:最終更新日?|更新日|評価日|as_of|updated(?:_at)?)[*_\s]*[:：][*_\s]*(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
# Tokyo Stock Exchange style code: leading digit, then digits or upper-case
# letters (e.g. 6232, 278A). Only explicitly declared values are accepted.
SECURITY_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}$")
COMPARISON_SOURCE = "RESEARCH_COMPARISON"


def _empty_signals() -> dict[str, None]:
    return {
        "investment_relevance": None,
        "change_signal": None,
        "research_gap": None,
        "theme_relevance": None,
        "valuation_interest": None,
    }


def _empty_signal_reasons() -> dict[str, list[str]]:
    return {key: [] for key in _empty_signals()}


def candidate_record(
    *,
    company_name: str,
    security_code: str | None,
    source: str,
    reason: str,
    research_status: str = "NOT_STARTED",
    last_researched_at: str | None = None,
    owner_pick: bool = False,
    owner_pick_note: str | None = None,
) -> dict[str, Any]:
    return {
        "security_code": security_code,
        "company_name": company_name,
        "candidate_sources": [source],
        "source_reasons": {source: [reason]},
        "owner_pick": owner_pick,
        "owner_pick_note": owner_pick_note,
        "signals": _empty_signals(),
        "signal_reasons": _empty_signal_reasons(),
        "research_status": research_status,
        "last_researched_at": last_researched_at,
        "updated_at": None,
    }


def normalize_name(value: str) -> str:
    text = unicodedata.normalize("NFKC", value)
    text = re.sub(r"[（(]\s*\d{4}\s*[)）]", "", text)
    text = re.sub(r"\s+", "", text)
    return text.strip()


def _title_from_markdown(path: Path, text: str) -> str:
    match = H1_RE.search(text)
    if match:
        title = match.group(1).strip()
        title = re.sub(r"^[🏢📊📈🔬]+\s*", "", title)
        return re.sub(r"[（(]\s*\d{4}\s*[)）].*$", "", title).strip()
    stem = path.stem
    stem = re.sub(r"^\d{4}[-_]", "", stem)
    return stem.replace("_", " ").replace("-", " ").strip()


def _valid_iso_date(value: str) -> str | None:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _research_date(text: str) -> str | None:
    """Return the explicitly declared research date, or ``None``.

    Order: front matter ``as_of`` (valid calendar date only), then the first
    valid labelled date in the text. An invalid front-matter value falls
    through to the labelled dates; an invalid labelled date is skipped.
    """
    front_matter = _front_matter_date(text)
    if front_matter is not None:
        return front_matter
    for match in LABELED_DATE_RE.finditer(text):
        value = _valid_iso_date(match.group(1))
        if value is not None:
            return value
    return None


def _front_matter_lines(text: str) -> list[str] | None:
    """Return the lines of a leading ``---`` front-matter block, if any."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return lines[1:index]
    return None


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1].strip()
    return value


def _front_matter_value(lines: list[str], key: str) -> str | list[str] | None:
    """Read one top-level key from a simple front-matter block.

    Supports a scalar (``key: value``), an inline list (``key: [a, "b"]``)
    and a block list (``key:`` followed by ``- a`` lines). Anything else is
    returned as a scalar string so callers can reject it explicitly.
    """
    prefix = re.compile(rf"^{re.escape(key)}\s*:(.*)$")
    for index, line in enumerate(lines):
        match = prefix.match(line)
        if not match:
            continue
        raw = match.group(1).strip()
        if raw.startswith("[") and raw.endswith("]"):
            inner = raw[1:-1].strip()
            return [_unquote(item) for item in inner.split(",")] if inner else []
        if raw:
            return _unquote(raw)
        items: list[str] = []
        for follow in lines[index + 1:]:
            item = re.match(r"^\s+-\s*(.*)$", follow)
            if item:
                items.append(_unquote(item.group(1)))
                continue
            if follow.strip() == "":
                continue
            break
        return items if items else None
    return None


def explicit_subject_securities(text: str) -> list[str]:
    """Return explicitly declared ``subject_securities`` codes.

    Only the front-matter list is read; prose digits, file names and headings
    are never used. Malformed, duplicate or non-string elements are dropped
    individually, and a non-list value yields no codes.
    """
    lines = _front_matter_lines(text)
    if lines is None:
        return []
    value = _front_matter_value(lines, "subject_securities")
    if not isinstance(value, list):
        return []
    codes: list[str] = []
    for item in value:
        if not SECURITY_CODE_RE.match(item) or item in codes:
            continue
        codes.append(item)
    return codes


def _front_matter_date(text: str) -> str | None:
    """Return a valid front-matter ``as_of`` date, or ``None``."""
    lines = _front_matter_lines(text)
    value = _front_matter_value(lines, "as_of") if lines is not None else None
    if isinstance(value, str):
        return _valid_iso_date(value)
    return None


def _front_matter_as_of(text: str) -> str:
    return _front_matter_date(text) or "UNKNOWN"


def research_index_candidates(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    comparison_rows: list[dict[str, Any]] = []
    if not root.is_dir():
        return rows
    for path in sorted(root.glob("*/*.md")):
        if path.name.lower() == "readme.md":
            continue
        text = path.read_text(encoding="utf-8")
        # A theme/comparison note is not a company, even when its year or
        # discussed tickers look like a four-digit security code. Do not use
        # arbitrary prose digits. For company notes, use an explicit H1 ticker
        # or the established NNNN-name.md filename convention; do not reject
        # any numeric range because valid tickers can overlap calendar years.
        name = _title_from_markdown(path, text)
        heading = H1_RE.search(text)
        heading_code = (
            re.search(r"[（(]\s*(\d{4})\s*[)）]", heading.group(1))
            if heading else None
        )
        filename_code = re.match(r"^(\d{4})[-_]", path.stem)
        theme_directory = path.parent.name.casefold() in {
            "themes", "theme", "sectors", "sector", "industries", "industry",
        }
        theme_title = any(word in name for word in ("比較", "テーマ", "業界", "セクター"))
        theme_filename = bool(re.search(
            r"(?:^|[-_])(?:theme|themes|comparison|sector|industry)(?:$|[-_])",
            path.stem, re.IGNORECASE,
        ))
        theme_note = theme_directory or theme_title or theme_filename
        if theme_note:
            code = None
        elif heading_code:
            code = heading_code.group(1)
        elif filename_code:
            code = filename_code.group(1)
        else:
            code = None
        researched_at = _research_date(text)
        status = "CURRENT" if researched_at else "STALE"
        reason = f"Company Research exists: {path.as_posix()}"
        if not researched_at:
            reason += " (freshness date unavailable)"
        rows.append(
            candidate_record(
                company_name=name,
                security_code=code,
                source="RESEARCH_INDEX",
                reason=reason,
                research_status=status,
                last_researched_at=researched_at,
            )
        )
        if theme_note:
            # A comparison note is linked only to securities it explicitly
            # declares. It is not individual Company Research, so the row
            # stays NOT_STARTED without a research date and never promotes a
            # candidate to CURRENT; an existing RESEARCH_INDEX row keeps its
            # own status/date when merged.
            as_of = _front_matter_as_of(text)
            for subject in explicit_subject_securities(text):
                comparison_rows.append(
                    candidate_record(
                        company_name=subject,
                        security_code=subject,
                        source=COMPARISON_SOURCE,
                        reason=(
                            f"Comparison research only (not individual Company Research): "
                            f"{path.as_posix()} (as_of={as_of})"
                        ),
                        research_status="NOT_STARTED",
                        last_researched_at=None,
                    )
                )
    # Comparison rows come last so a same-code company note supplies the
    # display name when candidates are merged.
    return rows + comparison_rows


def research_name_map(rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    ambiguous: set[str] = set()
    for row in rows:
        code = row.get("security_code")
        if not code or "RESEARCH_INDEX" not in (row.get("candidate_sources") or []):
            continue
        key = normalize_name(str(row.get("company_name") or ""))
        if not key:
            continue
        if key in mapping and mapping[key] != code:
            ambiguous.add(key)
        else:
            mapping[key] = str(code)
    for key in ambiguous:
        mapping.pop(key, None)
    return mapping


def _resolve_code(name: str, mapping: dict[str, str]) -> str | None:
    return mapping.get(normalize_name(name))


def _provider_status(result: Any, count: int) -> dict[str, Any]:
    payload = result.metadata()
    payload["count"] = count
    return payload


def portfolio_candidates(path: Path, *, as_of: date, code_map: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    result = PortfolioProvider(path=path, today=as_of).collect()
    rows: list[dict[str, Any]] = []
    data = result.data or {}
    for position in data.get("positions") or []:
        name = str(position.get("name") or "").strip()
        if not name:
            continue
        code = position.get("security_code") or _resolve_code(name, code_map)
        details = str(position.get("details") or "").strip()
        # This source is a dated snapshot, not a live broker position.
        # Preserve the source observation date and freshness verdict wherever
        # the row is reused (shortlist, Morning AI prompt, or report).
        snapshot_date = str(result.as_of) if result.as_of is not None else "UNKNOWN"
        reason = (
            f"Portfolio snapshot holding (as_of={snapshot_date}; "
            f"source_status={result.status}; NOT current-position verification)"
        ) + (f" ({details})" if details else "")
        rows.append(
            candidate_record(
                company_name=name,
                security_code=str(code) if code else None,
                source="PORTFOLIO",
                reason=reason,
            )
        )
    return rows, _provider_status(result, len(rows))


def watchlist_candidates(path: Path, *, as_of: date, code_map: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    result = WatchlistProvider(path=path, today=as_of).collect()
    rows: list[dict[str, Any]] = []
    data = result.data or {}
    for item in data.get("items") or []:
        explicit_name = str(item.get("name") or "").strip()
        text = str(item.get("text") or item.get("reason") or "").strip()
        name = explicit_name or text
        if not name:
            continue
        code = item.get("security_code") or _resolve_code(name, code_map)
        rows.append(
            candidate_record(
                company_name=name,
                security_code=str(code) if code else None,
                source="WATCHLIST",
                reason=str(item.get("reason") or text),
            )
        )
    return rows, _provider_status(result, len(rows))


def load_owner_picks(path: Path | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if path is None or not path.is_file():
        return [], {"status": "MISSING", "source_reference": str(path) if path else None, "reason": "owner-pick source not configured", "count": 0}
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("owner_picks") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise ValueError("owner-pick source must be a list or an object with owner_picks list")
    rows: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each owner pick must be an object")
        name = str(item.get("company_name") or "").strip()
        if not name:
            raise ValueError("owner pick company_name is required")
        rows.append(
            candidate_record(
                company_name=name,
                security_code=str(item["security_code"]).strip() if item.get("security_code") else None,
                source="OWNER_PICK",
                reason=str(item.get("reason") or "Explicit Owner Pick"),
                owner_pick=True,
                owner_pick_note=str(item.get("note") or item.get("reason") or "").strip() or None,
            )
        )
    return rows, {"status": "OK", "source_reference": str(path), "reason": None, "count": len(rows)}


def build_source_candidates(
    *,
    current_status: Path,
    research_root: Path,
    owner_picks: Path | None,
    as_of: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    research_rows = research_index_candidates(research_root)
    code_map = research_name_map(research_rows)
    portfolio_rows, portfolio_status = portfolio_candidates(current_status, as_of=as_of, code_map=code_map)
    watchlist_rows, watchlist_status = watchlist_candidates(current_status, as_of=as_of, code_map=code_map)
    owner_rows, owner_status = load_owner_picks(owner_picks)
    rows = [*owner_rows, *portfolio_rows, *watchlist_rows, *research_rows]
    status = {
        "OWNER_PICK": owner_status,
        "PORTFOLIO": portfolio_status,
        "WATCHLIST": watchlist_status,
        "RESEARCH_INDEX": {
            "status": "OK" if research_root.is_dir() else "MISSING",
            "source_reference": str(research_root),
            "reason": None if research_root.is_dir() else "company research directory not found",
            "count": sum(1 for row in research_rows if "RESEARCH_INDEX" in row["candidate_sources"]),
        },
    }
    return rows, status


def render_shortlist(result: dict[str, Any], *, top_n: int) -> str:
    lines = ["# Research Candidate Shortlist", "", f"> as_of: {result['as_of']}", ""]
    lines += ["## Owner Picks", ""]
    owner_picks = result.get("owner_picks") or []
    if owner_picks:
        for row in owner_picks:
            code = f" ({row['security_code']})" if row.get("security_code") else ""
            lines.append(f"- {row['company_name']}{code} — {row['selection_reason']}")
    else:
        lines.append("- なし")
    lines += ["", f"## Ranked Candidates Top {top_n}", ""]
    for index, row in enumerate((result.get("ranked_candidates") or [])[:top_n], start=1):
        code = f" ({row['security_code']})" if row.get("security_code") else ""
        priority = "N/A" if row.get("total_priority") is None else f"{row['total_priority']:.2f}"
        lines.append(f"{index}. {row['company_name']}{code} — priority {priority} — {row['selection_reason']}")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build #108 candidate inputs from repository SSoT sources")
    parser.add_argument("--current-status", type=Path, default=Path("Current_Status.md"))
    parser.add_argument("--research-root", type=Path, default=Path("03_Companies"))
    parser.add_argument("--owner-picks", type=Path, default=Path("data/candidates/owner-picks.json"))
    parser.add_argument("--config", type=Path, default=Path("data/config/candidate-selector-v1.json"))
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", type=Path, default=Path("data/generated/public/candidate-selector.json"))
    parser.add_argument("--shortlist", type=Path, default=Path("data/generated/public/candidate-selector-shortlist.md"))
    parser.add_argument("--top-n", type=int, default=10)
    args = parser.parse_args()

    as_of = parse_as_of(args.as_of)
    rows, source_status = build_source_candidates(
        current_status=args.current_status,
        research_root=args.research_root,
        owner_picks=args.owner_picks,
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
