"""#1395 S1: security -> direct / indirect evidence read model.

担当: 🪐ソラ（SORA_SCHEDULED）

For every security code found in the already-supplied data, collect

* ``direct``   - evidence that names the security itself,
* ``indirect`` - evidence attached to something the security is related to,
  reached by following exactly ONE row of ``data/research/security-relations.json``
  (the row is kept in ``via``),
* ``upcoming`` - dated events on or after ``as_of`` (own, or via one relation),
* ``relations`` - #1441 (#1395 S6): every valid relation row naming the
  security, newest ``observed_at`` first. Same fields as ``via`` plus
  ``linked_items``: how many of this security's ``indirect`` / ``upcoming``
  items were reached through that row (0 is not "no impact"). Empty when the
  relations file cannot be read; ``research_scope`` says which it is,
* ``coverage`` - per source: OK / STALE / MISSING / NOT_APPLICABLE and the
  source's last date (the same for every security: it describes the source).
  #1636: ``security_confirmed`` is added per security only when a readable
  source states a valid ``confirmed_security_codes`` list (true = the supplier
  checked this security in primary sources). No key means unknown, never false.
  #1967: an ``events:*`` source may list ``security_checks`` (what the supplier
  found when it looked for the security's next date: ``DATE_POSTED`` /
  ``DATE_NOT_POSTED`` / ``UNREACHABLE``, with ``checked_at`` and ``source_url``);
  the newest valid row per code is added as ``security_check`` on that
  security's row, and the source row counts ``security_checks_valid`` /
  ``security_checks_invalid`` (or ``security_checks_error``). No key means
  "not checked this time". #1969: a row whose ``checked_at`` is after the end
  of the ``as_of`` day (JST) or whose ``source_url`` is not exactly one
  ``https://`` URL (no trailing newline) is invalid. It never changes ``security_confirmed``,
  ``upcoming`` or the source status.
  #1971: an ``upcoming`` event whose row has ``scheduled_at`` (a datetime with
  a time zone, on the row's ``date`` if it has one) also carries
  ``event_scheduled_at`` in JST - the time the company stated as planned,
  never guessed. Other ``scheduled_at`` values keep the event without a time
  and are counted as ``scheduled_at_invalid`` on the source row,
* ``research_scope`` - #1411 (#1395 S3b): how far THIS security has been
  researched, kept apart from the source status. ``relations`` counts the
  valid relation rows naming the security (``CURATED`` / ``NOT_CURATED``, or
  ``UNKNOWN`` with a reason when the relations file cannot be read);
  ``direct_by_source`` counts the security's own evidence per source, 0
  included, next to that source's status so that 0 from a STALE / MISSING
  source is never read as "nothing there",
* ``hypotheses`` - #1419 (#1395 S5a): the investment hypotheses naming the
  security, one entry per hypothesis and never netted. The conditions
  (``must_happen`` / ``invalidation_conditions``) are copied from the file and
  ``evidence`` is the existing status row of ``scripts.investment_hypotheses``
  plus ``observations`` (#1431: exactly the observations it counted, newest
  first, with stance, source and note); whether a hypothesis has failed is NOT judged here. Top-level
  ``hypotheses_source`` says whether the files could be read, so that
  "could not read" is never taken for "no hypothesis". With a past
  ``--as-of`` only ``evidence`` is point-in-time: the texts are always the
  CURRENT revision of the file (``revised_at`` may be later than ``as_of``).
  ``owner_summary`` (#1888) is the file's Owner-facing summary, copied unchanged, or ``null``.
  ``leading_indicators`` and ``checkpoints`` (#1952) are the file's lists, copied
  unchanged (never trimmed, reordered or filled in): ``leading_indicators`` is
  always a list (empty = not set yet), ``checkpoints`` is ``null`` when the file
  has none.
  The discovery registry is read the same way: its current revision is used,
  so rows whose ``discovered_at`` is later than ``as_of`` are listed too (#1690).
* ``discovery_records`` - #1395 S-DR: the rows of the discovery registry
  (``DISCOVERY_REGISTRY_PATH``, discovery-registry-v1) naming the security:
  the research state, when it was found, the original research
  (``origin_url``, the registry's ``origin_ref``) and the note. Who found it
  (``discovered_by``) stays in the registry and is not passed on, like the
  proposer of a hypothesis. The registry only ADDS securities to the
  population; it is never evidence and never fills ``direct`` / ``indirect`` /
  ``upcoming`` / ``hypotheses``.
  ``research_scope.discovery_status`` says ``DISCOVERED_ONLY`` when the security is
  in the index only because of the registry (researched, but nothing for the
  pre-purchase check has been supplied yet - never "no risk"), ``LISTED``
  when it also has other rows, ``NOT_LISTED`` when the readable registry does
  not name it, and ``UNKNOWN`` (with a reason) when the registry cannot be
  read. Top-level ``discovery_registry`` says whether the file could be read
  and how many rows were excluded at load time.

Inputs (closed list): ``SOURCE_PATHS``, ``EVENTS_DIR``, ``HYPOTHESES_DIR``,
``HYPOTHESIS_LEDGER_PATH`` and ``DISCOVERY_REGISTRY_PATH`` below. A security's
``name`` is taken only from these records (e.g. a developing-signal COMPANY
entity's optional ``name``, #1495), first source read wins; the discovery
registry is read last, so its ``name`` is used only when no other record
names the security.

This is a read model only: nothing is fetched, nothing is collected. It never
reads the Owner's own positions, executions or amounts (the input list above is
closed) nor passes on who proposed a hypothesis, and it never emits verdict labels,
buy/sell wording or composite scores. Fail-closed rules:

* an item without a source URL / repository reference is not emitted
  (counted in ``dropped``);
* a relation row without an http(s) ``source_url`` is excluded at load time
  (counted in ``relations.excluded``);
* a discovery registry row without an http(s) ``origin_ref`` is excluded at
  load time (counted in ``discovery_registry.excluded``);
* an unreadable source is ``MISSING`` in coverage - never "no risk";
* unknown values stay ``UNKNOWN`` / ``null`` and are never filled with a
  neutral value.

* ``research_feed`` - #1860 (#1647 S4): with ``--research-feed`` (the
  research-feed read model, docs/platform/research-feed-v1.md §5), up to
  ``RESEARCH_FEED_MAX_PER_SECURITY`` items whose ``tickers`` name the security,
  in the read model's order (``feed_published_at`` newest first), the values
  copied as they are. These are researchers' flashes BEFORE review: they are
  never evidence and never change ``direct`` / ``indirect`` / ``upcoming`` /
  ``coverage`` / ``research_scope`` / ``hypotheses`` of a security.
  Top-level ``research_feed_source`` is ``OK`` / ``UNAVAILABLE`` (with a
  reason; the build does not fail) / ``NOT_PROVIDED``; ``research_feed`` is
  ``null`` unless it is ``OK``, so that "could not read" is never "0 flashes".
* ``research_scope.feed_only`` - #1877 (#1647 S4): when the read model is
  ``OK``, a flash's ticker that matches ``SECURITY_CODE_RE`` is added to the
  index so that it can be looked up, even when no other source names it.
  Such a security has ``feed_only: true`` (every other security ``false``),
  empty ``direct`` / ``indirect`` / ``upcoming`` / ``relations`` /
  ``hypotheses`` / ``discovery_records``, ``name: null`` (the read model has no
  name; it is never guessed) and the usual ``coverage``. The flashes are still
  not evidence, and the values of every security that was already in the
  index stay exactly the same. Tickers that are not security codes are not
  added; ``research_feed_source.skipped_tickers`` counts them (distinct).
  ``NOT_PROVIDED`` / ``UNAVAILABLE`` add nothing.
* ``research_scope.check_only`` - #1995: a code in a valid ``security_checks``
  row (#1967) of a readable ``events:*`` source is added to the index last, so
  that it can be looked up even when no other source (the research flashes
  included) names it. Such a security has ``check_only: true`` (every other
  security ``false``), empty ``direct`` / ``indirect`` / ``upcoming`` /
  ``relations`` / ``hypotheses`` / ``discovery_records``, ``name: null`` and the
  usual ``coverage`` (the ``events:*`` row carries its ``security_check``). An
  invalid row, or a source that could not be read, adds nothing; the values of
  every other security stay exactly the same.

CLI::

    python3 -m scripts.risk_check.build_security_risk_index --output PATH [--as-of YYYY-MM-DD]
        [--research-feed READ_MODEL_JSON]
"""
from __future__ import annotations

