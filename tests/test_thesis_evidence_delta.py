"""#1048: thesis evidence delta from classified provenance edges (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.evidence_provenance import deterministic_fact_id, deterministic_source_id
from scripts.thesis_evidence_delta import (
    STATE_BOTH,
    STATE_CONFLICT,
    STATE_CONTRADICTING_ONLY,
    STATE_SUPPORTING_ONLY,
    STATE_UNDETERMINED,
    STATE_UNKNOWN,
    build_thesis_evidence_delta as build,
)

H1, H2 = "HYP:6758:ai-capex", "HYP:6501:grid"


def source(ref, *, publisher="Nikkei", published="2026-11-20T09:00:00+09:00", status="CURRENT", content_hash=None):
    raw = {"source_type": "NEWS", "publisher": publisher, "published_at": published,
           "observed_at": "2026-11-20T10:00:00+09:00", "canonical_ref": ref,
           "authority": "SECONDARY", "status": status}
    if content_hash:
        raw["content_hash"] = content_hash
    raw["source_id"] = deterministic_source_id(source_type="NEWS", publisher=publisher, published_at=published,
                                               canonical_ref=ref, content_hash=content_hash)
    return raw


def fact(src, field="capex_guidance"):
    raw = {"source_id": src["source_id"], "entity_type": "COMPANY", "entity_id": "6758", "field": field,
           "value": 1, "period": "FY2026", "as_of": "2026-11-20", "confidence": "MEDIUM"}
    raw["fact_id"] = deterministic_fact_id(source_id=src["source_id"], entity_type="COMPANY",
                                           entity_id="6758", field=field, period="FY2026")
    return raw


def edge(frm, to, relation):
    return {"from": frm, "to": to, "relation": relation, "created_at": "2026-11-21T09:00:00+09:00",
            "actor": "RESEARCH"}


def ledger(sources=(), facts=(), edges=()):
    return {"sources": list(sources), "facts": list(facts), "edges": list(edges)}


def hyp(result, h=H1):
    return next(x for x in result["hypotheses"] if x["hypothesis_id"] == h)


def test_supporting_and_contradicting_are_listed_with_source_and_time():
    a, b = source("https://ex/a"), source("https://ex/b", published="2026-11-22T09:00:00+09:00")
    fa = fact(a)
    r = build(ledger([a, b], [fa], [edge(fa["fact_id"], H1, "SUPPORTS"), edge(b["source_id"], H1, "CHALLENGES")]),
              hypothesis_ids=[H1])
    h = hyp(r)
    assert r["status"] == "OK"
    assert h["state"] == STATE_BOTH
    assert h["supporting"][0]["canonical_ref"] == "https://ex/a"
    assert h["supporting"][0]["publisher"] == "Nikkei"
    assert h["supporting"][0]["published_at"] == "2026-11-20T00:00:00+00:00"
    assert h["supporting"][0]["fact_ids"] == [fa["fact_id"]]
    assert h["contradicting"][0]["relations"] == ["CHALLENGES"]


@pytest.mark.parametrize("relation,state", [("SUPPORTS", STATE_SUPPORTING_ONLY),
                                            ("CHALLENGES", STATE_CONTRADICTING_ONLY),
                                            ("INVALIDATES", STATE_CONTRADICTING_ONLY)])
def test_single_stance_states(relation, state):
    a = source("https://ex/a")
    assert hyp(build(ledger([a], [], [edge(a["source_id"], H1, relation)]), hypothesis_ids=[H1]))["state"] == state


def test_invalidates_and_challenges_are_kept_apart_in_relations():
    a, b = source("https://ex/a"), source("https://ex/b")
    r = build(ledger([a, b], [], [edge(a["source_id"], H1, "CHALLENGES"), edge(b["source_id"], H1, "INVALIDATES")]),
              hypothesis_ids=[H1])
    assert sorted(e["relations"][0] for e in hyp(r)["contradicting"]) == ["CHALLENGES", "INVALIDATES"]


def test_no_classified_evidence_is_undetermined_even_with_references():
    a = source("https://ex/a")
    h = hyp(build(ledger([a], [], [edge(a["source_id"], H1, "REFERENCES")]), hypothesis_ids=[H1]))
    assert h["state"] == STATE_UNDETERMINED
    assert h["referenced_unclassified"] == 1
    assert hyp(build(ledger(), hypothesis_ids=[H1]))["state"] == STATE_UNDETERMINED


def test_same_article_classified_both_ways_is_conflict():
    a = source("https://ex/a")
    f1, f2 = fact(a, "capex_guidance"), fact(a, "order_backlog")
    r = build(ledger([a], [f1, f2], [edge(f1["fact_id"], H1, "SUPPORTS"), edge(f2["fact_id"], H1, "CHALLENGES")]),
              hypothesis_ids=[H1])
    h = hyp(r)
    assert h["state"] == STATE_CONFLICT
    assert h["conflicting_articles"] == [{"publisher": "Nikkei", "canonical_ref": "https://ex/a"}]


def test_duplicate_article_counts_once_per_stance():
    a = source("https://ex/a")
    copy_a = source("https://ex/a", content_hash="sha256:reserved")  # re-served copy of the same article
    f1, f2 = fact(a, "x"), fact(a, "y")
    r = build(ledger([a, copy_a], [f1, f2], [edge(f1["fact_id"], H1, "SUPPORTS"), edge(f2["fact_id"], H1, "SUPPORTS"),
                                            edge(copy_a["source_id"], H1, "SUPPORTS")]), hypothesis_ids=[H1])
    h = hyp(r)
    assert len(h["supporting"]) == 1
    assert len(h["supporting"][0]["source_ids"]) == 2
    assert len(h["supporting"][0]["fact_ids"]) == 2


def test_identical_ledger_entries_are_idempotent():
    a = source("https://ex/a")
    e = edge(a["source_id"], H1, "SUPPORTS")
    r = build(ledger([a, dict(a)], [], [e, dict(e)]), hypothesis_ids=[H1])
    assert len(hyp(r)["supporting"]) == 1


@pytest.mark.parametrize("status", ["SUPERSEDED", "CORRECTED", "UNAVAILABLE"])
def test_non_current_sources_are_excluded_and_listed(status):
    a = source("https://ex/a", status=status)
    r = build(ledger([a], [], [edge(a["source_id"], H1, "SUPPORTS")]), hypothesis_ids=[H1])
    assert hyp(r)["state"] == STATE_UNDETERMINED
    assert r["excluded_sources"] == [{"source_id": a["source_id"], "reason": f"source status {status}"}]


def test_sources_published_after_as_of_are_excluded():
    a, b = source("https://ex/a"), source("https://ex/b", published="2026-11-25T09:00:00+09:00")
    r = build(ledger([a, b], [], [edge(a["source_id"], H1, "SUPPORTS"), edge(b["source_id"], H1, "CHALLENGES")]),
              hypothesis_ids=[H1], as_of="2026-11-24T00:00:00+09:00")
    assert hyp(r)["state"] == STATE_SUPPORTING_ONLY
    assert r["excluded_sources"][0]["reason"] == "published after as_of"


def test_edges_to_unrequested_hypotheses_are_reported_not_mixed_in():
    a = source("https://ex/a")
    r = build(ledger([a], [], [edge(a["source_id"], H2, "SUPPORTS")]), hypothesis_ids=[H1])
    assert hyp(r)["state"] == STATE_UNDETERMINED
    assert r["unrequested_targets"] == [H2]


def test_multiple_hypotheses_are_independent():
    a = source("https://ex/a")
    r = build(ledger([a], [], [edge(a["source_id"], H1, "SUPPORTS"), edge(a["source_id"], H2, "CHALLENGES")]),
              hypothesis_ids=[H2, H1])
    assert [x["hypothesis_id"] for x in r["hypotheses"]] == sorted([H1, H2])
    assert hyp(r, H1)["state"] == STATE_SUPPORTING_ONLY
    assert hyp(r, H2)["state"] == STATE_CONTRADICTING_ONLY


@pytest.mark.parametrize("bad", [
    None, [], "x",
    {"sources": "x"}, {"sources": [1]}, {"edges": [None]},
    {"sources": [{"publisher": "x"}]},                                   # invalid source record
    {"facts": [{"source_id": "source:missing", "entity_type": "C", "entity_id": "1", "field": "f",
                "value": 1, "period": "p", "as_of": "2026-11-20", "confidence": "LOW"}]},  # unregistered source
    {"edges": [{"from": "source:missing", "to": H1, "relation": "SUPPORTS",
                "created_at": "2026-11-21T00:00:00Z", "actor": "R"}]},   # unregistered from
    {"edges": [{"from": "a", "to": H1, "relation": "LIKES", "created_at": "2026-11-21T00:00:00Z", "actor": "R"}]},
])
def test_invalid_ledger_is_unknown_not_raised_or_guessed(bad):
    r = build(bad, hypothesis_ids=[H1])
    assert r["status"] == "UNKNOWN"
    assert hyp(r)["state"] == STATE_UNKNOWN
    assert hyp(r)["supporting"] == [] and hyp(r)["contradicting"] == []


def test_fact_with_interpretation_field_is_rejected_by_existing_contract():
    a = source("https://ex/a")
    f = {**fact(a), "interpretation": "bullish"}
    r = build(ledger([a], [f], []), hypothesis_ids=[H1])
    assert r["status"] == "UNKNOWN"


@pytest.mark.parametrize("ids", [[], None, "HYP", [""], [" HYP"], [H1, H1], [1]])
def test_invalid_hypothesis_ids_raise(ids):
    with pytest.raises(ValueError):
        build(ledger(), hypothesis_ids=ids)


@pytest.mark.parametrize("as_of", ["2026-11-24", "2026-11-24T00:00:00", "nope", 20261124])
def test_invalid_as_of_raises(as_of):
    with pytest.raises(ValueError):
        build(ledger(), hypothesis_ids=[H1], as_of=as_of)


def test_deterministic_no_mutation_and_no_recommendation():
    a, b = source("https://ex/a"), source("https://ex/b")
    data = ledger([a, b], [], [edge(a["source_id"], H1, "SUPPORTS"), edge(b["source_id"], H1, "CHALLENGES")])
    before = copy.deepcopy(data)
    reversed_data = {k: list(reversed(v)) for k, v in data.items()}
    x, y = build(data, hypothesis_ids=[H1]), build(reversed_data, hypothesis_ids=[H1])
    assert data == before
    assert json.dumps(x, sort_keys=True) == json.dumps(y, sort_keys=True)
    text = json.dumps(x)
    for word in ('"BUY"', '"SELL"', '"HOLD"', "verdict", "thesis_valid"):
        assert word not in text
    assert "does not judge" in x["disclaimer"]



def test_earliest_publication_is_compared_as_instants_across_offsets():
    # same article re-served: 09:00 JST (= 00:00 UTC) and 00:30 UTC with fractional seconds
    early = source("https://ex/a", published="2026-11-20T09:00:00+09:00")
    late = source("https://ex/a", published="2026-11-20T00:30:00.500000+00:00", content_hash="sha256:b")
    for order in ([early, late], [late, early]):
        r = build(ledger(order, [], [edge(s["source_id"], H1, "SUPPORTS") for s in order]), hypothesis_ids=[H1])
        assert hyp(r)["supporting"][0]["published_at"] == "2026-11-20T00:00:00+00:00"


def test_as_of_exclusion_compares_instants_across_offsets():
    a = source("https://ex/a", published="2026-11-24T08:59:59+09:00")  # 23:59:59 UTC on 11-23
    r = build(ledger([a], [], [edge(a["source_id"], H1, "SUPPORTS")]), hypothesis_ids=[H1],
              as_of="2026-11-24T00:00:00+00:00")
    assert hyp(r)["state"] == STATE_SUPPORTING_ONLY



# --- Rei #1079 (acd40bb): point-in-time as_of and reference exclusions ---------

AS_OF = "2026-11-24T00:00:00+09:00"


def test_source_published_before_but_observed_after_as_of_is_excluded():
    a = source("https://ex/a")
    a["observed_at"] = "2026-11-26T10:00:00+09:00"
    r = build(ledger([a], [], [edge(a["source_id"], H1, "SUPPORTS")]), hypothesis_ids=[H1], as_of=AS_OF)
    assert hyp(r)["state"] == STATE_UNDETERMINED
    assert r["excluded_sources"][0]["reason"].startswith("observed after as_of")


def test_classification_created_after_as_of_is_not_counted():
    a = source("https://ex/a")
    late = {**edge(a["source_id"], H1, "CHALLENGES"), "created_at": "2026-11-30T00:00:00+09:00"}
    r = build(ledger([a], [], [edge(a["source_id"], H1, "SUPPORTS"), late]), hypothesis_ids=[H1], as_of=AS_OF)
    assert hyp(r)["state"] == STATE_SUPPORTING_ONLY  # the later CHALLENGES did not exist at as_of
    assert r["point_in_time"]["edges_created_after_as_of"] == 1
    # without as_of both classifications count
    assert hyp(build(ledger([a], [], [edge(a["source_id"], H1, "SUPPORTS"), late]),
                     hypothesis_ids=[H1]))["state"] == STATE_CONFLICT


@pytest.mark.parametrize("status", ["SUPERSEDED", "CORRECTED", "UNAVAILABLE"])
def test_references_from_non_current_sources_are_not_counted(status):
    a = source("https://ex/a", status=status)
    r = build(ledger([a], [], [edge(a["source_id"], H1, "REFERENCES")]), hypothesis_ids=[H1])
    assert hyp(r)["referenced_unclassified"] == 0


def test_references_after_as_of_are_not_counted():
    future = source("https://ex/f", published="2026-11-25T09:00:00+09:00")
    late_edge = {**edge(source("https://ex/a")["source_id"], H1, "REFERENCES"), "created_at": "2026-11-30T00:00:00Z"}
    a = source("https://ex/a")
    r = build(ledger([future, a], [], [edge(future["source_id"], H1, "REFERENCES"), late_edge]),
              hypothesis_ids=[H1], as_of=AS_OF)
    assert hyp(r)["referenced_unclassified"] == 0


def test_point_in_time_block_reports_basis():
    r = build(ledger(), hypothesis_ids=[H1], as_of=AS_OF)
    assert r["point_in_time"]["applied"] is True
    assert "not independently verified" in r["point_in_time"]["basis"]
    assert build(ledger(), hypothesis_ids=[H1])["point_in_time"]["applied"] is False
