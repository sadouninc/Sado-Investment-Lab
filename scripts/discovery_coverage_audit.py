"""#1844 (#1247 D8): research coverage of the discovery registry, on one denominator.

Counts, per security in ``data/research/discovery-registry.json``, which research
information has reached the pre-purchase risk check (the security risk index
built by ``scripts/risk_check/build_security_risk_index.py``). It is a measuring
tool for the 12/30 shortfall list and the 1/8 re-measurement, so both use the
same procedure and the same denominator.

* Denominator: the unique ``code`` of registry rows that the index itself would
  load (same exclusion rule as the index; excluded rows are counted, not hidden).
* A registry code that is not in the index's ``securities`` stays as a row whose
  items are ``null`` with reason ``not_in_index``. It is never filled with 0.
* Each summary item is a numerator over a denominator. No combined score.
* Same input -> same output (no generation time, deterministic order).

#1950 (#1247 D7 / D8) adds, without changing any earlier item: the ``indirect``
and ``research_feed`` counts, ``routes_empty`` (none of the three routes),
and per source ``security_confirmed`` (#1636) copied only where the index has
the key, so that the 12/31 hand count can be re-measured by this tool.

#1954 (#1247 D8) adds, without changing any earlier item: per security every
``origin_ref`` of its usable registry rows (``origin_refs``), the Issue numbers
read from them (``origin_issues``, ``origin_unparsed``), and the securities
with ``routes_empty`` grouped by those Issues (``routes_empty_by_origin``), so
that the 1/8 re-measurement can be assigned per origin. Only the number in the
URL is read; the Issue itself is not fetched.

#1956 (#1247 D8) adds, without changing any earlier item: per security the
number of its index hypotheses that satisfy each of the six items (statement,
leading indicators, must happen, invalidation, sources, observations) and all
six on one hypothesis (``hypothesis_items``), and per item the securities with
at least one such hypothesis (``hyp_*`` summary items), so that the 12/31 hand
count of the index hypotheses can be re-measured by this tool on 1/8.

#1958 (#1247 D8) adds, without changing any earlier item: the securities with
no hypothesis (read, 0) and material on at least one route
(``routes_empty is False``), grouped by the set of routes that carry it
(``materials_without_hypothesis``), and the number that cannot be decided
(``materials_without_hypothesis_unknown``). It is a list of candidates for the
check of the existing material, not a judgement of the material or of a
hypothesis.

#1960 (#1247 D8) adds, without changing any earlier item or the denominator:
the securities of the index whose ``research_scope.discovery_status`` is
``NOT_LISTED`` (in the pre-purchase risk check, not in the discovery registry),
grouped by the same sets of routes as #1958 (``index_not_in_registry``), the
number of index securities whose status cannot be read
(``index_not_in_registry_unknown``), and the codes where the index and the
registry read here disagree (``index_registry_mismatch``). It is a list of
candidates for registration, not a judgement of the security or of a reason to
register it; nothing is added to the registry or the denominator.

#1965 (#1247 D8) adds, only when ``--origin-codes`` is given and without
changing any earlier item or the denominator: the codes of a given list of
discovery origins (``discovery_origin_codes_v1``) that are in neither the
registry (any row of the file read, excluded rows included) nor the index's
``securities`` (``origin_not_in_registry_or_index``). The list is made by a
person; this tool does not extract codes from comments. Without the argument
the output is byte-identical to main ``26e4128``. It is a list of candidates for
registration, not a judgement of the security or of a reason to register it.

Read only, no network. Not an investment judgement or a trading recommendation.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.risk_check.build_security_risk_index import (  # noqa: E402
    DISCOVERY_EMITTED_KEYS,
    DISCOVERY_REGISTRY_PATH,
    _parse_day,
    _validate_discovery,
)

SCHEMA = "discovery-coverage-audit-v1"
NOT_IN_INDEX = "not_in_index"
EVIDENCE_UNKNOWN = "hypothesis_evidence_unknown"
HYPOTHESES_SOURCE_UNKNOWN = "hypotheses_source_unknown"
REGISTRY_SCHEMA = "discovery-registry-v1"
FEED_OK = "OK"
# #1950: the earnings-schedule source of the index (``EVENT_PREFIX`` + "earnings").
EARNINGS_CHANGE_SOURCE = "earnings_change"
EARNINGS_SCHEDULE_SOURCE = "events:earnings"
CONFIRMED_PREFIX = "security_confirmed:"
# #1954: an Issue of this repository; ``#issuecomment-…`` and other fragments are ignored.
# A ref to another repository or not to an Issue is "unparsed", never guessed.
ORIGIN_ISSUE_RE = re.compile(
    r"^https?://github\.com/sadouninc/sado-investment-lab/issues/([1-9][0-9]*)(?:[/?#].*)?$", re.IGNORECASE)

# Per-security fields that are counts or states read from the index.
INDEX_FIELDS = (
    "hypotheses", "hypotheses_with_observations", "evidence_states", "direct",
    "direct_fresh", "latest_direct_date", "upcoming", "relations_status",
)

# #1950: per-security fields added after #1844. Kept apart so that the earlier
# ``unknown`` list of a ``not_in_index`` row stays exactly as it was.
ROUTE_FIELDS = ("indirect", "research_feed", "routes_empty", "security_confirmed")

# Summary items, in display order: (key, label).
SUMMARY_ITEMS = (
    ("hypotheses", "仮説あり"),
    ("observations", "観測登録あり"),
    ("direct", "直接材料あり"),
    ("direct_fresh", "鮮度内の直接材料あり"),
    ("upcoming", "予定あり"),
    ("relations", "関係あり（CURATED）"),
    ("hypotheses_and_direct_fresh", "仮説あり かつ 鮮度内の直接材料あり"),
    ("any_route", "3経路（直接・間接・研究速報）のどれかあり"),
    ("earnings_change_and_schedule_confirmed", "業績変更 と 決算予定 の両方で銘柄の確認済み"),
)
# ``security_confirmed:<source>`` items follow, one per source that carries the key.

NOTES = (
    "研究記述の6項目充足（従来 20/45）は、index の仮説の6項目（本スクリプトの「仮説の…あり」）とは別の指標で、本スクリプトでは未計測。",
    "購入前リスクチェックに届いた情報の有無であり、投資判断・売買推奨ではない。",
    "項目が無いこと、情報源が STALE / MISSING であることは「リスクなし」を意味しない。",
    "項目ごとの分子/分母だけを出し、合算スコアは作らない。",
    "発掘元ごとの件数は、複数の発掘元を持つ銘柄を各発掘元に1回ずつ数えるため、合計が銘柄数を超えうる。",
)

# #1954: per-security keys appended after every earlier key (also on not_in_index rows).
ORIGIN_FIELDS = ("origin_refs", "origin_issues", "origin_unparsed")

# #1956: the six items of an index hypothesis, in display order: (key, summary label).
# ``observations`` needs a readable ledger (``evidence`` is a dict); otherwise unknown.
HYPOTHESIS_ITEMS = (
    ("statement", "仮説の文あり"),
    ("leading_indicators", "仮説の先行指標あり"),
    ("must_happen", "仮説の成立条件あり"),
    ("invalidation_conditions", "仮説の反証条件あり"),
    ("source_refs", "仮説の出典あり"),
    ("observations", "仮説の観測実績あり"),
)
ALL_SIX = ("all_six", "仮説の6項目すべてあり（1件の仮説で）")
HYP_PREFIX = "hyp_"


# ---------------------------------------------------------------- registry

def _emitted_row(raw: dict[str, Any]) -> dict[str, Any]:
    """The row the index itself would write for a valid registry row (#1846).

    Built as the index's loader builds it: only ``DISCOVERY_EMITTED_KEYS``,
    ``name`` / ``origin_url`` stripped, an empty note as ``None``. A key the
    index does not emit (``discovered_by``) is therefore not checked here.
    """
    row = {out: raw.get(key) for key, out in DISCOVERY_EMITTED_KEYS.items()}
    for key in ("name", "origin_url"):
        row[key] = row[key].strip()
    note = row["note"].strip() if isinstance(row["note"], str) else ""
    row["note"] = note or None
    return row


def load_registry(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Registry rows usable as the denominator, per code, and the exclusion counts.

    The exclusion rule is the index's own (``_validate_discovery``), so the
    denominator is exactly the set of registry codes the index loads.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    # Same format check as the index's loader: a different format is not a
    # denominator at all (the index would show the registry as UNKNOWN).
    if not isinstance(data, dict) or data.get("schema") != REGISTRY_SCHEMA \
            or data.get("schema_version") != 1 or isinstance(data.get("schema_version"), bool) \
            or not isinstance(data.get("discoveries"), list):
        raise ValueError("発掘台帳の形式が契約と違う（schema / schema_version / discoveries）")
    rows = data["discoveries"]
    excluded: dict[str, int] = {"missing_origin_ref": 0, "invalid": 0}
    by_code: dict[str, list[dict[str, Any]]] = {}
    for raw in rows:
        reason = _validate_discovery(raw)
        if not reason:
            try:  # the index also drops a row whose emitted keys it cannot write as UTF-8
                json.dumps(_emitted_row(raw), ensure_ascii=False).encode("utf-8")
            except UnicodeEncodeError:
                reason = "invalid"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        by_code.setdefault(raw["code"], []).append(raw)
    chosen: dict[str, dict[str, Any]] = {}
    for code, items in by_code.items():
        # Newest discovery decides name / research_state; same day -> stable order.
        items = sorted(items, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))
        items.sort(key=lambda row: row["discovered_at"], reverse=True)
        chosen[code] = {"rows": len(items), **items[0]}
        # #1954: every usable row's origin_ref, deduplicated, in a fixed order.
        chosen[code]["origin_refs"] = sorted({row["origin_ref"].strip() for row in items})
    meta = {
        "rows": len(rows),
        "usable_rows": sum(len(items) for items in by_code.values()),
        "excluded": dict(sorted(excluded.items())),
        "unique_codes": len(chosen),
    }
    return chosen, meta


# ---------------------------------------------------------------- per security

def origin_issue(ref: str) -> int | None:
    """The Issue number of an origin_ref of this repository, else ``None`` (#1954)."""
    match = ORIGIN_ISSUE_RE.match(ref.strip()) if isinstance(ref, str) else None
    return int(match.group(1)) if match else None


def _origin_fields(reg: dict[str, Any]) -> dict[str, Any]:
    refs = list(reg.get("origin_refs") or [])
    numbers = [origin_issue(ref) for ref in refs]
    return {
        "origin_refs": refs,
        "origin_issues": sorted({n for n in numbers if n is not None}),
        "origin_unparsed": sum(1 for n in numbers if n is None),
    }


def _null_row(code: str, reg: dict[str, Any], reason: str) -> dict[str, Any]:
    row: dict[str, Any] = {
        "code": code,
        "name": reg["name"].strip(),
        "research_state": reg["research_state"],
    }
    row.update({key: None for key in INDEX_FIELDS})
    row.update({key: None for key in ROUTE_FIELDS})
    row["missing"] = None
    row["unknown"] = sorted(INDEX_FIELDS)
    row["reason"] = reason
    row.update(_origin_fields(reg))
    row["hypothesis_items"] = None
    return row


def _hypothesis_has(hyp: dict[str, Any], key: str) -> bool | None:
    """#1956: whether one index hypothesis satisfies one item; ``None`` = unknown."""
    if key == "statement":
        value = hyp.get("statement")
        return isinstance(value, str) and bool(value.strip())
    if key == "observations":
        evidence = hyp.get("evidence")
        if not isinstance(evidence, dict):
            return None
        observations = evidence.get("observations")
        return isinstance(observations, list) and bool(observations)
    value = hyp.get(key)
    return isinstance(value, list) and bool(value)


def hypothesis_items(hypotheses: list[Any] | None) -> dict[str, int | None] | None:
    """#1956: per item, the number of hypotheses that satisfy it, and all six on one.

    ``None`` for the whole dict when the hypotheses could not be read; ``None``
    for ``observations`` and ``all_six`` when any hypothesis's ledger could not
    be read (the other five are still counted). Never 0 for "could not read".
    """
    if hypotheses is None:
        return None
    hyps = [hyp if isinstance(hyp, dict) else {} for hyp in hypotheses]
    checks = [{key: _hypothesis_has(hyp, key) for key, _ in HYPOTHESIS_ITEMS} for hyp in hyps]
    out: dict[str, int | None] = {}
    for key, _ in HYPOTHESIS_ITEMS:
        values = [check[key] for check in checks]
        out[key] = None if None in values else sum(1 for value in values if value)
    out["all_six"] = None if out["observations"] is None else sum(
        1 for check in checks if all(check.values()))
    return out


def security_row(
    code: str, reg: dict[str, Any], sec: dict[str, Any] | None, hypotheses_known: bool = True,
    feed_known: bool = False,
) -> dict[str, Any]:
    if sec is None:
        return _null_row(code, reg, NOT_IN_INDEX)
    hypotheses = sec.get("hypotheses") or []
    direct = sec.get("direct") or []
    upcoming = sec.get("upcoming") or []
    unknown: list[str] = []
    reasons: list[str] = []

    evidences = [hyp.get("evidence") for hyp in hypotheses]
    n_hypotheses: int | None = len(hypotheses)
    if not hypotheses_known:
        # The index could not read the hypotheses at all and left every list
        # empty: that is "unknown", never "no hypothesis".
        n_hypotheses = None
        with_obs = None
        states = None
        unknown += ["evidence_states", "hypotheses", "hypotheses_with_observations"]
        reasons.append(HYPOTHESES_SOURCE_UNKNOWN)
    elif any(not isinstance(ev, dict) for ev in evidences):
        # The ledger could not be read for at least one hypothesis: never 0.
        with_obs: int | None = None
        states: list[Any] | None = None
        unknown += ["evidence_states", "hypotheses_with_observations"]
        reasons.append(EVIDENCE_UNKNOWN)
    else:
        with_obs = sum(1 for ev in evidences if ev.get("observations"))
        states = [ev.get("evidence_state") for ev in evidences]

    days = [day for day in (_parse_day(item.get("occurred_at")) for item in direct) if day]
    relations = ((sec.get("research_scope") or {}).get("relations") or {}).get("status") or "UNKNOWN"
    if relations == "UNKNOWN":
        unknown.append("relations_status")

    row: dict[str, Any] = {
        "code": code,
        "name": reg["name"].strip(),
        "research_state": reg["research_state"],
        "hypotheses": n_hypotheses,
        "hypotheses_with_observations": with_obs,
        "evidence_states": states,
        "direct": len(direct),
        "direct_fresh": sum(1 for item in direct if item.get("freshness") == "FRESH"),
        "latest_direct_date": max(days).isoformat() if days else None,
        "upcoming": len(upcoming),
        "relations_status": relations,
    }
    missing: list[str] = []
    if n_hypotheses == 0:
        missing.append("hypotheses")
    elif with_obs == 0:
        # Observations can only exist on a hypothesis; without one, "hypotheses" says it.
        missing.append("observations")
    if not row["direct"]:
        missing.append("direct")
    if not row["direct_fresh"]:
        missing.append("direct_fresh")
    if not row["upcoming"]:
        missing.append("upcoming")
    if relations == "NOT_CURATED":
        missing.append("relations")
    # #1950: the three routes. ``research_feed`` is null unless the index read the
    # read model (never "0 flashes" for "could not read"); then routes_empty is null too.
    row["indirect"] = len(sec.get("indirect") or [])
    feed = sec.get("research_feed")
    if feed_known and isinstance(feed, list):
        row["research_feed"] = len(feed)
        row["routes_empty"] = not (row["direct"] or row["indirect"] or row["research_feed"])
    else:
        row["research_feed"] = None
        row["routes_empty"] = None
        unknown.append("research_feed")
    # #1636: only the sources that state it; no key = unknown, never false.
    coverage = sec.get("coverage") if isinstance(sec.get("coverage"), dict) else {}
    row["security_confirmed"] = {
        key: value["security_confirmed"]
        for key, value in sorted(coverage.items())
        if isinstance(value, dict) and isinstance(value.get("security_confirmed"), bool)
    }
    row["missing"] = missing
    row["unknown"] = sorted(unknown)
    row["reason"] = ",".join(reasons) or None
    row.update(_origin_fields(reg))
    row["hypothesis_items"] = hypothesis_items(hypotheses if hypotheses_known else None)
    return row


# ---------------------------------------------------------------- summary

def _ratio(numerator: int, denominator: int, unknown: int, **extra: Any) -> dict[str, Any]:
    return {"numerator": numerator, "denominator": denominator, "unknown": unknown, **extra}


def summarize(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Numerator / denominator per item. Rows whose value is unknown are counted
    in ``unknown`` and left out of the numerator; the denominator stays the
    whole registry, so an unknown is never read as "has" or as "has not"."""
    total = len(rows)

    def count(pred, known) -> tuple[int, int]:
        hit = unknown = 0
        for row in rows:
            if not known(row):
                unknown += 1
            elif pred(row):
                hit += 1
        return hit, unknown

    in_index = lambda row: row["reason"] != NOT_IN_INDEX  # noqa: E731
    obs_known = lambda row: in_index(row) and row["hypotheses_with_observations"] is not None  # noqa: E731
    rel_known = lambda row: in_index(row) and row["relations_status"] != "UNKNOWN"  # noqa: E731

    hyp_known = lambda row: in_index(row) and row["hypotheses"] is not None  # noqa: E731

    out: dict[str, dict[str, Any]] = {}
    hit, unk = count(lambda r: r["hypotheses"] > 0, hyp_known)
    out["hypotheses"] = _ratio(hit, total, unk)
    with_hyp = sum(1 for row in rows if hyp_known(row) and row["hypotheses"] > 0)
    hit, unk = count(lambda r: r["hypotheses_with_observations"] > 0, obs_known)
    out["observations"] = _ratio(hit, total, unk, denominator_with_hypotheses=with_hyp)
    hit, unk = count(lambda r: r["direct"] > 0, in_index)
    out["direct"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["direct_fresh"] > 0, in_index)
    out["direct_fresh"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["upcoming"] > 0, in_index)
    out["upcoming"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["relations_status"] == "CURATED", rel_known)
    out["relations"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["hypotheses"] > 0 and r["direct_fresh"] > 0, hyp_known)
    out["hypotheses_and_direct_fresh"] = _ratio(hit, total, unk)

    # #1950: unknown when routes_empty is unknown (not in the index, or the read model was not read).
    hit, unk = count(lambda r: r["routes_empty"] is False, lambda r: in_index(r) and r["routes_empty"] is not None)
    out["any_route"] = _ratio(hit, total, unk)
    hit, unk = count(_both_confirmed, lambda r: in_index(r) and _both_confirmed(r) is not None)
    out["earnings_change_and_schedule_confirmed"] = _ratio(hit, total, unk)
    sources = sorted({key for row in rows if in_index(row) for key in row["security_confirmed"]})
    for source in sources:
        hit, unk = count(lambda r: r["security_confirmed"][source] is True,
                         lambda r: in_index(r) and source in r["security_confirmed"])
        out[CONFIRMED_PREFIX + source] = _ratio(hit, total, unk)
    # #1956: securities with at least one hypothesis satisfying the item; a null
    # count (not in the index, hypotheses or ledger unreadable) is unknown.
    for key, _ in (*HYPOTHESIS_ITEMS, ALL_SIX):
        hit, unk = count(lambda r: r["hypothesis_items"][key] > 0,
                         lambda r: r["hypothesis_items"] is not None and r["hypothesis_items"][key] is not None)
        out[HYP_PREFIX + key] = _ratio(hit, total, unk)
    return out


def _both_confirmed(row: dict[str, Any]) -> bool | None:
    """True only when both sources say true; false when either says false; else unknown."""
    values = [(row["security_confirmed"] or {}).get(key)
              for key in (EARNINGS_CHANGE_SOURCE, EARNINGS_SCHEDULE_SOURCE)]
    if False in values:
        return False
    if all(value is True for value in values):
        return True
    return None


def routes_empty_by_origin(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """#1954: securities with ``routes_empty is True`` per origin Issue (string keys, ascending).

    A security with several origins is counted once under each. ``routes_empty``
    null is not counted anywhere and goes to ``routes_empty_unknown``; an empty
    security whose refs gave no Issue number goes to ``routes_empty_origin_unparsed``.
    """
    groups: dict[int, list[str]] = {}
    unparsed: list[str] = []
    for row in rows:
        if row["routes_empty"] is not True:
            continue
        if not row["origin_issues"]:
            unparsed.append(row["code"])
        for number in row["origin_issues"]:
            groups.setdefault(number, []).append(row["code"])
    return {
        "routes_empty_by_origin": {
            str(number): {"count": len(codes), "codes": sorted(codes)} for number, codes in sorted(groups.items())
        },
        "routes_empty_unknown": sum(1 for row in rows if row["routes_empty"] is None),
        "routes_empty_origin_unparsed": {"count": len(unparsed), "codes": sorted(unparsed)},
    }


# #1958: the routes in this order; a set of routes is written "direct+research_feed".
MATERIAL_ROUTES = ("direct", "indirect", "research_feed")


def _in_index(row: dict[str, Any]) -> bool:
    return row["reason"] != NOT_IN_INDEX


def materials_without_hypothesis(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """#1958: securities with ``hypotheses == 0`` and ``routes_empty is False``, per set of routes.

    ``hypotheses`` null (not read) or ``routes_empty`` null (the research feed
    not read) is never taken as 0 / "has material": a security of the index
    that could be a candidate but cannot be decided goes to
    ``materials_without_hypothesis_unknown``. A security not in the index is
    not counted anywhere (its row already says ``not_in_index``).
    """
    groups: dict[str, list[str]] = {}
    securities: list[dict[str, Any]] = []
    unknown = 0
    for row in sorted(rows, key=lambda item: item["code"]):
        if not _in_index(row):
            continue
        hypotheses, empty = row["hypotheses"], row["routes_empty"]
        if hypotheses == 0 and empty is False:
            routes = [key for key in MATERIAL_ROUTES if row[key]]
            groups.setdefault("+".join(routes), []).append(row["code"])
            securities.append({"code": row["code"], "routes": routes})
        elif hypotheses in (0, None) and empty in (False, None):
            # Either side unread: it may or may not be a candidate.
            unknown += 1
    return {
        "materials_without_hypothesis": {
            "count": len(securities),
            "by_routes": {key: {"count": len(codes), "codes": sorted(codes)} for key, codes in sorted(groups.items())},
            "securities": securities,
        },
        "materials_without_hypothesis_unknown": unknown,
    }


# #1960: the statuses of ``research_scope.discovery_status`` that say the registry was read.
LISTED_STATUSES = ("LISTED", "DISCOVERED_ONLY")
NOT_LISTED = "NOT_LISTED"
NO_ROUTE = "none"
NO_ROUTE_UNKNOWN = "unknown"


def _count_or_none(value: Any) -> int | None:
    return len(value) if isinstance(value, list) else None


def _no_route(item: dict[str, Any]) -> str:
    """#1963: ``unknown`` when the direct or indirect route could not be read, else ``none``."""
    return NO_ROUTE_UNKNOWN if item.get("direct_unknown") or item.get("indirect_unknown") else NO_ROUTE


def index_not_in_registry(
    securities: dict[str, Any], registry: dict[str, dict[str, Any]], hypotheses_known: bool, feed_known: bool,
) -> dict[str, Any]:
    """#1960: index securities that the index itself marks ``NOT_LISTED``, per set of routes.

    The routes follow #1958 (direct -> indirect -> research_feed, joined by
    ``+``, only those with at least one item); none of them gives ``none``. When
    the research feed was not read, ``research_feed`` is null, the set is made of
    the routes that were read, and the security carries ``research_feed_unknown``
    (never "0 flashes"). A missing / ``UNKNOWN`` / unexpected status is not a
    target and goes to ``index_not_in_registry_unknown`` (never "not listed").
    #1963: an index ``direct`` / ``indirect`` that is not a list is null and the
    security carries ``direct_unknown`` / ``indirect_unknown`` (the same rule as
    ``research_feed_unknown``); when one of them is null and every route read is
    0, the set is ``unknown`` instead of ``none`` (``none`` is "all read and 0").
    The research feed alone being null keeps the #1960 rule.
    ``index_registry_mismatch`` lists the codes where the index and the registry
    read by this audit disagree, in both directions.
    """
    groups: dict[str, list[str]] = {}
    found: list[dict[str, Any]] = []
    unknown = 0
    mismatch: list[str] = []
    for code in sorted(securities):
        sec = securities[code]
        scope = (sec.get("research_scope") if isinstance(sec, dict) else None) or {}
        discovery = scope.get("discovery_status") if isinstance(scope, dict) else None
        status = discovery.get("status") if isinstance(discovery, dict) else None
        if status == NOT_LISTED:
            if code in registry:
                mismatch.append(code)
        elif status in LISTED_STATUSES:
            if code not in registry:
                mismatch.append(code)
            continue
        else:
            unknown += 1
            continue
        counts = {
            "direct": _count_or_none(sec.get("direct") or []),
            "indirect": _count_or_none(sec.get("indirect") or []),
            "research_feed": _count_or_none(sec.get("research_feed")) if feed_known else None,
        }
        routes = [key for key in MATERIAL_ROUTES if counts[key]]
        relations = scope.get("relations") if isinstance(scope.get("relations"), dict) else {}
        relation_count = relations.get("count")
        item: dict[str, Any] = {
            "code": code,
            "name": sec.get("name").strip() if isinstance(sec.get("name"), str) else None,
            "routes": routes,
            **counts,
            "relations": relation_count if isinstance(relation_count, int) and not isinstance(relation_count, bool)
            else None,
            "hypotheses": _count_or_none(sec.get("hypotheses") or []) if hypotheses_known else None,
        }
        if counts["research_feed"] is None:
            item["research_feed_unknown"] = True
        for key in ("direct", "indirect"):
            if counts[key] is None:
                item[f"{key}_unknown"] = True
        found.append(item)
        groups.setdefault("+".join(routes) or _no_route(item), []).append(code)
    return {
        "index_not_in_registry": {
            "count": len(found),
            "by_routes": {key: {"count": len(codes), "codes": sorted(codes)} for key, codes in sorted(groups.items())},
            "securities": found,
        },
        "index_not_in_registry_unknown": unknown,
        "index_registry_mismatch": sorted(mismatch),
    }


# #1965: the input list of origin codes, given by a person (never extracted here).
ORIGIN_CODES_SCHEMA = "discovery_origin_codes_v1"
ORIGIN_KEY = "origin_not_in_registry_or_index"


class OriginCodesError(ValueError):
    """The origin-codes file cannot be used at all: never read as "0 codes"."""


def _clean_str(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def registry_all_codes(path: Path) -> set[str]:
    """#1965: every ``discoveries[].code`` of the registry file, excluded rows included.

    Only called after ``load_registry`` accepted the file's format.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    return {code for raw in data["discoveries"] if isinstance(raw, dict)
            for code in [_clean_str(raw.get("code"))] if code}


def load_origin_codes(path: Path) -> dict[str, Any]:
    """#1965: the origin-codes file; raises ``OriginCodesError`` when it cannot be used.

    A row is valid when it is an object whose ``code`` and ``origin_ref`` are
    non-empty strings; other rows are only counted in ``invalid_rows``. Every
    ``origin_ref`` of a code is kept in the input order (duplicates included).
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OriginCodesError(f"発掘元の銘柄コードの一覧を読めない: {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != ORIGIN_CODES_SCHEMA or not isinstance(data.get("codes"), list):
        raise OriginCodesError(f"発掘元の銘柄コードの一覧の形式が契約と違う（schema={ORIGIN_CODES_SCHEMA} / codes）: {path}")
    refs: dict[str, list[str]] = {}
    invalid = 0
    for row in data["codes"]:
        code = _clean_str(row.get("code")) if isinstance(row, dict) else None
        ref = _clean_str(row.get("origin_ref")) if isinstance(row, dict) else None
        if not code or not ref:
            invalid += 1
            continue
        refs.setdefault(code, []).append(ref)
    note = data.get("note")
    return {"note": note if isinstance(note, str) else None, "refs": refs, "invalid_rows": invalid}


def origin_not_in_registry_or_index(
    origin: dict[str, Any], registry_codes: set[str], index_codes: set[str],
) -> dict[str, Any]:
    """#1965: input codes in neither the registry nor the index, with the split of the rest."""
    refs = origin["refs"]
    in_registry = [code for code in refs if code in registry_codes]
    index_only = [code for code in refs if code not in registry_codes and code in index_codes]
    outside = sorted(code for code in refs if code not in registry_codes and code not in index_codes)
    return {
        "input_note": origin["note"],
        "input_codes": len(refs),
        "input_in_registry": len(in_registry),
        "input_index_only": len(index_only),
        "invalid_rows": origin["invalid_rows"],
        "count": len(outside),
        "codes": outside,
        "securities": [
            {"code": code, "origin_refs": list(refs[code]), "in_registry": False, "in_index": False}
            for code in outside
        ],
    }


def build_audit(index: dict[str, Any], registry: dict[str, dict[str, Any]], registry_meta: dict[str, Any]) -> dict[str, Any]:
    securities = index.get("securities") if isinstance(index.get("securities"), dict) else {}
    hypotheses_status = (index.get("hypotheses_source") or {}).get("status")
    feed_source = index.get("research_feed_source") if isinstance(index.get("research_feed_source"), dict) else {}
    feed_status = feed_source.get("status")
    rows = [
        security_row(code, registry[code], securities.get(code), hypotheses_status == "OK", feed_status == FEED_OK)
        for code in sorted(registry)
    ]
    index_registry = index.get("discovery_registry") if isinstance(index.get("discovery_registry"), dict) else {}
    coverage = index.get("source_coverage") if isinstance(index.get("source_coverage"), dict) else {}
    return {
        "schema": SCHEMA,
        "as_of": index.get("as_of"),
        "notes": list(NOTES),
        "denominator": {
            "registry_rows": registry_meta["rows"],
            "usable_rows": registry_meta["usable_rows"],
            "excluded_rows": registry_meta["excluded"],
            "unique_codes": registry_meta["unique_codes"],
            "not_in_index": sum(1 for row in rows if row["reason"] == NOT_IN_INDEX),
        },
        "source_coverage": {
            key: {"status": value.get("status"), "last_updated": value.get("last_updated")}
            for key, value in sorted(coverage.items()) if isinstance(value, dict)
        },
        "hypotheses_source": {"status": hypotheses_status},
        "research_feed_source": {"status": feed_status},
        # The index's own reading of the registry, to check the denominator matches.
        "index_discovery_registry": {
            "status": index_registry.get("status"),
            "loaded": index_registry.get("loaded"),
            "excluded": index_registry.get("excluded"),
        },
        "summary": summarize(rows),
        "securities": rows,
        **routes_empty_by_origin(rows),
        **materials_without_hypothesis(rows),
        **index_not_in_registry(securities, registry, hypotheses_status == "OK", feed_status == FEED_OK),
    }


# ---------------------------------------------------------------- markdown

def _cell(value: Any) -> str:
    if value is None:
        return "UNKNOWN"
    if isinstance(value, list):
        return "、".join(str(v) for v in value) or "—"
    return str(value).replace("|", "\\|")


def _label(key: str) -> str:
    if key.startswith(CONFIRMED_PREFIX):
        return f"銘柄の確認済み（{key[len(CONFIRMED_PREFIX):]}）"
    if key.startswith(HYP_PREFIX):
        return dict((*HYPOTHESIS_ITEMS, ALL_SIX))[key[len(HYP_PREFIX):]]
    return dict(SUMMARY_ITEMS)[key]


def _confirmed_cell(value: dict[str, bool] | None) -> str:
    if value is None:
        return "UNKNOWN"
    if not value:
        return "不明（キーなし）"
    return "、".join(f"{key}={'済' if ok else '未'}" for key, ok in value.items())


def _origin_section(audit: dict[str, Any]) -> list[str]:
    """#1954: the table of empty securities per origin Issue, before the per-security table."""
    lines = [
        "",
        "### 3経路とも空の銘柄（発掘元ごと）",
        "",
        "| 発掘元 Issue | 件数 | code |",
        "|---|---|---|",
    ]
    by_origin = audit["routes_empty_by_origin"]
    for number, item in by_origin.items():
        lines.append(f"| #{number} | {item['count']} | {_cell(item['codes'])} |")
    if not by_origin:
        lines.append("| — | 0 | — |")
    unparsed = audit["routes_empty_origin_unparsed"]
    lines += [
        "",
        (f"3経路とも空かどうか UNKNOWN の銘柄: {audit['routes_empty_unknown']}（上の表には数えない）。"
         f"発掘元の Issue 番号を読み取れない空の銘柄: {unparsed['count']}（{_cell(unparsed['codes'])}）"),
    ]
    return lines


def _materials_section(audit: dict[str, Any]) -> list[str]:
    """#1958: securities with material but no hypothesis, per set of routes."""
    found = audit["materials_without_hypothesis"]
    lines = ["", "### 材料はあるが仮説のない銘柄（経路別）", ""]
    if found["count"]:
        lines += ["| 経路の組 | 銘柄数 | code |", "|---|---|---|"]
        for key, item in found["by_routes"].items():
            lines.append(f"| {key} | {item['count']} | {_cell(item['codes'])} |")
    else:
        lines.append("なし")
    lines += [
        "",
        (f"仮説・研究速報のどちらかを読めず、材料はあるが仮説がないか決められない銘柄: "
         f"{audit['materials_without_hypothesis_unknown']}（上の表には数えない。照合の候補で、材料の質は判定しない）"),
    ]
    return lines


def _index_only_section(audit: dict[str, Any]) -> list[str]:
    """#1960: index securities not in the discovery registry, after the #1958 section."""
    found = audit["index_not_in_registry"]
    lines = ["", "### 索引にあるが発掘台帳にない銘柄", ""]
    if found["count"]:
        lines += ["| code | 名前 | 経路の組 | 関係 | 仮説 |", "|---|---|---|---|---|"]
        for item in found["securities"]:
            routes = "+".join(item["routes"]) or _no_route(item)
            if item.get("direct_unknown"):
                routes += "（直接 UNKNOWN）"
            if item.get("indirect_unknown"):
                routes += "（間接 UNKNOWN）"
            if item.get("research_feed_unknown"):
                routes += "（研究速報 UNKNOWN）"
            lines.append(f"| {item['code']} | {_cell(item['name'])} | {routes} | {_cell(item['relations'])} "
                         f"| {_cell(item['hypotheses'])} |")
    else:
        lines.append("なし")
    lines += [
        "",
        (f"発掘台帳に載っているか索引が決められない銘柄: {audit['index_not_in_registry_unknown']}（上の表には数えない）。"
         f"索引と発掘台帳の食い違い: {len(audit['index_registry_mismatch'])}（{_cell(audit['index_registry_mismatch'])}）。"
         "登録の候補で、銘柄の良し悪しや登録の要否は判定しない"),
    ]
    return lines


def _origin_outside_section(audit: dict[str, Any]) -> list[str]:
    """#1965: origin codes in neither the registry nor the index, after the #1960 section."""
    found = audit[ORIGIN_KEY]
    lines = ["", "### 発掘元にあるが台帳にも索引にもない銘柄", ""]
    if found["count"]:
        lines += ["| code | 発掘元の数 | 発掘元 |", "|---|---|---|"]
        for item in found["securities"]:
            lines.append(f"| {item['code']} | {len(item['origin_refs'])} | {_cell(item['origin_refs'])} |")
    else:
        lines.append("なし")
    lines += [
        "",
        (f"入力の銘柄コード: {found['input_codes']}（台帳にある {found['input_in_registry']}、"
         f"索引だけにある {found['input_index_only']}、どちらにもない {found['count']}）。"
         f"形式に合わず数えなかった行: {found['invalid_rows']}。"
         "入力は人が用意した一覧で全発掘数ではない。登録の候補で、銘柄の良し悪しや登録の要否は判定しない"),
    ]
    return lines


def render_markdown(audit: dict[str, Any]) -> str:
    den = audit["denominator"]
    lines = [
        f"## 発掘台帳の研究情報の到達（as_of {audit['as_of']}）",
        "",
        *[f"- {note}" for note in audit["notes"]],
        "",
        f"分母: 発掘台帳 {den['registry_rows']} 行のうち、索引と同じ条件で読める {den['usable_rows']} 行の一意な銘柄 "
        f"**{den['unique_codes']}**（除外 {json.dumps(den['excluded_rows'], ensure_ascii=False)}、索引に無い銘柄 {den['not_in_index']}）",
        "",
        f"索引側の発掘台帳の読み込み: 状態 {_cell(audit['index_discovery_registry']['status'])}、"
        f"読めた行 {_cell(audit['index_discovery_registry']['loaded'])}、"
        f"除外 {json.dumps(audit['index_discovery_registry']['excluded'], ensure_ascii=False, sort_keys=True)}",
        "",
        "| 項目 | 分子/分母 | UNKNOWN |",
        "|---|---|---|",
    ]
    for key, item in audit["summary"].items():
        ratio = f"{item['numerator']}/{item['denominator']}"
        if "denominator_with_hypotheses" in item:
            ratio += f"（仮説ありの銘柄では {item['numerator']}/{item['denominator_with_hypotheses']}）"
        lines.append(f"| {_label(key)} | {ratio} | {item['unknown']} |")
    lines += ["", "情報源の状態（索引の source_coverage）:", "", "| 情報源 | 状態 | 最終更新 |", "|---|---|---|"]
    for key, value in audit["source_coverage"].items():
        lines.append(f"| {key} | {_cell(value['status'])} | {_cell(value['last_updated'])} |")
    lines.append(f"| hypotheses（仮説の台帳） | {_cell(audit['hypotheses_source']['status'])} | — |")
    lines.append(f"| research_feed（研究速報の read model） | {_cell(audit['research_feed_source']['status'])} | — |")

    lines += _origin_section(audit)
    lines += _materials_section(audit)
    lines += _index_only_section(audit)
    if ORIGIN_KEY in audit:
        lines += _origin_outside_section(audit)
    rows = sorted(
        audit["securities"],
        key=lambda row: (row["missing"] is not None, -len(row["missing"] or []), row["code"]),
    )
    lines += [
        "",
        "### 銘柄ごと（不足の多い順。UNKNOWN の銘柄が先頭）",
        "",
        "| code | 銘柄 | 研究状態 | 仮説 | 観測のある仮説 | 直接 | 鮮度内 | 最新の直接 | 予定 | 関係 "
        "| 間接 | 研究速報 | 3経路とも空 | 銘柄の確認済み | 不足 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        missing = _cell(row["missing"]) if row["missing"] is not None else f"UNKNOWN（{row['reason']}）"
        if row["missing"] is not None and row["unknown"]:
            missing += f"（UNKNOWN: {_cell(row['unknown'])}）"
        lines.append(
            "| " + " | ".join([
                row["code"], _cell(row["name"]), _cell(row["research_state"]), _cell(row["hypotheses"]),
                _cell(row["hypotheses_with_observations"]), _cell(row["direct"]), _cell(row["direct_fresh"]),
                "UNKNOWN" if row["reason"] == NOT_IN_INDEX else (row["latest_direct_date"] or "—"),
                _cell(row["upcoming"]), _cell(row["relations_status"]),
                _cell(row["indirect"]), _cell(row["research_feed"]),
                _cell({True: "空", False: "あり"}.get(row["routes_empty"])),
                _confirmed_cell(row["security_confirmed"]), missing,
            ]) + " |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#1844 discovery registry research coverage (read only)")
    parser.add_argument("--index", type=Path, required=True, help="security risk index JSON")
    parser.add_argument("--registry", type=Path, default=Path(DISCOVERY_REGISTRY_PATH))
    parser.add_argument("--output", type=Path, help="JSON output path")
    parser.add_argument("--markdown", type=Path, help="Markdown output path")
    parser.add_argument("--origin-codes", type=Path,
                        help=f"#1965: {ORIGIN_CODES_SCHEMA} JSON of discovery-origin codes (made by a person)")
    args = parser.parse_args(argv)
    index = json.loads(args.index.read_text(encoding="utf-8"))
    registry, meta = load_registry(args.registry)
    origin = None
    if args.origin_codes is not None:
        try:
            origin = load_origin_codes(args.origin_codes)
        except OriginCodesError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 2
    audit = build_audit(index, registry, meta)
    if origin is not None:
        securities = index.get("securities") if isinstance(index.get("securities"), dict) else {}
        audit[ORIGIN_KEY] = origin_not_in_registry_or_index(origin, registry_all_codes(args.registry), set(securities))
    text = json.dumps(audit, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(render_markdown(audit), encoding="utf-8")
    if not args.output and not args.markdown:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