import argparse
import json
import re
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

# The research-note reading rules are reused on purpose (#1395 handoff: "reuse
# candidate_selector_sources"), including two underscore helpers, so that the
# research date / title rules stay identical. tests/test_security_risk_index.py
# imports this module, so a rename there fails CI instead of passing silently.
from scripts.candidate_selector_sources import _research_date, _title_from_markdown, explicit_subject_securities
from scripts.evidence_provenance import ProvenanceLedger
from scripts.investment_hypotheses import HypothesisValidationError, build_hypothesis_status, load_hypotheses
from scripts.thesis_evidence_delta import CONTRADICTING, SUPPORTING, build_thesis_evidence_delta

SCHEMA_VERSION = 1
JST = timezone(timedelta(hours=9))
SECURITY_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}$")
HTTP_URL_RE = re.compile(r"^https?://\S+$")
HTTPS_URL_RE = re.compile(r"^https://\S+$")
# #1967: what a supplier found when it checked one security's next date.
SECURITY_CHECK_RESULTS = ("DATE_POSTED", "DATE_NOT_POSTED", "UNREACHABLE")

# Evidence older than this (days before as_of) is shown as STALE.
ITEM_STALE_AFTER_DAYS = 30
# A source whose last update is older than this (days before as_of) is STALE.
SOURCE_STALE_AFTER_DAYS = 7

NEWS_THEME = "news_theme"
EARNINGS_CHANGE = "earnings_change"
DEVELOPING_SIGNALS = "developing_signals"
RESEARCH_NOTES = "research_notes"
RELATIONS = "relations"
EVENT_PREFIX = "events:"

SOURCE_PATHS = {
    NEWS_THEME: "data/candidates/news-theme.json",
    EARNINGS_CHANGE: "data/candidates/earnings-change.json",
    DEVELOPING_SIGNALS: "data/signals/developing-signals.jsonl",
    RESEARCH_NOTES: "03_Companies",
    RELATIONS: "data/research/security-relations.json",
}
EVENTS_DIR = "data/events/sources"
HYPOTHESES_DIR = "data/research/hypotheses"
HYPOTHESIS_LEDGER_PATH = "data/research/evidence/ledger-v1.json"
# #1395 S-DR: securities found by the researchers (population only, not evidence).
DISCOVERY_REGISTRY_PATH = "data/research/discovery-registry.json"
DISCOVERY_SCHEMA = "discovery-registry-v1"
DISCOVERY_RESEARCH_STATES = {"HYPOTHESIS", "RESEARCH_ONLY", "WATCH"}
# Registry key -> emitted key. ``discovered_by`` is checked but not emitted.
DISCOVERY_EMITTED_KEYS = {
    "name": "name", "research_state": "research_state", "discovered_at": "discovered_at",
    "origin_ref": "origin_url", "note": "note",
}
DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Keys copied from the existing hypothesis status row (no recount, no verdict).
HYPOTHESIS_EVIDENCE_KEYS = (
    "supporting", "contradicting", "evidence_state", "latest_observation_date",
    "evidence_age_days", "next_check_date", "incomplete_fields",
)
REASON_MAX_CHARS = 200
# #1411: relations source states from which a per-security count can be read.
RELATIONS_READABLE = ("OK", "STALE")

RELATION_TYPES = {
    "SUPPLIER", "CUSTOMER", "COMPETITOR", "SAME_THEME",
    "EXECUTIVE", "REGULATED_BY", "PARTNER", "SHAREHOLDER",
}
DIRECTIONS = {"TO_AFFECTS_FROM", "FROM_AFFECTS_TO", "BOTH"}
# SECURITY = a TSE-listed code. The other types are matched against
# developing-signals ``related_entities`` by (type, id): COMPANY is a company
# without a TSE code (overseas / unlisted, e.g. NVIDIA), MACRO a macro factor.
TARGET_TYPES = {"SECURITY", "COMPANY", "PERSON", "POLICY", "THEME", "MACRO"}
CONFIDENCES = {"CONFIRMED", "SUPPORTING", "UNVERIFIED"}

# #1860 (#1647 S4): research flashes (research-feed read model, docs/platform/research-feed-v1.md §5).
RESEARCH_FEED_SCHEMA = "research-feed-read-model-v1"
RESEARCH_FEED_MAX_PER_SECURITY = 5
RESEARCH_FEED_EMITTED_KEYS = (
    "research_id", "revision", "status", "importance", "summary", "event_as_of",
    "recorded_at", "feed_published_at", "source_url", "hypothesis_impact", "open_questions",
)
RESEARCH_FEED_REQUIRED_STR = ("research_id", "status", "summary", "feed_published_at")

NOTICE = (
    "購入前リスクチェック用の根拠一覧（read model）。売買推奨・判定ラベル・点数ではない。"
    "項目がないこと、情報源が MISSING / STALE であることは「リスクなし」を意味しない。"
    "関係は1段だけたどる。"
)


# ---------------------------------------------------------------- helpers

