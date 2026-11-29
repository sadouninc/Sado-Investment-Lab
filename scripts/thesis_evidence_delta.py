"""Track whether classified news/evidence supports, challenges or leaves a thesis open (#1048).

担当: ♦️ソラ

Read-only, pure. Input is an existing Evidence Provenance ledger payload
(``scripts.evidence_provenance``: sources, facts, lineage edges) validated by
``ProvenanceLedger.ingest``. Classification is never inferred here: only
lineage edges that a human or the responsible Research already set from a
source/fact to an explicit hypothesis id count:

* ``SUPPORTS``                    -> supporting evidence
* ``CHALLENGES`` / ``INVALIDATES`` -> contradicting evidence (kept apart)
* other relations to the hypothesis (``REFERENCES`` ...) -> referenced, unclassified

For each requested hypothesis id it reports one of:

* ``SUPPORTING_ONLY`` / ``CONTRADICTING_ONLY`` / ``BOTH_PRESENT``
* ``UNDETERMINED`` - no classified evidence (references alone do not count)
* ``CONFLICT``     - the same article is classified both ways
* ``UNKNOWN``      - the ledger payload is invalid (nothing is guessed)

Point in time (``as_of``): a source counts only if it was both published and
observed (``observed_at``) by ``as_of``, and a classification counts only if
its lineage edge was created (``created_at``) by ``as_of``. Both times are the
ledger's recorded evidence; the ledger requires them, so a result is
reproducible for that ledger, but the times themselves are not independently
verified. References (unclassified relations) follow the same exclusions.

An article is ``(publisher, canonical_ref)``: several facts or re-served copies
of one article count once per stance. Only ``CURRENT`` sources count;
superseded/corrected/unavailable sources and sources published after
``as_of`` are listed as excluded. Each evidence item keeps its publisher,
canonical reference and publication time. No article text is read and no
investment decision (thesis verdict, BUY/SELL/HOLD) is produced.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from scripts.evidence_provenance import ProvenanceLedger, ProvenanceValidationError

SCHEMA = "thesis_evidence_delta_v1"
SUPPORTING = {"SUPPORTS"}
CONTRADICTING = {"CHALLENGES", "INVALIDATES"}
STATE_SUPPORTING_ONLY = "SUPPORTING_ONLY"
STATE_CONTRADICTING_ONLY = "CONTRADICTING_ONLY"
STATE_BOTH = "BOTH_PRESENT"
STATE_UNDETERMINED = "UNDETERMINED"
STATE_CONFLICT = "CONFLICT"
STATE_UNKNOWN = "UNKNOWN"
DISCLAIMER = ("Organises evidence already classified by people or Research; it does not judge "
              "whether a thesis is right and is not an investment recommendation.")


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def _unknown(hypothesis_ids: list[str], reason: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "status": "UNKNOWN",
        "reason": reason,
        "hypotheses": [{"hypothesis_id": h, "state": STATE_UNKNOWN, "supporting": [], "contradicting": [],
                        "conflicting_articles": [], "referenced_unclassified": 0} for h in hypothesis_ids],
        "excluded_sources": [],
        "unrequested_targets": [],
        "disclaimer": DISCLAIMER,
        "side_effects": "none (offline; no fetch, text parsing, persistence or recommendation)",
    }


def build_thesis_evidence_delta(ledger: Any, *, hypothesis_ids: Any, as_of: Any = None) -> dict[str, Any]:
    """Deterministic per-hypothesis evidence summary. Raises ValueError only for bad arguments."""
    if (not isinstance(hypothesis_ids, list) or not hypothesis_ids
            or not all(isinstance(h, str) and h.strip() and h == h.strip() for h in hypothesis_ids)
            or len(set(hypothesis_ids)) != len(hypothesis_ids)):
        raise ValueError("hypothesis_ids must be a non-empty list of unique, trimmed, non-empty strings")
    cutoff = None
    if as_of is not None:
        cutoff = _instant(as_of)
        if cutoff is None:
            raise ValueError("as_of must be a timezone-aware ISO-8601 instant")
    wanted = sorted(hypothesis_ids)

    if not isinstance(ledger, dict):
        return _unknown(wanted, "ledger payload is not an object")
    parts = {}
    for key in ("sources", "facts", "edges"):
        value = ledger.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            return _unknown(wanted, f"ledger {key} is not a list of objects")
        parts[key] = value
    registry = ProvenanceLedger()
    try:
        registry.ingest(**parts)
    except (ProvenanceValidationError, TypeError, ValueError, OverflowError) as exc:
        return _unknown(wanted, f"ledger failed provenance validation: {exc}")
    data = registry.to_dict()

    sources = {s["source_id"]: s for s in data["sources"]}
    fact_source = {f["fact_id"]: f["source_id"] for f in data["facts"]}

    excluded: dict[str, str] = {}
    for sid, src in sources.items():
        if src["status"] != "CURRENT":
            excluded[sid] = f"source status {src['status']}"
        elif cutoff is not None:
            published, observed = _instant(src["published_at"]), _instant(src["observed_at"])
            if published is None or observed is None:  # ledger canonicalises these; never compare None
                excluded[sid] = "publication or observation time unreadable"
            elif published > cutoff:
                excluded[sid] = "published after as_of"
            elif observed > cutoff:
                excluded[sid] = "observed after as_of (not yet known at that point)"

    # article key -> stance -> evidence item
    per_hyp: dict[str, dict[tuple[str, str], dict[str, Any]]] = {h: {} for h in wanted}
    references = {h: 0 for h in wanted}
    unrequested: set[str] = set()
    classified_after = 0
    for edge in data["edges"]:
        target = edge["to"]
        if target not in per_hyp:
            if edge["relation"] in SUPPORTING | CONTRADICTING:
                unrequested.add(target)
            continue
        if cutoff is not None:
            created = _instant(edge["created_at"])
            if created is None or created > cutoff:
                classified_after += 1  # the classification did not exist yet at as_of
                continue
        sid = edge["from"] if edge["from"] in sources else fact_source.get(edge["from"])
        if sid is None or sid in excluded:
            continue
        relation = edge["relation"]
        if relation not in SUPPORTING | CONTRADICTING:
            references[target] += 1
            continue
        src = sources[sid]
        article = (src["publisher"], src["canonical_ref"])
        stance = "supporting" if relation in SUPPORTING else "contradicting"
        slot = per_hyp[target].setdefault(article, {})
        item = slot.setdefault(stance, {
            "publisher": src["publisher"],
            "canonical_ref": src["canonical_ref"],
            "published_at": src["published_at"],
            "source_ids": set(),
            "fact_ids": set(),
            "relations": set(),
        })
        item["source_ids"].add(sid)
        if edge["from"] in fact_source:
            item["fact_ids"].add(edge["from"])
        item["relations"].add(relation)
        # earliest publication of the article (re-served copies share the article);
        # compared as instants, not strings, so offset spellings cannot reorder it
        current, kept = _instant(src["published_at"]), _instant(item["published_at"])
        if current is not None and kept is not None and current < kept:
            item["published_at"] = src["published_at"]

    def render(item: dict[str, Any]) -> dict[str, Any]:
        return {"publisher": item["publisher"], "canonical_ref": item["canonical_ref"],
                "published_at": item["published_at"], "relations": sorted(item["relations"]),
                "source_ids": sorted(item["source_ids"]), "fact_ids": sorted(item["fact_ids"])}

    hypotheses = []
    for h in wanted:
        supporting, contradicting, conflicts = [], [], []
        for article, slot in sorted(per_hyp[h].items()):
            if "supporting" in slot and "contradicting" in slot:
                conflicts.append({"publisher": article[0], "canonical_ref": article[1]})
            if "supporting" in slot:
                supporting.append(render(slot["supporting"]))
            if "contradicting" in slot:
                contradicting.append(render(slot["contradicting"]))
        if conflicts:
            state = STATE_CONFLICT
        elif supporting and contradicting:
            state = STATE_BOTH
        elif supporting:
            state = STATE_SUPPORTING_ONLY
        elif contradicting:
            state = STATE_CONTRADICTING_ONLY
        else:
            state = STATE_UNDETERMINED
        key = lambda e: (e["published_at"], e["publisher"], e["canonical_ref"])  # noqa: E731
        hypotheses.append({
            "hypothesis_id": h,
            "state": state,
            "supporting": sorted(supporting, key=key),
            "contradicting": sorted(contradicting, key=key),
            "conflicting_articles": conflicts,
            "referenced_unclassified": references[h],
        })

    return {
        "schema": SCHEMA,
        "status": "OK",
        "reason": None,
        "as_of": cutoff.isoformat() if cutoff else None,
        "point_in_time": {
            "applied": cutoff is not None,
            "edges_created_after_as_of": classified_after,
            "basis": "ledger-recorded source published_at/observed_at and edge created_at (not independently verified)",
        },
        "hypotheses": hypotheses,
        "excluded_sources": [{"source_id": sid, "reason": why} for sid, why in sorted(excluded.items())],
        "unrequested_targets": sorted(unrequested),
        "disclaimer": DISCLAIMER,
        "side_effects": "none (offline; no fetch, text parsing, persistence or recommendation)",
    }
