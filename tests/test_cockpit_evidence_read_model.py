"""#1116: Morning Cockpit evidence read model (synthetic fixtures only).

担当: 🪐ソラ（SORA_SCHEDULED）

Fixtures are fed through the merged #1048 / #1069 functions so the join is
tested against their real public output shapes.
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.cockpit_evidence_read_model import (
    AGE_DUPLICATE,
    AGE_INCONSISTENT,
    AGE_MISSING,
    AGE_RESULT_PARTIAL,
    AGE_RESULT_UNKNOWN,
    AGE_ROW_INVALID,
    AGE_UNKNOWN,
    AGE_VALUE_INVALID,
    AGE_WITHHELD_POINT_IN_TIME,
    AS_OF_MISMATCH,
    AS_OF_MISSING,
    CHECK_STATE_CONFLICT,
    DELTA_INVALID,
    DELTA_UNKNOWN,
    EVIDENCE_INVALID,
    HYPOTHESIS_DUPLICATE,
    HYPOTHESIS_INVALID,
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNKNOWN,
    build_cockpit_evidence_read_model as build,
)
from scripts.evidence_provenance import deterministic_source_id
from scripts.research_evidence_age import compute_evidence_age
from scripts.thesis_evidence_delta import build_thesis_evidence_delta

H1, H2 = "HYP:SYN1:capex", "HYP:SYN2:grid"
AS_OF = "2026-11-29T09:00:00+09:00"
AS_OF_Z = "2026-11-29T00:00:00Z"  # same instant, different offset


def src(ref, *, published="2026-11-20T09:00:00+09:00", observed="2026-11-21T10:00:00+09:00", status="CURRENT"):
    raw = {"source_type": "NEWS", "publisher": "合成新聞", "published_at": published, "observed_at": observed,
           "canonical_ref": ref, "authority": "SECONDARY", "status": status}
    raw["source_id"] = deterministic_source_id(source_type="NEWS", publisher="合成新聞", published_at=published,
                                               canonical_ref=ref)
    return raw


def edge(frm, to, relation):
    return {"from": frm, "to": to, "relation": relation, "created_at": "2026-11-22T09:00:00+09:00",
            "actor": "RESEARCH"}


A = src("synthetic://news/a")
B = src("synthetic://news/b", published="2026-11-24T09:00:00+09:00", observed="2026-11-25T09:00:00+09:00")


def delta(sources=(A, B), edges=None, *, hyps=(H1,), as_of=AS_OF):
    if edges is None:
        edges = [edge(A["source_id"], H1, "SUPPORTS"), edge(B["source_id"], H1, "CHALLENGES")]
    return build_thesis_evidence_delta({"sources": list(sources), "facts": [], "edges": list(edges)},
                                       hypothesis_ids=list(hyps), as_of=as_of)


def age(sources=(A, B), *, as_of=AS_OF):
    return compute_evidence_age(as_of=as_of, sources=[{k: v for k, v in s.items() if k != "source_id"}
                                                      for s in sources])


def hyp(result, h=H1):
    return next(x for x in result["hypotheses"] if x["hypothesis_id"] == h)


def row(evidence):
    assert len(evidence["sources"]) == 1
    return evidence["sources"][0]


# --- normal -----------------------------------------------------------------


def test_classification_and_age_are_joined_by_source_id():
    r = build(thesis_delta=delta(), evidence_age=age())
    assert r["status"] == STATUS_OK, r
    assert r["ages_combined"] is True
    h = hyp(r)
    assert h["classification_state"] == "BOTH_PRESENT"  # copied verbatim
    assert h["status"] == STATUS_OK
    sup, con = row(h["supporting"][0]), row(h["contradicting"][0])
    assert sup["source_id"] == A["source_id"]
    assert sup["published_age_days"] == 9 and sup["checked_age_days"] == 8
    assert sup["check_state"] == "CURRENT" and sup["check_count"] == 1
    assert "not the current ledger status" in sup["check_state_basis"]
    assert con["source_id"] == B["source_id"] and con["published_age_days"] == 5
    assert h["supporting"][0]["publisher"] == "合成新聞"
    assert h["contradicting"][0]["relations"] == ["CHALLENGES"]


def test_same_as_of_instant_with_different_offset_combines():
    r = build(thesis_delta=delta(as_of=AS_OF), evidence_age=age(as_of=AS_OF_Z))
    assert r["ages_combined"] is True and r["status"] == STATUS_OK


def test_no_recommendation_or_threshold_language():
    r = build(thesis_delta=delta(), evidence_age=age())
    data = {k: v for k, v in r.items() if k not in ("disclaimer", "side_effects")}
    flat = json.dumps(data, ensure_ascii=False).upper()
    for word in ("BUY", "SELL", "HOLD", "STALE", "FRESH", "RECOMMEND", "EXPIRED", "SCORE"):
        assert word not in flat


def test_undetermined_hypothesis_is_kept_without_evidence():
    r = build(thesis_delta=delta(hyps=(H1, H2)), evidence_age=age())
    h2 = hyp(r, H2)
    assert h2["classification_state"] == "UNDETERMINED"
    assert h2["supporting"] == [] and h2["contradicting"] == [] and h2["status"] == STATUS_OK


def test_conflicting_article_is_preserved_not_resolved():
    edges = [edge(A["source_id"], H1, "SUPPORTS"), edge(A["source_id"], H1, "CHALLENGES")]
    h = hyp(build(thesis_delta=delta(edges=edges), evidence_age=age()))
    assert h["classification_state"] == "CONFLICT"
    assert h["conflicting_articles"] == [{"publisher": "合成新聞", "canonical_ref": "synthetic://news/a"}]
    assert len(h["supporting"]) == 1 and len(h["contradicting"]) == 1


# --- point in time ----------------------------------------------------------


def test_classification_without_as_of_never_shows_past_ages():
    r = build(thesis_delta=delta(as_of=None), evidence_age=age())
    assert AS_OF_MISSING in r["reasons"] and r["ages_combined"] is False
    sup = row(hyp(r)["supporting"][0])
    assert sup["published_age_days"] is None and sup["check_state"] is None
    assert sup["reasons"] == [AGE_WITHHELD_POINT_IN_TIME]
    assert r["status"] == STATUS_PARTIAL
    assert r["unreferenced_age_sources"] == []


def test_different_as_of_withholds_all_ages():
    r = build(thesis_delta=delta(), evidence_age=age(as_of="2026-11-30T09:00:00+09:00"))
    assert AS_OF_MISMATCH in r["reasons"] and r["ages_combined"] is False
    for stance in ("supporting", "contradicting"):
        assert row(hyp(r)[stance][0])["checked_age_days"] is None


def test_source_not_yet_known_at_as_of_is_excluded_by_delta_and_kept():
    late = src("synthetic://news/late", published="2026-11-28T09:00:00+09:00",
               observed="2026-11-30T09:00:00+09:00")
    d = delta(sources=(A, late), edges=[edge(A["source_id"], H1, "SUPPORTS"),
                                         edge(late["source_id"], H1, "CHALLENGES")])
    r = build(thesis_delta=d, evidence_age=age(sources=(A,)))
    assert hyp(r)["classification_state"] == "SUPPORTING_ONLY"
    assert {"source_id": late["source_id"], "reason": "observed after as_of (not yet known at that point)"} \
        in r["excluded_sources"]


# --- missing / unknown --------------------------------------------------------


def test_source_missing_from_age_is_hidden_with_reason():
    r = build(thesis_delta=delta(), evidence_age=age(sources=(A,)))
    con = row(hyp(r)["contradicting"][0])
    assert con["reasons"] == [AGE_MISSING] and con["published_age_days"] is None
    assert hyp(r)["status"] == STATUS_PARTIAL and r["status"] == STATUS_PARTIAL


def test_unknown_age_entry_is_hidden():
    future_check = src("synthetic://news/b", published="2026-11-24T09:00:00+09:00",
                       observed="2026-12-01T09:00:00+09:00")  # same source_id as B, check after as_of
    r = build(thesis_delta=delta(), evidence_age=age(sources=(A, future_check)))
    assert row(hyp(r)["contradicting"][0])["reasons"] == [AGE_UNKNOWN]


def test_age_result_unknown_withholds_everything():
    r = build(thesis_delta=delta(), evidence_age=age(as_of="not-a-date"))
    assert AGE_RESULT_UNKNOWN in r["reasons"] and r["ages_combined"] is False
    assert row(hyp(r)["supporting"][0])["published_age_days"] is None


def test_age_partial_and_bad_rows_are_reported():
    a = age()
    a = copy.deepcopy(a)
    a["status"] = STATUS_PARTIAL
    a["sources"].append({"source_id": 7})
    a["sources"].append("junk")
    r = build(thesis_delta=delta(), evidence_age=a)
    assert AGE_RESULT_PARTIAL in r["reasons"] and AGE_ROW_INVALID in r["reasons"]
    assert r["ages_combined"] is True  # one bad row does not hide the good ones
    assert row(hyp(r)["supporting"][0])["status"] == STATUS_OK


def test_delta_unknown_is_unknown():
    d = build_thesis_evidence_delta("not a ledger", hypothesis_ids=[H1], as_of=AS_OF)
    r = build(thesis_delta=d, evidence_age=age())
    assert r["status"] == STATUS_UNKNOWN and DELTA_UNKNOWN in r["reasons"]
    assert hyp(r)["classification_state"] == "UNKNOWN"


@pytest.mark.parametrize("bad", [None, [], "x", {"schema": "other", "status": "OK", "hypotheses": []},
                                 {"schema": "thesis_evidence_delta_v1", "status": "OK",
                                  "hypotheses": (h for h in [])}])
def test_invalid_delta_is_unknown_not_crash(bad):
    r = build(thesis_delta=bad, evidence_age=age())
    assert r["status"] == STATUS_UNKNOWN and r["reasons"] == [DELTA_INVALID]


# --- contradiction ----------------------------------------------------------


def test_non_current_check_state_conflicts_with_counted_evidence():
    a = copy.deepcopy(age())
    for e in a["sources"]:
        if e["source_id"] == A["source_id"]:
            e["check_state"] = "SUPERSEDED"
    sup = row(hyp(build(thesis_delta=delta(), evidence_age=a))["supporting"][0])
    assert sup["reasons"] == [CHECK_STATE_CONFLICT]
    assert sup["check_state"] == "SUPERSEDED"  # both facts kept


def test_duplicate_age_source_hides_both_copies():
    a = copy.deepcopy(age())
    first = next(e for e in a["sources"] if e["source_id"] == A["source_id"])
    a["sources"].append(dict(first, checked_age_days=0, last_checked_at=AS_OF))
    sup = row(hyp(build(thesis_delta=delta(), evidence_age=a))["supporting"][0])
    assert sup["reasons"] == [AGE_DUPLICATE] and sup["checked_age_days"] is None


def test_duplicate_hypothesis_hides_every_copy():
    d = copy.deepcopy(delta())
    d["hypotheses"].append(copy.deepcopy(d["hypotheses"][0]))
    r = build(thesis_delta=d, evidence_age=age())
    assert [h["reasons"] for h in r["hypotheses"]] == [[HYPOTHESIS_DUPLICATE]]
    assert r["hypotheses"][0]["supporting"] == []


def test_age_numbers_inconsistent_with_dates_are_hidden():
    a = copy.deepcopy(age())
    next(e for e in a["sources"] if e["source_id"] == A["source_id"])["published_age_days"] = 3
    assert row(hyp(build(thesis_delta=delta(), evidence_age=a))["supporting"][0])["reasons"] == [AGE_INCONSISTENT]


# --- boundary / malformed -------------------------------------------------------


@pytest.mark.parametrize("field,value", [("published_age_days", True), ("published_age_days", -1),
                                         ("checked_age_days", 1.0), ("checked_age_days", 10 ** 400),
                                         ("check_count", 0), ("check_state", ""),
                                         ("last_checked_at", "9999-12-31T23:59:59-09:00"),
                                         ("published_at", "0001-01-01T00:00:00+09:00")])
def test_malformed_or_extreme_age_values_never_raise(field, value):
    a = copy.deepcopy(age())
    next(e for e in a["sources"] if e["source_id"] == A["source_id"])[field] = value
    sup = row(hyp(build(thesis_delta=delta(), evidence_age=a))["supporting"][0])
    assert sup["status"] == STATUS_UNKNOWN
    assert sup["reasons"] in ([AGE_VALUE_INVALID], [AGE_INCONSISTENT])
    assert sup["published_age_days"] is None


def test_check_on_as_of_day_is_zero_days():
    same_day = src("synthetic://news/a", observed="2026-11-29T08:59:59+09:00")
    r = build(thesis_delta=delta(sources=(same_day, B)), evidence_age=age(sources=(same_day, B)))
    assert row(hyp(r)["supporting"][0])["checked_age_days"] == 0


def test_extreme_as_of_is_unknown_not_crash():
    d = copy.deepcopy(delta())
    d["as_of"] = "9999-12-31T23:59:59-09:00"
    r = build(thesis_delta=d, evidence_age=age())
    assert AS_OF_MISSING in r["reasons"] and r["ages_combined"] is False


def test_malformed_hypothesis_and_evidence_rows():
    d = copy.deepcopy(delta(hyps=(H1, H2)))
    d["hypotheses"].append({"hypothesis_id": 5})
    d["hypotheses"].append("junk")
    hyp(d, H2)["state"] = "MAYBE"
    hyp(d, H1)["supporting"].append({"source_ids": []})
    hyp(d, H1)["supporting"].append(3)
    r = build(thesis_delta=d, evidence_age=age())  # mixed id types must not raise when sorting
    assert hyp(r, H2)["reasons"] == [HYPOTHESIS_INVALID]
    reasons = [e["reasons"] for e in hyp(r, H1)["supporting"]]
    assert reasons.count([EVIDENCE_INVALID]) == 2
    assert sum(1 for h in r["hypotheses"] if h["reasons"] == [HYPOTHESIS_INVALID]) == 3


def test_unreferenced_age_sources_are_listed():
    extra = src("synthetic://news/extra")
    r = build(thesis_delta=delta(), evidence_age=age(sources=(A, B, extra)))
    assert r["unreferenced_age_sources"] == [extra["source_id"]]


def test_inputs_not_mutated_and_output_deterministic():
    d, a = delta(), age()
    d0, a0 = copy.deepcopy(d), copy.deepcopy(a)
    first = build(thesis_delta=d, evidence_age=a)
    reordered = copy.deepcopy(a)
    reordered["sources"].reverse()
    assert build(thesis_delta=d, evidence_age=reordered) == first
    assert d == d0 and a == a0
    first["hypotheses"][0]["supporting"][0]["relations"].append("X")
    assert d == d0