def _parse_day(value: Any) -> date | None:
    """Return the calendar date (JST) of an ISO date / datetime string."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(JST)
    return parsed.date()


def _freshness(day: date | None, as_of: date) -> tuple[str, int | None]:
    if day is None:
        return "UNKNOWN", None
    age = (as_of - day).days
    return ("STALE" if age > ITEM_STALE_AFTER_DAYS else "FRESH"), age


def _source_status(last: date | None, as_of: date) -> tuple[str, str | None]:
    if last is None:
        return "STALE", "情報源に更新日がないため鮮度を確認できない"
    if (as_of - last).days > SOURCE_STALE_AFTER_DAYS:
        return "STALE", f"最終更新が {SOURCE_STALE_AFTER_DAYS} 日より前"
    return "OK", None


def _coverage(status: str, path: str, last: date | None, note: str | None = None, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "status": status,
        "path": path,
        "last_updated": last.isoformat() if last else None,
    }
    if note:
        row["note"] = note
    row.update(extra)
    return row


def _read_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "ファイルがない"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"読み込めない（{type(exc).__name__}）"


def _http_urls(*values: Any) -> list[str]:
    urls: list[str] = []
    for value in values:
        items = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, str) and HTTP_URL_RE.fullmatch(item.strip()) and item.strip() not in urls:
                urls.append(item.strip())
    return urls


def _item(
    *,
    kind: str,
    source: str,
    summary: str,
    as_of: date,
    source_url: str | None = None,
    source_urls: list[str] | None = None,
    source_ref: list[str] | None = None,
    occurred_at: str | None = None,
    fetched_at: str | None = None,
    freshness_basis: str = "occurred_at",
    **extra: Any,
) -> dict[str, Any]:
    if freshness_basis == "fetched_at":
        day = _parse_day(fetched_at)
    else:
        day = _parse_day(occurred_at) or _parse_day(fetched_at)
    freshness, age = _freshness(day, as_of)
    row: dict[str, Any] = {
        "kind": kind,
        "source": source,
        "summary": summary,
        "source_url": source_url,
        "source_urls": source_urls or ([source_url] if source_url else []),
        "source_ref": source_ref or [],
        "occurred_at": occurred_at,
        "fetched_at": fetched_at,
        "freshness": freshness,
        "age_days": age,
        # The supplying files do not state a confidence for these rows.
        # It is not inferred here.
        "confidence": "UNKNOWN",
    }
    row.update(extra)
    return row


def _entity_key(entity_type: str, entity_id: str) -> str:
    return f"{entity_type}:{entity_id}"


def _has_evidence(row: dict[str, Any]) -> bool:
    return bool(row.get("source_urls")) or bool(row.get("source_ref"))


def _security_check(raw: Any, as_of: date) -> tuple[str, datetime, dict[str, Any]] | None:
    """#1967: one ``security_checks`` row -> (code, checked instant, emitted row), or None if invalid.

    #1969: a ``checked_at`` after the end of the ``as_of`` day in JST is invalid, so a
    mistyped future time cannot hide every later correct check ("newest wins").
    """
    if not isinstance(raw, dict):
        return None
    code, result, checked_at, url = (raw.get(key) for key in ("code", "result", "checked_at", "source_url"))
    if not isinstance(code, str) or not SECURITY_CODE_RE.match(code):
        return None
    if result not in SECURITY_CHECK_RESULTS:
        return None
    if not isinstance(url, str) or not HTTPS_URL_RE.fullmatch(url):
        return None
    if not isinstance(checked_at, str) or "T" not in checked_at:
        return None
    try:
        at = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    if at > datetime.combine(as_of, time.max, tzinfo=JST):
        return None
    note = raw.get("note")
    return code, at, {
        "result": result,
        "checked_at": checked_at,
        "source_url": url,
        "note": note if isinstance(note, str) else None,
    }


def _event_scheduled_at(raw: dict[str, Any]) -> tuple[str | None, bool]:
    """#1971: an event row's ``scheduled_at`` -> (JST ISO 8601 or None, invalid).

    Only a string that reads as a datetime WITH a time zone is kept, converted to
    JST. When the row also has ``date``, the JST day of ``scheduled_at`` must be
    that day. A row without the key gives (None, False); any other value that
    fails (``null``, date only, no time zone, another day, not a string) gives
    (None, True). The time is never guessed or filled in.
    """
    if "scheduled_at" not in raw:
        return None, False
    value = raw["scheduled_at"]
    if not isinstance(value, str) or "T" not in value:
        return None, True
    try:
        at = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None, True
    if at.tzinfo is None:
        return None, True
    at = at.astimezone(JST)
    if raw.get("date") and _parse_day(raw.get("date")) != at.date():
        return None, True
    return at.isoformat(), False


class _Collector:
    def __init__(self, as_of: date) -> None:
        self.as_of = as_of
        self.direct: dict[str, list[dict[str, Any]]] = {}
        self.upcoming: dict[str, list[dict[str, Any]]] = {}
        # Keyed by _entity_key(type, id): a relation only reaches signals of the same type.
        self.entity_items: dict[str, list[dict[str, Any]]] = {}
        self.names: dict[str, str] = {}
        self.dropped: dict[str, int] = {}
        self.coverage: dict[str, dict[str, Any]] = {}
        self.security_linked_sources: set[str] = set()
        # #1636: source -> codes its supplier states it checked in primary sources.
        self.confirmed_codes: dict[str, set[str]] = {}
        # #1967: source -> code -> the newest valid ``security_checks`` row.
        self.security_checks: dict[str, dict[str, dict[str, Any]]] = {}

    def drop(self, source: str) -> None:
        self.dropped[source] = self.dropped.get(source, 0) + 1

    def name(self, code: str, value: Any) -> None:
        if isinstance(value, str) and value.strip() and code not in self.names:
            self.names[code] = value.strip()

    def confirmed(self, source: str, data: dict[str, Any]) -> None:
        """#1636: keep a readable source's ``confirmed_security_codes``.

        Only a list of valid codes is kept (``[]`` = none checked). A missing
        key, a non-list or any invalid element keeps the source unknown, so
        no security gets ``security_confirmed`` from it.
        """
        value = data.get("confirmed_security_codes")
        if not isinstance(value, list):
            return
        if not all(isinstance(code, str) and SECURITY_CODE_RE.match(code) for code in value):
            return
        self.confirmed_codes[source] = set(value)

    def checks(self, source: str, data: dict[str, Any]) -> dict[str, Any]:
        """#1967: keep a readable event source's per-security ``security_checks``.

        Returns the keys to add to the source's coverage row: nothing when the
        key is absent (the output stays exactly as before), ``security_checks_error``
        when it is not a list (no security gets a check from it), otherwise the
        valid / invalid row counts. Per code the newest ``checked_at`` wins (a
        tie goes to the later row). A check never changes ``security_confirmed``,
        ``upcoming`` or the source status: ``DATE_NOT_POSTED`` is not "no event".
        """
        if "security_checks" not in data:
            return {}
        value = data["security_checks"]
        if not isinstance(value, list):
            return {"security_checks_error": "security_checks がリストではない"}
        newest: dict[str, tuple[datetime, dict[str, Any]]] = {}
        valid = invalid = 0
        for raw in value:
            parsed = _security_check(raw, self.as_of)
            if parsed is None:
                invalid += 1
                continue
            valid += 1
            code, at, row = parsed
            if code not in newest or at >= newest[code][0]:
                newest[code] = (at, row)
        self.security_checks[source] = {code: row for code, (_, row) in newest.items()}
        return {"security_checks_valid": valid, "security_checks_invalid": invalid}

    def add(self, bucket: dict[str, list[dict[str, Any]]], key: str, row: dict[str, Any]) -> None:
        if not _has_evidence(row):
            self.drop(row["source"])
            return
        bucket.setdefault(key, []).append(row)


# ---------------------------------------------------------------- sources

def _load_candidates(root: Path, col: _Collector, source: str, kind: str) -> None:
    rel = SOURCE_PATHS[source]
    data, error = _read_json(root / rel)
    if error or not isinstance(data, dict) or not isinstance(data.get("candidates"), list):
        col.coverage[source] = _coverage("MISSING", rel, None, error or "形式が契約と違う")
        return
    status, note = _source_status(_parse_day(data.get("updated_at")), col.as_of)
    # #1452: carried over only when stated; a missing or non-boolean value is
    # left out, never read as "confirmed".
    extra = {}
    if isinstance(data.get("coverage_confirmed"), bool):
        extra["coverage_confirmed"] = data["coverage_confirmed"]
    col.coverage[source] = _coverage(status, rel, _parse_day(data.get("updated_at")), note, **extra)
    col.confirmed(source, data)
    for raw in data["candidates"]:
        code = raw.get("security_code") if isinstance(raw, dict) else None
        if not isinstance(code, str) or not SECURITY_CODE_RE.match(code):
            col.drop(source)
            continue
        reason = raw.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            col.drop(source)
            continue
        col.name(code, raw.get("company_name"))
        urls = _http_urls(raw.get("source_url"), raw.get("source_urls"))
        # Only the stated reason and its primary sources are carried over.
        # Scores (signals) and signal_reasons are not emitted.
        col.add(col.direct, code, _item(
            kind=kind,
            source=source,
            summary=reason.strip(),
            as_of=col.as_of,
            source_url=urls[0] if urls else None,
            source_urls=urls,
            occurred_at=raw.get("disclosed_at") if isinstance(raw.get("disclosed_at"), str) else None,
            fetched_at=raw.get("source_checked_at") if isinstance(raw.get("source_checked_at"), str) else None,
        ))


def _load_events(root: Path, col: _Collector) -> None:
    directory = root / EVENTS_DIR
    files = sorted(directory.glob("*.json")) if directory.is_dir() else []
    if not files:
        col.coverage[EVENT_PREFIX + "*"] = _coverage("MISSING", EVENTS_DIR, None, "イベントの情報源がない")
        return
    for path in files:
        source = EVENT_PREFIX + path.stem
        rel = f"{EVENTS_DIR}/{path.name}"
        data, error = _read_json(path)
        if error or not isinstance(data, dict) or not isinstance(data.get("events"), list):
            col.coverage[source] = _coverage("MISSING", rel, None, error or "形式が契約と違う")
            continue
        last = _parse_day(data.get("as_of"))
        col.confirmed(source, data)
        linked = 0
        scheduled_invalid = 0
        for raw in data["events"]:
            if not isinstance(raw, dict):
                continue
            code = raw.get("security_code")
            if not isinstance(code, str) or not SECURITY_CODE_RE.match(code):
                # Market-wide events are not attached to any security.
                continue
            linked += 1
            when = raw.get("date") or raw.get("scheduled_at")
            day = _parse_day(when)
            if day is None or day < col.as_of:
                continue
            title = raw.get("title")
            if not isinstance(title, str) or not title.strip():
                col.drop(source)
                continue
            col.name(code, raw.get("company"))
            urls = _http_urls(raw.get("source_url"))
            # Counted only for rows that reach ``upcoming`` (a row without a URL is dropped by col.add).
            scheduled_at, scheduled_bad = _event_scheduled_at(raw) if urls else (None, False)
            scheduled_invalid += scheduled_bad
            # #1971: only a time the company stated; no key when there is none.
            scheduled = {"event_scheduled_at": scheduled_at} if scheduled_at else {}
            col.add(col.upcoming, code, _item(
                kind="EVENT",
                source=source,
                summary=title.strip(),
                as_of=col.as_of,
                source_url=urls[0] if urls else None,
                source_urls=urls,
                occurred_at=None,
                fetched_at=raw.get("source_checked_at") if isinstance(raw.get("source_checked_at"), str) else None,
                freshness_basis="fetched_at",
                event_date=day.isoformat(),
                event_status=raw.get("status") if isinstance(raw.get("status"), str) else None,
                **scheduled,
            ))
        extra = {}
        if isinstance(data.get("coverage_confirmed"), bool):
            extra["coverage_confirmed"] = data["coverage_confirmed"]
        extra.update(col.checks(source, data))
        if scheduled_invalid:
            extra["scheduled_at_invalid"] = scheduled_invalid
        if linked:
            col.security_linked_sources.add(source)
            status, note = _source_status(last, col.as_of)
            col.coverage[source] = _coverage(status, rel, last, note, **extra)
        else:
            col.coverage[source] = _coverage(
                "NOT_APPLICABLE", rel, last, "銘柄に結び付くイベントを持たない情報源", **extra
            )


def _load_signals(root: Path, col: _Collector) -> None:
    rel = SOURCE_PATHS[DEVELOPING_SIGNALS]
    path = root / rel
    if not path.is_file():
        col.coverage[DEVELOPING_SIGNALS] = _coverage("MISSING", rel, None, "ファイルがない")
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        col.coverage[DEVELOPING_SIGNALS] = _coverage("MISSING", rel, None, f"読み込めない（{type(exc).__name__}）")
        return
    last: date | None = None
    for line in lines:
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            col.drop(DEVELOPING_SIGNALS)
            continue
        if not isinstance(raw, dict):
            col.drop(DEVELOPING_SIGNALS)
            continue
        observed = raw.get("last_observed_at") if isinstance(raw.get("last_observed_at"), str) else None
        day = _parse_day(observed)
        if day and (last is None or day > last):
            last = day
        title = raw.get("title") if isinstance(raw.get("title"), str) else ""
        summary = raw.get("summary") if isinstance(raw.get("summary"), str) else ""
        text = " — ".join(part.strip() for part in (title, summary) if part and part.strip())
        refs = [r.strip() for r in raw.get("source_refs") or [] if isinstance(r, str) and r.strip()]
        urls = _http_urls(refs)
        # A URL goes to source_urls only; source_ref keeps the non-URL references.
        non_url_refs = [r for r in refs if r not in urls]
        entities = raw.get("related_entities") if isinstance(raw.get("related_entities"), list) else []
        if not text:
            col.drop(DEVELOPING_SIGNALS)
            continue
        for entity in entities:
            if not isinstance(entity, dict) or not isinstance(entity.get("id"), str):
                continue
            row = _item(
                kind="DEVELOPING_SIGNAL",
                source=DEVELOPING_SIGNALS,
                summary=text,
                as_of=col.as_of,
                source_urls=urls,
                source_ref=non_url_refs,
                occurred_at=observed,
                fetched_at=None,
                signal_id=raw.get("signal_id") if isinstance(raw.get("signal_id"), str) else None,
            )
            entity_type = entity.get("type")
            if entity_type == "COMPANY" and SECURITY_CODE_RE.match(entity["id"]):
                # #1495: optional company name written on the evidence record
                # itself. A name read earlier wins (col.name never
                # overwrites); a missing, blank or non-string name leaves the
                # name unknown. Other entity types keep ignoring ``name``.
                col.name(entity["id"], entity.get("name"))
                col.add(col.direct, entity["id"], row)
            elif isinstance(entity_type, str) and entity_type in TARGET_TYPES - {"SECURITY"}:
                col.add(col.entity_items, _entity_key(entity_type, entity["id"]), row)
            # Other entity types cannot be the target of a relation row.
    status, note = _source_status(last, col.as_of)
    col.coverage[DEVELOPING_SIGNALS] = _coverage(status, rel, last, note)


def _load_research_notes(root: Path, col: _Collector) -> None:
    rel = SOURCE_PATHS[RESEARCH_NOTES]
    directory = root / rel
    if not directory.is_dir():
        col.coverage[RESEARCH_NOTES] = _coverage("MISSING", rel, None, "ディレクトリがない")
        return
    last: date | None = None
    for path in sorted(directory.glob("*/*.md")):
        if path.name.lower() == "readme.md":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            col.drop(RESEARCH_NOTES)
            continue
        codes = explicit_subject_securities(text)
        if not codes:
            continue
        researched = _research_date(text)
        day = _parse_day(researched)
        if day and (last is None or day > last):
            last = day
        ref = path.relative_to(root).as_posix()
        for code in codes:
            col.add(col.direct, code, _item(
                kind="RESEARCH_NOTE",
                source=RESEARCH_NOTES,
                summary=_title_from_markdown(path, text),
                as_of=col.as_of,
                source_ref=[ref],
                occurred_at=researched,
                fetched_at=None,
            ))
    # The directory is curated by hand; its date is the newest declared
    # research date. Without any, freshness cannot be confirmed.
    status, note = _source_status(last, col.as_of)
    col.coverage[RESEARCH_NOTES] = _coverage(status, rel, last, note)


def _validate_relation(raw: Any) -> str | None:
    """Return None when valid, else the exclusion reason."""
    if not isinstance(raw, dict):
        return "invalid"
    url = raw.get("source_url")
    if not isinstance(url, str) or not HTTP_URL_RE.fullmatch(url.strip()):
        return "missing_source_url"
    target = raw.get("to")
    if not (
        isinstance(raw.get("from"), str) and SECURITY_CODE_RE.match(raw["from"])
        and isinstance(target, dict)
        and target.get("type") in TARGET_TYPES
        and isinstance(target.get("id"), str) and target["id"].strip()
        and isinstance(target.get("name"), str) and target["name"].strip()
        and (target["type"] != "SECURITY" or SECURITY_CODE_RE.match(target["id"]))
        # A TSE code must be written as SECURITY, not COMPANY.
        and (target["type"] != "COMPANY" or not SECURITY_CODE_RE.match(target["id"]))
        # FROM_AFFECTS_TO only makes an edge when the target is a security.
        and (raw.get("direction") != "FROM_AFFECTS_TO" or target["type"] == "SECURITY")
        and raw.get("relation") in RELATION_TYPES
        and raw.get("direction") in DIRECTIONS
        and raw.get("confidence") in CONFIDENCES
        and isinstance(raw.get("path_note"), str) and raw["path_note"].strip()
        and _parse_day(raw.get("observed_at")) is not None
        and isinstance(raw.get("fetched_at"), str) and raw["fetched_at"].strip()
        and isinstance(raw.get("added_by"), str) and raw["added_by"].strip()
    ):
        return "invalid"
    if target["type"] == "SECURITY" and target["id"] == raw["from"]:
        return "invalid"
    return None


def _load_relations(root: Path, col: _Collector) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rel = SOURCE_PATHS[RELATIONS]
    data, error = _read_json(root / rel)
    summary: dict[str, Any] = {"loaded": 0, "excluded": {"missing_source_url": 0, "invalid": 0}}
    if error or not isinstance(data, dict) or not isinstance(data.get("relations"), list):
        col.coverage[RELATIONS] = _coverage("MISSING", rel, None, error or "形式が契約と違う")
        return [], summary
    valid: list[dict[str, Any]] = []
    for raw in data["relations"]:
        reason = _validate_relation(raw)
        if reason:
            summary["excluded"][reason] = summary["excluded"].get(reason, 0) + 1
            continue
        valid.append(raw)
    summary["loaded"] = len(valid)
    last = _parse_day(data.get("updated_at"))
    status, note = _source_status(last, col.as_of)
    col.coverage[RELATIONS] = _coverage(status, rel, last, note)
    return valid, summary


# ---------------------------------------------------------------- hypotheses

def _writable(text: str) -> str:
    """The text with anything that cannot be written as UTF-8 replaced by "?"."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _failure_reason(exc: Exception) -> str:
    """Public wording of a read failure; an absolute path is never emitted."""
    name = type(exc).__name__
    # Contract messages carry only the file name and the offending field.
    if isinstance(exc, HypothesisValidationError):
        return _writable(f"{name}: {exc}")[:REASON_MAX_CHARS]
    return name


