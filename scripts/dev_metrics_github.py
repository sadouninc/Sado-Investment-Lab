"""Read-only daily development metrics from the GitHub API (#1207 M2, #1210).

Implements layers 2-5 of ``docs/process/dev-metrics.md`` (dev-metrics-v1):
R1 / R2 (reach), Q1-Q4 (quality), F1 / F2 (flow) and V1 (volume) for one JST
day (00:00-24:00), and prints a ``dev_metrics_v1`` JSON document.

Contract points this module keeps:

* **Read-only.**  The only network verb is ``GET``; nothing on GitHub or in the
  repository is changed.  Output goes to stdout or ``--output``.
* **UNKNOWN is never 0.**  A value that could not be fetched or derived is
  reported as ``status: UNKNOWN`` with a reason.  A value that is genuinely
  zero (no merges that day) is a measured zero or ``NOT_APPLICABLE`` for rates.
* **Observation windows.**  Q1 counts only merges whose 7-day observation
  window has finished at ``as_of``; the rest are ``pending``.
* **De-duplication.**  PRs by number, reviews by id, workflow attempts by
  (run id, attempt), DOD_VERIFIED lines by (feature, level, evidence),
  features by their stable ID.

Usage::

    python -m scripts.dev_metrics_github --date 2026-12-02 [--output PATH]
        [--status provisional|final] [--repo OWNER/NAME]
        [--workers KAI,SORA_SCHEDULED] [--index-authors LOGIN[,LOGIN]]

The token is read from ``GITHUB_TOKEN`` or ``GH_TOKEN`` (optional for public
repositories, but rate limits are much lower without one).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from scripts.worker_queue_index_reader import (
    DEFAULT_AUTHORITIES,
    MALFORMED,
    QUEUE_LANES,
    READY_STATE,
    UNCLOSED,
    extract_index_payloads,
    publication_markers,
    validate_index,
)

SCHEMA = "dev_metrics_v1"
SCHEMA_VERSION = 1
JST = ZoneInfo("Asia/Tokyo")
API_ROOT = "https://api.github.com"
DEFAULT_REPO = "sadouninc/Sado-Investment-Lab"
DEFAULT_QUEUE_ISSUE = 738

MEASURED = "MEASURED"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"
PENDING = "PENDING"

PR_TYPES = ("feat", "fix", "test", "data", "docs", "design", "process", "mixed", "unknown")
FIX_CAUSES = ("regression", "defect", "hardening", "review_followup", "unknown")
Q1_CAUSES = frozenset({"regression", "defect"})
Q1_WINDOW = timedelta(days=7)
CI_FAILURE_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
DOD_RANK = {"L1": 1.0, "L2": 2.0, "L3": 3.0, "L4": 4.0, "L5-R": 4.5, "L5": 5.0, "L6": 6.0}

_BLOCK_RE = re.compile(r"<!--\s*dev-metrics-v1\b(.*?)-->", re.S)
# Code-fence form of the block (#1839): ```dev-metrics-v1 ... ```
# CommonMark fences (#1849): 0-3 spaces of indent, then 3+ backticks or 3+
# tildes.  A backtick fence's info string may not contain a backtick.
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(?:(`{3,})([^`]*)|(~{3,})(.*))$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_ISSUE_REF_RE = re.compile(r"#(\d+)")
_TITLE_ISSUE_RE = re.compile(r"\(#(\d+)\)")
_HANDOFF_ID_RE = re.compile(r"handoff\s*(?:comment\s*)?(\d{9,})", re.I)
# ``handoff:`` field of the dev-metrics-v1 block (docs/process/dev-metrics.md §3).
_HANDOFF_FIELD_COMMENT_RE = re.compile(r"^(?:comment\s*)?(\d{6,})(?![0-9A-Za-z_])", re.IGNORECASE)
_HANDOFF_FIELD_ISSUE_RE = re.compile(r"^issue\s*#\s*(\d+)(?![0-9A-Za-z_])", re.IGNORECASE)
# ``issue#99 7733916632``: an Issue number followed by a comment ID (#1856).
# The comment is the handoff, not the Issue body.  Separator: whitespace,
# ``/``, ``:`` or ``の`` (spaces around it are allowed).
_HANDOFF_FIELD_ISSUE_COMMENT_RE = re.compile(
    r"^issue\s*#\s*(\d+)(?:\s+|\s*(?:[/:：]|の)\s*)(\d{6,})(?![0-9A-Za-z_])", re.IGNORECASE
)
# ``#1395 comment 7531474875`` / ``Issue #1563 comment 7705033867``: an Issue
# number, the word ``comment`` and a comment ID (#1858).  Also the comment.
_HANDOFF_FIELD_ISSUE_COMMENT_WORD_RE = re.compile(
    r"^(?:issue\s*)?#\s*(\d+)\s*comment\s*(\d{6,})(?![0-9A-Za-z_])", re.IGNORECASE
)
_HANDOFF_FIELD_NONE_RE = re.compile(r"^none(?![A-Za-z0-9_])(.*)$", re.IGNORECASE | re.DOTALL)
# Handoff status lines: plain, bulleted or bold; READY_AFTER_PREFLIGHT is a
# conditional handoff (READY after a fresh preflight + ACK) and is reported
# separately via ``kind``.
_READY_STATUS_RE = re.compile(
    r"^[ \t>*-]*\**Status\**[ \t]*[:：][ \t]*[*`]*(READY_FOR_IMPLEMENTATION|READY_AFTER_PREFLIGHT)\b", re.M
)
# A short ASCII qualifier may come before 判定 on the heading line (#2006):
# ⭐️ミナ writes ``## Design / UX 判定: CHANGES_REQUIRED``.  A sentence such as
# ``本判定が CHANGES_REQUIRED の間は…`` has no colon after 判定 and is not read.
_VERDICT_RE = re.compile(
    r"^\s*#*\s*(?:技術判定|(?:[A-Za-z][A-Za-z /&-]{0,30})?判定|Verdict)\s*[:：]\s*[*`]*\s*(CHANGES_REQUIRED|CHANGES_REQUESTED|REQUEST_CHANGES)\b",
    re.M | re.I,
)
# ``evidence=`` runs to the end of the line or up to `` by=`` (#1800), so an
# evidence with spaces (``evidence=run 51899909758 by=⭐️ミナ``) is kept whole.
_DOD_VERIFIED_RE = re.compile(
    r"DOD_VERIFIED:\s*(L[1-6](?:-R)?)\s+feature=(.+?)\s+evidence=[ \t]*(\S.*?)(?=[ \t]+by=|[ \t\r]*$)", re.M
)
# ``Refs #N`` / ``Closes #N`` / ``Fixes #N`` in a PR body (#1798): the work
# contract Issue(s).  ``fix_of:`` / ``type: fix`` in the block are not matched
# (``fix_of`` has no word boundary after ``fix``; ``type: fix`` is not followed
# by ``#``).  ``Refs #1, #2`` reads both.  The full-width ``＃`` reads as ``#``
# and a full-width ``（`` may sit right before it (``Refs（＃11）``, #1800).
_PR_REFS_RE = re.compile(
    r"(?<![0-9A-Za-z_])(?:refs?|close[sd]?|fix(?:e[sd])?)(?![0-9A-Za-z_])[ \t]*[:：]?[ \t]*（?"
    r"((?:[#＃]\d+(?:[ \t]*[,、][ \t]*|[ \t]+(?=[#＃]))?)+)",
    re.I,
)
_PR_REF_NUM_RE = re.compile(r"[#＃](\d+)")
# Q4 (#2009): 🌊ナギ's anomaly registrations.  The first non-empty body line
# starts with the marker; the first ``種別:`` says what the Issue is; the
# proposed priority follows ``優先度の提案:`` (plain or bold, ``**優先度の提案**:``
# too; ``高い`` is not read as ``高``).  ``in:body`` keeps comments that
# merely mention the worker out of the search (1000-result cap, #2010 P3-2).  A heading such
# as ``## 優先度の提案`` with the value on a later line is not read (UNKNOWN).
Q4_MARKER_WORKER = "NAGI_SCHEDULED"
Q4_MARKER = f"From: 🌊ナギ [{Q4_MARKER_WORKER}]"
Q4_PRIORITIES = ("P0", "P1", "P2", "P3", "高", UNKNOWN)
_Q4_KIND_RE = re.compile(r"種別[ \t]*[:：][ \t]*([^\n]+)")
_Q4_PRIORITY_RE = re.compile(r"優先度の提案[*`]*[ \t]*[:：][ \t]*[*`]*[ \t]*(P[0-3](?![0-9])|高(?![いくかさ]))")


# --------------------------------------------------------------------------
# Transport (GET only)
# --------------------------------------------------------------------------


class ApiError(RuntimeError):
    """A GitHub GET that did not return usable data (status 0 = network)."""

    def __init__(self, status: int, path: str, detail: str = "") -> None:
        super().__init__(f"GitHub GET {path} failed: {status} {detail}".strip())
        self.status = status
        self.path = path


class Transport(Protocol):
    def get(self, path: str, params: Mapping[str, Any]) -> Any:  # pragma: no cover - protocol
        ...


class UrllibTransport:
    """Minimal HTTPS transport.  It can only issue GET requests."""

    def __init__(self, token: str | None, *, api_root: str = API_ROOT, timeout: float = 30.0) -> None:
        self.token = token
        self.api_root = api_root.rstrip("/")
        self.timeout = timeout

    def build_request(self, path: str, params: Mapping[str, Any]) -> Request:
        query = urlencode(sorted((k, v) for k, v in params.items() if v is not None))
        url = f"{self.api_root}{path}" + (f"?{query}" if query else "")
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "sado-investment-lab-dev-metrics",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return Request(url, method="GET", headers=headers)

    def get(self, path: str, params: Mapping[str, Any]) -> Any:
        request = self.build_request(path, params)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise ApiError(exc.code, path, exc.reason or "") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise ApiError(0, path, str(exc)) from exc


@dataclass
class Reader:
    """Paginating, caching wrapper that records every failed fetch."""

    transport: Transport
    repo: str
    per_page: int = 100
    max_pages: int = 50
    errors: list[dict[str, Any]] = field(default_factory=list)
    _cache: dict[tuple[str, tuple[tuple[str, Any], ...]], Any] = field(default_factory=dict)

    def path(self, suffix: str) -> str:
        return f"/repos/{self.repo}{suffix}"

    def get(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        params = dict(params or {})
        key = (path, tuple(sorted(params.items())))
        if key in self._cache:
            return self._cache[key]
        try:
            data = self.transport.get(path, params)
        except ApiError as exc:
            self.errors.append({"path": path, "status": exc.status})
            raise
        self._cache[key] = data
        return data

    def paginate(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        list_key: str | None = None,
        stop: Callable[[list[Any]], bool] | None = None,
    ) -> list[Any]:
        """Collect every page.  ``stop(page_items)`` ends early after a page."""

        items: list[Any] = []
        for page in range(1, self.max_pages + 1):
            payload = self.get(path, {**(params or {}), "per_page": self.per_page, "page": page})
            chunk = payload.get(list_key) if list_key and isinstance(payload, Mapping) else payload
            if not isinstance(chunk, list):
                self.errors.append({"path": path, "status": "unexpected_shape"})
                raise ApiError(-1, path, "unexpected response shape")
            items.extend(chunk)
            if len(chunk) < self.per_page or (stop is not None and stop(chunk)):
                return items
        self.errors.append({"path": path, "status": "pagination_limit"})
        raise ApiError(-2, path, "pagination safety limit reached")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def iso_jst(value: datetime) -> str:
    return value.astimezone(JST).isoformat(timespec="seconds")


def day_window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=JST).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def hours(delta: timedelta) -> float:
    return round(delta.total_seconds() / 3600, 2)


def nearest_rank(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct * len(ordered)) - 1)]


def metric(status: str, **fields: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"status": status}
    out.update({k: v for k, v in fields.items() if v is not None or k in {"numerator", "denominator", "value"}})
    if status != MEASURED:
        for key in ("value", "numerator", "denominator"):
            if out.get(key) is None:
                out.pop(key, None)
    return out


def unknown(reason: str, **fields: Any) -> dict[str, Any]:
    return metric(UNKNOWN, reason=reason, **fields)


def _fenced_blocks(body: str) -> tuple[list[str] | None, list[tuple[int, int]]]:
    """Scan top-level code fences once: ``dev-metrics-v1`` contents and fence spans.

    #1839: some PR bodies write the block as a ```` ```dev-metrics-v1 ```` code
    fence instead of the HTML comment.  #1849: fences follow CommonMark.  A
    fence opens at a line with 0-3 spaces of indent and then three or more
    backticks or three or more tildes (``~~~``), and closes at a line of only
    the same character, at least as many as the opening (0-3 spaces of indent
    and trailing spaces allowed).  A ``~~~`` fence is not closed by a backtick
    line, nor the reverse.  A line indented by four or more spaces is not a
    fence (indented code).  Fences with another info string
    (```` ```text ````, ``~~~yaml``) are skipped whole, so a
    ```` ```dev-metrics-v1 ```` inside them is an example, not a block.

    Returns ``(blocks, spans)``.  ``blocks`` holds the contents of the
    ``dev-metrics-v1`` fences, or is ``None`` when such a fence is unclosed
    (ambiguous).  ``spans`` holds ``(start, end)`` character offsets of every
    fence, from the start of its opening line to the end of its closing line
    (#1851).  An unclosed fence runs to the end of the body, as in CommonMark.
    ``parse_block`` uses the spans to skip HTML comment blocks written inside
    a fence as examples.
    """

    blocks: list[str] = []
    spans: list[tuple[int, int]] = []
    open_fence = ""  # the opening run of backticks or tildes, "" when outside
    is_metrics = False
    content: list[str] = []
    fence_start = 0
    offset = 0
    for raw in body.splitlines(keepends=True):
        line_start, offset = offset, offset + len(raw)
        line = raw.splitlines()[0]  # without the line ending
        if open_fence:
            closing = _FENCE_CLOSE_RE.match(line)
            if (
                closing
                and closing.group(1)[0] == open_fence[0]
                and len(closing.group(1)) >= len(open_fence)
            ):
                if is_metrics:
                    blocks.append("\n".join(content))
                spans.append((fence_start, offset))
                open_fence, is_metrics, content = "", False, []
            elif is_metrics:
                content.append(line)
            continue
        opening = _FENCE_OPEN_RE.match(line)
        if opening:
            open_fence = opening.group(1) or opening.group(3)
            info = opening.group(2) if opening.group(1) else opening.group(4)
            is_metrics = info.strip() == "dev-metrics-v1"
            fence_start = line_start
    if open_fence:
        spans.append((fence_start, len(body)))
        if is_metrics:
            return None, spans
    return blocks, spans


def parse_block(body: Any) -> dict[str, Any] | None:
    """Parse the PR body ``dev-metrics-v1`` block.  Missing/ambiguous -> None."""

    if not isinstance(body, str):
        return None
    fenced, spans = _fenced_blocks(body)
    if fenced is None:  # unclosed ```dev-metrics-v1 fence -> ambiguous
        return None
    # #1851: an HTML comment block whose ``<!--`` is inside a code fence is an
    # example shown as text, not a block.
    html_blocks = [
        m.group(1)
        for m in _BLOCK_RE.finditer(body)
        if not any(start <= m.start() < end for start, end in spans)
    ]
    # "Exactly one block" counts both forms together (#1839 spec 2).
    blocks = html_blocks + fenced
    if len(blocks) != 1:
        return None
    fields: dict[str, str] = {}
    for raw in blocks[0].splitlines():
        line = raw.split("#", 1)[0] if raw.strip().startswith(("type", "dod_", "fix_cause")) else raw
        line = re.sub(r"\s+#\s.*$", "", line).strip()
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        if key in fields:  # duplicated key -> ambiguous block
            return None
        fields[key] = value.strip()
    pr_type = fields.get("type", "").lower()
    if pr_type not in PR_TYPES:
        pr_type = "unknown"
    cause = fields.get("fix_cause", "").lower()
    features = [f.strip() for f in fields.get("feature", "").split(",") if f.strip()]
    return {
        "type": pr_type,
        "features": features,
        "dod_target": _dod_level(fields.get("dod_target")),
        "dod_claimed": _dod_level(fields.get("dod_claimed")),
        "fix_of": [int(n) for n in _ISSUE_REF_RE.findall(fields.get("fix_of", ""))],
        "fix_cause": cause if cause in FIX_CAUSES else ("unknown" if pr_type == "fix" else None),
        # Raw ``handoff:`` value (#1207 M2.2); interpreted by ``parse_handoff_field``.
        "handoff": fields.get("handoff"),
    }


def _match_issue_comment(text: str) -> re.Match[str] | None:
    """``issue#N <ID>`` (#1856) or ``[issue] #N comment <ID>`` (#1858).

    Group 1 is the Issue number, group 2 the comment ID.
    """

    return _HANDOFF_FIELD_ISSUE_COMMENT_RE.match(text) or _HANDOFF_FIELD_ISSUE_COMMENT_WORD_RE.match(text)


def parse_handoff_field(value: Any) -> tuple[str, Any]:
    """Interpret the block ``handoff:`` value.

    Returns one of ``("comment", id)``, ``("issue", number)``,
    ``("none", reason)``, ``("missing", None)`` or ``("invalid", raw)``.
    """

    if not isinstance(value, str) or not value.strip():
        return "missing", None
    text = value.strip()
    match = _HANDOFF_FIELD_COMMENT_RE.match(text)
    if match:
        return "comment", match.group(1)
    match = _match_issue_comment(text)
    if match:
        return "comment", match.group(2)
    match = _HANDOFF_FIELD_ISSUE_RE.match(text)
    if match:
        return "issue", int(match.group(1))
    match = _HANDOFF_FIELD_NONE_RE.match(text)
    if match:
        reason = match.group(1).strip()
        reason = re.sub(r"^[（(\[「]\s*|\s*[）)\]」]$", "", reason).strip(" 　:：-—")
        return "none", reason or "理由なし"
    return "invalid", text


def handoff_field_comment_issue(value: Any) -> int | None:
    """Issue number written before the comment ID (``issue#99 7733916632`` → 99,
    ``#1395 comment 7531474875`` → 1395).

    ``None`` for every other form.  Used to check that the comment belongs to
    that Issue (#1856); ``parse_handoff_field`` keeps its two-value shape.
    """

    if not isinstance(value, str):
        return None
    match = _match_issue_comment(value.strip())
    return int(match.group(1)) if match else None


def _dod_level(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    token = value.strip().split()[0] if value.strip() else ""
    return token if token in DOD_RANK else None


def _max_level(levels: Iterable[str | None]) -> str | None:
    known = [lvl for lvl in levels if lvl in DOD_RANK]
    return max(known, key=lambda lvl: DOD_RANK[lvl]) if known else None


def _feature_issue(feature: str) -> int | None:
    match = _ISSUE_REF_RE.search(feature)
    return int(match.group(1)) if match else None


def _normalize_feature(feature: str) -> str:
    return re.sub(r"\s+", " ", feature.strip())


@dataclass
class PR:
    number: int
    title: str
    body: str | None
    url: str
    created_at: datetime
    merged_at: datetime
    head_ref: str | None
    block: dict[str, Any] | None

    @property
    def pr_type(self) -> str:
        return self.block["type"] if self.block else "unknown"


# --------------------------------------------------------------------------
# Collection
# --------------------------------------------------------------------------


def fetch_merged_prs(reader: Reader, since: datetime) -> list[PR]:
    """Every PR merged at or after ``since`` (closed PRs sorted by update)."""

    def page_is_older(chunk: list[Any]) -> bool:
        last = parse_ts(chunk[-1].get("updated_at")) if chunk and isinstance(chunk[-1], Mapping) else None
        return last is not None and last < since

    raw = reader.paginate(
        reader.path("/pulls"),
        {"state": "closed", "sort": "updated", "direction": "desc"},
        stop=page_is_older,
    )
    seen: dict[int, PR] = {}
    for item in raw:
        if not isinstance(item, Mapping) or not isinstance(item.get("number"), int):
            continue
        merged = parse_ts(item.get("merged_at"))
        created = parse_ts(item.get("created_at"))
        if merged is None or created is None or merged < since or item["number"] in seen:
            continue
        head = item.get("head") if isinstance(item.get("head"), Mapping) else {}
        seen[item["number"]] = PR(
            number=item["number"],
            title=str(item.get("title") or ""),
            body=item.get("body") if isinstance(item.get("body"), str) else None,
            url=str(item.get("html_url") or ""),
            created_at=created,
            merged_at=merged,
            head_ref=head.get("ref") if isinstance(head.get("ref"), str) else None,
            block=parse_block(item.get("body")),
        )
    return sorted(seen.values(), key=lambda pr: (pr.merged_at, pr.number))


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------


def metric_v1(day_prs: list[PR]) -> dict[str, Any]:
    breakdown = {t: 0 for t in PR_TYPES}
    for pr in day_prs:
        breakdown[pr.pr_type] += 1
    return metric(
        MEASURED,
        value=len(day_prs),
        numerator=None,
        denominator=None,
        breakdown={k: v for k, v in breakdown.items() if v},
        evidence=[pr.url for pr in day_prs],
        dedup_unit="PR number",
    )


def metric_q1(prs: list[PR], cohort_start: datetime, cohort_end: datetime, as_of: datetime) -> dict[str, Any]:
    cohort = [pr for pr in prs if cohort_start <= pr.merged_at < cohort_end]
    complete = [pr for pr in cohort if pr.merged_at + Q1_WINDOW <= as_of]
    pending = [pr.number for pr in cohort if pr.merged_at + Q1_WINDOW > as_of]
    fixes = [
        pr
        for pr in prs
        if pr.block and pr.block["type"] == "fix" and pr.block.get("fix_cause") in Q1_CAUSES
    ]
    regressed: list[int] = []
    fixed_by: dict[str, list[int]] = {}
    unknown_in_window: set[int] = set()
    for target in complete:
        window_end = target.merged_at + Q1_WINDOW
        hits = sorted(
            f.number
            for f in fixes
            if target.number in f.block["fix_of"] and target.merged_at < f.merged_at <= window_end
        )
        if hits:
            regressed.append(target.number)
            fixed_by[str(target.number)] = hits
        unknown_in_window.update(
            p.number for p in prs if p.block is None and target.merged_at < p.merged_at <= window_end
        )
    # A fix_of number that is not a merged PR in range (most often a PR
    # merged before the cohort, then a PR not merged, then an Issue number
    # written by mistake; which one is not determined) matches no target, so
    # the fix silently drops out of Q1.  Surface it; the counts above stay
    # unchanged and no extra GET is made (#1808, #1810).
    known_numbers = {pr.number for pr in prs}
    fix_of_unmatched: dict[str, list[int]] = {}
    for f in fixes:
        if f.merged_at < cohort_start:
            continue
        missing = sorted({n for n in f.block["fix_of"] if n not in known_numbers})
        if missing:
            fix_of_unmatched[str(f.number)] = missing
    detail = {
        "cohort": f"merged {iso_jst(cohort_start)} .. {iso_jst(cohort_end)}",
        "pending": pending,
        "fixed_by": fixed_by,
        "unknown_block_prs_in_observation": sorted(unknown_in_window),
        "numerator_is_lower_bound": bool(unknown_in_window),
        "fix_of_unmatched": dict(sorted(fix_of_unmatched.items(), key=lambda kv: int(kv[0]))),
        "fix_of_unmatched_note": (
            "fix_of の番号が集計範囲の merge 済み PR に無い。cohort より前に merge された PR、"
            "未 merge の PR、または Issue 番号のどれか（どれかは判定していない）。回帰の数には入れていない"
        ),
    }
    if not complete:
        status = PENDING if pending else NOT_APPLICABLE
        reason = "観測7日が完了した merge がない" if pending else "対象 cohort の merge が0件"
        return metric(status, reason=reason, detail=detail)
    return metric(
        MEASURED,
        value=round(len(regressed) / len(complete), 4),
        numerator=len(regressed),
        denominator=len(complete),
        breakdown={"regressed": regressed, "clean": sorted({p.number for p in complete} - set(regressed))},
        evidence=[p.url for p in complete],
        detail=detail,
        dedup_unit="PR number (target), PR number (fix)",
    )


def _review_counts(reader: Reader, pr: PR) -> dict[str, int]:
    reviews = reader.paginate(reader.path(f"/pulls/{pr.number}/reviews"))
    formal = verdict = 0
    seen: set[Any] = set()
    for review in reviews:
        if not isinstance(review, Mapping) or review.get("id") in seen:
            continue
        seen.add(review.get("id"))
        if review.get("state") == "CHANGES_REQUESTED":
            formal += 1
        elif _VERDICT_RE.search(str(review.get("body") or "")):
            verdict += 1
    return {"formal": formal, "verdict": verdict, "total": formal + verdict}


def metric_q2(reader: Reader, day_prs: list[PR]) -> dict[str, Any]:
    if not day_prs:
        # Same as Q3 / F1 / R1: 0/0 must not read as "no changes requested".
        return metric(NOT_APPLICABLE, reason="対象日の merge が0件")
    per_pr: dict[str, Any] = {}
    failed: list[int] = []
    for pr in day_prs:
        try:
            per_pr[str(pr.number)] = _review_counts(reader, pr)
        except ApiError:
            per_pr[str(pr.number)] = UNKNOWN
            failed.append(pr.number)
    known = [v for v in per_pr.values() if isinstance(v, dict)]
    breakdown = {
        "per_pr": per_pr,
        "prs_with_changes": sum(1 for v in known if v["total"] > 0),
        "formal_changes_requested": sum(v["formal"] for v in known),
        "verdict_changes_required": sum(v["verdict"] for v in known),
    }
    note = "正式な CHANGES_REQUESTED と、レビュー本文の判定行（CHANGES_REQUIRED 等）を別に数える。発見能力でもあるため単独で悪化と見ない"
    if failed:
        return unknown(f"レビューを取得できない PR: {failed}", partial=breakdown, note=note)
    return metric(
        MEASURED,
        value=sum(v["total"] for v in known),
        numerator=breakdown["prs_with_changes"],
        denominator=len(day_prs),
        breakdown=breakdown,
        note=note,
        dedup_unit="review id",
    )


@dataclass(frozen=True)
class GateCheck:
    """One merge gate check: the job ``job`` of the workflow file ``path``.

    ``workflow`` is the workflow display name, used to notice a rename (a
    run whose path matches but whose name does not, or the other way round).
    ``every_pr`` is False for workflows with ``paths`` filters, which do not
    run on every PR, so their absence alone is not a rename.
    """

    path: str
    workflow: str
    job: str
    every_pr: bool


# Q3 gate checks (docs/process/dev-metrics.md §2 Q3, #1313).  Confirmed against
# the check runs of PR #1310 / #1312 on 2026-12-04: ``preflight`` (its steps
# include the build / test of the PR), ``pr-review-evidence`` and the Pages
# ``build``.  Every other workflow or job (``amazon-q-*``, Pages ``preview`` /
# ``deploy``, queue refill ...) is Q3-aux: reported, not used for quality.
Q3_GATE_CHECKS: tuple[GateCheck, ...] = (
    GateCheck(".github/workflows/pr-preflight.yml", "PR Preflight", "preflight", True),
    GateCheck(".github/workflows/pr-review-evidence.yml", "PR Review Evidence (#977)", "pr-review-evidence", True),
    GateCheck(".github/workflows/publish-site.yml", "Publish Sado Investment Lab", "build", False),
)


@dataclass(frozen=True)
class Attempt:
    run_id: int
    attempt: int
    conclusion: str | None
    path: str | None
    workflow: str | None


def _attempts_for_pr(reader: Reader, pr: PR) -> list[Attempt]:
    if not pr.head_ref:
        raise ApiError(-3, f"pull {pr.number}", "head ref unknown")
    # ``created`` narrows the listing server-side when a branch name is reused;
    # the exact PR-lifetime bound below is still applied (UTC date is a lower bound).
    runs = reader.paginate(
        reader.path("/actions/runs"),
        {"branch": pr.head_ref, "created": f">={pr.created_at.date().isoformat()}"},
        list_key="workflow_runs",
    )
    attempts: dict[tuple[int, int], Attempt] = {}
    for run in runs:
        if not isinstance(run, Mapping) or not isinstance(run.get("id"), int):
            continue
        created = parse_ts(run.get("created_at"))
        if run.get("head_branch") != pr.head_ref or created is None:
            continue
        if not (pr.created_at <= created <= pr.merged_at):
            continue
        path = run.get("path") if isinstance(run.get("path"), str) else None
        name = run.get("name") if isinstance(run.get("name"), str) else None
        latest = run.get("run_attempt") if isinstance(run.get("run_attempt"), int) else 1
        attempts[(run["id"], latest)] = Attempt(run["id"], latest, run.get("conclusion"), path, name)
        for n in range(1, latest):
            prior = reader.get(reader.path(f"/actions/runs/{run['id']}/attempts/{n}"))
            conclusion = prior.get("conclusion") if isinstance(prior, Mapping) else None
            attempts[(run["id"], n)] = Attempt(run["id"], n, conclusion, path, name)
    return [attempts[key] for key in sorted(attempts)]


def _gate_workflow(attempt: Attempt) -> tuple[list[GateCheck] | None, str | None]:
    """Gate checks of the attempt's workflow, and a rename problem if any.

    ``None`` checks: the path and the name each match a *different* row of
    ``Q3_GATE_CHECKS`` (#1320, ❤️レイ PR #1318 P3-1).  The (name, path) pair
    is not in the list, so the attempt is counted in neither gate nor aux and
    the problem makes Q3 UNKNOWN.
    """

    by_path = [g for g in Q3_GATE_CHECKS if attempt.path is not None and g.path == attempt.path]
    by_name = [g for g in Q3_GATE_CHECKS if attempt.workflow is not None and g.workflow == attempt.workflow]
    if by_path and by_name and not [g for g in by_path if g in by_name]:
        return None, (
            f"workflow {attempt.path} の名前 {attempt.workflow!r} が一覧の別の行と一致"
            f"（一覧で {attempt.path} の名前は {by_path[0].workflow!r}、{attempt.workflow!r} の path は {by_name[0].path}）"
        )
    if by_path and attempt.workflow is not None and not by_name:
        return by_path, f"workflow {attempt.path} の名前が {attempt.workflow!r}（一覧は {by_path[0].workflow!r}）"
    if by_name and attempt.path is not None and not by_path:
        return by_name, f"workflow {attempt.workflow!r} の path が {attempt.path}（一覧は {by_name[0].path}）"
    return by_path or by_name, None


def _q3_counts() -> dict[str, int]:
    return {"attempts": 0, "failed_attempts": 0, "unfinished_attempts": 0}


def _q3_add(counts: dict[str, int], conclusion: str | None) -> None:
    counts["attempts"] += 1
    if conclusion in CI_FAILURE_CONCLUSIONS:
        counts["failed_attempts"] += 1
    elif conclusion is None:
        counts["unfinished_attempts"] += 1


def _job_verdict(conclusions: list[str | None]) -> str | None:
    """One conclusion for a set of jobs: failed > unfinished > success-like."""

    if any(c in CI_FAILURE_CONCLUSIONS for c in conclusions):
        return "failure"
    if any(c is None for c in conclusions):
        return None
    return "success"


def _split_pr_attempts(
    reader: Reader, attempts: list[Attempt], problems: list[str], seen_gate: set[str]
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Split one PR's attempts into gate / aux counts (and the all-run counts)."""

    total, gate, aux = _q3_counts(), _q3_counts(), _q3_counts()
    for att in attempts:
        _q3_add(total, att.conclusion)
        checks, rename = _gate_workflow(att)
        if rename:
            problems.append(rename)
        if checks is None:
            continue
        if not checks:
            _q3_add(aux, att.conclusion)
            continue
        seen_gate.update(g.path for g in checks)
        jobs = reader.paginate(
            reader.path(f"/actions/runs/{att.run_id}/attempts/{att.attempt}/jobs"), list_key="jobs"
        )
        jobs = [j for j in jobs if isinstance(j, Mapping) and isinstance(j.get("name"), str)]
        if not jobs:
            if att.conclusion in CI_FAILURE_CONCLUSIONS:
                # The gate workflow itself failed before any job (startup_failure etc.).
                _q3_add(gate, att.conclusion)
            elif att.conclusion is None:
                _q3_add(gate, None)
            else:
                problems.append(f"gate workflow {att.path or att.workflow} の run {att.run_id}#{att.attempt} に job がない")
            continue
        wanted = {g.job for g in checks}
        gate_jobs = [j for j in jobs if j["name"] in wanted]
        other_jobs = [j for j in jobs if j["name"] not in wanted]
        missing = sorted(wanted - {j["name"] for j in gate_jobs})
        if missing:
            problems.append(
                f"gate job {missing} が workflow {att.path or att.workflow} の run {att.run_id}#{att.attempt} に見つからない"
                f"（job: {sorted(j['name'] for j in jobs)}）"
            )
        if gate_jobs:
            _q3_add(gate, _job_verdict([j.get("conclusion") for j in gate_jobs]))
        if other_jobs:
            _q3_add(aux, _job_verdict([j.get("conclusion") for j in other_jobs]))
    return total, gate, aux


def _q3_summary(per_pr: Mapping[str, Any], key: str, denominator: int) -> dict[str, Any]:
    known = [v[key] for v in per_pr.values() if isinstance(v, dict)]
    return {
        "attempts": sum(v["attempts"] for v in known),
        "failed_attempts": sum(v["failed_attempts"] for v in known),
        "unfinished_attempts": sum(v["unfinished_attempts"] for v in known),
        "prs_with_failure": sum(1 for v in known if v["failed_attempts"]),
        "prs": denominator,
    }


def metric_q3(reader: Reader, day_prs: list[PR]) -> dict[str, Any]:
    per_pr: dict[str, Any] = {}
    failed: list[int] = []
    problems: list[str] = []
    seen_gate: set[str] = set()
    for pr in day_prs:
        try:
            attempts = _attempts_for_pr(reader, pr)
            total, gate, aux = _split_pr_attempts(reader, attempts, problems, seen_gate)
        except ApiError:
            per_pr[str(pr.number)] = UNKNOWN
            failed.append(pr.number)
            continue
        per_pr[str(pr.number)] = {**total, "gate": gate, "aux": aux}
    known = [v for v in per_pr.values() if isinstance(v, dict)]
    with_runs = sum(1 for v in known if v["attempts"])
    if with_runs:
        for g in Q3_GATE_CHECKS:
            if g.every_pr and g.path not in seen_gate:
                problems.append(f"gate workflow {g.path}（{g.workflow}）の run が対象日の PR に1件もない（名前変更の可能性）")
    problems = list(dict.fromkeys(problems))
    gate_summary = _q3_summary(per_pr, "gate", len(day_prs))
    aux_summary = _q3_summary(per_pr, "aux", len(day_prs))
    breakdown = {
        "per_pr": per_pr,
        "attempts": sum(v["attempts"] for v in known),
        "failed_attempts": sum(v["failed_attempts"] for v in known),
        "prs_with_failure": sum(1 for v in known if v["failed_attempts"]),
        "gate": gate_summary,
        "aux": aux_summary,
        "gate_checks": [f"{g.path}:{g.job}" for g in Q3_GATE_CHECKS],
    }
    note = (
        "品質の値は merge gate のチェック（gate_checks の job）の失敗だけ。それ以外の workflow・job は Q3-aux"
        "（参考、品質の判定に使わない）。attempt 単位（workflow run の各 attempt）と PR 単位（失敗 attempt が"
        "1つ以上ある PR）を分ける。対象は PR 作成から merge までに head branch で作られた run。"
        "失敗 = failure / timed_out / startup_failure。breakdown 直下の attempts / failed_attempts は workflow run の"
        "attempt 全体。gate workflow の attempt は gate job（gate）とそれ以外の job（aux）に分けて数えるため、"
        "gate と aux の attempts の和は全体より多くなることがある"
    )
    if failed:
        return unknown(f"CI 実行履歴を取得できない PR: {failed}", partial=breakdown, note=note)
    if not day_prs:
        return metric(NOT_APPLICABLE, reason="対象日の merge が0件", breakdown=breakdown)
    if problems:
        return unknown(
            "merge gate のチェックを一覧の名前で特定できない: " + " / ".join(problems),
            partial=breakdown,
            note=note,
        )
    return metric(
        MEASURED,
        value=gate_summary["prs_with_failure"],
        numerator=gate_summary["prs_with_failure"],
        denominator=len(day_prs),
        breakdown=breakdown,
        note=note,
        dedup_unit="(run id, attempt) / PR number",
    )


def _linked_issue(pr: PR) -> int | None:
    if pr.block:
        for feature in pr.block["features"]:
            number = _feature_issue(feature)
            if number:
                return number
    match = _TITLE_ISSUE_RE.search(pr.title)
    return int(match.group(1)) if match else None


HANDOFF_FIELD_OK = "ok"
HANDOFF_FIELD_MISSING = "missing"
HANDOFF_FIELD_NONE = "none"
HANDOFF_FIELD_INVALID = "invalid"
HANDOFF_FIELD_API_ERROR = "api_error"
# kind reported when the declared handoff has no ``Status: READY_*`` line.
DECLARED_KIND = "DECLARED"


def _declared_handoff(reader: Reader, pr: PR) -> tuple[tuple[datetime, str, str] | None, str, str | None]:
    """Resolve the block ``handoff:`` field (#1207 M2.2).

    Returns ``(found, state, detail)``.  ``found`` is ``(time, source, kind)``
    when ``state`` is ``ok``.  ``detail`` is the reason text for ``none`` and
    the problem for ``invalid`` / ``api_error``.  A declared handoff created
    after the PR opened is not used (same bound as the fallback search).
    """

    raw = pr.block.get("handoff") if pr.block else None
    field_kind, value = parse_handoff_field(raw)
    if field_kind == "missing":
        return None, HANDOFF_FIELD_MISSING, None
    if field_kind == "none":
        return None, HANDOFF_FIELD_NONE, value
    if field_kind == "invalid":
        return None, HANDOFF_FIELD_INVALID, "unparseable"
    if field_kind == "comment":
        path, source = f"/issues/comments/{value}", f"handoff field: comment {value}"
    else:
        path, source = f"/issues/{value}", f"handoff field: issue #{value} body"
    try:
        item = reader.get(reader.path(path))
    except ApiError as exc:
        state = HANDOFF_FIELD_INVALID if exc.status in (404, 410) else HANDOFF_FIELD_API_ERROR
        return None, state, f"fetch_{exc.status}"
    if not isinstance(item, Mapping):
        return None, HANDOFF_FIELD_INVALID, "unexpected_shape"
    if field_kind == "issue" and item.get("pull_request"):
        return None, HANDOFF_FIELD_INVALID, "not_an_issue"
    expected_issue = handoff_field_comment_issue(raw) if field_kind == "comment" else None
    if expected_issue is not None:
        # ``issue#N <comment>``: the comment must be on Issue N (#1856).
        issue_url = str(item.get("issue_url") or "")
        if not re.search(rf"/issues/{expected_issue}$", issue_url):
            return None, HANDOFF_FIELD_INVALID, "issue_mismatch"
    created = parse_ts(item.get("created_at"))
    if created is None:
        return None, HANDOFF_FIELD_INVALID, "no_created_at"
    if created > pr.created_at:
        return None, HANDOFF_FIELD_INVALID, "after_pr_open"
    status = _READY_STATUS_RE.search(str(item.get("body") or ""))
    return (created, source, status.group(1) if status else DECLARED_KIND), HANDOFF_FIELD_OK, None


def _search_handoff(reader: Reader, pr: PR) -> tuple[datetime | None, str, str | None]:
    """Fallback search (pre-#1246): body ``handoff <id>`` then the linked Issue."""

    for comment_id in _HANDOFF_ID_RE.findall(pr.body or ""):
        try:
            comment = reader.get(reader.path(f"/issues/comments/{comment_id}"))
        except ApiError:
            continue
        created = parse_ts(comment.get("created_at")) if isinstance(comment, Mapping) else None
        status = _READY_STATUS_RE.search(str(comment.get("body") or "")) if created else None
        # Same bound as the Issue path: a handoff must exist before the PR opened.
        if created and created <= pr.created_at and status:
            return created, f"comment {comment_id}", status.group(1)
    issue = _linked_issue(pr)
    if issue is None:
        return None, "handoff_not_found", None
    candidates: list[tuple[datetime, str, str]] = []
    try:
        meta = reader.get(reader.path(f"/issues/{issue}"))
        comments = reader.paginate(reader.path(f"/issues/{issue}/comments"))
    except ApiError:
        return None, "api_error", None
    created = parse_ts(meta.get("created_at")) if isinstance(meta, Mapping) else None
    status = _READY_STATUS_RE.search(str(meta.get("body") or "")) if isinstance(meta, Mapping) else None
    if created and status:
        candidates.append((created, f"issue #{issue} body", status.group(1)))
    for comment in comments:
        if not isinstance(comment, Mapping):
            continue
        when = parse_ts(comment.get("created_at"))
        status = _READY_STATUS_RE.search(str(comment.get("body") or ""))
        if when and status:
            candidates.append((when, f"comment {comment.get('id')}", status.group(1)))
    before = [c for c in candidates if c[0] <= pr.created_at]
    if not before:
        return None, "handoff_not_found", None
    return max(before, key=lambda c: c[0])


def _find_handoff(reader: Reader, pr: PR) -> tuple[datetime | None, str, str | None, dict[str, Any]]:
    """Return (handoff time, how it was found or why not, handoff kind, field info).

    Priority (#1207 M2.2): the block ``handoff:`` field first.  ``none`` is
    returned as ``handoff_none`` without searching.  A missing / unreadable
    field falls back to the earlier search; when that also fails the PR is
    excluded as ``handoff_invalid`` (a field was given but could not be used)
    or ``handoff_not_found`` (no field).
    """

    found, state, detail = _declared_handoff(reader, pr)
    info: dict[str, Any] = {"state": state}
    if detail is not None:
        info["detail"] = detail
    if found is not None:
        return found[0], found[1], found[2], info
    if state == HANDOFF_FIELD_NONE:
        return None, "handoff_none", None, info
    when, how, kind = _search_handoff(reader, pr)
    if when is None and how == "handoff_not_found":
        if state == HANDOFF_FIELD_INVALID:
            how = "handoff_invalid"
        elif state == HANDOFF_FIELD_API_ERROR:
            how = "api_error"
    return when, how, kind, info


def metric_f1(reader: Reader, day_prs: list[PR]) -> dict[str, Any]:
    leads: list[float] = []
    to_open: list[float] = []
    to_merge: list[float] = []
    rows: dict[str, Any] = {}
    excluded: dict[str, list[int]] = {}
    none_by_reason: dict[str, list[int]] = {}
    kinds: dict[str, int] = {}
    field_states: dict[str, int] = {}
    fallback_after_field_problem: list[int] = []
    for pr in day_prs:
        when, how, kind, info = _find_handoff(reader, pr)
        field_states[info["state"]] = field_states.get(info["state"], 0) + 1
        if how == "handoff_none":
            none_by_reason.setdefault(info.get("detail") or "理由なし", []).append(pr.number)
            continue
        if when is None:
            excluded.setdefault(how, []).append(pr.number)
            continue
        lead = hours(pr.merged_at - when)
        leads.append(lead)
        to_open.append(max(0.0, hours(pr.created_at - when)))
        to_merge.append(hours(pr.merged_at - pr.created_at))
        kinds[kind] = kinds.get(kind, 0) + 1
        row = {"handoff": iso_jst(when), "source": how, "kind": kind, "lead_hours": lead}
        if info["state"] in (HANDOFF_FIELD_INVALID, HANDOFF_FIELD_API_ERROR):
            row["handoff_field_problem"] = info.get("detail")
            fallback_after_field_problem.append(pr.number)
        rows[str(pr.number)] = row
    handoff_none = {
        "count": sum(len(v) for v in none_by_reason.values()),
        "by_reason": {reason: sorted(prs) for reason, prs in sorted(none_by_reason.items())},
    }
    handoff_field = {
        "states": dict(sorted(field_states.items())),
        "fallback_after_field_problem": fallback_after_field_problem,
    }
    note = (
        "handoff（PR本文の dev-metrics-v1 `handoff:` を最優先。無い・読めない場合は本文の handoff ID → 対象 Issue の"
        " Status: READY_FOR_IMPLEMENTATION / READY_AFTER_PREFLIGHT。kind で区別）→ merge。`handoff: none` の PR は分母に入れず"
        " handoff_none に理由別で出す。handoff_to_pr_open は実装中、"
        "pr_open_to_merge は CI・レビュー・Owner・依存待ちの合計。待ちの内訳は v1 では分離しない"
    )
    if not day_prs:
        return metric(NOT_APPLICABLE, reason="対象日の merge が0件")
    if not leads and not excluded and handoff_none["count"]:
        return metric(
            NOT_APPLICABLE,
            reason="対象日の merge はすべて handoff: none（依頼元なしの着手）",
            handoff_none=handoff_none,
            note=note,
        )
    if not leads:
        return unknown(
            "handoff を特定できた PR がない",
            excluded=excluded,
            handoff_none=handoff_none,
            handoff_field=handoff_field,
            note=note,
        )
    return metric(
        MEASURED,
        value=round(statistics.median(leads), 2),
        numerator=None,
        denominator=None,
        breakdown={
            "unit": "hours",
            "median": round(statistics.median(leads), 2),
            "p90": nearest_rank(leads, 0.9),
            "n": len(leads),
            "excluded": excluded,
            "excluded_count": sum(len(v) for v in excluded.values()),
            "handoff_none": handoff_none,
            "handoff_field": handoff_field,
            "handoff_kinds": dict(sorted(kinds.items())),
            "handoff_to_pr_open_median": round(statistics.median(to_open), 2),
            "pr_open_to_merge_median": round(statistics.median(to_merge), 2),
            "per_pr": rows,
        },
        note=note,
        dedup_unit="PR number",
    )


def _comment_author(comment: Mapping[str, Any]) -> str | None:
    user = comment.get("user")
    login = user.get("login") if isinstance(user, Mapping) else None
    return login if isinstance(login, str) and login else None


def _index_timeline(
    comments: list[Any], authors: frozenset[str] | None = None
) -> tuple[list[tuple[datetime, int, dict[str, Any]]], list[str], int]:
    """Accepted index publications, problems, and publications rejected by author.

    ``authors`` empty/None keeps the pointer-only behaviour (every publication is
    read, poster unverified).  With an allow-list, publications by anyone else
    are ignored before the revision-order check, so a forged high revision
    cannot make later genuine revisions look like a regression.
    """

    timeline: list[tuple[datetime, int, dict[str, Any]]] = []
    problems: list[str] = []
    rejected = 0
    for comment in comments:
        if not isinstance(comment, Mapping):
            continue
        body = str(comment.get("body") or "")
        when = parse_ts(comment.get("created_at"))
        if not publication_markers(body)["is_publication"] or when is None:
            continue
        if authors and _comment_author(comment) not in authors:
            rejected += 1
            continue
        payloads = extract_index_payloads(body)
        valid = [p for p in payloads if p not in (MALFORMED, UNCLOSED) and not validate_index(p, DEFAULT_AUTHORITIES)]
        if len(valid) != 1:
            problems.append(f"{iso_jst(when)} comment {comment.get('id')}: index を一意に読めない")
            continue
        timeline.append((when, valid[0]["revision"], valid[0]))
    timeline.sort(key=lambda row: row[0])
    accepted: list[tuple[datetime, int, dict[str, Any]]] = []
    for row in timeline:
        if accepted and row[1] <= accepted[-1][1]:
            problems.append(f"{iso_jst(row[0])} revision {row[1]} が後退・重複")
            continue
        accepted.append(row)
    return accepted, problems, rejected


def _has_ready(table: Any) -> bool:
    if not isinstance(table, Mapping):
        return False
    return any(
        isinstance(item, Mapping) and item.get("state") == READY_STATE
        for lane in QUEUE_LANES
        for item in (table.get(lane) or [])
    )


def _has_items(table: Any) -> bool:
    if not isinstance(table, Mapping):
        return False
    return any(table.get(lane) for lane in QUEUE_LANES)


def metric_f2(
    reader: Reader,
    queue_issue: int,
    start: datetime,
    end: datetime,
    *,
    workers: Iterable[str] | None = None,
    index_authors: Iterable[str] | None = None,
    extra_errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Idle worker-minutes from the #738 index history.

    ``workers`` selects which workers make up ``value``.  When omitted, the
    targets are the workers that had at least one now/next/reserve item at any
    point in the observed window; ``per_worker_idle_minutes`` always lists
    every worker and the rest appear in ``excluded_workers`` with a reason.
    """

    path = reader.path(f"/issues/{queue_issue}/comments")
    try:
        comments = reader.paginate(path)
    except ApiError as exc:
        return unknown(f"#{queue_issue} のコメントを取得できない（{exc.status}）")
    authors = frozenset(a for a in (index_authors or ()) if a)
    timeline, problems, rejected = _index_timeline(comments, authors or None)
    if rejected and extra_errors is not None:
        extra_errors.append({"path": path, "status": "index_author_not_allowed", "count": rejected})
    in_window_problems = [p for p in problems if start <= _problem_time(p) < end] if problems else []
    before = [row for row in timeline if row[0] <= start]
    if not before:
        return unknown(f"対象日開始時点の #{queue_issue} index がない（履歴の穴）")
    if in_window_problems:
        return unknown("対象日内に読めない index 公開がある（履歴の穴）", problems=in_window_problems)
    segments: list[tuple[datetime, datetime, dict[str, Any]]] = []
    active = [before[-1]] + [row for row in timeline if start < row[0] < end]
    for pos, (when, _rev, payload) in enumerate(active):
        seg_start = max(when, start)
        seg_end = active[pos + 1][0] if pos + 1 < len(active) else end
        if seg_end > seg_start:
            segments.append((seg_start, seg_end, payload))
    idle: dict[str, float] = {}
    assigned: set[str] = set()
    for seg_start, seg_end, payload in segments:
        for worker, table in payload["workers"].items():
            minutes = round((seg_end - seg_start).total_seconds() / 60, 1)
            idle.setdefault(worker, 0.0)
            if _has_items(table):
                assigned.add(worker)
            if not _has_ready(table):
                idle[worker] = round(idle[worker] + minutes, 1)
    requested = [w for w in dict.fromkeys(workers or ()) if w]
    if requested:
        selection = "argument"
        missing = [w for w in requested if w not in idle]
        if missing:
            return unknown(
                f"--workers の worker が対象時間の index に載っていない: {missing}",
                partial={"per_worker_idle_minutes": dict(sorted(idle.items()))},
            )
        targets = set(requested)
        reason_out = "--workers の指定外"
    else:
        selection = "assigned_in_window"
        targets = assigned
        reason_out = "対象時間内に now/next/reserve の項目が一度もない（割当なし）"
    excluded = {w: reason_out for w in sorted(idle) if w not in targets}
    return metric(
        MEASURED,
        value=round(sum(idle[w] for w in targets), 1),
        numerator=None,
        denominator=None,
        breakdown={
            "unit": "worker_minutes",
            "worker_selection": selection,
            "target_workers": sorted(targets),
            "excluded_workers": excluded,
            "per_worker_idle_minutes": dict(sorted(idle.items())),
            "revisions": [rev for _, rev, _ in active],
            "observed_until": iso_jst(end),
            "index_authors_verified": bool(authors),
        },
        note=(
            "value は target_workers の合計。worker ごとに、now/next/reserve に READY_FOR_IMPLEMENTATION がない時間。"
            "競合・稼働可否は index から判定できないため、READY の有無だけを見る。"
            "per_worker_idle_minutes は対象外の worker も含めて全員を出す"
        ),
        dedup_unit="index revision",
    )


def _problem_time(problem: str) -> datetime:
    try:
        return datetime.fromisoformat(problem.split(" ", 1)[0]).astimezone(timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _pr_refs(pr: PR) -> list[int]:
    """Issue numbers the PR body cites with ``Refs`` / ``Closes`` / ``Fixes`` (#1798)."""

    found: set[int] = set()
    for group in _PR_REFS_RE.findall(pr.body or ""):
        found.update(int(n) for n in _PR_REF_NUM_RE.findall(group))
    found.discard(pr.number)
    return sorted(found)


def _verified_lines(texts: Iterable[str]) -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    for text in texts:
        for level, feature, evidence in _DOD_VERIFIED_RE.findall(text or ""):
            found.add((_normalize_feature(feature), level, evidence.strip()))
    return found


def _posted_at(item: Mapping[str, Any]) -> datetime | None:
    """Comments carry ``created_at``; PR reviews carry ``submitted_at``."""

    return parse_ts(item.get("created_at")) or parse_ts(item.get("submitted_at"))


def metric_r1(reader: Reader, day_prs: list[PR], as_of: datetime) -> dict[str, Any]:
    if not day_prs:
        return metric(NOT_APPLICABLE, reason="対象日の merge が0件")
    with_block = [pr for pr in day_prs if pr.block and pr.block["features"]]
    unknown_prs = [pr.number for pr in day_prs if not (pr.block and pr.block["features"])]
    if not with_block:
        return unknown("feature を書いた dev-metrics-v1 ブロックのある PR がない", unknown_prs=unknown_prs)
    features: dict[str, dict[str, Any]] = {}
    for pr in with_block:
        for feature in pr.block["features"]:
            key = _normalize_feature(feature)
            row = features.setdefault(key, {"prs": [], "targets": [], "claims": []})
            row["prs"].append(pr.number)
            row["targets"].append(pr.block["dod_target"])
            row["claims"].append(pr.block["dod_claimed"])
    refs = {pr.number: _pr_refs(pr) for pr in with_block}
    # Each PR's own sources (#1798): its reviews, its comments and the comments
    # of the Issues its body ``Refs``.  A proof matched via ``Refs`` counts for a
    # PR only if it is written in one of these.
    own_sources = {
        n: {f"/pulls/{n}/reviews", f"/issues/{n}/comments"} | {f"/issues/{r}/comments" for r in refs[n]}
        for n in refs
    }
    source_texts: dict[str, list[str]] = {}
    fetch_failed: list[str] = []
    after_as_of = 0
    no_timestamp = 0
    sources = {s for own in own_sources.values() for s in own}
    sources |= {f"/issues/{_feature_issue(f)}/comments" for f in features if _feature_issue(f)}
    for suffix in sorted(sources):
        try:
            items = [item for item in reader.paginate(reader.path(suffix)) if isinstance(item, Mapping)]
        except ApiError:
            fetch_failed.append(suffix)
            continue
        kept = source_texts.setdefault(suffix, [])
        for item in items:
            body = str(item.get("body") or "")
            if not _DOD_VERIFIED_RE.search(body):
                continue
            posted = _posted_at(item)
            # Only proofs posted by as_of count, so re-running a past date gives
            # the same ``final`` value.  No timestamp -> cannot prove it -> skip.
            if posted is None:
                no_timestamp += 1
            elif posted > as_of:
                after_as_of += 1
            else:
                kept.append(body)
    verified = _verified_lines(t for texts in source_texts.values() for t in texts)
    own_verified = {
        n: _verified_lines(t for s in sorted(own) for t in source_texts.get(s, [])) for n, own in own_sources.items()
    }

    def rank(hit: tuple[str, str, str]) -> tuple[int, str, str]:
        return (DOD_RANK[hit[0]], hit[1], hit[2])

    rows = {}
    for key, row in sorted(features.items()):
        prs = sorted(set(row["prs"]))
        # Matched via the feature string: pooled over every source, as before.
        hits = {(lvl, ev, "feature") for feat, lvl, ev in verified if feat == key}
        per_pr: dict[str, dict[str, Any]] = {}
        for n in prs:
            ref_keys = {f"#{r}": r for r in refs[n]}
            pr_levels = []
            for feat, lvl, ev in own_verified[n]:
                if feat == key:
                    pr_levels.append(lvl)
                elif feat in ref_keys:
                    pr_levels.append(lvl)
                    hits.add((lvl, ev, f"refs #{ref_keys[feat]}"))
            per_pr[str(n)] = {"refs": refs[n], "dod_verified": _max_level(pr_levels)}
        ordered = sorted(hits, key=rank)
        rows[key] = {
            "prs": prs,
            "dod_target": _max_level(row["targets"]),
            "dod_claimed": _max_level(row["claims"]),
            "dod_verified": _max_level(lvl for lvl, _, _ in ordered),
            # ``matched_via`` is written only for a ``refs #N`` match; an entry
            # without it matched the feature string (shape kept from M2).
            "verified": [
                {"level": lvl, "evidence": ev} if via == "feature" else {"level": lvl, "evidence": ev, "matched_via": via}
                for lvl, ev, via in ordered
            ],
            "per_pr": per_pr,
            "verified_prs": sum(1 for p in per_pr.values() if p["dod_verified"]),
        }
    verified_prs = {
        n for row in rows.values() for n, p in row["per_pr"].items() if p["dod_verified"]
    }
    breakdown = {
        "features": rows,
        "verified_features": sum(1 for r in rows.values() if r["dod_verified"]),
        "verified_prs": len(verified_prs),
        "prs_with_block": len(with_block),
        "unknown_prs": unknown_prs,
        "verified_cutoff": iso_jst(as_of),
        "ignored_posts_after_cutoff": after_as_of,
        "ignored_posts_without_timestamp": no_timestamp,
    }
    if fetch_failed:
        return unknown(f"DOD_VERIFIED の確認元を取得できない: {fetch_failed}", partial=breakdown)
    return metric(
        MEASURED,
        value=len(rows),
        numerator=breakdown["verified_features"],
        denominator=len(rows),
        breakdown=breakdown,
        note=(
            "対象日に merge された PR が触れた機能ごとに、宣言（dod_target / dod_claimed）と検証者の DOD_VERIFIED を別に示す。"
            "L5-R は L5 と区別する。DOD_VERIFIED は投稿時刻が verified_cutoff（as_of）以前のものだけ数える"
        ),
        dedup_unit="feature ID / (feature, level, evidence)",
    )


def metric_r2() -> dict[str, Any]:
    return unknown("#1144 の I1〜I5 は機械可読な一覧になっていない（件数は概数の表）。M4 以降で台帳化が必要")


def _first_nonempty_line(body: str) -> str:
    for line in body.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _is_monitor_log(body: str) -> bool:
    """``種別:`` itself is 監視ログ (#1279).

    Only the kind before any parenthesis is read: ``種別: 本番品質監視の異常登録
    （担当契約 #1192、監視ログ #1279）`` is an anomaly that merely links the log.
    """

    match = _Q4_KIND_RE.search(body)
    if match is None:
        return False
    kind = re.split(r"[（(]", match.group(1), maxsplit=1)[0]
    return "監視ログ" in kind


def _proposed_priority(body: str) -> str:
    match = _Q4_PRIORITY_RE.search(body)
    return match.group(1) if match else UNKNOWN


def _fetch_q4_issues(reader: Reader) -> tuple[list[Mapping[str, Any]] | None, str | None]:
    """Search-API issues mentioning NAGI_SCHEDULED; ``(None, reason)`` if incomplete."""

    path = "/search/issues"
    params = {"q": f'repo:{reader.repo} is:issue in:body "{Q4_MARKER_WORKER}"', "sort": "created", "order": "asc"}
    items: dict[int, Mapping[str, Any]] = {}
    total: int | None = None
    for page in range(1, reader.max_pages + 1):
        try:
            payload = reader.get(path, {**params, "per_page": reader.per_page, "page": page})
        except ApiError as exc:
            return None, f"🌊ナギの登録 Issue を検索できない（{exc.status}）"
        chunk = payload.get("items") if isinstance(payload, Mapping) else None
        count = payload.get("total_count") if isinstance(payload, Mapping) else None
        if not isinstance(chunk, list) or not isinstance(count, int) or isinstance(count, bool):
            reader.errors.append({"path": path, "status": "unexpected_shape"})
            return None, "🌊ナギの登録 Issue の検索結果の形が想定と違う"
        if payload.get("incomplete_results") is not False:
            reader.errors.append({"path": path, "status": "incomplete_results"})
            return None, "🌊ナギの登録 Issue の検索結果が不完全（incomplete_results）"
        if total is None:
            total = count
        elif count != total:
            reader.errors.append({"path": path, "status": "total_count_changed"})
            return None, "🌊ナギの登録 Issue の検索中に件数が変わった"
        for item in chunk:
            if isinstance(item, Mapping) and isinstance(item.get("number"), int):
                items[item["number"]] = item
        if len(chunk) < reader.per_page or len(items) >= total:
            break
    else:
        reader.errors.append({"path": path, "status": "pagination_limit"})
        return None, "🌊ナギの登録 Issue の検索がページ上限に達した"
    if total is None or len(items) != total:
        reader.errors.append({"path": path, "status": "pagination_incomplete"})
        return None, f"🌊ナギの登録 Issue の検索のページングが不完全（{len(items)}/{total} 件）"
    return [items[number] for number in sorted(items)], None


def _median_max(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {"median": round(statistics.median(values), 2), "max": max(values)}


def metric_q4(reader: Reader, start: datetime, end: datetime, as_of: datetime) -> dict[str, Any]:
    """Q4 production anomalies from 🌊ナギ's registration Issues (#2009).

    Target: an Issue (not a PR) whose first non-empty body line starts with
    ``From: 🌊ナギ [NAGI_SCHEDULED]``, except the monitoring log (``種別:
    監視ログ``).  Counts are as of ``as_of`` from the Issues' current
    ``created_at`` / ``closed_at``; an Issue closed after ``as_of`` is still
    open at the cutoff.
    """

    issues, reason = _fetch_q4_issues(reader)
    if issues is None:
        return unknown(reason or "🌊ナギの登録 Issue を取得できない")
    day_end = min(end, as_of)
    excluded: list[dict[str, Any]] = []
    open_at_cutoff: list[dict[str, Any]] = []
    opened_on_day: list[dict[str, Any]] = []
    closed_on_day: list[dict[str, Any]] = []
    for item in issues:
        if "pull_request" in item:
            continue
        body = str(item.get("body") or "")
        if not _first_nonempty_line(body).startswith(Q4_MARKER):
            continue
        created = parse_ts(item.get("created_at"))
        if created is None or created > as_of:
            continue
        number = item["number"]
        if _is_monitor_log(body):
            excluded.append({"number": number, "reason": "種別: 監視ログ"})
            continue
        closed = parse_ts(item.get("closed_at"))
        priority = _proposed_priority(body)
        if closed is None or closed > as_of:
            open_at_cutoff.append({"number": number, "priority": priority, "open_hours": hours(as_of - created)})
        # The JST day is [start, end); a provisional run stops at as_of.
        if start <= created < end and created <= day_end:
            opened_on_day.append({"number": number, "priority": priority})
        if closed is not None and start <= closed < end and closed <= day_end:
            closed_on_day.append(
                {"number": number, "priority": priority, "hours_to_close": hours(closed - created)}
            )
    priorities: dict[str, int] = {key: 0 for key in Q4_PRIORITIES}
    for entry in open_at_cutoff:
        priorities[entry["priority"]] += 1
    return metric(
        MEASURED,
        value=len(open_at_cutoff),
        open_at_cutoff={"count": len(open_at_cutoff), "issues": open_at_cutoff},
        opened_on_day={"count": len(opened_on_day), "issues": opened_on_day},
        closed_on_day={"count": len(closed_on_day), "issues": closed_on_day},
        open_hours=_median_max([e["open_hours"] for e in open_at_cutoff]),
        proposed_priority_open=priorities,
        recurrence=UNKNOWN,
        excluded=excluded,
        note=(
            "value は as_of 時点で未解消の🌊ナギ登録の異常の件数。優先度は🌊ナギの「優先度の提案:」の値で、"
            "確定した重大度ではない（読めないものは UNKNOWN）。再発は機械可読な印がないので UNKNOWN。"
            "件数の増加だけを品質悪化としない"
        ),
        dedup_unit="Issue 番号",
    )


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------


def build_report(
    reader: Reader,
    day: date,
    *,
    now: datetime,
    status: str = "provisional",
    queue_issue: int = DEFAULT_QUEUE_ISSUE,
    workers: Iterable[str] | None = None,
    index_authors: Iterable[str] | None = None,
) -> dict[str, Any]:
    start, end = day_window(day)
    index_authors = [a for a in (index_authors or ()) if a]
    filtered_errors: list[dict[str, Any]] = []
    as_of = min(now.astimezone(timezone.utc), end)
    cohort_start, cohort_end = start - Q1_WINDOW, end - Q1_WINDOW
    metrics: dict[str, Any] = {}
    try:
        prs = fetch_merged_prs(reader, cohort_start)
    except ApiError as exc:
        prs = None
        reason = f"merge 済み PR 一覧を取得できない（{exc.status}）"
        for key in ("V1", "Q1", "Q2", "Q3", "F1", "R1"):
            metrics[key] = unknown(reason)
    if prs is not None:
        day_prs = [pr for pr in prs if start <= pr.merged_at < min(end, as_of + timedelta(microseconds=1))]
        metrics["V1"] = metric_v1(day_prs)
        metrics["Q1"] = metric_q1(prs, cohort_start, cohort_end, as_of)
        metrics["Q2"] = metric_q2(reader, day_prs)
        metrics["Q3"] = metric_q3(reader, day_prs)
        metrics["F1"] = metric_f1(reader, day_prs)
        metrics["R1"] = metric_r1(reader, day_prs, as_of)
    metrics["F2"] = metric_f2(
        reader,
        queue_issue,
        start,
        as_of,
        workers=workers,
        index_authors=index_authors,
        extra_errors=filtered_errors,
    )
    metrics["R2"] = metric_r2()
    metrics["Q4"] = metric_q4(reader, start, end, as_of)

    if prs is None:
        coverage = "unknown"
    elif reader.errors or as_of < end:
        coverage = "partial"
    else:
        coverage = "complete"
    notes = []
    if as_of < end:
        notes.append(f"対象日が終わる前に集計（{iso_jst(as_of)} まで）")
    if reader.errors:
        notes.append(f"取得失敗 {len(reader.errors)} 件")
    if not index_authors:
        notes.append(f"#{queue_issue} index の投稿者未検証（--index-authors 未指定）")
    # Author-filtered index posts are reported in ``errors`` but are not fetch
    # failures, so they do not lower ``coverage``.
    order = ("R1", "R2", "Q1", "Q2", "Q3", "Q4", "F1", "F2", "V1")
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "date": day.isoformat(),
        "window": {"start": iso_jst(start), "end": iso_jst(end)},
        "status": status,
        "generated_at": iso_jst(now),
        "sources": [
            {
                "id": "github_api",
                "repo": reader.repo,
                "as_of": iso_jst(as_of),
                "coverage": coverage,
                "note": "; ".join(notes) or "GET のみ",
                "errors": reader.errors + filtered_errors,
            }
        ],
        "metrics": {key: metrics[key] for key in order},
    }


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="dev_metrics_v1 (layers 2-5) from the GitHub API, read-only")
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="JST date YYYY-MM-DD")
    parser.add_argument("--output", help="write JSON here instead of stdout")
    parser.add_argument("--status", choices=("provisional", "final"), default="provisional")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--queue-issue", type=int, default=DEFAULT_QUEUE_ISSUE)
    parser.add_argument(
        "--workers",
        type=_csv,
        default=None,
        help="F2: comma-separated workers summed into value (default: workers with any now/next/reserve item in the window)",
    )
    parser.add_argument(
        "--index-authors",
        type=_csv,
        default=None,
        help="F2: comma-separated user.login allowed to publish the index (default: all, poster unverified)",
    )
    parser.add_argument("--now", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _csv(value: str) -> list[str]:
    return list(dict.fromkeys(part.strip() for part in value.split(",") if part.strip()))


def main(argv: list[str] | None = None, transport: Transport | None = None) -> int:
    args = _parse_args(argv)
    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        print("--now must be an ISO 8601 timestamp with timezone", file=sys.stderr)
        return 2
    if transport is None:
        transport = UrllibTransport(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    report = build_report(
        Reader(transport, args.repo),
        args.date,
        now=now,
        status=args.status,
        queue_issue=args.queue_issue,
        workers=args.workers,
        index_authors=args.index_authors,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