def _load_failure_reason(exc: Exception) -> str:
    """Plain Japanese first, for the reader; the cause stays behind it."""
    if isinstance(exc, HypothesisValidationError):
        text = "仮説ファイルの形式に問題があります"
    else:
        text = "仮説ファイルを読み込めませんでした"
    return f"{text}。詳細: {_failure_reason(exc)}"


STANCE_RELATIONS = {"supporting": SUPPORTING, "contradicting": CONTRADICTING}


def _hypothesis_observations(
    ledger: dict[str, Any], hypothesis_ids: list[str], instant: datetime
) -> dict[str, list[dict[str, Any]]]:
    """#1431: the observations behind the counts, newest first, per hypothesis id.

    Which observations count is decided only by ``build_thesis_evidence_delta``,
    the same call the status row makes; here each of them is given its note.
    """
    if not hypothesis_ids:
        return {}
    delta = build_thesis_evidence_delta(ledger, hypothesis_ids=sorted(hypothesis_ids), as_of=instant.isoformat())
    registry = ProvenanceLedger()
    registry.ingest(**{key: ledger[key] for key in ("sources", "facts", "edges")})
    data = registry.to_dict()
    fact_source = {fact["fact_id"]: fact["source_id"] for fact in data["facts"]}
    notes: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for edge in data["edges"]:
        created = datetime.fromisoformat(edge["created_at"])
        if edge["note"] is None or created > instant:
            continue
        source_id = fact_source.get(edge["from"], edge["from"])
        key = (edge["to"], edge["relation"], source_id)
        notes.setdefault(key, []).append((edge["created_at"], edge["note"]))

    result: dict[str, list[dict[str, Any]]] = {}
    for row in delta["hypotheses"]:
        hid, items = row["hypothesis_id"], []
        for stance, relations in STANCE_RELATIONS.items():
            for item in row[stance]:
                found = sorted(
                    note
                    for source_id in item["source_ids"]
                    for relation in relations
                    for note in notes.get((hid, relation, source_id), [])
                )
                items.append((datetime.fromisoformat(item["published_at"]), {
                    "stance": stance,
                    "relations": item["relations"],
                    "publisher": item["publisher"],
                    "published_date": _parse_day(item["published_at"]).isoformat(),
                    "url": item["canonical_ref"],
                    # Every note on this article and stance, one per line.
                    "note": "\n".join(dict.fromkeys(text for _, text in found)) or None,
                }))
        # Newest first; on the same instant a contradicting one is not left behind.
        items.sort(key=lambda pair: (
            -pair[0].timestamp(), pair[1]["stance"], pair[1]["publisher"], pair[1]["url"]))
        result[hid] = [item for _, item in items]
    return result


def _hypothesis_evidence(
    root: Path, hypotheses: dict[str, dict[str, Any]], as_of: date
) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Evidence row per hypothesis id, or ({}, reason) when the ledger is unusable."""
    # Same point in time as the Daihen cockpit: the end of that day in JST.
    instant = datetime.combine(as_of, time(23, 59, 59), tzinfo=JST)
    try:
        ledger = json.loads((root / HYPOTHESIS_LEDGER_PATH).read_text(encoding="utf-8"))
        status = build_hypothesis_status(ledger, hypotheses, as_of=instant)
        if status["status"] != "OK":
            return {}, f"仮説の台帳の状態が {status['status']}（{status['reason']}）"[:REASON_MAX_CHARS]
        observations = _hypothesis_observations(ledger, list(hypotheses), instant)
        evidence = {}
        for rows in status["securities"].values():
            for row in rows:
                listed = observations[row["hypothesis_id"]]
                for stance in STANCE_RELATIONS:
                    if sum(item["stance"] == stance for item in listed) != row[stance]:
                        raise ValueError("observations do not match the counts")
                evidence[row["hypothesis_id"]] = {
                    **{key: row[key] for key in HYPOTHESIS_EVIDENCE_KEYS}, "observations": listed,
                }
        # A lone surrogate in a note must cost the ledger only, not the hypotheses.
        json.dumps(evidence, ensure_ascii=False).encode("utf-8")
        return evidence, None
    except Exception as exc:  # noqa: BLE001 - one bad ledger must not stop the whole index
        return {}, f"仮説の台帳を読み込めない（詳細: {_failure_reason(exc)}）"


def _load_hypotheses(root: Path, as_of: date) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """#1419: hypotheses per security, and the state of that source.

    ``discovery`` and ``derived_from`` are deliberately not carried over.
    """
    directory = root / HYPOTHESES_DIR
    if not directory.is_dir():
        return {}, {"status": "UNKNOWN", "reason": "仮説のディレクトリがない"}
    try:
        loaded = load_hypotheses(directory)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the whole index
        return {}, {"status": "UNKNOWN", "reason": _load_failure_reason(exc)}
    evidence, evidence_reason = _hypothesis_evidence(root, loaded, as_of)
    by_code: dict[str, list[dict[str, Any]]] = {}
    for hid in sorted(loaded):
        hyp = loaded[hid]
        revisions = [entry["at"] for entry in hyp.get("revision_log", [])]
        for code in hyp["security_codes"]:
            row = {
                "hypothesis_id": hid,
                "version": hyp["version"],
                "status": hyp["status"],
                "statement": hyp["statement"],
                "must_happen": hyp["must_happen"],
                "invalidation_conditions": hyp["invalidation_conditions"],
                "time_horizon": hyp["time_horizon"],
                "source_refs": hyp.get("source_refs", []),
                # The contract accepts "2026-1-5", so compare dates, not text.
                "revised_at": max(revisions, key=lambda at: datetime.strptime(at, "%Y-%m-%d")) if revisions else None,
                "evidence": evidence.get(hid),
                # #1888: the Owner-facing summary exactly as validated by load_hypotheses;
                # null (never omitted) when the file has none.
                "owner_summary": hyp.get("owner_summary"),
                # #1952: what to watch and when to check, exactly as validated by
                # load_hypotheses. leading_indicators is required, so always a list
                # (an empty list stays empty: "not set yet"); checkpoints is optional
                # and null (never omitted) when the file has none, so "not written"
                # stays apart from an empty list.
                "leading_indicators": hyp["leading_indicators"],
                "checkpoints": hyp.get("checkpoints"),
            }
            if evidence_reason:
                row["evidence_reason"] = evidence_reason
            by_code.setdefault(code, []).append(deepcopy(row))
    # JSON may carry a lone surrogate ("\ud800") that cannot be written as UTF-8.
    for rows in by_code.values():
        for row in rows:
            try:
                json.dumps(row, ensure_ascii=False).encode("utf-8")
            except UnicodeEncodeError as exc:
                reason = f"仮説に書き出せない文字がある（{row['hypothesis_id']}、{type(exc).__name__}）"
                return {}, {"status": "UNKNOWN", "reason": _writable(reason)}
    return by_code, {"status": "OK"}


# ---------------------------------------------------------------- discovery registry

def _validate_discovery(raw: Any) -> str | None:
    """#1395 S-DR: None when the registry row is usable, else the exclusion reason."""
    if not isinstance(raw, dict):
        return "invalid"
    ref = raw.get("origin_ref")
    if not isinstance(ref, str) or not HTTP_URL_RE.fullmatch(ref.strip()):
        return "missing_origin_ref"
    discovered_at = raw.get("discovered_at")
    note = raw.get("note")
    if not (
        isinstance(raw.get("code"), str) and SECURITY_CODE_RE.match(raw["code"])
        and isinstance(raw.get("name"), str) and raw["name"].strip()
        and isinstance(discovered_at, str) and DATE_ONLY_RE.match(discovered_at)
        and _parse_day(discovered_at) is not None
        and isinstance(raw.get("discovered_by"), str) and raw["discovered_by"].strip()
        and raw.get("research_state") in DISCOVERY_RESEARCH_STATES
        and (note is None or isinstance(note, str))
    ):
        return "invalid"
    return None


def _load_discoveries(root: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """#1395 S-DR: registry rows per security code, and the state of the registry.

    An unreadable registry is ``UNKNOWN`` with a reason (never "no discovery")
    and adds nothing; the rest of the index is built as before.
    """
    rel = DISCOVERY_REGISTRY_PATH
    data, error = _read_json(root / rel)
    excluded = {"missing_origin_ref": 0, "invalid": 0}
    if error or not isinstance(data, dict) or data.get("schema") != DISCOVERY_SCHEMA \
            or data.get("schema_version") != 1 or isinstance(data.get("schema_version"), bool) \
            or not isinstance(data.get("discoveries"), list):
        reason = f"発掘台帳: {error}" if error else "発掘台帳の形式が契約と違う"
        return {}, {"status": "UNKNOWN", "path": rel, "reason": reason, "loaded": 0, "excluded": excluded}
    by_code: dict[str, list[dict[str, Any]]] = {}
    loaded = 0
    for raw in data["discoveries"]:
        reason = _validate_discovery(raw)
        if reason:
            excluded[reason] += 1
            continue
        row = {out: raw.get(key) for key, out in DISCOVERY_EMITTED_KEYS.items()}
        for key in ("name", "origin_url"):
            row[key] = row[key].strip()
        note = row["note"].strip() if isinstance(row["note"], str) else ""
        row["note"] = note or None
        try:
            json.dumps(row, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            excluded["invalid"] += 1
            continue
        by_code.setdefault(raw["code"], []).append(row)
        loaded += 1
    for rows in by_code.values():
        # Newest discovery first; the same day keeps a stable order.
        rows.sort(key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))
        rows.sort(key=lambda row: row["discovered_at"], reverse=True)
    updated = _parse_day(data.get("updated_at"))
    return by_code, {
        "status": "OK",
        "path": rel,
        "updated_at": updated.isoformat() if updated else None,
        "loaded": loaded,
        "excluded": excluded,
    }


def _discovery_scope(code: str, source: dict[str, Any], rows: list[dict[str, Any]], only: bool) -> dict[str, Any]:
    """#1395 S-DR: whether this security is in the index only because of the registry."""
    if source.get("status") != "OK":
        return {"status": "UNKNOWN", "count": None, "reason": source.get("reason")}
    if not rows:
        return {"status": "NOT_LISTED", "count": 0}
    return {"status": "DISCOVERED_ONLY" if only else "LISTED", "count": len(rows)}


# ---------------------------------------------------------------- build

def _via(relation: dict[str, Any], as_of: date) -> dict[str, Any]:
    freshness, age = _freshness(_parse_day(relation["observed_at"]), as_of)
    return {
        "from": relation["from"],
        "to": {k: relation["to"][k] for k in ("type", "id", "name")},
        "relation": relation["relation"],
        "direction": relation["direction"],
        "path_note": relation["path_note"].strip(),
        "source_url": relation["source_url"].strip(),
        "observed_at": relation["observed_at"],
        "fetched_at": relation["fetched_at"],
        "freshness": freshness,
        "age_days": age,
        "confidence": relation["confidence"],
        "added_by": relation["added_by"],
    }


def _relation_rows(rows: list[tuple[dict[str, Any], int]]) -> list[dict[str, Any]]:
    """#1441: (via, linked item count) pairs -> newest first, always in the same order."""
    items = [{**via, "linked_items": linked} for via, linked in rows]
    items.sort(key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))
    items.sort(key=lambda row: _parse_day(row["observed_at"]), reverse=True)
    return items


def _edges(relation: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Return (affected security, origin type, origin id) for one relation row."""
    edges = []
    target = relation["to"]
    if relation["direction"] in {"TO_AFFECTS_FROM", "BOTH"}:
        edges.append((relation["from"], target["type"], target["id"]))
    if relation["direction"] in {"FROM_AFFECTS_TO", "BOTH"} and target["type"] == "SECURITY":
        edges.append((target["id"], "SECURITY", relation["from"]))
    return edges


def _relation_codes(relation: dict[str, Any]) -> set[str]:
    """Securities a valid relation row names (``from`` and a SECURITY ``to``)."""
    codes = {relation["from"]}
    if relation["to"]["type"] == "SECURITY":
        codes.add(relation["to"]["id"])
    return codes


def _research_scope(
    code: str,
    coverage: dict[str, dict[str, Any]],
    relation_counts: dict[str, int],
    direct: list[dict[str, Any]],
    own_upcoming: list[dict[str, Any]],
) -> dict[str, Any]:
    """#1411: per-security research scope, separate from the source status.

    No score or verdict is derived; only counts and the source status are
    carried, so the screen can say *why* nothing is shown.
    """
    relation_source = coverage.get(RELATIONS, {})
    relation_status = relation_source.get("status")
    # Only a readable relations source (OK / STALE) can say "0 rows for this
    # security". MISSING, a missing entry or an unexpected status stays UNKNOWN.
    if relation_status not in RELATIONS_READABLE:
        relations: dict[str, Any] = {
            "status": "UNKNOWN",
            "count": None,
            "source_status": relation_status if isinstance(relation_status, str) else "UNKNOWN",
            "reason": relation_source.get("note") or (
                f"関係データの情報源の状態が想定外（{relation_status}）" if relation_status else "関係データの情報源がない"
            ),
        }
    else:
        count = relation_counts.get(code, 0)
        relations = {
            "status": "CURATED" if count else "NOT_CURATED",
            "count": count,
            "source_status": relation_status,
        }
    by_source: dict[str, dict[str, Any]] = {}
    for key, row in coverage.items():
        if key == RELATIONS:
            continue
        items = own_upcoming if key.startswith(EVENT_PREFIX) else direct
        by_source[key] = {
            "count": sum(1 for item in items if item["source"] == key),
            "source_status": row.get("status"),
        }
    return {"relations": relations, "direct_by_source": by_source}


def _sort_key(row: dict[str, Any]) -> tuple:
    return (
        row.get("event_date") or "",
        row.get("occurred_at") or "",
        row["source"],
        row["summary"],
    )


# ---------------------------------------------------------------- research feed

def _research_feed_failure(reason: str) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    return {}, {"status": "UNAVAILABLE", "generated_at": None, "reason": reason}


def _load_research_feed(path: Path | None) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """#1860 (#1647 S4): the research flashes per security code, and the state of the read model.

    ``None`` means the option was not given (``NOT_PROVIDED``). A missing,
    unparsable or off-contract read model is ``UNAVAILABLE`` with a reason and
    adds nothing; the build never fails on it. The read model's order
    (``feed_published_at`` newest first) is kept and the values are copied as
    they are (never rebuilt or summarised).
    """
    if path is None:
        return {}, {"status": "NOT_PROVIDED", "generated_at": None, "reason": None}
    data, error = _read_json(path)
    if error:
        # The path itself is not emitted (it is a runner temp path).
        return _research_feed_failure(f"研究速報の read model: {error}")
    if not isinstance(data, dict) or data.get("schema") != RESEARCH_FEED_SCHEMA \
            or not isinstance(data.get("items"), list):
        return _research_feed_failure("研究速報の read model の形式が契約と違う")
    generated = data.get("generated_at")
    if generated is not None and not isinstance(generated, str):
        return _research_feed_failure("研究速報の read model の形式が契約と違う")
    by_code: dict[str, list[dict[str, Any]]] = {}
    skipped: set[str] = set()
    for item in data["items"]:
        # One off-contract item makes the whole read model untrustworthy: it is
        # not skipped silently (a skipped flash would look like "no flash").
        if not isinstance(item, dict) or not isinstance(item.get("tickers"), list) \
                or not all(isinstance(t, str) for t in item["tickers"]) \
                or any(not isinstance(item.get(key), str) for key in RESEARCH_FEED_REQUIRED_STR):
            return _research_feed_failure("研究速報の read model の項目の形式が契約と違う")
        row = {key: deepcopy(item.get(key)) for key in RESEARCH_FEED_EMITTED_KEYS}
        for code in dict.fromkeys(item["tickers"]):  # a duplicated ticker counts once
            if not SECURITY_CODE_RE.match(code):
                # #1877: not a security code (e.g. an overseas ticker): never added, only counted.
                skipped.add(code)
                continue
            rows = by_code.setdefault(code, [])
            if len(rows) < RESEARCH_FEED_MAX_PER_SECURITY:
                rows.append(deepcopy(row))
    return by_code, {"status": "OK", "generated_at": generated, "reason": None, "skipped_tickers": len(skipped)}


def build_index(root: Path, as_of: date, research_feed: Path | None = None) -> dict[str, Any]:
    col = _Collector(as_of)
    _load_candidates(root, col, NEWS_THEME, "THEME_EVIDENCE")
    _load_candidates(root, col, EARNINGS_CHANGE, "EARNINGS_CHANGE")
    _load_events(root, col)
    _load_signals(root, col)
    _load_research_notes(root, col)
    relations, relation_summary = _load_relations(root, col)
    hypotheses, hypotheses_source = _load_hypotheses(root, as_of)
    discoveries, discovery_source = _load_discoveries(root)
    # #1860: read last and kept apart; it never changes any other field. #1877: it may only add
    # securities that no other source names (``research_scope.feed_only``).
    flashes, research_feed_source = _load_research_feed(research_feed)

    indirect: dict[str, list[dict[str, Any]]] = {}
    via_upcoming: dict[str, list[dict[str, Any]]] = {}
    relation_rows: dict[str, list[tuple[dict[str, Any], int]]] = {}
    for relation in relations:
        if relation["to"]["type"] == "SECURITY":
            col.name(relation["to"]["id"], relation["to"]["name"])
        # #1487: optional name of the ``from`` security. A candidate's
        # company_name read earlier wins (col.name never overwrites); a
        # missing, blank or non-string from_name leaves the name unknown and
        # keeps the row.
        col.name(relation["from"], relation.get("from_name"))
        via = _via(relation, as_of)
        linked: dict[str, int] = {}  # counted per row: rows to the same target are not merged
        for affected, origin_type, origin_id in _edges(relation):
            # Exactly one hop: only the origin's own (direct) evidence is
            # used, never its indirect evidence.
            if origin_type == "SECURITY":
                origin_items = col.direct.get(origin_id, [])
                for row in col.upcoming.get(origin_id, []):
                    linked[affected] = linked.get(affected, 0) + 1
                    via_upcoming.setdefault(affected, []).append(
                        {**row, "via": via, "origin": {"type": origin_type, "id": origin_id}}
                    )
            else:
                origin_items = col.entity_items.get(_entity_key(origin_type, origin_id), [])
            for row in origin_items:
                linked[affected] = linked.get(affected, 0) + 1
                indirect.setdefault(affected, []).append(
                    {**row, "via": via, "origin": {"type": origin_type, "id": origin_id}}
                )
        for named in _relation_codes(relation):
            relation_rows.setdefault(named, []).append((via, linked.get(named, 0)))

    codes = set(col.direct) | set(col.upcoming) | set(indirect) | set(via_upcoming) | set(hypotheses)
    relation_counts: dict[str, int] = {}
    for relation in relations:
        for named in _relation_codes(relation):
            codes.add(named)
            relation_counts[named] = relation_counts.get(named, 0) + 1
    # #1395 S-DR: the registry only adds securities; it is read last so that
    # its name never replaces a name from an evidence record.
    discovered_only = set(discoveries) - codes
    for code, rows in discoveries.items():
        codes.add(code)
        for row in rows:
            col.name(code, row["name"])
    # #1877: securities named only by a research flash are added last (only when the read model
    # was read), so that they can be looked up; nothing else about them is filled in.
    feed_only = set(flashes) - codes if research_feed_source["status"] == "OK" else set()
    codes |= feed_only
    # #1995: securities named only by a valid ``security_checks`` row of a readable ``events:*``
    # source are added after everything else, so that "the supplier checked the company IR" can be
    # looked up; nothing else about them is filled in (the name stays unknown).
    checked = {code for rows in col.security_checks.values() for code in rows}
    check_only = checked - codes
    codes |= check_only

    coverage = {key: col.coverage[key] for key in sorted(col.coverage)}
    securities: dict[str, Any] = {}
    for code in sorted(codes):
        per_security = {}
        for key, row in coverage.items():
            per_security[key] = dict(row)
            # #1636: only on the security's row; the source row stays as it is.
            if key in col.confirmed_codes:
                per_security[key]["security_confirmed"] = code in col.confirmed_codes[key]
            # #1967: only for a security the source's checks name; no key = not checked this time.
            check = col.security_checks.get(key, {}).get(code)
            if check is not None:
                per_security[key]["security_check"] = dict(check)
        securities[code] = {
            "security_code": code,
            "name": col.names.get(code),
            "direct": sorted(col.direct.get(code, []), key=_sort_key),
            "indirect": sorted(indirect.get(code, []), key=_sort_key),
            "upcoming": sorted(col.upcoming.get(code, []) + via_upcoming.get(code, []), key=_sort_key),
            "relations": _relation_rows(relation_rows.get(code, [])),
            "coverage": per_security,
            "research_scope": {
                **_research_scope(
                    code, coverage, relation_counts, col.direct.get(code, []), col.upcoming.get(code, [])
                ),
                "discovery_status": _discovery_scope(
                    code, discovery_source, discoveries.get(code, []), code in discovered_only
                ),
                # #1877: true only for a security that is in the index because of a research flash alone.
                "feed_only": code in feed_only,
                # #1995: true only for a security that is in the index because of a security check alone.
                "check_only": code in check_only,
            },
            "hypotheses": hypotheses.get(code, []),
            "discovery_records": deepcopy(discoveries.get(code, [])),
            # #1860: null unless the read model was read (never "0 flashes" for "could not read").
            "research_feed": (
                deepcopy(flashes.get(code, [])) if research_feed_source["status"] == "OK" else None
            ),
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "as_of": as_of.isoformat(),
        "notice": NOTICE,
        "freshness_rules": {
            "item_stale_after_days": ITEM_STALE_AFTER_DAYS,
            "source_stale_after_days": SOURCE_STALE_AFTER_DAYS,
            "max_relation_hops": 1,
        },
        "source_coverage": coverage,
        "relations": relation_summary,
        "dropped_without_evidence": dict(sorted(col.dropped.items())),
        "hypotheses_source": hypotheses_source,
        "discovery_registry": discovery_source,
        "research_feed_source": research_feed_source,
        "securities": securities,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#1395 security risk evidence index (read only)")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--as-of", help="YYYY-MM-DD (default: today in JST)")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: .)")
    parser.add_argument(
        "--research-feed", type=Path,
        help="#1860: research-feed read model (research-feed-read-model-v1). Optional; unreadable is UNAVAILABLE",
    )
    args = parser.parse_args(argv)
    as_of = date.fromisoformat(args.as_of) if args.as_of else datetime.now(JST).date()
    index = build_index(args.root, as_of, args.research_feed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Security risk index: {len(index['securities'])} securities -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
